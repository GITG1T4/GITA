from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import postgres_store  # noqa: E402


def row_to_payload(headers: list[str], row: list[Any]) -> dict[str, str]:
    payload: dict[str, str] = {}
    for index, header in enumerate(headers):
        key = str(header or "").strip()
        if not key:
            continue
        payload[key] = str(row[index] if index < len(row) else "").strip()
    return payload


def read_sheet_values(kind: str) -> list[list[Any]]:
    if kind == "ops":
        worksheet = bot.get_google_worksheet(
            bot.SBB_WORKSHEET_NAME,
            fallback_names=(bot.LEGACY_SBB_WORKSHEET_NAME,),
            create_if_missing=False,
        )
    elif kind == "surat":
        worksheet = bot.get_google_worksheet(
            bot.SURAT_TUGAS_WORKSHEET_NAME,
            create_if_missing=False,
        )
    else:
        raise ValueError(f"Jenis tidak dikenal: {kind}")
    return worksheet.get_all_values()


def import_ops(values: list[list[Any]], *, dry_run: bool = False) -> dict[str, int]:
    if not values:
        return {"rows": 0, "processed": 0, "skipped": 0, "errors": 0}
    headers = [str(value or "").strip() for value in values[0]]
    processed = skipped = errors = 0
    for row in values[1:]:
        payload = row_to_payload(headers, row)
        request_id = str(payload.get("REQUEST ID") or payload.get("request_id") or "").strip()
        if not request_id:
            skipped += 1
            continue
        if dry_run:
            processed += 1
            continue
        try:
            postgres_store.upsert_ops_request(payload)
            processed += 1
        except Exception as exc:
            errors += 1
            print(f"OPS_IMPORT_ERROR request_id={request_id} error={str(exc)[:160]}")
    return {"rows": max(len(values) - 1, 0), "processed": processed, "skipped": skipped, "errors": errors}


def import_surat(values: list[list[Any]], *, dry_run: bool = False) -> dict[str, int]:
    if not values:
        return {"rows": 0, "processed": 0, "skipped": 0, "errors": 0}
    headers = [str(value or "").strip() for value in values[0]]
    processed = skipped = errors = 0
    for row in values[1:]:
        payload = row_to_payload(headers, row)
        request_id = str(payload.get("REQUEST ID") or payload.get("request_id") or "").strip()
        if not request_id:
            skipped += 1
            continue
        if dry_run:
            processed += 1
            continue
        try:
            postgres_store.upsert_surat_tugas_request(payload)
            processed += 1
        except Exception as exc:
            errors += 1
            print(f"SURAT_IMPORT_ERROR request_id={request_id} error={str(exc)[:160]}")
    return {"rows": max(len(values) - 1, 0), "processed": processed, "skipped": skipped, "errors": errors}


def main() -> int:
    parser = argparse.ArgumentParser(description="Import OPS dan Surat Tugas lama dari Google Sheets ke Supabase.")
    parser.add_argument("--kind", choices=["ops", "surat", "all"], default="all")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not postgres_store.is_write_enabled():
        print("IMPORT_ABORTED database write belum aktif")
        return 1

    kinds = ["ops", "surat"] if args.kind == "all" else [args.kind]
    exit_code = 0
    for kind in kinds:
        try:
            values = read_sheet_values(kind)
            if kind == "ops":
                result = import_ops(values, dry_run=args.dry_run)
            else:
                result = import_surat(values, dry_run=args.dry_run)
            print(
                "GSHEET_IMPORT "
                f"kind={kind} rows={result['rows']} processed={result['processed']} "
                f"skipped={result['skipped']} errors={result['errors']} dry_run={args.dry_run}"
            )
            if result["errors"]:
                exit_code = 1
        except Exception as exc:
            exit_code = 1
            print(f"GSHEET_IMPORT_ERROR kind={kind} error={str(exc)[:220]}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
