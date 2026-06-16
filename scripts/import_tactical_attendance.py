from __future__ import annotations

import argparse
import csv
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env", encoding="utf-8-sig")

import postgres_store


ALIASES = {
    "nik": ("nik",),
    "full_name": ("nama teknisi", "nama", "technician"),
    "reg": ("reg",),
    "witel": ("witel",),
    "service_area": ("service area", "service_area"),
    "sektor": ("sektor", "sector"),
    "sto": ("sto",),
    "new_tactical": ("new tactical", "new_tactical"),
    "unit": ("unit",),
    "craft": ("craft",),
    "attendance_code": ("absen", "attendance", "status absen"),
    "presence_at": ("presence at", "presence_at", "waktu absen"),
    "last_sync_at": ("last sync at", "last_sync_at", "last sync"),
}


def clean(value: Any) -> str:
    return str(value or "").strip()


def read_rows(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook.active
    rows = sheet.iter_rows(values_only=True)
    headers = [clean(value) for value in next(rows)]
    return [dict(zip(headers, values)) for values in rows]


def find(record: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    normalized = {clean(key).lower(): value for key, value in record.items()}
    for alias in aliases:
        if alias in normalized:
            return normalized[alias]
    return ""


def parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    text = clean(value)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--date", dest="status_date", default=date.today().isoformat())
    args = parser.parse_args()
    status_date = date.fromisoformat(args.status_date)
    rows = read_rows(args.file)
    payloads: list[dict[str, Any]] = []
    skipped = 0
    for record in rows:
        payload = {
            key: find(record, aliases)
            for key, aliases in ALIASES.items()
        }
        if not clean(payload["nik"]):
            skipped += 1
            continue
        payload["status_date"] = status_date
        payload["presence_at"] = parse_datetime(payload["presence_at"])
        payload["last_sync_at"] = parse_datetime(payload["last_sync_at"])
        payload["raw"] = record
        payloads.append(payload)
    imported = postgres_store.upsert_tactical_daily_status_rows(payloads)
    print(f"imported={imported} skipped={skipped} date={status_date.isoformat()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
