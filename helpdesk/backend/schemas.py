"""
Pydantic-схемы объектов Helpdesk.

Описывает схемы запросов и ответов для пользователей, заявок,
истории статусов, категорий, кабинетов, рабочего графика и праздников.
Используются для валидации и сериализации данных между интерфейсом
и сервисным слоем.
"""

from pydantic import BaseModel, EmailStr, Field
from typing import List, Optional
from datetime import date, datetime, time
from models import UserRole, TicketStatus


# Пользователи
class UserCreate(BaseModel):
    full_name: str = Field(max_length=200)
    email: EmailStr = Field(max_length=150)
    password: str = Field(min_length=6, max_length=128)
    role: UserRole = UserRole.REQUESTER


class UserResponse(BaseModel):
    id: int
    full_name: str
    email: str
    role: UserRole
    created_at: datetime

    class Config:
        from_attributes = True


# Смена пароля (задача #43)
class PasswordChangeRequest(BaseModel):
    """
    Схема запроса на смену пароля пользователем.

    Attributes:
        current_password: текущий пароль для проверки.
        new_password: новый пароль (6–128 символов).
    """

    current_password: str = Field(min_length=6, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


# Заявки
class TicketCreate(BaseModel):
    title: str = Field(max_length=200)
    description: Optional[str] = Field(default=None, max_length=4000)
    category_id: Optional[int] = None
    location_id: Optional[int] = None


class TicketUpdate(BaseModel):
    status: Optional[TicketStatus] = None
    agent_id: Optional[int] = None
    rejection_reason: Optional[str] = None


class TicketResponse(BaseModel):
    id: int
    ticket_number: str
    title: str
    description: Optional[str]
    status: TicketStatus
    category_id: Optional[int]
    location_id: Optional[int]
    requester_id: int
    agent_id: Optional[int]
    # ФИО исполнителя или 'Не назначен' (задача #42).
    agent_name: str
    rejection_reason: Optional[str]
    cancelled_by: Optional[int]
    created_at: datetime
    # Обратная совместимость: актуальный срок заявки.
    due_at: Optional[datetime]
    # Обратная совместимость: просрочена ли заявка.
    is_overdue: bool
    # Новые поля для двухэтапного SLA.
    accept_due_at: Optional[datetime]
    accepted_at: Optional[datetime]
    resolve_due_at: Optional[datetime]
    auto_close_at: Optional[datetime]
    is_accept_overdue: bool
    is_resolve_overdue: bool
    updated_at: Optional[datetime]
    resolved_at: Optional[datetime]
    closed_at: Optional[datetime]

    class Config:
        from_attributes = True


class TicketFullResponse(TicketResponse):
    requester: UserResponse
    agent: Optional[UserResponse] = None
    category: Optional[dict] = None
    location: Optional[dict] = None


# История статусов
class StatusHistoryResponse(BaseModel):
    id: int
    ticket_id: int
    from_status: Optional[TicketStatus]
    to_status: TicketStatus
    changed_by: int
    changed_at: datetime

    class Config:
        from_attributes = True


# Категории и локации
class CategoryCreate(BaseModel):
    name: str = Field(max_length=100)
    sla_accept_hours: int = Field(default=8, gt=0)
    sla_resolve_hours: int = Field(default=48, gt=0)


class CategoryResponse(BaseModel):
    id: int
    name: str
    sla_accept_hours: int
    sla_resolve_hours: int
    # Обратная совместимость: основной срок (resolve).
    sla_hours: int

    class Config:
        from_attributes = True


class LocationCreate(BaseModel):
    name: str = Field(max_length=200)


class LocationResponse(BaseModel):
    id: int
    name: str

    class Config:
        from_attributes = True


# Сообщения
class TicketMessageCreate(BaseModel):
    content: str = Field(max_length=2000)


class TicketMessageResponse(BaseModel):
    id: int
    ticket_id: int
    author_id: int
    content: str
    created_at: datetime

    class Config:
        from_attributes = True


# Ответ опроса чата (задача #28)
class ChatUpdatesResponse(BaseModel):
    """
    Единый ответ автообновления чата.

    Attributes:
        messages: новые сообщения после известного ID.
        last_id: курсор для следующего опроса.
        status: текущий статус заявки.
        unread_count: число новых сообщений не от текущего пользователя.
    """

    messages: List[TicketMessageResponse]
    last_id: int
    status: TicketStatus
    unread_count: int


# Рабочий график и праздники (задачи #40, #41)
class WorkScheduleUpdate(BaseModel):
    mon: bool
    tue: bool
    wed: bool
    thu: bool
    fri: bool
    sat: bool
    sun: bool
    work_start: time
    work_end: time


class WorkScheduleResponse(BaseModel):
    id: int
    mon: bool
    tue: bool
    wed: bool
    thu: bool
    fri: bool
    sat: bool
    sun: bool
    work_start: time
    work_end: time

    class Config:
        from_attributes = True


class HolidayCreate(BaseModel):
    holiday_date: date
    name: str = Field(max_length=200)


class HolidayResponse(BaseModel):
    id: int
    holiday_date: date
    name: str

    class Config:
        from_attributes = True


# Сводка просрочек (задачи #36, #38)
class OverdueSummaryResponse(BaseModel):
    accept_overdue_count: int
    resolve_overdue_count: int
