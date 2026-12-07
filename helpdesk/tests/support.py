"""
Общие фикстуры автотестов Helpdesk.

Два базовых класса:

* ``SqliteTestCase`` — SQLite в памяти, для логики и доступа к данным;
* ``PostgresTestCase`` — отдельная база ``helpdesk_test`` для проверок,
  которые зависят от PostgreSQL (триггер цепочки статусов, enum, поиск).

В обоих случаях ``SessionLocal`` и ``engine`` слоя данных подменяются на
тестовые, рабочая база ``helpdesk`` не затрагивается.
"""

import os
import sys
import unittest
from datetime import datetime, time
from pathlib import Path
from typing import Optional
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT_DIR: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "backend"))
sys.path.insert(0, str(ROOT_DIR / "frontend"))
sys.path.insert(0, str(ROOT_DIR))

from database import Base  # noqa: E402
from frontend import data  # noqa: E402
from models import (  # noqa: E402
    Location,
    StatusHistory,
    Ticket,
    TicketStatus,
    User,
    UserRole,
    WorkSchedule,
)
from services import change_ticket_status  # noqa: E402

DEFAULT_ADMIN_EMAIL: str = os.getenv("ADMIN_EMAIL", "admin@helpdesk.local")

# Подключение к тестовой PostgreSQL. Рабочая база helpdesk здесь не используется.
TEST_DATABASE_URL: str = os.getenv(
    "HELPDESK_TEST_DATABASE_URL",
    "postgresql+psycopg2://helpdesk:helpdesk_secret@localhost:5432/helpdesk_test",
)

_ALL_TABLES: str = (
    "ticket_messages, status_history, tickets, holidays, work_schedule, "
    "locations, categories, users"
)

# Результат подготовки PostgreSQL: (engine, причина пропуска).
_postgres_state: Optional[tuple[Optional[Engine], str]] = None


def _prepare_postgres() -> tuple[Optional[Engine], str]:
    """
    Готовит тестовую PostgreSQL один раз за запуск.

    Создаёт базу, если её нет, и применяет backend/init.sql к пустой базе.
    Если PostgreSQL недоступна, возвращает причину, и тесты пропускаются.
    """
    global _postgres_state
    if _postgres_state is not None:
        return _postgres_state

    url = make_url(TEST_DATABASE_URL)
    if not (url.database or "").endswith("_test"):
        _postgres_state = (
            None,
            "Имя тестовой базы должно оканчиваться на _test, "
            "чтобы случайно не очистить рабочую",
        )
        return _postgres_state

    try:
        engine = create_engine(url)
        try:
            engine.connect().close()
        except SQLAlchemyError:
            engine.dispose()
            admin_engine = create_engine(
                url.set(database="postgres"), isolation_level="AUTOCOMMIT"
            )
            with admin_engine.connect() as conn:
                conn.execute(text(f'CREATE DATABASE "{url.database}"'))
            admin_engine.dispose()
            engine = create_engine(url)

        with engine.connect() as conn:
            has_schema: bool = conn.execute(
                text("SELECT to_regclass('public.tickets') IS NOT NULL")
            ).scalar_one()
        if not has_schema:
            init_sql: str = (ROOT_DIR / "backend" / "init.sql").read_text("utf-8")
            raw = engine.raw_connection()
            try:
                with raw.cursor() as cursor:
                    cursor.execute(init_sql)
                raw.commit()
            finally:
                raw.close()
    except SQLAlchemyError as exc:
        _postgres_state = (
            None,
            f"PostgreSQL недоступна ({type(exc).__name__}); "
            "запустите docker compose up -d db",
        )
        return _postgres_state

    _postgres_state = (engine, "")
    return _postgres_state


