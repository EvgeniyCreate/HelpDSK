"""Проверки версии продукта."""

import sys
import unittest
from pathlib import Path

ROOT_DIR: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "frontend"))

from version import APP_NAME, APP_VERSION  # noqa: E402


class VersionTests(unittest.TestCase):
    """Проверяет наличие названия и корректный формат версии."""

    def test_product_name_is_set(self) -> None:
        """Название продукта не пустое."""
        self.assertTrue(APP_NAME.strip())

    def test_version_is_semantic(self) -> None:
        """Версия имеет формат X.Y.Z."""
        self.assertRegex(APP_VERSION, r"^\d+\.\d+\.\d+$")
        self.assertEqual(len(APP_VERSION.split(".")), 3)
        self.assertTrue(all(part.isdigit() for part in APP_VERSION.split(".")))


if __name__ == "__main__":
    unittest.main()
