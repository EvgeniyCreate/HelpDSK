"""Чат по заявке с управлением статусом для исполнителя и администратора."""

import logging

from html import escape
from typing import TYPE_CHECKING, Callable

from nicegui import ui
from sqlalchemy.exc import SQLAlchemyError

from components.chat import chat_messages
from components.errors import safe_change, show_field_error
from components.icons import icon
from components.layout import page_layout, scroll_chat_to_bottom
from data import (
    TicketHistoryRow,
    TicketView,
    accept_ticket_ui,
    change_ticket_status_ui,
    confirm_resolution_ui,
    finish_ticket_ui,
    get_ticket_detail,
    get_chat_updates,
    get_ticket_history,
    reject_ticket_ui,
    return_to_work_ui,
    send_message_ui,
)
from models import ValidationError
from session import mark_ticket_read
from validation import DESCRIPTION_MAX_LENGTH, MESSAGE_MAX_LENGTH

if TYPE_CHECKING:
    from models import User
    from pages.shell import AppShell

logger = logging.getLogger(__name__)


def _safe_click_handler(
    action: str, handler: Callable[..., None]
) -> Callable[..., None]:
    """Логирует исключения обработчика интерфейса и показывает уведомление."""

    def wrapped(*args, **kwargs) -> None:
        try:
            handler(*args, **kwargs)
        except Exception as error:
            logger.exception("Не удалось выполнить действие: %s", action)
            ui.notify(f"Не удалось выполнить: {action}", type="negative")

    return wrapped


