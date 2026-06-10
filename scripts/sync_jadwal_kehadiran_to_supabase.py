from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import postgres_store  # noqa: E402


def normalize_key(value: Any) -> str:
    text = bot.normalize_text(str(value or "")).strip().lower()
    text = text.replace("/", " ")
    return "_".join(part for part in text.split() if part)


def row_to_payload(headers: list[str], row: list[Any], row_number: int) -> dict[str, str]:
    payload: dict[str, str] = {
        "_source": "jadwal_kehadiran_sheet_backfill",
        "_source_row_number": str(row_number),
    }
    for index, header in enumerate(headers):
        raw_header = str(header or "").strip()
        if not raw_header:
            continue
        value = str(row[index] if index < len(row) else "").strip()
        payload[raw_header] = value
        payload[raw_header.lower()] = value
        normalized = normalize_key(raw_header)
        if normalized:
            payload[normalized] = value
    if payload.get("status"):
        payload["status"] = bot.normalize_jadwal_status(payload["status"])
    return payload


def main() -> int:
    if not postgres_store.is_write_enabled():
        print("DB_WRITE_DISABLED_OR_DATABASE_URL_MISSING")
        return 1

    headers, rows = bot.get_jadwal_kehadiran_headers_and_rows_from_sheet()
    result = {"read": 0, "upserted": 0, "skipped": 0, "failed": 0}
    for row_number, row in enumerate(rows[1:], start=2):
        if not any(str(cell or "").strip() for cell in row):
            result["skipped"] += 1
            continue
        payload = row_to_payload(headers, row, row_number)
        if not payload.get("tanggal") or not payload.get("group") or not payload.get("status"):
            result["skipped"] += 1
            continue
        result["read"] += 1
        try:
            postgres_store.upsert_jadwal_kehadiran_entry(payload)
            result["upserted"] += 1
        except Exception as exc:
            result["failed"] += 1
            print(f"JADWAL_FAILED row={row_number} error={type(exc).__name__}")
    print("SYNC_JADWAL_KEHADIRAN " + json.dumps(result, ensure_ascii=False))
    return 0 if result["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
