from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from psycopg import sql


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import postgres_store  # noqa: E402
import web_app  # noqa: E402


def emit(label: str, payload: object) -> None:
    print(f"{label} {json.dumps(payload, ensure_ascii=False, default=str)}")


def test_database() -> dict[str, object]:
    health = postgres_store.health_check()
    if not health.get("ok"):
        return {"ok": False, "health": health}

    technicians = postgres_store.fetch_technicians(active_only=False)
    active_technicians = [row for row in technicians if row.get("active") is not False]
    today_rows = postgres_store.fetch_attendance_for_date(datetime.now(bot.LOCAL_TIMEZONE))
    summary = postgres_store.get_attendance_summary(datetime.now(bot.LOCAL_TIMEZONE))
    absent = postgres_store.get_absent_technicians(datetime.now(bot.LOCAL_TIMEZONE))

    schema = postgres_store._schema_name()
    inserted = False
    with postgres_store.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    insert into {}.attendance (
                        attendance_date, full_name, normalized_name, keterangan,
                        status_absen, status_waktu, is_late, source, raw_payload
                    )
                    values (current_date, %s, %s, 'HEALTHCHECK', 'HEALTHCHECK',
                            'TEPAT WAKTU', false, 'health_check', %s::jsonb)
                    returning id
                    """
                ).format(sql.Identifier(schema)),
                (
                    f"HEALTHCHECK {datetime.now().timestamp()}",
                    f"HEALTHCHECK {datetime.now().timestamp()}",
                    "{}",
                ),
            )
            inserted = bool(cur.fetchone())
        conn.rollback()

    return {
        "ok": True,
        "table_count": health.get("table_count"),
        "technicians_total": len(technicians),
        "technicians_active": len(active_technicians),
        "attendance_today": len(today_rows),
        "summary_total": summary.get("total"),
        "absent_count": len(absent),
        "dry_run_insert_rollback": inserted,
    }


def test_web_health() -> dict[str, object]:
    with web_app.app.test_client() as client:
        response = client.get("/health")
        return {
            "ok": response.status_code in {200, 503},
            "status_code": response.status_code,
            "has_json": response.is_json,
        }


def test_job_mapping() -> dict[str, object]:
    cases = {
        "ASSURANCE [SEKTOR]": "B2C",
        "TEKNISI_B2C": "B2C",
        "BGES CCAN": "B2B",
        "TEKNISI_SPBU": "B2B",
        "MT MYREP": "MYREP",
        "TEKNISI_PROVISIONING": "PROVISIONING",
        "MO": "PROVISIONING",
        "RESIGN": "",
    }
    failed = {
        source: {"expected": expected, "actual": bot.map_real_job_to_report_group(source)}
        for source, expected in cases.items()
        if bot.map_real_job_to_report_group(source) != expected
    }
    return {"ok": not failed, "failed": failed}


def main() -> int:
    checks = {
        "database": test_database(),
        "web_health": test_web_health(),
        "job_mapping": test_job_mapping(),
    }
    for label, payload in checks.items():
        emit(label.upper(), payload)
    return 0 if all(isinstance(item, dict) and item.get("ok") for item in checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
