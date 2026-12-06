"""
Подключение к PostgreSQL для Helpdesk.

Параметры берутся из переменной окружения DATABASE_URL или из POSTGRES_*
в файле .env в корне проекта. Модуль остаётся единой точкой создания
SQLAlchemy-движка и фабрики сессий.
"""

import os
from pathlib import Path
from typing import Generator

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, declarative_base, sessionmaker

PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

# DATABASE_URL имеет приоритет, иначе строка собирается из POSTGRES_*.
DATABASE_URL: str = os.getenv("DATABASE_URL") or (
    "postgresql+psycopg2://"
    f"{os.getenv('POSTGRES_USER', 'helpdesk')}:"
    f"{os.getenv('POSTGRES_PASSWORD', 'helpdesk_secret')}@"
    f"{os.getenv('POSTGRES_HOST', 'localhost')}:"
    f"{os.getenv('POSTGRES_PORT', '5432')}/"
    f"{os.getenv('POSTGRES_DB', 'helpdesk')}"
)

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db() -> Generator[Session, None, None]:
    """
    Отдаёт сессию базы данных и закрывает её после использования.

    Yields:
        Сессия SQLAlchemy.
    """
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()
