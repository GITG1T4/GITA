import copy
import tempfile
import unittest
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from flask import Flask
from openpyxl import load_workbook

import attendance_control as attendance
from gita.schedule import board, web
from gita.schedule.workbook import FIRST_DAY_COLUMN, FIRST_ROW, SUMMARY_LABELS, ScheduleWorkbook, build_workbook
from gita.web import data_guard, export_guard

DECEMBER = date(2026, 12, 1)
NOW = datetime(2027, 1, 1, 20, 0, tzinfo=attendance.TZ)
AJAX = {"X-Requested-With": "XMLHttpRequest"}


def cell(code="", actual="", comparison="UNSCHEDULED", **values):
    return {"code": code, "actual_code": actual, "comparison": comparison, "presence_time": "—", "present": actual == "M", "note": "", **values}


def person(name, cells, **values):
    return {"id": 1, "nik": "001", "name": name, "sto": "PLK", "sa": "SA PALANGKARAYA", "job": "WILSUS", "cells": cells + [cell() for _ in range(31 - len(cells))], **values}


def month_board(rows, downloaded=NOW):
    return {"rows": rows, "days": [{"date": DECEMBER + timedelta(days=offset)} for offset in range(31)], "downloaded_at": downloaded}


def build(rows, **values):
    return build_workbook(month_board(rows, **values), DECEMBER, NOW, "yang dijadwalkan, semua SA dan STO")


def read(content, **values):
    return load_workbook(BytesIO(content), **values)


def summary_of(content, line=FIRST_ROW):
    sheet = read(content, data_only=True)["Jadwal"]
    start = FIRST_DAY_COLUMN + 31 + 1
    return {label: sheet.cell(line, start + offset).value for offset, label in enumerate(SUMMARY_LABELS)}


WORKED = cell("M", "M", "MATCH")
MISSED = cell("M", "A", "MISMATCH")
RESTED = cell("L", "A", "MATCH")
CAME_ON_DAY_OFF = cell("L", "M", "MISMATCH")
WAITING = cell("M", "", "UNVERIFIED")
FUTURE = cell("M", "M", "FUTURE")


class WorkbookTests(unittest.TestCase):
    def test_percentages_count_only_confirmed_duty_days(self):
        result = summary_of(build([person("A", [WORKED, WORKED, WORKED, MISSED, RESTED, CAME_ON_DAY_OFF, WAITING, FUTURE, cell("S", "A", "MISMATCH")])]))
        self.assertEqual((result["M"], result["L"], result["S"], result["Hadir"], result["Mangkir"]), (6, 2, 1, 3, 1))
        self.assertEqual(result["% Kehadiran"], 0.75)
        self.assertEqual((result["Lurus"], result["Tidak lurus"]), (4, 3))
        self.assertAlmostEqual(result["% Lurus"], 4 / 7)
        self.assertAlmostEqual(result["% Masuk"], 6 / 9)

    def test_missing_tactical_data_is_blank_instead_of_zero_percent(self):
        result = summary_of(build([person("A", [WAITING, FUTURE])], downloaded=None))
        self.assertIn(result["% Kehadiran"], (None, ""))
        self.assertIn(result["% Lurus"], (None, ""))
        self.assertEqual(result["% Masuk"], 1)

    def test_every_formula_has_a_stored_result(self):
        content = build([person("A", [WORKED, MISSED]), person("B", [RESTED, WAITING], sto="KKN")])
        formulas, results = read(content), read(content, data_only=True)
        count = 0
        for sheet in formulas:
            for row in sheet.iter_rows():
                for item in row:
                    if item.data_type == "f":
                        count += 1
                        stored = results[sheet.title][item.coordinate]
                        self.assertTrue(stored.value is not None or item.value.startswith('=IF('), (sheet.title, item.coordinate))
        self.assertGreater(count, 180)

    def test_sheets_and_mismatch_list(self):
        book = read(build([person("B", [WORKED, MISSED]), person("A", [CAME_ON_DAY_OFF])]))
        self.assertEqual(book.sheetnames, ["Jadwal", "Ringkasan", "Tactical", "Tidak lurus"])
        rows = [[item.value for item in row[:7]] for row in book["Tidak lurus"].iter_rows(min_row=6)]
        self.assertEqual([(row[1].date(), row[3], row[5], row[6]) for row in rows], [(date(2026, 12, 1), "A", "Libur", "Masuk"), (date(2026, 12, 2), "B", "Masuk", "Mangkir")])

    def test_shared_edge_takes_the_strongest_color(self):
        sheet = read(build([person("A", [WORKED, MISSED, WAITING])]))["Jadwal"]
        first, second, third = (sheet.cell(FIRST_ROW, FIRST_DAY_COLUMN + offset).border for offset in range(3))
        self.assertEqual((first.left.style, first.right.style, second.left.style, second.right.style, third.left.style, third.right.style), ("thin", "medium", "medium", "medium", "medium", "dashed"))

    def test_future_status_is_not_written(self):
        sheet = read(build([person("A", [FUTURE])]))["Tactical"]
        self.assertIsNone(sheet.cell(FIRST_ROW, FIRST_DAY_COLUMN).value)

    def test_names_never_become_formulas(self):
        name = '=HYPERLINK("http://contoh.test","x")\x07'
        book = read(build([person(name, [cell("M", "A", "MISMATCH", note="=1+1")], sto="+1", job="@x", nik="-7")]))
        sheet = book["Jadwal"]
        for item in (sheet.cell(FIRST_ROW, 2), sheet.cell(FIRST_ROW, 3), book["Tidak lurus"].cell(6, 4), book["Tidak lurus"].cell(6, 9)):
            self.assertEqual(item.data_type, "s")
        self.assertEqual(sheet.cell(FIRST_ROW, 2).value, name.rstrip("\x07"))

    def test_empty_month_still_opens(self):
        book = read(build([]))
        self.assertEqual(book["Tidak lurus"]["B3"].value, "Semua tanggal yang sudah terbaca lurus dengan Tactical.")

    def test_group_totals_match_the_people(self):
        rows = [person("A", [WORKED, MISSED]), person("B", [WORKED]), person("C", [WORKED], sto="KKN")]
        sheet = read(build(rows), data_only=True)["Ringkasan"]
        found = {row[1].value: [item.value for item in row[2:7]] for row in sheet.iter_rows(min_row=11, max_row=12)}
        self.assertEqual(found, {"KKN": [1, 1, 0, 1, 0], "PLK": [2, 3, 0, 2, 1]})
        self.assertEqual(ScheduleWorkbook(month_board(rows), DECEMBER, NOW, "x").total.present, 3)


class DownloadTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        loaded = patch.object(board, "load_board", return_value=month_board([person("A", [WORKED, MISSED])]))
        self.load_board = loaded.start()
        self.addCleanup(loaded.stop)
        allowed = patch.object(data_guard.rate_limiter, "allow", return_value=True)
        allowed.start()
        self.addCleanup(allowed.stop)
        store = patch.object(export_guard, "default_store_path", return_value=Path(folder.name) / "uji.sqlite3")
        store.start()
        self.addCleanup(store.stop)
        app = Flask(__name__)
        app.secret_key = "test-only"
        export_guard.install(app)
        app.register_blueprint(copy.copy(data_guard.ajax))
        self.client = app.test_client()

    def download(self, headers=AJAX, **values):
        return self.client.post("/ajax/jadwal/unduh", data={"bulan": "2026-12", "tanggal_banding": 1, **values}, headers=headers)

    def test_file_uses_the_page_filters_and_is_written_to_the_audit_log(self):
        with self.assertLogs("audit", "INFO") as logs:
            response = self.download(sto="PLK", cari="Budi", cakupan="SEMUA")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Disposition"], 'attachment; filename="Jadwal-Teknisi-2026-12.xlsx"')
        self.assertIn("no-store", response.headers["Cache-Control"])
        month, selection, scope = self.load_board.call_args.args
        self.assertEqual((month, selection["sto"], selection["search"], scope), (DECEMBER, "PLK", "Budi", "SEMUA"))
        self.assertIn("aktif, PLK, sesuai saringan", read(response.data)["Jadwal"]["B3"].value)
        self.assertIn("bulan=2026-12", logs.output[0])
        self.assertNotIn("Budi", logs.output[0])

    def test_quota_stops_the_thirty_first_download(self):
        with patch.object(web, "build_workbook", return_value=b"isi"):
            self.assertEqual({self.download().status_code for _ in range(export_guard.EXPORTS_PER_HOUR)}, {200})
            self.assertEqual(self.download().status_code, 429)

    def test_invalid_requests_and_failures_give_no_file(self):
        self.assertEqual(self.download(bulan="2026-13").status_code, 400)
        self.assertEqual(self.download(cakupan="x").status_code, 400)
        self.assertEqual(self.download(headers={}).status_code, 400)
        self.assertEqual(self.client.get("/ajax/jadwal/unduh", headers=AJAX).status_code, 405)
        self.load_board.side_effect = RuntimeError("rahasia")
        with self.assertLogs(web.logger, "ERROR"):
            response = self.download()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("rahasia", response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
