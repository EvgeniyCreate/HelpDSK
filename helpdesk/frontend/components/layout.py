"""
Общий каркас экранов Helpdesk.

Верхняя панель содержит имя и роль. Основные разделы открываются из
выдвижного меню-столбика: в свёрнутом виде видны только иконки, повторное
нажатие на кнопку меню разворачивает или сворачивает его. Внизу столбика
находятся аватар с карточкой аккаунта и выход.
"""

from contextlib import contextmanager
from html import escape
import logging
from typing import Callable, Iterator, Sequence

from nicegui import ui

from components.avatars import avatar
from components.errors import safe_change, show_field_error
from data import ValidationError, change_own_password
from security import PASSWORD_FORMAT_ERROR, is_valid_password
from session import current_user
from theme import ROLE_LABELS, set_role_theme
from version import APP_NAME, APP_VERSION

logger = logging.getLogger(__name__)


def _safe_click_handler(action: str, handler: Callable[[], None]) -> Callable[[], None]:
    """Логирует исключения обработчика каркаса и показывает уведомление."""

    def wrapped() -> None:
        try:
            handler()
        except Exception as error:
            logger.exception("Не удалось выполнить действие: %s", action)
            ui.notify(f"Не удалось выполнить: {action}", type="negative")

    return wrapped


_RAIL_ITEMS: dict[str, list[tuple[str, str, str]]] = {
    "requester": [
        ("Заявки", "/user", "confirmation_number"),
    ],
    "agent": [
        ("Заявки", "/user", "confirmation_number"),
    ],
    "admin": [
        ("Заявки", "/user", "confirmation_number"),
        ("Управление пользователями", "/admin/users", "manage_accounts"),
        ("Кабинеты", "/admin/locations", "meeting_room"),
        ("Рабочий календарь", "/admin/calendar", "event_note"),
    ],
}


# Названия вкладок в верхней панели.
_PAGE_TITLES: dict[str, str] = {
    "Заявки": "Заявки",
    "Профиль": "Личный кабинет",
    "Управление пользователями": "Управление пользователями",
    "Кабинеты": "Кабинеты",
    "Рабочий календарь": "Рабочий календарь",
}


def _role_class(role: str) -> str:
    """Возвращает класс каркаса для роли (сетки таблиц зависят от него)."""
    return "u" if role == "requester" else "s"


def _rail_html(active: str, role: str) -> str:
    """Собирает ссылки выдвижного меню-столбика."""
    items: Sequence[tuple[str, str, str]] = _RAIL_ITEMS.get(
        role, _RAIL_ITEMS["requester"]
    )
    links: str = "".join(
        f'<a class="rail-item{" on" if name == active else ""}" '
        f'data-href="{href}" role="button" tabindex="0">'
        f'<i class="q-icon material-icons rail-icon">{icon_name}</i>'
        f'<span class="rail-label">{escape(name)}</span></a>'
        for name, href, icon_name in items
    )
    return links


