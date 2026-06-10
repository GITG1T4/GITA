from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from psycopg import sql


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import postgres_store  # noqa: E402


def column_label(index: int) -> str:
    label = ""
    current = index
    while current:
        current, remainder = divmod(current - 1, 26)
        label = chr(65 + remainder) + label
    return label


def normalize_header(value: Any, index: int) -> str:
    return str(value or "").strip() or f"column_{column_label(index).lower()}"


def normalize_headers(raw_headers: list[Any]) -> list[str]:
    headers: list[str] = []
    seen: dict[str, int] = {}
    for index, value in enumerate(raw_headers, start=1):
        header = normalize_header(value, index)
        count = seen.get(header.lower(), 0) + 1
        seen[header.lower()] = count
        if count > 1:
            header = f"{header}_{count}"
        headers.append(header)
    return headers


def row_hash(raw_values: list[Any]) -> str:
    payload = json.dumps(raw_values, ensure_ascii=False, sort_keys=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_cache_values() -> list[list[str]]:
    if not bot.FORM_ABSEN_CACHE_FILE.exists():
        return []
    payload = json.loads(bot.FORM_ABSEN_CACHE_FILE.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        rows = payload.get("rows") or payload.get("values") or []
    else:
        rows = payload
    if not isinstance(rows, list):
        return []
    return [[str(cell or "") for cell in row] for row in rows if isinstance(row, list)]


def load_sheet_values(source: str, range_name: str) -> tuple[list[list[Any]], str]:
    if source == "cache":
        return load_cache_values(), "local_cache"

    try:
        if range_name:
            values = bot.sheet_call("get", range_name)
        else:
            values = bot.sheet_call("get_all_values")
        if values:
            if len(values) > 1:
                bot.save_form_absen_values_cache(values)
            return values, "google_sheet"
    except Exception as exc:
        if source == "live":
            raise
        print(f"FORM_ABSEN_LIVE_FAILED_USING_CACHE detail={str(exc)[:120]}")

    return load_cache_values(), "local_cache"


def record_from_row(headers: list[str], row: list[Any], row_number: int) -> dict[str, str]:
    padded = list(row) + [""] * max(0, len(headers) - len(row))
    record = {header: str(padded[index] or "").strip() for index, header in enumerate(headers)}
    record["_source_sheet_name"] = bot.WORKSHEET_NAME
    record["_source_row_number"] = str(row_number)
    return record


def first_value(record: dict[str, Any], *aliases: str) -> str:
    lowered = {str(key).strip().lower(): value for key, value in record.items()}
    for alias in aliases:
        value = lowered.get(alias.lower())
        if value not in (None, ""):
            return str(value).strip()
    return ""


def parse_timestamp_text(value: str) -> datetime | None:
    parsed = bot.parse_sheet_timestamp(value)
    if parsed is not None:
        return parsed
    for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(str(value or "").strip(), fmt)
        except ValueError:
            continue
    return None


def derive_status_waktu(timestamp_text: str, status_absen: str) -> str:
    normalized_status = str(status_absen or "").upper()
    if "TELAT" in normalized_status or "TERLAMBAT" in normalized_status:
        return "TERLAMBAT (>07:00)"
    parsed = parse_timestamp_text(timestamp_text)
    if parsed and bot.is_late_submission(parsed):
        return "TERLAMBAT (>07:00)"
    if parsed:
        return "TEPAT WAKTU"
    return ""


def to_form_data(record: dict[str, Any]) -> dict[str, Any]:
    timestamp_text = first_value(record, "Timestamp", "waktu input", "input_time", "input timestamp")
    status_absen = first_value(record, "STATUS ABSEN", "status_absen")
    return {
        "waktu_input": timestamp_text,
        "tanggal_absen": first_value(record, "TANGGAL ABSEN", "tanggal_absen", "tanggal"),
        "nama_teknisi": first_value(record, "NAMA TEKNISI", "nama_teknisi", "full_name", "nama"),
        "keterangan": first_value(record, "KETERANGAN", "keterangan"),
        "evident_file_name": first_value(record, "EVIDENT LENSA", "evident_lensa", "evident", "evident file name"),
        "evident_path": first_value(record, "EVIDENT LENSA", "evident_lensa", "evident", "evident path"),
        "stream": first_value(record, "STREAM", "stream"),
        "nik": first_value(record, "NIK", "nik"),
        "real_job": first_value(record, "JOB ID REAL", "job_id_real", "real job"),
        "job_id_real": first_value(record, "JOB ID REAL", "job_id_real", "real job"),
        "sto": first_value(record, "STO", "sto"),
        "status_absen": status_absen,
        "status_waktu": derive_status_waktu(timestamp_text, status_absen),
        "freetext": first_value(record, "FREETEXT", "free text", "catatan"),
        "telegram_user": first_value(record, "TELEGRAM USER", "telegram_user", "username"),
        "telegram_id": first_value(record, "CHAT ID", "chat_id", "telegram chat id", "telegram_id"),
        "jumlah_telat": first_value(record, "TOTAL TELAT", "jumlah_telat") or "0",
    }


def insert_raw_rows(
    schema_name: str,
    batch_id: int,
    values: list[list[Any]],
    records: list[dict[str, Any]],
) -> None:
    records_by_row = {
        int(record["_source_row_number"]): record
        for record in records
        if str(record.get("_source_row_number", "")).isdigit()
    }
    with postgres_store.get_connection() as conn:
        with conn.cursor() as cur:
            for row_number, raw_row in enumerate(values[1:], start=2):
                record = records_by_row.get(row_number)
                if record is None:
                    continue
                normalized_values = [str(cell or "") for cell in raw_row]
                cur.execute(
                    sql.SQL(
                        """
                        insert into {}.sheet_raw_rows (
                            batch_id, source_sheet_name, source_row_number,
                            raw_values, raw_object, row_hash
                        )
                        values (%s, %s, %s, %s::jsonb, %s::jsonb, %s)
                        on conflict (source_sheet_name, source_row_number)
                        do update set
                            batch_id = excluded.batch_id,
                            raw_values = excluded.raw_values,
                            raw_object = excluded.raw_object,
                            row_hash = excluded.row_hash,
                            imported_at = now()
                        """
                    ).format(sql.Identifier(schema_name)),
                    (
                        batch_id,
                        bot.WORKSHEET_NAME,
                        row_number,
                        json.dumps(normalized_values, ensure_ascii=False),
                        json.dumps(record, ensure_ascii=False),
                        row_hash(normalized_values),
                    ),
                )


def create_import_batch(schema_name: str, source: str, row_count: int, headers: list[str]) -> int:
    with postgres_store.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.sheet_import_batches (
                        source_sheet_name, status, row_count, raw
                    )
                    values (%s, 'running', %s, %s::jsonb)
                    returning id
                    """
                ).format(sql.Identifier(schema_name)),
                (
                    bot.WORKSHEET_NAME,
                    row_count,
                    json.dumps({"source": source, "headers": headers}, ensure_ascii=False),
                ),
            )
            return int(cur.fetchone()[0])


def finish_import_batch(schema_name: str, batch_id: int, status: str, row_count: int, error: str = "") -> None:
    with postgres_store.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    update {}.sheet_import_batches
                    set status = %s, row_count = %s, finished_at = now(), error_message = nullif(%s, '')
                    where id = %s
                    """
                ).format(sql.Identifier(schema_name)),
                (status, row_count, error[:500], batch_id),
            )


