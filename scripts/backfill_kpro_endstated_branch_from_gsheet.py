from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

import bot  # noqa: E402
import postgres_store  # noqa: E402


DEFAULT_SPREADSHEET_ID = "1lDPqbegXv2nMG5ksjFrp-crxne1sEqe7YBa5YzZILoo"
DEFAULT_WORKSHEET = "ENDSTATED_BRANCH"


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill ENDSTATED_BRANCH rows into Supabase KPRO history table.")
    parser.add_argument("--spreadsheet-id", default=DEFAULT_SPREADSHEET_ID)
    parser.add_argument("--worksheet", default=DEFAULT_WORKSHEET)
    parser.add_argument("--limit", type=int, default=0, help="Optional max data rows to import; 0 means all rows.")
    args = parser.parse_args()

    postgres_store.run_migrations()
    worksheet = bot.get_external_google_worksheet(args.spreadsheet_id, args.worksheet)
    values = bot.enrich_endstated_branch_with_copy_endstated2(worksheet.get_all_values())
    if args.limit and values:
        values = [values[0], *values[1 : args.limit + 1]]
    imported = postgres_store.upsert_kpro_endstated_branch_rows(
        values,
        source=f"gsheet:{args.worksheet}",
        max_rows=args.limit or None,
        replace_source_snapshot=True,
    )
    print(f"KPRO_ENDSTATED_BRANCH_BACKFILLED {imported}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
