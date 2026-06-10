from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot


def main() -> int:
    parser = argparse.ArgumentParser(description="Cleanup local KPRO/BIMA downloads and old integration rows.")
    parser.add_argument("--local-only", action="store_true", help="Only delete local download files.")
    parser.add_argument("--db-only", action="store_true", help="Only purge old Supabase integration rows.")
    parser.add_argument("--retention-days", type=int, default=None, help="Override retention age in days.")
    parser.add_argument("--keep-latest-runs", type=int, default=None, help="Override latest runs kept per integration.")
    args = parser.parse_args()

    result: dict[str, object] = {}
    if not args.db_only:
        result["local"] = bot.cleanup_local_download_files(
            retention_days=bot.LOCAL_DOWNLOAD_RETENTION_DAYS if args.retention_days is None else max(0, args.retention_days)
        )
    if not args.local_only:
        if args.retention_days is not None:
            bot.INTEGRATION_DATA_RETENTION_DAYS = max(0, args.retention_days)
        if args.keep_latest_runs is not None:
            bot.INTEGRATION_DATA_KEEP_LATEST_RUNS = max(0, args.keep_latest_runs)
        result["database"] = bot.cleanup_integration_data_storage()

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
