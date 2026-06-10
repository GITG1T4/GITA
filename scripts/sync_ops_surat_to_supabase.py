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
    text = "_".join(part for part in text.split() if part)
    return text


def row_to_payload(headers: list[str], row: list[Any], row_number: int) -> dict[str, str]:
    payload: dict[str, str] = {
        "_source": "google_sheets_backfill",
        "_source_row_number": str(row_number),
    }
    for index, header in enumerate(headers):
        value = str(row[index] if index < len(row) else "").strip()
        raw_header = str(header or "").strip()
        if not raw_header:
            continue
        payload[raw_header] = value
        payload[raw_header.lower()] = value
        normalized = normalize_key(raw_header)
        if normalized:
            payload[normalized] = value
    return payload


def sync_ops() -> dict[str, int]:
    headers, rows = bot.get_sbb_headers_and_rows_from_sheet()
    result = {"read": 0, "upserted": 0, "skipped": 0, "failed": 0}
    for row_number, row in enumerate(rows[1:], start=2):
        if not any(str(cell or "").strip() for cell in row):
            result["skipped"] += 1
            continue
        payload = row_to_payload(headers, row, row_number)
        request_id = str(payload.get("request_id") or payload.get("request id") or "").strip()
        if not request_id:
            result["skipped"] += 1
            continue
        result["read"] += 1
        try:
            postgres_store.upsert_ops_request(payload)
            result["upserted"] += 1
        except Exception as exc:
            result["failed"] += 1
            print(f"OPS_FAILED row={row_number} request_id={request_id} error={type(exc).__name__}")
    return result


def sync_surat_tugas() -> dict[str, int]:
    headers, rows = bot.get_surat_tugas_headers_and_rows_from_sheet()
    result = {"read": 0, "upserted": 0, "skipped": 0, "failed": 0}
    for row_number, row in enumerate(rows[1:], start=2):
        if not any(str(cell or "").strip() for cell in row):
            result["skipped"] += 1
            continue
        payload = row_to_payload(headers, row, row_number)
        request_id = str(payload.get("request_id") or payload.get("request id") or "").strip()
        if not request_id:
            result["skipped"] += 1
            continue
        result["read"] += 1
        try:
            postgres_store.upsert_surat_tugas_request(payload)
            result["upserted"] += 1
        except Exception as exc:
            result["failed"] += 1
            print(f"SURAT_TUGAS_FAILED row={row_number} request_id={request_id} error={type(exc).__name__}")
    return result


def main() -> int:
    if not postgres_store.is_write_enabled():
        print("DB_WRITE_DISABLED_OR_DATABASE_URL_MISSING")
        return 1

    results = {
        "ops": sync_ops(),
        "surat_tugas": sync_surat_tugas(),
    }
    print("SYNC_OPS_SURAT_TO_SUPABASE " + json.dumps(results, ensure_ascii=False))
    return 0 if all(item["failed"] == 0 for item in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
