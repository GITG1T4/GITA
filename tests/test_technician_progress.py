import hashlib
import json
import re
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from gita.shared.timezone import LOCAL_TIMEZONE
from gita.technician_progress import dashboard_sheet, importer, model, request_sheet, store
from gita.web import data_guard

TODAY = date(2026, 12, 29)
NOW = datetime(2026, 12, 29, 12, 30, tzinfo=LOCAL_TIMEZONE)
ODP_A, ODP_B = "ODP-PLK-FAA/01", "ODP-PLK-FAA/02"
ORDERS = [
    ["100", "PLK", "assign", "IN1", "11", "Teknisi Satu", "2026-12-29 08:00:00", ""],
    ["101", "PLK", "open", "IN2", "", "", "2026-12-20 08:00:00", ""],
    ["102", "PLK", "open", "IN3", "", "", "2026-12-20 08:00:00", ""],
    ["103", "PLK", "open", "", "", "", "2026-12-20 08:00:00", ""],
    ["104", "PLK", "close", "IN5", "11", "Teknisi Satu", "2026-12-29 09:00:00", "TECHNICIAN"],
    ["105", "MTW", "complete", "IN6", "12", "Teknisi Dua", "2026-12-28 09:00:00", "ACS"],
    ["106", "MTW", "complete", "IN7", "", "", "2026-11-01 09:00:00", "ACS"],
]
HEADER = ["STO", "Incident", "External Ticket ID", "Flag HVC", "Nomor Internet", "HP", "nama pelanggan", "ODP", "DATEK", "SN LAMA", "SN BARU", "Status ONT", "TEKNISI"]


def sheet_row(internet, status, odp=ODP_A):
    return ["PLK", "", "", "HVC_GOLD", internet, "rahasia", "rahasia", odp + " catatan", "", "", "", status, ""]


ROWS = [sheet_row("100", "Request Mati"), sheet_row("101", "REQ mati"), sheet_row("102", "Request Mati"), sheet_row("103", "request  mati", ODP_B),
        sheet_row("104", "Request Mati"), sheet_row("105", "LOS"), sheet_row("999", "Request Mati")]


def payload(orders=ORDERS):
    return {"skema": "progres-teknisi-v1", "waktu": NOW.isoformat(), "jumlah": len(orders), "order": orders}


class RequestSheet:
    def __init__(self):
        self.grid = [["Eskalasi"], list(HEADER), *[list(row) for row in ROWS]]
        self.reads, self.writes = [], []

    def row_values(self, row):
        return self.grid[row - 1]

    def cell(self, name):
        letters, row = re.fullmatch(r"([A-Z]+)(\d+)", name).groups()
        return int(row) - 1, ord(letters) - 65

    def batch_get(self, ranges, major_dimension="ROWS"):
        self.reads += ranges
        blocks = []
        for name in ranges:
            if ":" in name:
                row, column = self.cell(name.split(":")[0])
                blocks.append([[line[column] for line in self.grid[row:]]])
            else:
                row, column = self.cell(name)
                blocks.append([[self.grid[row][column]]])
        return blocks

    def batch_update(self, data, value_input_option):
        self.writes += data
        for item in data:
            row, column = self.cell(item["range"])
            self.grid[row][column] = item["values"][0][0]


class Tab:
    def __init__(self, title, number):
        self.title, self.id, self.value = title, number, "Teknisi Satu (11)"

    def acell(self, _):
        return self


class Client:
    def __init__(self):
        self.requests, self.tabs, self.sent = RequestSheet(), [Tab("DASHBOARD", 990001)], []

    def open_by_key(self, key):
        self.key = key
        return self

    def get_worksheet_by_id(self, number):
        assert (self.key, number) == ("sheet-uji", 0)
        return self.requests

    def worksheets(self):
        return self.tabs

    def batch_update(self, body):
        assert self.key == dashboard_sheet.WORKBOOK
        self.sent.append(body["requests"])
        self.tabs += [Tab(item["addSheet"]["properties"]["title"], item["addSheet"]["properties"]["sheetId"]) for item in body["requests"] if "addSheet" in item]


