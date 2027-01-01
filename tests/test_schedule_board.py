import copy
import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from flask import Flask

import attendance_control as attendance
import monthly_discipline
import technician_evaluation
from gita.schedule import board, publishing, web
from gita.schedule.publishing import ScheduleChange, ScheduleConflict, publish_schedule
from gita.web import data_guard

JANUARY = date(2027, 1, 1)
AJAX = {"X-Requested-With": "XMLHttpRequest"}


def january(number):
    return date(2027, 1, number)


def at(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=attendance.TZ)


class FakeDatabase:
    def __init__(self, technicians, entries=()):
        self.technicians = technicians
        self.entries = [dict(row) for row in entries]
        self.changes, self.messages = [], []
        self.fail_on = ""

    def __enter__(self):
        self.backup = copy.deepcopy((self.entries, self.changes, self.messages))
        return self

    def __exit__(self, error, *_):
        if error:
            self.entries, self.changes, self.messages = self.backup
        return False

    def cursor(self):
        return FakeCursor(self)

    def status(self, nik, day):
        return next((row["status"] for row in self.entries if row["nik"] == nik and row["schedule_date"] == day), "")


class FakeCursor:
    def __init__(self, database):
        self.database, self.rows, self.description = database, [], []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, query, params):
        text = query.as_string(None)
        if ".technicians" in text:
            assert "for update" in text
            rows = [row for row in self.database.technicians if row["id"] in params[0] and row["active"]]
        else:
            rows = [{name: row[name] for name in ("nik", "schedule_date", "status")} for row in self.database.entries if row["nik"] in params[0] and row["schedule_date"] in params[1]]
        names = list(rows[0]) if rows else ["nik"]
        self.description = [type("Column", (), {"name": name}) for name in names]
        self.rows = [tuple(row[name] for name in names) for row in rows]

    def fetchall(self):
        return self.rows

    def executemany(self, query, rows):
        text = query.as_string(None)
        if self.database.fail_on and self.database.fail_on in text:
            raise RuntimeError("database terputus")
        assert all(text.count("%s") == len(row) for row in rows)
        if text.startswith("delete"):
            self.database.entries = [row for row in self.database.entries if (row["schedule_date"], row["nik"]) not in rows]
        elif ".jadwal_kehadiran_entries" in text:
            names = ("entry_key", "schedule_date", "group_name", "full_name", "nik", "status", "note", "input_by")
            self.database.entries += [dict(zip(names, row)) for row in rows]
            keys = [row["entry_key"] for row in self.database.entries if row.get("entry_key")]
            assert len(keys) == len(set(keys))
        elif ".schedule_changes" in text:
            self.database.changes += rows
        else:
            self.database.messages += rows


def technician(ident, **values):
    return {"id": ident, "nik": f"00{ident}", "full_name": f"Teknisi {ident}", "active": True, "job_id_real": "TEKNISI_PROVISIONING", "service_area": "SA PALANGKARAYA",
            "sto": "PLK", "telegram_user_id": f"90{ident}", "telegram_chat_id": None, "chat_id": None, **values}


def entry(ident, day, status):
    return {"nik": f"00{ident}", "schedule_date": day, "status": status}


