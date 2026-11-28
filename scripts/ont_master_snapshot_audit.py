"""Read-only, aggregate-only validation of exported ONT master snapshots.

This deliberately does not print or persist customer identifiers or row payloads.
It validates snapshot structure, uniqueness, STO ownership, row timestamps, and
the workbook's own latest successful IMPORT LOG timestamp before any import.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

TZ = ZoneInfo("Asia/Jakarta")
SA_BY_STO = {
    **dict.fromkeys(("PLK", "PYM", "KKN", "KRI", "KSO"), "PALANGKARAYA"),
    **dict.fromkeys(("PRC", "MTW", "TML", "BNT", "PPS", "KKP", "AMP"), "MUARA TEWEH"),
}
SUCCESS = {"success", "sukses", "berhasil", "ok"}


def _dt(value: object) -> datetime | None:
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, date):
        result = datetime.combine(value, time.min)
    elif isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return result.replace(tzinfo=TZ) if result.tzinfo is None else result.astimezone(TZ)


def _norm(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def audit(path: Path, expected_sa: str, as_of: datetime, stale_hours: int) -> tuple[dict, set[str]]:
    workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        if "DATA TACTICAL" not in workbook.sheetnames or "IMPORT LOG" not in workbook.sheetnames:
            return {"valid": False, "error": "REQUIRED_SHEET_MISSING"}, set()
        ws = workbook["DATA TACTICAL"]
        iterator = ws.iter_rows(values_only=True)
        headers = next(iterator, None)
        positions = {_norm(v): i for i, v in enumerate(headers or ()) if v is not None}
        required = {"noinet", "idsto", "statusticket", "status", "updatedat", "servicearea"}
        if not required <= positions.keys():
            return {"valid": False, "error": "REQUIRED_HEADER_MISSING"}, set()
        ids: set[str] = set()
        duplicates = missing_id = invalid_id = unknown_sto = wrong_sa = missing_status = blank_ticket_status = bad_timestamp = 0
        sto_counts: Counter[str] = Counter()
        ticket_status: Counter[str] = Counter()
        state_status: Counter[str] = Counter()
        timestamps: list[datetime] = []
        nonempty = 0
        for row in iterator:
            if not row or not any(v is not None and v != "" for v in row):
                continue
            nonempty += 1
            raw_id = row[positions["noinet"]] if positions["noinet"] < len(row) else None
            if raw_id is None or not str(raw_id).strip():
                missing_id += 1
                continue
            key = str(raw_id).strip()
            if not re.fullmatch(r"\d{10,16}", key):
                invalid_id += 1
            if key in ids:
                duplicates += 1
            ids.add(key)
            raw_sto = row[positions["idsto"]] if positions["idsto"] < len(row) else None
            sto = str(raw_sto or "").strip().upper()
            if sto not in SA_BY_STO:
                unknown_sto += 1
            else:
                sto_counts[sto] += 1
                service_area = row[positions["servicearea"]] if positions["servicearea"] < len(row) else None
                if (SA_BY_STO[sto] != expected_sa
                        or _norm(expected_sa) not in _norm(service_area)):
                    wrong_sa += 1
            ticket = str(row[positions["statusticket"]] or "").strip().lower()
            state = str(row[positions["status"]] or "").strip().lower()
            if not ticket:
                blank_ticket_status += 1
            if not state:
                missing_status += 1
            if ticket:
                ticket_status[ticket] += 1
            if state:
                state_status[state] += 1
            updated = _dt(row[positions["updatedat"]] if positions["updatedat"] < len(row) else None)
            if updated is None:
                bad_timestamp += 1
            else:
                timestamps.append(updated)
                if updated > as_of:
                    bad_timestamp += 1

        log = workbook["IMPORT LOG"].iter_rows(values_only=True)
        log_headers = next(log, None)
        log_pos = {_norm(v): i for i, v in enumerate(log_headers or ()) if v is not None}
        if not {"uploadwib", "hasil"} <= log_pos.keys():
            return {"valid": False, "error": "IMPORT_LOG_HEADERS_MISSING"}, ids
        log_count = success_count = 0
        latest_success: datetime | None = None
        latest_status: Counter[str] = Counter()
        for row in log:
            if not row or not any(v is not None and v != "" for v in row):
                continue
            log_count += 1
            status = str(row[log_pos["hasil"]] or "").strip().lower()
            latest_status[status or "empty"] += 1
            if _norm(status) in SUCCESS:
                uploaded = _dt(row[log_pos["uploadwib"]] if log_pos["uploadwib"] < len(row) else None)
                if uploaded:
                    success_count += 1
                    latest_success = max(latest_success, uploaded) if latest_success else uploaded

        hours_old = ((as_of - latest_success).total_seconds() / 3600) if latest_success else None
        clean = not any((missing_id, invalid_id, duplicates, unknown_sto, wrong_sa, missing_status, bad_timestamp))
        fresh = hours_old is not None and hours_old <= stale_hours and hours_old >= 0
        return {
            "valid": clean,
            "fresh_by_import_log": fresh,
            "rows": nonempty,
            "unique_ids": len(ids),
            "duplicates_within_source": duplicates,
            "missing_ids": missing_id,
            "invalid_id_format": invalid_id,
            "unknown_sto": unknown_sto,
            "service_area_mismatch": wrong_sa,
            "missing_required_status": missing_status,
            "blank_optional_ticket_status": blank_ticket_status,
            "unparseable_updated_at": bad_timestamp,
            "sto_counts": dict(sorted(sto_counts.items())),
            "status_ticket_counts": dict(sorted(ticket_status.items())),
            "status_counts": dict(sorted(state_status.items())),
            "row_updated_at_min": min(timestamps).isoformat() if timestamps else None,
            "row_updated_at_max": max(timestamps).isoformat() if timestamps else None,
            "import_log_entries": log_count,
            "successful_import_log_entries": success_count,
            "import_result_counts": dict(sorted(latest_status.items())),
            "latest_successful_import_wib": latest_success.isoformat() if latest_success else None,
            "hours_since_successful_import": round(hours_old, 2) if hours_old is not None else None,
        }, ids
    finally:
        workbook.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--palangkaraya", type=Path, required=True)
    parser.add_argument("--muara-teweh", type=Path, required=True)
    parser.add_argument("--as-of", help="ISO timestamp; defaults to current WIB")
    parser.add_argument("--stale-hours", type=int, default=24)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    as_of = _dt(args.as_of) if args.as_of else datetime.now(TZ)
    if as_of is None or args.stale_hours < 1:
        parser.error("invalid as-of or stale-hours")
    plk, plk_ids = audit(args.palangkaraya, "PALANGKARAYA", as_of, args.stale_hours)
    mtw, mtw_ids = audit(args.muara_teweh, "MUARA TEWEH", as_of, args.stale_hours)
    overlap = len(plk_ids & mtw_ids)
    result = {
        "mode": "READ_ONLY_AGGREGATE_ONLY",
        "as_of_wib": as_of.isoformat(),
        "freshness_threshold_hours": args.stale_hours,
        "palangkaraya": plk,
        "muara_teweh": mtw,
        "cross_source_duplicate_ids": overlap,
        "combined_unique_ids": len(plk_ids | mtw_ids),
        "import_ready": bool(plk.get("valid") and mtw.get("valid") and plk.get("fresh_by_import_log") and mtw.get("fresh_by_import_log") and overlap == 0),
        "customer_rows_or_identifiers_emitted": False,
    }
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if plk.get("valid") and mtw.get("valid") else 2


if __name__ == "__main__":
    raise SystemExit(main())
