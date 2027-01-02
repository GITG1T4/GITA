import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from telegram.error import BadRequest, NetworkError, TimedOut

import bot
import technician_progress_report as report

REPORT_TIME = "02/01/2027 18:00 WIB"
GROUPS = ("-1001", "-1002")


def failure(error, cause):
    error.__cause__ = cause("uji")
    return error


def late_reply():
    return failure(TimedOut(), httpx.ReadTimeout)


def no_connection():
    return failure(NetworkError("httpx.ConnectError"), httpx.ConnectError)


def fake_store():
    store = Mock()
    store.fetch_work_order_ps_by_technician.return_value = []
    store.get_work_order_detail.side_effect = lambda key: {"active_assignment": {"id": key}, "updates": []}
    store.get_work_order_assignment.side_effect = lambda key: {"id": key, "main_technician_nik": str(key), "main_technician_name": "Uji"}
    return store


def orders(count):
    return [{"id": number, "order_code": f"WO{number}", "sto2": "PLK"} for number in range(1, count + 1)]


def order_codes(client):
    return [next(line for line in call.kwargs["text"].splitlines() if line.startswith("WO")) for call in client.send_message.await_args_list]


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        sleeping = patch.object(report.asyncio, "sleep", new=AsyncMock())
        self.sleep = sleeping.start()
        self.addCleanup(sleeping.stop)

    async def send(self, results, count=5):
        client = Mock(send_message=AsyncMock(side_effect=results))
        delivery = await report.send_grouped_report(client, 1, orders(count), report_time=REPORT_TIME, store=fake_store())
        return client, delivery

    async def test_late_reply_never_drops_or_repeats_a_message(self):
        for position in (0, 2, 4):
            with self.subTest(position=position), self.assertLogs(report.logger, "WARNING") as logs:
                results = [None] * 5
                results[position] = late_reply()
                client, delivery = await self.send(results)
                self.assertEqual(order_codes(client), ["WO1", "WO2", "WO3", "WO4", "WO5"])
                self.assertEqual(delivery, (4, 5))
                self.assertIn(f"pesan {position + 1} dari 5 belum pasti terkirim (ReadTimeout)", logs.output[0])

    async def test_message_that_never_left_is_sent_again(self):
        for cause in (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            with self.subTest(cause=cause.__name__):
                client, delivery = await self.send([None, failure(TimedOut(), cause), None, None], count=3)
                self.assertEqual(order_codes(client), ["WO1", "WO2", "WO2", "WO3"])
                self.assertEqual(delivery, (3, 3))

    async def test_connection_is_retried_twice_then_next_message_follows(self):
        with self.assertLogs(report.logger, "WARNING") as logs:
            client, delivery = await self.send([no_connection(), no_connection(), no_connection(), None], count=2)
        self.assertEqual(order_codes(client), ["WO1", "WO1", "WO1", "WO2"])
        self.assertEqual(delivery, (1, 2))
        self.assertEqual([call.args[0] for call in self.sleep.await_args_list], [5, 15, report.SEND_INTERVAL_SECONDS, report.SEND_INTERVAL_SECONDS])
        self.assertIn("pesan 1 dari 2 tidak terkirim (ConnectError)", logs.output[0])

    async def test_report_stops_when_telegram_is_unreachable(self):
        with self.assertLogs(report.logger, "ERROR"):
            client, delivery = await self.send([None] + [late_reply() for _ in range(3)], count=9)
        self.assertEqual(client.send_message.await_count, 4)
        self.assertEqual(delivery, (1, 9))

    async def test_scattered_late_replies_do_not_stop_the_report(self):
        with self.assertLogs(report.logger, "WARNING"):
            client, delivery = await self.send([late_reply(), late_reply(), None] * 3, count=9)
        self.assertEqual(client.send_message.await_count, 9)
        self.assertEqual(delivery, (3, 9))

    async def test_rejected_content_is_still_reported_as_an_error(self):
        with self.assertRaises(BadRequest):
            await self.send([BadRequest("uji")])

    async def test_reply_is_awaited_longer_than_the_default(self):
        client, _ = await self.send([None], count=1)
        self.assertEqual(client.send_message.await_args.kwargs["read_timeout"], 30)


class CallerTests(unittest.IsolatedAsyncioTestCase):
    async def scheduled(self, results):
        client = Mock(send_message=AsyncMock(side_effect=results))
        store = fake_store()
        store.fetch_work_orders.return_value = {"rows": orders(3)}
        with (patch.object(report.asyncio, "sleep", new=AsyncMock()), patch.object(bot, "postgres_store", store),
              patch.object(bot, "WORK_ORDER_PROGRESS_REPORT_TARGET_CHAT_IDS", GROUPS),
              patch.object(bot, "log_bot_usage", new=AsyncMock()) as usage):
            await bot.send_scheduled_work_order_progress_report(SimpleNamespace(bot=client))
        return client, usage.await_args.kwargs

    async def test_second_group_receives_everything_after_a_late_reply_in_the_first(self):
        with self.assertLogs(report.logger, "WARNING"):
            client, usage = await self.scheduled([None, late_reply(), None, None, None, None])
        self.assertEqual([call.kwargs["chat_id"] for call in client.send_message.await_args_list], [GROUPS[0]] * 3 + [GROUPS[1]] * 3)
        self.assertEqual(usage["status"], "PARTIAL")
        self.assertIn("5/6 messages confirmed", usage["detail"])

    async def test_usage_log_tells_complete_from_lost(self):
        _, usage = await self.scheduled([None] * 6)
        self.assertEqual(usage["status"], "SUCCESS")
        with self.assertLogs(report.logger, "WARNING"):
            _, usage = await self.scheduled([late_reply() for _ in range(6)])
        self.assertEqual(usage["status"], "ERROR")

    async def test_owner_is_told_when_the_requested_report_is_uncertain(self):
        for delivery, replies in ((report.Delivery(2, 3), 2), (report.Delivery(3, 3), 1)):
            with self.subTest(delivery=delivery):
                message = Mock(reply_text=AsyncMock())
                update = SimpleNamespace(effective_user=SimpleNamespace(id=7), effective_chat=SimpleNamespace(id=7), effective_message=message)
                store = Mock()
                store.fetch_work_orders.return_value = {"rows": orders(3)}
                with (patch.object(bot, "postgres_store", store), patch.object(bot.owner_topics, "is_personal", return_value=True),
                      patch.object(bot, "get_primary_owner_chat_id", return_value="7"),
                      patch.object(bot, "send_work_order_progress_report", new=AsyncMock(return_value=delivery))):
                    await bot.work_order_progress_report_command(update, SimpleNamespace(bot=Mock()))
                self.assertEqual(message.reply_text.await_count, replies)
                if replies == 2:
                    self.assertIn("2 dari 3 pesan dipastikan terkirim", message.reply_text.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
