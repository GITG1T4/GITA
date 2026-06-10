from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import postgres_store  # noqa: E402
from psycopg import sql  # noqa: E402


STATUS_MAP = {
    "H": "HADIR",
    "M": "HADIR",
    "L": "LIBUR",
    "C": "CUTI",
    "S": "SAKIT",
    "I": "IZIN",
    "A": "TIDAK ABSEN/MANGKIR",
}


def cell(row: list[Any], index: int) -> str:
    if index < 0 or index >= len(row):
        return ""
    return str(row[index] or "").strip()


def parse_sheet_date(value: str) -> datetime | None:
    value = str(value or "").strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=bot.LOCAL_TIMEZONE)
        except ValueError:
            continue
    return None


def build_entries(values: list[list[str]], worksheet_title: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    header = values[3]
    start_date = parse_sheet_date(cell(values[4], 0))
    end_date = parse_sheet_date(cell(values[4], 2))
    if start_date is None:
        raise ValueError("start date not found")

    year = start_date.year
    month = start_date.month
    month_label = f"{bot.SURAT_TUGAS_MONTH_NAMES[month]} {year}"
    day_columns: list[tuple[int, int]] = []
    for index, raw_day in enumerate(header):
        text = str(raw_day or "").strip()
        if not text.isdigit():
            continue
        day = int(text)
        if 1 <= day <= 31:
            day_columns.append((index, day))

    result = {
        "ok": True,
        "sheet": worksheet_title,
        "month": month_label,
        "start": start_date.strftime("%Y-%m-%d"),
        "end": end_date.strftime("%Y-%m-%d") if end_date else "",
        "technician_rows": 0,
        "read": 0,
        "upserted": 0,
        "skipped": 0,
        "failed": 0,
        "status_codes": {},
    }
    entries: list[dict[str, Any]] = []

    for row_number, row in enumerate(values[4:], start=5):
        nik = cell(row, 4)
        full_name = cell(row, 5)
        group_name = cell(row, 6)
        if not full_name or not group_name:
            result["skipped"] += 1
            continue
        result["technician_rows"] += 1

        for column_index, day in day_columns:
            raw_status = cell(row, column_index).upper()
            if not raw_status:
                continue
            status = STATUS_MAP.get(raw_status, raw_status)
            result["status_codes"][raw_status] = result["status_codes"].get(raw_status, 0) + 1
            try:
                schedule_date = datetime(year, month, day, tzinfo=bot.LOCAL_TIMEZONE)
            except ValueError:
                result["skipped"] += 1
                continue
            raw_payload = {
                "TIMESTAMP INPUT": "",
                "BULAN": month_label,
                "TANGGAL": schedule_date.strftime("%d/%m/%Y"),
                "GROUP": group_name,
                "NAMA TEKNISI": full_name,
                "NIK": nik,
                "STATUS": status,
                "CATATAN": f"Import legacy JADWAL, kode asli {raw_status}",
                "INPUT BY": "legacy_jadwal_import",
                "INPUT CHAT ID": "",
                "source_sheet": worksheet_title,
                "source_row": str(row_number),
                "source_column": str(column_index + 1),
                "raw_status_code": raw_status,
            }
            entries.append(
                {
                    "entry_key": f"legacy-jadwal|{schedule_date.strftime('%Y-%m-%d')}|{group_name.upper()}|{postgres_store.normalize_nik(nik) or postgres_store.normalize_name(full_name)}",
                    "input_timestamp": None,
                    "month_label": month_label,
                    "schedule_date": schedule_date.date(),
                    "group_name": group_name.upper(),
                    "full_name": full_name,
                    "normalized_name": postgres_store.normalize_name(full_name),
                    "nik": nik,
                    "status": status,
                    "note": f"Import legacy JADWAL, kode asli {raw_status}",
                    "input_by": "legacy_jadwal_import",
                    "input_chat_id": "",
                    "raw_payload": json.dumps(raw_payload, ensure_ascii=False),
                }
            )
            result["read"] += 1
    return entries, result


def bulk_upsert_entries(entries: list[dict[str, Any]]) -> int:
    if not entries:
        return 0
    schema = postgres_store._schema_name()
    query = sql.SQL(
        """
        insert into {}.jadwal_kehadiran_entries (
            entry_key, input_timestamp, month_label, schedule_date,
            group_name, full_name, normalized_name, nik, status, note,
            input_by, input_chat_id, raw_payload
        )
        values (
            %(entry_key)s, %(input_timestamp)s, %(month_label)s, %(schedule_date)s,
            %(group_name)s, %(full_name)s, %(normalized_name)s, %(nik)s, %(status)s, %(note)s,
            %(input_by)s, %(input_chat_id)s, %(raw_payload)s::jsonb
        )
        on conflict (entry_key) where entry_key is not null and btrim(entry_key) <> ''
        do update set
            input_timestamp = coalesce(excluded.input_timestamp, jadwal_kehadiran_entries.input_timestamp),
            month_label = coalesce(excluded.month_label, jadwal_kehadiran_entries.month_label),
            schedule_date = excluded.schedule_date,
            group_name = excluded.group_name,
            full_name = coalesce(excluded.full_name, jadwal_kehadiran_entries.full_name),
            normalized_name = coalesce(excluded.normalized_name, jadwal_kehadiran_entries.normalized_name),
            nik = coalesce(excluded.nik, jadwal_kehadiran_entries.nik),
            status = excluded.status,
            note = coalesce(excluded.note, jadwal_kehadiran_entries.note),
            input_by = coalesce(excluded.input_by, jadwal_kehadiran_entries.input_by),
            input_chat_id = coalesce(excluded.input_chat_id, jadwal_kehadiran_entries.input_chat_id),
            raw_payload = jadwal_kehadiran_entries.raw_payload || excluded.raw_payload,
            updated_at = now()
        """
    ).format(sql.Identifier(schema))
    with postgres_store._connect() as conn:
        with conn.cursor() as cur:
            cur.execute("set transaction read write")
            for entry in entries:
                cur.execute(query, entry)
    return len(entries)


def main() -> int:
    if not postgres_store.is_write_enabled():
        print("IMPORT_LEGACY_JADWAL " + json.dumps({"ok": False, "error": "DB write disabled"}, ensure_ascii=False))
        return 1

    worksheet = bot.get_google_spreadsheet().worksheet("JADWAL")
    values = worksheet.get_all_values()
    if len(values) < 5:
        print("IMPORT_LEGACY_JADWAL " + json.dumps({"ok": False, "error": "JADWAL sheet too short"}, ensure_ascii=False))
        return 1

    try:
        entries, result = build_entries(values, worksheet.title)
        result["upserted"] = bulk_upsert_entries(entries)
    except Exception as exc:
        print("IMPORT_LEGACY_JADWAL " + json.dumps({"ok": False, "error": type(exc).__name__}, ensure_ascii=False))
        return 1

    print("IMPORT_LEGACY_JADWAL " + json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
