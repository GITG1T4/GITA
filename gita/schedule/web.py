from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime

from flask import Response, current_app, g, jsonify, request, session

import attendance_control as attendance
from gita.schedule import board
from gita.schedule.publishing import STATUS_NAMES, ScheduleChange, ScheduleConflict, publish_schedule
from gita.schedule.workbook import build_workbook
from gita.web.data_guard import InvalidTableRequest, ajax, bounded_int, read_date, read_filter

logger = logging.getLogger(__name__)
MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
MAX_CHANGES = 5000
STATUS_FILTERS = frozenset({"ALL", "EMPTY", "M", "L", "I", "S", "C", "A"})
COMPARISON_FILTERS = frozenset({"ALL", "MATCH", "MISMATCH", "UNVERIFIED", "UNSCHEDULED", "FUTURE"})
ACTIVITY_FILTERS = frozenset({"ALL", "PRESENT", "ABSENT", "PENDING", "NOT_REQUIRED"})
READ_FAILED = "Data jadwal belum dapat dibaca. Angka tidak ditampilkan sebagai nol. Coba lagi sebentar."
EXCEL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPORT_FAILED = "Excel belum dapat dibuat. Coba lagi sebentar."
SAVE_FAILED = "Jadwal gagal disimpan. Tidak ada perubahan sebagian yang tersimpan; draf masih ada di halaman ini."


def read_month() -> date:
    value = read_filter("bulan")
    if not MONTH.fullmatch(value):
        raise InvalidTableRequest("bulan")
    return date.fromisoformat(value + "-01")


def read_selection() -> dict:
    return {
        "sa": read_filter("sa") or "ALL",
        "job": read_filter("real_job") or "ALL",
        "sto": read_filter("sto") or "ALL",
        "search": read_filter("cari"),
        "schedule_status": read_filter("status", STATUS_FILTERS) or "ALL",
        "comparison": read_filter("banding", COMPARISON_FILTERS) or "ALL",
        "activity": read_filter("kegiatan", ACTIVITY_FILTERS) or "ALL",
        "compare_day": bounded_int("tanggal_banding", 1, 31),
    }


def parse_date(value) -> date | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise InvalidTableRequest("perubahan")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise InvalidTableRequest("perubahan") from error


def read_changes() -> list[ScheduleChange]:
    try:
        rows = json.loads(request.form.get("perubahan", ""))
    except ValueError as error:
        raise InvalidTableRequest("perubahan") from error
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CHANGES:
        raise InvalidTableRequest("perubahan")
    changes = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 5:
            raise InvalidTableRequest("perubahan")
        ident, target, status, expected, replacement = row
        target, replacement = parse_date(target), parse_date(replacement)
        if type(ident) is not int or ident < 1 or target is None or not all(isinstance(value, str) and value in STATUS_NAMES for value in (status, expected)):
            raise InvalidTableRequest("perubahan")
        changes.append(ScheduleChange(ident, target, status, expected, replacement))
    return changes


@ajax.route("/jadwal/bulan", methods=["POST"])
def schedule_month():
    month, selection, page = read_month(), read_selection(), bounded_int("halaman", 1, 1000)
    scope = read_filter("cakupan", board.SCOPES) or "TERJADWAL"
    try:
        loaded = board.load_board(month, selection, scope)
        changes = board.recent_changes(month)
    except Exception:
        logger.exception("Jadwal bulanan gagal dibaca")
        return jsonify(ok=False, error=READ_FAILED), 503
    return jsonify(ok=True, riwayat=changes, **board.compact_board(loaded, page, datetime.now(attendance.TZ).date()))


def describe_selection(selection: dict, scope: str) -> str:
    places = [value for value in (selection["sa"], selection["sto"], selection["job"]) if value != "ALL"]
    filtered = selection["search"] or any(selection[name] != "ALL" for name in ("schedule_status", "comparison", "activity"))
    return ", ".join(["yang dijadwalkan" if scope == "TERJADWAL" else "aktif", *(places or ["semua SA dan STO"]), *(["sesuai saringan"] if filtered else [])])


@ajax.route("/jadwal/unduh", methods=["POST"])
def schedule_workbook():
    month, selection = read_month(), read_selection()
    scope = read_filter("cakupan", board.SCOPES) or "TERJADWAL"
    description = describe_selection(selection, scope)
    g.export_filter = f"bulan={month:%Y-%m} {description}"
    try:
        content = build_workbook(board.load_board(month, selection, scope), month, datetime.now(attendance.TZ), description)
    except Exception:
        logger.exception("Excel jadwal gagal dibuat")
        return jsonify(ok=False, error=EXPORT_FAILED), 503
    return Response(content, mimetype=EXCEL, headers={"Content-Disposition": f'attachment; filename="Jadwal-Teknisi-{month:%Y-%m}.xlsx"'})


@ajax.route("/jadwal/hari", methods=["POST"])
def schedule_day():
    value, selection, page = read_date("tanggal"), read_selection(), bounded_int("halaman", 1, 1000)
    target = attendance.day(value) if value else None
    if target is None:
        raise InvalidTableRequest("tanggal")
    technician_id = bounded_int("teknisi", 1, 2_000_000_000) if request.form.get("teknisi") else 0
    scope = read_filter("cakupan", board.SCOPES) or "TERJADWAL"
    try:
        loaded = board.load_board(target.replace(day=1), selection, scope)
    except Exception:
        logger.exception("Rincian jadwal harian gagal dibaca")
        return jsonify(ok=False, error=READ_FAILED), 503
    return jsonify(ok=True, kegiatan=attendance.activity_name(target), baris=board.day_details(loaded, target, page, technician_id))


@ajax.route("/jadwal/terbit", methods=["POST"])
def schedule_publish():
    changes = read_changes()
    actor = str(session.get("web_username") or "WEB")
    try:
        result = publish_schedule(changes, request.form.get("alasan", ""), actor, current_app.extensions["schedule_owner_chat"]())
    except ScheduleConflict as conflict:
        return jsonify(ok=False, error=str(conflict), bentrok=[[ident, target.isoformat()] for ident, target in conflict.cells]), 409
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 400
    except Exception:
        logger.exception("Jadwal gagal diterbitkan")
        return jsonify(ok=False, error=SAVE_FAILED), 500
    return jsonify(ok=True, **result)
