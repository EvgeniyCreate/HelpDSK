"""Тесты сроков выполнения заявок и SLA категорий."""

import sys
import unittest
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

ROOT_DIR: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "backend"))
sys.path.insert(0, str(ROOT_DIR / "frontend"))

import data  # noqa: E402
from database import Base  # noqa: E402
from models import Category, Ticket, TicketStatus, User, UserRole  # noqa: E402
from services import (
    CATEGORY_SLA_HOURS,
    DEFAULT_SLA_ACCEPT_HOURS,
    add_holiday,
    change_ticket_status,
    create_ticket,
    delete_holiday,
    recalculate_acceptance_deadlines,
    update_work_schedule,
    utc_now,
)  # noqa: E402


class TicketDeadlineTests(unittest.TestCase):
    """Проверяет расчёт due_at и стандартные сроки категорий."""

    def setUp(self) -> None:
        """Создаёт изолированную базу и заявителя для каждого теста."""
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
            db.add(requester)
            db.commit()
            self.requester_id = requester.id

    def tearDown(self) -> None:
        """Освобождает соединение с тестовой базой."""
        self.engine.dispose()

    def test_due_at_uses_category_sla(self) -> None:
        """Срок заявки равен created_at + sla_hours её категории."""
        with self.session_factory() as db:
            category = Category(name="Компьютер", sla_hours=8)
            db.add(category)
            db.commit()

            ticket = create_ticket(
                db,
                title="Не включается компьютер",
                requester_id=self.requester_id,
                category_id=category.id,
            )

            self.assertEqual(ticket.status, TicketStatus.NEW)
            self.assertIsNotNone(ticket.due_at)
            self.assertEqual(
                ticket.due_at - ticket.created_at,
                timedelta(hours=8),
            )

    def test_accept_due_without_category_uses_default(self) -> None:
        """Заявка без категории получает срок принятия по умолчанию."""
        with self.session_factory() as db:
            ticket = create_ticket(
                db,
                title="Заявка без категории",
                requester_id=self.requester_id,
            )

            self.assertEqual(
                ticket.accept_due_at - ticket.created_at,
                timedelta(hours=DEFAULT_SLA_ACCEPT_HOURS),
            )
            self.assertIsNone(ticket.resolve_due_at)

    def test_category_created_with_standard_sla(self) -> None:
        """Категория, созданная на лету, получает срок по своему имени."""
        with self.session_factory() as db:
            printer = data._get_or_create_category(db, "Принтер")
            other = data._get_or_create_category(db, "Неизвестная")
            db.commit()

            self.assertEqual(printer.sla_hours, CATEGORY_SLA_HOURS["Принтер"])
            self.assertEqual(printer.sla_hours, 24)
            self.assertEqual(other.sla_hours, 48)

    def test_category_lookup_does_not_create_duplicates(self) -> None:
        """Повторный поиск категории возвращает существующую запись."""
        with self.session_factory() as db:
            first = data._get_or_create_category(db, "Проектор")
            second = data._get_or_create_category(db, "Проектор")
            db.commit()

            self.assertEqual(first.id, second.id)
            self.assertEqual(db.query(Category).count(), 1)

    def test_sla_hours_must_be_positive(self) -> None:
        """Ограничение базы не пропускает нулевой или отрицательный SLA."""
        with self.session_factory() as db:
            db.add(Category(name="Некорректная", sla_hours=0))
            with self.assertRaises(IntegrityError):
                db.commit()

    def test_due_at_is_shown_in_local_time(self) -> None:
        """Планируемая дата форматируется в локальном часовом поясе."""
        local_timezone = timezone(timedelta(hours=5))
        due_at = datetime(2026, 11, 8, 10, 0, tzinfo=timezone.utc)

        with patch.object(data, "LOCAL_TIMEZONE", local_timezone):
            self.assertEqual(
                data._format_datetime(due_at),
                "08.11.2026, 15:00",
            )

    def test_missing_due_at_is_shown_as_dash(self) -> None:
        """Если срока нет, интерфейс показывает прочерк."""
        self.assertEqual(data._format_datetime(None), "—")

    def test_ticket_detail_keeps_acceptance_and_resolution_deadlines_separate(
        self,
    ) -> None:
        """Детали показывают оба SLA, даже когда текущий срок — выполнение."""
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        accept_due_at = now - timedelta(days=2)
        resolve_due_at = now - timedelta(days=1)
        with self.session_factory() as db:
            requester = db.get(User, self.requester_id)
            ticket = Ticket(
                ticket_number="TK-001",
                title="Тестовая заявка",
                requester_id=self.requester_id,
                status=TicketStatus.IN_PROGRESS,
                created_at=datetime(2099, 1, 1, 10, 0),
                accept_due_at=accept_due_at,
                resolve_due_at=resolve_due_at,
            )
            db.add(ticket)
            db.commit()
            ticket_id = ticket.id

            with patch.object(data, "SessionLocal", self.session_factory):
                detail = data.get_ticket_detail(requester, ticket_id)

        self.assertIsNotNone(detail)
        self.assertEqual(detail.accept_due, data._format_date(accept_due_at))
        self.assertEqual(detail.resolve_due, data._format_datetime(resolve_due_at))
        self.assertFalse(detail.is_accept_overdue)
        self.assertTrue(detail.is_resolve_overdue)

    def test_ticket_summary_counts_acceptance_and_resolution_overdue_separately(
        self,
    ) -> None:
        """Сводка считает отдельные типы просрочки."""
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        past_due = now - timedelta(hours=1)
        with self.session_factory() as db:
            requester = db.get(User, self.requester_id)
            db.add_all(
                [
                    Ticket(
                        ticket_number="TK-001",
                        title="Просрочена на принятии",
                        requester_id=self.requester_id,
                        status=TicketStatus.NEW,
                        created_at=now,
                        accept_due_at=past_due,
                    ),
                    Ticket(
                        ticket_number="TK-002",
                        title="Просрочена на выполнении",
                        requester_id=self.requester_id,
                        status=TicketStatus.IN_PROGRESS,
                        created_at=now,
                        resolve_due_at=past_due,
                    ),
                ]
            )
            db.commit()

            with patch.object(data, "SessionLocal", self.session_factory):
                summary = data.get_ticket_summary(requester)

        self.assertEqual(summary.accept_overdue, 1)
        self.assertEqual(summary.resolve_overdue, 1)

    def test_schedule_change_recalculates_open_ticket_deadline(self) -> None:
        """Изменение рабочих дней пересчитывает срок существующей заявки."""
        with self.session_factory() as db:
            update_work_schedule(
                db,
                True,
                True,
                True,
                True,
                True,
                False,
                False,
                time(9, 0),
                time(18, 0),
            )
            category = Category(name="Долгий срок", sla_accept_hours=240)
            db.add(category)
            db.commit()

            ticket = create_ticket(
                db,
                title="Заявка с длинным SLA",
                requester_id=self.requester_id,
                category_id=category.id,
            )
            old_due = ticket.accept_due_at

            update_work_schedule(
                db,
                True,
                True,
                True,
                True,
                True,
                True,
                True,
                time(9, 0),
                time(18, 0),
            )
            db.refresh(ticket)

            self.assertIsNotNone(ticket.accept_due_at)
            self.assertNotEqual(ticket.accept_due_at, old_due)
            self.assertLess(ticket.accept_due_at, old_due)

            update_work_schedule(
                db,
                True,
                True,
                True,
                True,
                True,
                False,
                False,
                time(9, 0),
                time(18, 0),
            )
            db.refresh(ticket)
            self.assertEqual(ticket.accept_due_at, old_due)

    def test_recalculate_acceptance_only_touches_new_tickets(self) -> None:
        """Пересчёт в 00:01 не трогает срок выполнения."""
        with self.session_factory() as db:
            update_work_schedule(
                db,
                True,
                True,
                True,
                True,
                True,
                False,
                False,
                time(9, 0),
                time(18, 0),
            )
            category = Category(name="Принятие", sla_accept_hours=8)
            db.add(category)
            db.commit()

            agent = User(
                full_name="Агент",
                email="agent@example.com",
                password_hash="hash",
                role=UserRole.AGENT,
            )
            db.add(agent)
            db.commit()

            new_ticket = create_ticket(
                db,
                "Новая",
                self.requester_id,
                category_id=category.id,
            )
            wrong_due = utc_now() + timedelta(days=100)
            new_ticket.accept_due_at = wrong_due
            db.commit()

            in_progress = create_ticket(
                db,
                "В работе",
                self.requester_id,
                category_id=category.id,
            )
            in_progress = change_ticket_status(
                db,
                in_progress.id,
                TicketStatus.IN_PROGRESS,
                agent.id,
            )
            old_resolve_due = in_progress.resolve_due_at

            recalculate_acceptance_deadlines(db)
            db.refresh(new_ticket)
            db.refresh(in_progress)

            self.assertNotEqual(new_ticket.accept_due_at, wrong_due)
            self.assertEqual(in_progress.resolve_due_at, old_resolve_due)

    def test_holiday_add_and_delete_recalculates_deadline(self) -> None:
        """Добавление и удаление праздника сдвигает срок заявки."""
        with self.session_factory() as db:
            update_work_schedule(
                db,
                True,
                True,
                True,
                True,
                True,
                False,
                False,
                time(9, 0),
                time(18, 0),
            )
            category = Category(name="Сутки", sla_accept_hours=24)
            db.add(category)
            db.commit()

            ticket = create_ticket(
                db,
                title="Заявка с праздником",
                requester_id=self.requester_id,
                category_id=category.id,
            )
            old_due = ticket.accept_due_at

            holiday_date = (utc_now() + timedelta(days=1)).date()
            while holiday_date.weekday() >= 5:
                holiday_date += timedelta(days=1)

            holiday = add_holiday(db, holiday_date, "Тестовый праздник")
            db.refresh(ticket)
            holiday_due = ticket.accept_due_at

            self.assertGreater(holiday_due, old_due)

            delete_holiday(db, holiday.id)
            db.refresh(ticket)

            self.assertEqual(ticket.accept_due_at, old_due)


if __name__ == "__main__":
    unittest.main()
