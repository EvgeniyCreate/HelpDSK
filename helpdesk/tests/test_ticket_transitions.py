"""Тесты прав на переходы решённой заявки и подписи ролей."""

import sys
import unittest
from datetime import timedelta
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT_DIR: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "backend"))
sys.path.insert(0, str(ROOT_DIR / "frontend"))

from database import Base  # noqa: E402
from models import StatusHistory, Ticket, TicketStatus, User, UserRole  # noqa: E402
from services import (  # noqa: E402
    change_ticket_status,
    confirm_resolution,
    create_ticket,
    return_to_work,
    utc_now,
)


class ResolvedTicketTransitionTests(unittest.TestCase):
    """Проверяет, кто может закрыть или вернуть решённую заявку."""

    def setUp(self) -> None:
        """Создаёт изолированную базу и пользователей трёх ролей."""
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)
        with self.session_factory() as db:
            requester = User(
                full_name="Тестовый заявитель",
                email="requester@example.com",
                password_hash="hash",
                role=UserRole.REQUESTER,
            )
            agent = User(
                full_name="Тестовый исполнитель",
                email="agent@example.com",
                password_hash="hash",
                role=UserRole.AGENT,
            )
            admin = User(
                full_name="Тестовый администратор",
                email="admin@example.com",
                password_hash="hash",
                role=UserRole.ADMIN,
            )
            db.add_all([requester, agent, admin])
            db.commit()
            self.requester_id = requester.id
            self.agent_id = agent.id
            self.admin_id = admin.id

    def tearDown(self) -> None:
        """Освобождает соединение с тестовой базой."""
        self.engine.dispose()

    def _resolved_ticket(self, db) -> Ticket:
        """Создаёт заявку и доводит её до статуса RESOLVED силами исполнителя."""
        ticket = create_ticket(db, "Тестовая заявка", self.requester_id)
        ticket = change_ticket_status(
            db, ticket.id, TicketStatus.IN_PROGRESS, self.agent_id
        )
        return change_ticket_status(db, ticket.id, TicketStatus.RESOLVED, self.agent_id)

    def test_agent_cannot_close_resolved_ticket(self) -> None:
        """Исполнитель не может закрыть решённую заявку через смену статуса."""
        with self.session_factory() as db:
            ticket = self._resolved_ticket(db)

            with self.assertRaises(ValueError):
                change_ticket_status(db, ticket.id, TicketStatus.CLOSED, self.agent_id)

            db.refresh(ticket)
            self.assertEqual(ticket.status, TicketStatus.RESOLVED)

    def test_agent_cannot_return_resolved_ticket(self) -> None:
        """Исполнитель не может вернуть решённую заявку в работу."""
        with self.session_factory() as db:
            ticket = self._resolved_ticket(db)

            with self.assertRaises(ValueError):
                change_ticket_status(
                    db,
                    ticket.id,
                    TicketStatus.IN_PROGRESS,
                    self.agent_id,
                    comment="Возврат исполнителем",
                )

            db.refresh(ticket)
            self.assertEqual(ticket.status, TicketStatus.RESOLVED)

    def test_admin_can_close_resolved_ticket(self) -> None:
        """Администратор может закрыть решённую заявку, фиксируя closed_at."""
        with self.session_factory() as db:
            ticket = self._resolved_ticket(db)

            ticket = change_ticket_status(
                db, ticket.id, TicketStatus.CLOSED, self.admin_id
            )

            self.assertEqual(ticket.status, TicketStatus.CLOSED)
            self.assertIsNotNone(ticket.closed_at)
            self.assertIsNone(ticket.auto_close_at)
            history = (
                db.query(StatusHistory)
                .filter(StatusHistory.ticket_id == ticket.id)
                .order_by(StatusHistory.id.desc())
                .first()
            )
            self.assertIsNotNone(history)
            self.assertEqual(history.changed_by, self.admin_id)

    def test_requester_confirmation_still_closes_ticket(self) -> None:
        """Подтверждение заявителем по-прежнему закрывает заявку."""
        with self.session_factory() as db:
            ticket = self._resolved_ticket(db)
            requester = db.get(User, self.requester_id)
            self.assertIsNotNone(requester)

            ticket = confirm_resolution(db, ticket.id, requester)

            self.assertEqual(ticket.status, TicketStatus.CLOSED)
            self.assertIsNotNone(ticket.closed_at)
            history = (
                db.query(StatusHistory)
                .filter(StatusHistory.ticket_id == ticket.id)
                .order_by(StatusHistory.id.desc())
                .first()
            )
            self.assertIsNotNone(history)
            self.assertEqual(history.changed_by, self.requester_id)

    def test_agent_can_still_resolve_in_progress_ticket(self) -> None:
        """Обычный переход IN_PROGRESS → RESOLVED исполнителю доступен."""
        with self.session_factory() as db:
            ticket = create_ticket(db, "Обычная заявка", self.requester_id)
            ticket = change_ticket_status(
                db, ticket.id, TicketStatus.IN_PROGRESS, self.agent_id
            )
            ticket = change_ticket_status(
                db, ticket.id, TicketStatus.RESOLVED, self.agent_id
            )

            self.assertEqual(ticket.status, TicketStatus.RESOLVED)
            self.assertIsNotNone(ticket.auto_close_at)

    def test_return_to_work_refreshes_resolution_deadline(self) -> None:
        """Повторное открытие заявки пересчитывает срок выполнения."""
        with self.session_factory() as db:
            ticket = self._resolved_ticket(db)
            ticket.resolve_due_at = utc_now() - timedelta(days=5)
            ticket.resolved_at = utc_now() - timedelta(days=5)
            db.commit()

            requester = db.get(User, self.requester_id)
            self.assertIsNotNone(requester)
            ticket = return_to_work(
                db,
                ticket.id,
                requester,
                "Проблема повторилась",
            )

            self.assertEqual(ticket.status, TicketStatus.IN_PROGRESS)
            self.assertIsNone(ticket.resolved_at)
            self.assertIsNone(ticket.auto_close_at)
            self.assertIsNotNone(ticket.resolve_due_at)
            self.assertGreater(ticket.resolve_due_at, utc_now())


if __name__ == "__main__":
    unittest.main()