class TacticalAbsenceTests(unittest.TestCase):
    def monthly(self, day, synced, raw="A"):
        return [{"nik": "001", "status_date": day, "raw_code": raw, "normalized_status": None, "source_synced_at": synced}]

    def verdict(self, schedule, day, synced, now):
        rows = attendance.merge_tactical([], self.monthly(day, synced))
        return attendance.assemble(day, [technician(1)], [entry(1, day, schedule)], rows, [], [], [], now)[0]

    def test_absence_counts_only_when_downloaded_after_the_cutoff(self):
        day = january(5)
        self.assertEqual(self.verdict("M", day, at(day, 13, 44), at(day, 15))["comparison"], "UNVERIFIED")
        self.assertEqual(self.verdict("M", day, at(day, 13, 50), at(day, 15))["comparison"], "MISMATCH")
        self.assertEqual(self.verdict("M", day, at(january(9), 8), at(january(9), 9))["comparison"], "MISMATCH")

    def test_absence_schedule_is_straight(self):
        day = january(5)
        self.assertEqual(self.verdict("A", day, at(day, 14), at(day, 15))["comparison"], "MATCH")

    def test_day_off_does_not_require_attendance(self):
        day = january(5)
        resting = self.verdict("L", day, at(day, 14), at(day, 15))
        self.assertEqual((resting["comparison"], resting["actual_code"], resting["attendance"]), ("MATCH", "A", "Libur, tidak wajib absen"))
        self.assertEqual(self.verdict("L", day, at(day, 13, 44), at(day, 15))["comparison"], "UNVERIFIED")
        working = attendance.assemble(day, [technician(1)], [entry(1, day, "L")], [{"nik": "001", "status_date": day, "is_present": True}], [], [], [], at(day, 15))[0]
        self.assertEqual(working["comparison"], "MISMATCH")
        for schedule in ("M", "I", "S", "C"):
            self.assertEqual(self.verdict(schedule, day, at(day, 14), at(day, 15))["comparison"], "MISMATCH")

    def test_future_absence_codes_and_unknown_codes_are_ignored(self):
        self.assertEqual(attendance.merge_tactical([], self.monthly(january(20), at(january(5), 14))), [])
        self.assertEqual(attendance.merge_tactical([], self.monthly(january(5), at(january(6), 14), "X")), [])

    def test_daily_presence_still_wins_over_monthly_absence(self):
        day = january(5)
        daily = [{"nik": "001", "status_date": day, "is_present": True, "attendance_code": "MASUK"}]
        self.assertTrue(attendance.merge_tactical(daily, self.monthly(day, at(day, 14)))[0]["is_present"])


