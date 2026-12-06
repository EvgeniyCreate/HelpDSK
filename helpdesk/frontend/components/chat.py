"""
Компоненты чата, получающие сообщения из слоя данных.

Одна запись в чате — это комментарий к заявке: имя автора и его роль
указываются в скобках, дополнительных пометок у сообщений нет.
"""

from html import escape
from typing import Sequence

from components.avatars import avatar
from data import MessageRow


def chat_messages(messages: Sequence[MessageRow]) -> str:
    """
    Собирает HTML-ленту сообщений по подготовленным строкам.

    У каждого сообщения есть аватар с инициалами и цветом роли автора.
    Первой строкой всегда идёт описание заявки, поэтому пустая лента
    не отображается: заявка без описания не создаётся.
    """
    return "".join(
        f'<div class="msg{" mine" if message.mine else ""}">'
        + avatar(message.author, message.role)
        + f'<div class="bub{" mine" if message.mine else ""}">'
        + f'<span class="meta">{escape(message.author)} ({escape(message.role)})</span>'
        + f"<span>{escape(message.text)}</span>"
        + f'<span class="meta">{escape(message.time)}</span></div></div>'
        for message in messages
    )
