import subprocess
import sys
import unittest
from datetime import date, datetime, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import attendance_control as attendance
import bot
from gita.schedule import reminders

SATURDAY = date(2027, 1, 2)
SUNDAY = date(2027, 1, 3)


def technician(ident, name, sto="PLK", chat="auto"):
    return {"id": ident, "nik": f"1000{ident}", "full_name": name, "sto": sto, "job_id_real": "TEKNISI_PROVISIONING", "telegram_username": f"akun{ident}", "telegram_user_id": f"77{ident}" if chat == "auto" else chat}


def entry(ident, status, day=SATURDAY):
    return {"nik": f"1000{ident}", "schedule_date": day, "status": status, "note": ""}


def at(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=attendance.TZ)


class FakeConnection:
    def __init__(self):
        self.written = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def cursor(self):
        return self

    def executemany(self, _query, rows):
        self.written.extend(rows)


class ReminderCase(unittest.TestCase):
    def setUp(self):
        self.technicians = [technician(1, "ANDI"), technician(2, "BUDI"), technician(3, "CITRA", "KKN"), technician(4, "DEDI"), technician(5, "EKO", chat="")]
        self.entries = [entry(1, "M"), entry(2, "M"), entry(3, "M"), entry(4, "L"), entry(5, "M"), entry(1, "L", SUNDAY)]
        self.tactical, self.checkins, self.trips, self.evidence = [], [], [], []
        self.connection = FakeConnection()
        for target, name, replacement in (
            (reminders.store, "fetch_active_technicians", lambda: self.technicians),
            (reminders.store, "fetch_tactical_status_for_date", lambda _target: self.tactical),
            (reminders.store, "fetch_briefing_attendance_for_date", lambda _target: self.evidence),
            (reminders.store, "get_connection", lambda: self.connection),
            (attendance, "activity_rows", lambda _target: self.checkins),
            (attendance, "_rows", self.read),
        ):
            patcher = patch.object(target, name, side_effect=replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def read(self, query, params=()):
        if "surat_tugas_requests" in query:
            return self.trips
        first, last = params
        return [row for row in self.entries if first <= row["schedule_date"] <= last]

    def queue(self, slot, now):
        reminders.queue_reminders(slot, now)
        group = [row for row in self.connection.written if ":grup:" in row[0]]
        personal = {row[1]: row[3] for row in self.connection.written if ":grup:" not in row[0]}
        return group, personal


class EveningTests(ReminderCase):
    def test_group_lists_every_technician_on_duty_tomorrow(self):
        group, _ = self.queue(reminders.TOMORROW, at(date(2027, 1, 1), 23))
        self.assertEqual(len(group), 1)
        key, chat, thread, message = group[0]
        self.assertEqual((chat, thread), (attendance.BEST_CHAT, attendance.BEST_THREAD))
        self.assertTrue(key.startswith(attendance.REMINDER_PREFIX))
        self.assertIn("TEKNISI MASUK BESOK", message)
        self.assertIn("Sabtu, 2 Januari 2027", message)
        self.assertIn("4 teknisi terjadwal masuk", message)
        for name in ("ANDI", "BUDI", "CITRA", "EKO"):
            self.assertIn(name, message)
        self.assertNotIn("DEDI", message[:message.index("LIBUR BESOK")])
        self.assertLess(message.index("PLK: 3 orang"), message.index("KKN: 1 orang"))
        self.assertIn("07.00 WIB", message)
        self.assertIn("Zoom LMB", message)

    def test_personal_message_only_reaches_duty_with_an_account(self):
        _, personal = self.queue(reminders.TOMORROW, at(date(2027, 1, 1), 23))
        self.assertEqual(set(personal), {"771", "772", "773"})
        self.assertIn("JADWAL ANDA BESOK: MASUK", personal["771"])
        self.assertIn("Libur berikutnya: Minggu, 3 Januari 2027", personal["771"])
        self.assertNotIn("Libur berikutnya", personal["772"])

    def test_every_group_message_shows_name_and_account(self):
        self.technicians[4]["telegram_username"] = ""
        self.technicians[0]["telegram_username"] = "@akun1"
        for hour, slot in reminders.REMINDER_HOURS.items():
            self.connection.written.clear()
            group, _ = self.queue(slot, at(date(2027, 1, 1) if hour >= 22 else SATURDAY, hour))
            listed = [line.split(". ", 1)[1] for line in group[0][3].split("\n") if line[:1].isdigit()]
            self.assertEqual(listed, ["ANDI @akun1", "BUDI @akun2", "EKO", "CITRA @akun3"], hour)

    def test_last_day_of_month_reads_the_next_month(self):
        self.entries = [entry(1, "M", date(2027, 2, 1))]
        group, personal = self.queue(reminders.TOMORROW, at(date(2027, 1, 31), 23))
        self.assertIn("Senin, 1 Februari 2027", group[0][3])
        self.assertEqual(set(personal), {"771"})

    def test_sunday_has_no_activity(self):
        self.entries = [entry(1, "M", SUNDAY)]
        group, personal = self.queue(reminders.TOMORROW, at(SATURDAY, 23))
        for message in (group[0][3], personal["771"]):
            self.assertNotIn("kegiatan", message.lower())

    def test_empty_schedule_warns_the_group(self):
        self.entries = []
        group, personal = self.queue(reminders.TOMORROW, at(date(2027, 1, 1), 23))
        self.assertIn("Belum ada teknisi yang terjadwal masuk", group[0][3])
        self.assertEqual(personal, {})

    def test_unreadable_master_sends_nothing(self):
        self.technicians = []
        with self.assertRaises(RuntimeError):
            reminders.queue_reminders(reminders.TOMORROW, at(date(2027, 1, 1), 23))
        self.assertEqual(self.connection.written, [])

    def test_latest_entry_wins(self):
        self.entries = [entry(1, "L"), entry(1, "M"), entry(2, "M")]
        group, _ = self.queue(reminders.TOMORROW, at(date(2027, 1, 1), 23))
        self.assertIn("1 teknisi terjadwal masuk", group[0][3])
        self.assertIn("• ANDI (PLK)", group[0][3])


class MorningTests(ReminderCase):
    def test_morning_uses_today_and_never_claims_absence(self):
        group, personal = self.queue(reminders.TODAY, at(SATURDAY, 6))
        self.assertIn("TEKNISI MASUK HARI INI", group[0][3])
        self.assertIn("Sabtu, 2 Januari 2027", group[0][3])
        self.assertEqual(set(personal), {"771", "772", "773"})
        self.assertIn("WAJIB unggah evidence Zoom LMB lewat /kegiatan sebelum 10.00 WIB", personal["771"])
        self.assertIn("WAJIB unggah evidence", group[0][3])
        for message in (group[0][3], *personal.values()):
            self.assertNotIn("belum absen", message.lower())

    def test_present_technician_is_marked_and_not_messaged(self):
        self.tactical = [{"nik": "10001", "status_date": SATURDAY, "is_present": True, "attendance_code": "MASUK"}]
        self.evidence = [{"technician_id": 2, "submitted_at": at(SATURDAY, 5, 50)}]
        self.trips = [{"nik": "10003", "tanggal_mulai": "01/01/2027", "tanggal_selesai": "05/01/2027", "lokasi": "KKN", "status": "APPROVED"}]
        group, personal = self.queue(reminders.TODAY, at(SATURDAY, 6))
        self.assertIn("ANDI @akun1 (sudah absen)", group[0][3])
        self.assertIn("BUDI @akun2 (evidence sudah masuk)", group[0][3])
        self.assertIn("CITRA @akun3 (SPPD)", group[0][3])
        self.assertEqual(set(personal), {"772", "773"})

    def test_every_hour_has_its_own_keys_for_group_and_personal(self):
        for hour, slot in reminders.REMINDER_HOURS.items():
            self.connection.written.clear()
            group, personal = self.queue(slot, at(date(2027, 1, 1) if hour >= 22 else SATURDAY, hour))
            self.assertEqual((len(group), set(personal)), (1, {"771", "772", "773"}), hour)
        self.connection.written.clear()
        for hour, slot in reminders.REMINDER_HOURS.items():
            reminders.queue_reminders(slot, at(date(2027, 1, 1) if hour >= 22 else SATURDAY, hour))
        keys = [row[0] for row in self.connection.written]
        self.assertEqual((len(keys), len(set(keys))), (4 * len(reminders.REMINDER_HOURS),) * 2)

    def test_seven_oclock_does_not_ask_to_be_on_time_anymore(self):
        for hour, late in ((5, False), (6, False), (7, True)):
            self.connection.written.clear()
            group, personal = self.queue(reminders.TODAY, at(SATURDAY, hour))
            for message in (group[0][3], personal["771"]):
                self.assertEqual("sudah lewat" in message, late, hour)
                self.assertEqual("Absen di Tactical sebelum 07.00 WIB" in message, not late, hour)

    def test_personal_message_stops_asking_for_evidence_once_uploaded(self):
        self.evidence = [{"technician_id": 1, "submitted_at": at(SATURDAY, 5, 50)}]
        _, personal = self.queue(reminders.TODAY, at(SATURDAY, 6))
        self.assertNotIn("WAJIB unggah evidence", personal["771"])
        self.assertIn("WAJIB unggah evidence", personal["772"])

    def test_long_list_is_split_without_losing_names(self):
        self.technicians = [technician(number, f"TEKNISI DENGAN NAMA PANJANG {number:03d}") for number in range(1, 181)]
        self.entries = [entry(number, "M") for number in range(1, 181)]
        group, _ = self.queue(reminders.TODAY, at(SATURDAY, 6))
        self.assertGreater(len(group), 1)
        self.assertTrue(all(len(row[3]) <= 4096 for row in group))
        joined = "\n".join(row[3] for row in group)
        for number in range(1, 181):
            self.assertIn(f"TEKNISI DENGAN NAMA PANJANG {number:03d}", joined)


class EvidenceTests(ReminderCase):
    def test_only_missing_evidence_is_listed_and_messaged(self):
        self.evidence = [{"technician_id": 1, "submitted_at": at(SATURDAY, 7)}, {"technician_id": 2, "submitted_at": None, "absence_reason": "Anak sakit"}]
        group, personal = self.queue(reminders.EVIDENCE, at(SATURDAY, 8))
        message = group[0][3]
        self.assertIn("EVIDENCE ZOOM LMB", message)
        self.assertIn("Sudah unggah: 1 dari 4 teknisi", message)
        self.assertIn("Belum unggah: 2 teknisi", message)
        self.assertIn("CITRA @akun3", message)
        self.assertIn("EKO @akun5", message)
        self.assertNotIn("ANDI", message)
        self.assertIn("BUDI @akun2: Anak sakit", message)
        self.assertEqual(set(personal), {"773"})
        self.assertIn("EVIDENCE ANDA BELUM MASUK", personal["773"])
        self.assertIn("Ditutup 10.00 WIB", personal["773"])

    def test_tactical_leave_is_not_asked_for_evidence(self):
        self.tactical = [{"nik": "10001", "status_date": SATURDAY, "is_present": False, "attendance_code": "IZIN"}]
        group, personal = self.queue(reminders.EVIDENCE, at(SATURDAY, 8))
        self.assertIn("ANDI @akun1: izin", group[0][3])
        self.assertNotIn("771", personal)

    def test_everyone_done_sends_a_short_group_message_only(self):
        self.evidence = [{"technician_id": ident, "submitted_at": at(SATURDAY, 7)} for ident in (1, 2, 3, 5)]
        group, personal = self.queue(reminders.EVIDENCE, at(SATURDAY, 8))
        self.assertIn("Sudah unggah: 4 dari 4 teknisi", group[0][3])
        self.assertNotIn("Belum unggah", group[0][3])
        self.assertEqual(personal, {})

    def test_sunday_and_empty_schedule_send_nothing(self):
        self.entries = [entry(1, "M", SUNDAY)]
        self.assertEqual(self.queue(reminders.EVIDENCE, at(SUNDAY, 8)), ([], {}))
        self.assertEqual(self.queue(reminders.EVIDENCE, at(SATURDAY, 8)), ([], {}))


class DayOffTests(ReminderCase):
    def test_day_off_is_listed_without_tag_and_without_personal_message(self):
        for hour, slot in reminders.REMINDER_HOURS.items():
            self.connection.written.clear()
            group, personal = self.queue(slot, at(date(2027, 1, 1) if hour >= 22 else SATURDAY, hour))
            title = "LIBUR BESOK" if hour >= 22 else "LIBUR HARI INI"
            self.assertIn(f"🏖 {title}: 1 orang\n• DEDI (PLK)\n", group[0][3], hour)
            self.assertNotIn("akun4", group[0][3], hour)
            self.assertNotIn("774", personal, hour)
            self.assertFalse([row for row in self.connection.written if row[0].endswith(":4")], hour)

    def test_day_off_is_not_counted_as_on_duty(self):
        group, _ = self.queue(reminders.TODAY, at(SATURDAY, 5))
        self.assertIn("4 teknisi terjadwal masuk", group[0][3])

    def test_no_day_off_hides_the_section(self):
        self.entries = [entry(1, "M")]
        group, _ = self.queue(reminders.TODAY, at(SATURDAY, 5))
        self.assertNotIn("LIBUR", group[0][3])

    def test_everyone_off_still_shows_the_list(self):
        self.entries = [entry(4, "L")]
        group, personal = self.queue(reminders.TODAY, at(SATURDAY, 5))
        self.assertIn("Belum ada teknisi yang terjadwal masuk", group[0][3])
        self.assertIn("• DEDI (PLK)", group[0][3])
        self.assertEqual(personal, {})

    def test_schedule_changed_after_ten_is_followed_at_eleven(self):
        evening = date(2027, 1, 1)
        _, first = self.queue(reminders.TOMORROW, at(evening, 22))
        self.entries = [entry(4, "M"), entry(1, "L"), entry(2, "M")]
        self.connection.written.clear()
        group, second = self.queue(reminders.TOMORROW, at(evening, 23))
        self.assertEqual((set(first), set(second)), ({"771", "772", "773"}, {"772", "774"}))
        self.assertIn("• ANDI (PLK)", group[0][3])


class SaturdayTests(ReminderCase):
    LINK = "https://zoom.us/j/123?pwd=contoh"

    def setUp(self):
        super().setUp()
        self.technicians[1]["sto"] = "PYM"
        patcher = patch.object(reminders, "LMB_ZOOM_URL", self.LINK)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_group_gets_both_instructions_before_and_on_saturday(self):
        for hour, slot in ((22, reminders.TOMORROW), (23, reminders.TOMORROW), (5, reminders.TODAY), (6, reminders.TODAY), (7, reminders.TODAY)):
            self.connection.written.clear()
            group, _ = self.queue(slot, at(date(2027, 1, 1) if hour >= 22 else SATURDAY, hour))
            message = group[0][3]
            self.assertIn("• PLK dan PYM: ditunggu di Cempaka jam 07.20 WIB", message, hour)
            self.assertIn(f"• STO lain: baris rapi di STO masing-masing dengan APD lengkap, lalu join Zoom:\n{self.LINK}", message, hour)

    def test_personal_message_only_holds_the_instruction_of_its_own_sto(self):
        _, personal = self.queue(reminders.TODAY, at(SATURDAY, 5))
        for chat in ("771", "772"):
            self.assertIn("Anda ditunggu di Cempaka jam 07.20 WIB", personal[chat])
            self.assertNotIn("zoom.us", personal[chat])
        self.assertIn(f"baris rapi di STO KKN dengan APD lengkap, lalu join Zoom:\n{self.LINK}", personal["773"])
        self.assertNotIn("Cempaka", personal["773"])

    def test_other_days_have_no_saturday_instruction(self):
        monday = date(2027, 1, 4)
        self.entries = [entry(1, "M", monday), entry(3, "M", monday), entry(1, "M", SUNDAY), entry(3, "M", SUNDAY)]
        for slot, now in ((reminders.TODAY, at(monday, 6)), (reminders.TODAY, at(SUNDAY, 6)), (reminders.TOMORROW, at(SATURDAY, 23))):
            self.connection.written.clear()
            group, personal = self.queue(slot, now)
            for message in (group[0][3], *personal.values()):
                self.assertNotIn("Cempaka", message)
                self.assertNotIn("zoom.us", message)

    def test_missing_link_keeps_the_instruction_readable(self):
        with patch.object(reminders, "LMB_ZOOM_URL", ""):
            group, personal = self.queue(reminders.TODAY, at(SATURDAY, 5))
        self.assertIn("APD lengkap, lalu join Zoom\n", group[0][3])
        self.assertIn("APD lengkap, lalu join Zoom\n", personal["773"])


class GeneralReminderTests(ReminderCase):
    def test_old_reminder_skips_everyone_who_already_has_a_schedule(self):
        self.entries.extend([entry(6, "A"), entry(7, "")])
        self.assertEqual(reminders.niks_with_schedule(SATURDAY), {"10001", "10002", "10003", "10004", "10005", "10006"})


class BotReminderTests(unittest.IsolatedAsyncioTestCase):
    async def send(self, skipped):
        people = [{"nik": "1", "full_name": "ANDI"}, {"nik": "2", "full_name": "BUDI"}]
        sender = SimpleNamespace(send_message=AsyncMock())
        with patch.object(bot, "fetch_valid_db_tacc_technicians", return_value=people), \
                patch.object(bot, "build_absen_stats", return_value={"belum_absen_list": ["ANDI", "BUDI"]}), \
                patch.object(bot, "build_teknisi_telegram_contact_map_async", AsyncMock(return_value={"ANDI": {"chat_id": "11"}, "BUDI": {"chat_id": "22"}})), \
                patch.object(bot, "build_personal_belum_absen_message", return_value="pesan"), \
                patch.object(bot, "log_bot_usage", AsyncMock()), \
                patch("gita.schedule.reminders.niks_with_schedule", **skipped):
            await bot.send_personal_belum_absen_reminders(sender)
        return [call.kwargs["chat_id"] for call in sender.send_message.call_args_list]

    async def test_technician_with_schedule_is_not_messaged_twice(self):
        self.assertEqual(await self.send({"return_value": {"1"}}), ["22"])

    async def test_unreadable_schedule_keeps_the_old_reminder(self):
        with self.assertLogs("bot", "ERROR"):
            self.assertEqual(await self.send({"side_effect": RuntimeError("db")}), ["11", "22"])

    async def test_failed_build_does_not_stop_the_bot(self):
        context = SimpleNamespace(job=SimpleNamespace(data=reminders.TOMORROW), bot=None, bot_data={})
        with patch("gita.schedule.reminders.queue_reminders", side_effect=RuntimeError("db")), self.assertLogs("bot", "ERROR"):
            await bot.send_schedule_reminders(context)


class RegistrationTests(unittest.TestCase):
    def jobs(self, group):
        queue = SimpleNamespace(run_daily=MagicMock(), run_repeating=MagicMock())
        with patch.object(bot, "GROUP_CHAT_ID", group):
            bot.register_reminder_jobs(SimpleNamespace(job_queue=queue))
        return {call.kwargs["name"]: call for call in queue.run_daily.call_args_list}

    def test_agreed_hours_replace_the_repeated_group_reminders(self):
        jobs = self.jobs("-100123")
        planned = {name: (call.kwargs["time"].replace(tzinfo=None), call.kwargs["data"]) for name, call in jobs.items() if name.startswith("schedule_reminder_")}
        self.assertEqual(planned, {
            "schedule_reminder_2200": (time(22), reminders.TOMORROW),
            "schedule_reminder_2300": (time(23), reminders.TOMORROW),
            "schedule_reminder_0500": (time(5), reminders.TODAY),
            "schedule_reminder_0600": (time(6), reminders.TODAY),
            "schedule_reminder_0700": (time(7), reminders.TODAY),
        })
        self.assertEqual(str(jobs["schedule_reminder_2300"].kwargs["time"].tzinfo), "Asia/Jakarta")
        self.assertEqual([name for name in jobs if name.startswith("attendance_control_")], ["attendance_control_1400"])
        self.assertIn("personal_reminder_0600", jobs)
        self.assertIn("personal_reminder_0645", jobs)

    def test_schedule_reminder_does_not_need_the_main_group(self):
        self.assertIn("schedule_reminder_2300", self.jobs(""))

    def test_bot_does_not_load_excel_library_for_reminders(self):
        script = "import sys; import gita.schedule.reminders; sys.exit('openpyxl' in sys.modules)"
        self.assertEqual(subprocess.run([sys.executable, "-c", script], cwd=Path(bot.__file__).parent, timeout=60).returncode, 0)


if __name__ == "__main__":
    unittest.main()