def render_ticket_chat(shell: "AppShell", user: "User", ticket_id: int) -> bool:
    """
    Показывает рабочий чат заявки, статус и доступные переходы.

    Returns:
        False, если заявка не найдена или недоступна текущему пользователю.
    """
    detail: TicketView | None = None
    error: str = ""
    try:
        detail = get_ticket_detail(user, ticket_id)
    except SQLAlchemyError:
        logger.exception("Не удалось загрузить заявку")
        error = "Не удалось загрузить заявку."

    if detail is None:
        return False

    # Открытая заявка считается прочитанной: счётчик новых сообщений сбрасывается.
    mark_ticket_read(user.id, ticket_id, detail.last_message_id)

    is_admin: bool = user.role.value == "ADMIN"
    is_agent: bool = user.role.value == "AGENT"
    is_requester: bool = user.role.value == "REQUESTER"
    role_name: str = user.role.value.lower()
    can_manage_status: bool = is_admin and bool(detail.available_transitions)
    can_confirm_resolution: bool = is_requester and detail.status == "Решена"
    can_accept: bool = is_agent and (
        (detail.status == "Новая" and detail.agent_id in (None, user.id))
        or (detail.status == "В работе" and detail.agent_id is None)
    )
    can_finish: bool = (
        is_agent and detail.status == "В работе" and detail.agent_id == user.id
    )
    can_reject: bool = (
        is_admin and "REJECTED" in [value for value, _ in detail.available_transitions]
    ) or (
        is_agent
        and detail.status in ("Новая", "В работе")
        and detail.agent_id in (None, user.id)
    )

    with page_layout(
        "Заявки",
        role_name,
        user.full_name,
        "card main ticket-chat",
        email=user.email,
    ):
        reject_dialog = _reject_dialog(shell, user, ticket_id) if can_reject else None
        confirm_dialog = (
            _resolution_confirmation_dialog(shell, user, ticket_id)
            if can_confirm_resolution
            else None
        )
        return_dialog = (
            _return_to_work_dialog(shell, user, ticket_id)
            if can_confirm_resolution
            else None
        )
        info_dialog = _ticket_info_dialog(
            user,
            ticket_id,
            detail.accept_due,
            detail.resolve_due,
            detail.category,
            detail.is_accept_overdue,
            detail.is_resolve_overdue,
        )
        # Тема и статус стоят на одном уровне в общей рамке.
        with ui.element("div").classes("ticket-header"):
            ui.html(
                f'<a class="chat-back" data-href="/user" '
                f'role="button" tabindex="0" '
                f'aria-label="Назад к заявкам">{icon("al")}</a>',
                sanitize=False,
            ).classes("slot")
            ui.label(f"{detail.number} | {detail.device}").classes(
                "ticket-header-topic"
            )
            with ui.element("div").classes("ticket-header-status"):
                ui.label(detail.status).classes(f"pill {detail.status_css}".strip())
                if detail.is_accept_overdue:
                    ui.label("Просрочено принятие").classes(
                        "pill overdue-mark"
                    ).tooltip(f"Принять до: {detail.accept_due}")
                elif detail.is_resolve_overdue:
                    ui.label("Просрочено выполнение").classes(
                        "pill overdue-mark"
                    ).tooltip(f"Выполнить до: {detail.resolve_due}")
                ui.button(
                    "Информация",
                    icon="history",
                    color=None,
                    on_click=_safe_click_handler(
                        "открыть информацию о заявке",
                        info_dialog.open,
                    ),
                ).props("flat dense no-caps").classes("history-open")
                if can_manage_status:
                    _status_menu(shell, user, ticket_id, detail, reject_dialog)
                elif is_agent:
                    _agent_actions(
                        shell,
                        user,
                        ticket_id,
                        can_accept,
                        can_finish,
                        can_reject,
                        reject_dialog,
                    )
                elif can_confirm_resolution:
                    _requester_actions(confirm_dialog, return_dialog)
        auto_close_notice = _auto_close_notice(detail)
        if (is_agent and detail.status == "Решена") or auto_close_notice:
            with ui.row().classes("ticket-state-notes"):
                if is_agent:
                    ui.label("Ожидает подтверждения заявителя").classes(
                        "ticket-state-note"
                    )
                if auto_close_notice:
                    ui.label(auto_close_notice).classes("ticket-state-note")
        # Категория и планируемая дата перенесены в «Информацию о заявке».
        # Причина отклонения видна сразу, но не выглядит сообщением.
        _rejection_banner(detail)
        with ui.element("div").classes("msgs") as msgs_container:
            ui.html(chat_messages(detail.messages), sanitize=False).classes("slot")
        if detail.can_reply:
            last_message_id: int = detail.last_message_id
            refresh_error_reported: bool = False

            def remember_last_message_id(message_id: int) -> None:
                """Запоминает последнее сообщение, чтобы опрос не добавил его снова."""
                nonlocal last_message_id
                last_message_id = message_id

            async def refresh_messages() -> None:
                """Подтягивает новые сообщения без перерисовки остальных элементов."""
                nonlocal last_message_id, refresh_error_reported
                try:
                    updates = get_chat_updates(user, ticket_id, last_message_id)
                except Exception:
                    if not refresh_error_reported:
                        logger.exception("Не удалось обновить сообщения чата")
                        ui.notify(
                            "Не удалось обновить сообщения чата",
                            type="negative",
                        )
                        refresh_error_reported = True
                    return
                refresh_error_reported = False
                if updates is None:
                    return
                # Статус изменился (например, исполнитель завершил заявку):
                # перерисовываем экран, чтобы обновить плашку и действия.
                if updates.status != detail.status:
                    shell.go("ticket", ticket_id)
                    return
                if updates.last_id <= last_message_id:
                    return
                should_scroll: bool = (
                    await ui.run_javascript(
                        "const m = document.querySelector('.msgs'); "
                        "return !!m && "
                        "m.scrollHeight - m.scrollTop - m.clientHeight <= 120;"
                    )
                ) is True
                last_message_id = updates.last_id
                mark_ticket_read(user.id, ticket_id, last_message_id)
                if updates.messages:
                    with msgs_container:
                        ui.html(
                            chat_messages(updates.messages),
                            sanitize=False,
                        ).classes("slot")
                if should_scroll:
                    scroll_chat_to_bottom()
                else:
                    ui.notify("Новые сообщения в чате", type="info")

            ui.timer(3.0, refresh_messages, immediate=False)
        if error or not detail.can_reply:
            hint: str = error or "Заявка закрыта."
            ui.html(
                f'<div class="chat-closed">{escape(hint)}</div>',
                sanitize=False,
            ).classes("slot")
        else:
            _composer(user, ticket_id, msgs_container, remember_last_message_id)

    # Прокручиваем ленту к последнему сообщению, чтобы отправленное было видно.
    scroll_chat_to_bottom()
    return True


