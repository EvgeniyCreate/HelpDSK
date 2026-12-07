"""Тесты действий исполнителя (сценарии AG-* плана тестирования)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import SqliteTestCase, data  # noqa: E402
from models import TicketStatus  # noqa: E402


class AgentActionsTests(SqliteTestCase):
    """Проверяет права исполнителя на приём, завершение и отклонение заявок."""

    def test_agent_has_no_free_status_change(self) -> None:
        """AG-01 (правило). Произвольную смену статуса исполнителю сервис не даёт."""
        ticket_id = self.make_ticket()

        for target in TicketStatus:
            with self.subTest(target=target.value):
                self.assertIsNone(
                    data.change_ticket_status_ui(self.agent, ticket_id, target.value)
                )
        self.assertEqual(self.status_of(ticket_id), TicketStatus.NEW)

    def test_agent_accepts_new_ticket(self) -> None:
        """AG-02. Принятие новой заявки: «В работе», исполнитель — текущий агент."""
        ticket_id = self.make_ticket()

        view = data.accept_ticket_ui(self.agent, ticket_id)

        self.assertIsNotNone(view)
        self.assertEqual(view.status, "В работе")
        self.assertEqual(view.agent_id, self.agent.id)
        self.assertEqual(view.agent, self.agent.full_name)
        self.assertEqual(len(self.history_of(ticket_id)), 1)

    def test_agent_accepts_unassigned_in_progress_ticket(self) -> None:
        """AG-03. Заявка в работе без исполнителя назначается агенту, статус прежний."""
        ticket_id = self.make_ticket(status=TicketStatus.IN_PROGRESS)

        view = data.accept_ticket_ui(self.agent, ticket_id)

        self.assertIsNotNone(view)
        self.assertEqual(view.status, "В работе")
        self.assertEqual(self.agent_of(ticket_id), self.agent.id)
        self.assertEqual(self.history_of(ticket_id), [])

    def test_agent_cannot_accept_foreign_ticket(self) -> None:
        """AG-04. Чужую заявку принять нельзя, исполнитель не меняется."""
        ticket_id = self.make_ticket(status=TicketStatus.IN_PROGRESS, agent=self.agent)

        self.assertIsNone(data.accept_ticket_ui(self.other_agent, ticket_id))
        self.assertEqual(self.agent_of(ticket_id), self.agent.id)

    def test_agent_finishes_own_ticket(self) -> None:
        """AG-05. Агент завершает свою заявку: статус «Решена», история пополнена."""
        ticket_id = self.make_ticket(status=TicketStatus.IN_PROGRESS, agent=self.agent)

        view = data.finish_ticket_ui(self.agent, ticket_id)

        self.assertIsNotNone(view)
        self.assertEqual(view.status, "Решена")
        self.assertEqual(len(self.history_of(ticket_id)), 1)

    def test_agent_cannot_finish_foreign_or_unaccepted_ticket(self) -> None:
        """AG-06. Чужую заявку и заявку без принятия завершить нельзя."""
        foreign_id = self.make_ticket(status=TicketStatus.IN_PROGRESS, agent=self.agent)
        new_id = self.make_ticket()

        self.assertIsNone(data.finish_ticket_ui(self.other_agent, foreign_id))
        self.assertIsNone(data.finish_ticket_ui(self.agent, new_id))

        self.assertEqual(self.status_of(foreign_id), TicketStatus.IN_PROGRESS)
        self.assertEqual(self.status_of(new_id), TicketStatus.NEW)

    def test_agent_rejects_new_or_own_ticket_with_reason(self) -> None:
        """AG-07. Агент отклоняет новую или свою заявку; причина и автор видны."""
        new_id = self.make_ticket()
        own_id = self.make_ticket(status=TicketStatus.IN_PROGRESS, agent=self.agent)

        for ticket_id in (new_id, own_id):
            with self.subTest(ticket_id=ticket_id):
                self.assertIsNone(data.reject_ticket_ui(self.agent, ticket_id, " "))

                view = data.reject_ticket_ui(self.agent, ticket_id, "Не наша зона")

                self.assertEqual(view.status, "Отклонена")
                self.assertEqual(view.rejection_reason, "Не наша зона")
                self.assertEqual(view.rejected_by, self.agent.full_name)

    def test_agent_cannot_reject_foreign_ticket(self) -> None:
        """AG-07. Чужую заявку агент отклонить не может."""
        ticket_id = self.make_ticket(status=TicketStatus.IN_PROGRESS, agent=self.agent)

        self.assertIsNone(data.reject_ticket_ui(self.other_agent, ticket_id, "Причина"))
        self.assertEqual(self.status_of(ticket_id), TicketStatus.IN_PROGRESS)

    def test_requester_cannot_use_agent_actions(self) -> None:
        """AG-02, AG-05, AG-07. Заявитель не принимает, не завершает, не отклоняет."""
        new_id = self.make_ticket()
        progress_id = self.make_ticket(
            status=TicketStatus.IN_PROGRESS, agent=self.agent
        )

        self.assertIsNone(data.accept_ticket_ui(self.requester, new_id))
        self.assertIsNone(data.finish_ticket_ui(self.requester, progress_id))
        self.assertIsNone(data.reject_ticket_ui(self.requester, new_id, "Причина"))
        self.assertEqual(self.status_of(new_id), TicketStatus.NEW)
        self.assertEqual(self.status_of(progress_id), TicketStatus.IN_PROGRESS)


if __name__ == "__main__":
    unittest.main()
