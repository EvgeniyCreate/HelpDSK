"""Поля форм для страниц Helpdesk."""

from html import escape
from typing import Sequence

from nicegui import ui

from components.icons import icon


def add_password_toggle(field: ui.input) -> None:
    """Добавляет в поле пароля кнопку показа и скрытия значения."""
    visible: dict[str, bool] = {"value": False}

    def toggle() -> None:
        """Переключает видимость пароля."""
        visible["value"] = not visible["value"]
        if visible["value"]:
            field.props("type=text")
            button.props("icon=visibility_off")
            button.tooltip("Скрыть пароль")
        else:
            field.props("type=password")
            button.props("icon=visibility")
            button.tooltip("Показать пароль")

    with field.add_slot("append"):
        button = (
            ui.button(icon="visibility", color=None, on_click=toggle)
            .props("flat round dense")
            .classes("password-eye")
            .tooltip("Показать пароль")
        )


def time_input(label: str, value: str = "", *, classes: str = "") -> ui.input:
    """Рисует поле времени с фирменным пикером вместо системного."""
    with ui.input(label, value=value).props("outlined dense").classes(classes) as field:
        with ui.menu().props("no-parent-event") as menu:
            with ui.time().bind_value(field).props("format24h"):
                with ui.row().classes("picker-actions"):
                    ui.button("Готово", on_click=menu.close).props("flat no-caps")
        with field.add_slot("append"):
            ui.icon("schedule").classes("picker-icon").tooltip("Выбрать время").on(
                "click", menu.open
            )
        field.on("click", menu.open)
    return field


def date_input(label: str, value: str = "", *, classes: str = "") -> ui.input:
    """Рисует поле даты с фирменным календарём вместо системного."""
    with (
        ui.input(label, value=value, placeholder="ДД.ММ.ГГГГ")
        .props("outlined dense readonly")
        .classes(classes) as field
    ):
        with ui.menu().props("no-parent-event") as menu:
            with ui.date(mask="DD.MM.YYYY").props("minimal").bind_value(field):
                with ui.row().classes("picker-actions"):
                    ui.button("Готово", on_click=menu.close).props("flat no-caps")
        with field.add_slot("append"):
            ui.icon("calendar_month").classes("picker-icon").tooltip("Выбрать дату").on(
                "click", menu.open
            )
        field.on("click", menu.open)
    return field


def icon_field(
    icon_name: str,
    placeholder: str,
    list_id: str | None = None,
    options: Sequence[str] = (),
) -> str:
    """
    Собирает поле формы с иконкой слева.

    Args:
        icon_name: идентификатор иконки в SVG-спрайте.
        placeholder: подсказка внутри поля.
        list_id: идентификатор списка автодополнения (необязательно).
        options: значения автодополнения из справочника.
    """
    list_attr: str = f' list="{escape(list_id)}"' if list_id else ""
    datalist: str = ""
    if list_id:
        datalist = (
            f'<datalist id="{escape(list_id)}">'
            + "".join(f'<option value="{escape(option)}">' for option in options)
            + "</datalist>"
        )
    return (
        f'<label class="ff">{icon(icon_name)}'
        f'<input placeholder="{escape(placeholder)}"{list_attr}></label>{datalist}'
    )
