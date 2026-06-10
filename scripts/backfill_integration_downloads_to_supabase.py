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


def discover_kpro_files() -> list[Path]:
    candidates = list((ROOT / "downloads" / "kpro").glob("*report_fulfillment_endstate*.xls*"))
    return sorted((path for path in candidates if path.is_file()), key=lambda item: item.stat().st_mtime, reverse=True)


def discover_wfm_files() -> list[Path]:
    root = ROOT / "uploads" / "wfm"
    candidates = list(root.glob("**/*_export.xlsx")) + list(root.glob("**/*_export.xls"))
    return sorted((path for path in candidates if path.is_file()), key=lambda item: item.stat().st_mtime, reverse=True)


def read_values(file_path: Path) -> list[list[Any]]:
    return bot.load_wfm_xlsx_values(file_path)


def backfill_file(kind: str, file_path: Path, dry_run: bool = False) -> dict[str, Any]:
    values = read_values(file_path)
    data_rows = max(len(values) - 1, 0) if values else 0
    if dry_run:
        return {
            "kind": kind,
            "file": str(file_path),
            "rows_read": data_rows,
            "rows_written": 0,
            "dry_run": True,
        }

    result = bot.persist_integration_values_to_db(
        integration=kind,
        command=f"{kind}_LOCAL_BACKFILL",
        values=values,
        file_path=file_path,
        filters={"source_file_mtime": file_path.stat().st_mtime},
        source="local_backfill",
        status="SUCCESS",
        detail="Backfill file download lokal ke Supabase",
        sync_targets=["supabase"],
    )
    return {
        "kind": kind,
        "file": str(file_path),
        "rows_read": data_rows,
        "rows_written": result.get("rows_written", 0) if isinstance(result, dict) else 0,
        "run_id": result.get("run_id") if isinstance(result, dict) else None,
        "error": result.get("error") if isinstance(result, dict) else None,
        "dry_run": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill local KPRO/WFM download files to Supabase.")
    parser.add_argument("--kind", choices=["kpro", "wfm", "all"], default="all")
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not postgres_store.is_write_enabled():
        print("DATABASE_WRITE_DISABLED")
        return 1

    files: list[tuple[str, Path]] = []
    if args.kind in {"kpro", "all"}:
        files.extend(("KPRO", path) for path in discover_kpro_files()[: max(0, args.limit)])
    if args.kind in {"wfm", "all"}:
        files.extend(("WFM", path) for path in discover_wfm_files()[: max(0, args.limit)])

    if not files:
        print("NO_LOCAL_DOWNLOAD_FILES_FOUND")
        return 0

    errors = 0
    for kind, file_path in files:
        try:
            result = backfill_file(kind, file_path, dry_run=args.dry_run)
            print(
                "INTEGRATION_BACKFILL "
                f"kind={result['kind']} file={Path(result['file']).name} "
                f"rows_read={result['rows_read']} rows_written={result['rows_written']} "
                f"run_id={result.get('run_id') or ''} dry_run={result['dry_run']} "
                f"error={str(result.get('error') or '')[:160]}"
            )
            if result.get("error"):
                errors += 1
        except Exception as exc:
            errors += 1
            print(f"INTEGRATION_BACKFILL_ERROR kind={kind} file={file_path.name} detail={str(exc)[:200]}")

    return 0 if errors == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
