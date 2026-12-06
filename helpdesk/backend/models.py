"""
ORM-модели базы данных системы управления заявками.

Содержит модели: User, Category, Location, Ticket, StatusHistory,
TicketMessage, WorkSchedule, Holiday. Описывает структуру БД для
SQLAlchemy с учётом ролей, цепочки статусов, двух нормативов срока
(принятие и выполнение) и диалога между заявителем и техподдержкой.

Автор: Иванов Ж.
Дата: 22.10.2026
"""

from datetime import date, datetime, time, timezone
from typing import Optional

from sqlalchemy import case, func
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    Time,
)
from sqlalchemy.orm import relationship
from database import Base
import enum


class ValidationError(Exception):
    """
    Единый тип ошибки валидации на бэкенде.

    Contains имя поля и текст ошибки для отображения пользователю.
    Используется в сервисном слое для валидации данных до обращения к БД
    и для маппинга ошибок SQLAlchemy в понятные сообщения.

    Attributes:
        field: имя поля, в котором произошла ошибка.
        message: текст ошибки для пользователя.
    """

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        self.message = message
        super().__init__(f"{field}: {message}")


class UserRole(str, enum.Enum):
    """Роли пользователей системы."""

    REQUESTER = "REQUESTER"
    AGENT = "AGENT"
    ADMIN = "ADMIN"


class TicketStatus(str, enum.Enum):
    """Статусы заявки с допустимой цепочкой переходов."""

    NEW = "NEW"
    IN_PROGRESS = "IN_PROGRESS"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"
    REJECTED = "REJECTED"


class User(Base):
    """Пользователь системы (заявитель, исполнитель или администратор)."""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(200), nullable=False)
    email = Column(String(150), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(
        Enum(UserRole, name="user_role"), default=UserRole.REQUESTER, nullable=False
    )
    created_at = Column(DateTime, default=func.now(), nullable=False)

    tickets_created = relationship(
        "Ticket", foreign_keys="Ticket.requester_id", back_populates="requester"
    )
    tickets_assigned = relationship(
        "Ticket", foreign_keys="Ticket.agent_id", back_populates="agent"
    )
    messages = relationship("TicketMessage", back_populates="author")


class Category(Base):
    """Категория оборудования с двумя нормативами срока."""

    __tablename__ = "categories"
    __table_args__ = (
        CheckConstraint("sla_accept_hours > 0", name="chk_categories_sla_accept"),
        CheckConstraint("sla_resolve_hours > 0", name="chk_categories_sla_resolve"),
    )

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), unique=True, nullable=False)
    # Норматив принятия заявки в часах: от него считается accept_due_at.
    sla_accept_hours = Column(Integer, nullable=False, default=8)
    # Норматив выполнения заявки в часах: от него считается resolve_due_at.
    sla_resolve_hours = Column(Integer, nullable=False, default=48)

    @hybrid_property
    def sla_hours(self) -> int:
        """
        Обратная совместимость: возвращает sla_resolve_hours как основной срок.
        Используется frontend/data.py и другими местами, которые ещё не
        переведены на sla_accept_hours/sla_resolve_hours.

        Returns:
            Норматив выполнения в часах.
        """
        return self.sla_resolve_hours

    @sla_hours.expression
    def sla_hours(cls):
        """SQL-выражение для sla_hours."""
        return cls.sla_resolve_hours

    @sla_hours.setter
    def sla_hours(self, value: int) -> None:
        """Совместимость со старым кодом: пишет срок выполнения."""
        self.sla_resolve_hours = value

    tickets = relationship("Ticket", back_populates="category")


class Location(Base):
    """Локация (аудитория, лаборатория и т.д.)."""

    __tablename__ = "locations"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), unique=True, nullable=False)
    is_custom = Column(Boolean, nullable=False, default=False)

    tickets = relationship("Ticket", back_populates="location")


