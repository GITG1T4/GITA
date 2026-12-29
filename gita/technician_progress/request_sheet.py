from __future__ import annotations

import os
from typing import Any

from gita.technician_progress.model import DONE_LABEL, Request, is_request

WORKBOOK_SETTING = "ONT_REQUEST_SPREADSHEET_ID"
WORKSHEET_GID = 0
HEADER_ROW = 2
COLUMNS = {"sto": "STO", "tier": "Flag HVC", "internet": "Nomor Internet", "odp": "ODP", "status": "Status ONT", "technician": "TEKNISI"}
MAX_STATUS_CHANGES = 50


class SheetRejected(RuntimeError):
    pass


def column_letter(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def open_sheet(client: Any) -> Any:
    workbook = os.getenv(WORKBOOK_SETTING, "").strip()
    if not workbook:
        raise SheetRejected("ID_SHEET_REQUEST_BELUM_DIISI")
    return client.open_by_key(workbook).get_worksheet_by_id(WORKSHEET_GID)


def locate_columns(sheet: Any) -> dict[str, str]:
    header = [" ".join(str(value).lower().split()) for value in sheet.row_values(HEADER_ROW)]
    letters = {}
    for field, label in COLUMNS.items():
        if header.count(label.lower()) != 1:
            raise SheetRejected("KOLOM_SHEET_BERUBAH")
        letters[field] = column_letter(header.index(label.lower()))
    return letters


def read_requests(sheet: Any, letters: dict[str, str]) -> list[Request]:
    fields = list(COLUMNS)
    ranges = [f"{letters[field]}{HEADER_ROW + 1}:{letters[field]}" for field in fields]
    columns = dict(zip(fields, sheet.batch_get(ranges, major_dimension="COLUMNS")))
    cells = {field: [str(value).strip() for value in (block[0] if block else [])] for field, block in columns.items()}
    at = lambda field, index: cells[field][index] if index < len(cells[field]) else ""
    requests, seen = [], set()
    for index in range(len(cells["internet"])):
        internet = at("internet", index).lstrip("'")
        if not internet:
            continue
        if not internet.isdigit() or internet in seen:
            raise SheetRejected("NOMOR_INTERNET_SHEET_TIDAK_VALID")
        seen.add(internet)
        requests.append(Request(HEADER_ROW + 1 + index, internet, at("sto", index), at("odp", index), at("status", index), at("tier", index), at("technician", index)))
    return requests


def mark_done(sheet: Any, letters: dict[str, str], targets: list[Request]) -> int:
    if not targets:
        return 0
    if len(targets) > MAX_STATUS_CHANGES:
        raise SheetRejected("PERUBAHAN_STATUS_TERLALU_BANYAK")
    pairs = [f"{letters[field]}{item.row}" for item in targets for field in ("internet", "status")]
    current = [str(block[0][0]).strip() if block and block[0] else "" for block in sheet.batch_get(pairs)]
    for item, internet, status in zip(targets, current[::2], current[1::2]):
        if internet.lstrip("'") != item.internet or not is_request(status):
            raise SheetRejected("SHEET_BERUBAH_SAAT_DIPROSES")
    cells = [f"{letters['status']}{item.row}" for item in targets]
    sheet.batch_update([{"range": cell, "values": [[DONE_LABEL]]} for cell in cells], value_input_option="RAW")
    written = [str(block[0][0]).strip() if block and block[0] else "" for block in sheet.batch_get(cells)]
    if written != [DONE_LABEL] * len(cells):
        raise SheetRejected("STATUS_BELUM_TERTULIS_LENGKAP")
    return len(cells)
