from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time
from typing import Any


PALANGKARAYA_STO = {"PLK", "PYM", "KKN", "KRI", "KSO"}
STO_ORDER = ["AMP", "BNT", "PPS", "MTW", "KKP", "PRC", "TML", "KSO", "KRI", "PLK", "PYM", "KKN"]
MANJA_COLUMNS = ["LEWAT MANJA", "MANJA HI", "MANJA +", "MANJA ++", "MANJA +++"]
TREND_BUCKETS = ["08:00", "10:00", "12:00", "14:00", "16:00", "18:00", "20:00"]


ALIASES = {
    "key": ["WONUM", "WO", "WORK ORDER", "SC ORDER", "SCORDER", "SCORDERNO", "ORDER CODE", "ORDER_ID"],
    "transaction": ["TRANSAKSI", "CRM TYPE", "CRM_TYPE", "JENIS ORDER", "ORDER TYPE", "TYPE"],
    "product": ["PRODUCT", "PRODUK"],
    "status": ["STATUS", "STATUS_BIMA", "NEW STATUS", "ORDER STATUS", "STATUS ORDER"],
    "sto": ["STO", "STO2", "WORKZONE", "WORKZONEID", "WORKZONE ID"],
    "area": ["AREA", "AREA NAME", "WORKZONE_NAME", "LOKASI"],
    "re_date": ["ORDER DATE", "TGL RE", "TGL_RE", "DATECREATED", "DATE CREATED", "CREATED DATE", "CREATED_AT", "START DATE"],
    "ps_date": ["DATE MODIFIED", "LAST UPDATE", "UPDATED AT", "TGL UPDATE", "TGL_UPDATE", "TGL PS", "TGL_PS", "LAST SYNC AT", "STATUSDATE"],
    "technician": ["TEKNISI", "NAMA TEKNISI", "TECHNICIAN", "TECHNICIAN NAME", "CHIEF_NAME", "NAMA_TEKNISI"],
    "technician_nik": ["NIK", "NIK TEKNISI", "CHIEF_CODE", "TECHNICIAN_NIK"],
    "manja": ["HISTORI MANJA", "KATEGORI_MANJA", "KATEGORI MANJA"],
    "error": ["ERRORCODE", "ERROR CODE", "SUBERRORCODE", "SUB ERROR CODE", "KENDALA"],
    "group": ["GROUP_STATUS", "GROUP STATUS", "STATUS_PROGRESS", "STATUS PROGRESS", "GROUPING"],
}


def _norm_key(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]+", "", str(value or "").upper())


def _norm_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).upper()


def _row_object(row: Any) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {}
    raw_object = row.get("raw_object")
    if isinstance(raw_object, dict):
        return raw_object
    if isinstance(row.get("raw_values"), dict):
        return row["raw_values"]
    return row


def _indexed(row: dict[str, Any]) -> dict[str, Any]:
    return {_norm_key(key): value for key, value in row.items()}


def _pick(indexed: dict[str, Any], field: str, default: str = "") -> str:
    for alias in ALIASES[field]:
        value = indexed.get(_norm_key(alias))
        if value is not None and str(value).strip() != "":
            return str(value).strip()
    return default


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time.min)
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", text):
        try:
            # Excel serial date, adjusted for Excel's 1900 leap-year bug.
            serial = float(text)
            if 20000 <= serial <= 60000:
                return datetime.fromordinal(datetime(1899, 12, 30).toordinal() + int(serial))
        except ValueError:
            pass
    text = text.replace("T", " ").replace("Z", "")
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y",
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%d-%m-%Y",
    ):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _date_matches(dt: datetime | None, target: date) -> bool:
    return bool(dt and dt.date() == target)


def _service_area_for_sto(sto: str) -> str:
    sto = _norm_text(sto)
    return "SA PALANGKARAYA" if sto in PALANGKARAYA_STO else "SA MUARA TEWEH"


def _split_technicians(name_text: str) -> list[str]:
    clean = str(name_text or "").strip()
    if not clean:
        return ["TIDAK TERISI"]
    parts = re.split(r"\s*(?:\||;|/|,|\+)\s*", clean)
    result = [_norm_text(part) for part in parts if part.strip()]
    return result or ["TIDAK TERISI"]


def _trend_bucket(dt: datetime | None) -> str | None:
    if not dt:
        return None
    minutes = dt.hour * 60 + dt.minute
    for label in TREND_BUCKETS:
        hour, minute = [int(part) for part in label.split(":", 1)]
        if minutes <= hour * 60 + minute:
            return label
    return TREND_BUCKETS[-1]


def _is_filtered_value(value: str, expected: str) -> bool:
    if not value:
        return True
    return _norm_text(value) == _norm_text(expected)


