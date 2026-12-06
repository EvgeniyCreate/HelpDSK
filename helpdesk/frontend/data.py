"""
Слой доступа к данным для страниц Helpdesk.

Читает пользователей, заявки, сообщения и справочники из PostgreSQL,
а также идемпотентно создаёт администратора из .env и демонстрационные
данные при первом запуске. Страницы не работают с SQLAlchemy напрямую.
"""

import logging
import os
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Sequence
from zoneinfo import ZoneInfo

from sqlalchemy import func, literal_column, or_, text
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Query, Session, joinedload

# Модели backend импортируются как top-level модули: models.py использует
# `from database import Base`, поэтому папку backend нужно добавить в sys.path.
FRONTEND_DIR: Path = Path(__file__).resolve().parent
BACKEND_DIR: Path = FRONTEND_DIR.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from database import SessionLocal, engine  # noqa: E402
from models import (  # noqa: E402
    Category,
    Location,
    StatusHistory,
    Ticket,
    TicketMessage,
    TicketStatus,
    User,
    UserRole,
    ValidationError,
)
from services import (  # noqa: E402
    ALLOWED_TRANSITIONS,
    CATEGORY_SLA_HOURS,
    DEFAULT_SLA_HOURS,
    add_business_days,
    add_holiday as service_add_holiday,
    add_message_to_ticket,
    auto_close_resolved_tickets,
    change_ticket_status,
    confirm_resolution,
    create_ticket,
    delete_holiday as service_delete_holiday,
    get_chat_updates as service_get_chat_updates,
    get_holidays as service_get_holidays,
    get_work_schedule as service_get_work_schedule,
    ensure_default_holidays as service_ensure_default_holidays,
    recalculate_acceptance_deadlines,
    return_to_work,
    update_work_schedule as service_update_work_schedule,
    utc_now,
    validate_category,
    validate_location,
    validate_password,
    validate_user,
)
from security import (  # noqa: E402
    hash_password,
    is_valid_email,
    verify_password,
)

logger = logging.getLogger(__name__)

# Хеш используется для одинаковой работы проверки при неизвестном email.
_DUMMY_PASSWORD_HASH: str = hash_password("helpdesk-invalid-login")


# Часовой пояс для отображения. В БД времена хранятся в UTC.
def _local_timezone():
    """Возвращает часовой пояс из HELPDESK_TIMEZONE или системный."""
    name: str = os.getenv("HELPDESK_TIMEZONE", "").strip()
    if name:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return datetime.now().astimezone().tzinfo or timezone.utc


LOCAL_TIMEZONE = _local_timezone()

# Статус → русская подпись.
# Цепочка работы: Новая → В работе → Решена → Закрыта, плюс «Отклонена».
STATUS_LABELS: dict[TicketStatus, str] = {
    TicketStatus.NEW: "Новая",
    TicketStatus.IN_PROGRESS: "В работе",
    TicketStatus.RESOLVED: "Решена",
    TicketStatus.CLOSED: "Закрыта",
    TicketStatus.REJECTED: "Отклонена",
}

# Подпись статуса → CSS-класс бейджа.
STATUS_CLASSES: dict[str, str] = {
    "Решена": "st-r",
    "Закрыта": "st-r",
    "Отклонена": "st-o",
}

# Порядок статусов в списке: новые сверху, завершённые внизу.
STATUS_SORT_ORDER: dict[TicketStatus, int] = {
    TicketStatus.NEW: 0,
    TicketStatus.IN_PROGRESS: 1,
    TicketStatus.RESOLVED: 2,
    TicketStatus.CLOSED: 3,
    TicketStatus.REJECTED: 3,
}

# Завершённые статусы: переписка по такой заявке закрыта.
TERMINAL_STATUSES: set[TicketStatus] = {
    TicketStatus.CLOSED,
    TicketStatus.REJECTED,
}

# Категории заявок и ожидаемое время (часы) их закрытия.
# CATEGORIES: dict[TicketStatus, int] = {
#    ,
# }


def is_ticket_open(status: TicketStatus) -> bool:
    """Возвращает True, если по заявке ещё можно оставлять комментарии."""
    return status not in TERMINAL_STATUSES


# Роль → русская подпись.
ROLE_LABELS: dict[UserRole, str] = {
    UserRole.REQUESTER: "Заявитель",
    UserRole.AGENT: "Исполнитель",
    UserRole.ADMIN: "Администратор",
}

DEFAULT_ADMIN_EMAIL: str = os.getenv("ADMIN_EMAIL", "admin@helpdesk.local").casefold()


def _is_default_admin(user: User) -> bool:
    """Проверяет, является ли пользователь администратором по умолчанию."""
    return user.email.casefold() == DEFAULT_ADMIN_EMAIL


DEMO_PASSWORD: str = os.getenv("DEMO_USER_PASSWORD", "Demo12345!")


@dataclass(frozen=True)
class TicketRow:
    """Строка таблицы заявок, подготовленная для отображения."""

    ticket_id: int
    number: str
    date: str
    due: str
    accept_due: str
    resolve_due: str
    status: str
    status_css: str
    device: str
    category: str
    location: str
    comment: str
    sender: str
    agent: str
    rejection_reason: str
    unread: int = 0
    is_accept_overdue: bool = False
    is_resolve_overdue: bool = False


@dataclass(frozen=True)
class TicketSummary:
    """Количество заявок по статусам и просроченным."""

    new: int
    in_progress: int
    resolved: int
    closed: int
    rejected: int
    accept_overdue: int
    resolve_overdue: int


@dataclass(frozen=True)
class WorkScheduleView:
    """Настройки рабочего графика для админки."""

    mon: bool
    tue: bool
    wed: bool
    thu: bool
    fri: bool
    sat: bool
    sun: bool
    work_start: str
    work_end: str


@dataclass(frozen=True)
class HolidayRow:
    """Праздничный день в админке."""

    holiday_id: int
    holiday_date: str
    name: str
    is_recurring: bool = False


@dataclass
class TicketFilters:
    """Выбранные фильтры списка заявок."""

    date_from: date | None = None
    date_to: date | None = None
    status: str | None = None
    category: str | None = None
    location: str | None = None
    executor: str | None = None
    sender: str | None = None
    search: str | None = None
    overdue_only: bool = False
    resolve_overdue_only: bool = False
    sort_due: str | None = None

    def is_active(self) -> bool:
        """Возвращает True, если выбран хотя бы один фильтр."""
        return any(
            (
                self.date_from,
                self.date_to,
                self.status,
                self.category,
                self.location,
                self.executor,
                self.sender,
                self.search,
                self.overdue_only,
                self.resolve_overdue_only,
            )
        )


@dataclass(frozen=True)
class TicketFilterOptions:
    """Значения, доступные в выпадающих фильтрах списка."""

    statuses: list[str]
    categories: list[str]
    locations: list[str]
    executors: list[str]
    senders: list[str]


@dataclass(frozen=True)
class MessageRow:
    """Сообщение чата, подготовленное для отображения."""

    author: str
    role: str
    text: str
    time: str
    mine: bool


@dataclass(frozen=True)
class ChatUpdates:
    """Новые сообщения и состояние заявки для автообновления чата."""

    messages: list[MessageRow]
    last_id: int
    status: str
    unread: int


