"""Единые функции показа ошибок интерфейса."""

import logging
from typing import Callable

from nicegui import ui

logger = logging.getLogger(__name__)


def error_message(error: Exception) -> str:
    """Возвращает безопасный текст ошибки для пользователя."""
    message = getattr(error, "message", None)
    if isinstance(message, str) and message:
        return message
    return "Не удалось выполнить действие. Попробуйте ещё раз."


def notify_error(action: str, error: Exception) -> None:
    """Пишет ошибку в лог и показывает пользователю понятный текст."""
    logger.exception("Не удалось выполнить действие: %s", action)
    ui.notify(error_message(error), type="negative")


def safe_click(
    action: str,
    handler: Callable[..., None],
) -> Callable[..., None]:
    """Оборачивает обработчик нажатия: лог и уведомление вместо падения."""

    def wrapped(*args, **kwargs) -> None:
        try:
            handler(*args, **kwargs)
        except Exception as error:
            notify_error(action, error)

    return wrapped


def safe_change(
    action: str,
    handler: Callable[..., None],
) -> Callable[[object], None]:
    """Оборачивает обработчик изменения значения."""

    def wrapped(event: object) -> None:
        try:
            handler(event)
        except Exception as error:
            notify_error(action, error)

    return wrapped


def show_field_error(label: ui.label, message: str) -> None:
    """Показывает или скрывает сообщение об ошибке у поля."""
    label.set_text(message)
    label.set_visibility(bool(message))