def _order_record(row: Any) -> dict[str, Any]:
    obj = _row_object(row)
    indexed = _indexed(obj)
    sto = _norm_text(_pick(indexed, "sto")) or "UNKNOWN"
    key = _pick(indexed, "key")
    fallback_key = f"ROW-{row.get('id', '')}" if isinstance(row, dict) else ""
    status = _norm_text(_pick(indexed, "status"))
    transaction = _norm_text(_pick(indexed, "transaction"))
    product = _norm_text(_pick(indexed, "product"))
    re_at = _parse_datetime(_pick(indexed, "re_date"))
    ps_at = _parse_datetime(_pick(indexed, "ps_date")) or re_at
    manja = _norm_text(_pick(indexed, "manja")) or "LEWAT MANJA"
    if manja not in MANJA_COLUMNS:
        manja = "LEWAT MANJA" if "LEWAT" in manja else manja
    return {
        "key": key or fallback_key,
        "transaction": transaction,
        "product": product,
        "status": status,
        "sto": sto,
        "area": _pick(indexed, "area") or sto,
        "service_area": _service_area_for_sto(sto),
        "re_at": re_at,
        "ps_at": ps_at,
        "technician": _pick(indexed, "technician"),
        "technician_nik": _pick(indexed, "technician_nik"),
        "manja": manja if manja in MANJA_COLUMNS else "LEWAT MANJA",
        "group": _norm_text(_pick(indexed, "group")),
        "error": _norm_text(_pick(indexed, "error")) or "-",
        "raw": obj,
    }


