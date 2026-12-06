"""Пул заявок администратора."""

from typing import TYPE_CHECKING

from pages.ticket_list import render_ticket_list

if TYPE_CHECKING:
    from models import User
    from pages.shell import AppShell


def render_admin(shell: "AppShell", user: "User") -> None:
    """Показывает общий пул заявок для текущего администратора."""
    render_ticket_list(shell, user)
