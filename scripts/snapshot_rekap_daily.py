from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import postgres_store  # noqa: E402


def parse_date(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=bot.LOCAL_TIMEZONE)


def main() -> int:
    parser = argparse.ArgumentParser(description="Create Supabase rekap/reminder snapshots without Google Sheets writes.")
    parser.add_argument("--date", help="Single date in YYYY-MM-DD format. Defaults to operational date.")
    parser.add_argument("--start-date", help="Start date in YYYY-MM-DD format for backfill.")
    parser.add_argument("--end-date", help="End date in YYYY-MM-DD format for backfill.")
    parser.add_argument("--source", default="manual_snapshot_script")
    args = parser.parse_args()

    if not postgres_store.is_write_enabled():
        print("SNAPSHOT_REKAP " + json.dumps({"ok": False, "error": "DB write disabled"}, ensure_ascii=False))
        return 1

    if args.start_date or args.end_date:
        if not args.start_date or not args.end_date:
            print("SNAPSHOT_REKAP " + json.dumps({"ok": False, "error": "start/end date required together"}, ensure_ascii=False))
            return 1
        current = parse_date(args.start_date)
        end = parse_date(args.end_date)
        if current > end:
            current, end = end, current
        dates: list[datetime] = []
        while current.date() <= end.date():
            dates.append(current)
            current = current + timedelta(days=1)
    elif args.date:
        dates = [parse_date(args.date)]
    else:
        dates = [bot.get_target_absen_date()]

    result = {"ok": True, "requested": len(dates), "snapshotted": 0, "failed": 0}
    for target in dates:
        if bot.persist_rekap_snapshot_to_db(target, args.source):
            result["snapshotted"] += 1
        else:
            result["failed"] += 1

    print("SNAPSHOT_REKAP " + json.dumps(result, ensure_ascii=False))
    return 0 if result["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
