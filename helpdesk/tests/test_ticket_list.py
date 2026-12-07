"""Тесты списка заявок: сортировка, фильтры, непрочитанные (TL-01, TL-03…TL-06)."""

import sys
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import SqliteTestCase, data  # noqa: E402
from models import TicketStatus  # noqa: E402
from services import add_message_to_ticket  # noqa: E402


class TicketListTests(SqliteTestCase):
    """Проверяет порядок и фильтрацию списка заявок на фиксированных датах."""

    def titles(self, filters: data.TicketFilters | None = None) -> list[str]:
        """Возвращает темы заявок в порядке списка администратора."""
        return [row.device for row in data.get_tickets(self.admin, filters)]

    def test_sorted_by_status_group_then_newest_first(self) -> None:
        """TL-01. Новые → В работе → Решена → Закрыта/Отклонена; внутри — новые выше."""
        make = self.make_ticket
        make(
            title="closed-feb",
            status=TicketStatus.CLOSED,
            created_at=datetime(2020, 2, 1),
        )
        make(title="new-jan", created_at=datetime(2020, 1, 1))
        make(
            title="resolved",
            status=TicketStatus.RESOLVED,
            created_at=datetime(2020, 5, 1),
        )
        make(
            title="rejected-apr",
            status=TicketStatus.REJECTED,
            created_at=datetime(2020, 4, 1),
        )
        make(title="new-mar", created_at=datetime(2020, 3, 1))
        make(
            title="progress",
            status=TicketStatus.IN_PROGRESS,
            created_at=datetime(2020, 6, 1),
        )

        self.assertEqual(
            self.titles(),
            [
                "new-mar",
                "new-jan",
                "progress",
                "resolved",
                "rejected-apr",
                "closed-feb",
            ],
        )

    def test_status_filter_returns_only_that_status(self) -> None:
        """TL-03. Фильтр статуса оставляет только заявки этого статуса."""
        self.make_ticket(title="new")
        self.make_ticket(title="done", status=TicketStatus.RESOLVED)

        self.assertEqual(self.titles(data.TicketFilters(status="Решена")), ["done"])
        self.assertEqual(self.titles(data.TicketFilters(status="Новая")), ["new"])
        self.assertEqual(self.titles(data.TicketFilters(status="Закрыта")), [])

    def test_location_filter_returns_only_that_location(self) -> None:
        """TL-04. Фильтр кабинета оставляет только заявки этого кабинета."""
        self.make_ticket(title="a-101", location="101")
        self.make_ticket(title="a-202", location="202")

        self.assertEqual(self.titles(data.TicketFilters(location="202")), ["a-202"])
        self.assertIn("101", data.get_filter_options(self.admin).locations)

    def test_date_range_filter_is_inclusive_and_resets(self) -> None:
        """TL-05. Промежуток «С»–«По» включает границы; пустой фильтр всё сбрасывает."""
        self.make_ticket(title="jan", created_at=datetime(2020, 1, 31, 23, 30))
        self.make_ticket(title="feb", created_at=datetime(2020, 2, 10, 12, 0))
        self.make_ticket(title="mar", created_at=datetime(2020, 3, 1, 0, 0))

        in_range = data.TicketFilters(
            date_from=date(2020, 1, 31), date_to=date(2020, 2, 10)
        )
        self.assertEqual(self.titles(in_range), ["feb", "jan"])
        self.assertEqual(
            self.titles(data.TicketFilters(date_from=date(2020, 2, 11))), ["mar"]
        )
        reset = data.TicketFilters()
        self.assertFalse(reset.is_active())
        self.assertEqual(len(self.titles(reset)), 3)

    def test_requester_sees_only_own_tickets(self) -> None:
        """TL-01. Заявитель видит в списке только свои заявки."""
        self.make_ticket(title="mine")
        self.make_ticket(requester=self.other_requester, title="foreign")

        rows = data.get_tickets(self.requester)

        self.assertEqual([row.device for row in rows], ["mine"])

    def test_unread_highlight_clears_after_reading(self) -> None:
        """TL-06. После чтения подсветки нет; новые сообщения подсвечиваются снова."""
        ticket_id = self.make_ticket()
        add_message_to_ticket(
            self.session_factory(), ticket_id, self.agent.id, "Первое"
        )
        last = add_message_to_ticket(
            self.session_factory(), ticket_id, self.agent.id, "Второе"
        )
        add_message_to_ticket(
            self.session_factory(), ticket_id, self.requester.id, "Моё"
        )

        unread = data.get_tickets(self.requester, read_state={})[0].unread
        self.assertEqual(unread, 2)

        read_state = {ticket_id: last.id + 1}
        after_read = data.get_tickets(self.requester, read_state=read_state)[0].unread
        self.assertEqual(after_read, 0)

        add_message_to_ticket(
            self.session_factory(), ticket_id, self.agent.id, "Третье"
        )
        again = data.get_tickets(self.requester, read_state=read_state)[0].unread
        self.assertEqual(again, 1)


if __name__ == "__main__":
    unittest.main()
