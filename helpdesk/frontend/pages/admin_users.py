"""Управление пользователями: поиск, роли, удаление и создание."""

import logging
from typing import TYPE_CHECKING, Callable

from nicegui import ui
from sqlalchemy.exc import SQLAlchemyError

from components.avatars import avatar
from components.errors import safe_change, show_field_error
from components.forms import add_password_toggle
from components.layout import page_layout
from data import (
    UserRow,
    delete_user,
    get_all_users,
    update_user_password,
    update_user_role,
)
from models import ValidationError
from security import (
    EMAIL_FORMAT_ERROR,
    PASSWORD_FORMAT_ERROR,
    is_valid_email,
    is_valid_password,
)
from theme import ROLE_LABELS
from validation import (
    EMAIL_MAX_LENGTH,
    FULL_NAME_MAX_LENGTH,
    PASSWORD_MAX_LENGTH,
)

if TYPE_CHECKING:
    from models import User
    from pages.shell import AppShell

logger = logging.getLogger(__name__)


def _safe_click_handler(action: str, handler: Callable[[], None]) -> Callable[[], None]:
    """Логирует исключения обработчика кнопки и показывает уведомление."""

    def wrapped() -> None:
        try:
            handler()
        except Exception as error:
            logger.exception("Не удалось выполнить действие: %s", action)
            ui.notify(f"Не удалось выполнить: {action}", type="negative")

    return wrapped


def _safe_change_handler(
    action: str, handler: Callable[..., None]
) -> Callable[[object], None]:
    """Логирует исключения обработчика изменения и показывает уведомление."""

    def wrapped(event: object) -> None:
        try:
            handler(event)
        except Exception as error:
            logger.exception("Не удалось выполнить действие: %s", action)
            ui.notify(f"Не удалось выполнить: {action}", type="negative")

    return wrapped


# Ключи ролей для выпадающего меню.
ROLE_OPTIONS: dict[str, str] = {
    "REQUESTER": ROLE_LABELS["requester"],
    "AGENT": ROLE_LABELS["agent"],
    "ADMIN": ROLE_LABELS["admin"],
}


def render_admin_users(shell: "AppShell", user: "User") -> None:
    """Показывает управление пользователями с поиском и ролями."""
    role_name: str = user.role.value.lower()

    with page_layout(
        "Управление пользователями",
        role_name,
        user.full_name,
        "card main admin-users",
        email=user.email,
    ):
        with ui.element("div").classes("admin-toolbar"):
            ui.button(
                "Создать пользователя",
                icon="person_add",
                color=None,
                on_click=_safe_click_handler(
                    "открыть создание пользователя",
                    lambda: shell.go("admin_users_create"),
                ),
            ).props("unelevated no-caps").classes("admin-primary-btn")
            search = (
                ui.input(placeholder="Поиск по имени, email или роли")
                .props(f"outlined clearable maxlength={FULL_NAME_MAX_LENGTH}")
                .classes("admin-search")
            )

        rows_box = ui.element("div").classes("admin-list")

        def refresh() -> None:
            """Обновляет список пользователей под поисковый запрос."""
            rows_box.clear()
            try:
                rows = get_all_users(search.value or "")
            except SQLAlchemyError:
                logger.exception("Не удалось загрузить пользователей")
                with rows_box:
                    ui.label("Не удалось загрузить пользователей").classes(
                        "admin-empty"
                    )
                return
            with rows_box:
                if not rows:
                    ui.label("Пользователи не найдены").classes("admin-empty")
                    return
                for row in rows:
                    _user_row(shell, user, row)

        search.on_value_change(safe_change("поиск пользователей", lambda _: refresh()))
        refresh()


def _user_row(shell: "AppShell", current: "User", row: UserRow) -> None:
    """Рисует строку пользователя с ролью и удалением."""
    with ui.element("div").classes("admin-row"):
        ui.html(avatar(row.full_name, row.role_key), sanitize=False).classes(
            "admin-avatar"
        )
        with ui.element("div").classes("admin-user-info"):
            ui.label(row.full_name).classes("admin-user-name")
            ui.label(row.email).classes("admin-user-email")

        ui.select(
            ROLE_OPTIONS,
            value=row.role_key,
            with_input=True,
            on_change=_safe_change_handler(
                "изменить роль пользователя",
                lambda event, user_id=row.user_id: _change_role(
                    shell, user_id, event.value
                ),
            ),
        ).props("outlined dense popup-content-class=role-menu").classes(
            "admin-role-select"
        )

        is_self: bool = row.user_id == current.id
        ui.button(
            icon="key",
            color=None,
            on_click=_safe_click_handler(
                "открыть смену пароля",
                lambda: _password_dialog(row),
            ),
        ).props("flat round dense").classes("admin-password").tooltip("Сменить пароль")
        delete_button = (
            ui.button(
                icon="delete",
                color=None,
                on_click=_safe_click_handler(
                    "открыть удаление пользователя",
                    lambda: _confirm_delete(shell, current, row),
                ),
            )
            .props("flat round dense")
            .classes("admin-delete")
            .tooltip("Удалить пользователя")
        )
        if is_self:
            delete_button.props("disable")
            delete_button.tooltip("Нельзя удалить свой аккаунт")