def _rejection_banner(detail: TicketView) -> None:
    """Выводит плашку с причиной отклонения, автором и временем."""
    if not detail.rejection_reason:
        return
    meta_parts: list[str] = []
    if detail.rejected_by and detail.rejected_by != "—":
        author: str = detail.rejected_by
        if detail.rejected_by_role:
            author = f"{author} ({detail.rejected_by_role})"
        meta_parts.append(author)
    if detail.rejected_at:
        meta_parts.append(detail.rejected_at)
    meta: str = " · ".join(meta_parts)
    meta_html: str = (
        f'<div class="reject-banner-meta">{escape(meta)}</div>' if meta else ""
    )
    ui.html(
        f'<div class="reject-banner">'
        f'<div class="reject-banner-title">Заявка отклонена</div>'
        f'<div class="reject-banner-reason">'
        f"{escape(detail.rejection_reason)}</div>"
        f"{meta_html}</div>",
        sanitize=False,
    ).classes("slot")


def _auto_close_notice(detail: TicketView) -> str | None:
    """Готовит понятный текст о приближении срока автозакрытия."""
    if detail.status != "Решена" or detail.auto_close_at == "—":
        return None
    if detail.is_auto_close_overdue:
        return "Срок автозакрытия наступил; заявка ожидает закрытия системой"
    if detail.is_auto_close_due_today:
        return f"Закроется автоматически сегодня — до {detail.auto_close_time}"

    days = detail.auto_close_business_days_remaining
    if days is None:
        return (
            f"Срок автозакрытия: {detail.auto_close_at} "
            "(не удалось рассчитать рабочие дни)"
        )
    if days == 0:
        return (
            "Закроется автоматически менее чем через 1 рабочий день — "
            f"до {detail.auto_close_at}"
        )

    last_two_digits = days % 100
    last_digit = days % 10
    if last_two_digits != 11 and last_digit == 1:
        day_word = "рабочий день"
    elif last_two_digits not in (12, 13, 14) and last_digit in (2, 3, 4):
        day_word = "рабочих дня"
    else:
        day_word = "рабочих дней"
    return (
        f"Закроется автоматически через {days} {day_word} — "
        f"до {detail.auto_close_at}"
    )


def _composer(
    user,
    ticket_id: int,
    msgs_container: ui.element,
    on_sent: Callable[[int], None],
) -> None:
    """Рисует поле ввода и кнопку отправки комментария к заявке."""
    with ui.element("div").classes("cin"):
        field = (
            ui.input(placeholder="Написать комментарий")
            .props(f"borderless dense maxlength={MESSAGE_MAX_LENGTH} counter")
            .classes("chat-field")
        )
        send_button = (
            ui.button(
                "Отправить",
                icon="send",
                color=None,
            )
            .props("unelevated no-caps")
            .classes("chat-send")
        )
        send_button.set_enabled(False)

    message_error = ui.label("").classes("field-error")
    message_error.set_visibility(False)

    def refresh_send() -> None:
        """Включает отправку только при непустом сообщении."""
        send_button.set_enabled(bool((field.value or "").strip()))

    def submit_message() -> None:
        """Отправляет сообщение с обработкой ошибок валидации."""
        _send_message(
            user,
            ticket_id,
            field,
            msgs_container,
            message_error,
            on_sent,
        )

    field.on_value_change(safe_change("проверка комментария", lambda _: refresh_send()))
    send_button.on_click(_safe_click_handler("отправить комментарий", submit_message))
    field.on(
        "keydown.enter",
        _safe_click_handler("отправить комментарий", submit_message),
    )