def requests():
    sheet = RequestSheet()
    return request_sheet.read_requests(sheet, request_sheet.locate_columns(sheet))


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.orders = model.read_orders(payload())
        self.result = model.build(self.orders, requests(), TODAY)

    def test_every_request_lands_in_one_group(self):
        groups = self.result["request_mati"]
        self.assertEqual((groups["total"], groups["dibawa"], groups["siap"], groups["tanpa_tiket"], groups["selesai"], groups["tidak_ditemukan"]), (6, 1, 2, 1, 1, 1))

    def test_same_odp_is_flagged_with_the_holder_there(self):
        group = self.result["rekomendasi"][0]["odp"][0]
        self.assertEqual((group["odp"], group["jumlah"], group["saran"]["nama"], group["saran"]["lokasi"]), (ODP_A, 2, "Teknisi Satu", "ODP"))
        self.assertEqual(self.result["odp_sama"], {"order": 2, "titik": 1})

    def test_trend_ignores_days_outside_the_window(self):
        self.assertEqual(self.result["ringkas"]["closed_periode"], 2)
        self.assertEqual(self.result["tren"][-1], {"tanggal": "2026-12-29", "teknisi": 1, "lain": 0})
        self.assertEqual(self.result["tren"][-2]["lain"], 1)

    def test_sto_filter_applies_everywhere(self):
        result = model.build(self.orders, requests(), TODAY, sto="MTW")
        self.assertEqual((result["request_mati"]["total"], result["ringkas"]["dibawa"], result["ringkas"]["closed_periode"]), (0, 0, 1))

    def test_area_filter_splits_the_total(self):
        parts = [model.build(self.orders, requests(), TODAY, area=area) for area in model.SERVICE_AREAS]
        for group, key in (("ringkas", "dibawa"), ("ringkas", "closed_periode"), ("request_mati", "siap")):
            self.assertEqual(sum(part[group][key] for part in parts), self.result[group][key])
        self.assertEqual(parts[1]["sto"], ["MTW"])

    def test_payload_is_validated(self):
        broken = [{**payload(), "jumlah": 1}, {**payload(), "skema": "lain"}, payload(ORDERS + [ORDERS[0]]), payload([["1", "PLK", "rusak", "", "", "", "", ""]]), []]
        for item in broken:
            with self.assertRaises(ValueError):
                model.read_orders(item)


class RequestSheetTests(unittest.TestCase):
    def setUp(self):
        self.sheet = RequestSheet()
        self.letters = request_sheet.locate_columns(self.sheet)
        self.targets = model.requests_to_close(request_sheet.read_requests(self.sheet, self.letters), model.read_orders(payload()))

    def test_only_the_closed_request_is_changed(self):
        before = [list(row) for row in self.sheet.grid]
        self.assertEqual(request_sheet.mark_done(self.sheet, self.letters, self.targets), 1)
        self.assertEqual(self.sheet.writes, [{"range": "L7", "values": [["Done Replace"]]}])
        before[6][11] = "Done Replace"
        self.assertEqual(self.sheet.grid, before)

    def test_customer_columns_are_never_read(self):
        self.assertFalse([name for name in self.sheet.reads if name[0] in "FG"])

    def test_moved_row_stops_the_write(self):
        self.sheet.grid.insert(2, sheet_row("555", "LOS"))
        with self.assertRaises(request_sheet.SheetRejected):
            request_sheet.mark_done(self.sheet, self.letters, self.targets)
        self.assertEqual(self.sheet.writes, [])

    def test_mass_change_and_changed_header_stop(self):
        with self.assertRaises(request_sheet.SheetRejected):
            request_sheet.mark_done(self.sheet, self.letters, self.targets * 51)
        self.sheet.grid[1][11] = "Lain"
        with self.assertRaises(request_sheet.SheetRejected):
            request_sheet.locate_columns(self.sheet)


class StoredCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        change = patch.object(store, "FOLDER", Path(folder.name))
        change.start()
        self.addCleanup(change.stop)


