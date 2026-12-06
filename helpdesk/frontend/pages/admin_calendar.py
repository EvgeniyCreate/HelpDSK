"""Админская вкладка рабочего календаря и праздников."""

import logging
from datetime import date, datetime, time
from typing import TYPE_CHECKING

from nicegui import ui

from components.errors import safe_click, show_field_error
from components.forms import date_input, time_input
from components.layout import page_layout
from data import (
    add_holiday_entry,
    delete_holiday_entry,
    get_holiday_rows,
    get_work_schedule_view,
    save_work_schedule,
)
from models import ValidationError

if TYPE_CHECKING:
    from models import User
    from pages.shell import AppShell

logger = logging.getLogger(__name__)

DAYS: tuple[tuple[str, str], ...] = (
    ("mon", "Понедельник"),
    ("tue", "Вторник"),
    ("wed", "Среда"),
    ("thu", "Четверг"),
    ("fri", "Пятница"),
    ("sat", "Суббота"),
    ("sun", "Воскресенье"),
)


def _parse_holiday_date(raw: str) -> date:
    """Разбирает дату из поля в формате ДД.ММ.ГГГГ или ISO."""
    if "-" in raw:
        return date.fromisoformat(raw)
    return datetime.strptime(raw, "%d.%m.%Y").date()


def render_admin_calendar(shell: "AppShell", user: "User") -> None:
    """Показывает настройки рабочего графика и праздников."""
    view = get_work_schedule_view()
    role_name: str = user.role.value.lower()

    with page_layout(
        "Рабочий календарь",
        role_name,
        user.full_name,
        "card main admin-users",
        email=user.email,
    ):
        with ui.element("div").classes("admin-create"):
            ui.label("Рабочий график").classes("admin-create-title")
            switches: dict[str, ui.switch] = {}
            with ui.column().classes("calendar-days"):
                for key, label in DAYS:
                    switches[key] = ui.switch(label, value=getattr(view, key))

            with ui.row().classes("calendar-time-row"):
                start_input = time_input(
                    "Начало", view.work_start, classes="calendar-time-input"
                )
                end_input = time_input(
                    "Конец", view.work_end, classes="calendar-time-input"
                )
            schedule_error = ui.label("").classes("field-error")
            schedule_error.set_visibility(False)

            def save_schedule() -> None:
                """Сохраняет рабочие дни и часы."""
                show_field_error(schedule_error, "")
                days: set[str] = {
                    key for key, switch in switches.items() if switch.value
                }
                try:
                    work_start = time.fromisoformat(start_input.value or "")
                    work_end = time.fromisoformat(end_input.value or "")
                except ValueError:
                    message = "Укажите время в формате ЧЧ:ММ"
                    show_field_error(schedule_error, message)
                    ui.notify(message, type="warning")
                    return
                try:
                    save_work_schedule(days, work_start, work_end)
                except ValidationError as error:
                    show_field_error(schedule_error, error.message)
                    ui.notify(error.message, type="negative")
                    return
                ui.notify("График сохранён", type="positive")

            ui.button(
                "Сохранить график",
                color=None,
                on_click=safe_click("сохранить график", save_schedule),
            ).props("unelevated no-caps").classes("admin-primary-btn")

        with ui.element("div").classes("admin-create"):
            ui.label("Праздники").classes("admin-create-title")
            holiday_date = date_input("Дата", classes="admin-create-input")
            holiday_name = (
                ui.input("Название")
                .props("outlined dense")
                .classes("admin-create-input")
            )
            holiday_error = ui.label("").classes("field-error")
            holiday_error.set_visibility(False)
            holidays_box = ui.element("div").classes("holiday-list")

            def refresh_holidays() -> None:
                """Перерисовывает список праздников."""
                holidays_box.clear()
                with holidays_box:
                    rows = get_holiday_rows()
                    if not rows:
                        ui.label("Праздников нет").classes("admin-empty")
                        return
                    for row in rows:
                        with ui.row().classes("holiday-row"):
                            ui.label(row.holiday_date).classes("holiday-date")
                            if row.is_recurring:
                                ui.label("ежегодно").classes("admin-tag")
                            ui.label(row.name).classes("holiday-name")
                            ui.button(
                                icon="delete",
                                color=None,
                                on_click=safe_click(
                                    "удалить праздник",
                                    lambda holiday_id=row.holiday_id: remove_holiday(
                                        holiday_id
                                    ),
                                ),
                            ).props("flat round dense").classes("holiday-delete")

            def remove_holiday(holiday_id: int) -> None:
                """Удаляет праздник."""
                try:
                    delete_holiday_entry(holiday_id)
                except (ValidationError, ValueError) as error:
                    ui.notify(str(error), type="negative")
                    return
                ui.notify("Праздник удалён", type="positive")
                refresh_holidays()

            def add_holiday() -> None:
                """Добавляет праздник из формы."""
                show_field_error(holiday_error, "")
                try:
                    parsed_date = _parse_holiday_date(holiday_date.value or "")
                except ValueError:
                    message = "Укажите дату в формате ДД.ММ.ГГГГ"
                    show_field_error(holiday_error, message)
                    ui.notify(message, type="warning")
                    return
                try:
                    add_holiday_entry(parsed_date, holiday_name.value or "")
                except ValidationError as error:
                    show_field_error(holiday_error, error.message)
                    ui.notify(error.message, type="negative")
                    return
                holiday_date.value = ""
                holiday_name.value = ""
                ui.notify("Праздник добавлен", type="positive")
                refresh_holidays()

            ui.button(
                "Добавить праздник",
                icon="add",
                color=None,
                on_click=safe_click("добавить праздник", add_holiday),
            ).props("unelevated no-caps").classes("admin-primary-btn")
            refresh_holidays()
