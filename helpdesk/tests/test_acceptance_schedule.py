"""Тесты расписания ежедневного пересчёта сроков принятия."""

import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT_DIR: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "frontend"))

from data import LOCAL_TIMEZONE, seconds_until_next_acceptance_run  # noqa: E402


class AcceptanceScheduleTests(unittest.TestCase):
    """Проверяет время до ближайшего запуска в 00:01."""

    def test_next_run_is_0001_next_day(self) -> None:
        """Поздним вечером ждём до 00:01 следующего дня."""
        now = datetime(2026, 12, 6, 23, 59, tzinfo=LOCAL_TIMEZONE)

        self.assertEqual(seconds_until_next_acceptance_run(now), 120)

    def test_run_at_0001_waits_full_day(self) -> None:
        """Ровно в 00:01 следующий запуск через сутки."""
        now = datetime(2026, 12, 6, 0, 1, tzinfo=LOCAL_TIMEZONE)

        self.assertEqual(seconds_until_next_acceptance_run(now), 86400)


if __name__ == "__main__":
    unittest.main()
