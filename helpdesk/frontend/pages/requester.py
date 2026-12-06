"""Список заявок заявителя."""

from typing import TYPE_CHECKING

from pages.ticket_list import render_ticket_list

if TYPE_CHECKING:
    from models import User
    from pages.shell import AppShell


def render_requester(shell: "AppShell", user: "User") -> None:
    """Показывает заявки текущего заявителя."""
    render_ticket_list(shell, user)
