"""Тесты справочника кабинетов (сценарии LC-* плана тестирования)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import SqliteTestCase, data  # noqa: E402


class LocationTests(SqliteTestCase):
    """Проверяет создание, поиск и удаление кабинетов."""

    def location_names(self) -> list[str]:
        """Возвращает названия всех кабинетов из админского списка."""
        return [row.name for row in data.get_all_locations()]

    def test_created_location_is_standard_with_zero_tickets(self) -> None:
        """LC-01. Новый кабинет в списке: тип «Стандартный», заявок 0."""
        self.assertTrue(data.create_location("Аудитория 205"))

        row = next(r for r in data.get_all_locations() if r.name == "Аудитория 205")
        self.assertFalse(row.is_custom)
        self.assertEqual(row.tickets, 0)

    def test_location_search_filters_list(self) -> None:
        """LC-02. Поиск по части названия, без учёта регистра, фильтрует список."""
        data.create_location("Лаборатория 301")
        data.create_location("Аудитория 205")

        found = [row.name for row in data.get_all_locations("ЛАБОРАТ")]

        self.assertEqual(found, ["Лаборатория 301"])
        self.assertEqual(data.get_all_locations("нет такого"), [])

    def test_duplicate_location_is_not_created(self) -> None:
        """LC-03. Кабинет с существующим названием (в любом регистре) не создаётся.

        Названия латиницей: lower() в SQLite не приводит кириллицу к нижнему
        регистру, проверка кириллических названий — в test_postgres_rules.py.
        """
        self.assertTrue(data.create_location("Room 205"))

        self.assertFalse(data.create_location("Room 205"))
        self.assertFalse(data.create_location("ROOM 205"))

        self.assertEqual(self.location_names(), ["Room 205"])

    def test_unused_location_can_be_deleted(self) -> None:
        """LC-04. Неиспользуемый кабинет удаляется."""
        data.create_location("Временный кабинет")
        location_id = data.get_all_locations()[0].location_id

        self.assertTrue(data.delete_location(location_id))

        self.assertEqual(self.location_names(), [])

    def test_used_location_cannot_be_deleted(self) -> None:
        """LC-05. Кабинет, указанный в заявках, удалить нельзя, счётчик верный."""
        data.create_location("Аудитория 205")
        self.make_ticket(location="Аудитория 205")
        row = data.get_all_locations()[0]
        self.assertEqual(row.tickets, 1)

        self.assertFalse(data.delete_location(row.location_id))

        self.assertEqual(self.location_names(), ["Аудитория 205"])

    def test_custom_location_is_in_ticket_and_filter_but_not_in_choices(self) -> None:
        """LC-06. Свой кабинет есть в заявке и фильтре, но не в списке выбора."""
        data.create_location("Аудитория 205")

        view = data.create_ticket_ui(
            self.requester,
            "Сломан проектор",
            "Нет изображения",
            "Мой кабинет 7",
            "Проектор",
            custom_location=True,
        )

        self.assertIsNotNone(view)
        rows = data.get_tickets(self.requester)
        self.assertEqual(rows[0].location, "Мой кабинет 7")
        self.assertIn(
            "Мой кабинет 7", data.get_filter_options(self.requester).locations
        )
        _, choices = data.get_dictionaries()
        self.assertEqual(choices, ["Аудитория 205"])
        self.assertNotIn("Мой кабинет 7", choices)

    def test_standard_location_stays_in_choices_after_ticket(self) -> None:
        """LC-06. Обычный кабинет после создания заявки остаётся в списке выбора."""
        data.create_location("Аудитория 205")
        data.create_ticket_ui(
            self.requester, "Проектор", "Не включается", "Аудитория 205", "Проектор"
        )

        _, choices = data.get_dictionaries()

        self.assertIn("Аудитория 205", choices)


if __name__ == "__main__":
    unittest.main()
