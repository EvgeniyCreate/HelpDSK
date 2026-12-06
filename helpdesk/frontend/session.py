"""Управление пользовательской сессией одностраничного приложения."""

from typing import TYPE_CHECKING, MutableMapping

from nicegui import app

from data import get_user_by_id

if TYPE_CHECKING:
    from models import User


# Ключи, которые относятся к входу и текущему экрану, а не к данным пользователя.
_AUTH_KEYS: tuple[str, ...] = ("user_id", "screen", "ticket_id")


def tab_storage() -> MutableMapping:
    """
    Возвращает хранилище текущей вкладки браузера.

    Вкладки не делят вход и текущий экран: в одном окне можно работать
    администратором, а в другом — исполнителем. Если хранилище вкладки
    ещё недоступно (например, вызов вне контекста страницы), используется
    общая сессия браузера.
    """
    try:
        return app.storage.tab
    except (RuntimeError, AssertionError):
        return app.storage.user


def current_user() -> "User | None":
    """Восстанавливает пользователя по ID из хранилища текущей вкладки."""
    storage = tab_storage()
    user_id: object = storage.get("user_id")

    # Одноразовый перенос старой cookie-сессии в хранилище вкладки.
    if user_id is None:
        legacy_user_id: object = app.storage.user.get("user_id")
        if legacy_user_id is not None:
            storage["user_id"] = legacy_user_id
            user_id = legacy_user_id

    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return None

    user: User | None = get_user_by_id(user_id)
    if user is None:
        logout()
    return user


def set_current_user(user_id: int) -> None:
    """
    Запоминает пользователя в текущей вкладке.

    Общая сессия браузера тоже обновляется, чтобы новая вкладка
    открывалась под последним выполнившим вход пользователем.
    """
    tab_storage()["user_id"] = user_id
    app.storage.user["user_id"] = user_id


def logout() -> None:
    """Завершает сессию текущей вкладки, сохраняя отметки о прочтении."""
    storage = tab_storage()
    for key in _AUTH_KEYS:
        storage.pop(key, None)
        app.storage.user.pop(key, None)


def _read_key(user_id: int) -> str:
    """Возвращает ключ сессии для отметок о прочтении пользователя."""
    return f"ticket_read_{user_id}"


def get_ticket_read_state(user_id: int) -> dict[int, int]:
    """
    Возвращает последние прочитанные сообщения по заявкам пользователя.

    Отметки хранятся в общем серверном хранилище, а не в cookie-сессии:
    так они переживают перезапуск приложения и смену сессии.

    Ключ — ID заявки, значение — ID последнего прочитанного сообщения.
    """
    key: str = _read_key(user_id)
    raw: object = app.storage.general.get(key)
    if raw is None:
        # Перенос старых отметок из пользовательской сессии.
        raw = app.storage.user.get(key)
        if raw is not None:
            app.storage.general[key] = raw
    if not isinstance(raw, dict):
        return {}
    state: dict[int, int] = {}
    for ticket_id, value in raw.items():
        if not isinstance(value, int) or isinstance(value, bool):
            continue
        try:
            state[int(ticket_id)] = value
        except (TypeError, ValueError):
            continue
    return state


def mark_ticket_read(user_id: int, ticket_id: int, last_message_id: int) -> None:
    """Запоминает, что все сообщения заявки прочитаны."""
    state: dict[int, int] = get_ticket_read_state(user_id)
    state[ticket_id] = max(state.get(ticket_id, 0), last_message_id)
    app.storage.general[_read_key(user_id)] = {
        str(key): value for key, value in state.items()
    }
