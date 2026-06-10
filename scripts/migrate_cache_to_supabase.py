from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import psycopg


ROOT = Path(__file__).resolve().parents[1]
DATA_MASTER_CACHE = ROOT / "cache" / "data_master_records.json"


def load_env_value(name: str) -> str:
    env_path = ROOT / ".env"
    if env_path.exists():
        for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not raw_line or raw_line.lstrip().startswith("#") or "=" not in raw_line:
                continue
            key, value = raw_line.split("=", 1)
            if key.strip() == name:
                return value.strip().strip("'\"")
    return os.getenv(name, "").strip().strip("'\"")


def normalize_name(value: Any) -> str:
    text = str(value or "").strip().upper()
    return re.sub(r"\s+", " ", text)


def first_value(record: dict[str, Any], *keys: str) -> str:
    lowered = {str(key).strip().lower(): value for key, value in record.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if value not in (None, ""):
            return str(value).strip()
    return ""


NIK_PLACEHOLDERS = {
    "NIK BARU BLM ADA",
    "NIK BARU BELUM ADA",
    "NIK BELUM ADA",
    "BELUM ADA NIK",
    "BELUM ADA",
    "NIK BARU",
    "NIK -",
    "-",
    "N/A",
    "NA",
    "NULL",
    "NONE",
    "0",
}


def clean_nik(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    normalized = re.sub(r"\s+", " ", text).upper()
    if normalized in NIK_PLACEHOLDERS:
        return ""
    return text


def load_data_master_records() -> list[dict[str, Any]]:
    if not DATA_MASTER_CACHE.exists():
        return []
    payload = json.loads(DATA_MASTER_CACHE.read_text(encoding="utf-8"))
    records = payload.get("records", [])
    return [record for record in records if isinstance(record, dict)]


def upsert_technician(cur: psycopg.Cursor, record: dict[str, Any]) -> str:
    full_name = first_value(record, "nama teknisi", "nama", "full name", "name")
    normalized_name = normalize_name(full_name)
    if not normalized_name:
        return "skipped"

    raw_record = dict(record)
    raw_record.setdefault("_source_columns", list(record.keys()))

    values = {
        "nik": clean_nik(first_value(record, "nik")),
        "full_name": full_name,
        "normalized_name": normalized_name,
        "telegram_username": first_value(record, "username", "telegram username", "user telegram"),
        "telegram_user_id": first_value(record, "user id", "telegram user id", "chat id"),
        "telegram_chat_id": first_value(record, "telegram chat id", "chat id", "user id", "telegram user id"),
        "chat_id": first_value(record, "chat id", "user id", "telegram user id"),
        "job_id_real": first_value(record, "job id real", "real job"),
        "job_tactical": first_value(record, "job tactical", "job_tactical", "job id tactical"),
        "stream": first_value(record, "stream"),
        "sto": first_value(record, "sto"),
        "service_area": first_value(record, "service area", "sa"),
        "mitra": first_value(record, "mitra"),
        "sektor": first_value(record, "sektor", "sector"),
        "active": first_value(record, "job id real", "real job").strip().upper() != "RESIGN",
        "raw": json.dumps(raw_record, ensure_ascii=False),
    }

    cur.execute(
        """
        update bot_sa.technicians
        set nik = case
                when nullif(%(nik)s, '') is not null then %(nik)s
                when upper(btrim(coalesce(nik, ''))) in (
                    'NIK BARU BLM ADA',
                    'NIK BARU BELUM ADA',
                    'NIK BELUM ADA',
                    'BELUM ADA NIK',
                    'BELUM ADA',
                    'NIK BARU',
                    'NIK -',
                    '-',
                    'N/A',
                    'NA',
                    'NULL',
                    'NONE',
                    '0'
                ) then null
                else nik
            end,
            full_name = %(full_name)s,
            telegram_username = nullif(%(telegram_username)s, ''),
            telegram_user_id = nullif(%(telegram_user_id)s, ''),
            telegram_chat_id = nullif(%(telegram_chat_id)s, ''),
            chat_id = nullif(%(chat_id)s, ''),
            job_id_real = nullif(%(job_id_real)s, ''),
            job_tactical = nullif(%(job_tactical)s, ''),
            stream = nullif(%(stream)s, ''),
            sto = nullif(%(sto)s, ''),
            service_area = nullif(%(service_area)s, ''),
            mitra = nullif(%(mitra)s, ''),
            sektor = nullif(%(sektor)s, ''),
            active = %(active)s,
            source = 'cache_data_master',
            raw = %(raw)s::jsonb
        where normalized_name = %(normalized_name)s
        """,
        values,
    )
    if cur.rowcount:
        return "updated"

    cur.execute(
        """
        insert into bot_sa.technicians (
            nik, full_name, normalized_name, telegram_username, telegram_user_id,
            telegram_chat_id, chat_id, job_id_real, job_tactical, stream, sto,
            service_area, mitra, sektor, active, source, raw
        )
        values (
            nullif(%(nik)s, ''), %(full_name)s, %(normalized_name)s,
            nullif(%(telegram_username)s, ''), nullif(%(telegram_user_id)s, ''),
            nullif(%(telegram_chat_id)s, ''), nullif(%(chat_id)s, ''),
            nullif(%(job_id_real)s, ''), nullif(%(job_tactical)s, ''), nullif(%(stream)s, ''),
            nullif(%(sto)s, ''), nullif(%(service_area)s, ''), nullif(%(mitra)s, ''),
            nullif(%(sektor)s, ''), %(active)s, 'cache_data_master', %(raw)s::jsonb
        )
        """,
        values,
    )
    return "inserted"


def main() -> int:
    database_url = load_env_value("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL belum diisi.")
        return 1

    records = load_data_master_records()
    if not records:
        print("DATA_MASTER_CACHE_EMPTY")
        return 0

    counts = {"inserted": 0, "updated": 0, "skipped": 0}
    with psycopg.connect(database_url, connect_timeout=20, sslmode="require") as conn:
        with conn.cursor() as cur:
            for record in records:
                counts[upsert_technician(cur, record)] += 1
            cur.execute("select count(*) from bot_sa.technicians")
            total = cur.fetchone()[0]

    print(
        "TECHNICIANS_MIGRATED "
        f"inserted={counts['inserted']} updated={counts['updated']} "
        f"skipped={counts['skipped']} total={total}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
