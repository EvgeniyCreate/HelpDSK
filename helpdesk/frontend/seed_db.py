"""
Скрипт для очистки и пересоздания демонстрационных данных в PostgreSQL.

Очищает таблицы и заново создаёт администратора из .env и демо-данные
независимо от HELPDESK_SEED_DEMO. Использование (из корня проекта):

    .\\.venv\\Scripts\\python.exe frontend\\seed_db.py

В Docker:

    docker compose exec app python frontend/seed_db.py

Очистка БД и пересоздание данных. Выполняется только по явной команде,
а не при каждом запуске приложения.

Демо-заявки создаются со сроками выполнения по SLA категорий: часть
сроков в прошлом, часть в будущем. Это позволяет проверить метку
«Просрочено», фильтр и сводку по статусам.
"""

import logging
import sys
from pathlib import Path

# Добавляем папки frontend и backend в sys.path для импортов.
FRONTEND_DIR: Path = Path(__file__).resolve().parent
BACKEND_DIR: Path = FRONTEND_DIR.parent / "backend"
for directory in (FRONTEND_DIR, BACKEND_DIR):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from data import clear_all_data, ensure_seed_data  # noqa: E402

logger = logging.getLogger("helpdesk.seed")


def reset_database() -> None:
    """Очищает все таблицы и заново заполняет демонстрационными данными."""
    clear_all_data()
    logger.info("База данных очищена")
    ensure_seed_data()
    logger.info("База данных перезаполнена демонстрационными данными")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    reset_database()
