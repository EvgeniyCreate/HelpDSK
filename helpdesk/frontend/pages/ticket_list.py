"""Список заявок с сортировкой, подсветкой новых сообщений и фильтрами."""

import logging
from typing import TYPE_CHECKING

from nicegui import ui
from sqlalchemy.exc import SQLAlchemyError

from components.filters import filter_header, search_bar
from components.layout import page_layout
from components.tables import staff_rows, user_rows
from data import (
    TicketFilterOptions,
    get_filter_options,
    get_ticket_summary,
    get_tickets,
)
from pages.ticket_form import render_ticket_create
from session import get_ticket_read_state
from typing import Callable

if TYPE_CHECKING:
    from models import User
    from pages.shell import AppShell

logger = logging.getLogger(__name__)


def _safe_handler(action: str, handler: Callable[..., None]) -> Callable[..., None]:
    """Логирует исключения обработчика интерфейса и показывает уведомление."""

    def wrapped(*args, **kwargs) -> None:
        try:
            handler(*args, **kwargs)
        except Exception as error:
            logger.exception("Не удалось выполнить действие: %s", action)
            ui.notify(f"Не удалось выполнить: {action}", type="negative")

    return wrapped


def _render_summary(shell: "AppShell", user: "User") -> None:
    """Показывает администратору сводку по статусам и просроченным заявкам."""
    try:
        summary = get_ticket_summary(user)
    except SQLAlchemyError:
        logger.exception("Не удалось загрузить сводку заявок")
        return

    def apply_status(label: str) -> None:
        """Фильтрует список по выбранному статусу."""
        shell.filters.status = label
        shell.filters.overdue_only = False
        shell.filters.resolve_overdue_only = False
        shell.go("home")

    def apply_overdue_accept() -> None:
        """Фильтрует список по просроченным на принятие."""
        shell.filters.status = None
        shell.filters.overdue_only = True
        shell.filters.resolve_overdue_only = False
        shell.go("home")

    def apply_overdue_resolve() -> None:
        """Фильтрует список по просроченным на выполнение."""
        shell.filters.status = None
        shell.filters.overdue_only = False
        shell.filters.resolve_overdue_only = True
        shell.go("home")

    items: list[tuple[str, int, str, Callable[[], None]]] = [
        ("Новая", summary.new, "", lambda: apply_status("Новая")),
        ("В работе", summary.in_progress, "", lambda: apply_status("В работе")),
        ("Решена", summary.resolved, "", lambda: apply_status("Решена")),
        ("Закрыта", summary.closed, "", lambda: apply_status("Закрыта")),
        ("Отклонена", summary.rejected, "", lambda: apply_status("Отклонена")),
        (
            "Просрочено принятие",
            summary.accept_overdue,
            "summary-overdue",
            apply_overdue_accept,
        ),
        (
            "Просрочено выполнение",
            summary.resolve_overdue,
            "summary-overdue",
            apply_overdue_resolve,
        ),
    ]

    with ui.element("div").classes("summary-grid"):
        for label, value, css_class, handler in items:
            card = (
                ui.button(
                    color=None,
                    on_click=_safe_handler(f"фильтр «{label}»", handler),
                )
                .props("flat no-caps")
                .classes(f"summary-card {css_class}".strip())
            )
            with card:
                ui.label(str(value)).classes("summary-value")
                ui.label(label).classes("summary-label")


def render_ticket_list(shell: "AppShell", user: "User") -> None:
    """Показывает заявки роли с фильтрами и подсветкой новых сообщений."""
    is_staff: bool = user.role.value in ("AGENT", "ADMIN")
    options = TicketFilterOptions([], [], [], [], [])
    try:
        options = get_filter_options(user)
    except SQLAlchemyError:
        logger.exception("Не удалось загрузить значения фильтров")

    def rows_markup() -> str:
        """Собирает строки таблицы по текущим фильтрам и поиску."""
        try:
            rows = get_tickets(user, shell.filters, get_ticket_read_state(user.id))
        except SQLAlchemyError:
            logger.exception("Не удалось загрузить заявки")
            empty: str = (
                "Не удалось загрузить заявки. " "Проверьте подключение к базе данных."
            )
            return staff_rows([], empty) if is_staff else user_rows([], empty)

        if shell.filters.is_active():
            empty = "Нет заявок по выбранным фильтрам"
        else:
            empty = "Заявок пока нет"
        return staff_rows(rows, empty) if is_staff else user_rows(rows, empty)

    role_name: str = user.role.value.lower()
    with page_layout("Заявки", role_name, user.full_name, email=user.email):
        if not is_staff:

            def open_form() -> None:
                """Показывает форму создания заявки вместо таблицы."""
                list_view.set_visibility(False)
                form_view.set_visibility(True)

            def close_form() -> None:
                """Возвращает таблицу заявок."""
                form_view.set_visibility(False)
                list_view.set_visibility(True)

        list_view = ui.element("div").classes("list-view")
        with list_view:
            search_bar(shell.filters, lambda: refresh_rows())
            if user.role.value == "ADMIN":
                _render_summary(shell, user)
            filter_header(
                is_staff,
                shell.filters,
                options,
                on_change=_safe_handler(
                    "применить фильтры заявок",
                    lambda: shell.go("home"),
                ),
            )
            rows_container = ui.element("div").classes("rows")

            def refresh_rows() -> None:
                """Перерисовывает только строки таблицы под поиск."""
                rows_container.clear()
                with rows_container:
                    ui.html(rows_markup(), sanitize=False)

            refresh_rows()

            if not is_staff:
                with ui.element("div").classes("table-footer"):
                    ui.button(
                        "Создать заявку",
                        icon="add",
                        color=None,
                        on_click=_safe_handler(
                            "открыть создание заявки",
                            open_form,
                        ),
                    ).props("unelevated no-caps").classes("create-ticket-btn")

        if not is_staff:
            form_view = ui.element("div").classes("create-view")
            form_view.set_visibility(False)
            with form_view:
                render_ticket_create(
                    shell,
                    user,
                    on_created=lambda: shell.go("home"),
                    on_cancel=close_form,
                )