@contextmanager
def page_layout(
    active: str,
    role: str,
    username: str,
    main_classes: str = "card main",
    email: str = "",
) -> Iterator[ui.element]:
    """
    Готовит общий каркас: верхнюю панель, меню-столбик и контейнер содержимого.

    Args:
        active: подпись активного пункта меню.
        role: роль пользователя — requester, agent или admin.
        username: имя текущего пользователя.
        main_classes: CSS-классы карточки содержимого.
        email: email текущего пользователя для карточки аккаунта.

    Yields:
        Контейнер, в который страница добавляет своё содержимое.
    """
    set_role_theme(role)
    rail_ref: dict[str, ui.element] = {}

    def toggle_rail() -> None:
        """Разворачивает или сворачивает меню-столбик."""
        if "el" in rail_ref:
            rail_ref["el"].classes(toggle="open")

    with ui.element("div").classes("pg"):
        with ui.element("div").classes(f"app {_role_class(role)}"):
            with ui.dialog() as password_dialog, ui.card().classes(
                "account-password-card"
            ):
                ui.label("Смена пароля").classes("account-password-title")
                ui.label(PASSWORD_FORMAT_ERROR).classes("account-password-hint")

                def password_field(
                    label: str, placeholder: str
                ) -> tuple[ui.input, ui.label, Callable[[], None]]:
                    """Рисует поле пароля с кнопкой показа и скрытия."""
                    visible: dict[str, bool] = {"value": False}

                    def toggle() -> None:
                        """Переключает видимость пароля в поле."""
                        visible["value"] = not visible["value"]
                        if visible["value"]:
                            field.props("type=text")
                            eye.props("icon=visibility_off")
                            eye.tooltip("Скрыть пароль")
                        else:
                            field.props("type=password")
                            eye.props("icon=visibility")
                            eye.tooltip("Показать пароль")

                    with ui.element("label").classes("fld"):
                        ui.html(escape(label))
                        with ui.element("span").classes("in"):
                            field = (
                                ui.input(placeholder=placeholder, password=True)
                                .props("borderless dense maxlength=128")
                                .classes("account-password-input")
                            )
                            eye = (
                                ui.button(
                                    icon="visibility",
                                    color=None,
                                    on_click=_safe_click_handler(
                                        "переключить видимость пароля",
                                        toggle,
                                    ),
                                )
                                .props("flat round dense")
                                .classes("eye")
                                .tooltip("Показать пароль")
                            )
                        error_label = ui.label("").classes("field-error")
                        error_label.set_visibility(False)

                    def hide() -> None:
                        """Снова скрывает пароль, например при сбросе формы."""
                        if visible["value"]:
                            toggle()

                    return field, error_label, hide

                old_password, old_password_error, hide_old = password_field(
                    "Текущий пароль", ""
                )
                new_password, new_password_error, hide_new = password_field(
                    "Новый пароль", "Введите новый пароль"
                )
                repeat_password, repeat_password_error, hide_repeat = password_field(
                    "Повторите новый пароль", "Повторите новый пароль"
                )
                confirm_button = None

                def reset_password_dialog() -> None:
                    old_password.set_value("")
                    new_password.set_value("")
                    repeat_password.set_value("")
                    hide_old()
                    hide_new()
                    hide_repeat()
                    show_field_error(old_password_error, "")
                    show_field_error(new_password_error, "")
                    show_field_error(repeat_password_error, "")
                    if confirm_button is not None:
                        confirm_button.set_enabled(False)

                def validate_password_fields() -> bool:
                    old_value: str = old_password.value or ""
                    new_value: str = new_password.value or ""
                    repeat_value: str = repeat_password.value or ""

                    old_valid: bool = bool(old_value)
                    show_field_error(old_password_error, "")

                    new_valid: bool = is_valid_password(new_value)
                    show_field_error(
                        new_password_error,
                        "" if new_valid or not new_value else PASSWORD_FORMAT_ERROR,
                    )

                    if not repeat_value:
                        repeat_error: str = ""
                    elif repeat_value != new_value:
                        repeat_error = "Пароли не совпадают"
                    elif not is_valid_password(repeat_value):
                        repeat_error = PASSWORD_FORMAT_ERROR
                    else:
                        repeat_error = ""
                    show_field_error(repeat_password_error, repeat_error)
                    repeat_valid: bool = not repeat_error

                    valid = old_valid and new_valid and repeat_valid
                    if confirm_button is not None:
                        confirm_button.set_enabled(valid)
                    return valid

                def confirm_password_change() -> None:
                    if not validate_password_fields():
                        return

                    authenticated_user = current_user()
                    if authenticated_user is None:
                        ui.notify("Сессия завершена. Войдите снова.", type="negative")
                        return

                    try:
                        updated = change_own_password(
                            authenticated_user.id,
                            old_password.value or "",
                            new_password.value or "",
                        )
                    except ValueError:
                        show_field_error(
                            old_password_error,
                            "Текущий пароль неверен",
                        )
                        return
                    except ValidationError as error:
                        show_field_error(new_password_error, error.message)
                        confirm_button.set_enabled(False)
                        return

                    if not updated:
                        ui.notify("Не удалось изменить пароль", type="negative")
                        return

                    password_dialog.close()
                    reset_password_dialog()
                    ui.notify("Пароль изменён", type="positive")

                confirm_button = (
                    ui.button(
                        "Подтвердить",
                        color=None,
                        on_click=_safe_click_handler(
                            "подтвердить смену пароля",
                            confirm_password_change,
                        ),
                    )
                    .props("unelevated no-caps icon-right=check")
                    .classes("account-password-confirm btn1")
                )
                confirm_button.set_enabled(False)

                old_password.on_value_change(
                    safe_change(
                        "проверка старого пароля",
                        lambda _: validate_password_fields(),
                    )
                )
                new_password.on_value_change(
                    safe_change(
                        "проверка нового пароля",
                        lambda _: validate_password_fields(),
                    )
                )
                repeat_password.on_value_change(
                    safe_change(
                        "проверка повторного пароля",
                        lambda _: validate_password_fields(),
                    )
                )

            with ui.dialog() as account_dialog, ui.card().classes("account-card"):
                ui.html(avatar(username, role, "avatar-lg"), sanitize=False)
                ui.label(username).classes("account-name")
                ui.label(ROLE_LABELS.get(role, role)).classes("account-role")
                if email:
                    ui.label(email).classes("account-email")
                ui.label(f"{APP_NAME} · версия {APP_VERSION}").classes(
                    "account-version"
                )

                def open_password_dialog() -> None:
                    reset_password_dialog()
                    validate_password_fields()
                    account_dialog.close()
                    password_dialog.open()

                ui.button(
                    "Сменить пароль",
                    icon="lock_reset",
                    color=None,
                    on_click=_safe_click_handler(
                        "открыть смену пароля",
                        open_password_dialog,
                    ),
                ).props("outlined rounded no-caps").classes("account-password")
                ui.button(
                    "Закрыть",
                    color=None,
                    on_click=_safe_click_handler(
                        "закрыть профиль",
                        account_dialog.close,
                    ),
                ).props("flat no-caps").classes("account-close")

            with ui.element("header").classes("topbar"):
                with ui.element("div").classes("topbar-title"):
                    ui.label("Helpdesk").classes("brand")
                    ui.label("|").classes("brand-sep")
                    ui.label(_PAGE_TITLES.get(active, active)).classes("brand-page")
                with ui.element("div").classes("topbar-user"):
                    with ui.element("div").classes("topbar-user-text"):
                        ui.label(username).classes("topbar-name")
                        ui.label(ROLE_LABELS.get(role, role)).classes("topbar-role")

            with ui.element("div").classes("workspace"):
                rail = ui.element("nav").classes("rail")
                rail_ref["el"] = rail
                with rail:
                    ui.button(
                        icon="menu",
                        color=None,
                        on_click=_safe_click_handler("переключить меню", toggle_rail),
                    ).props("flat round dense").classes("rail-toggle").tooltip("Меню")
                    with ui.element("div").classes("rail-items"):
                        ui.html(_rail_html(active, role), sanitize=False).classes(
                            "slot"
                        )
                    with ui.element("div").classes("rail-bottom"):
                        with ui.button(
                            color=None,
                            on_click=_safe_click_handler(
                                "открыть профиль",
                                account_dialog.open,
                            ),
                        ).props("flat no-caps").classes("rail-item rail-profile"):
                            ui.html(
                                avatar(username, role, "rail-avatar"),
                                sanitize=False,
                            )
                            ui.label("Профиль").classes("rail-label")
                        ui.html(
                            '<a class="rail-item rail-logout" '
                            'data-href="/logout" role="button" tabindex="0">'
                            '<i class="q-icon material-icons rail-icon">logout</i>'
                            '<span class="rail-label">Выйти</span></a>',
                            sanitize=False,
                        ).classes("slot")

                with ui.element("div").classes(main_classes) as main:
                    yield main


def scroll_chat_to_bottom() -> None:
    """
    Прокручивает ленту чата к последнему сообщению после отрисовки страницы.

    Небольшая задержка нужна, потому что лента строится клиентом уже после
    загрузки страницы; без неё прокрутка срабатывает до появления сообщений.
    """

    def _scroll() -> None:
        ui.run_javascript(
            "const m = document.querySelector('.msgs'); "
            "if (m) m.scrollTop = m.scrollHeight;"
        )

    ui.timer(0.3, _scroll, once=True)
