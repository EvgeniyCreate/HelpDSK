"""Управление кабинетами: создание, поиск и удаление."""

import logging
from typing import TYPE_CHECKING, Callable

from nicegui import ui
from sqlalchemy.exc import SQLAlchemyError

from components.errors import safe_change, show_field_error
from components.layout import page_layout
from data import (
    LocationRow,
    create_location,
    delete_location,
    get_all_locations,
)
from models import ValidationError
from validation import LOCATION_MAX_LENGTH

if TYPE_CHECKING:
    from models import User
    from pages.shell import AppShell

logger = logging.getLogger(__name__)


def _safe_click_handler(
    action: str, handler: Callable[..., None]
) -> Callable[..., None]:
    """Логирует исключения обработчика кнопки и показывает уведомление."""

    def wrapped(*args, **kwargs) -> None:
        try:
            handler(*args, **kwargs)
        except Exception as error:
            logger.exception("Не удалось выполнить действие: %s", action)
            ui.notify(f"Не удалось выполнить: {action}", type="negative")

    return wrapped


def render_admin_locations(shell: "AppShell", user: "User") -> None:
    """Показывает список кабинетов с созданием и поиском."""
    role_name: str = user.role.value.lower()

    with page_layout(
        "Кабинеты",
        role_name,
        user.full_name,
        "card main admin-users",
        email=user.email,
    ):
        with ui.element("div").classes("admin-toolbar"):
            with ui.element("div").classes("cabinet-create-row"):
                name_input = (
                    ui.input("Название кабинета")
                    .props(f"outlined maxlength={LOCATION_MAX_LENGTH}")
                    .classes("admin-search")
                )
                name_error = ui.label("").classes("field-error")
                name_error.set_visibility(False)
                add_button = (
                    ui.button(
                        "Добавить",
                        icon="add",
                        color=None,
                        on_click=_safe_click_handler(
                            "создать кабинет",
                            lambda: add_location(),
                        ),
                    )
                    .props("unelevated no-caps")
                    .classes("admin-primary-btn")
                )
            search = (
                ui.input(placeholder="Поиск кабинета")
                .props(f"outlined clearable maxlength={LOCATION_MAX_LENGTH}")
                .classes("admin-search")
            )

        rows_box = ui.element("div").classes("admin-list")

        def add_location() -> None:
            """Создаёт кабинет и обновляет список."""
            show_field_error(name_error, "")
            try:
                created = create_location(name_input.value or "")
            except ValidationError as error:
                show_field_error(name_error, error.message)
                ui.notify(error.message, type="negative")
                return
            if created:
                ui.notify("Кабинет создан", type="positive")
                name_input.value = ""
                refresh()
            else:
                message = "Кабинет с таким названием уже существует"
                show_field_error(name_error, message)
                ui.notify(message, type="warning")

        name_input.on_value_change(
            safe_change(
                "проверка названия кабинета",
                lambda _: (
                    show_field_error(name_error, ""),
                    add_button.set_enabled(bool((name_input.value or "").strip())),
                ),
            )
        )
        add_button.set_enabled(False)

        def refresh() -> None:
            """Обновляет список под поисковый запрос."""
            rows_box.clear()
            try:
                rows = get_all_locations(search.value or "")
            except SQLAlchemyError:
                logger.exception("Не удалось загрузить кабинеты")
                with rows_box:
                    ui.label("Не удалось загрузить кабинеты").classes("admin-empty")
                return
            with rows_box:
                if not rows:
                    ui.label("Кабинеты не найдены").classes("admin-empty")
                    return
                for row in rows:
                    _location_row(row, refresh)

        search.on_value_change(safe_change("поиск кабинетов", lambda _: refresh()))
        refresh()


def _location_row(row: LocationRow, refresh) -> None:
    """Рисует строку кабинета."""
    with ui.element("div").classes("admin-row location-row"):
        with ui.element("div").classes("admin-user-info"):
            ui.label(row.name).classes("admin-user-name")
            label: str = "Свой кабинет" if row.is_custom else "Стандартный"
            ui.label(label).classes("admin-tag" + (" custom" if row.is_custom else ""))
        ui.label(f"Заявок: {row.tickets}").classes("admin-location-count")
        delete_button = (
            ui.button(
                icon="delete",
                color=None,
                on_click=_safe_click_handler(
                    "открыть удаление кабинета",
                    lambda: _confirm_delete(row, refresh),
                ),
            )
            .props("flat round dense")
            .classes("admin-delete")
            .tooltip("Удалить кабинет")
        )
        if row.tickets:
            delete_button.props("disable")
            delete_button.tooltip("Кабинет используется в заявках")


def _confirm_delete(row: LocationRow, refresh) -> None:
    """Показывает подтверждение удаления кабинета."""
    if row.tickets:
        ui.notify("Кабинет используется в заявках", type="warning")
        return

    with ui.dialog() as dialog, ui.card().classes("confirm-card"):
        ui.label(f"Удалить кабинет «{row.name}»?").classes("confirm-title")
        ui.label("Кабинет будет удалён из справочника.").classes("confirm-hint")

        def remove() -> None:
            if delete_location(row.location_id):
                ui.notify("Кабинет удалён", type="positive")
                dialog.close()
                refresh()
            else:
                ui.notify("Не удалось удалить кабинет", type="negative")

        with ui.row().classes("confirm-actions"):
            ui.button(
                "Отмена",
                color=None,
                on_click=_safe_click_handler(
                    "закрыть диалог удаления кабинета",
                    dialog.close,
                ),
            ).props("flat no-caps")
            ui.button(
                "Удалить",
                color=None,
                on_click=_safe_click_handler("удалить кабинет", remove),
            ).props("unelevated no-caps").classes("danger-btn")
    dialog.open()