def _send_message(
    user,
    ticket_id: int,
    field,
    msgs_container: ui.element,
    error_label: ui.label | None = None,
    on_sent: Callable[[int], None] | None = None,
) -> None:
    """Отправляет комментарий и обновляет ленту без перезагрузки страницы."""
    content: str = (field.value or "").strip()
    if not content:
        return
    if error_label is not None:
        show_field_error(error_label, "")
    try:
        detail = send_message_ui(user, ticket_id, content)
    except ValidationError as error:
        if error_label is not None:
            show_field_error(error_label, error.message)
        ui.notify(error.message, type="negative")
        return
    if detail is None:
        ui.notify("Отправка недоступна: заявка закрыта", type="warning")
        return
    ui.notify("Комментарий отправлен", type="positive")
    mark_ticket_read(user.id, ticket_id, detail.last_message_id)
    if on_sent is not None:
        on_sent(detail.last_message_id)
    field.value = ""
    msgs_container.clear()
    with msgs_container:
        ui.html(chat_messages(detail.messages), sanitize=False).classes("slot")
    scroll_chat_to_bottom()


def _ticket_info_dialog(
    user,
    ticket_id: int,
    accept_due: str,
    resolve_due: str,
    category: str,
    is_accept_overdue: bool,
    is_resolve_overdue: bool,
) -> ui.dialog:
    """Готовит карточку с параметрами заявки и историей её изменений."""
    rows: list[TicketHistoryRow] = []
    try:
        rows = get_ticket_history(user, ticket_id) or []
    except SQLAlchemyError:
        logger.exception("Не удалось загрузить историю заявки")

    with ui.dialog() as dialog, ui.card().classes("history-card"):
        with ui.row().classes("history-heading"):
            ui.label("Информация о заявке").classes("history-title")
            if is_accept_overdue:
                ui.label("Просрочено принятие").classes("pill overdue-mark").tooltip(
                    f"Принять до: {accept_due}"
                )
            elif is_resolve_overdue:
                ui.label("Просрочено выполнение").classes("pill overdue-mark").tooltip(
                    f"Выполнить до: {resolve_due}"
                )
        with ui.card().classes("history-planned"):
            ui.label(f"Категория: {category}")
            ui.label(f"Принять до: {accept_due}")
            ui.label(f"Выполнить до: {resolve_due}")
        ui.label("История изменений заявки").classes("history-subtitle")
        if not rows:
            ui.label("История пока пуста").classes("history-empty")
        else:
            with ui.column().classes("history-list"):
                for row in rows:
                    if row.is_creation:
                        action: str = f"Создана · {escape(row.to_status)}"
                    else:
                        action = (
                            f"{escape(row.from_status)} → " f"{escape(row.to_status)}"
                        )
                    ui.html(
                        f'<div class="history-item">'
                        f'<span class="history-action">{action}</span>'
                        f'<span class="history-meta">'
                        f"{escape(row.changed_by)} ({escape(row.role)}) · "
                        f"{escape(row.changed_at)}</span></div>",
                        sanitize=False,
                    ).classes("slot")
        ui.button(
            "Закрыть",
            color=None,
            on_click=_safe_click_handler("закрыть историю заявки", dialog.close),
        ).props("flat no-caps").classes("history-close")
    return dialog


def _requester_actions(
    confirm_dialog: ui.dialog | None,
    return_dialog: ui.dialog | None,
) -> None:
    """Показывает заявителю действия для решённой заявки."""
    if confirm_dialog is not None:
        ui.button(
            "Подтвердить решение",
            color=None,
            on_click=confirm_dialog.open,
        ).props("unelevated no-caps").classes("ticket-action accept")
    if return_dialog is not None:
        ui.button(
            "Вернуть в работу",
            color=None,
            on_click=return_dialog.open,
        ).props(
            "outline no-caps"
        ).classes("ticket-action finish")


