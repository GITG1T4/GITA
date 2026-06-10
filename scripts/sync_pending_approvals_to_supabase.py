from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from psycopg import sql


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import postgres_store  # noqa: E402


def iter_bot_log_rows() -> list[dict[str, Any]]:
    schema = postgres_store._schema_name()
    with postgres_store.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select log_time, command, status, detail, user_id, username,
                           full_name, chat_id, raw
                    from {}.bot_logs
                    where command in ('/isi', '/approveakun', '/rejectakun')
                    order by log_time asc, id asc
                    """
                ).format(sql.Identifier(schema))
            )
            columns = [desc.name for desc in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]


def sync_from_bot_logs() -> dict[str, int]:
    counts = {"read": 0, "pending_upserted": 0, "resolved": 0, "skipped": 0, "failed": 0}
    for row in iter_bot_log_rows():
        counts["read"] += 1
        command = str(row.get("command") or "").strip()
        status = str(row.get("status") or "").strip().upper()
        detail = str(row.get("detail") or "")
        parsed = bot.parse_structured_log_detail(detail)
        nik = parsed.get("nik", "")
        chat_id = parsed.get("chat_id") or str(row.get("chat_id") or row.get("user_id") or "").strip()
        username = parsed.get("username") or str(row.get("username") or "").strip().lstrip("@")
        if command == "/isi" and status == "PENDING_APPROVAL" and nik:
            try:
                postgres_store.upsert_pending_account_approval(
                    {
                        "nik": nik,
                        "sto": parsed.get("sto", ""),
                        "service_area": parsed.get("service_area", ""),
                        "telegram_username": username,
                        "telegram_chat_id": chat_id,
                        "full_name": str(row.get("full_name") or ""),
                        "requested_at": row.get("log_time"),
                        "status": "PENDING",
                        "source": "bot_logs_backfill",
                    }
                )
                counts["pending_upserted"] += 1
            except Exception as exc:
                counts["failed"] += 1
                print(f"PENDING_BACKFILL_FAILED nik={nik} error={type(exc).__name__}")
            continue

        if command in {"/approveakun", "/rejectakun"} and nik:
            resolve_status = "APPROVED" if command == "/approveakun" else "REJECTED"
            try:
                if postgres_store.resolve_pending_account_approval(
                    bot.build_pending_approval_key(nik, chat_id) or nik,
                    resolve_status,
                    reason=parsed.get("reason", ""),
                    actor_user_id=str(row.get("user_id") or ""),
                    actor_username=str(row.get("username") or ""),
                    actor_full_name=str(row.get("full_name") or ""),
                ):
                    counts["resolved"] += 1
                else:
                    counts["skipped"] += 1
            except Exception as exc:
                counts["failed"] += 1
                print(f"PENDING_RESOLVE_FAILED nik={nik} error={type(exc).__name__}")
            continue

        counts["skipped"] += 1
    return counts


def sync_from_log_sheet() -> dict[str, int]:
    counts = {"read": 0, "pending_upserted": 0, "failed": 0}
    entries = bot.get_pending_approval_entries_from_log()
    for entry in entries:
        counts["read"] += 1
        try:
            postgres_store.upsert_pending_account_approval(
                {
                    "approval_key": entry.get("key", ""),
                    "nik": entry.get("nik", ""),
                    "sto": entry.get("sto", ""),
                    "service_area": entry.get("service_area", ""),
                    "telegram_username": entry.get("username", ""),
                    "telegram_chat_id": entry.get("chat_id", ""),
                    "full_name": entry.get("full_name", ""),
                    "requested_at": entry.get("timestamp", ""),
                    "status": "PENDING",
                    "source": "log_sheet_backfill",
                }
            )
            counts["pending_upserted"] += 1
        except Exception as exc:
            counts["failed"] += 1
            print(f"LOG_SHEET_PENDING_FAILED nik={entry.get('nik', '')} error={type(exc).__name__}")
    return counts


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sheet", action="store_true", help="Juga baca pending lama dari Google Sheet LOG.")
    args = parser.parse_args()

    if not postgres_store.is_write_enabled():
        print("DB_WRITE_DISABLED_OR_DATABASE_URL_MISSING")
        return 1

    results = {"bot_logs": sync_from_bot_logs()}
    if args.sheet:
        results["log_sheet"] = sync_from_log_sheet()
    print("SYNC_PENDING_APPROVALS " + json.dumps(results, ensure_ascii=False))
    return 0 if all(item.get("failed", 0) == 0 for item in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