def _change_role(shell: "AppShell", user_id: int, role: str) -> None:
    """Меняет роль пользователя через выпадающее меню."""
    if not role:
        return
    if update_user_role(user_id, role):
        ui.notify("Роль обновлена", type="positive")
        shell.go("admin_users")
    else:
        ui.notify("Не удалось изменить роль", type="negative")


def _password_dialog(row: UserRow) -> None:
    """Показывает смену пароля без отображения текущего значения."""
    with ui.dialog() as dialog, ui.card().classes("confirm-card"):
        ui.label(f"Новый пароль для «{row.full_name}»").classes("confirm-title")
        password = (
            ui.input("Новый пароль", password=True)
            .props(f"outlined dense maxlength={PASSWORD_MAX_LENGTH}")
            .classes("admin-password-input")
        )
        add_password_toggle(password)
        ui.label(PASSWORD_FORMAT_ERROR).classes("field-hint")
        repeat = (
            ui.input("Повторите пароль", password=True)
            .props(f"outlined dense maxlength={PASSWORD_MAX_LENGTH}")
            .classes("admin-password-input")
        )
        add_password_toggle(repeat)
        password_error = ui.label("").classes("field-error")
        password_error.set_visibility(False)
        repeat_error = ui.label("").classes("field-error")
        repeat_error.set_visibility(False)
        save_button = None

        def save_valid() -> bool:
            """Проверяет, можно ли сохранить новый пароль."""
            value: str = password.value or ""
            return is_valid_password(value) and value == (repeat.value or "")

        def refresh_save() -> None:
            """Обновляет доступность кнопки сохранения пароля."""
            if save_button is not None:
                save_button.set_enabled(save_valid())

        def save() -> None:
            """Сохраняет новый пароль после проверки."""
            show_field_error(password_error, "")
            show_field_error(repeat_error, "")
            value: str = password.value or ""
            if not is_valid_password(value):
                show_field_error(password_error, PASSWORD_FORMAT_ERROR)
                ui.notify(
                    PASSWORD_FORMAT_ERROR,
                    type="negative",
                )
                return
            if value != (repeat.value or ""):
                show_field_error(repeat_error, "Пароли не совпадают")
                ui.notify("Пароли не совпадают", type="warning")
                return
            try:
                updated = update_user_password(row.user_id, value)
            except ValidationError as error:
                show_field_error(password_error, error.message)
                ui.notify(error.message, type="negative")
                return
            if updated:
                ui.notify("Пароль изменён", type="positive")
                dialog.close()
            else:
                ui.notify("Не удалось изменить пароль", type="negative")

        with ui.row().classes("confirm-actions"):
            ui.button(
                "Отмена",
                color=None,
                on_click=_safe_click_handler(
                    "закрыть диалог смены пароля",
                    dialog.close,
                ),
            ).props("flat no-caps")
            save_button = (
                ui.button(
                    "Сохранить",
                    color=None,
                    on_click=_safe_click_handler("сохранить новый пароль", save),
                )
                .props("unelevated no-caps")
                .classes("admin-primary-btn")
            )
            save_button.set_enabled(False)
        password.on_value_change(
            safe_change(
                "проверка нового пароля",
                lambda _: (show_field_error(password_error, ""), refresh_save()),
            )
        )
        repeat.on_value_change(
            safe_change(
                "проверка повторного пароля",
                lambda _: (show_field_error(repeat_error, ""), refresh_save()),
            )
        )
    dialog.open()


