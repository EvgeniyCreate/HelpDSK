"""Аватары пользователей: инициалы и ролевая расцветка."""

from html import escape

from theme import ROLE_LABELS

# Русская подпись роли → ключ для CSS-класса аватара.
ROLE_AVATAR_KEYS: dict[str, str] = {label: key for key, label in ROLE_LABELS.items()}


def initials(full_name: str) -> str:
    """Возвращает инициалы по полному имени."""
    parts: list[str] = [part for part in full_name.split() if part]
    if not parts:
        return "?"
    letters: list[str] = [part[0].upper() for part in parts[:2]]
    return "".join(letters)


def avatar(full_name: str, role: str = "requester", extra: str = "") -> str:
    """
    Собирает HTML-аватар с инициалами и цветом роли.

    Args:
        full_name: имя пользователя.
        role: ключ роли (requester/agent/admin), её русская подпись
            или значение из БД (REQUESTER/AGENT/ADMIN).
        extra: дополнительный CSS-класс, например размер.
    """
    mapped: str = ROLE_AVATAR_KEYS.get(role, role)
    role_key: str = str(mapped).lower()
    if role_key not in ("requester", "agent", "admin"):
        role_key = "requester"
    classes: str = f"avatar av-{role_key}"
    if extra:
        classes = f"{classes} {extra}"
    return f'<span class="{classes}">{escape(initials(full_name))}</span>'
