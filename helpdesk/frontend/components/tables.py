"""
Таблицы заявок, получающие готовые строки из слоя данных.

Компоненты отвечают только за разметку и не обращаются к базе напрямую.
"""

from html import escape
from typing import Sequence

from data import TicketRow


def _status_markup(row: TicketRow) -> str:
    """Собирает статус и, если нужно, отметку о просрочке."""
    if row.is_accept_overdue:
        overdue_label = "Просрочено принятие"
        overdue_tooltip = escape(f"Принять до: {row.accept_due}", quote=True)
    elif row.is_resolve_overdue:
        overdue_label = "Просрочено выполнение"
        overdue_tooltip = escape(f"Выполнить до: {row.resolve_due}", quote=True)
    else:
        overdue_label = ""
        overdue_tooltip = ""
    overdue_mark = (
        f'<span class="pill overdue-mark" title="{overdue_tooltip}">'
        f"{overdue_label}</span>"
        if overdue_label
        else ""
    )
    return (
        '<span class="ticket-status">'
        f'<span class="pill {row.status_css}">{escape(row.status)}</span>'
        f"{overdue_mark}</span>"
    )


def _due_markup(row: TicketRow) -> str:
    """Показывает срок заявки: активный этап или последний известный."""
    tooltip: str = escape(
        f"Принять до: {row.accept_due} · Выполнить до: {row.resolve_due}",
        quote=True,
    )
    if row.status == "Новая" and row.accept_due != "—":
        kind, value = "Принять до", row.accept_due
    elif row.resolve_due != "—":
        kind, value = "Выполнить до", row.resolve_due
    elif row.accept_due != "—":
        kind, value = "Принять до", row.accept_due
    else:
        return f'<span class="due-date" title="{tooltip}">—</span>'

    return (
        f'<span class="due-cell" title="{tooltip}">'
        f'<span class="due-kind">{kind}</span>'
        f'<span class="due-date">{escape(value)}</span>'
        f"</span>"
    )


def _empty_row(message: str) -> str:
    """Собирает строку-заглушку для пустого списка или ошибки загрузки."""
    return (
        f'<div class="trow" style="grid-template-columns:1fr">'
        f"<span>{escape(message)}</span></div>"
    )


def user_rows(
    rows: Sequence[TicketRow],
    empty_message: str = "Заявок пока нет",
) -> str:
    """Собирает строки таблицы заявок заявителя."""
    if not rows:
        return _empty_row(empty_message)
    return "".join(
        f'<a class="trow{" unread" if row.unread else ""}" '
        f'data-href="/tickets/{row.ticket_id}" role="button" tabindex="0">'
        f'<span data-l="Дата">{escape(row.date)}</span>'
        f'<span data-l="Срок">{_due_markup(row)}</span>'
        f'<span data-l="Статус">{_status_markup(row)}</span>'
        f'<span data-l="Кабинет">{escape(row.location)}</span>'
        f'<span data-l="Категория">{escape(row.category)}</span>'
        f'<span data-l="Тема">{escape(row.device)}</span>'
        f'<span data-l="Комментарий">{escape(row.comment)}</span>'
        f'<span data-l="Исполнитель">{escape(row.agent)}</span>'
        f"</a>"
        for row in rows
    )


def staff_rows(
    rows: Sequence[TicketRow],
    empty_message: str = "Заявок пока нет",
) -> str:
    """Собирает строки таблицы заявок для исполнителя или администратора."""
    if not rows:
        return _empty_row(empty_message)
    return "".join(
        f'<a class="trow{" unread" if row.unread else ""}" '
        f'data-href="/tickets/{row.ticket_id}" role="button" tabindex="0">'
        f'<span data-l="Дата">{escape(row.date)}</span>'
        f'<span data-l="Срок">{_due_markup(row)}</span>'
        f'<span data-l="Статус">{_status_markup(row)}</span>'
        f'<span data-l="Кабинет">{escape(row.location)}</span>'
        f'<span data-l="Категория">{escape(row.category)}</span>'
        f'<span data-l="Тема">{escape(row.device)}</span>'
        f'<span data-l="Комментарий">{escape(row.comment)}</span>'
        f'<span data-l="Исполнитель">{escape(row.agent)}</span>'
        f'<span data-l="Отправитель">{escape(row.sender)}</span>'
        f"</a>"
        for row in rows
    )
