from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env", encoding="utf-8-sig")

import bot
import postgres_store


ASSET_HEADERS = {
    "splicer",
    "testphone",
    "tone checker",
    "opm",
    "vfl",
    "lan tester",
    "power bank",
    "jas hujan",
    "tas punggung",
    "one click",
    "tangga",
    "stripper",
    "toolkit set",
    "crimping",
    "harness",
    "helm",
    "kaos tangan",
    "otdr",
    "otdr besar",
    "seragam",
    "id card",
}


def clean(value: Any) -> str:
    return str(value or "").strip()


def normalized_record(record: dict[str, Any]) -> dict[str, Any]:
    return {clean(key).lower(): value for key, value in record.items()}


def valid_nik(value: str) -> str:
    digits = re.sub(r"\D+", "", value)
    return digits if len(digits) >= 5 else ""


def main() -> int:
    if not postgres_store.is_write_enabled():
        raise RuntimeError("DB_WRITE_ENABLED dan DATABASE_URL wajib aktif")

    records = bot.data_sheet_call("get_all_records")
    imported = 0
    assets_saved = 0
    skipped = 0
    for row_number, raw_record in enumerate(records, start=2):
        record = normalized_record(raw_record)
        full_name = clean(record.get("nama teknisi"))
        if not full_name:
            skipped += 1
            continue
        nik_raw = clean(record.get("nik"))
        job_id_real = clean(record.get("job id real"))
        username = clean(record.get("username")).lstrip("@")
        chat_id = clean(record.get("chat id"))
        active = "RESIGN" not in f"{nik_raw} {job_id_real}".upper()
        source_key = f"GSHEET_DATA:{row_number}"
        payload = {
            "nik": valid_nik(nik_raw),
            "full_name": full_name,
            "telegram_username": username,
            "telegram_chat_id": chat_id,
            "job_id_real": job_id_real,
            "sto": clean(record.get("sto")),
            "service_area": clean(record.get("sub area")),
            "sub_area": clean(record.get("sub area")),
            "mitra": clean(record.get("mitra")),
            "active": active,
            "source": "GSHEET_DATA",
            "source_row": row_number,
            "source_key": source_key,
            "raw": {
                **raw_record,
                "_source_columns": list(raw_record.keys()),
                "_original_nik": nik_raw,
                "_source_sheet": "DATA",
                "_source_row": row_number,
            },
        }
        technician_id = postgres_store.upsert_technician(payload)
        if not technician_id:
            skipped += 1
            continue
        assets = {
            str(header): value
            for header, value in raw_record.items()
            if clean(header).lower() in ASSET_HEADERS
        }
        assets_saved += postgres_store.replace_technician_assets(
            technician_id,
            assets,
            source="GSHEET_DATA",
        )
        imported += 1

    print(f"imported={imported} assets={assets_saved} skipped={skipped}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
