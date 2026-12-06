"""
Точка входа приложения Helpdesk.

Подключает одностраничный каркас, статику, при первом запуске создаёт
администратора из .env и демонстрационные данные, затем запускает NiceGUI.
"""

import asyncio
import logging
import os
import secrets
import sys
from pathlib import Path

# При запуске `python frontend/app.py` добавляем папку frontend в sys.path,
# чтобы работали локальные импорты theme, components, pages и data.
FRONTEND_DIR: Path = Path(__file__).resolve().parent
if str(FRONTEND_DIR) not in sys.path:
    sys.path.insert(0, str(FRONTEND_DIR))

from nicegui import app, ui  # noqa: E402

from data import (  # noqa: E402
    ensure_admin,
    ensure_default_holidays_data,
    ensure_demo_data,
    run_acceptance_deadline_recalc,
    run_auto_close,
    seconds_until_next_acceptance_run,
)
from pages import shell  # noqa: E402,F401
from theme import STATIC_DIR  # noqa: E402

logger = logging.getLogger("helpdesk")

# Порт и режим автоперезагрузки можно переопределить переменными окружения.
PORT: int = int(os.getenv("HELPDESK_PORT", "8090"))
RELOAD: bool = os.getenv("HELPDESK_RELOAD", "0") == "1"
# Демонстрационные данные создаются только по явному запросу.
SEED_DEMO: bool = os.getenv("HELPDESK_SEED_DEMO", "0") == "1"
STORAGE_SECRET: str = os.getenv("HELPDESK_STORAGE_SECRET") or secrets.token_urlsafe(48)
if not os.getenv("HELPDESK_STORAGE_SECRET"):
    logger.warning(
        "HELPDESK_STORAGE_SECRET не задан: cookie-сессии перестанут работать "
        "после перезапуска. Укажите постоянный секрет в .env."
    )
elif len(STORAGE_SECRET) < 32:
    raise ValueError("HELPDESK_STORAGE_SECRET должен содержать не менее 32 символов")

# Статика: CSS, будущие шрифты, иконки и изображения.
app.add_static_files("/static", str(STATIC_DIR))


def _handle_exception(error: Exception) -> None:
    """Логирует необработанную ошибку и показывает нейтральное сообщение."""
    logger.error("Необработанная ошибка интерфейса: %s", error, exc_info=error)
    ui.notify(
        "Не удалось выполнить действие. Попробуйте ещё раз.",
        type="negative",
    )


app.on_exception(_handle_exception)


try:
    ensure_admin()
    holidays_count: int = ensure_default_holidays_data()
    if holidays_count:
        logger.info("Добавлено праздников по умолчанию: %s", holidays_count)
    acceptance_count: int = run_acceptance_deadline_recalc()
    if acceptance_count:
        logger.info("Пересчитано сроков принятия: %s", acceptance_count)
    closed_count: int = run_auto_close()
    if closed_count:
        logger.info("Автоматически закрыто заявок: %s", closed_count)
    if SEED_DEMO:
        ensure_demo_data()
        logger.info("Демонстрационные данные созданы или уже существуют")
    else:
        logger.info(
            "Демо-данные отключены: в базе только администратор из .env "
            "(HELPDESK_SEED_DEMO=1 включает демо-данные)"
        )
except Exception:
    logger.exception(
        "Не удалось проверить данные PostgreSQL. "
        "Проверьте, что база запущена через docker compose."
    )


async def _auto_close_loop() -> None:
    """Раз в час закрывает решённые заявки с истёкшим сроком."""
    while True:
        await asyncio.sleep(3600)
        try:
            run_auto_close()
        except Exception:
            logger.exception("Не удалось выполнить автозакрытие заявок")


async def _acceptance_deadline_loop() -> None:
    """Раз в сутки в 00:01 пересчитывает сроки принятия новых заявок."""
    while True:
        await asyncio.sleep(seconds_until_next_acceptance_run())
        try:
            run_acceptance_deadline_recalc()
        except Exception:
            logger.exception("Не удалось пересчитать сроки принятия")


app.on_startup(lambda: asyncio.create_task(_auto_close_loop()))
app.on_startup(lambda: asyncio.create_task(_acceptance_deadline_loop()))


ui.run(
    title="Helpdesk",
    port=PORT,
    reload=RELOAD,
    storage_secret=STORAGE_SECRET,
    language="ru",
)
