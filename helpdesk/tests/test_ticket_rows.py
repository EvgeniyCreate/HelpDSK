"""Проверки разметки строк списка заявок."""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT_DIR: Path = Path(__file__).resolve().parents[1]
FRONTEND_DIR: Path = ROOT_DIR / "frontend"
if str(FRONTEND_DIR) not in sys.path:
    sys.path.insert(0, str(FRONTEND_DIR))

from components.tables import staff_rows, user_rows  # noqa: E402
import data as frontend_data  # noqa: E402
from data import TicketRow  # noqa: E402
from models import Ticket, TicketStatus  # noqa: E402


class TicketRowsTests(unittest.TestCase):
    """Проверяет отображение отметки о просрочке в списках заявок."""

    def make_row(
        self,
        is_accept_overdue: bool = False,
        is_resolve_overdue: bool = False,
        resolve_due: str = "—",
        status: str = "Новая",
        due: str | None = None,
    ) -> TicketRow:
        """Создаёт строку заявки для проверки разметки."""
        return TicketRow(
            ticket_id=1,
            number="1",
            date="15.11.2026",
            due=due or "16.11.2026, 14:30",
            accept_due="16.11.2026, 14:30",
            resolve_due=resolve_due,
            status=status,
            status_css="",
            device="Ноутбук",
            category="Компьютер",
            location="101",
            comment="Не включается",
            sender="Пользователь",
            agent="—",
            rejection_reason="—",
            is_accept_overdue=is_accept_overdue,
            is_resolve_overdue=is_resolve_overdue,
        )

    def test_accept_overdue_mark_is_rendered_for_both_roles(self) -> None:
        """Просрочка принятия получает соответствующую отметку в списке."""
        for render_rows in (user_rows, staff_rows):
            with self.subTest(render_rows=render_rows.__name__):
                markup = render_rows([self.make_row(is_accept_overdue=True)])

                self.assertIn("Просрочено принятие", markup)
                self.assertIn('class="pill overdue-mark"', markup)
                self.assertIn('title="Принять до: 16.11.2026, 14:30"', markup)
                self.assertNotIn("Просрочено выполнение", markup)

    def test_resolve_overdue_mark_is_rendered_for_both_roles(self) -> None:
        """Просрочка выполнения получает отдельную отметку в списке."""
        row = self.make_row(
            is_resolve_overdue=True,
            resolve_due="18.11.2026, 10:00",
        )
        for render_rows in (user_rows, staff_rows):
            with self.subTest(render_rows=render_rows.__name__):
                markup = render_rows([row])

                self.assertIn("Просрочено выполнение", markup)
                self.assertIn('title="Выполнить до: 18.11.2026, 10:00"', markup)
                self.assertNotIn("Просрочено принятие", markup)

    def test_overdue_mark_is_omitted_for_on_time_ticket(self) -> None:
        """Для непросроченной заявки отметка не отображается."""
        for render_rows in (user_rows, staff_rows):
            with self.subTest(render_rows=render_rows.__name__):
                markup = render_rows([self.make_row()])

                self.assertNotIn("Просрочено принятие", markup)
                self.assertNotIn("Просрочено выполнение", markup)

    def test_deadline_column_shows_acceptance_for_new_ticket(self) -> None:
        """Для новой заявки один столбец показывает срок принятия."""
        row = self.make_row(status="Новая")

        for render_rows in (user_rows, staff_rows):
            with self.subTest(render_rows=render_rows.__name__):
                markup = render_rows([row])

                self.assertEqual(markup.count('data-l="Срок"'), 1)
                self.assertNotIn('data-l="Принять до"', markup)
                self.assertNotIn('data-l="Выполнить до"', markup)
                self.assertIn("Принять до", markup)
                self.assertIn("16.11.2026, 14:30", markup)

    def test_deadline_column_shows_resolution_for_in_progress_ticket(self) -> None:
        """После принятия тот же столбец показывает срок выполнения."""
        row = self.make_row(
            status="В работе",
            resolve_due="18.11.2026, 10:00",
            due="18.11.2026, 10:00",
        )

        for render_rows in (user_rows, staff_rows):
            with self.subTest(render_rows=render_rows.__name__):
                markup = render_rows([row])

                self.assertEqual(markup.count('data-l="Срок"'), 1)
                self.assertIn("Выполнить до", markup)
                self.assertIn("18.11.2026, 10:00", markup)

    def test_deadline_column_shows_last_deadline_for_completed_ticket(self) -> None:
        """У завершённой заявки остаётся последний известный срок."""
        row = self.make_row(
            status="Закрыта",
            resolve_due="18.11.2026, 10:00",
            due="—",
        )

        for render_rows in (user_rows, staff_rows):
            with self.subTest(render_rows=render_rows.__name__):
                markup = render_rows([row])

                self.assertIn("Выполнить до", markup)
                self.assertIn("18.11.2026, 10:00", markup)

    def test_acceptance_deadline_is_date_only(self) -> None:
        """Срок принятия показывается только датой, без времени."""
        accept_due_at = datetime(2099, 1, 2, 10, 0)
        ticket = Ticket(
            ticket_number="TK-002",
            title="Принтер",
            requester_id=1,
            status=TicketStatus.NEW,
            created_at=datetime(2099, 1, 1, 10, 0),
            accept_due_at=accept_due_at,
        )

        row = frontend_data._to_ticket_row(ticket)

        self.assertEqual(row.accept_due, "02.01.2099")
        self.assertEqual(row.due, "02.01.2099")

    def test_ticket_row_maps_acceptance_and_resolution_deadlines(self) -> None:
        """Строка берет сроки из отдельных полей заявки."""
        accept_due_at = datetime(2099, 1, 2, 10, 0)
        resolve_due_at = datetime(2099, 1, 3, 10, 0)
        ticket = Ticket(
            ticket_number="TK-001",
            title="Ноутбук",
            requester_id=1,
            status=TicketStatus.NEW,
            created_at=datetime(2099, 1, 1, 10, 0),
            accept_due_at=accept_due_at,
            resolve_due_at=resolve_due_at,
        )

        row = frontend_data._to_ticket_row(ticket)

        self.assertEqual(row.accept_due, frontend_data._format_date(accept_due_at))
        self.assertEqual(
            row.resolve_due,
            frontend_data._format_datetime(resolve_due_at),
        )

        ticket.resolve_due_at = None
        row = frontend_data._to_ticket_row(ticket)
        self.assertEqual(row.resolve_due, "—")


class TicketDueDateFormattingTests(unittest.TestCase):
    """Проверяет локализацию даты SLA для подсказки просрочки."""

    def test_due_date_is_formatted_in_configured_timezone(self) -> None:
        """UTC срок переводится в настроенный часовой пояс перед показом."""
        with patch.object(
            frontend_data,
            "LOCAL_TIMEZONE",
            timezone(timedelta(hours=5)),
        ):
            due_at = frontend_data._format_datetime(
                datetime(2026, 11, 16, 9, 30, tzinfo=timezone.utc)
            )

        self.assertEqual(due_at, "16.11.2026, 14:30")


if __name__ == "__main__":
    unittest.main()