def _resolution_confirmation_dialog(
    shell: "AppShell", user: "User", ticket_id: int
) -> ui.dialog:
    """Просит заявителя подтвердить закрытие решённой заявки."""
    with ui.dialog() as dialog, ui.card().classes("reject-dialog"):
        ui.label("Подтвердить решение").classes("reject-dialog-title")
        ui.label("Заявка будет закрыта. Подтвердить, что проблема решена?")
        action_error = ui.label("").classes("field-error")
        action_error.set_visibility(False)

        def confirm() -> None:
            """Закрывает заявку после подтверждения заявителя."""
            show_field_error(action_error, "")
            try:
                result = confirm_resolution_ui(user, ticket_id)
            except ValidationError as error:
                show_field_error(action_error, error.message)
                return
            if result is None:
                show_field_error(
                    action_error,
                    "Не удалось подтвердить решение. Обновите заявку и попробуйте снова.",
                )
                return
            dialog.close()
            shell.go("ticket", ticket_id)

        with ui.row().classes("reject-dialog-actions"):
            ui.button("Отмена", on_click=dialog.close).props("flat no-caps")
            ui.button(
                "Подтвердить",
                on_click=confirm,
            ).props("unelevated no-caps")
    return dialog


def _return_to_work_dialog(
    shell: "AppShell", user: "User", ticket_id: int
) -> ui.dialog:
    """Запрашивает обязательный комментарий для возврата заявки в работу."""
    with ui.dialog() as dialog, ui.card().classes("reject-dialog"):
        ui.label("Вернуть заявку в работу").classes("reject-dialog-title")
        comment = (
            ui.textarea(placeholder="Почему решение не помогло?")
            .props(f"outlined autogrow maxlength={DESCRIPTION_MAX_LENGTH} counter")
            .classes("reject-dialog-reason")
        )
        action_error = ui.label("").classes("field-error")
        action_error.set_visibility(False)

        def refresh_submit() -> None:
            submit_button.set_enabled(bool((comment.value or "").strip()))

        def submit() -> None:
            """Проверяет комментарий и возвращает заявку в работу."""
            text = (comment.value or "").strip()
            if not text:
                show_field_error(action_error, "Укажите причину возврата")
                return
            show_field_error(action_error, "")
            try:
                result = return_to_work_ui(user, ticket_id, text)
            except ValidationError as error:
                show_field_error(action_error, error.message)
                return
            if result is None:
                show_field_error(
                    action_error,
                    "Не удалось вернуть заявку. Обновите её и попробуйте снова.",
                )
                return
            dialog.close()
            shell.go("ticket", ticket_id)

        comment.on_value_change(
            safe_change("проверка причины возврата", lambda _: refresh_submit())
        )
        with ui.row().classes("reject-dialog-actions"):
            ui.button("Отмена", on_click=dialog.close).props("flat no-caps")
            submit_button = ui.button(
                "Вернуть в работу",
                on_click=submit,
            ).props("unelevated no-caps")
            submit_button.set_enabled(False)
    return dialog


def _agent_actions(
    shell: "AppShell",
    user,
    ticket_id: int,
    can_accept: bool,
    can_finish: bool,
    can_reject: bool,
    reject_dialog: ui.dialog | None,
) -> None:
    """Показывает исполнителю действия «Принять», «Завершить», «Отклонить»."""
    if can_accept:
        ui.button(
            "Принять",
            color=None,
            on_click=_safe_click_handler(
                "принять заявку",
                lambda: _agent_action(shell, user, ticket_id, "accept"),
            ),
        ).props("unelevated no-caps").classes("ticket-action accept")
    if can_finish:
        ui.button(
            "Завершить",
            color=None,
            on_click=_safe_click_handler(
                "завершить заявку",
                lambda: _agent_action(shell, user, ticket_id, "finish"),
            ),
        ).props("outline no-caps").classes("ticket-action finish")
    if can_reject and reject_dialog is not None:
        ui.button(
            "Отклонить",
            color=None,
            on_click=_safe_click_handler(
                "открыть отклонение заявки",
                reject_dialog.open,
            ),
        ).props("outline no-caps").classes("ticket-action reject")


