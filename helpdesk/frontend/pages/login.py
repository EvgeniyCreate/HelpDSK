"""Экран входа пользователей Helpdesk."""

import logging
from typing import TYPE_CHECKING, Callable

from nicegui import ui
from sqlalchemy.exc import SQLAlchemyError

from components.errors import safe_change, show_field_error
from components.icons import icon
from data import authenticate_user
from security import EMAIL_FORMAT_ERROR, is_valid_email
from session import set_current_user
from theme import set_role_theme
from validation import EMAIL_MAX_LENGTH, PASSWORD_MAX_LENGTH

if TYPE_CHECKING:
    from pages.shell import AppShell

logger = logging.getLogger(__name__)


def _safe_handler(action: str, handler: Callable[[], None]) -> Callable[[], None]:
    """Логирует исключения обработчика интерфейса и показывает уведомление."""

    def wrapped() -> None:
        try:
            handler()
        except Exception as error:
            logger.exception("Не удалось выполнить действие: %s", action)
            ui.notify(f"Не удалось выполнить: {action}", type="negative")

    return wrapped


def render_login(shell: "AppShell") -> None:
    """Рисует форму входа и создаёт пользовательскую сессию."""
    set_role_theme("requester")
    ui.query(".nicegui-content").classes(add="login-content")

    password_visible: dict[str, bool] = {"value": False}

    with ui.element("div").classes("pg login-page"):
        with ui.element("section").classes("lgn"):
            with ui.element("div").classes("lf"):
                ui.html("<h1>Войти в аккаунт</h1>")
                with ui.element("div").classes("grp"):
                    with ui.element("label").classes("fld"):
                        ui.html("Email")
                        with ui.element("span").classes("in"):
                            email_input = (
                                ui.input(placeholder="Введите email")
                                .props(
                                    f"borderless dense maxlength={EMAIL_MAX_LENGTH} counter"
                                )
                                .classes("login-input")
                            )
                            email_error = ui.label("").classes("field-error")
                            email_error.set_visibility(False)
                    with ui.element("label").classes("fld"):
                        ui.html("Пароль")
                        with ui.element("span").classes("in"):
                            password_input = (
                                ui.input(
                                    placeholder="Введите пароль",
                                    password=True,
                                )
                                .props(
                                    f"borderless dense maxlength={PASSWORD_MAX_LENGTH} counter"
                                )
                                .classes("login-input")
                            )
                            password_error = ui.label("").classes("field-error")
                            password_error.set_visibility(False)

                            def toggle_password() -> None:
                                """Переключает видимость пароля."""
                                password_visible["value"] = not password_visible[
                                    "value"
                                ]
                                if password_visible["value"]:
                                    password_input.props("type=text")
                                    eye.props("icon=visibility_off")
                                else:
                                    password_input.props("type=password")
                                    eye.props("icon=visibility")

                            eye = (
                                ui.button(
                                    icon="visibility",
                                    color=None,
                                    on_click=_safe_handler(
                                        "переключить видимость пароля",
                                        toggle_password,
                                    ),
                                )
                                .props("flat round dense")
                                .classes("eye")
                                .tooltip("Показать пароль")
                            )

                login_button = None

                def login_valid() -> bool:
                    """Проверяет, заполнены ли поля входа."""
                    return bool((email_input.value or "").strip()) and bool(
                        password_input.value or ""
                    )

                def refresh_state() -> None:
                    """Обновляет доступность кнопки входа."""
                    if login_button is not None:
                        login_button.set_enabled(login_valid())

                def submit_login() -> None:
                    """Проверяет пароль и открывает рабочий экран роли."""
                    show_field_error(email_error, "")
                    show_field_error(password_error, "")
                    email: str = (email_input.value or "").strip()
                    password: str = password_input.value or ""
                    if not is_valid_email(email):
                        show_field_error(email_error, EMAIL_FORMAT_ERROR)
                        ui.notify(
                            EMAIL_FORMAT_ERROR,
                            type="negative",
                            position="top",
                        )
                        return
                    if not password:
                        show_field_error(password_error, "Введите пароль")
                        ui.notify("Введите пароль", type="warning", position="top")
                        return
                    try:
                        user = authenticate_user(email, password)
                    except SQLAlchemyError:
                        logger.exception("Не удалось проверить учётные данные")
                        ui.notify(
                            "Сервис входа временно недоступен",
                            type="negative",
                            position="top",
                        )
                        return

                    if user is None:
                        ui.notify(
                            "Неверный email или пароль",
                            type="negative",
                            position="top",
                        )
                        return

                    set_current_user(user.id)
                    shell.go("home")

                submit_handler = _safe_handler("войти в систему", submit_login)
                password_input.on("keydown.enter", submit_handler)
                email_input.on("keydown.enter", submit_handler)
                login_button = (
                    ui.button(
                        on_click=submit_handler,
                        color=None,
                    )
                    .classes("btn1")
                    .props("flat no-caps")
                )
                with login_button:
                    ui.html("Войти")
                    ui.html(icon("ar"), sanitize=False).classes("btn-icon")
                refresh_state()
                email_input.on_value_change(
                    safe_change(
                        "проверка email",
                        lambda _: (
                            show_field_error(email_error, ""),
                            refresh_state(),
                        ),
                    )
                )
                password_input.on_value_change(
                    safe_change(
                        "проверка пароля",
                        lambda _: (
                            show_field_error(password_error, ""),
                            refresh_state(),
                        ),
                    )
                )
