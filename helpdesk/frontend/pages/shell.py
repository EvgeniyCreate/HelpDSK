"""
Одностраничный каркас Helpdesk.

Все экраны: вход, список заявок, форма, чат, профиль и администрирование —
рисуются внутри главной страницы. Адрес всегда остаётся `/`, а последний
открытый экран запоминается в пользовательской сессии и восстанавливается
после перезагрузки.
"""

import logging
from typing import TYPE_CHECKING

from nicegui import app, ui

from components.icons import SPRITE
from data import TicketFilters, create_user, delete_user, update_user_role
from models import ValidationError
from pages.admin import render_admin
from pages.admin_calendar import render_admin_calendar
from pages.admin_locations import render_admin_locations
from pages.admin_users import render_admin_users, render_admin_users_create
from pages.agent import render_agent
from pages.login import render_login
from pages.requester import render_requester
from pages.ticket_chat import render_ticket_chat
from session import current_user, logout, tab_storage
from theme import install_theme

if TYPE_CHECKING:
    from models import User

logger = logging.getLogger(__name__)

# Перехватывает внутренние ссылки и отправку формы создания пользователя,
# чтобы навигация и действия выполнялись без смены адреса и перезагрузки.
SPA_SCRIPT: str = """
<script>
function spaHref(link) {
    var value = link.getAttribute('data-href');
    if (value) return value;
    var href = link.getAttribute('href') || '';
    if (href.charAt(0) === '/' && href.charAt(1) !== '/') return href;
    return '';
}
document.addEventListener('click', function (event) {
    var target = event.target;
    if (!target || !target.closest) return;
    var link = target.closest('[data-href], a[href]');
    if (!link) return;
    var path = spaHref(link);
    if (!path) return;
    event.preventDefault();
    emitEvent('spa_navigate', {path: path});
}, true);
document.addEventListener('keydown', function (event) {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    var target = event.target;
    if (!target || !target.closest) return;
    var link = target.closest('[data-href]');
    if (!link) return;
    event.preventDefault();
    emitEvent('spa_navigate', {path: link.getAttribute('data-href')});
}, true);
document.addEventListener('submit', function (event) {
    var form = event.target;
    if (!form || form.id !== 'create-form') return;
    event.preventDefault();
    var data = {};
    new FormData(form).forEach(function (value, key) { data[key] = value; });
    emitEvent('spa_create_user', data);
}, true);
</script>
"""


