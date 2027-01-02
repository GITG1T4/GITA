import asyncio
import sys
import unittest
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import daily_ps_report as report

DAY = date(2026, 12, 30)


def technician(nik, name, ps=0, status="M", **profile):
    return SimpleNamespace(nik=nik, name=name, ps=ps, status=status, profile=profile)


def order(main, partner="", status="ACCEPTED"):
    return {"main_technician_nik": main, "partner_technician_nik": partner, "assignment_status": status}


class DailyReportTests(unittest.TestCase):
    def build(self, people, hour, orders=(), manual=(), source="READY"):
        store = MagicMock()
        store.normalize_nik.side_effect = lambda value: str(value or "")
        store.fetch_performance_dashboard.return_value = {"technician_rows": [
            {"technician_nik": person.nik, "technician_name": person.name, "ps_count": person.ps, "ao_count": person.ps, "sto": "PLK"} for person in people if person.ps]}
        store.fetch_technicians.return_value = [{"nik": person.nik, "full_name": person.name, "sto": "PLK", **person.profile} for person in people]
        store.fetch_jadwal_kehadiran_for_month.return_value = [
            {"nik": person.nik, "schedule_date": DAY, "status": person.status, "id": number} for number, person in enumerate(people) if person.status]
        store.fetch_work_orders.return_value = {"rows": list(orders)}
        jobs = {"side_effect": manual} if isinstance(manual, Exception) else {"return_value": list(manual)}
        with patch.object(report, "postgres_store", store), patch.object(report.manual_productivity, "load", **jobs), \
             patch.object(report.bima_hybrid_store, "health", return_value={"status": source}), patch.object(report.logger, "warning"):
            return report.build_report(datetime(2026, 12, 30, hour))

    def labels(self, built):
        return {row["technician_name"]: row["label"] for row in built["members"]}

    def test_categories_and_hours(self):
        self.assertEqual([report.category(total) for total in (0, 1, 2, 3, 4, 500)], [*report.LABELS, report.LABELS[-1]])
        self.assertEqual(report.HOURS, (12, 15, 18, 21))

    def test_afternoon_shows_progress_without_harsh_labels(self):
        people = [technician("1", "A", 3), technician("2", "B", 1), technician("3", "C"), technician("4", "D", 6), technician("5", "E", 2)]
        built = self.build(people, 15)
        self.assertEqual(self.labels(built), {"A": "Mantap, lanjutkan", "D": "Mantap, lanjutkan", "B": "Ayo tambah lagi", "E": "Ayo tambah lagi", "C": "Belum PS"})
        for wording in ("Kurang", "tercapai"):
            self.assertNotIn(wording, report.build_message(built) + report.build_document(built))
        self.assertFalse(any(label in report.build_message(built) + report.build_document(built) for label in report.LABELS))

    def test_evening_separates_missing_orders_from_missing_results(self):
        people = [technician("1", "Punya"), technician("2", "Kosong"), technician("3", "Pendamping"), technician("4", "Satu", 1)]
        built = self.build(people, 18, [order("1", "3", "BLOCKED"), order("1")])
        self.assertEqual(self.labels(built), {"Punya": "Perlu konseling", "Kosong": "Tanpa order", "Pendamping": "Perlu konseling", "Satu": "Peringatan keras"})
        message = report.build_message(built)
        self.assertIn("• Punya · sisa 2, kendala 1", message)
        self.assertIn("• Pendamping · mendampingi 1 order", message)
        self.assertIn("<b>⚪ Tanpa order</b>\n• Kosong", message)
        self.assertEqual((built["open"], built["blocked"]), (2, 1))

    def test_manual_jobs_count_the_same_in_message_and_image(self):
        manual = [{"technician_nik": "1"}, {"technician_nik": "1"}, {"technician_nik": "1", "voided_at": DAY}, {"technician_nik": "1", "already_ps": True}]
        built = self.build([technician("1", "A", 1)], 21, manual=manual)
        self.assertEqual(self.labels(built), {"A": "Sesuai target"})
        self.assertIn("🟢 A — <b>3</b> (2 manual)", report.build_message(built))
        self.assertIn('<td class="total">3</td>', report.build_document(built))

    def test_equal_results_share_a_rank(self):
        built = self.build([technician("9", "B", 1), technician("1", "C", 1), technician("5", "A", 2), technician("7", "D")], 12)
        self.assertEqual([(row["rank"], row["technician_name"]) for row in built["members"]], [(1, "A"), (2, "B"), (2, "C"), (4, "D")])

    def test_unread_data_postpones_the_assessment(self):
        for changes, text in (({"source": "PROCESSING"}, "Data sisa order belum terbaca."), ({"manual": RuntimeError("x")}, "Data pekerjaan manual belum terbaca.")):
            with self.subTest(text):
                built = self.build([technician("1", "A")], 21, **changes)
                self.assertEqual((built["assessed"], self.labels(built)), (False, {"A": "Belum PS"}))
                self.assertIn(text, report.build_message(built))
                self.assertIn(text, report.build_document(built))

    def test_days_off_and_unscheduled_results_stay_out(self):
        built = self.build([technician("1", "Masuk", 2), technician("2", "Libur", 4, "L"), technician("3", "Luar", 5, "")], 18)
        self.assertEqual((built["total"], built["target"], built["off"]), (2, 3, ["Libur"]))
        self.assertIn("Libur, tidak dinilai: Libur.", report.build_document(built))
        self.assertNotIn("Luar", report.build_document(built))

    def test_names_are_escaped_and_ids_stay_private(self):
        built = self.build([technician("26990001", "<b>Budi</b>", 1), technician("26990002", "Cici", telegram_username="cici")], 15)
        output = report.build_message(built) + report.build_document(built)
        self.assertNotIn("<b>Budi", output)
        self.assertNotIn("2699000", output)
        self.assertIn("@cici", output)

    def test_empty_schedule_is_reported(self):
        built = self.build([], 18)
        self.assertIn("Belum ada teknisi terjadwal MASUK.", report.build_message(built))
        self.assertIn("Belum ada teknisi terjadwal MASUK.", report.build_document(built))

    def test_waiting_for_the_source_has_a_limit(self):
        with patch.object(report.bima_hybrid_store, "health", return_value={"status": "PROCESSING"}) as health, patch.object(report.time, "sleep") as sleep:
            report.wait_for_source()
        self.assertEqual((health.call_count, sleep.call_count), (report.SOURCE_CHECKS, report.SOURCE_CHECKS))

    def test_long_message_is_sent_after_the_photo(self):
        for size, messages in ((3, 0), (60, 1)):
            with self.subTest(size):
                built = self.build([technician(str(number), f"Teknisi Contoh {number}", 1) for number in range(size)], 15)
                fake_bot = SimpleNamespace(LOCAL_TIMEZONE=None, WORK_ORDER_PROGRESS_REPORT_TARGET_CHAT_IDS=("uji",), logger=MagicMock())
                telegram = SimpleNamespace(send_photo=AsyncMock(), send_message=AsyncMock())
                with patch.dict(sys.modules, {"bot": fake_bot}), patch.object(report, "wait_for_source"), \
                     patch.object(report, "build_report", return_value=built), patch.object(report, "capture_report", return_value=b"png"):
                    asyncio.run(report.send_scheduled_daily_ps_report(SimpleNamespace(bot=telegram)))
                self.assertEqual((telegram.send_photo.await_count, telegram.send_message.await_count), (1, messages))
                self.assertLessEqual(report.visible_length(telegram.send_photo.await_args.kwargs["caption"]), 1024)


if __name__ == "__main__":
    unittest.main()
