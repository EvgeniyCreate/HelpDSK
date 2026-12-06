"""
Сервисный слой Helpdesk: бизнес-логика заявок.

Содержит создание заявок и сообщений, выдачу списков с учётом ролей
и фильтрацией просроченных, смену статусов с проверкой матрицы
переходов и записью истории. Реализует двухэтапный SLA: норматив
принятия (accept_due_at) и норматив выполнения (resolve_due_at),
оба считаются в рабочих часах по настройкам календаря.

Валидация данных выполняется до обращения к БД, ошибки SQLAlchemy
перехватываются и преобразуются в понятные сообщения.
"""

import hashlib
import hmac
import secrets
from datetime import date, datetime, time, timedelta, timezone
from typing import List, Optional

from sqlalchemy import func
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from models import (
    Category,
    Holiday,
    Location,
    StatusHistory,
    Ticket,
    TicketMessage,
    TicketStatus,
    User,
    UserRole,
    ValidationError,
    WorkSchedule,
)

_PBKDF2_ALGORITHM: str = "pbkdf2_sha256"
_PBKDF2_ITERATIONS: int = 260_000
_MAX_PBKDF2_ITERATIONS: int = 2_000_000
_SALT_BYTES: int = 16


def hash_password(password: str) -> str:
    """Хеширует пароль PBKDF2-SHA256 в формате frontend/security.py."""
    salt: str = secrets.token_hex(_SALT_BYTES)
    pw_hash = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("ascii"),
        _PBKDF2_ITERATIONS,
    )
    return f"{_PBKDF2_ALGORITHM}${_PBKDF2_ITERATIONS}${salt}${pw_hash.hex()}"


def verify_password(password: str, password_hash: str) -> bool:
    """Проверяет пароль по хешу frontend/security.py."""
    try:
        parts: List[str] = password_hash.split("$")
        if len(parts) != 4 or parts[0] != _PBKDF2_ALGORITHM:
            return False
        iterations: int = int(parts[1])
        if iterations <= 0 or iterations > _MAX_PBKDF2_ITERATIONS:
            return False
        pw_hash = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            parts[2].encode("ascii"),
            iterations,
        )
        return hmac.compare_digest(pw_hash.hex(), parts[3])
    except (ValueError, IndexError):
        return False


# SLA по умолчанию (часы) для заявок без категории.
DEFAULT_SLA_ACCEPT_HOURS: int = 8
DEFAULT_SLA_HOURS: int = 48  # Срок выполнения (resolve), обратная совместимость

# Стандартные сроки категорий. Значения совпадают с init.sql.
CATEGORY_SLA_ACCEPT_HOURS: dict[str, int] = {
    "Компьютер": 2,
    "Принтер": 4,
    "Проектор": 8,
    "Интерактивная доска": 8,
    "Другое": 8,
}

CATEGORY_SLA_HOURS: dict[str, int] = {
    "Компьютер": 8,
    "Принтер": 24,
    "Проектор": 48,
    "Интерактивная доска": 72,
    "Другое": 48,
}

# Ограничения полей. Те же значения используются в интерфейсе.
TITLE_MAX_LENGTH: int = 200
DESCRIPTION_MAX_LENGTH: int = 4000
MESSAGE_MAX_LENGTH: int = 2000
LOCATION_MAX_LENGTH: int = 200
CATEGORY_MAX_LENGTH: int = 100
FULL_NAME_MAX_LENGTH: int = 200
EMAIL_MAX_LENGTH: int = 150
PASSWORD_MIN_LENGTH: int = 6
PASSWORD_MAX_LENGTH: int = 128
HOLIDAY_NAME_MAX_LENGTH: int = 200

# Максимум сообщений за один ответ опроса чата (задача #28).
MESSAGES_POLL_LIMIT: int = 200

# Срок автозакрытия решённой заявки в рабочих днях (задача #44).
AUTO_CLOSE_BUSINESS_DAYS: int = 7

# Ежегодные нерабочие праздники РФ: месяц, день, название.
DEFAULT_RF_HOLIDAYS: tuple[tuple[int, int, str], ...] = (
    (1, 1, "Новогодние каникулы"),
    (1, 2, "Новогодние каникулы"),
    (1, 3, "Новогодние каникулы"),
    (1, 4, "Новогодние каникулы"),
    (1, 5, "Новогодние каникулы"),
    (1, 6, "Новогодние каникулы"),
    (1, 7, "Рождество Христово"),
    (1, 8, "Новогодние каникулы"),
    (2, 23, "День защитника Отечества"),
    (3, 8, "Международный женский день"),
    (5, 1, "Праздник Весны и Труда"),
    (5, 9, "День Победы"),
    (6, 12, "День России"),
    (11, 4, "День народного единства"),
)

# Email служебного пользователя для автозакрытия (задача #44).
SYSTEM_USER_EMAIL: str = "system@helpdesk.local"
SYSTEM_USER_NAME: str = "Система"

# Матрица допустимых переходов статусов заявки.
# Роли для специальных переходов (RESOLVED -> CLOSED/IN_PROGRESS)
# проверяет сервис, триггер БД проверяет только цепочку.
ALLOWED_TRANSITIONS: dict[TicketStatus, List[TicketStatus]] = {
    TicketStatus.NEW: [TicketStatus.IN_PROGRESS, TicketStatus.REJECTED],
    TicketStatus.IN_PROGRESS: [TicketStatus.RESOLVED, TicketStatus.REJECTED],
    TicketStatus.RESOLVED: [TicketStatus.CLOSED, TicketStatus.IN_PROGRESS],
    TicketStatus.CLOSED: [],
    TicketStatus.REJECTED: [],
}


# ============================================================================
# Вспомогательные функции
# ============================================================================


