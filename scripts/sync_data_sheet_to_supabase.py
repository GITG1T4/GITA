from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
from migrate_cache_to_supabase import load_env_value, upsert_technician  # noqa: E402


def column_label(index: int) -> str:
    label = ""
    current = index
    while current:
        current, remainder = divmod(current - 1, 26)
        label = chr(65 + remainder) + label
    return label


def normalize_headers(raw_headers: list[Any]) -> list[str]:
    headers: list[str] = []
    seen: dict[str, int] = {}
    for index, value in enumerate(raw_headers, start=1):
        header = str(value or "").strip() or f"column_{column_label(index).lower()}"
        count = seen.get(header.lower(), 0) + 1
        seen[header.lower()] = count
        if count > 1:
            header = f"{header}_{count}"
        headers.append(header)
    return headers


def rows_to_records(values: list[list[Any]]) -> list[dict[str, Any]]:
    if not values:
        return []

    headers = normalize_headers(values[0])
    records: list[dict[str, Any]] = []
    for row_number, raw_row in enumerate(values[1:], start=2):
        if not any(str(cell or "").strip() for cell in raw_row):
            continue
        padded = list(raw_row) + [""] * max(0, len(headers) - len(raw_row))
        record = {header: str(padded[index] or "").strip() for index, header in enumerate(headers)}
        record["_source_sheet_name"] = bot.DATA_WORKSHEET_NAME
        record["_source_row_number"] = row_number
        record["_source_columns"] = headers
        records.append(record)
    return records


def save_cache(records: list[dict[str, Any]]) -> None:
    bot.DATA_MASTER_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": datetime.now(bot.LOCAL_TIMEZONE).isoformat(),
        "records": records,
    }
    bot.DATA_MASTER_CACHE_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def row_hash(raw_values: list[Any]) -> str:
    payload = json.dumps(raw_values, ensure_ascii=False, sort_keys=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def insert_raw_rows(
    cur: psycopg.Cursor,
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
                bot.DATA_WORKSHEET_NAME,
                row_number,
                json.dumps(normalized_values, ensure_ascii=False),
                json.dumps(record, ensure_ascii=False),
                row_hash(normalized_values),
            ),
        )


def main() -> int:
    database_url = load_env_value("DATABASE_URL")
    schema_name = load_env_value("DB_SCHEMA") or "bot_sa"
    data_range = os.getenv("DATA_SYNC_RANGE") or load_env_value("DATA_SYNC_RANGE") or "A1:AE300"
    if not database_url:
        print("DATABASE_URL belum diisi.")
        return 1

    values: list[list[Any]] = []
    source = "google_sheet"
    try:
        if data_range:
            values = bot.data_sheet_call("get", data_range)
        else:
            values = bot.data_sheet_call("get_all_values")
    except Exception:
        print("DATA_SHEET_TIMEOUT_USING_CACHE")
        source = "local_cache"

    if values:
        records = rows_to_records(values)
    else:
        cached_records = bot.load_data_master_records_cache()
        records = [record for record in cached_records if isinstance(record, dict)]
        source = "local_cache"

    if not records:
        print("DATA_SHEET_NO_RECORDS_AND_CACHE_EMPTY")
        return 1

    if values:
        save_cache(records)
    counts = {"inserted": 0, "updated": 0, "skipped": 0}
    with psycopg.connect(database_url, connect_timeout=20, sslmode="require") as conn:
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
                    bot.DATA_WORKSHEET_NAME,
                    len(records),
                    json.dumps(
                        {
                            "source": source,
                            "headers": normalize_headers(values[0]) if values else [],
                        },
                        ensure_ascii=False,
                    ),
                ),
            )
            batch_id = cur.fetchone()[0]

            for record in records:
                counts[upsert_technician(cur, record)] += 1
            if values:
                insert_raw_rows(cur, schema_name, batch_id, values, records)

            cur.execute(
                sql.SQL(
                    """
                    update {}.sheet_import_batches
                    set status = 'success', row_count = %s, finished_at = now()
                    where id = %s
                    """
                ).format(sql.Identifier(schema_name)),
                (len(records), batch_id),
            )
            cur.execute(sql.SQL("select count(*) from {}.technicians").format(sql.Identifier(schema_name)))
            total = cur.fetchone()[0]

    print(
        "DATA_SHEET_SYNCED "
        f"inserted={counts['inserted']} updated={counts['updated']} "
        f"skipped={counts['skipped']} total={total} rows={len(records)} source={source}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