def _confirm_delete(shell: "AppShell", current: "User", row: UserRow) -> None:
    """Показывает подтверждение удаления пользователя."""
    if row.user_id == current.id:
        ui.notify("Нельзя удалить свой аккаунт", type="warning")
        return

    with ui.dialog() as dialog, ui.card().classes("confirm-card"):
        ui.label(f"Удалить пользователя «{row.full_name}»?").classes("confirm-title")
        ui.label("Пользователь и его заявки будут удалены безвозвратно.").classes(
            "confirm-hint"
        )

        def remove() -> None:
            """Удаляет пользователя после подтверждения."""
            if delete_user(row.user_id):
                ui.notify("Пользователь удалён", type="positive")
                dialog.close()
                shell.go("admin_users")
            else:
                ui.notify("Не удалось удалить пользователя", type="negative")

        with ui.row().classes("confirm-actions"):
            ui.button(
                "Отмена",
                color=None,
                on_click=_safe_click_handler(
                    "закрыть диалог удаления",
                    dialog.close,
                ),
            ).props("flat no-caps")
            ui.button(
                "Удалить",
                color=None,
                on_click=_safe_click_handler("удалить пользователя", remove),
            ).props("unelevated no-caps").classes("danger-btn")
    dialog.open()


def render_admin_users_create(shell: "AppShell", user: "User") -> None:
    """Форма создания нового пользователя."""
    role_name: str = user.role.value.lower()

    with page_layout(
        "Управление пользователями",
        role_name,
        user.full_name,
        "card main admin-users",
        email=user.email,
    ):
        with ui.element("div").classes("admin-create"):
            ui.label("Новый пользователь").classes("admin-create-title")
            name = (
                ui.input("Имя")
                .props(f"outlined dense maxlength={FULL_NAME_MAX_LENGTH}")
                .classes("admin-create-input")
            )
            name_error = ui.label("").classes("field-error")
            name_error.set_visibility(False)
            email = (
                ui.input("Email")
                .props(f"outlined dense maxlength={EMAIL_MAX_LENGTH}")
                .classes("admin-create-input")
            )
            email_error = ui.label("").classes("field-error")
            email_error.set_visibility(False)
            password = (
                ui.input("Пароль", password=True)
                .props(f"outlined dense maxlength={PASSWORD_MAX_LENGTH}")
                .classes("admin-create-input")
            )
            add_password_toggle(password)
            ui.label(PASSWORD_FORMAT_ERROR).classes("field-hint")
            password_error = ui.label("").classes("field-error")
            password_error.set_visibility(False)
            role = (
                ui.select(ROLE_OPTIONS, value="REQUESTER", label="Роль")
                .props("outlined dense")
                .classes("admin-create-input")
            )
            create_button = None

            def form_valid() -> bool:
                """Проверяет, можно ли отправлять форму создания."""
                return (
                    bool((name.value or "").strip())
                    and is_valid_email(email.value or "")
                    and is_valid_password(password.value or "")
                )

            def refresh_state() -> None:
                """Обновляет доступность кнопки создания."""
                if create_button is not None:
                    create_button.set_enabled(form_valid())

            def submit() -> None:
                show_field_error(name_error, "")
                show_field_error(email_error, "")
                show_field_error(password_error, "")
                if not (name.value or "").strip():
                    show_field_error(name_error, "Укажите имя")
                    ui.notify("Укажите имя", type="warning")
                    return
                if not is_valid_email(email.value or ""):
                    show_field_error(email_error, EMAIL_FORMAT_ERROR)
                    ui.notify(EMAIL_FORMAT_ERROR, type="negative")
                    return
                if not is_valid_password(password.value or ""):
                    show_field_error(password_error, PASSWORD_FORMAT_ERROR)
                    ui.notify(PASSWORD_FORMAT_ERROR, type="negative")
                    return
                shell.create_user_from_form(
                    {
                        "name": name.value,
                        "email": email.value,
                        "password": password.value,
                        "role": role.value,
                    }
                )

            with ui.row().classes("admin-create-actions"):
                ui.button(
                    "Отмена",
                    color=None,
                    on_click=_safe_click_handler(
                        "отменить создание пользователя",
                        lambda: shell.go("admin_users"),
                    ),
                ).props("flat no-caps").classes("admin-cancel")
                create_button = (
                    ui.button(
                        "Создать",
                        color=None,
                        on_click=_safe_click_handler("создать пользователя", submit),
                    )
                    .props("unelevated no-caps")
                    .classes("admin-primary-btn")
                )
            refresh_state()
            name.on_value_change(
                safe_change(
                    "проверка имени пользователя",
                    lambda _: (show_field_error(name_error, ""), refresh_state()),
                )
            )
            email.on_value_change(
                safe_change(
                    "проверка email пользователя",
                    lambda _: (show_field_error(email_error, ""), refresh_state()),
                )
            )
            password.on_value_change(
                safe_change(
                    "проверка пароля пользователя",
                    lambda _: (show_field_error(password_error, ""), refresh_state()),
                )
            )