class AppShell:
    """Хранит текущий экран и перерисовывает содержимое главной страницы."""

    def __init__(self, container: ui.element) -> None:
        self.container: ui.element = container
        self.screen: str = "login"
        self.ticket_id: int | None = None
        self.filters: TicketFilters = TicketFilters()

    def start(self) -> None:
        """Восстанавливает последний экран текущей вкладки после загрузки."""
        storage = tab_storage()
        stored_screen = storage.get("screen")
        stored_ticket = storage.get("ticket_id")

        # Одноразовый перенос старого экрана из общей сессии браузера.
        if stored_screen is None and stored_ticket is None:
            stored_screen = app.storage.user.get("screen")
            stored_ticket = app.storage.user.get("ticket_id")
            if stored_screen is not None or stored_ticket is not None:
                storage["screen"] = stored_screen
                storage["ticket_id"] = stored_ticket

        self.screen = stored_screen if isinstance(stored_screen, str) else "login"
        self.ticket_id = stored_ticket if isinstance(stored_ticket, int) else None
        self.render()

    def go(self, screen: str, ticket_id: int | None = None) -> None:
        """Переключает экран без перехода по адресу."""
        self.screen = screen
        self.ticket_id = ticket_id
        self.render()

    def navigate(self, path: str) -> None:
        """Выполняет действие по внутренней ссылке интерфейса."""
        if path == "/logout":
            logout()
            self.filters = TicketFilters()
            self.go("login")
            return

        user = current_user()
        if user is None:
            self.go("login")
            return

        role: str = user.role.value
        if path in ("/", "/user", "/agent", "/admin"):
            self.go("home")
        elif path == "/form":
            self.go("home")
        elif path == "/profile":
            self.go("home")
        elif path == "/admin/users" and role == "ADMIN":
            self.go("admin_users")
        elif path == "/admin/locations" and role == "ADMIN":
            self.go("admin_locations")
        elif path == "/admin/calendar" and role == "ADMIN":
            self.go("admin_calendar")
        elif path == "/admin/users/create" and role == "ADMIN":
            self.go("admin_users_create")
        elif path.startswith("/tickets/"):
            try:
                ticket_id: int = int(path.rsplit("/", 1)[-1])
            except ValueError:
                self.go("home")
                return
            self.go("ticket", ticket_id)
        elif path.startswith("/admin/users/role/") and role == "ADMIN":
            self._change_role(path)
        elif path.startswith("/admin/users/delete/") and role == "ADMIN":
            self._delete_user(path)
        else:
            self.go("home")

    def create_user_from_form(self, data: dict) -> None:
        """Создаёт пользователя по данным формы и возвращает к списку."""
        user = current_user()
        if user is None or user.role.value != "ADMIN":
            return
        try:
            result = create_user(
                str(data.get("name", "")),
                str(data.get("email", "")),
                str(data.get("role", "REQUESTER")),
                str(data.get("password", "")),
            )
        except ValidationError as error:
            ui.notify(error.message, type="negative")
            return
        if result:
            ui.notify("Пользователь создан", type="positive")
        else:
            ui.notify("Не удалось создать", type="negative")
        self.go("admin_users")

    def render(self) -> None:
        """Полностью перерисовывает текущий экран в контейнере страницы."""
        user = current_user()
        self.container.clear()
        if user is None:
            self.screen = "login"
            self.ticket_id = None
            self._remember()
            with self.container:
                render_login(self)
            return

        self.screen = self._resolve_screen(user)
        self._remember()
        with self.container:
            self._draw(user)

    def _resolve_screen(self, user: "User") -> str:
        """Проверяет, что сохранённый экран доступен текущей роли."""
        role: str = user.role.value
        screen: str = self.screen
        if screen == "ticket" and self.ticket_id is not None:
            return "ticket"
        if screen == "admin_users" and role == "ADMIN":
            return "admin_users"
        if screen == "admin_locations" and role == "ADMIN":
            return "admin_locations"
        if screen == "admin_calendar" and role == "ADMIN":
            return "admin_calendar"
        if screen == "admin_users_create" and role == "ADMIN":
            return "admin_users_create"
        if screen == "home":
            return "home"
        return "home"

    def _draw(self, user: "User") -> None:
        """Рисует экран, выбранный в self.screen."""
        if self.screen == "ticket" and self.ticket_id is not None:
            if render_ticket_chat(self, user, self.ticket_id):
                return
            # Заявка недоступна: возвращаемся на стартовый экран роли.
            self.screen = "home"
            self.ticket_id = None
            self._remember()
        if self.screen == "admin_users":
            render_admin_users(self, user)
        elif self.screen == "admin_locations":
            render_admin_locations(self, user)
        elif self.screen == "admin_calendar":
            render_admin_calendar(self, user)
        elif self.screen == "admin_users_create":
            render_admin_users_create(self, user)
        else:
            self._render_home(user)

    def _render_home(self, user: "User") -> None:
        """Рисует стартовый экран роли."""
        role: str = user.role.value
        if role == "REQUESTER":
            render_requester(self, user)
        elif role == "AGENT":
            render_agent(self, user)
        else:
            render_admin(self, user)

    def _remember(self) -> None:
        """Запоминает экран текущей вкладки, чтобы восстановить его после F5."""
        storage = tab_storage()
        storage["screen"] = self.screen
        storage["ticket_id"] = self.ticket_id

    def _change_role(self, path: str) -> None:
        """Меняет роль пользователя по ссылке из таблицы администратора."""
        parts: list[str] = path.strip("/").split("/")
        if len(parts) != 5:
            self.go("admin_users")
            return
        try:
            user_id: int = int(parts[3])
        except ValueError:
            self.go("admin_users")
            return
        result = update_user_role(user_id, parts[4])
        if result:
            ui.notify("Роль обновлена", type="positive")
        else:
            ui.notify("Ошибка", type="negative")
        self.go("admin_users")

    def _delete_user(self, path: str) -> None:
        """Удаляет пользователя по ссылке из таблицы администратора."""
        parts: list[str] = path.strip("/").split("/")
        if len(parts) != 4:
            self.go("admin_users")
            return
        try:
            user_id: int = int(parts[3])
        except ValueError:
            self.go("admin_users")
            return
        result = delete_user(user_id)
        if result:
            ui.notify("Пользователь удалён", type="positive")
        else:
            ui.notify("Не удалось удалить", type="negative")
        self.go("admin_users")


@ui.page("/", title="Helpdesk")
async def index() -> None:
    """Единственная страница приложения: все экраны открываются внутри неё."""
    install_theme()
    ui.add_body_html(SPRITE)
    ui.add_body_html(SPA_SCRIPT)
    container = ui.element("div").classes("spa")
    shell = AppShell(container)
    ui.on(
        "spa_navigate",
        lambda event: shell.navigate(str(event.args.get("path", "/"))),
    )
    ui.on(
        "spa_create_user",
        lambda event: shell.create_user_from_form(dict(event.args)),
    )
    # Хранилище вкладки доступно только после подключения клиента.
    await ui.context.client.connected()
    shell.start()
