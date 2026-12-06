"""
Интерактивная шапка таблицы заявок с фильтрами и поиском.

Дата фильтруется диапазоном через календарь, статус, исполнитель и отправитель —
выпадающим меню с поисковой строкой. Тема и комментарий остаются подписями
своих столбцов. Над таблицей — отдельный поиск по заявкам.
"""

from datetime import date, datetime
import logging
from typing import Callable

from nicegui import ui

from data import TicketFilterOptions, TicketFilters
from components.errors import safe_change
from components.forms import date_input
from validation import TITLE_MAX_LENGTH

logger = logging.getLogger(__name__)


def _safe_click_handler(
    action: str, handler: Callable[..., None]
) -> Callable[..., None]:
    """Логирует исключения обработчика фильтра и показывает уведомление."""

    def wrapped(*args, **kwargs) -> None:
        try:
            handler(*args, **kwargs)
        except Exception as error:
            logger.exception("Не удалось выполнить действие фильтра: %s", action)
            ui.notify(f"Не удалось выполнить: {action}", type="negative")

    return wrapped


def search_bar(
    filters: TicketFilters,
    on_search: Callable[[], None],
) -> None:
    """
    Рисует поиск по теме и переключатели просрочки принятия и выполнения.

    Args:
        filters: текущие фильтры списка (поиск и просрочка сохраняются в них).
        on_search: обновляет строки таблицы без перерисовки поиска.
    """
    with ui.element("div").classes("ticket-search"):
        with ui.element("div").classes("search-field"):
            ui.icon("search").classes("search-icon")
            field = (
                ui.input(
                    value=filters.search or "",
                    placeholder="Поиск по теме и сообщениям",
                )
                .props(
                    f"borderless dense clearable maxlength={TITLE_MAX_LENGTH} counter"
                )
                .classes("search-input")
            )

        accept_overdue_button = (
            ui.button("Просроченные на принятие", icon="schedule", color=None)
            .props("flat no-caps")
            .classes("overdue-filter")
        )
        if filters.overdue_only:
            accept_overdue_button.classes(add="active")

        resolve_overdue_button = (
            ui.button("Просроченные на выполнение", icon="schedule", color=None)
            .props("flat no-caps")
            .classes("overdue-filter")
        )
        if filters.resolve_overdue_only:
            resolve_overdue_button.classes(add="active")

        def update() -> None:
            """Сохраняет запрос и обновляет строки основной таблицы."""
            filters.search = (field.value or "").strip()
            on_search()

        def toggle_accept_overdue() -> None:
            """Включает фильтр просроченных на принятии заявок."""
            filters.overdue_only = not filters.overdue_only
            if filters.overdue_only:
                filters.resolve_overdue_only = False
                resolve_overdue_button.classes(remove="active")
                accept_overdue_button.classes(add="active")
            else:
                accept_overdue_button.classes(remove="active")
            on_search()

        def toggle_resolve_overdue() -> None:
            """Включает фильтр просроченных на выполнении заявок."""
            filters.resolve_overdue_only = not filters.resolve_overdue_only
            if filters.resolve_overdue_only:
                filters.overdue_only = False
                accept_overdue_button.classes(remove="active")
                resolve_overdue_button.classes(add="active")
            else:
                resolve_overdue_button.classes(remove="active")
            on_search()

        field.on_value_change(safe_change("поиск заявок", lambda _: update()))
        accept_overdue_button.on_click(toggle_accept_overdue)
        resolve_overdue_button.on_click(toggle_resolve_overdue)


def filter_header(
    is_staff: bool,
    filters: TicketFilters,
    options: TicketFilterOptions,
    on_change: Callable[[], None],
) -> None:
    """Рисует шапку таблицы с фильтрами для каждой колонки."""
    with ui.element("div").classes("trow head filters"):
        _date_cell(filters, on_change)
        _sort_due_cell(filters, on_change)
        _select_cell(
            "Статус",
            filters.status,
            options.statuses,
            lambda value: setattr(filters, "status", value),
            on_change,
        )
        _select_cell(
            "Кабинет",
            filters.location,
            options.locations,
            lambda value: setattr(filters, "location", value),
            on_change,
        )
        _select_cell(
            "Категория",
            filters.category,
            options.categories,
            lambda value: setattr(filters, "category", value),
            on_change,
        )
        _static_cell("Тема")
        _static_cell("Комментарий")
        _select_cell(
            "Исполнитель",
            filters.executor,
            options.executors,
            lambda value: setattr(filters, "executor", value),
            on_change,
        )
        if is_staff:
            _select_cell(
                "Отправитель",
                filters.sender,
                options.senders,
                lambda value: setattr(filters, "sender", value),
                on_change,
            )