@dataclass(frozen=True)
class _TicketSeed:
    """Описание демонстрационной заявки для первичного заполнения."""

    number: str
    title: str
    description: str
    category: str
    location: str
    requester_email: str
    agent_email: str | None
    status: TicketStatus
    created_at: datetime
    rejection_reason: str | None = None
    # Срок относительно текущего момента: отрицательный — просрочен.
    due_in_days: int | None = None


# Демонстрационные пользователи, повторяющие данные дизайн-прототипа.
_DEMO_USERS: tuple[tuple[str, str, UserRole], ...] = (
    ("Анна Петрова", "anna@example.com", UserRole.REQUESTER),
    ("Дмитрий Кузнецов", "dmitry@example.com", UserRole.REQUESTER),
    ("Елена Соколова", "elena@example.com", UserRole.REQUESTER),
    ("Сергей Волков", "sergey@example.com", UserRole.REQUESTER),
    ("Ольга Николаева", "olga@example.com", UserRole.REQUESTER),
    ("Иван Смирнов", "ivan@example.com", UserRole.AGENT),
)

# Демонстрационные заявки. Номера и тексты взяты из макета.
_DEMO_TICKETS: tuple[_TicketSeed, ...] = (
    _TicketSeed(
        "TK-001",
        "Монитор Dell U2720Q",
        "Не включается после перезагрузки",
        "Компьютер",
        "Аудитория 205",
        "anna@example.com",
        "ivan@example.com",
        TicketStatus.IN_PROGRESS,
        datetime(2026, 3, 12, 10, 15),
        due_in_days=2,
    ),
    _TicketSeed(
        "TK-002",
        "Принтер HP LaserJet 1020",
        "Заменён картридж и настроен драйвер",
        "Принтер",
        "Аудитория 101",
        "anna@example.com",
        "ivan@example.com",
        TicketStatus.RESOLVED,
        datetime(2026, 3, 11, 11, 40),
        due_in_days=-1,
    ),
    _TicketSeed(
        "TK-003",
        "Ноутбук Lenovo ThinkPad X1",
        "Разбита матрица ноутбука, изображение не выводится",
        "Компьютер",
        "Аудитория 205",
        "anna@example.com",
        "ivan@example.com",
        TicketStatus.REJECTED,
        datetime(2026, 3, 10, 15, 5),
        "Ремонт нецелесообразен, предложен возврат",
        due_in_days=-3,
    ),
    _TicketSeed(
        "TK-004",
        "Роутер TP-Link Archer AX50",
        "Переустановлена прошивка и настроен Wi-Fi",
        "Другое",
        "Библиотека",
        "anna@example.com",
        "ivan@example.com",
        TicketStatus.CLOSED,
        datetime(2026, 3, 9, 9, 30),
        due_in_days=-5,
    ),
    _TicketSeed(
        "TK-005",
        "Сканер Epson Perfection V850",
        "Не распознаёт оригинал, проверяется шлейф",
        "Другое",
        "Лаборатория 3",
        "anna@example.com",
        "ivan@example.com",
        TicketStatus.IN_PROGRESS,
        datetime(2026, 3, 8, 14, 20),
        due_in_days=-2,
    ),
    _TicketSeed(
        "TK-006",
        "Принтер HP LaserJet 1020",
        "Печатает пустые страницы",
        "Принтер",
        "Аудитория 101",
        "dmitry@example.com",
        None,
        TicketStatus.NEW,
        datetime(2026, 3, 11, 16, 10),
        due_in_days=-1,
    ),
    _TicketSeed(
        "TK-007",
        "Ноутбук Lenovo ThinkPad X1",
        "Не включается, неисправность матрицы",
        "Компьютер",
        "Аудитория 205",
        "elena@example.com",
        None,
        TicketStatus.REJECTED,
        datetime(2026, 3, 10, 12, 0),
        "Ремонт нецелесообразен, предложен возврат",
        due_in_days=-4,
    ),
    _TicketSeed(
        "TK-008",
        "Роутер TP-Link Archer AX50",
        "Не подключается к Wi-Fi",
        "Другое",
        "Библиотека",
        "sergey@example.com",
        None,
        TicketStatus.NEW,
        datetime(2026, 3, 9, 13, 45),
        due_in_days=3,
    ),
    _TicketSeed(
        "TK-009",
        "Сканер Epson Perfection V850",
        "Не распознаёт оригинал",
        "Другое",
        "Лаборатория 3",
        "olga@example.com",
        None,
        TicketStatus.NEW,
        datetime(2026, 3, 8, 16, 0),
        due_in_days=-6,
    ),
)

# Демонстрационный диалог по заявке TK-001.
_DEMO_MESSAGES: tuple[tuple[str, str, datetime], ...] = (
    (
        "admin@helpdesk.local",
        "Здравствуйте! Пишите сюда по любым вопросам о заявках.",
        datetime(2026, 3, 12, 9, 0),
    ),
    (
        "anna@example.com",
        "Подскажите, когда посмотрят монитор из заявки №1?",
        datetime(2026, 3, 12, 9, 12),
    ),
    (
        "ivan@example.com",
        "Зайду сегодня после обеда, кабинет 214.",
        datetime(2026, 3, 12, 9, 20),
    ),
    (
        "anna@example.com",
        "Отлично, спасибо! Буду на месте.",
        datetime(2026, 3, 12, 9, 24),
    ),
)


