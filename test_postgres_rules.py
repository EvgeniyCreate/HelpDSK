"""
Проверки, зависящие от PostgreSQL: триггер цепочки статусов, enum, поиск.

Сценарии: ST-11, ST-13, ST-14, TL-02, LC-03 (кириллица). Тесты работают
на отдельной базе helpdesk_test (см. HELPDESK_TEST_DATABASE_URL) и
пропускаются, если PostgreSQL недоступна: docker compose up -d db.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import PostgresTestCase, data  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import DBAPIError  # noqa: E402
from models import TicketStatus  # noqa: E402
from services import add_message_to_ticket  # noqa: E402


class StatusTriggerTests(PostgresTestCase):
    """Проверяет, что цепочку статусов охраняет сама база данных."""

    def raw_set_status(self, ticket_id: int, status: str) -> None:
        """Меняет статус заявки прямым SQL-запросом в обход приложения."""
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE tickets SET status = :status WHERE id = :id"),
                {"status": status, "id": ticket_id},
            )

    def assert_db_rejects(self, ticket_id: int, status: str) -> None:
        """Проверяет, что PostgreSQL отклоняет переход с понятной ошибкой."""
        with self.assertRaises(DBAPIError) as caught:
            self.raw_set_status(ticket_id, status)
        self.assertIn("Запрещён переход", str(caught.exception.orig))

    def test_trigger_is_installed_and_enabled(self) -> None:
        """ST-11. Триггер enforce_ticket_status_chain существует и активен."""
        with self.engine.connect() as conn:
            state = conn.execute(
                text(
                    "SELECT tgenabled FROM pg_trigger "
                    "WHERE tgname = 'enforce_ticket_status_chain'"
                )
            ).scalar_one_or_none()

        self.assertEqual(state, "O")

    def test_db_rejects_new_to_closed(self) -> None:
        """ST-11. Прямой NEW → CLOSED отклоняется, статус остаётся прежним."""
        ticket_id = self.make_ticket()

        self.assert_db_rejects(ticket_id, "CLOSED")
        self.assert_db_rejects(ticket_id, "RESOLVED")

        self.assertEqual(self.status_of(ticket_id), TicketStatus.NEW)

    def test_db_rejects_any_change_from_closed(self) -> None:
        """ST-11. Прямой CLOSED → IN_PROGRESS отклоняется."""
        ticket_id = self.make_ticket(status=TicketStatus.CLOSED)

        with self.assertRaises(DBAPIError) as caught:
            self.raw_set_status(ticket_id, "IN_PROGRESS")

        self.assertIn("Нельзя изменить статус", str(caught.exception.orig))
        self.assertEqual(self.status_of(ticket_id), TicketStatus.CLOSED)

    def test_db_allows_valid_chain_and_requires_rejection_reason(self) -> None:
        """ST-11. Допустимая цепочка проходит, отклонение без причины — нет."""
        ticket_id = self.make_ticket()
        for status in ("IN_PROGRESS", "RESOLVED", "CLOSED"):
            self.raw_set_status(ticket_id, status)
        self.assertEqual(self.status_of(ticket_id), TicketStatus.CLOSED)

        other_id = self.make_ticket()
        with self.assertRaises(DBAPIError) as caught:
            self.raw_set_status(other_id, "REJECTED")
        self.assertIn("причину", str(caught.exception.orig))

    def test_enum_has_exactly_five_statuses_without_cancelled(self) -> None:
        """ST-13. В enum ticket_status пять значений, CANCELLED нет."""
        with self.engine.connect() as conn:
            labels = (
                conn.execute(
                    text(
                        "SELECT e.enumlabel FROM pg_enum e "
                        "JOIN pg_type t ON t.oid = e.enumtypid "
                        "WHERE t.typname = 'ticket_status' ORDER BY e.enumsortorder"
                    )
                )
                .scalars()
                .all()
            )

        self.assertEqual(
            labels, ["NEW", "IN_PROGRESS", "RESOLVED", "CLOSED", "REJECTED"]
        )

    def test_status_change_writes_exactly_one_history_row(self) -> None:
        """ST-14. На PostgreSQL один переход — одна строка истории, и после запуска."""
        ticket_id = self.make_ticket()

        data.change_ticket_status_ui(self.admin, ticket_id, "IN_PROGRESS")
        data.change_ticket_status_ui(self.admin, ticket_id, "RESOLVED")
        data.ensure_admin()
        data.ensure_admin()

        history = self.history_of(ticket_id)
        self.assertEqual(
            [(row.from_status, row.to_status) for row in history],
            [
                (TicketStatus.NEW, TicketStatus.IN_PROGRESS),
                (TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED),
            ],
        )


class SearchAndDictionaryTests(PostgresTestCase):
    """Проверяет полнотекстовый поиск и регистронезависимость кириллицы."""

    def setUp(self) -> None:
        """Создаёт две заявки: одну с сообщением в чате."""
        super().setUp()
        self.printer_id = self.make_ticket(
            title="Принтер не печатает", description="Замятие бумаги в лотке"
        )
        self.projector_id = self.make_ticket(
            title="Проектор не включается", description="Нет изображения"
        )
        with self.session_factory() as db:
            add_message_to_ticket(
                db, self.projector_id, self.agent.id, "Заменили лампу в проекторе"
            )

    def search(self, query: str) -> list[str]:
        """Возвращает темы заявок, найденных по запросу."""
        filters = data.TicketFilters(search=query)
        return [row.device for row in data.get_tickets(self.admin, filters)]

    def test_search_by_title(self) -> None:
        """TL-02. Поиск по теме."""
        self.assertEqual(self.search("принтер"), ["Принтер не печатает"])

    def test_search_by_description(self) -> None:
        """TL-02. Поиск по описанию."""
        self.assertEqual(self.search("замятие"), ["Принтер не печатает"])

    def test_search_by_message_text(self) -> None:
        """TL-02. Поиск по тексту сообщения чата."""
        self.assertEqual(self.search("лампу"), ["Проектор не включается"])

    def test_search_matches_word_endings(self) -> None:
        """TL-02. «принтера» находит «Принтер» (словоформы)."""
        self.assertEqual(self.search("принтера"), ["Принтер не печатает"])

    def test_search_tolerates_typos(self) -> None:
        """TL-02. Опечатка «принетр» находит «Принтер»."""
        self.assertEqual(self.search("принетр"), ["Принтер не печатает"])

    def test_search_without_match_returns_empty_table(self) -> None:
        """TL-02. Запрос без совпадений даёт пустую таблицу."""
        self.assertEqual(self.search("космический корабль"), [])

    def test_duplicate_cyrillic_location_is_not_created(self) -> None:
        """LC-03. Дубликат кабинета с кириллическим названием в любом регистре."""
        self.assertTrue(data.create_location("Аудитория 205"))

        self.assertFalse(data.create_location("Аудитория 205"))
        self.assertFalse(data.create_location("АУДИТОРИЯ 205"))

        names = [row.name for row in data.get_all_locations()]
        self.assertEqual(names, ["Аудитория 205"])


if __name__ == "__main__":
    unittest.main()
