"""Тесты ежегодных нерабочих праздников РФ."""

import sys
import unittest
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT_DIR: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "backend"))

from database import Base  # noqa: E402
from services import _get_holidays, ensure_default_holidays  # noqa: E402


class DefaultHolidayTests(unittest.TestCase):
    """Проверяет ежегодные праздники и их идемпотентность."""

    def setUp(self) -> None:
        """Создаёт изолированную базу."""
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)

    def tearDown(self) -> None:
        """Освобождает соединение с тестовой базой."""
        self.engine.dispose()

    def test_default_holidays_are_idempotent(self) -> None:
        """Повторный запуск не создаёт дубликаты."""
        with self.session_factory() as db:
            self.assertEqual(ensure_default_holidays(db), 14)
            self.assertEqual(ensure_default_holidays(db), 0)

    def test_recurring_holidays_apply_to_any_year(self) -> None:
        """Ежегодные праздники учитываются в следующем году."""
        with self.session_factory() as db:
            ensure_default_holidays(db)
            holidays = _get_holidays(db)

            self.assertIn(date(2027, 1, 1), holidays)
            self.assertIn(date(2027, 1, 7), holidays)
            self.assertIn(date(2027, 2, 23), holidays)
            self.assertIn(date(2027, 3, 8), holidays)
            self.assertIn(date(2027, 5, 1), holidays)
            self.assertIn(date(2027, 5, 9), holidays)
            self.assertIn(date(2027, 6, 12), holidays)
            self.assertIn(date(2027, 11, 4), holidays)


if __name__ == "__main__":
    unittest.main()