def _to_local(value: datetime | None) -> datetime | None:
    """Переводит время из UTC (как оно хранится в БД) в часовой пояс показа."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(LOCAL_TIMEZONE)


def _format_date(value: datetime | None) -> str:
    """Форматирует дату в виде ДД.ММ.ГГГГ в местном часовом поясе."""
    local = _to_local(value)
    return local.strftime("%d.%m.%Y") if local else "—"


def _format_datetime(value: datetime | None) -> str:
    """Форматирует дату и время в виде ДД.ММ.ГГГГ, ЧЧ:ММ по местному времени."""
    local = _to_local(value)
    return local.strftime("%d.%m.%Y, %H:%M") if local else "—"


def _business_days_until(db: Session, start: datetime, deadline: datetime) -> int:
    """Считает рабочие даты до срока по календарю, используемому сервисом."""
    calendar_days = (deadline.date() - start.date()).days
    if calendar_days <= 0:
        return 0

    low = 0
    high = calendar_days
    while low < high:
        days = (low + high + 1) // 2
        candidate = add_business_days(db, start, days)
        if candidate.date() <= deadline.date():
            low = days
        else:
            high = days - 1
    return low


def get_user_by_id(user_id: int) -> User | None:
    """Возвращает пользователя по ID для восстановления авторизованной сессии."""
    if user_id < 1:
        return None
    with SessionLocal() as db:
        return db.query(User).filter(User.id == user_id).first()


def authenticate_user(email: str, password: str) -> User | None:
    """Проверяет email и пароль, возвращая пользователя только при успехе."""
    if not is_valid_email(email):
        return None
    normalized_email: str = email.strip().casefold()
    with SessionLocal() as db:
        user: User | None = (
            db.query(User).filter(func.lower(User.email) == normalized_email).first()
        )
        stored_hash: str = user.password_hash if user else _DUMMY_PASSWORD_HASH
        password_is_valid: bool = verify_password(password, stored_hash)
        return user if user is not None and password_is_valid else None


def get_tickets(
    user: User,
    filters: TicketFilters | None = None,
    read_state: dict[int, int] | None = None,
) -> list[TicketRow]:
    """
    Читает заявки с учётом роли пользователя, фильтров и непрочитанных.

    Заявитель видит только свои заявки, исполнитель и администратор — все.
    Новые заявки идут сверху, завершённые — в конце списка.
    """
    with SessionLocal() as db:
        query = db.query(Ticket).options(
            joinedload(Ticket.requester),
            joinedload(Ticket.agent),
            joinedload(Ticket.category),
            joinedload(Ticket.location),
        )
        if user.role == UserRole.REQUESTER:
            query = query.filter(Ticket.requester_id == user.id)
        if filters is not None and filters.search:
            query = _apply_search(db, query, filters.search)
        tickets: list[Ticket] = query.all()
        if filters is not None:
            tickets = [
                ticket for ticket in tickets if _matches_filters(ticket, filters)
            ]
        if not tickets:
            return []

        grouped: dict[int, list[tuple[int, int, str]]] = {}
        rows = (
            db.query(
                TicketMessage.ticket_id,
                TicketMessage.id,
                TicketMessage.author_id,
                TicketMessage.content,
            )
            .filter(TicketMessage.ticket_id.in_([t.id for t in tickets]))
            .all()
        )
        for ticket_id, message_id, author_id, content in rows:
            grouped.setdefault(ticket_id, []).append((message_id, author_id, content))

        if filters is not None and filters.sort_due in ("asc", "desc"):
            descending: bool = filters.sort_due == "desc"

            def due_value(ticket: Ticket) -> datetime | None:
                """Актуальный срок; для завершённых — последний известный."""
                return ticket.due_at or ticket.resolve_due_at or ticket.accept_due_at

            tickets.sort(
                key=lambda ticket: (
                    due_value(ticket) is None,
                    (
                        -due_value(ticket).timestamp()
                        if descending and due_value(ticket)
                        else (due_value(ticket).timestamp() if due_value(ticket) else 0)
                    ),
                )
            )
        else:
            # Сортируем по статусу, внутри группы — от новых к старым.
            tickets.sort(
                key=lambda ticket: (
                    STATUS_SORT_ORDER.get(ticket.status, 99),
                    -(ticket.created_at.timestamp() if ticket.created_at else 0),
                )
            )

        state: dict[int, int] = read_state or {}
        return [
            _to_ticket_row(
                ticket,
                _unread_count(ticket, user, grouped.get(ticket.id, []), state),
            )
            for ticket in tickets
        ]


def get_ticket_summary(user: User) -> TicketSummary:
    """
    Считает количество заявок по статусам и просроченным.

    Args:
        user: текущий пользователь. Заявитель видит только свои заявки,
            исполнитель и администратор — все.

    Returns:
        Сводка с количеством по каждому статусу и просроченным.
    """
    with SessionLocal() as db:
        status_query = db.query(Ticket.status, func.count(Ticket.id))
        accept_overdue_query = db.query(func.count(Ticket.id)).filter(
            Ticket.accept_due_at < utc_now(),
            Ticket.status == TicketStatus.NEW,
        )
        resolve_overdue_query = db.query(func.count(Ticket.id)).filter(
            Ticket.resolve_due_at < utc_now(),
            Ticket.status == TicketStatus.IN_PROGRESS,
        )
        if user.role == UserRole.REQUESTER:
            status_query = status_query.filter(Ticket.requester_id == user.id)
            accept_overdue_query = accept_overdue_query.filter(
                Ticket.requester_id == user.id
            )
            resolve_overdue_query = resolve_overdue_query.filter(
                Ticket.requester_id == user.id
            )

        counts: dict[TicketStatus, int] = {
            status: count
            for status, count in status_query.group_by(Ticket.status).all()
        }
        accept_overdue: int = accept_overdue_query.scalar() or 0
        resolve_overdue: int = resolve_overdue_query.scalar() or 0

    return TicketSummary(
        new=counts.get(TicketStatus.NEW, 0),
        in_progress=counts.get(TicketStatus.IN_PROGRESS, 0),
        resolved=counts.get(TicketStatus.RESOLVED, 0),
        closed=counts.get(TicketStatus.CLOSED, 0),
        rejected=counts.get(TicketStatus.REJECTED, 0),
        accept_overdue=accept_overdue,
        resolve_overdue=resolve_overdue,
    )


def get_filter_options(user: User) -> TicketFilterOptions:
    """Собирает уникальные значения колонок для выпадающих фильтров."""
    with SessionLocal() as db:
        query = db.query(Ticket).options(
            joinedload(Ticket.requester),
            joinedload(Ticket.agent),
            joinedload(Ticket.category),
            joinedload(Ticket.location),
        )
        if user.role == UserRole.REQUESTER:
            query = query.filter(Ticket.requester_id == user.id)
        tickets: list[Ticket] = query.all()

    labels: set[str] = {
        STATUS_LABELS.get(ticket.status, ticket.status.value) for ticket in tickets
    }
    status_order: list[str] = [
        STATUS_LABELS[status]
        for status in (
            TicketStatus.NEW,
            TicketStatus.IN_PROGRESS,
            TicketStatus.RESOLVED,
            TicketStatus.CLOSED,
            TicketStatus.REJECTED,
        )
        if STATUS_LABELS[status] in labels
    ]
    return TicketFilterOptions(
        statuses=status_order,
        categories=sorted(
            {ticket.category.name if ticket.category else "—" for ticket in tickets}
        ),
        locations=sorted(
            {ticket.location.name if ticket.location else "—" for ticket in tickets}
        ),
        executors=sorted(
            {
                ticket.agent.full_name if ticket.agent else "Не назначен"
                for ticket in tickets
            }
        ),
        senders=sorted(
            {
                ticket.requester.full_name if ticket.requester else "—"
                for ticket in tickets
            }
        ),
    )


def _apply_search(db: Session, query: Query, search: str) -> Query:
    """
    Добавляет в запрос полнотекстовый поиск PostgreSQL.

    Полнотекстовый поиск с конфигурацией russian учитывает словоформы,
    а pg_trgm — опечатки и неточные совпадения. Поиск идёт по теме,
    описанию и сообщениям заявки.
    """
    needle: str = search.strip()
    if not needle:
        return query

    regconfig = literal_column("'russian'::regconfig")
    tsquery = func.websearch_to_tsquery(regconfig, needle)
    pattern: str = f"%{needle}%"
    ticket_vector = func.to_tsvector(
        regconfig,
        func.coalesce(Ticket.title, "") + " " + func.coalesce(Ticket.description, ""),
    )
    message_matches = (
        db.query(TicketMessage.id)
        .filter(
            TicketMessage.ticket_id == Ticket.id,
            or_(
                func.to_tsvector(regconfig, TicketMessage.content).op("@@")(tsquery),
                TicketMessage.content.ilike(pattern),
                func.word_similarity(needle, TicketMessage.content) > 0.4,
            ),
        )
        .exists()
    )
    return query.filter(
        or_(
            ticket_vector.op("@@")(tsquery),
            Ticket.title.ilike(pattern),
            Ticket.description.ilike(pattern),
            func.word_similarity(needle, Ticket.title) > 0.4,
            func.word_similarity(needle, Ticket.description) > 0.4,
            message_matches,
        )
    )


def _matches_filters(ticket: Ticket, filters: TicketFilters) -> bool:
    """Проверяет, попадает ли заявка под выбранные фильтры."""
    if filters.overdue_only and not ticket.is_accept_overdue:
        return False
    if filters.resolve_overdue_only and not ticket.is_resolve_overdue:
        return False

    created: date | None = ticket.created_at.date() if ticket.created_at else None
    if filters.date_from and (created is None or created < filters.date_from):
        return False
    if filters.date_to and (created is None or created > filters.date_to):
        return False

    status_label: str = STATUS_LABELS.get(ticket.status, ticket.status.value)
    if filters.status and status_label != filters.status:
        return False

    category: str = ticket.category.name if ticket.category else "—"
    if filters.category and category != filters.category:
        return False

    location: str = ticket.location.name if ticket.location else "—"
    if filters.location and location != filters.location:
        return False

    executor: str = ticket.agent.full_name if ticket.agent else "Не назначен"
    if filters.executor and executor != filters.executor:
        return False
    sender: str = ticket.requester.full_name if ticket.requester else "—"
    if filters.sender and sender != filters.sender:
        return False
    return True


def _unread_count(
    ticket: Ticket,
    user: User,
    messages: list[tuple[int, int, str]],
    read_state: dict[int, int],
) -> int:
    """Считает новые сообщения других участников с последнего открытия."""
    last_read: int = read_state.get(ticket.id, 0)
    return sum(
        1
        for message_id, author_id, _ in messages
        if author_id != user.id and message_id > last_read
    )


def _to_ticket_row(ticket: Ticket, unread: int = 0) -> TicketRow:
    """Преобразует ORM-заявку в строку таблицы."""
    status_label: str = STATUS_LABELS.get(ticket.status, ticket.status.value)
    accept_due: str = _format_date(ticket.accept_due_at)
    resolve_due: str = _format_datetime(ticket.resolve_due_at)
    if status_label == "Новая":
        due: str = accept_due
    elif status_label == "В работе":
        due = resolve_due
    else:
        due = resolve_due if resolve_due != "—" else accept_due
    return TicketRow(
        ticket_id=ticket.id,
        number=ticket.ticket_number,
        date=_format_date(ticket.created_at),
        due=due,
        accept_due=accept_due,
        resolve_due=resolve_due,
        status=status_label,
        status_css=STATUS_CLASSES.get(status_label, ""),
        device=ticket.title,
        category=ticket.category.name if ticket.category else "—",
        location=ticket.location.name if ticket.location else "—",
        comment=ticket.description or "—",
        sender=ticket.requester.full_name if ticket.requester else "—",
        agent=ticket.agent.full_name if ticket.agent else "Не назначен",
        rejection_reason=ticket.rejection_reason or "—",
        unread=unread,
        is_accept_overdue=ticket.is_accept_overdue,
        is_resolve_overdue=ticket.is_resolve_overdue,
    )


@dataclass(frozen=True)
class TicketHistoryRow:
    """Запись истории статусов заявки."""

    from_status: str
    to_status: str
    changed_by: str
    role: str
    changed_at: str
    is_creation: bool = False


@dataclass(frozen=True)
class TicketView:
    """Детальная информация о заявке с диалогом."""

    ticket_id: int
    number: str
    date: str
    planned_completion: str
    accept_due: str
    resolve_due: str
    status: str
    status_css: str
    device: str
    category: str
    comment: str
    sender: str
    agent: str
    rejection_reason: str
    agent_id: int | None = None
    rejected_by: str = ""
    rejected_by_role: str = ""
    rejected_at: str = ""
    last_message_id: int = 0
    messages: list[MessageRow] = field(default_factory=list)
    available_transitions: list[tuple[str, str]] = field(default_factory=list)
    can_reply: bool = True  # False для закрытых, отклонённых и отменённых заявок
    is_accept_overdue: bool = False
    is_resolve_overdue: bool = False
    auto_close_at: str = "—"
    auto_close_time: str = "—"
    auto_close_business_days_remaining: int | None = None
    is_auto_close_due_today: bool = False
    is_auto_close_overdue: bool = False


def create_ticket_ui(
    user: User,
    title: str,
    description: str,
    location: str,
    category: str | None = None,
    custom_location: bool = False,
) -> TicketView | None:
    """
    Создаёт новую заявку от имени заявителя.

    Args:
        user: текущий пользователь (должен быть REQUESTER).
        title: тема заявки.
        description: комментарий / описание проблемы.
        location: название локации (кабинет).
        category: необязательное название категории оборудования.
        custom_location: True, если кабинет введён вручную.
    """
    if user.role != UserRole.REQUESTER:
        return None
    if not title.strip() or not description.strip():
        return None
    with SessionLocal() as db:
        cat = (
            _get_or_create_category(db, category)
            if category and category.strip()
            else None
        )
        loc = db.query(Location).filter(Location.name == location).first()
        if loc is None:
            loc = Location(name=location, is_custom=custom_location)
            db.add(loc)
            db.flush()
        ticket = create_ticket(
            db,
            title=title.strip(),
            requester_id=user.id,
            description=description.strip(),
            category_id=cat.id if cat else None,
            location_id=loc.id,
        )
        ticket_id = ticket.id
    return get_ticket_detail(user, ticket_id)


def _rejection_meta(db: Session, ticket: Ticket) -> tuple[str, str, str]:
    """
    Возвращает автора и время отклонения заявки.

    Журнал статусов может содержать две записи об одном переходе: запись
    сервиса с реальным пользователем и запись триггера БД, где автором
    считается исполнитель или заявитель. Поэтому берётся запись, автор
    которой не совпадает с участниками заявки. Если журнала нет (старые
    демо-данные), используется исполнитель и время последнего изменения.
    """
    rows = (
        db.query(StatusHistory, User)
        .join(User, User.id == StatusHistory.changed_by)
        .filter(
            StatusHistory.ticket_id == ticket.id,
            StatusHistory.to_status == TicketStatus.REJECTED,
        )
        .order_by(StatusHistory.changed_at.desc(), StatusHistory.id.desc())
        .all()
    )
    participants = {ticket.agent_id, ticket.requester_id} - {None}
    chosen = next(
        (
            (history, author)
            for history, author in rows
            if author.id not in participants
        ),
        None,
    )
    # Все записи принадлежат участникам заявки: отклонял исполнитель.
    if chosen is None and ticket.agent is not None:
        latest_at = rows[0][0].changed_at if rows else ticket.updated_at
        agent_role: str = ROLE_LABELS.get(ticket.agent.role, ticket.agent.role.value)
        return ticket.agent.full_name, agent_role, _format_datetime(latest_at)
    if chosen is None and rows:
        chosen = rows[0]
    if chosen is not None:
        history, author = chosen
        role: str = ROLE_LABELS.get(author.role, author.role.value)
        return author.full_name, role, _format_datetime(history.changed_at)
    return "—", "", _format_datetime(ticket.updated_at)


def get_ticket_detail(user: User, ticket_id: int) -> TicketView | None:
    """
    Возвращает детали заявки с сообщениями и доступными переходами статуса.

    REQUESTER видит только свои заявки. AGENT и ADMIN видят любые.
    """
    if ticket_id < 1:
        return None
    with SessionLocal() as db:
        ticket: Ticket | None = (
            db.query(Ticket)
            .options(
                joinedload(Ticket.requester),
                joinedload(Ticket.agent),
                joinedload(Ticket.category),
            )
            .filter(Ticket.id == ticket_id)
            .first()
        )
        if ticket is None:
            return None
        if user.role == UserRole.REQUESTER and ticket.requester_id != user.id:
            return None

        messages: Sequence[TicketMessage] = (
            db.query(TicketMessage)
            .options(joinedload(TicketMessage.author))
            .filter(TicketMessage.ticket_id == ticket.id)
            .order_by(TicketMessage.created_at, TicketMessage.id)
            .all()
        )
        # Первое сообщение чата — описание заявки, которое оставил заявитель:
        # в ленте оно выглядит как обычный комментарий автора заявки.
        requester_role: UserRole = (
            ticket.requester.role if ticket.requester else UserRole.REQUESTER
        )
        rows: list[MessageRow] = [
            MessageRow(
                author=ticket.requester.full_name if ticket.requester else "—",
                role=ROLE_LABELS.get(requester_role, ""),
                text=ticket.description or "—",
                time=_format_datetime(ticket.created_at),
                mine=ticket.requester_id == user.id,
            )
        ]
        rows.extend(
            MessageRow(
                author=message.author.full_name if message.author else "—",
                role=(
                    ROLE_LABELS.get(message.author.role, "") if message.author else ""
                ),
                text=message.content,
                time=_format_datetime(message.created_at),
                mine=message.author_id == user.id,
            )
            for message in messages
        )

        status_label: str = STATUS_LABELS.get(ticket.status, ticket.status.value)
        if status_label is None:
            status_label = ticket.status.value
        current_status = ticket.status
        planned_completion: str = _format_datetime(ticket.due_at)
        accept_due: str = _format_date(ticket.accept_due_at)
        resolve_due: str = _format_datetime(ticket.resolve_due_at)
        auto_close_at = ticket.auto_close_at
        now = utc_now()
        is_auto_close_overdue = (
            current_status == TicketStatus.RESOLVED
            and auto_close_at is not None
            and auto_close_at <= now
        )
        auto_close_local = _to_local(auto_close_at)
        now_local = _to_local(now)
        is_auto_close_due_today = (
            current_status == TicketStatus.RESOLVED
            and not is_auto_close_overdue
            and auto_close_local is not None
            and now_local is not None
            and auto_close_local.date() == now_local.date()
        )
        auto_close_business_days_remaining: int | None = None
        if (
            current_status == TicketStatus.RESOLVED
            and auto_close_at is not None
            and not is_auto_close_overdue
        ):
            try:
                auto_close_business_days_remaining = _business_days_until(
                    db, now, auto_close_at
                )
            except ValidationError as error:
                logger.warning(
                    "Не удалось рассчитать рабочие дни до автозакрытия заявки %s: %s",
                    ticket.id,
                    error.message,
                )
        rejected_by: str = ""
        rejected_by_role: str = ""
        rejected_at: str = ""
        if current_status == TicketStatus.REJECTED:
            rejected_by, rejected_by_role, rejected_at = _rejection_meta(db, ticket)

        return TicketView(
            ticket_id=ticket.id,
            number=ticket.ticket_number,
            date=_format_date(ticket.created_at),
            planned_completion=planned_completion,
            accept_due=accept_due,
            resolve_due=resolve_due,
            status=status_label,
            status_css=STATUS_CLASSES.get(status_label, ""),
            device=ticket.title,
            category=ticket.category.name if ticket.category else "—",
            comment=ticket.description or "—",
            sender=ticket.requester.full_name if ticket.requester else "—",
            agent=ticket.agent.full_name if ticket.agent else "Не назначен",
            agent_id=ticket.agent_id,
            rejection_reason=ticket.rejection_reason or "",
            rejected_by=rejected_by,
            rejected_by_role=rejected_by_role,
            rejected_at=rejected_at,
            last_message_id=max((message.id for message in messages), default=0),
            messages=rows,
            available_transitions=[
                (status.value, STATUS_LABELS.get(status, status.value))
                for status in ALLOWED_TRANSITIONS.get(current_status, [])
            ],
            can_reply=is_ticket_open(current_status),
            is_accept_overdue=ticket.is_accept_overdue,
            is_resolve_overdue=ticket.is_resolve_overdue,
            auto_close_at=_format_datetime(auto_close_at),
            auto_close_time=(
                auto_close_local.strftime("%H:%M") if auto_close_local else "—"
            ),
            auto_close_business_days_remaining=auto_close_business_days_remaining,
            is_auto_close_due_today=is_auto_close_due_today,
            is_auto_close_overdue=is_auto_close_overdue,
        )


def get_ticket_history(user: User, ticket_id: int) -> list[TicketHistoryRow] | None:
    """Возвращает историю статусов заявки, доступную текущему пользователю."""
    with SessionLocal() as db:
        ticket: Ticket | None = (
            db.query(Ticket)
            .options(joinedload(Ticket.requester))
            .filter(Ticket.id == ticket_id)
            .first()
        )
        if ticket is None:
            return None
        if user.role == UserRole.REQUESTER and ticket.requester_id != user.id:
            return None

        records = (
            db.query(StatusHistory, User)
            .join(User, User.id == StatusHistory.changed_by)
            .filter(StatusHistory.ticket_id == ticket_id)
            .order_by(StatusHistory.changed_at.desc(), StatusHistory.id.desc())
            .all()
        )
        rows: list[TicketHistoryRow] = [
            TicketHistoryRow(
                from_status=(
                    STATUS_LABELS.get(history.from_status, "—")
                    if history.from_status
                    else "—"
                ),
                to_status=STATUS_LABELS.get(history.to_status, history.to_status.value),
                changed_by=author.full_name,
                role=ROLE_LABELS.get(author.role, author.role.value),
                changed_at=_format_datetime(history.changed_at),
            )
            for history, author in records
        ]
        if ticket.requester is not None:
            rows.append(
                TicketHistoryRow(
                    from_status="—",
                    to_status=STATUS_LABELS[TicketStatus.NEW],
                    changed_by=ticket.requester.full_name,
                    role=ROLE_LABELS.get(
                        ticket.requester.role, ticket.requester.role.value
                    ),
                    changed_at=_format_datetime(ticket.created_at),
                    is_creation=True,
                )
            )
        return rows


# Менять статус через общее меню может только администратор.
def change_ticket_status_ui(
    user: User, ticket_id: int, new_status: str
) -> TicketView | None:
    """Меняет статус заявки, проверяя матрицу переходов."""
    if user.role != UserRole.ADMIN:
        return None
    try:
        status_enum = TicketStatus(new_status)
    except ValueError:
        return None
    with SessionLocal() as db:
        try:
            change_ticket_status(db, ticket_id, status_enum, user.id)
        except ValueError:
            return None
    return get_ticket_detail(user, ticket_id)


def confirm_resolution_ui(user: User, ticket_id: int) -> TicketView | None:
    """Подтверждает решение своей заявки от имени заявителя."""
    if user.role != UserRole.REQUESTER:
        return None
    with SessionLocal() as db:
        try:
            confirm_resolution(db, ticket_id, user)
        except ValueError:
            return None
    return get_ticket_detail(user, ticket_id)


def return_to_work_ui(user: User, ticket_id: int, comment: str) -> TicketView | None:
    """Возвращает свою решённую заявку в работу с комментарием."""
    if user.role != UserRole.REQUESTER:
        return None
    with SessionLocal() as db:
        try:
            return_to_work(db, ticket_id, user, comment.strip())
        except ValueError:
            return None
    return get_ticket_detail(user, ticket_id)


def accept_ticket_ui(user: User, ticket_id: int) -> TicketView | None:
    """Принимает заявку в работу и назначает исполнителя."""
    if user.role != UserRole.AGENT:
        return None
    with SessionLocal() as db:
        ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
        if ticket is None or ticket.status not in (
            TicketStatus.NEW,
            TicketStatus.IN_PROGRESS,
        ):
            return None
        if ticket.agent_id not in (None, user.id):
            return None
        ticket.agent_id = user.id
        try:
            if ticket.status == TicketStatus.NEW:
                change_ticket_status(db, ticket_id, TicketStatus.IN_PROGRESS, user.id)
            else:
                db.commit()
        except ValueError:
            return None
    return get_ticket_detail(user, ticket_id)


def finish_ticket_ui(user: User, ticket_id: int) -> TicketView | None:
    """Завершает заявку, назначенную текущему исполнителю."""
    if user.role != UserRole.AGENT:
        return None
    with SessionLocal() as db:
        ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
        if (
            ticket is None
            or ticket.status != TicketStatus.IN_PROGRESS
            or ticket.agent_id != user.id
        ):
            return None
        try:
            change_ticket_status(db, ticket_id, TicketStatus.RESOLVED, user.id)
        except ValueError:
            return None
    return get_ticket_detail(user, ticket_id)


def reject_ticket_ui(user: User, ticket_id: int, reason: str) -> TicketView | None:
    """Отклоняет заявку с указанием причины."""
    if user.role == UserRole.REQUESTER or not reason.strip():
        return None
    with SessionLocal() as db:
        ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
        if ticket is None:
            return None
        if user.role == UserRole.AGENT and ticket.agent_id not in (
            None,
            user.id,
        ):
            return None
        try:
            change_ticket_status(
                db,
                ticket_id,
                TicketStatus.REJECTED,
                user.id,
                rejection_reason=reason.strip(),
            )
        except ValueError:
            return None
    return get_ticket_detail(user, ticket_id)


def get_chat_updates(
    user: User,
    ticket_id: int,
    after_id: int = 0,
) -> ChatUpdates | None:
    """
    Возвращает новые сообщения заявки после известного ID.

    Args:
        user: текущий пользователь.
        ticket_id: ID заявки.
        after_id: ID последнего известного сообщения.

    Returns:
        Новые сообщения, курсор, статус и число непрочитанных
        или None, если заявка недоступна.
    """
    with SessionLocal() as db:
        updates = service_get_chat_updates(db, ticket_id, user, after_id)
        if updates is None:
            return None
        rows: list[MessageRow] = [
            MessageRow(
                author=message.author.full_name if message.author else "—",
                role=(
                    ROLE_LABELS.get(message.author.role, "") if message.author else ""
                ),
                text=message.content,
                time=_format_datetime(message.created_at),
                mine=message.author_id == user.id,
            )
            for message in updates["messages"]
        ]
        return ChatUpdates(
            messages=rows,
            last_id=updates["last_id"],
            status=STATUS_LABELS.get(updates["status"], updates["status"].value),
            unread=updates["unread_count"],
        )


def send_message_ui(user: User, ticket_id: int, content: str) -> TicketView | None:
    """Добавляет сообщение в диалог заявки и возвращает обновлённые данные."""
    if not content.strip():
        return None
    with SessionLocal() as db:
        ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
        if ticket is None:
            return None
        if user.role == UserRole.REQUESTER and ticket.requester_id != user.id:
            return None
        if not is_ticket_open(ticket.status):
            return None
        add_message_to_ticket(db, ticket_id, user.id, content.strip())
    return get_ticket_detail(user, ticket_id)


def get_work_schedule_view() -> WorkScheduleView:
    """Возвращает рабочий график для вкладки администратора."""
    with SessionLocal() as db:
        schedule = service_get_work_schedule(db)
        if schedule is None:
            return WorkScheduleView(
                mon=True,
                tue=True,
                wed=True,
                thu=True,
                fri=True,
                sat=False,
                sun=False,
                work_start="09:00",
                work_end="18:00",
            )
        return WorkScheduleView(
            mon=schedule.mon,
            tue=schedule.tue,
            wed=schedule.wed,
            thu=schedule.thu,
            fri=schedule.fri,
            sat=schedule.sat,
            sun=schedule.sun,
            work_start=schedule.work_start.strftime("%H:%M"),
            work_end=schedule.work_end.strftime("%H:%M"),
        )


def save_work_schedule(
    work_days: set[str],
    work_start: dt_time,
    work_end: dt_time,
) -> None:
    """Сохраняет рабочие дни и часы графика."""
    with SessionLocal() as db:
        service_update_work_schedule(
            db,
            "mon" in work_days,
            "tue" in work_days,
            "wed" in work_days,
            "thu" in work_days,
            "fri" in work_days,
            "sat" in work_days,
            "sun" in work_days,
            work_start,
            work_end,
        )


def get_holiday_rows() -> list[HolidayRow]:
    """Возвращает праздники для админки."""
    with SessionLocal() as db:
        return [
            HolidayRow(
                holiday_id=holiday.id,
                holiday_date=(
                    holiday.holiday_date.strftime("%d.%m")
                    if holiday.is_recurring
                    else holiday.holiday_date.strftime("%d.%m.%Y")
                ),
                name=holiday.name,
                is_recurring=holiday.is_recurring,
            )
            for holiday in service_get_holidays(db)
        ]


def ensure_default_holidays_data() -> int:
    """Добавляет ежегодные праздники РФ, если их ещё нет."""
    with SessionLocal() as db:
        return service_ensure_default_holidays(db)


def add_holiday_entry(holiday_date: date, name: str) -> None:
    """Добавляет праздник."""
    with SessionLocal() as db:
        service_add_holiday(db, holiday_date, name)


def delete_holiday_entry(holiday_id: int) -> None:
    """Удаляет праздник."""
    with SessionLocal() as db:
        service_delete_holiday(db, holiday_id)


def run_auto_close() -> int:
    """Закрывает решённые заявки, у которых наступил срок автозакрытия."""
    with SessionLocal() as db:
        return auto_close_resolved_tickets(db)


def run_acceptance_deadline_recalc() -> int:
    """Пересчитывает сроки принятия новых заявок."""
    with SessionLocal() as db:
        return recalculate_acceptance_deadlines(db)


def seconds_until_next_acceptance_run(now: datetime | None = None) -> float:
    """Возвращает секунды до ближайшего 00:01 в локальном часовом поясе."""
    current = now or datetime.now(LOCAL_TIMEZONE)
    if current.tzinfo is None:
        current = current.replace(tzinfo=LOCAL_TIMEZONE)
    target = current.replace(hour=0, minute=1, second=0, microsecond=0)
    if target <= current:
        target += timedelta(days=1)
    return (target - current).total_seconds()


def get_dictionaries() -> tuple[list[str], list[str]]:
    """Возвращает названия категорий и локаций из справочников."""
    with SessionLocal() as db:
        categories: list[str] = [
            name for (name,) in db.query(Category.name).order_by(Category.name).all()
        ]
        locations: list[str] = [
            name
            for (name,) in db.query(Location.name)
            .filter(Location.is_custom.is_(False))
            .order_by(Location.name)
            .all()
        ]
    return categories, locations


def clear_all_data() -> None:
    """Очищает все таблицы базы данных."""
    with SessionLocal() as db:
        db.execute(text("SET session_replication_role = 'replica'"))
        for table in [
            "ticket_messages",
            "status_history",
            "tickets",
            "users",
            "locations",
            "categories",
        ]:
            db.execute(text(f"TRUNCATE TABLE {table} RESTART IDENTITY CASCADE"))
        db.execute(text("SET session_replication_role = 'origin'"))
        db.commit()


def _hash_password(password: str) -> str:
    """Создаёт хеш пароля тем же алгоритмом, который используется при входе."""
    return hash_password(password)


def _commit_or_validation_error(
    db: Session,
    field: str,
    action: str,
    refresh: object | None = None,
) -> None:
    """
    Фиксирует изменения и превращает ошибки БД в понятную ошибку валидации.

    Args:
        db: SQLAlchemy-сессия.
        field: имя поля или сущности для сообщения.
        action: описание действия, например «создать пользователя».
        refresh: объект, который нужно обновить после коммита.

    Raises:
        ValidationError: если БД отклонила данные.
    """
    try:
        db.commit()
        if refresh is not None:
            db.refresh(refresh)
    except DataError as exc:
        db.rollback()
        raise ValidationError(
            field, f"Не удалось {action}: данные некорректны"
        ) from exc
    except IntegrityError as exc:
        db.rollback()
        raise ValidationError(
            field, f"Не удалось {action}: нарушение целостности данных"
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            field, f"Не удалось {action}: внутренняя ошибка сервера"
        ) from exc


def _get_or_create_category(db: Session, name: str) -> Category:
    """Находит категорию по имени или создаёт её со стандартным SLA."""
    validate_category(name)
    category: Category | None = db.query(Category).filter(Category.name == name).first()
    if category is None:
        category = Category(
            name=name,
            sla_hours=CATEGORY_SLA_HOURS.get(name, DEFAULT_SLA_HOURS),
        )
        db.add(category)
        db.flush()
    return category


def _get_or_create_named(db: Session, model: type, name: str) -> object:
    """Находит запись справочника по названию или создаёт новую."""
    item = db.query(model).filter(model.name == name).first()
    if item is None:
        item = model(name=name)
        db.add(item)
        db.flush()
    return item


def ensure_admin() -> None:
    """
    Создаёт администратора из .env или обновляет его данные.

    Функция идемпотентна: пользователь ищется по email. Демонстрационные
    данные не создаются.
    """
    admin_name: str = os.getenv("ADMIN_FULL_NAME", "Администратор")
    admin_email: str = os.getenv("ADMIN_EMAIL", "admin@helpdesk.local")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "Admin12345!")

    with SessionLocal() as db:
        admin: User | None = db.query(User).filter(User.email == admin_email).first()
        if admin is None:
            admin = User(
                full_name=admin_name,
                email=admin_email,
                password_hash=_hash_password(admin_password),
                role=UserRole.ADMIN,
            )
            db.add(admin)
        else:
            admin.full_name = admin_name
            admin.role = UserRole.ADMIN
        _commit_or_validation_error(db, "admin", "создать администратора")


def _demo_deadlines(
    seed: "_TicketSeed", now: datetime
) -> tuple[datetime | None, datetime | None]:
    """Возвращает сроки принятия и выполнения для демо-заявки."""
    if seed.due_in_days is None:
        return None, None

    due_at: datetime = now + timedelta(days=seed.due_in_days)
    if seed.status in (TicketStatus.NEW, TicketStatus.REJECTED):
        return due_at, None
    if seed.status == TicketStatus.IN_PROGRESS:
        return now - timedelta(days=1), due_at
    # RESOLVED и CLOSED: сроки уже в прошлом, но остаются в данных.
    return now - timedelta(days=3), due_at


def ensure_demo_data() -> None:
    """
    Создаёт демонстрационных пользователей, заявки и сообщения.

    Требует, чтобы администратор уже существовал. Функция идемпотентна:
    пользователи ищутся по email, заявки — по номеру, сообщения добавляются
    только если у заявки их ещё нет.
    """
    admin_email: str = os.getenv("ADMIN_EMAIL", "admin@helpdesk.local")

    with SessionLocal() as db:
        admin: User | None = db.query(User).filter(User.email == admin_email).first()
        if admin is None:
            raise RuntimeError(
                "Демонстрационные данные нельзя создать без администратора: "
                "сначала вызовите ensure_admin()."
            )
        users: dict[str, User] = {admin_email: admin}

        for full_name, email, role in _DEMO_USERS:
            user: User | None = db.query(User).filter(User.email == email).first()
            if user is None:
                user = User(
                    full_name=full_name,
                    email=email,
                    password_hash=_hash_password(DEMO_PASSWORD),
                    role=role,
                )
                db.add(user)
            users[email] = user

        db.flush()

        categories: dict[str, object] = {}
        for seed in _DEMO_TICKETS:
            if seed.category not in categories:
                categories[seed.category] = _get_or_create_category(db, seed.category)
        locations: dict[str, object] = {}
        for seed in _DEMO_TICKETS:
            if seed.location not in locations:
                locations[seed.location] = _get_or_create_named(
                    db, Location, seed.location
                )

        tickets: dict[str, Ticket] = {}
        now: datetime = utc_now()
        for seed in _DEMO_TICKETS:
            ticket: Ticket | None = (
                db.query(Ticket).filter(Ticket.ticket_number == seed.number).first()
            )
            accept_due_at, resolve_due_at = _demo_deadlines(seed, now)
            if ticket is None:
                ticket = Ticket(
                    ticket_number=seed.number,
                    title=seed.title,
                    description=seed.description,
                    category_id=categories[seed.category].id,
                    location_id=locations[seed.location].id,
                    requester_id=users[seed.requester_email].id,
                    agent_id=(users[seed.agent_email].id if seed.agent_email else None),
                    status=seed.status,
                    rejection_reason=seed.rejection_reason,
                    created_at=seed.created_at,
                    accept_due_at=accept_due_at,
                    resolve_due_at=resolve_due_at,
                    updated_at=seed.created_at,
                    resolved_at=(
                        seed.created_at
                        if seed.status in (TicketStatus.RESOLVED, TicketStatus.CLOSED)
                        else None
                    ),
                    closed_at=(
                        seed.created_at if seed.status == TicketStatus.CLOSED else None
                    ),
                )
                db.add(ticket)
                db.flush()
            else:
                # Дозаполняем сроки у старых демо-заявок, не затирая реальные данные.
                if ticket.accept_due_at is None:
                    ticket.accept_due_at = accept_due_at
                if ticket.resolve_due_at is None:
                    ticket.resolve_due_at = resolve_due_at
            tickets[seed.number] = ticket

        # Для старых демо-заявок восстанавливаем запись об отклонении, чтобы
        # в чате были видны автор и время. У новых записей журнал уже есть.
        for seed in _DEMO_TICKETS:
            if seed.status != TicketStatus.REJECTED:
                continue
            rejected_ticket: Ticket = tickets[seed.number]
            has_rejection: bool = (
                db.query(StatusHistory)
                .filter(
                    StatusHistory.ticket_id == rejected_ticket.id,
                    StatusHistory.to_status == TicketStatus.REJECTED,
                )
                .first()
                is not None
            )
            if has_rejection:
                continue
            actor_email: str = seed.agent_email or admin_email
            db.add(
                StatusHistory(
                    ticket_id=rejected_ticket.id,
                    from_status=TicketStatus.NEW,
                    to_status=TicketStatus.REJECTED,
                    changed_by=users[actor_email].id,
                    changed_at=rejected_ticket.updated_at or seed.created_at,
                )
            )

        first_ticket: Ticket = tickets["TK-001"]
        has_messages: bool = (
            db.query(TicketMessage)
            .filter(TicketMessage.ticket_id == first_ticket.id)
            .first()
            is not None
        )
        if not has_messages:
            for email, content, created_at in _DEMO_MESSAGES:
                db.add(
                    TicketMessage(
                        ticket_id=first_ticket.id,
                        author_id=users[email].id,
                        content=content,
                        created_at=created_at,
                    )
                )

        _commit_or_validation_error(db, "demo", "создать демонстрационные данные")


def ensure_seed_data() -> None:
    """Создаёт администратора и демонстрационные данные."""
    ensure_admin()
    ensure_demo_data()


# --- Управление пользователями (только для ADMIN) ---


@dataclass(frozen=True)
class UserRow:
    """Строка таблицы пользователей для админки."""

    user_id: int
    full_name: str
    email: str
    role: str
    role_key: str


@dataclass(frozen=True)
class LocationRow:
    """Строка таблицы кабинетов для админки."""

    location_id: int
    name: str
    is_custom: bool
    tickets: int


def get_all_users(search: str = "") -> list[UserRow]:
    """Возвращает всех пользователей, при необходимости с поиском."""
    with SessionLocal() as db:
        users: Sequence[User] = db.query(User).order_by(User.full_name).all()
        rows: list[UserRow] = [
            UserRow(
                user_id=user.id,
                full_name=user.full_name,
                email=user.email,
                role=ROLE_LABELS.get(user.role, user.role.value),
                role_key=user.role.value,
            )
            for user in users
            if not _is_default_admin(user)
        ]
    query: str = search.strip().casefold()
    if query:
        rows = [
            row
            for row in rows
            if query in row.full_name.casefold()
            or query in row.email.casefold()
            or query in row.role.casefold()
        ]
    return rows


def create_user(full_name: str, email: str, role: str, password: str) -> UserRow | None:
    """
    Создаёт нового пользователя.

    Args:
        full_name: имя пользователя.
        email: email (без учёта регистра).
        role: REQUESTER, AGENT или ADMIN.
        password: пароль.
    """
    validate_user(full_name, email, password)
    try:
        role_enum = UserRole(role)
    except ValueError:
        return None
    with SessionLocal() as db:
        existing = (
            db.query(User)
            .filter(func.lower(User.email) == email.strip().casefold())
            .first()
        )
        if existing is not None:
            raise ValidationError("email", "Пользователь с таким email уже существует")
        user = User(
            full_name=full_name.strip(),
            email=email.strip(),
            password_hash=_hash_password(password),
            role=role_enum,
        )
        db.add(user)
        _commit_or_validation_error(db, "user", "создать пользователя", user)
        return UserRow(
            user_id=user.id,
            full_name=user.full_name,
            email=user.email,
            role=ROLE_LABELS.get(user.role, user.role.value),
            role_key=user.role.value,
        )


def update_user_role(user_id: int, role: str) -> bool:
    """
    Меняет роль пользователя.

    Args:
        user_id: ID пользователя.
        role: новая роль (REQUESTER, AGENT, ADMIN).
    """
    try:
        role_enum = UserRole(role)
    except ValueError:
        return False
    with SessionLocal() as db:
        user = db.query(User).filter(User.id == user_id).first()
        if user is None or _is_default_admin(user):
            return False
        user.role = role_enum
        _commit_or_validation_error(db, "role", "изменить роль пользователя")
        return True


def update_user_password(user_id: int, password: str) -> bool:
    """Меняет пароль пользователя, не раскрывая его значение."""
    validate_password(password)
    with SessionLocal() as db:
        user = db.query(User).filter(User.id == user_id).first()
        if user is None or _is_default_admin(user):
            return False
        user.password_hash = _hash_password(password)
        _commit_or_validation_error(db, "password", "изменить пароль")
        return True


def change_own_password(
    user_id: int,
    current_password: str,
    new_password: str,
) -> bool:
    """Меняет пароль пользователя после проверки текущего пароля."""
    with SessionLocal() as db:
        user = db.query(User).filter(User.id == user_id).first()
        if user is None:
            return False
        if not verify_password(current_password, user.password_hash):
            raise ValueError("Текущий пароль неверен")

        validate_password(new_password)
        if current_password == new_password:
            raise ValidationError(
                "new_password",
                "Новый пароль не должен совпадать с текущим",
            )

        user.password_hash = _hash_password(new_password)
        _commit_or_validation_error(db, "password", "изменить пароль", user)
        return True


def delete_user(user_id: int) -> bool:
    """Удаляет пользователя по ID, полагаясь на каскады в базе."""
    with SessionLocal() as db:
        user = db.query(User).filter(User.id == user_id).first()
        if user is None or _is_default_admin(user):
            return False
    try:
        with engine.begin() as conn:
            result = conn.execute(
                text("DELETE FROM users WHERE id = :user_id"),
                {"user_id": user_id},
            )
            return result.rowcount > 0
    except SQLAlchemyError as exc:
        raise ValidationError(
            "user", "Не удалось удалить пользователя: внутренняя ошибка сервера"
        ) from exc


def get_all_locations(search: str = "") -> list[LocationRow]:
    """Возвращает кабинеты и количество связанных заявок."""
    with SessionLocal() as db:
        rows = (
            db.query(Location, func.count(Ticket.id))
            .outerjoin(Ticket, Ticket.location_id == Location.id)
            .group_by(Location.id)
            .order_by(Location.name)
            .all()
        )
        locations: list[LocationRow] = [
            LocationRow(
                location_id=location.id,
                name=location.name,
                is_custom=bool(location.is_custom),
                tickets=int(count),
            )
            for location, count in rows
        ]
    query: str = search.strip().casefold()
    if query:
        locations = [row for row in locations if query in row.name.casefold()]
    return locations


def create_location(name: str) -> bool:
    """Создаёт обычный кабинет в справочнике."""
    validate_location(name)
    value: str = name.strip()
    with SessionLocal() as db:
        exists = (
            db.query(Location)
            .filter(func.lower(Location.name) == value.casefold())
            .first()
        )
        if exists is not None:
            return False
        db.add(Location(name=value, is_custom=False))
        _commit_or_validation_error(db, "name", "создать кабинет")
        return True


def delete_location(location_id: int) -> bool:
    """Удаляет кабинет, если он не используется в заявках."""
    with SessionLocal() as db:
        location = db.query(Location).filter(Location.id == location_id).first()
        if location is None:
            return False
        used = db.query(Ticket).filter(Ticket.location_id == location_id).first()
        if used is not None:
            return False
        db.delete(location)
        _commit_or_validation_error(db, "name", "удалить кабинет")
        return True