class ImporterTests(StoredCase):
    def setUp(self):
        super().setUp()
        setting = patch.dict("os.environ", {request_sheet.WORKBOOK_SETTING: "sheet-uji"})
        setting.start()
        self.addCleanup(setting.stop)

    def test_missing_sheet_setting_is_named(self):
        with patch.dict("os.environ", {request_sheet.WORKBOOK_SETTING: ""}), self.assertLogs(importer.logger, "ERROR"):
            self.assertEqual(self.send(Client())["gagal"], [["request_mati", "ID_SHEET_REQUEST_BELUM_DIISI"]])

    def send(self, client, write=True, change=True):
        raw = json.dumps(payload()).encode()
        return importer.process(raw, hashlib.sha256(raw).hexdigest(), write, change, lambda: client, NOW)

    def test_trial_touches_nothing(self):
        client = Client()
        self.assertEqual(self.send(client, write=False)["tersimpan"], 0)
        self.assertEqual((client.sent, client.requests.reads, list(store.FOLDER.iterdir())), ([], [], []))

    def test_status_switch_off_reports_without_writing(self):
        client = Client()
        result = self.send(client, change=False)
        self.assertEqual((result["selesai"], result["status_diubah"], client.requests.writes), (1, 0, []))

    def test_second_send_reuses_tabs_and_changes_nothing_more(self):
        client = Client()
        first, second = self.send(client), self.send(client)
        self.assertEqual((first["status_diubah"], first["tab_baru"], first["gagal"]), (1, True, []))
        self.assertEqual((second["status_diubah"], second["tab_baru"], second["gagal"]), (0, False, []))
        self.assertEqual([list(item) for item in client.sent[1]], [["updateCells"], ["updateCells"]])
        self.assertNotIn(990001, [item["addSheet"]["properties"]["sheetId"] for item in client.sent[0] if "addSheet" in item])

    def test_sheet_failure_keeps_the_web_data(self):
        def refuse():
            raise PermissionError
        raw = json.dumps(payload()).encode()
        with self.assertLogs(importer.logger, "ERROR"):
            result = importer.process(raw, hashlib.sha256(raw).hexdigest(), True, True, refuse, NOW)
        self.assertEqual([name for name, _ in result["gagal"]], ["request_mati", "tab_dashboard"])
        self.assertEqual(len(store.load_snapshot().orders), len(ORDERS))

    def test_damaged_file_is_refused(self):
        with self.assertRaises(ValueError):
            importer.process(b"{}", "0" * 64, True, True, Client, NOW)


class WebTests(StoredCase):
    def setUp(self):
        super().setUp()
        from gita.technician_progress import web

        blueprint = data_guard.Blueprint("progress_probe", __name__, url_prefix="/ajax")
        blueprint.add_url_rule("/ringkas", view_func=web.technician_progress_summary, methods=["POST"])
        blueprint.add_url_rule("/dibawa", view_func=web.technician_progress_carried, methods=["POST"])
        blueprint.register_error_handler(data_guard.InvalidTableRequest, data_guard.reject_invalid_table_request)
        app = Flask(__name__)
        app.register_blueprint(blueprint)
        self.client = app.test_client()

    def test_summary_and_carried(self):
        self.assertEqual(self.client.post("/ajax/ringkas", data={"hari": "14"}).status_code, 503)
        store.save_orders(payload())
        store.save_requests(requests(), NOW.isoformat())
        answer = self.client.post("/ajax/ringkas", data={"hari": "14"}).get_json()
        self.assertEqual(answer["request_mati"]["siap"], 2)
        carried = self.client.post("/ajax/dibawa", data={"nik": "11"}).get_json()
        self.assertEqual((carried["total"], carried["baris"][0]["request_mati"], carried["baris"][0]["odp"]), (1, True, ODP_A))
        self.assertNotIn("rahasia", json.dumps([answer, carried]))

    def test_bad_filters_are_refused(self):
        for path, form in (("ringkas", {"hari": "9999"}), ("ringkas", {"hari": "8"}), ("ringkas", {"hari": "14", "sa": "SA LAIN"}), ("dibawa", {"nik": "1' OR 1"}), ("dibawa", {})):
            self.assertIn(self.client.post("/ajax/" + path, data=form).status_code, (400, 422))


if __name__ == "__main__":
    unittest.main()