def sync_values(values: list[list[Any]], source: str, dry_run: bool = False) -> dict[str, int | str]:
    if not values:
        return {"source": source, "rows": 0, "processed": 0, "skipped": 0, "errors": 0}

    headers = normalize_headers(values[0])
    records = [
        record_from_row(headers, row, row_number)
        for row_number, row in enumerate(values[1:], start=2)
        if any(str(cell or "").strip() for cell in row)
    ]
    schema_name = os.getenv("DB_SCHEMA", "bot_sa") or "bot_sa"
    batch_id = 0
    if not dry_run:
        batch_id = create_import_batch(schema_name, source, len(records), headers)

    counts = {"source": source, "rows": len(records), "processed": 0, "skipped": 0, "errors": 0}
    try:
        for record in records:
            form_data = to_form_data(record)
            if not form_data.get("nama_teknisi") or not form_data.get("tanggal_absen"):
                counts["skipped"] += 1
                continue
            if dry_run:
                counts["processed"] += 1
                continue
            try:
                postgres_store.insert_attendance(
                    form_data,
                    source_sheet_row=int(record["_source_row_number"]),
                    raw_row=record,
                )
                counts["processed"] += 1
            except Exception as exc:
                counts["errors"] += 1
                print(
                    "FORM_ABSEN_ROW_ERROR "
                    f"row={record.get('_source_row_number')} name={form_data.get('nama_teknisi', '')[:80]} "
                    f"detail={str(exc)[:160]}"
                )

        if not dry_run:
            insert_raw_rows(schema_name, batch_id, values, records)
            finish_import_batch(schema_name, batch_id, "success" if counts["errors"] == 0 else "partial", counts["processed"])
    except Exception as exc:
        if batch_id:
            finish_import_batch(schema_name, batch_id, "error", counts["processed"], str(exc))
        raise
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync FORM ABSEN history to Supabase attendance.")
    parser.add_argument("--source", choices=["auto", "live", "cache"], default="auto")
    parser.add_argument("--range", default=os.getenv("FORM_ABSEN_SYNC_RANGE", ""))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    values, source = load_sheet_values(args.source, args.range)
    counts = sync_values(values, source, dry_run=args.dry_run)

    with postgres_store.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("select count(*), min(attendance_date), max(attendance_date) from bot_sa.attendance")
            total, min_date, max_date = cur.fetchone()

    print(
        "FORM_ABSEN_SYNCED "
        f"source={counts['source']} rows={counts['rows']} processed={counts['processed']} "
        f"skipped={counts['skipped']} errors={counts['errors']} dry_run={args.dry_run} "
        f"attendance_total={total} min_date={min_date} max_date={max_date}"
    )
    return 0 if counts["errors"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