def utc_now() -> datetime:
    """
    Возвращает текущий момент как наивное время в UTC.

    Формат соответствует колонкам TIMESTAMP без часового пояса в БД.

    Returns:
        Наивный datetime в UTC.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_next_ticket_number(db: Session) -> str:
    """
    Генерирует следующий номер заявки в формате TK-NNN.

    Args:
        db: SQLAlchemy-сессия.

    Returns:
        Строка номера заявки, например 'TK-001'.
    """
    count: int = db.query(func.count(Ticket.id)).scalar()
    return f"TK-{count + 1:03d}"


# ============================================================================
# Валидаторы
# ============================================================================


def validate_ticket(
    title: str,
    description: Optional[str] = None,
) -> None:
    """
    Проверяет данные заявки до обращения к БД.

    Args:
        title: тема заявки (обязательно, до 200 символов).
        description: описание (до 4000 символов).

    Raises:
        ValidationError: если данные некорректны.
    """
    if not title or not title.strip():
        raise ValidationError("title", "Тема заявки обязательна")
    if len(title) > TITLE_MAX_LENGTH:
        raise ValidationError(
            "title", f"Тема заявки не должна превышать {TITLE_MAX_LENGTH} символов"
        )
    if description and len(description) > DESCRIPTION_MAX_LENGTH:
        raise ValidationError(
            "description",
            f"Описание заявки не должно превышать {DESCRIPTION_MAX_LENGTH} символов",
        )


def validate_message(content: str) -> None:
    """
    Проверяет сообщение чата до обращения к БД.

    Args:
        content: текст сообщения (обязательно, до 2000 символов).

    Raises:
        ValidationError: если данные некорректны.
    """
    if not content or not content.strip():
        raise ValidationError("content", "Сообщение не может быть пустым")
    if len(content) > MESSAGE_MAX_LENGTH:
        raise ValidationError(
            "content",
            f"Сообщение не должно превышать {MESSAGE_MAX_LENGTH} символов",
        )


def validate_password(password: str) -> None:
    """
    Проверяет пароль до хеширования.

    Args:
        password: пароль в открытом виде (6–128 символов).

    Raises:
        ValidationError: если длина пароля вне допустимого диапазона.
    """
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValidationError(
            "password",
            f"Пароль должен содержать не менее {PASSWORD_MIN_LENGTH} символов",
        )
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValidationError(
            "password",
            f"Пароль не должен превышать {PASSWORD_MAX_LENGTH} символов",
        )


def validate_user(
    full_name: str,
    email: str,
    password: str,
) -> None:
    """
    Проверяет данные пользователя до обращения к БД.

    Args:
        full_name: ФИО (обязательно, до 200 символов).
        email: email (обязательно, до 150 символов).
        password: пароль в открытом виде (6–128 символов).

    Raises:
        ValidationError: если данные некорректны.
    """
    if not full_name or not full_name.strip():
        raise ValidationError("full_name", "ФИО обязательно")
    if len(full_name) > FULL_NAME_MAX_LENGTH:
        raise ValidationError(
            "full_name",
            f"ФИО не должно превышать {FULL_NAME_MAX_LENGTH} символов",
        )
    if not email or not email.strip():
        raise ValidationError("email", "Email обязателен")
    if len(email) > EMAIL_MAX_LENGTH:
        raise ValidationError(
            "email", f"Email не должен превышать {EMAIL_MAX_LENGTH} символов"
        )
    local, _, domain = email.strip().partition("@")
    if not local or not domain or "." not in domain or " " in email:
        raise ValidationError("email", "Неверный формат электронной почты")
    validate_password(password)


def validate_location(name: str) -> None:
    """
    Проверяет данные локации до обращения к БД.

    Args:
        name: название локации (обязательно, до 200 символов).

    Raises:
        ValidationError: если данные некорректны.
    """
    if not name or not name.strip():
        raise ValidationError("name", "Название локации обязательно")
    if len(name) > LOCATION_MAX_LENGTH:
        raise ValidationError(
            "name",
            f"Название локации не должно превышать {LOCATION_MAX_LENGTH} символов",
        )


def validate_category(name: str) -> None:
    """
    Проверяет данные категории до обращения к БД.

    Args:
        name: название категории (обязательно, до 100 символов).

    Raises:
        ValidationError: если данные некорректны.
    """
    if not name or not name.strip():
        raise ValidationError("name", "Название категории обязательно")
    if len(name) > CATEGORY_MAX_LENGTH:
        raise ValidationError(
            "name",
            f"Название категории не должно превышать {CATEGORY_MAX_LENGTH} символов",
        )


def validate_schedule(
    mon: bool,
    tue: bool,
    wed: bool,
    thu: bool,
    fri: bool,
    sat: bool,
    sun: bool,
    work_start: time,
    work_end: time,
) -> None:
    """
    Проверяет настройки рабочего графика (задача #41).

    Правила: хотя бы один рабочий день в неделе, начало раньше конца.

    Args:
        mon..sun: флаги рабочих дней недели.
        work_start: начало рабочего дня.
        work_end: конец рабочего дня.

    Raises:
        ValidationError: если настройки некорректны.
    """
    work_days = [mon, tue, wed, thu, fri, sat, sun]
    if not any(work_days):
        raise ValidationError(
            "work_days", "Должен быть хотя бы один рабочий день в неделе"
        )
    if work_start >= work_end:
        raise ValidationError(
            "work_time", "Начало рабочего дня должно быть раньше конца"
        )


def validate_holiday(holiday_date: date, name: str) -> None:
    """
    Проверяет данные праздника (задача #41).

    Args:
        holiday_date: дата праздника.
        name: название праздника (до 200 символов).

    Raises:
        ValidationError: если данные некорректны.
    """
    if not name or not name.strip():
        raise ValidationError("name", "Название праздника обязательно")
    if len(name) > HOLIDAY_NAME_MAX_LENGTH:
        raise ValidationError(
            "name",
            f"Название праздника не должно превышать "
            f"{HOLIDAY_NAME_MAX_LENGTH} символов",
        )


# ============================================================================
# CRUD пользователей, категорий, локаций
# ============================================================================


def create_user(
    db: Session,
    full_name: str,
    email: str,
    password_hash: str,
    role: UserRole = UserRole.REQUESTER,
) -> User:
    """
    Создаёт нового пользователя.

    Args:
        db: SQLAlchemy-сессия.
        full_name: ФИО пользователя.
        email: email пользователя.
        password_hash: хеш пароля.
        role: роль пользователя.

    Returns:
        Созданный объект User.

    Raises:
        ValidationError: если данные некорректны.
    """
    user: User = User(
        full_name=full_name,
        email=email,
        password_hash=password_hash,
        role=role,
    )
    db.add(user)
    try:
        db.commit()
        db.refresh(user)
    except IntegrityError as exc:
        db.rollback()
        raise ValidationError(
            "user", "Пользователь с таким email уже существует"
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "user", "Ошибка при создании пользователя: внутренняя ошибка сервера"
        ) from exc
    return user


def create_location(db: Session, name: str, is_custom: bool = False) -> Location:
    """
    Создаёт новую локацию (кабинет).

    Args:
        db: SQLAlchemy-сессия.
        name: название локации.
        is_custom: признак своего кабинета заявителя.

    Returns:
        Созданный объект Location.

    Raises:
        ValidationError: если данные некорректны.
    """
    validate_location(name)

    location: Location = Location(name=name, is_custom=is_custom)
    db.add(location)
    try:
        db.commit()
        db.refresh(location)
    except IntegrityError as exc:
        db.rollback()
        raise ValidationError(
            "location", "Локация с таким названием уже существует"
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "location", "Ошибка при создании локации: внутренняя ошибка сервера"
        ) from exc
    return location


def create_category(db: Session, name: str) -> Category:
    """
    Создаёт новую категорию оборудования.

    Args:
        db: SQLAlchemy-сессия.
        name: название категории.

    Returns:
        Созданный объект Category.

    Raises:
        ValidationError: если данные некорректны.
    """
    validate_category(name)

    category: Category = Category(
        name=name,
        sla_accept_hours=DEFAULT_SLA_ACCEPT_HOURS,
        sla_resolve_hours=DEFAULT_SLA_HOURS,
    )
    db.add(category)
    try:
        db.commit()
        db.refresh(category)
    except IntegrityError as exc:
        db.rollback()
        raise ValidationError(
            "category", "Категория с таким названием уже существует"
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "category", "Ошибка при создании категории: внутренняя ошибка сервера"
        ) from exc
    return category


# ============================================================================
# Расчёт в рабочих часах (задачи #40, #41)
# ============================================================================


def _get_schedule(db: Session) -> WorkSchedule:
    """
    Возвращает единственную запись рабочего графика.

    Args:
        db: SQLAlchemy-сессия.

    Returns:
        Объект WorkSchedule.

    Raises:
        ValidationError: если график не настроен.
    """
    schedule: Optional[WorkSchedule] = db.query(WorkSchedule).first()
    if schedule is None:
        raise ValidationError(
            "schedule", "Рабочий график не настроен. Обратитесь к администратору"
        )
    return schedule


def _get_holidays(db: Session) -> set[date]:
    """
    Возвращает даты всех праздников, включая ежегодные.

    Для повторяющихся записей дата берётся из месяца и дня, а год
    подставляется для диапазона 2000–2100.
    """
    rows: List[Holiday] = db.query(Holiday).all()
    holidays: set[date] = set()
    for row in rows:
        if row.is_recurring:
            for year in range(2000, 2101):
                try:
                    holidays.add(
                        date(year, row.holiday_date.month, row.holiday_date.day)
                    )
                except ValueError:
                    continue
        else:
            holidays.add(row.holiday_date)
    return holidays


def _is_business_day(dt: datetime, schedule: WorkSchedule, holidays: set[date]) -> bool:
    """
    Проверяет, является ли день рабочим.

    Args:
        dt: момент времени (наивный UTC).
        schedule: настройки графика.
        holidays: множество праздничных дат.

    Returns:
        True, если день рабочий.
    """
    if dt.date() in holidays:
        return False
    day_flags: dict[int, bool] = {
        0: schedule.mon,
        1: schedule.tue,
        2: schedule.wed,
        3: schedule.thu,
        4: schedule.fri,
        5: schedule.sat,
        6: schedule.sun,
    }
    return day_flags.get(dt.weekday(), False)


def _next_business_start(
    dt: datetime, schedule: WorkSchedule, holidays: set[date]
) -> datetime:
    """
    Находит начало следующего рабочего дня (или текущего, если ещё не начался).

    Если dt — рабочий день и время раньше work_start, возвращает dt.date() + work_start.
    Если dt — рабочий день и время в рабочем диапазоне, возвращает dt.
    Иначе ищет следующий рабочий день и возвращает его work_start.

    Args:
        dt: момент времени.
        schedule: настройки графика.
        holidays: множество праздничных дат.

    Returns:
        Наивный datetime начала рабочего времени.
    """
    candidate: datetime = dt.replace(
        hour=schedule.work_start.hour,
        minute=schedule.work_start.minute,
        second=0,
        microsecond=0,
    )
    # Если кандидат в прошлом (dt уже позже work_start сегодня), начинаем с dt
    if candidate < dt:
        candidate = dt
    # Ищем ближайший рабочий момент
    max_days: int = 366
    for _ in range(max_days):
        if _is_business_day(candidate, schedule, holidays):
            t: time = candidate.time()
            if t < schedule.work_start:
                return candidate.replace(
                    hour=schedule.work_start.hour,
                    minute=schedule.work_start.minute,
                    second=0,
                    microsecond=0,
                )
            if t >= schedule.work_end:
                candidate = (candidate + timedelta(days=1)).replace(
                    hour=schedule.work_start.hour,
                    minute=schedule.work_start.minute,
                    second=0,
                    microsecond=0,
                )
                continue
            return candidate
        candidate = (candidate + timedelta(days=1)).replace(
            hour=schedule.work_start.hour,
            minute=schedule.work_start.minute,
            second=0,
            microsecond=0,
        )
    raise ValidationError("schedule", "Не удалось найти рабочий день в течение года")


def add_business_hours(db: Session, start: datetime, hours: int) -> datetime:
    """
    Прибавляет к моменту start указанное количество рабочих часов.

    Учитывает рабочий график и праздники. Если start попадает в
    нерабочее время, начинает отсчёт с начала следующего рабочего дня.

    Args:
        db: SQLAlchemy-сессия.
        start: начальный момент (наивный UTC).
        hours: количество рабочих часов (> 0).

    Returns:
        Наивный datetime в UTC — момент окончания срока.
    """
    if hours <= 0:
        raise ValidationError("hours", "Количество часов должно быть больше нуля")

    schedule: WorkSchedule = _get_schedule(db)
    holidays: set[date] = _get_holidays(db)

    current: datetime = _next_business_start(start, schedule, holidays)
    remaining_seconds: float = hours * 3600.0

    while remaining_seconds > 0:
        day_end: datetime = current.replace(
            hour=schedule.work_end.hour,
            minute=schedule.work_end.minute,
            second=0,
            microsecond=0,
        )
        seconds_in_day: float = (day_end - current).total_seconds()
        if seconds_in_day <= 0:
            current = (current + timedelta(days=1)).replace(
                hour=schedule.work_start.hour,
                minute=schedule.work_start.minute,
                second=0,
                microsecond=0,
            )
            continue
        if remaining_seconds <= seconds_in_day:
            current = current + timedelta(seconds=remaining_seconds)
            remaining_seconds = 0
        else:
            remaining_seconds -= seconds_in_day
            current = (current + timedelta(days=1)).replace(
                hour=schedule.work_start.hour,
                minute=schedule.work_start.minute,
                second=0,
                microsecond=0,
            )
            # Пропускаем нерабочие дни
            while not _is_business_day(current, schedule, holidays):
                current = current + timedelta(days=1)

    return current


def add_business_days(db: Session, start: datetime, days: int) -> datetime:
    """
    Прибавляет к моменту start указанное количество рабочих дней.

    Возвращает тот же час/минуту/секунду, что и start, но через
    `days` рабочих дней. Используется для автозакрытия (#44).

    Args:
        db: SQLAlchemy-сессия.
        start: начальный момент.
        days: количество рабочих дней (> 0).

    Returns:
        Наивный datetime в UTC.
    """
    if days <= 0:
        raise ValidationError("days", "Количество дней должно быть больше нуля")

    schedule: WorkSchedule = _get_schedule(db)
    holidays: set[date] = _get_holidays(db)

    current: datetime = start
    added: int = 0
    max_iterations: int = 366 * 2
    for _ in range(max_iterations):
        current = current + timedelta(days=1)
        if _is_business_day(current, schedule, holidays):
            added += 1
            if added == days:
                return current.replace(
                    hour=start.hour,
                    minute=start.minute,
                    second=start.second,
                    microsecond=start.microsecond,
                )
    raise ValidationError("schedule", "Не удалось найти рабочий день в течение года")


# ============================================================================
# Заявки
# ============================================================================


def create_ticket(
    db: Session,
    title: str,
    requester_id: int,
    description: Optional[str] = None,
    category_id: Optional[int] = None,
    location_id: Optional[int] = None,
) -> Ticket:
    """
    Создаёт новую заявку со статусом NEW и фиксирует accept_due_at.

    Планируемая дата принятия считается как created_at + sla_accept_hours
    категории в рабочих часах. resolve_due_at не заполняется до принятия.

    Args:
        db: SQLAlchemy-сессия.
        title: тема заявки.
        requester_id: ID заявителя.
        description: описание проблемы.
        category_id: ID категории оборудования.
        location_id: ID локации.

    Returns:
        Созданный объект Ticket.

    Raises:
        ValidationError: если данные некорректны или ошибка БД.
    """
    validate_ticket(title, description)

    category: Optional[Category] = (
        db.get(Category, category_id) if category_id is not None else None
    )
    accept_hours: int = (
        category.sla_accept_hours if category else DEFAULT_SLA_ACCEPT_HOURS
    )
    created_at: datetime = utc_now()

    try:
        accept_due_at: datetime = add_business_hours(db, created_at, accept_hours)
    except ValidationError:
        accept_due_at = created_at + timedelta(hours=accept_hours)

    ticket: Ticket = Ticket(
        ticket_number=get_next_ticket_number(db),
        title=title,
        description=description,
        category_id=category_id,
        location_id=location_id,
        requester_id=requester_id,
        status=TicketStatus.NEW,
        created_at=created_at,
        accept_due_at=accept_due_at,
    )
    db.add(ticket)
    try:
        db.commit()
        db.refresh(ticket)
    except DataError as exc:
        db.rollback()
        raise ValidationError(
            "ticket", "Ошибка при создании заявки: данные некорректны"
        ) from exc
    except IntegrityError as exc:
        db.rollback()
        raise ValidationError(
            "ticket", "Ошибка при создании заявки: нарушение целостности данных"
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "ticket", "Ошибка при создании заявки: внутренняя ошибка сервера"
        ) from exc
    return ticket


def add_message_to_ticket(
    db: Session, ticket_id: int, author_id: int, content: str
) -> TicketMessage:
    """
    Добавляет сообщение в диалог заявки.

    Args:
        db: SQLAlchemy-сессия.
        ticket_id: ID заявки.
        author_id: ID автора сообщения.
        content: текст сообщения.

    Returns:
        Созданный объект TicketMessage.

    Raises:
        ValidationError: если данные некорректны или ошибка БД.
    """
    validate_message(content)

    message: TicketMessage = TicketMessage(
        ticket_id=ticket_id,
        author_id=author_id,
        content=content,
    )
    db.add(message)
    try:
        db.commit()
        db.refresh(message)
    except DataError as exc:
        db.rollback()
        raise ValidationError(
            "message", "Ошибка при добавлении сообщения: данные некорректны"
        ) from exc
    except IntegrityError as exc:
        db.rollback()
        raise ValidationError(
            "message", "Ошибка при добавлении сообщения: нарушение целостности данных"
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "message", "Ошибка при добавлении сообщения: внутренняя ошибка сервера"
        ) from exc
    return message


def change_ticket_status(
    db: Session,
    ticket_id: int,
    new_status: TicketStatus,
    changed_by: int,
    rejection_reason: Optional[str] = None,
    comment: Optional[str] = None,
) -> Ticket:
    """
    Сменить статус заявки с проверкой матрицы переходов.

    При переходе NEW -> IN_PROGRESS:
    - заполняет accepted_at,
    - считает resolve_due_at = accepted_at + sla_resolve_hours (в рабочих часах).

    При переходе IN_PROGRESS -> RESOLVED:
    - заполняет resolved_at,
    - считает auto_close_at = resolved_at + 7 рабочих дней.

    При REJECTED требует rejection_reason.
    При RESOLVED -> IN_PROGRESS (возврат в работу) требует comment.

    Args:
        db: SQLAlchemy-сессия.
        ticket_id: ID заявки.
        new_status: новый статус.
        changed_by: ID пользователя, выполняющего переход.
        rejection_reason: причина отклонения (обязательна при REJECTED).
        comment: комментарий к возврату в работу (обязателен при
            RESOLVED -> IN_PROGRESS).

    Returns:
        Обновлённый объект Ticket.

    Raises:
        ValueError: если заявка не найдена, переход запрещён или
            не указана причина/комментарий.
        ValidationError: если ошибка БД.
    """
    ticket: Optional[Ticket] = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if ticket is None:
        raise ValueError(f"Заявка #{ticket_id} не найдена")

    changer: Optional[User] = db.get(User, changed_by)
    if changer is None:
        raise ValueError(f"Пользователь #{changed_by} не найден")

    old_status: TicketStatus = ticket.status

    # Проверка матрицы переходов
    allowed: List[TicketStatus] = ALLOWED_TRANSITIONS.get(old_status, [])
    if new_status not in allowed:
        allowed_str: str = (
            ", ".join(s.value for s in allowed) if allowed else "нет переходов"
        )
        raise ValueError(
            f"Запрещён переход из {old_status.value} в {new_status.value}. "
            f"Разрешено: {allowed_str}"
        )

    # Решённую заявку закрывает заявитель через confirm_resolution()
    # или администратор. Исполнитель такого права не имеет.
    if old_status == TicketStatus.RESOLVED and changer.role != UserRole.ADMIN:
        raise ValueError(
            "Закрыть или вернуть решённую заявку может только администратор"
        )

    # Специальные проверки для RESOLVED -> IN_PROGRESS (возврат в работу)
    if old_status == TicketStatus.RESOLVED and new_status == TicketStatus.IN_PROGRESS:
        if not comment or not comment.strip():
            raise ValueError(
                "При возврате заявки в работу необходимо указать комментарий"
            )

    # Запись в историю статусов
    history: StatusHistory = StatusHistory(
        ticket_id=ticket.id,
        from_status=old_status,
        to_status=new_status,
        changed_by=changed_by,
    )
    db.add(history)

    # Применение нового статуса
    ticket.status = new_status

    now: datetime = utc_now()

    if new_status == TicketStatus.CLOSED:
        ticket.closed_at = now
        ticket.auto_close_at = None

    # NEW -> IN_PROGRESS: фиксируем принятие и считаем срок выполнения
    if old_status == TicketStatus.NEW and new_status == TicketStatus.IN_PROGRESS:
        if changer.role not in (UserRole.AGENT, UserRole.ADMIN):
            raise ValueError(
                "Принять заявку может только исполнитель или администратор"
            )
        if changer.role == UserRole.AGENT:
            ticket.agent_id = changed_by
        ticket.accepted_at = now
        category: Optional[Category] = (
            db.get(Category, ticket.category_id) if ticket.category_id else None
        )
        resolve_hours: int = (
            category.sla_resolve_hours if category else DEFAULT_SLA_HOURS
        )
        try:
            ticket.resolve_due_at = add_business_hours(db, now, resolve_hours)
        except ValidationError:
            ticket.resolve_due_at = now + timedelta(hours=resolve_hours)

    # IN_PROGRESS -> RESOLVED: фиксируем решение и считаем срок автозакрытия
    if old_status == TicketStatus.IN_PROGRESS and new_status == TicketStatus.RESOLVED:
        ticket.resolved_at = now
        try:
            ticket.auto_close_at = add_business_days(db, now, AUTO_CLOSE_BUSINESS_DAYS)
        except ValidationError:
            ticket.auto_close_at = now + timedelta(days=AUTO_CLOSE_BUSINESS_DAYS * 2)

    if new_status == TicketStatus.REJECTED:
        if not rejection_reason:
            raise ValueError("При отклонении заявки необходимо указать причину")
        ticket.rejection_reason = rejection_reason

    try:
        db.commit()
        db.refresh(ticket)
    except DataError as exc:
        db.rollback()
        raise ValidationError(
            "status", "Ошибка при смене статуса: данные некорректны"
        ) from exc
    except IntegrityError as exc:
        db.rollback()
        raise ValidationError(
            "status", "Ошибка при смене статуса: нарушение целостности данных"
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "status", "Ошибка при смене статуса: внутренняя ошибка сервера"
        ) from exc
    return ticket


def confirm_resolution(db: Session, ticket_id: int, user: User) -> Ticket:
    """
    Заявитель подтверждает решение и закрывает заявку (задача #44).

    Разрешён только для своей заявки в статусе RESOLVED.
    Переход RESOLVED -> CLOSED.

    Args:
        db: SQLAlchemy-сессия.
        ticket_id: ID заявки.
        user: текущий пользователь (должен быть заявителем).

    Returns:
        Обновлённый объект Ticket.

    Raises:
        ValueError: если заявка не найдена, не в статусе RESOLVED или
            пользователь не является заявителем.
        ValidationError: если ошибка БД.
    """
    ticket: Optional[Ticket] = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if ticket is None:
        raise ValueError(f"Заявка #{ticket_id} не найдена")
    if ticket.status != TicketStatus.RESOLVED:
        raise ValueError(
            f"Заявка #{ticket_id} не в статусе RESOLVED, подтверждение невозможно"
        )
    if ticket.requester_id != user.id:
        raise ValueError(f"Заявка #{ticket_id} не принадлежит текущему пользователю")

    ticket.closed_at = utc_now()
    ticket.status = TicketStatus.CLOSED

    history: StatusHistory = StatusHistory(
        ticket_id=ticket.id,
        from_status=TicketStatus.RESOLVED,
        to_status=TicketStatus.CLOSED,
        changed_by=user.id,
    )
    db.add(history)

    try:
        db.commit()
        db.refresh(ticket)
    except IntegrityError as exc:
        db.rollback()
        raise ValidationError(
            "status", "Ошибка при подтверждении решения: нарушение целостности"
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "status", "Ошибка при подтверждении решения: внутренняя ошибка сервера"
        ) from exc
    return ticket


def return_to_work(db: Session, ticket_id: int, user: User, comment: str) -> Ticket:
    """
    Заявитель возвращает решённую заявку в работу (задача #44).

    Разрешён только для своей заявки в статусе RESOLVED.
    Переход RESOLVED -> IN_PROGRESS, обязателен комментарий.
    Пересчитывает срок выполнения от текущего момента и сбрасывает auto_close_at.

    Args:
        db: SQLAlchemy-сессия.
        ticket_id: ID заявки.
        user: текущий пользователь (должен быть заявителем).
        comment: комментарий о причине возврата.

    Returns:
        Обновлённый объект Ticket.

    Raises:
        ValueError: если заявка не найдена, не в статусе RESOLVED,
            пользователь не заявитель или не указан комментарий.
        ValidationError: если ошибка БД.
    """
    if not comment or not comment.strip():
        raise ValueError("При возврате заявки в работу необходим комментарий")

    ticket: Optional[Ticket] = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if ticket is None:
        raise ValueError(f"Заявка #{ticket_id} не найдена")
    if ticket.status != TicketStatus.RESOLVED:
        raise ValueError(
            f"Заявка #{ticket_id} не в статусе RESOLVED, возврат невозможен"
        )
    if ticket.requester_id != user.id:
        raise ValueError(f"Заявка #{ticket_id} не принадлежит текущему пользователю")

    ticket.status = TicketStatus.IN_PROGRESS
    ticket.auto_close_at = None
    ticket.resolved_at = None

    now: datetime = utc_now()
    category: Optional[Category] = (
        db.get(Category, ticket.category_id) if ticket.category_id else None
    )
    resolve_hours: int = category.sla_resolve_hours if category else DEFAULT_SLA_HOURS
    try:
        ticket.resolve_due_at = add_business_hours(db, now, resolve_hours)
    except ValidationError:
        ticket.resolve_due_at = now + timedelta(hours=resolve_hours)

    history: StatusHistory = StatusHistory(
        ticket_id=ticket.id,
        from_status=TicketStatus.RESOLVED,
        to_status=TicketStatus.IN_PROGRESS,
        changed_by=user.id,
    )
    db.add(history)

    # Добавляем комментарий как сообщение от заявителя
    message: TicketMessage = TicketMessage(
        ticket_id=ticket.id,
        author_id=user.id,
        content=comment,
    )
    db.add(message)

    try:
        db.commit()
        db.refresh(ticket)
    except IntegrityError as exc:
        db.rollback()
        raise ValidationError(
            "status", "Ошибка при возврате в работу: нарушение целостности"
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "status", "Ошибка при возврате в работу: внутренняя ошибка сервера"
        ) from exc
    return ticket


def get_system_user(db: Session) -> User:
    """
    Возвращает или создаёт служебного пользователя для автозакрытия (задача #44).

    Служебная запись скрыта из списков пользователей.

    Args:
        db: SQLAlchemy-сессия.

    Returns:
        Объект User служебного пользователя.
    """
    user: Optional[User] = (
        db.query(User).filter(User.email == SYSTEM_USER_EMAIL).first()
    )
    if user is None:
        user = User(
            full_name=SYSTEM_USER_NAME,
            email=SYSTEM_USER_EMAIL,
            password_hash="system_account_no_login",
            role=UserRole.REQUESTER,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return user


def auto_close_resolved_tickets(db: Session) -> int:
    """
    Автоматически закрывает решённые заявки, у которых наступил срок
    автозакрытия (задача #44).

    Проверяет заявки в статусе RESOLVED с auto_close_at <= now(UTC).
    Автор автозакрытия — служебный пользователь.

    Args:
        db: SQLAlchemy-сессия.

    Returns:
        Количество закрытых заявок.
    """
    now: datetime = utc_now()
    tickets: List[Ticket] = (
        db.query(Ticket)
        .filter(
            Ticket.status == TicketStatus.RESOLVED,
            Ticket.auto_close_at <= now,
        )
        .all()
    )

    system_user: User = get_system_user(db)
    closed_count: int = 0

    for ticket in tickets:
        ticket.status = TicketStatus.CLOSED
        ticket.closed_at = now

        history: StatusHistory = StatusHistory(
            ticket_id=ticket.id,
            from_status=TicketStatus.RESOLVED,
            to_status=TicketStatus.CLOSED,
            changed_by=system_user.id,
        )
        db.add(history)
        closed_count += 1

    if closed_count > 0:
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()

    return closed_count


# ============================================================================
# Выборки заявок
# ============================================================================


def change_own_password(
    db: Session,
    user_id: int,
    current_password: str,
    new_password: str,
) -> User:
    """Меняет пароль пользователя после проверки текущего."""
    user: Optional[User] = db.get(User, user_id)
    if user is None:
        raise ValueError(f"Пользователь #{user_id} не найден")
    if not verify_password(current_password, user.password_hash):
        raise ValueError("Текущий пароль неверен")
    validate_password(new_password)
    if current_password == new_password:
        raise ValidationError(
            "new_password", "Новый пароль не должен совпадать с текущим"
        )
    user.password_hash = hash_password(new_password)
    try:
        db.commit()
        db.refresh(user)
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "password", "Ошибка при смене пароля: внутренняя ошибка сервера"
        ) from exc
    return user


def get_tickets_for_user(
    db: Session,
    user: User,
    overdue_only_accept: bool = False,
    overdue_only_resolve: bool = False,
    overdue_only: bool = False,
) -> List[Ticket]:
    """
    Возвращает список заявок с учётом роли пользователя и фильтров просрочки.

    REQUESTER видит только свои заявки (кроме служебного пользователя).
    AGENT и ADMIN видят все заявки, кроме служебного пользователя.
    При overdue_only_accept остаются заявки со статусом NEW с истёкшим
    accept_due_at, при overdue_only_resolve — IN_PROGRESS с истёкшим
    resolve_due_at. Фильтрация выполняется на уровне SQL-запроса.

    Args:
        db: SQLAlchemy-сессия.
        user: текущий пользователь.
        overdue_only_accept: только просроченные на принятии.
        overdue_only_resolve: только просроченные на выполнении.

    Returns:
        Список объектов Ticket.
    """
    if overdue_only:
        overdue_only_accept = True

    query = db.query(Ticket)

    # Скрываем служебного пользователя из списков
    query = query.filter(Ticket.requester_id != get_system_user(db).id)

    # Фильтр по роли: заявитель видит только свои заявки
    if user.role == UserRole.REQUESTER:
        query = query.filter(Ticket.requester_id == user.id)

    # Фильтр «Просроченные на принятии»: accept_due_at наступил, статус NEW
    if overdue_only_accept:
        query = query.filter(
            Ticket.accept_due_at < utc_now(),
            Ticket.status == TicketStatus.NEW,
        )

    # Фильтр «Просроченные на выполнении»: resolve_due_at наступил, статус IN_PROGRESS
    if overdue_only_resolve:
        query = query.filter(
            Ticket.resolve_due_at < utc_now(),
            Ticket.status == TicketStatus.IN_PROGRESS,
        )

    return query.all()


def get_ticket_by_id(db: Session, ticket_id: int, user: User) -> Optional[Ticket]:
    """
    Получить заявку по ID с проверкой прав доступа.

    REQUESTER может видеть только свои заявки.
    AGENT и ADMIN видят любые заявки.

    Args:
        db: SQLAlchemy-сессия.
        ticket_id: ID заявки.
        user: текущий пользователь.

    Returns:
        Объект Ticket или None, если заявка не найдена или нет доступа.
    """
    ticket: Optional[Ticket] = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if ticket is None:
        return None

    if user.role == UserRole.REQUESTER and ticket.requester_id != user.id:
        return None

    return ticket


def get_overdue_summary(db: Session, user: User) -> dict:
    """
    Возвращает сводку просроченных заявок (задачи #36, #38).

    Args:
        db: SQLAlchemy-сессия.
        user: текущий пользователь.

    Returns:
        Словарь с ключами accept_overdue_count и resolve_overdue_count.
    """
    accept_count: int = (
        db.query(func.count(Ticket.id))
        .filter(
            Ticket.accept_due_at < utc_now(),
            Ticket.status == TicketStatus.NEW,
        )
        .scalar()
    )
    resolve_count: int = (
        db.query(func.count(Ticket.id))
        .filter(
            Ticket.resolve_due_at < utc_now(),
            Ticket.status == TicketStatus.IN_PROGRESS,
        )
        .scalar()
    )

    # Заявитель видит только свои
    if user.role == UserRole.REQUESTER:
        accept_count = (
            db.query(func.count(Ticket.id))
            .filter(
                Ticket.accept_due_at < utc_now(),
                Ticket.status == TicketStatus.NEW,
                Ticket.requester_id == user.id,
            )
            .scalar()
        )
        resolve_count = (
            db.query(func.count(Ticket.id))
            .filter(
                Ticket.resolve_due_at < utc_now(),
                Ticket.status == TicketStatus.IN_PROGRESS,
                Ticket.requester_id == user.id,
            )
            .scalar()
        )

    return {
        "accept_overdue_count": accept_count or 0,
        "resolve_overdue_count": resolve_count or 0,
    }


# ============================================================================
# Опрос чата (задача #28)
# ============================================================================


def get_messages_since(
    db: Session,
    ticket_id: int,
    after_id: int = 0,
    limit: int = MESSAGES_POLL_LIMIT,
) -> List[TicketMessage]:
    """
    Читает сообщения заявки после известного ID (задача #28).

    Фильтр по ticket_id использует индекс idx_ticket_messages_ticket_id;
    сообщения возвращаются в порядке возрастания id, не более limit штук.

    Args:
        db: SQLAlchemy-сессия.
        ticket_id: ID заявки.
        after_id: ID последнего известного сообщения.
        limit: максимум сообщений за один ответ.

    Returns:
        Список новых сообщений, отсортированный по id.
    """
    return (
        db.query(TicketMessage)
        .filter(
            TicketMessage.ticket_id == ticket_id,
            TicketMessage.id > after_id,
        )
        .order_by(TicketMessage.id)
        .limit(limit)
        .all()
    )


def get_chat_updates(
    db: Session,
    ticket_id: int,
    user: User,
    after_id: int = 0,
) -> Optional[dict]:
    """
    Один ответ опроса чата: новые сообщения, курсор, статус, непрочитанные.

    Проверяет доступ к заявке. Если доступа нет или заявка не найдена,
    возвращает None.

    Args:
        db: SQLAlchemy-сессия.
        ticket_id: ID заявки.
        user: текущий пользователь.
        after_id: ID последнего известного сообщения (курсор клиента).

    Returns:
        Словарь с ключами messages, last_id, status, unread_count.
        None, если заявка не найдена или нет доступа.
    """
    ticket: Optional[Ticket] = get_ticket_by_id(db, ticket_id, user)
    if ticket is None:
        return None

    messages: List[TicketMessage] = get_messages_since(db, ticket_id, after_id)
    last_id: int = messages[-1].id if messages else after_id
    unread_count: int = sum(1 for m in messages if m.author_id != user.id)

    return {
        "messages": messages,
        "last_id": last_id,
        "status": ticket.status,
        "unread_count": unread_count,
    }


# ============================================================================
# Рабочий график и праздники (задачи #40, #41)
# ============================================================================


def get_work_schedule(db: Session) -> Optional[WorkSchedule]:
    """
    Возвращает текущие настройки рабочего графика.

    Args:
        db: SQLAlchemy-сессия.

    Returns:
        Объект WorkSchedule или None, если не настроен.
    """
    return db.query(WorkSchedule).first()


def update_work_schedule(
    db: Session,
    mon: bool,
    tue: bool,
    wed: bool,
    thu: bool,
    fri: bool,
    sat: bool,
    sun: bool,
    work_start: time,
    work_end: time,
) -> WorkSchedule:
    """
    Обновляет настройки рабочего графика (задача #41).

    Args:
        db: SQLAlchemy-сессия.
        mon..sun: флаги рабочих дней недели.
        work_start: начало рабочего дня.
        work_end: конец рабочего дня.

    Returns:
        Обновлённый объект WorkSchedule.

    Raises:
        ValidationError: если настройки некорректны.
    """
    validate_schedule(mon, tue, wed, thu, fri, sat, sun, work_start, work_end)

    schedule: Optional[WorkSchedule] = db.query(WorkSchedule).first()
    if schedule is None:
        schedule = WorkSchedule(
            mon=mon,
            tue=tue,
            wed=wed,
            thu=thu,
            fri=fri,
            sat=sat,
            sun=sun,
            work_start=work_start,
            work_end=work_end,
        )
        db.add(schedule)
    else:
        schedule.mon = mon
        schedule.tue = tue
        schedule.wed = wed
        schedule.thu = thu
        schedule.fri = fri
        schedule.sat = sat
        schedule.sun = sun
        schedule.work_start = work_start
        schedule.work_end = work_end

    try:
        db.commit()
        db.refresh(schedule)
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "schedule", "Ошибка при сохранении графика: внутренняя ошибка сервера"
        ) from exc
    recalculate_deadlines(db)
    return schedule


def get_holidays(db: Session) -> List[Holiday]:
    """
    Возвращает список праздников, отсортированный по дате.

    Args:
        db: SQLAlchemy-сессия.

    Returns:
        Список объектов Holiday.
    """
    return db.query(Holiday).order_by(Holiday.holiday_date).all()


def ensure_default_holidays(db: Session) -> int:
    """Добавляет ежегодные нерабочие праздники РФ, если их ещё нет."""
    existing: Optional[Holiday] = (
        db.query(Holiday).filter(Holiday.is_recurring.is_(True)).first()
    )
    if existing is not None:
        return 0

    for month, day, name in DEFAULT_RF_HOLIDAYS:
        db.add(
            Holiday(
                holiday_date=date(2000, month, day),
                name=name,
                is_recurring=True,
            )
        )
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "holiday",
            "Ошибка при добавлении праздников по умолчанию",
        ) from exc
    return len(DEFAULT_RF_HOLIDAYS)


def add_holiday(db: Session, holiday_date: date, name: str) -> Holiday:
    """
    Добавляет праздник (задача #41).

    Args:
        db: SQLAlchemy-сессия.
        holiday_date: дата праздника.
        name: название праздника.

    Returns:
        Созданный объект Holiday.

    Raises:
        ValidationError: если данные некорректны.
    """
    validate_holiday(holiday_date, name)

    holiday: Holiday = Holiday(
        holiday_date=holiday_date,
        name=name,
        is_recurring=False,
    )
    db.add(holiday)
    try:
        db.commit()
        db.refresh(holiday)
    except IntegrityError as exc:
        db.rollback()
        raise ValidationError("holiday", "Праздник на эту дату уже существует") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "holiday", "Ошибка при добавлении праздника: внутренняя ошибка сервера"
        ) from exc
    recalculate_deadlines(db)
    return holiday


def delete_holiday(db: Session, holiday_id: int) -> None:
    """
    Удаляет праздник по ID (задача #41).

    Args:
        db: SQLAlchemy-сессия.
        holiday_id: ID праздника.

    Raises:
        ValueError: если праздник не найден.
    """
    holiday: Optional[Holiday] = (
        db.query(Holiday).filter(Holiday.id == holiday_id).first()
    )
    if holiday is None:
        raise ValueError(f"Праздник #{holiday_id} не найден")
    db.delete(holiday)
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise ValidationError(
            "holiday", "Ошибка при удалении праздника: внутренняя ошибка сервера"
        ) from exc
    recalculate_deadlines(db)


def recalculate_acceptance_deadlines(db: Session) -> int:
    """Пересчитывает срок принятия у новых заявок."""
    tickets: List[Ticket] = (
        db.query(Ticket).filter(Ticket.status == TicketStatus.NEW).all()
    )
    updated: int = 0
    for ticket in tickets:
        category: Optional[Category] = (
            db.get(Category, ticket.category_id) if ticket.category_id else None
        )
        hours: int = category.sla_accept_hours if category else DEFAULT_SLA_ACCEPT_HOURS
        start: datetime = ticket.created_at or utc_now()
        try:
            ticket.accept_due_at = add_business_hours(db, start, hours)
        except ValidationError:
            ticket.accept_due_at = start + timedelta(hours=hours)
        updated += 1

    if updated:
        try:
            db.commit()
        except SQLAlchemyError as exc:
            db.rollback()
            raise ValidationError(
                "deadline",
                "Ошибка при пересчёте сроков принятия: внутренняя ошибка сервера",
            ) from exc
    return updated


def recalculate_deadlines(db: Session) -> int:
    """
    Пересчитывает сроки открытых заявок после изменения календаря.

    Новые и принятые заявки получают срок от исходного момента
    (создания или принятия), решённые — новый срок автозакрытия.

    Returns:
        Количество заявок, у которых сроки были обновлены.
    """
    updated: int = 0

    open_tickets: List[Ticket] = (
        db.query(Ticket)
        .filter(Ticket.status.in_([TicketStatus.NEW, TicketStatus.IN_PROGRESS]))
        .all()
    )
    for ticket in open_tickets:
        category: Optional[Category] = (
            db.get(Category, ticket.category_id) if ticket.category_id else None
        )
        if ticket.status == TicketStatus.NEW:
            hours: int = (
                category.sla_accept_hours if category else DEFAULT_SLA_ACCEPT_HOURS
            )
            start: datetime = ticket.created_at or utc_now()
            try:
                ticket.accept_due_at = add_business_hours(db, start, hours)
            except ValidationError:
                ticket.accept_due_at = start + timedelta(hours=hours)
        else:
            hours = category.sla_resolve_hours if category else DEFAULT_SLA_HOURS
            start = ticket.accepted_at or ticket.created_at or utc_now()
            try:
                ticket.resolve_due_at = add_business_hours(db, start, hours)
            except ValidationError:
                ticket.resolve_due_at = start + timedelta(hours=hours)
        updated += 1

    resolved_tickets: List[Ticket] = (
        db.query(Ticket)
        .filter(
            Ticket.status == TicketStatus.RESOLVED,
            Ticket.auto_close_at.isnot(None),
            Ticket.resolved_at.isnot(None),
        )
        .all()
    )
    for ticket in resolved_tickets:
        try:
            ticket.auto_close_at = add_business_days(
                db,
                ticket.resolved_at,
                AUTO_CLOSE_BUSINESS_DAYS,
            )
        except ValidationError:
            ticket.auto_close_at = ticket.resolved_at + timedelta(
                days=AUTO_CLOSE_BUSINESS_DAYS * 2
            )
        updated += 1

    if updated:
        try:
            db.commit()
        except SQLAlchemyError as exc:
            db.rollback()
            raise ValidationError(
                "deadline",
                "Ошибка при пересчёте сроков: внутренняя ошибка сервера",
            ) from exc
    return updated