def _agent_action(shell: "AppShell", user, ticket_id: int, action: str) -> None:
    """Принимает или завершает заявку от имени исполнителя."""
    if action == "accept":
        result = accept_ticket_ui(user, ticket_id)
    else:
        result = finish_ticket_ui(user, ticket_id)
    if result is None:
        ui.notify("Действие недоступно", type="negative")
        return
    ui.notify(
        "Заявка принята в работу" if action == "accept" else "Заявка завершена",
        type="positive",
    )
    shell.go("ticket", ticket_id)


def _status_menu(
    shell: "AppShell",
    user,
    ticket_id: int,
    detail: TicketView,
    reject_dialog: ui.dialog,
) -> None:
    """Рисует выпадающее меню только с разрешёнными переходами статуса."""
    with ui.button("Изменить статус", icon="expand_more", color=None).props(
        "flat dense no-caps"
    ).classes("status-menu"):
        with ui.menu():
            for value, label in detail.available_transitions:
                if value == "REJECTED":
                    ui.menu_item(
                        "Отклонить…",
                        on_click=_safe_click_handler(
                            "открыть отклонение заявки",
                            reject_dialog.open,
                        ),
                    )
                else:
                    ui.menu_item(
                        label,
                        on_click=_safe_click_handler(
                            "изменить статус заявки",
                            lambda v=value: _apply_status(shell, user, ticket_id, v),
                        ),
                    )


def _apply_status(shell: "AppShell", user, ticket_id: int, value: str) -> None:
    """Меняет статус заявки по разрешённому переходу и обновляет экран."""
    if change_ticket_status_ui(user, ticket_id, value) is None:
        ui.notify("Этот переход недоступен", type="negative")
        return
    ui.notify("Статус заявки обновлён", type="positive")
    shell.go("ticket", ticket_id)


def _reject_dialog(shell: "AppShell", user, ticket_id: int) -> ui.dialog:
    """Готовит диалог отклонения заявки с обязательной причиной."""
    with ui.dialog() as dialog, ui.card().classes("reject-dialog"):
        ui.label("Отклонить заявку").classes("reject-dialog-title")
        reason = (
            ui.textarea(placeholder="Причина отклонения")
            .props(f"outlined autogrow maxlength={DESCRIPTION_MAX_LENGTH} counter")
            .classes("reject-dialog-reason")
        )
        reason_error = ui.label("").classes("field-error")
        reason_error.set_visibility(False)

        def confirm() -> None:
            """Проверяет причину и отклоняет заявку."""
            show_field_error(reason_error, "")
            text: str = (reason.value or "").strip()
            if not text:
                show_field_error(reason_error, "Укажите причину отклонения")
                ui.notify("Укажите причину отклонения", type="warning")
                return
            try:
                rejected = reject_ticket_ui(user, ticket_id, text)
            except ValidationError as error:
                show_field_error(reason_error, error.message)
                ui.notify(error.message, type="negative")
                return
            if rejected is None:
                ui.notify("Не удалось отклонить заявку", type="negative")
                return
            ui.notify("Заявка отклонена", type="positive")
            dialog.close()
            shell.go("ticket", ticket_id)

        with ui.row().classes("reject-dialog-actions"):
            ui.button(
                "Отмена",
                on_click=_safe_click_handler(
                    "закрыть отклонение заявки",
                    dialog.close,
                ),
            ).props("flat no-caps")
            ui.button(
                "Отклонить",
                on_click=_safe_click_handler("отклонить заявку", confirm),
            ).props("unelevated no-caps color=negative")
    return dialog
