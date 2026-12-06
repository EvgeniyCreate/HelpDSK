"""Форма создания заявки, встроенная в карточку списка заявок."""

import logging
from typing import Callable, TYPE_CHECKING

from nicegui import ui
from sqlalchemy.exc import SQLAlchemyError

from components.errors import notify_error, safe_change, safe_click, show_field_error
from components.icons import icon
from data import create_ticket_ui, get_dictionaries
from models import ValidationError
from validation import (
    CATEGORY_MAX_LENGTH,
    DESCRIPTION_MAX_LENGTH,
    LOCATION_MAX_LENGTH,
    TITLE_MAX_LENGTH,
)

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


# Пункт выбора кабинета, который открывает поле для своего варианта.
CUSTOM_LOCATION: str = "Другой кабинет…"
DEFAULT_CATEGORY: str = "Другое"


def _dropdown_field(
    label: str,
    icon_name: str,
    options: list[str],
    initial: str | None,
    placeholder: str,
    search_placeholder: str,
    search_max_length: int,
    on_change: Callable[[str], None] | None = None,
) -> dict[str, str | None]:
    """
    Рисует поле-выпадающий список в общем стиле формы заявки.

    Возвращает состояние с выбранным значением. Поле выглядит как кнопка:
    иконка, подпись, значение и стрелка. Внутри меню есть поиск.
    """
    state: dict[str, str | None] = {"value": initial}
    with ui.element("div").classes("ticket-create-select"):
        with ui.button(color=None).props("outlined rounded no-caps").classes(
            "ticket-create-select-btn"
        ):
            ui.html(icon(icon_name), sanitize=False).classes("ticket-create-icon")
            with ui.column().classes("ticket-create-select-text"):
                ui.label(label).classes("ticket-create-select-label")
                value_label = ui.label(initial or placeholder).classes(
                    "ticket-create-select-value"
                )
            ui.icon("expand_more").classes("ticket-create-select-arrow")

        with ui.menu().classes("filter-menu cabinet-menu") as menu:
            search = (
                ui.input(placeholder=search_placeholder)
                .props(f"dense borderless maxlength={search_max_length} counter")
                .classes("filter-search")
            )
            options_box = ui.column().classes("filter-list cabinet-list")

            def choose(value: str) -> None:
                """Выбирает значение, сбрасывает поиск и закрывает меню."""
                state["value"] = value
                value_label.set_text(value)
                search.value = ""
                render_options()
                menu.close()
                if on_change is not None:
                    try:
                        on_change(value)
                    except Exception as error:
                        notify_error(f"изменить {label}", error)

            def render_options(query: str = "") -> None:
                """Показывает варианты, подходящие под поиск."""
                options_box.clear()
                with options_box:
                    for name in options:
                        if query.casefold() in name.casefold():
                            ui.menu_item(
                                name,
                                on_click=safe_click(
                                    f"выбрать {label}",
                                    lambda value=name: choose(value),
                                ),
                            )

            search.on_value_change(
                safe_change(
                    f"поиск: {label}",
                    lambda event: render_options(event.value or ""),
                )
            )
            render_options()
    return state


