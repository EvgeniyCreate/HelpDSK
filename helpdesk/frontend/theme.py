"""
Оформление приложения Helpdesk.

Содержит путь к статике, список CSS-файлов, ролевые темы и функции
подключения шрифтов и переключения ролевой темы на одностраничном каркасе.
"""

from functools import lru_cache
from pathlib import Path

from nicegui import ui

FRONTEND_DIR: Path = Path(__file__).resolve().parent
STATIC_DIR: Path = FRONTEND_DIR / "static"
CSS_DIR: Path = STATIC_DIR / "css"

# Порядок важен: токены → база → компоненты → страницы → адаптив.
CSS_FILES: tuple[str, ...] = (
    "tokens.css",
    "base.css",
    "components.css",
    "pages.css",
    "responsive.css",
)

# Роль пользователя → CSS-класс темы на <body>.
ROLE_THEMES: dict[str, str] = {
    "requester": "user",
    "agent": "agent",
    "admin": "admin",
}

# Роль → русская подпись для отображения рядом с именем пользователя.
ROLE_LABELS: dict[str, str] = {
    "requester": "Заявитель",
    "agent": "Исполнитель",
    "admin": "Администратор",
}

FONT_LINK: str = (
    '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?'
    "family=Anybody:wght@400;600;700&family=Inter:wght@400;500;600&display=swap"
    '">'
)


@lru_cache(maxsize=1)
def _load_css() -> str:
    """Читает и объединяет CSS-файлы темы в один текст."""
    parts: list[str] = []
    for filename in CSS_FILES:
        path: Path = CSS_DIR / filename
        if not path.exists():
            raise FileNotFoundError(f"Не найден файл стилей: {path}")
        parts.append(f"/* {filename} */\n{path.read_text(encoding='utf-8')}")
    return "\n".join(parts)


def install_theme() -> None:
    """Подключает шрифты и общие стили один раз при загрузке страницы."""
    ui.add_head_html(FONT_LINK)
    ui.add_css(_load_css())


def set_role_theme(role: str = "requester") -> None:
    """
    Переключает ролевую тему и оформление контейнера страницы.

    Классы роли снимаются явно на клиенте: при переключении экранов без
    перезагрузки старый класс иначе остаётся и перебивает новый.

    Args:
        role: роль пользователя — requester, agent или admin.
    """
    theme: str = ROLE_THEMES.get(role, "user")
    ui.run_javascript(
        "document.body.classList.remove('user', 'agent', 'admin');"
        f"document.body.classList.add('{theme}');"
        "const content = document.querySelector('.nicegui-content');"
        "if (content) content.classList.remove('login-content');"
    )
    ui.query(".nicegui-content").classes(add="spa-content")
