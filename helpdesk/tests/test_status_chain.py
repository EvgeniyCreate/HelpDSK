"""Тесты цепочки статусов заявки (сценарии ST-* плана тестирования)."""

import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import SqliteTestCase, data  # noqa: E402
from models import TicketStatus  # noqa: E402
from services import ALLOWED_TRANSITIONS, change_ticket_status  # noqa: E402


class StatusChainTests(SqliteTestCase):
    """Проверяет допустимые и запрещённые переходы статусов."""

    def test_new_ticket_is_listed_first_with_new_status(self) -> None:
        """ST-01. Новая заявка — вверху списка, статус «Новая», без исполнителя."""
        self.make_ticket(title="Старая заявка", created_at=datetime(2020, 1, 1))

        view = data.create_ticket_ui(
            self.requester, "Новая заявка", "Не включается", "101", "Компьютер"
        )

        self.assertIsNotNone(view)
        self.assertEqual(view.status, "Новая")
        self.assertEqual(view.agent, "Не назначен")
        rows = data.get_tickets(self.requester)
        self.assertEqual(rows[0].device, "Новая заявка")

    def test_new_ticket_menu_offers_only_in_progress_and_reject(self) -> None:
        """ST-02. Из NEW в меню только «В работе» и «Отклонена», без «Решена»."""
        ticket_id = self.make_ticket()

        view = data.get_ticket_detail(self.admin, ticket_id)

        self.assertEqual(
            [key for key, _ in view.available_transitions],
            ["IN_PROGRESS", "REJECTED"],
        )
        labels = [label for _, label in view.available_transitions]
        self.assertNotIn("Решена", labels)

    def test_new_ticket_cannot_jump_to_resolved_or_closed(self) -> None:
        """ST-02, ST-03. Перескоки NEW → RESOLVED и NEW → CLOSED запрещены."""
        ticket_id = self.make_ticket()
        labels = [
            label
            for _, label in data.get_ticket_detail(
                self.admin, ticket_id
            ).available_transitions
        ]
        self.assertNotIn("Закрыта", labels)

        for target in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
            with self.subTest(target=target.value):
                with self.session_factory() as db:
                    with self.assertRaises(ValueError):
                        change_ticket_status(db, ticket_id, target, self.admin.id)
                self.assertIsNone(
                    data.change_ticket_status_ui(self.admin, ticket_id, target.value)
                )
                self.assertEqual(self.status_of(ticket_id), TicketStatus.NEW)
        self.assertEqual(self.history_of(ticket_id), [])

    def test_admin_moves_new_ticket_to_in_progress(self) -> None:
        """ST-04. NEW → IN_PROGRESS: статус сменился, в истории одна запись."""
        ticket_id = self.make_ticket()

        view = data.change_ticket_status_ui(self.admin, ticket_id, "IN_PROGRESS")

        self.assertIsNotNone(view)
        self.assertEqual(view.status, "В работе")
        self.assertEqual(len(self.history_of(ticket_id)), 1)

    def test_admin_resolves_ticket_and_can_then_close_it(self) -> None:
        """ST-05. IN_PROGRESS → RESOLVED, после чего доступно «Закрыта»."""
        ticket_id = self.make_ticket(status=TicketStatus.IN_PROGRESS)

        view = data.change_ticket_status_ui(self.admin, ticket_id, "RESOLVED")

        self.assertEqual(view.status, "Решена")
        self.assertIn("CLOSED", [key for key, _ in view.available_transitions])

    def test_admin_closes_resolved_ticket_and_chat_is_locked(self) -> None:
        """ST-06. RESOLVED → CLOSED: статус «Закрыта», ответить в чате нельзя."""
        ticket_id = self.make_ticket(status=TicketStatus.RESOLVED)

        view = data.change_ticket_status_ui(self.admin, ticket_id, "CLOSED")

        self.assertEqual(view.status, "Закрыта")
        self.assertFalse(view.can_reply)

    def test_terminal_statuses_cannot_be_changed(self) -> None:
        """ST-07, ST-08. Из CLOSED и REJECTED меню нет, смена статуса невозможна."""
        for terminal in (TicketStatus.CLOSED, TicketStatus.REJECTED):
            ticket_id = self.make_ticket(status=terminal)
            with self.subTest(status=terminal.value):
                view = data.get_ticket_detail(self.admin, ticket_id)
                self.assertEqual(view.available_transitions, [])
                for target in TicketStatus:
                    with self.session_factory() as db:
                        with self.assertRaises(ValueError):
                            change_ticket_status(
                                db, ticket_id, target, self.admin.id, "причина"
                            )
                    self.assertIsNone(
                        data.change_ticket_status_ui(
                            self.admin, ticket_id, target.value
                        )
                    )
                self.assertEqual(self.status_of(ticket_id), terminal)

    def test_reject_requires_reason_from_new_and_in_progress(self) -> None:
        """ST-09, ST-10. Отклонение возможно из NEW и IN_PROGRESS, причина обязательна."""
        for start in (TicketStatus.NEW, TicketStatus.IN_PROGRESS):
            ticket_id = self.make_ticket(status=start)
            with self.subTest(start=start.value):
                self.assertIsNone(data.reject_ticket_ui(self.admin, ticket_id, "   "))
                self.assertEqual(self.status_of(ticket_id), start)

                view = data.reject_ticket_ui(self.admin, ticket_id, "Дубликат заявки")

                self.assertEqual(view.status, "Отклонена")
                self.assertEqual(view.rejection_reason, "Дубликат заявки")
                self.assertEqual(view.rejected_by, self.admin.full_name)
                self.assertEqual(view.rejected_by_role, "Администратор")
                self.assertTrue(view.rejected_at)

    def test_service_rejects_without_reason_and_stores_nothing(self) -> None:
        """ST-09. Сервис без причины отклонения выдаёт ошибку и ничего не сохраняет."""
        ticket_id = self.make_ticket()

        with self.session_factory() as db:
            with self.assertRaises(ValueError):
                change_ticket_status(
                    db, ticket_id, TicketStatus.REJECTED, self.admin.id
                )
            db.rollback()

        self.assertEqual(self.status_of(ticket_id), TicketStatus.NEW)
        self.assertEqual(self.history_of(ticket_id), [])

    def test_history_is_newest_first_with_creation_record_last(self) -> None:
        """ST-12. История: от новых к старым, у каждого перехода одна запись."""
        ticket_id = self.make_ticket()
        self.move(
            ticket_id,
            self.admin,
            TicketStatus.IN_PROGRESS,
            TicketStatus.RESOLVED,
            TicketStatus.CLOSED,
        )

        rows = data.get_ticket_history(self.admin, ticket_id)

        self.assertEqual(
            [(row.from_status, row.to_status) for row in rows],
            [
                ("Решена", "Закрыта"),
                ("В работе", "Решена"),
                ("Новая", "В работе"),
                ("—", "Новая"),
            ],
        )
        self.assertTrue(rows[-1].is_creation)
        self.assertFalse(any(row.is_creation for row in rows[:-1]))
        for row in rows[:-1]:
            self.assertEqual(row.changed_by, self.admin.full_name)
            self.assertEqual(row.role, "Администратор")
            self.assertTrue(row.changed_at)
        self.assertEqual(rows[-1].changed_by, self.requester.full_name)

    def test_history_is_hidden_from_foreign_requester(self) -> None:
        """ST-12. Чужую историю заявитель не получает."""
        ticket_id = self.make_ticket()

        self.assertIsNone(data.get_ticket_history(self.other_requester, ticket_id))

    def test_cancelled_status_is_removed_everywhere(self) -> None:
        """ST-13. Статус CANCELLED / «Отменена» отсутствует в коде и в фильтрах."""
        self.assertEqual(
            {status.value for status in TicketStatus},
            {"NEW", "IN_PROGRESS", "RESOLVED", "CLOSED", "REJECTED"},
        )
        self.assertEqual(set(data.STATUS_LABELS), set(TicketStatus))
        self.assertNotIn("Отменена", data.STATUS_LABELS.values())
        self.assertEqual(set(ALLOWED_TRANSITIONS), set(TicketStatus))

        for status in TicketStatus:
            self.make_ticket(status=status)
        options = data.get_filter_options(self.admin)
        self.assertEqual(len(options.statuses), 5)
        self.assertNotIn("Отменена", options.statuses)

    def test_one_history_row_per_transition_and_none_after_restart(self) -> None:
        """ST-14. Одна строка истории на переход; перезапуск дублей не создаёт."""
        ticket_id = self.make_ticket()
        data.change_ticket_status_ui(self.admin, ticket_id, "IN_PROGRESS")
        data.change_ticket_status_ui(self.admin, ticket_id, "RESOLVED")
        self.assertEqual(len(self.history_of(ticket_id)), 2)

        data.ensure_admin()
        data.ensure_admin()

        history = self.history_of(ticket_id)
        self.assertEqual(len(history), 2)
        self.assertEqual(
            [(row.from_status, row.to_status) for row in history],
            [
                (TicketStatus.NEW, TicketStatus.IN_PROGRESS),
                (TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED),
            ],
        )


if __name__ == "__main__":
    unittest.main()