def render_ticket_create(
    shell: "AppShell",
    user: "User",
    on_created: Callable[[], None],
    on_cancel: Callable[[], None],
) -> None:
    """Рисует форму новой заявки внутри карточки таблицы."""
    categories: list[str] = []
    locations: list[str] = []
    try:
        categories, locations = get_dictionaries()
    except SQLAlchemyError:
        logger.exception("Не удалось загрузить справочники")

    if not categories:
        categories = [DEFAULT_CATEGORY]
    default_category: str = (
        DEFAULT_CATEGORY if DEFAULT_CATEGORY in categories else categories[0]
    )

    with ui.element("div").classes("ticket-create"):
        ui.label("Новая заявка").classes("ticket-create-title")
        title = (
            ui.input("Тема")
            .props(f"outlined rounded maxlength={TITLE_MAX_LENGTH} counter")
            .classes("ticket-create-input")
        )
        with title.add_slot("prepend"):
            ui.html(icon("pe"), sanitize=False).classes("ticket-create-icon")
        title_error = ui.label("").classes("field-error")
        title_error.set_visibility(False)

        selected_category = _dropdown_field(
            "Категория",
            "ge",
            categories,
            default_category,
            "Выберите категорию",
            "Поиск категории",
            CATEGORY_MAX_LENGTH,
        )

        selected_location = _dropdown_field(
            "Кабинет",
            "mp",
            [*locations, CUSTOM_LOCATION],
            locations[0] if locations else None,
            "Выберите кабинет",
            "Поиск кабинета",
            LOCATION_MAX_LENGTH,
            on_change=lambda value: (
                custom_location.set_visibility(value == CUSTOM_LOCATION),
                show_field_error(location_error, ""),
                refresh_state(),
            ),
        )

        custom_location = (
            ui.input("Свой кабинет")
            .props(f"outlined rounded maxlength={LOCATION_MAX_LENGTH} counter")
            .classes("ticket-create-input")
        )
        with custom_location.add_slot("prepend"):
            ui.html(icon("mp"), sanitize=False).classes("ticket-create-icon")
        custom_location.set_visibility(False)
        location_error = ui.label("").classes("field-error")
        location_error.set_visibility(False)

        description = (
            ui.textarea("Комментарий")
            .props(
                f"outlined rounded autogrow maxlength={DESCRIPTION_MAX_LENGTH} counter"
            )
            .classes("ticket-create-input")
        )
        with description.add_slot("prepend"):
            ui.html(icon("ms"), sanitize=False).classes("ticket-create-icon")
        description_error = ui.label("").classes("field-error")
        description_error.set_visibility(False)

        create_button = None

        def form_valid() -> bool:
            """Проверяет, можно ли отправлять форму."""
            if not (title.value or "").strip():
                return False
            if not (description.value or "").strip():
                return False
            location_value = selected_location["value"] or ""
            if location_value == CUSTOM_LOCATION:
                return bool((custom_location.value or "").strip())
            return bool(location_value)

        def refresh_state() -> None:
            """Обновляет доступность кнопки создания заявки."""
            if create_button is not None:
                create_button.set_enabled(form_valid())

        def submit() -> None:
            """Проверяет поля и создаёт заявку от имени заявителя."""
            show_field_error(title_error, "")
            show_field_error(description_error, "")
            show_field_error(location_error, "")

            title_text: str = (title.value or "").strip()
            description_text: str = (description.value or "").strip()
            if not title_text:
                show_field_error(title_error, "Укажите тему заявки")
                ui.notify("Укажите тему заявки", type="warning")
                return
            if not description_text:
                show_field_error(description_error, "Добавьте комментарий")
                ui.notify("Добавьте комментарий", type="warning")
                return
            location_value_text: str = selected_location["value"] or ""
            if location_value_text == CUSTOM_LOCATION:
                location_value_text = (custom_location.value or "").strip()
                if not location_value_text:
                    show_field_error(location_error, "Укажите кабинет")
                    ui.notify("Укажите кабинет", type="warning")
                    return
            if not location_value_text:
                show_field_error(location_error, "Выберите кабинет")
                ui.notify("Выберите кабинет", type="warning")
                return
            try:
                result = create_ticket_ui(
                    user,
                    title_text,
                    description_text,
                    location_value_text,
                    category=selected_category["value"],
                    custom_location=(selected_location["value"] == CUSTOM_LOCATION),
                )
            except ValidationError as error:
                field_errors = {
                    "title": title_error,
                    "description": description_error,
                    "name": location_error,
                }
                show_field_error(
                    field_errors.get(error.field, title_error),
                    error.message,
                )
                ui.notify(error.message, type="negative")
                return
            if result is None:
                ui.notify("Не удалось создать заявку", type="negative")
                return
            ui.notify("Заявка создана", type="positive")
            on_created()

        with ui.row().classes("ticket-create-actions"):
            ui.button(
                "Отмена",
                on_click=_safe_click_handler("отменить создание заявки", on_cancel),
                color=None,
            ).props("flat no-caps").classes("create-cancel")
            create_button = (
                ui.button(
                    "Создать",
                    on_click=_safe_click_handler("создать заявку", submit),
                    color=None,
                )
                .props("unelevated no-caps")
                .classes("create-submit")
            )
        refresh_state()

        title.on_value_change(
            safe_change(
                "проверка темы заявки",
                lambda _: (show_field_error(title_error, ""), refresh_state()),
            )
        )
        description.on_value_change(
            safe_change(
                "проверка комментария",
                lambda _: (show_field_error(description_error, ""), refresh_state()),
            )
        )
        custom_location.on_value_change(
            safe_change(
                "проверка кабинета",
                lambda _: (show_field_error(location_error, ""), refresh_state()),
            )
        )