class _DataTestCase(unittest.TestCase):
    """Общая часть: подмена слоя данных, пользователи и фабрики заявок."""

    engine: Engine

    def _make_engine(self) -> Engine:
        """Возвращает движок тестовой базы."""
        raise NotImplementedError

    def _cleanup(self) -> None:
        """Освобождает тестовую базу после теста."""
        raise NotImplementedError

    def setUp(self) -> None:
        """Подменяет сессии слоя данных и создаёт пользователей всех ролей."""
        self.engine = self._make_engine()
        self.session_factory = sessionmaker(bind=self.engine)
        for name in ("SessionLocal", "engine"):
            replacement = (
                self.session_factory if name == "SessionLocal" else self.engine
            )
            patcher = patch.object(data, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self._cleanup)

        self.requester = self.add_user("Анна Заявитель", "anna@example.com")
        self.other_requester = self.add_user("Олег Заявитель", "oleg@example.com")
        self.agent = self.add_user("Агент А", "agent.a@example.com", UserRole.AGENT)
        self.other_agent = self.add_user(
            "Агент Б", "agent.b@example.com", UserRole.AGENT
        )
        self.admin = self.add_user("Администратор", "boss@example.com", UserRole.ADMIN)
        with self.session_factory() as db:
            db.add(WorkSchedule(work_start=time(9, 0), work_end=time(18, 0)))
            db.commit()

    # --- пользователи и заявки ---

    def add_user(
        self,
        full_name: str,
        email: str,
        role: UserRole = UserRole.REQUESTER,
    ) -> User:
        """Создаёт пользователя и возвращает отсоединённую копию."""
        with self.session_factory() as db:
            user = User(
                full_name=full_name,
                email=email,
                password_hash="hash",
                role=role,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            db.expunge(user)
            return user

    def make_ticket(
        self,
        requester: Optional[User] = None,
        status: TicketStatus = TicketStatus.NEW,
        agent: Optional[User] = None,
        title: str = "Не работает принтер",
        description: str = "Не печатает",
        created_at: Optional[datetime] = None,
        location: Optional[str] = None,
    ) -> int:
        """Вставляет заявку напрямую в БД и возвращает её id."""
        requester = requester or self.requester
        with self.session_factory() as db:
            location_id: Optional[int] = None
            if location is not None:
                loc = db.query(Location).filter(Location.name == location).first()
                if loc is None:
                    loc = Location(name=location, is_custom=False)
                    db.add(loc)
                    db.flush()
                location_id = loc.id
            count: int = db.query(Ticket).count()
            ticket = Ticket(
                ticket_number=f"TK-{count + 1:03d}",
                title=title,
                description=description,
                requester_id=requester.id,
                agent_id=agent.id if agent else None,
                location_id=location_id,
                status=status,
                created_at=created_at or datetime(2020, 1, 1, 10, 0),
            )
            db.add(ticket)
            db.commit()
            return ticket.id

    def move(self, ticket_id: int, by: User, *statuses: TicketStatus) -> None:
        """Проводит заявку по цепочке статусов через сервис."""
        for status in statuses:
            with self.session_factory() as db:
                change_ticket_status(db, ticket_id, status, by.id)

    def status_of(self, ticket_id: int) -> TicketStatus:
        """Читает актуальный статус заявки из БД."""
        with self.session_factory() as db:
            return db.get(Ticket, ticket_id).status

    def agent_of(self, ticket_id: int) -> Optional[int]:
        """Читает исполнителя заявки из БД."""
        with self.session_factory() as db:
            return db.get(Ticket, ticket_id).agent_id

    def history_of(self, ticket_id: int) -> list[StatusHistory]:
        """Читает записи журнала статусов заявки по порядку добавления."""
        with self.session_factory() as db:
            rows = (
                db.query(StatusHistory)
                .filter(StatusHistory.ticket_id == ticket_id)
                .order_by(StatusHistory.id)
                .all()
            )
            db.expunge_all()
            return rows


class SqliteTestCase(_DataTestCase):
    """База SQLite в памяти, отдельная для каждого теста."""

    def _make_engine(self) -> Engine:
        """Создаёт схему из ORM-моделей в памяти."""
        engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        return engine

    def _cleanup(self) -> None:
        """Освобождает соединение с базой в памяти."""
        self.engine.dispose()


class PostgresTestCase(_DataTestCase):
    """Тестовая PostgreSQL: схема из init.sql, очистка до и после теста."""

    @classmethod
    def setUpClass(cls) -> None:
        """Пропускает набор, если тестовая PostgreSQL недоступна."""
        engine, reason = _prepare_postgres()
        if engine is None:
            raise unittest.SkipTest(reason)
        cls._pg_engine = engine

    def _truncate(self) -> None:
        """Очищает все таблицы тестовой базы."""
        with self._pg_engine.begin() as conn:
            conn.execute(text(f"TRUNCATE {_ALL_TABLES} RESTART IDENTITY CASCADE"))

    def _make_engine(self) -> Engine:
        """Возвращает общий движок и очищает базу перед тестом."""
        self._truncate()
        return self._pg_engine

    def _cleanup(self) -> None:
        """Очищает базу после теста, чтобы не оставлять записей."""
        self._truncate()