class AbsenceScoreTests(unittest.TestCase):
    def score(self, schedule, present):
        days = [january(5), january(6)]
        absence = {"is_present": False, "attendance_code": "A", "last_sync_at": at(january(6), 14)}
        actual = {days[0]: {"is_present": True, "presence_at": at(days[0], 6)}, days[1]: {"is_present": True, "presence_at": at(days[1], 6)} if present else absence}
        checks = {day: {"checked_in_at": at(day, 7)} for day in days[:2 if present else 1]}
        proofs = {day: {"submitted_at": at(day, 8), "validation_status": "VALID"} for day in days[:2 if present else 1]}
        return technician_evaluation.calculate(technician(1), JANUARY, january(31), 66, {days[0]: {"status": "M"}, days[1]: {"status": schedule}}, actual, {}, checks, proofs, [], at(date(2027, 2, 1), 9))

    def test_changing_work_to_absent_no_longer_improves_the_score(self):
        absent, work = self.score("A", False), self.score("M", False)
        self.assertEqual(absent["attendance_score"], 50)
        self.assertEqual(absent["final"], work["final"])
        self.assertLess(absent["final"], self.score("M", True)["final"])

    def test_leave_and_day_off_stay_outside_the_score(self):
        for status in ("L", "C", "I", "S"):
            self.assertEqual(self.score(status, False)["attendance_score"], 100)

    def test_absent_day_is_counted_in_coaching_list(self):
        day, now = january(5), at(january(6), 9)
        absence = [{"nik": "001", "status_date": day, "is_present": False, "attendance_code": "A", "last_sync_at": at(day, 14)}]
        results = [monthly_discipline.project(now, [technician(1)], [entry(1, day, status)], absence, [], [], []) for status in ("A", "M", "L")]
        self.assertEqual([len(result) for result in results], [1, 1, 0])
        self.assertEqual(results[0][0]["counts"], results[1][0]["counts"])
        self.assertEqual(results[0][0]["counts"]["absent"], 1)


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.database = FakeDatabase([technician(1), technician(2, telegram_user_id=None), technician(3, active=False)], [entry(1, january(12), "M"), entry(1, january(18), "L")])
        for target, value in (("get_connection", self.database), ("is_write_enabled", True)):
            patcher = patch.object(publishing.store, target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_whole_month_is_saved_once_with_one_message_per_technician(self):
        changes = [ScheduleChange(ident, january(number), "L" if number % 6 == 0 else "M", "") for ident in (1, 2) for number in range(1, 12)]
        result = publish_schedule(changes, " Pengisian jadwal ", "admin", "777")
        self.assertEqual(result, {"tanggal": 22, "teknisi": 2, "pesan": 1})
        self.assertEqual(self.database.status("002", january(6)), "L")
        self.assertEqual(len(self.database.changes), 22)
        self.assertEqual([row[1] for row in self.database.messages], ["901", "777"])
        self.assertIn("Januari 2027\n• Masuk: 1–5, 7–11\n• Libur: 6\nAlasan: Pengisian jadwal", self.database.messages[0][2])
        self.assertIn("22 tanggal untuk 2 teknisi", self.database.messages[1][2])

    def test_permit_moves_the_day_off_and_records_both_dates(self):
        publish_schedule([ScheduleChange(1, january(12), "S", "M", january(18))], "Sakit", "admin")
        self.assertEqual((self.database.status("001", january(12)), self.database.status("001", january(18))), ("S", "M"))
        self.assertEqual([(row[2], row[3], row[4]) for row in self.database.changes], [("M", "S", january(18)), ("L", "M", january(18))])

    def test_permit_can_use_a_day_off_from_the_same_draft(self):
        publish_schedule([ScheduleChange(2, january(5), "I", "", january(7)), ScheduleChange(2, january(7), "L", "")], "Izin", "admin")
        self.assertEqual(self.database.status("002", january(7)), "M")

    def test_permit_without_valid_replacement_saves_nothing(self):
        for replacement in (None, january(11), january(12), january(20)):
            with self.assertRaises(ValueError):
                publish_schedule([ScheduleChange(1, january(12), "I", "M", replacement)], "Izin", "admin")
        with self.assertRaises(ValueError):
            publish_schedule([ScheduleChange(1, january(12), "I", "M", january(18)), ScheduleChange(1, january(13), "I", "", january(18))], "Izin", "admin")
        self.assertEqual((self.database.status("001", january(12)), self.database.changes), ("M", []))

    def test_cell_changed_by_someone_else_blocks_the_whole_publish(self):
        with self.assertRaises(ScheduleConflict) as caught:
            publish_schedule([ScheduleChange(1, january(12), "C", "L"), ScheduleChange(2, january(1), "M", "")], "Cuti", "admin")
        self.assertEqual(caught.exception.cells, [(1, january(12))])
        self.assertEqual((self.database.status("002", january(1)), self.database.messages), ("", []))

    def test_repeating_a_finished_publish_changes_nothing(self):
        changes = [ScheduleChange(1, january(12), "S", "M", january(18))]
        publish_schedule(changes, "Sakit", "admin")
        self.assertEqual(publish_schedule(changes, "Sakit", "admin")["tanggal"], 0)
        self.assertEqual(len(self.database.changes), 2)

    def test_clearing_a_cell_removes_the_entry(self):
        publish_schedule([ScheduleChange(1, january(12), "", "M")], "Salah isi", "admin")
        self.assertEqual(self.database.status("001", january(12)), "")
        self.assertEqual(self.database.changes[0][2:4], ("M", "—"))

    def test_failure_midway_rolls_everything_back(self):
        self.database.fail_on = ".attendance_notifications"
        with self.assertRaises(RuntimeError):
            publish_schedule([ScheduleChange(1, january(12), "L", "M")], "Tukar", "admin")
        self.assertEqual((self.database.status("001", january(12)), self.database.changes), ("M", []))

    def test_invalid_requests_are_rejected_before_saving(self):
        valid = ScheduleChange(1, january(2), "M", "")
        for changes, reason in (([], "x"), ([valid], " "), ([valid], "x" * 1001), ([valid, valid], "x"), ([ScheduleChange(1, january(2), "Z", "")], "x"), ([ScheduleChange(3, january(2), "M", "")], "x")):
            with self.assertRaises(ValueError):
                publish_schedule(changes, reason, "admin")
        with patch.object(publishing.store, "is_write_enabled", return_value=False), self.assertRaises(ValueError):
            publish_schedule([valid], "x", "admin")
        self.assertEqual(self.database.changes, [])

    def test_duplicate_nik_is_rejected(self):
        self.database.technicians.append(technician(4, nik="001"))
        with self.assertRaises(ValueError):
            publish_schedule([ScheduleChange(1, january(2), "M", ""), ScheduleChange(4, january(2), "M", "")], "x", "admin")

    def test_owner_message_fits_telegram_for_every_technician(self):
        people = {ident: technician(ident, full_name="NAMA TEKNISI YANG PANJANG SEKALI " + str(ident)) for ident in range(1, 137)}
        grouped = {ident: [publishing.ScheduleWrite(ident, january(number), "", "M", None) for number in range(1, 32)] for ident in people}
        message = publishing.owner_message(people, grouped, ["Alasan: uji"])
        self.assertLessEqual(len(message), publishing.MAX_MESSAGE_LENGTH)
        self.assertIn("4216 tanggal untuk 136 teknisi", message)


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.today = datetime.now(attendance.TZ).date()
        self.month = self.today.replace(day=1)
        previous = board.shift_month(self.month, -1)
        following = board.shift_month(self.month, 1)
        self.entries = [entry(1, previous + timedelta(days=offset), "L") for offset in (4, 10)] + [entry(1, self.month, "M"), entry(1, following + timedelta(days=2), "L")]
        sources = {
            "jadwal_kehadiran_entries": lambda start, end: [dict(row, note="") for row in self.entries if start <= row["schedule_date"] <= end],
            "tactical_daily_status": lambda *_: [{"nik": "001", "status_date": self.month, "is_present": True, "attendance_code": "MASUK", "presence_at": None, "last_sync_at": None, "updated_at": at(self.month, 13, 50)}],
        }

        def rows(query, params=()):
            return next((source(*params) for table, source in sources.items() if table in query), [])

        for target, name, source in ((attendance, "_rows", rows), (board.store, "fetch_active_technicians", lambda: [technician(1), technician(2, sto="KKN")])):
            patcher = patch.object(target, name, side_effect=source)
            patcher.start()
            self.addCleanup(patcher.stop)
        app = Flask(__name__)
        app.secret_key = "test-only"
        app.extensions["schedule_owner_chat"] = lambda: "777"
        app.register_blueprint(copy.copy(data_guard.ajax))
        limiter = patch.object(data_guard.rate_limiter, "allow", return_value=True)
        limiter.start()
        self.addCleanup(limiter.stop)
        self.client = app.test_client()

    def read(self, path="/ajax/jadwal/bulan", **values):
        form = {"bulan": f"{self.month:%Y-%m}", "tanggal_banding": 1, "halaman": 1, **values}
        return self.client.post(path, data=form, headers=AJAX)

    def test_default_scope_shows_only_scheduled_people_and_their_days_off(self):
        data = self.read().get_json()
        self.assertEqual([row["nama"] for row in data["teknisi"]], ["Teknisi 1"])
        row = data["teknisi"][0]
        self.assertEqual((row["jadwal"][0], row["aktual"][0], row["rutin"]), ("M", "M", True))
        self.assertEqual(len(row["jadwal"]), data["jumlah_hari"])
        self.assertEqual(row["libur_terakhir"], (board.shift_month(self.month, -1) + timedelta(days=10)).isoformat())
        self.assertEqual(len(row["libur_berikut"]), 1)
        self.assertTrue(data["diunduh"].startswith(f"{self.month}T13:50"))
        self.assertEqual(data["aktif"], 2)

    def test_newest_entry_wins_when_a_day_is_stored_twice(self):
        self.entries = [entry(1, self.month, "C"), entry(1, self.month, "M")]
        self.assertEqual(self.read().get_json()["teknisi"][0]["jadwal"][0], "C")

    def test_scope_and_filters(self):
        self.assertEqual(len(self.read(cakupan="SEMUA").get_json()["teknisi"]), 2)
        self.assertEqual([row["nama"] for row in self.read(cakupan="SEMUA", sto="KKN").get_json()["teknisi"]], ["Teknisi 2"])
        self.assertEqual(self.read(cakupan="SEMUA", status="EMPTY").get_json()["tersaring"], 1)

    def test_day_details_can_be_limited_to_one_technician(self):
        rows = self.read("/ajax/jadwal/hari", tanggal=self.month.isoformat(), cakupan="SEMUA", teknisi=1).get_json()["baris"]
        self.assertEqual([(row["nama"], row["banding"]) for row in rows], [("Teknisi 1", "MATCH")])

    def test_invalid_input_and_missing_marker_are_rejected(self):
        for values in ({"bulan": "2027-13"}, {"bulan": "x"}, {"status": "Z"}, {"cakupan": "x"}, {"halaman": 0}, {"tanggal_banding": 32}):
            self.assertEqual(self.read(**values).status_code, 400, values)
        self.assertEqual(self.read("/ajax/jadwal/hari", tanggal="2027-02-31").status_code, 400)
        self.assertEqual(self.client.post("/ajax/jadwal/terbit", data={"perubahan": "[]"}).status_code, 400)

    def test_read_failure_is_not_shown_as_zero(self):
        with patch.object(board, "load_board", side_effect=RuntimeError("rahasia")), self.assertLogs(web.logger, "ERROR"):
            response = self.read()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("rahasia", response.get_data(as_text=True))

    def publish(self, rows, reason="Tukar libur"):
        return self.client.post("/ajax/jadwal/terbit", data={"alasan": reason, "perubahan": rows if isinstance(rows, str) else json.dumps(rows)}, headers=AJAX)

    def test_publish_passes_parsed_changes_and_reports_conflicts(self):
        with patch.object(web, "publish_schedule", return_value={"tanggal": 1, "teknisi": 1, "pesan": 1}) as publish:
            self.assertEqual(self.publish([[1, "2027-01-12", "S", "M", "2027-01-18"]]).get_json(), {"ok": True, "tanggal": 1, "teknisi": 1, "pesan": 1})
        publish.assert_called_once_with([ScheduleChange(1, january(12), "S", "M", january(18))], "Tukar libur", "WEB", "777")
        with patch.object(web, "publish_schedule", side_effect=ScheduleConflict([(1, january(12))])):
            response = self.publish([[1, "2027-01-12", "L", "M", None]])
        self.assertEqual((response.status_code, response.get_json()["bentrok"]), (409, [[1, "2027-01-12"]]))

    def test_malformed_changes_never_reach_the_database(self):
        with patch.object(web, "publish_schedule") as publish:
            for rows in ("x", "{}", [], [[1]], [["1", "2027-01-12", "M", "", None]], [[True, "2027-01-12", "M", "", None]], [[1, "2027-02-31", "M", "", None]], [[1, "2027-01-12", "<b>", "", None]], [[1, "2027-01-12", "M", None, None]], [[1, "2027-01-12", "M", "", 5]], [[1, "2027-01-12", "M", "", None]] * 5001):
                self.assertEqual(self.publish(rows).status_code, 400)
        publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