def _sort_due_cell(
    filters: TicketFilters,
    on_change: Callable[[], None],
) -> None:
    """Рисует сортировку по актуальному сроку заявки в заголовке."""
    arrows: dict[str | None, str] = {
        None: "↕",
        "asc": "↑",
        "desc": "↓",
    }
    direction: str | None = (
        filters.sort_due if filters.sort_due in ("asc", "desc") else None
    )
    with ui.element("div").classes("filter-cell"):
        button = (
            ui.button(color=None)
            .props("flat dense no-caps")
            .classes(f"filter-btn sort-due-btn{' active' if direction else ''}")
        )
        with button:
            ui.label("Срок").classes("filter-text")
            arrow = ui.label(arrows[direction]).classes("sort-arrow")
        button.tooltip("Сортировка по актуальному сроку")

        def toggle() -> None:
            """Переключает сортировку: нет → ↑ → ↓ → нет."""
            if direction is None:
                filters.sort_due = "asc"
            elif direction == "asc":
                filters.sort_due = "desc"
            else:
                filters.sort_due = None
            on_change()

        button.on_click(_safe_click_handler("сортировка: срок", toggle))


def _static_cell(header: str) -> None:
    """Рисует обычную подпись столбца без фильтра."""
    with ui.element("div").classes("filter-cell static"):
        ui.label(header).classes("filter-static")


def _date_cell(filters: TicketFilters, on_change: Callable[[], None]) -> None:
    """Рисует фильтр даты с выбором промежутка в календаре."""
    active: bool = bool(filters.date_from or filters.date_to)
    with ui.element("div").classes("filter-cell"):
        with ui.button(color=None).props("flat dense no-caps").classes(
            f"filter-btn{' active' if active else ''}"
        ):
            ui.label("Дата").classes("filter-text")
            ui.icon("calendar_month").classes("filter-icon")
            with ui.menu().classes("filter-menu date-menu") as menu:
                date_from = date_input(
                    "С", _date_value(filters.date_from), classes="filter-date"
                )
                date_to = date_input(
                    "По", _date_value(filters.date_to), classes="filter-date"
                )

                def apply() -> None:
                    """Применяет выбранный промежуток дат."""
                    filters.date_from = _parse_date(date_from.value)
                    filters.date_to = _parse_date(date_to.value)
                    menu.close()
                    on_change()

                def reset() -> None:
                    """Сбрасывает фильтр даты."""
                    filters.date_from = None
                    filters.date_to = None
                    menu.close()
                    on_change()

                with ui.row().classes("filter-actions"):
                    ui.button(
                        "Сбросить",
                        on_click=_safe_click_handler("сбросить даты", reset),
                    ).props("flat dense no-caps").classes("filter-reset")
                    ui.button(
                        "Применить",
                        on_click=_safe_click_handler("применить даты", apply),
                    ).props("unelevated dense no-caps").classes("filter-apply")


def _select_cell(
    header: str,
    current: str | None,
    options: list[str],
    setter: Callable[[str | None], None],
    on_change: Callable[[], None],
) -> None:
    """Рисует фильтр колонки: меню с поиском и списком значений."""
    with ui.element("div").classes("filter-cell"):
        with ui.button(color=None).props("flat dense no-caps").classes(
            f"filter-btn{' active' if current else ''}"
        ):
            ui.label(header).classes("filter-text")
            ui.icon("expand_more").classes("filter-icon")
            with ui.menu().classes("filter-menu") as menu:
                search = (
                    ui.input(placeholder="Поиск")
                    .props(f"dense borderless maxlength={TITLE_MAX_LENGTH} counter")
                    .classes("filter-search")
                )
                options_box = ui.column().classes("filter-list")

                def choose(value: str | None) -> None:
                    """Применяет выбранное значение фильтра."""
                    setter(value)
                    menu.close()
                    on_change()

                def render_options(query: str = "") -> None:
                    """Обновляет список значений под поисковый запрос."""
                    options_box.clear()
                    with options_box:
                        ui.menu_item(
                            "Все",
                            on_click=_safe_click_handler(
                                f"сбросить фильтр «{header}»",
                                lambda: choose(None),
                            ),
                        )
                        for value in options:
                            if query.casefold() in value.casefold():
                                ui.menu_item(
                                    value,
                                    on_click=_safe_click_handler(
                                        f"выбрать значение фильтра «{header}»",
                                        lambda v=value: choose(v),
                                    ),
                                )

                search.on_value_change(
                    safe_change(
                        f"поиск значений фильтра «{header}»",
                        lambda event: render_options(event.value or ""),
                    )
                )
                render_options()


def _date_value(value: date | None) -> str:
    """Преобразует дату в строку для поля выбора даты."""
    return value.strftime("%d.%m.%Y") if value else ""


def _parse_date(value: str | None) -> date | None:
    """Разбирает дату из поля, игнорируя пустое или неверное значение."""
    if not value:
        return None
    try:
        if "-" in value:
            return date.fromisoformat(value)
        return datetime.strptime(value, "%d.%m.%Y").date()
    except ValueError:
        return None
