import hashlib
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from telegram.error import RetryAfter, TimedOut

import postgres_store
import tactical_file_import as importer
import technician_progress_report as report

WIB = timezone(timedelta(hours=7))


def fake_bot(rows, stored=None):
    bot = Mock(LOCAL_TIMEZONE=WIB, postgres_store=postgres_store)
    bot.parse_tactical_technician_table.return_value = rows
    bot.store_tactical_attendance_values.return_value = (stored, "ok")
    return bot


def person(code, moment, craft="TEKNISI_PROVISIONING", area="PALANGKARAYA"):
    return {"nik": "1", "unit": "B2C", "craft": craft, "service_area": area, "attendance_code": code,
            "presence_at": moment, "last_sync_at": moment}


class ImportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.now = datetime.now(WIB)
        self.today = self.now.date()
        self.summary = self.folder / "ringkasan.json"
        patcher = patch.object(importer.write_summary, "__defaults__", (self.summary,))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_upload_is_checked_before_use(self):
        raw = b"PK\x03\x04isi"
        self.assertEqual(importer.save_upload(raw, hashlib.sha256(raw).hexdigest(), self.folder).suffix, ".xlsx")
        for data, digest in ((raw, "0" * 64), (b"", hashlib.sha256(b"").hexdigest()), (b"MZ", hashlib.sha256(b"MZ").hexdigest())):
            with self.assertRaises(importer.ImportRejected):
                importer.save_upload(data, digest, self.folder)

    def test_dry_run_counts_without_storing(self):
        bot = fake_bot([person("MASUK", self.now), person("X", None)])
        result = importer.import_attendance(bot, self.folder, self.today, False)
        self.assertEqual((result["baris"], result["sah"], result["tersimpan"]), (2, 1, 0))
        bot.store_tactical_attendance_values.assert_not_called()
        self.assertFalse(self.summary.exists())

    def test_write_stores_and_summarizes_without_identity(self):
        rows = [person("MASUK", self.now), person("LIBUR", self.now, area="MUARA TEWEH"), person("MASUK", self.now, "TEKNISI_B2C"), person("X", None)]
        importer.import_attendance(fake_bot(rows, 3), self.folder, self.today, True)
        summary = json.loads(self.summary.read_text(encoding="utf-8"))
        self.assertNotIn("nik", self.summary.read_text(encoding="utf-8").lower())
        text = importer.summary_text(summary, "Provisioning", "B2C", "TEKNISI_PROVISIONING", self.today)
        self.assertIn("Total 3 teknisi", text)
        self.assertIn("Masuk 1 · Libur 1 · Belum absen 1", text)
        self.assertIn("Total 1 teknisi", importer.summary_text(summary, "Assurance", "B2C", "TEKNISI_ASSURANCE,TEKNISI_B2C", self.today))
        self.assertIsNone(importer.summary_text(summary, "Provisioning", "B2C", "", self.today + timedelta(days=1)))

    def test_incomplete_store_or_other_day_is_rejected(self):
        with self.assertRaises(importer.ImportRejected):
            importer.import_attendance(fake_bot([person("MASUK", self.now)], 0), self.folder, self.today, True)
        with self.assertRaises(importer.ImportRejected):
            importer.import_attendance(fake_bot([]), self.folder, self.today - timedelta(days=1), True)
        self.assertFalse(self.summary.exists())


class FloodTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejected_message_is_sent_again_after_the_wait(self):
        client = Mock(send_message=AsyncMock(side_effect=[RetryAfter(28), RetryAfter(3), "terkirim"]))
        with patch.object(report.asyncio, "sleep", new=AsyncMock()) as sleep:
            self.assertEqual(await report.send_after_flood_wait(client, chat_id=1, text="a"), "terkirim")
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [29, 4])

    async def test_unclear_failure_is_never_repeated(self):
        client = Mock(send_message=AsyncMock(side_effect=TimedOut()))
        with self.assertRaises(TimedOut):
            await report.send_after_flood_wait(client, chat_id=1, text="a")
        client.send_message.assert_awaited_once()

    async def test_every_technician_is_reported_despite_rejection(self):
        store = Mock()
        store.fetch_work_order_ps_by_technician.return_value = []
        store.get_work_order_detail.side_effect = lambda key: {"active_assignment": {"id": key}, "updates": []}
        store.get_work_order_assignment.side_effect = lambda key: {"id": key, "main_technician_nik": str(key), "main_technician_name": "Uji"}
        rows = [{"id": n, "order_code": f"WO{n}"} for n in range(1, 31)]
        results = [None] * 20 + [RetryAfter(30)] + [None] * 10
        client = Mock(send_message=AsyncMock(side_effect=results))
        with patch.object(report.asyncio, "sleep", new=AsyncMock()):
            self.assertEqual(await report.send_grouped_report(client, 1, rows, report_time="27/12/2026 12:00 WIB", store=store), (30, 30))
        self.assertEqual(client.send_message.await_count, 31)


if __name__ == "__main__":
    unittest.main()
