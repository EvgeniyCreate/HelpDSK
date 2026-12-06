"""Тесты признака просрочки и фильтра «Просроченные»."""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT_DIR: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "backend"))
sys.path.insert(0, str(ROOT_DIR / "frontend"))

import data  # noqa: E402
from database import Base  # noqa: E402
from models import Ticket, TicketStatus, User, UserRole  # noqa: E402
from services import get_tickets_for_user  # noqa: E402


def utc_now() -> datetime:
    """Возвращает текущее наивное время UTC для тестовых данных."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def make_ticket(
    number: str,
    status: TicketStatus,
    due_at: datetime | None,
) -> Ticket:
    """Создаёт несохранённую заявку с заданным статусом и сроком."""
    return Ticket(
        ticket_number=number,
        title=f"Заявка {number}",
        requester_id=1,
        status=status,
        created_at=utc_now() - timedelta(days=2),
        due_at=due_at,
    )


class OverdueFlagTests(unittest.TestCase):
    """Проверяет вычисляемый признак просрочки."""

    def test_open_ticket_with_past_due_is_overdue(self) -> None:
        """Новая заявка с прошедшим сроком считается просроченной."""
        ticket = make_ticket("1", TicketStatus.NEW, utc_now() - timedelta(hours=1))
        self.assertTrue(ticket.is_overdue)

    def test_open_ticket_with_future_due_is_not_overdue(self) -> None:
        """Заявка со сроком в будущем не просрочена."""
        ticket = make_ticket(
            "2", TicketStatus.IN_PROGRESS, utc_now() + timedelta(hours=1)
        )
        self.assertFalse(ticket.is_overdue)

    def test_terminal_and_resolved_tickets_are_never_overdue(self) -> None:
        """Решённая, закрытая и отклонённая заявки не считаются просроченными."""
        due_at = utc_now() - timedelta(days=1)
        for status in (
            TicketStatus.RESOLVED,
            TicketStatus.CLOSED,
            TicketStatus.REJECTED,
        ):
            with self.subTest(status=status):
                ticket = make_ticket("3", status, due_at)
                self.assertFalse(ticket.is_overdue)

    def test_ticket_without_due_is_not_overdue(self) -> None:
        """Заявка без планируемой даты не считается просроченной."""
        ticket = make_ticket("4", TicketStatus.NEW, None)
        self.assertFalse(ticket.is_overdue)


class OverdueFilterTests(unittest.TestCase):
    """Проверяет попадание заявок под фильтр «Просроченные»."""

    def test_resolution_filter_matches_only_resolution_overdue_tickets(self) -> None:
        """Фильтр выполнения исключает просроченные только на принятии."""
        past_due = utc_now() - timedelta(hours=1)
        accept_overdue = Ticket(
            ticket_number="accept",
            title="Просрочена на принятии",
            requester_id=1,
            status=TicketStatus.NEW,
            created_at=utc_now(),
            accept_due_at=past_due,
        )
        resolve_overdue = Ticket(
            ticket_number="resolve",
            title="Просрочена на выполнении",
            requester_id=1,
            status=TicketStatus.IN_PROGRESS,
            created_at=utc_now(),
            resolve_due_at=past_due,
        )
        filters = data.TicketFilters(resolve_overdue_only=True)

        self.assertTrue(filters.is_active())
        self.assertFalse(data._matches_filters(accept_overdue, filters))
        self.assertTrue(data._matches_filters(resolve_overdue, filters))

    def test_filter_matches_only_overdue_tickets(self) -> None:
        """При включённом фильтре остаются только просроченные заявки."""
        overdue = make_ticket("1", TicketStatus.NEW, utc_now() - timedelta(hours=1))
        future = make_ticket("2", TicketStatus.NEW, utc_now() + timedelta(hours=1))
        filters = data.TicketFilters(overdue_only=True)

        self.assertTrue(data._matches_filters(overdue, filters))
        self.assertFalse(data._matches_filters(future, filters))

    def test_filter_is_inactive_by_default(self) -> None:
        """По умолчанию фильтр выключен и не влияет на список."""
        ticket = make_ticket("1", TicketStatus.NEW, utc_now() + timedelta(hours=1))
        filters = data.TicketFilters()

        self.assertFalse(filters.is_active())
        self.assertTrue(data._matches_filters(ticket, filters))

    def test_filter_marks_filters_as_active(self) -> None:
        """Включённый фильтр считается активным."""
        self.assertTrue(data.TicketFilters(overdue_only=True).is_active())
        self.assertTrue(data.TicketFilters(resolve_overdue_only=True).is_active())

    def test_service_filter_returns_only_overdue_requester_tickets(self) -> None:
        """Сервисный фильтр учитывает срок, статус и роль заявителя."""
        engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)

        with sessions() as db:
            requester = User(
                full_name="Заявитель",
                email="requester@example.com",
                password_hash="hash",
                role=UserRole.REQUESTER,
            )
            other = User(
                full_name="Другой",
                email="other@example.com",
                password_hash="hash",
                role=UserRole.REQUESTER,
            )
            db.add_all([requester, other])
            db.commit()

            past = utc_now() - timedelta(hours=1)
            future = utc_now() + timedelta(hours=1)
            db.add_all(
                [
                    Ticket(
                        ticket_number="1",
                        title="Просроченная",
                        requester_id=requester.id,
                        status=TicketStatus.NEW,
                        created_at=utc_now(),
                        due_at=past,
                    ),
                    Ticket(
                        ticket_number="2",
                        title="В срок",
                        requester_id=requester.id,
                        status=TicketStatus.NEW,
                        created_at=utc_now(),
                        due_at=future,
                    ),
                    Ticket(
                        ticket_number="3",
                        title="Закрытая",
                        requester_id=requester.id,
                        status=TicketStatus.CLOSED,
                        created_at=utc_now(),
                        due_at=past,
                    ),
                    Ticket(
                        ticket_number="4",
                        title="Чужая",
                        requester_id=other.id,
                        status=TicketStatus.NEW,
                        created_at=utc_now(),
                        due_at=past,
                    ),
                ]
            )
            db.commit()

            tickets = get_tickets_for_user(db, requester, overdue_only=True)

            self.assertEqual([ticket.ticket_number for ticket in tickets], ["1"])

        engine.dispose()


if __name__ == "__main__":
    unittest.main()