class Ticket(Base):
    """Заявка на ремонт оборудования."""

    __tablename__ = "tickets"

    id = Column(Integer, primary_key=True, index=True)
    ticket_number = Column(String(50), unique=True, nullable=False, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text)
    category_id = Column(
        Integer, ForeignKey("categories.id", ondelete="SET NULL"), index=True
    )
    location_id = Column(
        Integer, ForeignKey("locations.id", ondelete="SET NULL"), index=True
    )
    requester_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    agent_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), index=True)
    status = Column(
        Enum(TicketStatus, name="ticket_status"),
        default=TicketStatus.NEW,
        nullable=False,
    )
    rejection_reason = Column(Text, nullable=True)
    cancelled_by = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    cancelled_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=func.now(), nullable=False)
    # Планируемая дата принятия (UTC): created_at + sla_accept_hours.
    accept_due_at = Column(DateTime, nullable=True)
    # Фактическое время принятия (NEW -> IN_PROGRESS).
    accepted_at = Column(DateTime, nullable=True)
    # Планируемая дата выполнения (UTC): accepted_at + sla_resolve_hours.
    resolve_due_at = Column(DateTime, nullable=True)
    # Дата автозакрытия: resolved_at + 7 рабочих дней.
    auto_close_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())
    resolved_at = Column(DateTime, nullable=True)
    closed_at = Column(DateTime, nullable=True)

    @hybrid_property
    def is_accept_overdue(self) -> bool:
        """
        Вычисляемый признак просрочки принятия (задача #36).

        Returns:
            True, если принятие просрочено.
        """
        if self.accept_due_at is None:
            return False
        if self.status != TicketStatus.NEW:
            return False
        now_utc: datetime = datetime.now(timezone.utc).replace(tzinfo=None)
        return self.accept_due_at < now_utc

    @is_accept_overdue.expression
    def is_accept_overdue(cls):
        """SQL-выражение для фильтрации просроченных на принятии."""
        return (cls.accept_due_at < func.now()) & (cls.status == TicketStatus.NEW)

    @hybrid_property
    def is_resolve_overdue(self) -> bool:
        """
        Вычисляемый признак просрочки выполнения (задача #38).

        Returns:
            True, если выполнение просрочено.
        """
        if self.resolve_due_at is None:
            return False
        if self.status != TicketStatus.IN_PROGRESS:
            return False
        now_utc: datetime = datetime.now(timezone.utc).replace(tzinfo=None)
        return self.resolve_due_at < now_utc

    @is_resolve_overdue.expression
    def is_resolve_overdue(cls):
        """SQL-выражение для фильтрации просроченных на выполнении."""
        return (cls.resolve_due_at < func.now()) & (
            cls.status == TicketStatus.IN_PROGRESS
        )

    @hybrid_property
    def is_overdue(self) -> bool:
        """
        Вычисляемый признак просрочки заявки.

        Обратная совместимость: возвращает True, если заявка просрочена
        на принятии ИЛИ на выполнении. Используется frontend/data.py.

        Returns:
            True, если заявка просрочена.
        """
        return self.is_accept_overdue or self.is_resolve_overdue

    @is_overdue.expression
    def is_overdue(cls):
        """SQL-выражение для is_overdue."""
        return ((cls.accept_due_at < func.now()) & (cls.status == TicketStatus.NEW)) | (
            (cls.resolve_due_at < func.now()) & (cls.status == TicketStatus.IN_PROGRESS)
        )

    @hybrid_property
    def due_at(self) -> Optional[datetime]:
        """
        Обратная совместимость: возвращает актуальный срок заявки.

        Для NEW — accept_due_at, для IN_PROGRESS — resolve_due_at,
        иначе None. Используется frontend/data.py.

        Returns:
            Наивный datetime или None.
        """
        if self.status == TicketStatus.NEW:
            return self.accept_due_at
        if self.status == TicketStatus.IN_PROGRESS:
            return self.resolve_due_at
        return None

    @due_at.expression
    def due_at(cls):
        """SQL-выражение для due_at."""
        return case(
            (cls.status == TicketStatus.NEW, cls.accept_due_at),
            (cls.status == TicketStatus.IN_PROGRESS, cls.resolve_due_at),
            else_=None,
        )

    @due_at.setter
    def due_at(self, value: Optional[datetime]) -> None:
        """Совместимость со старым кодом: пишет срок текущего этапа."""
        if self.status == TicketStatus.IN_PROGRESS:
            self.resolve_due_at = value
        else:
            self.accept_due_at = value

    @hybrid_property
    def agent_name(self) -> str:
        """
        Возвращает ФИО исполнителя или 'Не назначен', если исполнитель не назначен.

        Returns:
            Строка с ФИО исполнителя или 'Не назначен'.
        """
        if self.agent is None:
            return "Не назначен"
        return self.agent.full_name

    requester = relationship(
        "User", foreign_keys=[requester_id], back_populates="tickets_created"
    )
    agent = relationship(
        "User", foreign_keys=[agent_id], back_populates="tickets_assigned"
    )
    category = relationship("Category", back_populates="tickets")
    location = relationship("Location", back_populates="tickets")
    status_history = relationship("StatusHistory", back_populates="ticket")
    messages = relationship("TicketMessage", back_populates="ticket")


class StatusHistory(Base):
    """Журнал изменений статусов заявки."""

    __tablename__ = "status_history"

    id = Column(Integer, primary_key=True, index=True)
    ticket_id = Column(
        Integer,
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_status = Column(Enum(TicketStatus, name="ticket_status"), nullable=True)
    to_status = Column(Enum(TicketStatus, name="ticket_status"), nullable=False)
    changed_by = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    changed_at = Column(DateTime, default=func.now(), nullable=False)

    ticket = relationship("Ticket", back_populates="status_history")


class TicketMessage(Base):
    """Сообщение в диалоге заявителя и техподдержки по заявке."""

    __tablename__ = "ticket_messages"

    id = Column(Integer, primary_key=True, index=True)
    ticket_id = Column(
        Integer,
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    author_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=func.now(), nullable=False)

    ticket = relationship("Ticket", back_populates="messages")
    author = relationship("User", back_populates="messages")


class WorkSchedule(Base):
    """Настройки рабочего графика: дни недели и границы рабочего дня."""

    __tablename__ = "work_schedule"

    id = Column(Integer, primary_key=True, index=True)
    mon = Column(Boolean, nullable=False, default=True)
    tue = Column(Boolean, nullable=False, default=True)
    wed = Column(Boolean, nullable=False, default=True)
    thu = Column(Boolean, nullable=False, default=True)
    fri = Column(Boolean, nullable=False, default=True)
    sat = Column(Boolean, nullable=False, default=False)
    sun = Column(Boolean, nullable=False, default=False)
    work_start = Column(Time, nullable=False)
    work_end = Column(Time, nullable=False)


class Holiday(Base):
    """Праздничный (нерабочий) день: дата и название."""

    __tablename__ = "holidays"

    id = Column(Integer, primary_key=True, index=True)
    holiday_date = Column(Date, unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    is_recurring = Column(Boolean, nullable=False, default=False)