def build_bima_kpro_report(
    bima_rows: list[dict[str, Any]],
    kpro_rows: list[dict[str, Any]],
    *,
    report_date: date | datetime | str | None = None,
    target_rate: float = 0.85,
    transaction: str = "NEW SALES",
    product: str = "INDIHOME",
) -> dict[str, Any]:
    if isinstance(report_date, datetime):
        target = report_date.date()
    elif isinstance(report_date, date):
        target = report_date
    elif report_date:
        parsed = _parse_datetime(report_date)
        target = parsed.date() if parsed else date.today()
    else:
        target = date.today()

    bima_records = [_order_record(row) for row in bima_rows]
    kpro_records = [_order_record(row) for row in kpro_rows]

    filtered = [
        rec
        for rec in bima_records
        if _is_filtered_value(rec["transaction"], transaction)
        and _is_filtered_value(rec["product"], product)
        and rec["service_area"] in {"SA PALANGKARAYA", "SA MUARA TEWEH"}
    ]

    re_records = [rec for rec in filtered if _date_matches(rec["re_at"], target)]
    ps_records = [rec for rec in filtered if rec["status"] == "COMPWORK" and _date_matches(rec["ps_at"], target)]
    issue_records = [
        rec
        for rec in filtered
        if rec["status"] in {"WORKFAIL", "CANCLWORK"} and (_date_matches(rec["re_at"], target) or _date_matches(rec["ps_at"], target))
    ]

    progress_map: dict[tuple[str, str], dict[str, Any]] = {}
    for sto in STO_ORDER:
        service_area = _service_area_for_sto(sto)
        progress_map[(service_area, sto)] = {
            "service_area": service_area,
            "sto": sto,
            "re": 0,
            "ps_bima": 0,
            "koreksi": 0,
            "ps_efektif": 0,
            "target_ps": 0,
            "gap": 0,
            "ach": 0.0,
            "startwork": 0,
            "workfail": 0,
            "cancel": 0,
        }

    for rec in re_records:
        row = progress_map.setdefault((rec["service_area"], rec["sto"]), {"service_area": rec["service_area"], "sto": rec["sto"]})
        row["re"] = row.get("re", 0) + 1
        if rec["status"] == "STARTWORK":
            row["startwork"] = row.get("startwork", 0) + 1
        elif rec["status"] == "WORKFAIL":
            row["workfail"] = row.get("workfail", 0) + 1
        elif rec["status"] == "CANCLWORK":
            row["cancel"] = row.get("cancel", 0) + 1

    for rec in ps_records:
        row = progress_map.setdefault((rec["service_area"], rec["sto"]), {"service_area": rec["service_area"], "sto": rec["sto"]})
        row["ps_bima"] = row.get("ps_bima", 0) + 1

    progress_rows = []
    area_totals: dict[str, dict[str, Any]] = defaultdict(lambda: {"re": 0, "ps_bima": 0, "koreksi": 0, "ps_efektif": 0, "target_ps": 0, "gap": 0, "startwork": 0, "workfail": 0, "cancel": 0})
    for sto in STO_ORDER:
        row = progress_map[(_service_area_for_sto(sto), sto)]
        row["ps_efektif"] = row.get("ps_bima", 0) + row.get("koreksi", 0)
        row["target_ps"] = math.ceil(row.get("re", 0) * target_rate)
        row["gap"] = max(0, row["target_ps"] - row["ps_efektif"])
        row["ach"] = (row["ps_efektif"] / row["re"] * 100) if row["re"] else 0.0
        if row["re"] or row["ps_bima"] or row["startwork"] or row["workfail"] or row["cancel"]:
            progress_rows.append(row)
        total = area_totals[row["service_area"]]
        for key in ("re", "ps_bima", "koreksi", "ps_efektif", "target_ps", "gap", "startwork", "workfail", "cancel"):
            total[key] += row.get(key, 0)

    progress_sections = []
    for service_area in ("SA MUARA TEWEH", "SA PALANGKARAYA"):
        rows = [row for row in progress_rows if row["service_area"] == service_area]
        total = dict(area_totals[service_area])
        total.update({"service_area": service_area, "sto": "TOTAL", "ach": (total["ps_efektif"] / total["re"] * 100) if total["re"] else 0.0})
        progress_sections.append({"service_area": service_area, "rows": rows, "total": total})

    grand = {"re": sum(t["re"] for t in area_totals.values()), "ps_bima": sum(t["ps_bima"] for t in area_totals.values())}
    grand["target_ps"] = math.ceil(grand["re"] * target_rate)
    grand["gap"] = max(0, grand["target_ps"] - grand["ps_bima"])
    grand["ach"] = (grand["ps_bima"] / grand["re"] * 100) if grand["re"] else 0.0

    trend = []
    for label in TREND_BUCKETS:
        re_count = sum(1 for rec in re_records if _trend_bucket(rec["re_at"]) and TREND_BUCKETS.index(_trend_bucket(rec["re_at"])) <= TREND_BUCKETS.index(label))
        ps_count = sum(1 for rec in ps_records if _trend_bucket(rec["ps_at"]) and TREND_BUCKETS.index(_trend_bucket(rec["ps_at"])) <= TREND_BUCKETS.index(label))
        trend.append({"bucket": label, "re": re_count, "ps": ps_count, "target": math.ceil(re_count * target_rate)})

    manja_counter: dict[tuple[str, str, str], Counter[str]] = defaultdict(Counter)
    for rec in re_records:
        manja_counter[(rec["service_area"], rec["sto"], rec["area"])][rec["manja"]] += 1
    manja_rows = []
    for (service_area, sto, area), counts in sorted(manja_counter.items(), key=lambda item: (item[0][0], STO_ORDER.index(item[0][1]) if item[0][1] in STO_ORDER else 99, item[0][2])):
        total = sum(counts.values())
        if total:
            manja_rows.append({"service_area": service_area, "sto": sto, "area": area, "counts": {col: counts.get(col, 0) for col in MANJA_COLUMNS}, "total": total})

    kendala_counter: Counter[tuple[str, str, str, str]] = Counter()
    for rec in issue_records:
        grup = "KENDALA PELANGGAN" if "PLGN" in rec["error"] or "PELANGGAN" in rec["group"] else "KENDALA TEKNIK"
        kendala_counter[(rec["service_area"], rec["sto"], grup, rec["error"])] += 1
    kendala_rows = [
        {"service_area": service_area, "sto": sto, "grup": grup, "kendala": kendala, "total": total}
        for (service_area, sto, grup, kendala), total in kendala_counter.most_common()
        if total
    ]

    bima_keys = {rec["key"] for rec in bima_records if rec["key"]}
    kpro_keys = {rec["key"] for rec in kpro_records if rec["key"]}
    source_audit = {
        "bima_only": len(bima_keys - kpro_keys),
        "kpro_only": len(kpro_keys - bima_keys),
        "bima_kpro": len(bima_keys & kpro_keys),
    }

    productivity_full = Counter()
    productivity_shared = Counter()
    for rec in ps_records:
        technicians = _split_technicians(rec["technician"])
        share = 1 / max(1, len(technicians))
        for technician in technicians:
            productivity_full[technician] += 1
            productivity_shared[technician] += share
    productivity_rows = [
        {"technician": name, "full_count": int(count), "shared_credit": round(productivity_shared[name], 2)}
        for name, count in productivity_full.most_common(20)
    ]

    return {
        "date": target,
        "target_rate": target_rate,
        "transaction": transaction,
        "product": product,
        "summary": {
            "re": grand["re"],
            "ps_bima": grand["ps_bima"],
            "target_ps": grand["target_ps"],
            "gap": grand["gap"],
            "ach": grand["ach"],
            "startwork": sum(row.get("startwork", 0) for row in progress_rows),
            "workfail": sum(row.get("workfail", 0) for row in progress_rows),
            "cancel": sum(row.get("cancel", 0) for row in progress_rows),
            "kendala_total": sum(row["total"] for row in kendala_rows),
        },
        "progress_sections": progress_sections,
        "progress_total": grand,
        "trend": trend,
        "manja_rows": manja_rows,
        "kendala_rows": kendala_rows,
        "source_audit": source_audit,
        "productivity_rows": productivity_rows,
    }
