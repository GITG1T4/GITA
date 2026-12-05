from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo


LOCAL_TIMEZONE = ZoneInfo("Asia/Jakarta")
PALANGKARAYA_STO = {"PLK", "PYM", "KKN", "KRI", "KSO"}
STO_ORDER = ["AMP", "BNT", "PPS", "MTW", "KKP", "PRC", "TML", "KSO", "KRI", "PLK", "PYM", "KKN"]
MANJA_COLUMNS = ["H-", "HI", "H+", "H++", "H+++ DAN SETERUSNYA"]
RE_TIME_PERIODS = (
    ("DINI_HARI", "00:00-07:00", "Dini hari"),
    ("PAGI", "07:00-10:00", "Pagi"),
    ("SIANG", "10:00-15:00", "Siang"),
    ("SORE", "15:00-17:00", "Sore"),
    ("MALAM", "17:00-00:00", "Malam"),
)
MUARA_TEWEH_STO = ["AMP", "BNT", "PPS", "MTW", "KKP", "PRC", "TML"]
PALANGKARAYA_STO_ORDER = ["KSO", "KRI", "PLK", "PYM", "KKN"]
DASHBOARD_METRIC_KEYS = (
    "re_dini_hari",
    "re_pagi",
    "re_siang",
    "re_sore",
    "re_malam",
    "re_total",
    "manja_hminus",
    "manja_hi",
    "manja_plus",
    "manja_plusplus",
    "manja_plusplusplus",
    "manja_total",
    "wfm",
    "potensi_instcomp",
    "potensi_actcomp",
    "potensi_valstart",
    "potensi_valcomp",
    "potensi_total",
    "ps",
    "estimasi",
)
MANJA_METRIC_MAP = {
    "H-": "manja_hminus",
    "HI": "manja_hi",
    "H+": "manja_plus",
    "H++": "manja_plusplus",
    "H+++ DAN SETERUSNYA": "manja_plusplusplus",
}
POTENSI_STATUS_MAP = {
    "INSTCOMP": "potensi_instcomp",
    "ACTCOMP": "potensi_actcomp",
    "VALSTART": "potensi_valstart",
    "VALCOMP": "potensi_valcomp",
}


ALIASES = {
    "key": ["WONUM", "WO", "WORK ORDER", "SC ORDER", "SCORDER", "SCORDERNO", "ORDER CODE", "ORDER_ID"],
    "transaction": ["TRANSAKSI", "CRM TYPE", "CRM_TYPE", "JENIS ORDER", "ORDER TYPE", "TYPE"],
    "product": ["PRODUCT", "PRODUK", "PRODUCT NAME"],
    "odp": ["ODP", "ODP_NAME", "ODP NAME", "ODP_ID", "ODP ID"],
    "crm_order_type": ["CRM ORDER TYPE", "CRMORDERTYPE", "CRM_ORDER_TYPE"],
    "status": ["FINAL_STATUS", "FINAL STATUS", "STATUS", "STATUS_BIMA", "NEW STATUS", "ORDER STATUS", "STATUS ORDER"],
    "sto": ["STO", "STO2", "WORKZONE", "WORKZONEID", "WORKZONE ID"],
    "area": ["AREA", "AREA TIF", "AREA_TIF", "AREA NAME", "WORKZONE_NAME", "LOKASI"],
    "re_date": ["ORDER DATE", "TGL RE", "TGL_RE", "DATECREATED", "DATE CREATED", "CREATED DATE", "CREATED_AT", "START DATE"],
    "status_date": ["STATUS DATE", "STATUSDATE", "TGL STATUS", "TGL_STATUS", "TGL PS", "TGL_PS"],
    "ps_date": ["DATE MODIFIED", "LAST UPDATE", "UPDATED AT", "TGL UPDATE", "TGL_UPDATE", "LAST SYNC AT"],
    "schedule_date": ["TGL_MANJA", "TGL MANJA", "BOOKING DATE", "BOOKING_DATE", "BOOKINGDATE"],
    "technician": ["TEKNISI", "NAMA TEKNISI", "TECHNICIAN", "TECHNICIAN NAME", "CHIEF_NAME", "NAMA_TEKNISI"],
    "technician_nik": ["NIK", "NIK TEKNISI", "CHIEF_CODE", "TECHNICIAN_NIK"],
    "sc_order": ["SC ORDER NO/TRACK ID/CSRM NO", "SCORDERNO", "SC ORDER", "SC_ORDER", "SCORDER"],
    "track_order": ["TRACK ID", "CSRM NO", "TRACK ORDER", "TRACK_ORDER", "TRACKORDER", "ORDER CODE"],
    "customer": ["CUSTOMER NAME", "CUSTOMER_NAME", "NAMA PELANGGAN", "CUSTOMER"],
    "manja": ["HISTORI MANJA", "KATEGORI_MANJA", "KATEGORI MANJA"],
    "error": ["ERRORCODE", "ERROR CODE", "SUBERRORCODE", "SUB ERROR CODE", "KENDALA"],
    "suberrorcode": ["SUBERRORCODE", "SUB ERROR CODE", "SUB_ERROR_CODE"],
    "technician_note": ["CATATAN_TEKNISI", "CATATAN TEKNISI", "TECHNICIAN_NOTE", "TECHNICIAN NOTE"],
    "group": ["GROUP_STATUS", "GROUP STATUS", "STATUS_PROGRESS", "STATUS PROGRESS", "GROUPING"],
    "owner_group": ["OWNER GROUP", "OWNER_GROUP", "OWNERGROUP"],
    "measurement": ["MEASUREMENT", "MEASUREMENT RESULT", "HASIL UKUR", "HASIL PENGUKURAN", "RX POWER", "REDAMAN"],
    "engineer_memo": ["ENGINEER MEMO", "ENGINEER_MEMO", "MEMO ENGINEER", "MEMO", "NOTES", "CATATAN ENGINEER"],
    "evidence": ["EVIDENCE", "EVIDENCE URL", "EVIDENCE_URL", "PHOTO", "PHOTO URL", "FOTO", "FOTO URL", "ATTACHMENT"],
    "activity": ["DESCRIPTION", "ACTIVITY", "AKTIVITAS", "WORK ACTIVITY", "WORK_ACTIVITY", "TASK DESCRIPTION", "URAIAN"],
}


def _norm_key(value: Any) -> str:
    return _normalized_column_key(str(value or ""))


@lru_cache(maxsize=4096)
def _normalized_column_key(value: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "", value.upper())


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


def _parse_operational_datetime(value: Any, *, source: str) -> datetime | None:
    """Parse source timestamps into the operational WIB wall clock.

    WFM/BIMA and KPRO exports already store Date Created/Modified as operational
    wall-clock values.  They carry no timezone suffix, so interpreting BIMA as
    UTC would incorrectly add seven hours and move evening orders into the next
    report day's ``Dini Hari`` bucket.
    """
    parsed = _parse_datetime(value)
    if parsed is None:
        return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(LOCAL_TIMEZONE).replace(tzinfo=None)
    return parsed


def _date_matches(dt: datetime | None, target: date) -> bool:
    return bool(dt and dt.date() == target)


def _service_area_for_sto(sto: str) -> str:
    sto = _norm_text(sto)
    if sto in PALANGKARAYA_STO:
        return "SA PALANGKARAYA"
    if sto in set(MUARA_TEWEH_STO):
        return "SA MUARA TEWEH"
    return ""


def _order_prefix(value: Any) -> str:
    canonical_id = _norm_text(value)
    return next((prefix for prefix in ("PDA", "AO", "MO", "SC") if canonical_id.startswith(prefix)), "")


def _apply_order_classification(record: dict[str, Any]) -> None:
    """Derive auditable product and CRM flags while retaining original values."""
    prefix = _order_prefix(record.get("canonical_id"))
    raw_product = _norm_text(record.get("product"))
    raw_crm = _norm_text(record.get("crm_order_type"))
    effective_product = raw_product
    effective_crm = raw_crm
    product_inferred = False
    # Specific source activity is stronger evidence than a generic FBB owner group.
    activity_product = bool(re.fullmatch(r"(?:DELIVERY|TESTING)[\s_/-]+ORBIT", _norm_text(record.get("activity"))))
    if not effective_product and activity_product:
        effective_product = "ORBIT"
        product_inferred = True
        record["classification_product_source"] = "ACTIVITY_ORBIT"

    if prefix == "SC":
        effective_product = "INDIBIZ"
    elif prefix == "MO":
        effective_product = "INDIHOME"
        effective_crm = "MODIFY"
    elif prefix == "AO":
        effective_crm = "CREATE"
        # WFM/BIMA commonly leaves TRANSAKSI empty even though AO + CREATE is
        # the auditable equivalent of NEW SALES.  Without this fallback every
        # BIMA-only order disappears when the report uses its normal
        # transaction filter.
        if not _norm_text(record.get("transaction")):
            record["transaction"] = "NEW SALES"
        if not effective_product and "FBB FFM" in _norm_text(record.get("bima_owner_group")):
            effective_product = "INDIHOME"
            product_inferred = True
    elif prefix == "PDA":
        if not effective_product and "FBB FFM" in _norm_text(record.get("bima_owner_group")):
            effective_product = "INDIHOME"
            product_inferred = True

    record["order_prefix"] = prefix
    record["raw_product"] = raw_product
    record["raw_crm_order_type"] = raw_crm
    record["product"] = effective_product
    record["crm_order_type"] = effective_crm
    record["classification_product_inferred"] = product_inferred
    if prefix == "SC":
        record["order_category"] = "SC — INDIBIZ"
    elif prefix:
        parts = [prefix, "—", effective_product or "BELUM TERKLASIFIKASI"]
        if effective_crm:
            parts.append(effective_crm)
        record["order_category"] = " ".join(parts)
    else:
        record["order_category"] = ""


def _split_technicians(name_text: str) -> list[str]:
    clean = str(name_text or "").strip()
    if not clean:
        return ["TIDAK TERISI"]
    parts = re.split(r"\s*(?:\||;|/|,|\+)\s*", clean)
    result = [_norm_text(part) for part in parts if part.strip()]
    return result or ["TIDAK TERISI"]


def _re_period_key(dt: datetime | None) -> str | None:
    if not dt:
        return None
    minutes = dt.hour * 60 + dt.minute
    if minutes < 7 * 60:
        return "DINI_HARI"
    if minutes < 10 * 60:
        return "PAGI"
    if minutes < 15 * 60:
        return "SIANG"
    if minutes < 17 * 60:
        return "SORE"
    return "MALAM"


def _re_bucket(dt: datetime | None) -> str:
    if not dt:
        return "re_malam"
    period_key = _re_period_key(dt)
    if period_key == "DINI_HARI":
        return "re_dini_hari"
    if period_key == "PAGI":
        return "re_pagi"
    if period_key == "SIANG":
        return "re_siang"
    if period_key == "SORE":
        return "re_sore"
    return "re_malam"


def _manja_bucket(schedule_at: datetime | None, target: date) -> tuple[str, int]:
    """Return the business MANJA label and overdue age in days."""
    if schedule_at is None:
        return "", 0
    remaining = (schedule_at.date() - target).days
    if remaining < 0:
        return "H-", abs(remaining)
    if remaining == 0:
        return "HI", 0
    if remaining == 1:
        return "H+", 0
    if remaining == 2:
        return "H++", 0
    return "H+++ DAN SETERUSNYA", 0


def _percent(part: float, total: float) -> float:
    return (part / total * 100) if total else 0.0


def _datetime_stamp(value: datetime | None) -> float:
    if value is None:
        return float("-inf")
    try:
        return value.timestamp()
    except (OSError, OverflowError, ValueError):
        return float("-inf")


def _local_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=LOCAL_TIMEZONE)
    return value.astimezone(LOCAL_TIMEZONE)


def _source_freshness(records: list[dict[str, Any]], *, now: datetime | None = None) -> dict[str, Any]:
    latest = max(
        (record.get("imported_at") for record in records if record.get("imported_at")),
        key=_datetime_stamp,
        default=None,
    )
    if latest is None:
        return {
            "status": "UNKNOWN",
            "label": "Belum diketahui",
            "latest_at": None,
            "latest_text": "Belum ada",
            "age_minutes": None,
            "age_text": "-",
        }
    reference_stamp = _datetime_stamp(now or datetime.now(LOCAL_TIMEZONE))
    age_minutes = max(0, int((reference_stamp - _datetime_stamp(latest)) / 60))
    if age_minutes <= 60:
        status, label = "NORMAL", "Normal"
    elif age_minutes <= 120:
        status, label = "LATE", "Terlambat"
    else:
        status, label = "STALE", "Stale"
    return {
        "status": status,
        "label": label,
        "latest_at": _local_datetime(latest),
        "latest_text": _local_datetime(latest).strftime("%d/%m/%Y %H:%M"),
        "age_minutes": age_minutes,
        "age_text": f"{age_minutes} menit",
    }


def _apply_source_status(
    records: list[dict[str, Any]],
    source_freshness: dict[str, dict[str, Any]],
) -> None:
    bima_status = source_freshness.get("BIMA", {}).get("status")
    kpro_status = source_freshness.get("KPRO", {}).get("status")
    for record in records:
        source = record.get("source")
        if source == "BIMA+KPRO":
            if bima_status == "UNKNOWN" and kpro_status == "UNKNOWN":
                record["source_status"] = "BIMA+KPRO"
            elif bima_status == "STALE" and kpro_status in {"NORMAL", "LATE"}:
                record["source_status"] = "BIMA STALE · KPRO aktif"
            elif kpro_status == "STALE" and bima_status in {"NORMAL", "LATE"}:
                record["source_status"] = "KPRO STALE · BIMA aktif"
            elif record.get("operational_source") == "KPRO":
                record["source_status"] = "BIMA+KPRO · KPRO terbaru"
            elif record.get("operational_source") == "BIMA":
                record["source_status"] = "BIMA+KPRO · BIMA terbaru"
            else:
                record["source_status"] = "BIMA+KPRO"
        elif source in {"BIMA", "KPRO"}:
            state = source_freshness.get(source, {}).get("status")
            record["source_status"] = f"{source} · {state}" if state in {"LATE", "STALE"} else source


def _empty_dashboard_metric(label: str, *, level: int = 0, row_type: str = "data") -> dict[str, Any]:
    row = {"label": label, "level": level, "row_type": row_type, "service_area": "", "sto": "", "area": ""}
    for key in DASHBOARD_METRIC_KEYS:
        row[key] = 0
    row["ps_re_pct"] = 0.0
    row["estimasi_pct"] = 0.0
    row["ps_estimasi_pct"] = 0.0
    return row


def _add_dashboard_metric(target: dict[str, Any], source: dict[str, Any]) -> None:
    for key in DASHBOARD_METRIC_KEYS:
        target[key] = target.get(key, 0) + source.get(key, 0)


def _finalize_dashboard_metric(row: dict[str, Any]) -> dict[str, Any]:
    row["manja_total"] = (
        row.get("manja_hminus", 0)
        + row.get("manja_hi", 0)
        + row.get("manja_plus", 0)
        + row.get("manja_plusplus", 0)
        + row.get("manja_plusplusplus", 0)
    )
    row["potensi_total"] = (
        row.get("potensi_instcomp", 0)
        + row.get("potensi_actcomp", 0)
        + row.get("potensi_valstart", 0)
        + row.get("potensi_valcomp", 0)
    )
    row["estimasi"] = row.get("ps", 0) + row.get("potensi_total", 0)
    row["ps_re_pct"] = _percent(row.get("ps", 0), row.get("re_total", 0))
    row["estimasi_pct"] = _percent(row.get("estimasi", 0), row.get("re_total", 0))
    row["ps_estimasi_pct"] = _percent(row.get("ps", 0), row.get("estimasi", 0))
    return row


def _build_dashboard_view(
    re_records: list[dict[str, Any]],
    ps_records: list[dict[str, Any]],
    issue_records: list[dict[str, Any]],
    potential_records: list[dict[str, Any]],
    *,
    target: date,
    target_rate: float,
) -> dict[str, Any]:
    sto_metrics: dict[str, dict[str, Any]] = {}
    for sto in STO_ORDER:
        metric = _empty_dashboard_metric(sto, level=4, row_type="sto")
        metric["service_area"] = _service_area_for_sto(sto)
        metric["sto"] = sto
        sto_metrics[sto] = metric

    for rec in re_records:
        sto = rec.get("sto") or "UNKNOWN"
        metric = sto_metrics.setdefault(sto, _empty_dashboard_metric(sto, level=4, row_type="sto"))
        metric["service_area"] = rec.get("service_area") or _service_area_for_sto(sto)
        metric["sto"] = sto
        metric["area"] = rec.get("area") or metric.get("area") or "-"
        metric["re_total"] += 1
        metric[_re_bucket(rec.get("re_at"))] += 1
        manja_key = MANJA_METRIC_MAP.get(rec.get("manja"))
        if manja_key:
            metric[manja_key] += 1

    # POTENSI is the current active backlog, independent of status-change date.
    for rec in potential_records:
        sto = rec.get("sto") or "UNKNOWN"
        metric = sto_metrics.setdefault(sto, _empty_dashboard_metric(sto, level=4, row_type="sto"))
        metric["service_area"] = rec.get("service_area") or _service_area_for_sto(sto)
        metric["sto"] = sto
        metric["area"] = rec.get("area") or metric.get("area") or "-"
        status = rec.get("status") or ""
        if status in POTENSI_STATUS_MAP:
            metric[POTENSI_STATUS_MAP[status]] += 1

    for rec in issue_records:
        sto = rec.get("sto") or "UNKNOWN"
        metric = sto_metrics.setdefault(sto, _empty_dashboard_metric(sto, level=4, row_type="sto"))
        metric["service_area"] = rec.get("service_area") or _service_area_for_sto(sto)
        metric["sto"] = sto
        metric["area"] = rec.get("area") or metric.get("area") or "-"
        metric["wfm"] += 1

    for rec in ps_records:
        sto = rec.get("sto") or "UNKNOWN"
        metric = sto_metrics.setdefault(sto, _empty_dashboard_metric(sto, level=4, row_type="sto"))
        metric["service_area"] = rec.get("service_area") or _service_area_for_sto(sto)
        metric["sto"] = sto
        metric["area"] = rec.get("area") or metric.get("area") or "-"
        metric["ps"] += 1

    for metric in sto_metrics.values():
        _finalize_dashboard_metric(metric)

    def make_total(label: str, source_rows: list[dict[str, Any]], *, level: int, row_type: str) -> dict[str, Any]:
        metric = _empty_dashboard_metric(label, level=level, row_type=row_type)
        for source in source_rows:
            _add_dashboard_metric(metric, source)
        return _finalize_dashboard_metric(metric)

    muara_rows = [sto_metrics[sto] for sto in MUARA_TEWEH_STO if sto in sto_metrics]
    palangka_rows = [sto_metrics[sto] for sto in PALANGKARAYA_STO_ORDER if sto in sto_metrics]

    muara_total = make_total("TOTAL SA MUARA TEWEH", muara_rows, level=0, row_type="service-total")
    palangka_total = make_total("TOTAL SA PALANGKARAYA", palangka_rows, level=0, row_type="service-total")
    muara_total["service_area"] = "SA MUARA TEWEH"
    palangka_total["service_area"] = "SA PALANGKARAYA"
    branch_total = make_total("BRANCH PALANGKARAYA", [palangka_total, muara_total], level=0, row_type="branch-total")

    rows = [
        _empty_dashboard_metric("SA PALANGKARAYA", row_type="section"),
        *palangka_rows,
        palangka_total,
        _empty_dashboard_metric("SA MUARA TEWEH", row_type="section"),
        *muara_rows,
        muara_total,
        branch_total,
    ]
    for row in rows:
        if row.get("row_type") == "section":
            continue
        row["target_ps"] = math.ceil(row.get("re_total", 0) * target_rate)
        row["gap_ps"] = max(0, row["target_ps"] - row.get("ps", 0))

    cards = [
        {
            "title": "RE HI",
            "value": branch_total["re_total"],
            "accent": "orange",
            "subtitle": "Total order RE hari ini",
            "parts": [
                {"label": "Dini hari", "value": branch_total["re_dini_hari"], "percent": _percent(branch_total["re_dini_hari"], branch_total["re_total"])},
                {"label": "Pagi", "value": branch_total["re_pagi"], "percent": _percent(branch_total["re_pagi"], branch_total["re_total"])},
                {"label": "Siang", "value": branch_total["re_siang"], "percent": _percent(branch_total["re_siang"], branch_total["re_total"])},
                {"label": "Sore", "value": branch_total["re_sore"], "percent": _percent(branch_total["re_sore"], branch_total["re_total"])},
                {"label": "Malam", "value": branch_total["re_malam"], "percent": _percent(branch_total["re_malam"], branch_total["re_total"])},
            ],
        },
        {
            "title": "MANJA",
            "value": branch_total["manja_total"],
            "accent": "red",
            "subtitle": "Distribusi histori manja",
            "parts": [
                {"label": "H-", "value": branch_total["manja_hminus"], "percent": _percent(branch_total["manja_hminus"], branch_total["manja_total"])},
                {"label": "HI", "value": branch_total["manja_hi"], "percent": _percent(branch_total["manja_hi"], branch_total["manja_total"])},
                {"label": "H+ dst", "value": branch_total["manja_plus"] + branch_total["manja_plusplus"] + branch_total["manja_plusplusplus"], "percent": _percent(branch_total["manja_plus"] + branch_total["manja_plusplus"] + branch_total["manja_plusplusplus"], branch_total["manja_total"])},
            ],
        },
        {"title": "WFM KENDALA", "value": branch_total["wfm"], "accent": "red", "subtitle": "CANCLWORK + WORKFAIL", "percent": _percent(branch_total["wfm"], branch_total["re_total"])},
        {"title": "POTENSI", "value": branch_total["potensi_total"], "accent": "blue", "subtitle": "INSTCOMP + ACTCOMP + VALSTART + VALCOMP · aktif lintas tanggal", "percent": _percent(branch_total["potensi_total"], branch_total["re_total"])},
        {"title": "PS HI", "value": branch_total["ps"], "accent": "green", "subtitle": "COMPWORK pada tanggal terpilih", "percent": branch_total["ps_re_pct"]},
        {"title": "ESTIMASI", "value": branch_total["estimasi"], "accent": "purple", "subtitle": "PS HI + potensi", "percent": branch_total["estimasi_pct"]},
        {"title": "PS/RE", "value": branch_total["ps_re_pct"], "value_suffix": "%", "accent": "green", "subtitle": "PS HI dibagi RE HI", "percent": branch_total["ps_re_pct"]},
    ]
    now_label = datetime.now().strftime("%Y-%m-%d %H:%M:%S WIB")
    return {
        "cards": cards,
        "rows": rows,
        "totals": branch_total,
        "updated_regions": [{"name": "BRANCH PALANGKARAYA", "timestamp": now_label}],
    }


def _filter_values(expected: Any) -> set[str]:
    values = expected if isinstance(expected, (list, tuple, set)) else [expected]
    normalized = {_norm_text(item) for item in values if _norm_text(item)}
    return normalized or {"ALL"}


def _is_filtered_value(value: str, expected: Any) -> bool:
    selected = _filter_values(expected)
    if not value or "ALL" in selected:
        return True
    return _norm_text(value) in selected


def _is_strict_filtered_value(value: str, expected: Any) -> bool:
    selected = _filter_values(expected)
    if "ALL" in selected:
        return True
    return bool(value) and _norm_text(value) in selected


def _canonical_order_id(*values: Any) -> str:
    """Replicate the sheet rule: take the value between the first '-' and '_' ."""
    clean_values = [str(value or "").strip() for value in values if str(value or "").strip()]
    for value in clean_values:
        start = value.find("-")
        end = value.find("_", start + 1) if start >= 0 else -1
        if start >= 0 and end > start + 1:
            candidate = _norm_key(value[start + 1 : end])
            if candidate:
                return candidate
    for value in clean_values:
        candidate = _norm_key(value)
        if candidate:
            return candidate
    return ""


def _odp_key(value: Any) -> str:
    """Return the ODC-level mapping key used by the operational master.

    Raw sources use several equivalent forms (ODP-KRI-FB/013, ODC-KRI-FB,
    KRI-FB).  The Google Sheet and PostgreSQL master identify the area at the
    KRI-FB level, so retaining the port suffix makes almost every lookup miss.
    """
    text = _norm_text(value).split(" ", 1)[0]
    text = re.sub(r"[^A-Z0-9/-]+", "", text)
    text = re.sub(r"^(?:ODP|ODC)-", "", text)
    return text.split("/", 1)[0]


def _sto_from_odp(value: Any) -> str:
    match = re.match(r"^([A-Z0-9]+)-", _odp_key(value))
    return match.group(1) if match else ""


def _order_record(row: Any, *, source: str, fallback_index: int) -> dict[str, Any]:
    obj = _row_object(row)
    indexed = _indexed(obj)
    sto = _norm_text(_pick(indexed, "sto")) or "UNKNOWN"
    key = _pick(indexed, "key")
    fallback_id = row.get("id") if isinstance(row, dict) else None
    fallback_key = f"ROW-{fallback_id if fallback_id not in (None, '') else fallback_index}"
    status = _norm_text(_pick(indexed, "status"))
    transaction = _norm_text(_pick(indexed, "transaction"))
    product = _norm_text(_pick(indexed, "product"))
    odp = _pick(indexed, "odp")
    suberrorcode = _pick(indexed, "suberrorcode")
    technician_note = _pick(indexed, "technician_note")
    integration = _norm_text(row.get("integration")) if isinstance(row, dict) else ""
    # Persisted integration rows carry their real integration name.  Direct
    # dictionaries (used by imports/tests) are already treated as local wall
    # clock values for backward compatibility.
    timestamp_source = integration
    re_at = _parse_operational_datetime(_pick(indexed, "re_date"), source=timestamp_source)
    # WFM Date Modified / Status Date is already emitted in operational wall
    # clock time, unlike Date Created.  Shifting it again would overcount PS on
    # the next WIB date.
    status_at = _parse_operational_datetime(_pick(indexed, "status_date"), source=timestamp_source)
    modified_at = _parse_operational_datetime(_pick(indexed, "ps_date"), source=timestamp_source)
    # Imported-at only describes snapshot freshness.  A completed order must
    # retain the status event time supplied by BIMA/KPRO.
    ps_at = (status_at or modified_at or re_at) if status == "COMPWORK" else (modified_at or re_at)
    schedule_at = _parse_datetime(_pick(indexed, "schedule_date"))
    sc_order = _pick(indexed, "sc_order")
    track_order = _pick(indexed, "track_order")
    work_order_no = _norm_text(key)
    canonical_id = _canonical_order_id(sc_order, track_order, work_order_no)
    imported_at = _parse_datetime(row.get("imported_at")) if isinstance(row, dict) else None
    return {
        "key": canonical_id or f"{source}-{fallback_key}",
        "canonical_id": canonical_id or f"{source}-{fallback_key}",
        "work_order_no": work_order_no,
        "source": source,
        "source_status": source,
        "operational_source": source,
        "transaction": transaction,
        "product": product,
        "bima_product": product if source == "BIMA" else "",
        "kpro_product": product if source == "KPRO" else "",
        "owner_group": _norm_text(_pick(indexed, "owner_group")),
        "bima_owner_group": _norm_text(_pick(indexed, "owner_group")) if source == "BIMA" else "",
        "odp": odp,
        "kpro_odp": odp if source == "KPRO" else "",
        "crm_order_type": _norm_text(_pick(indexed, "crm_order_type")),
        "kpro_crm_order_type": _norm_text(_pick(indexed, "crm_order_type")) if source == "KPRO" else "",
        "status": status,
        "bima_status": status if source == "BIMA" else "",
        "kpro_status": status if source == "KPRO" else "",
        "sto": sto,
        "area": _pick(indexed, "area") or sto,
        "service_area": _service_area_for_sto(sto),
        "re_at": re_at,
        "ps_at": ps_at,
        "status_at": status_at or modified_at,
        "bima_status_at": (status_at or modified_at) if source == "BIMA" else None,
        "kpro_status_at": (status_at or modified_at) if source == "KPRO" else None,
        "modified_at": modified_at,
        "technician": _pick(indexed, "technician"),
        "technician_nik": _pick(indexed, "technician_nik"),
        "sc_order": sc_order,
        "track_order": track_order,
        "customer": _pick(indexed, "customer"),
        "schedule_at": schedule_at,
        "manja": "",
        "overdue_days": 0,
        "group": _norm_text(_pick(indexed, "group")),
        "error": _norm_text(_pick(indexed, "error")) or "-",
        "kpro_suberrorcode": _norm_text(suberrorcode) if source == "KPRO" else "",
        "kpro_technician_note": str(technician_note or "").strip() if source == "KPRO" else "",
        "measurement": str(_pick(indexed, "measurement") or "").strip(),
        "engineer_memo": str(_pick(indexed, "engineer_memo") or "").strip(),
        "evidence": str(_pick(indexed, "evidence") or "").strip(),
        "activity": str(_pick(indexed, "activity") or "").strip(),
        "imported_at": imported_at,
        "fallback_index": fallback_index,
        "data_conflicts": [],
        "raw": obj,
    }


def _dedupe_source_records(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    latest: dict[str, dict[str, Any]] = {}

    def related_work_orders(*items: dict[str, Any]) -> list[str]:
        values: list[str] = []
        for item in items:
            values.extend(str(value or "").strip() for value in item.get("related_work_orders", []))
            values.append(str(item.get("work_order_no") or "").strip())
        return list(dict.fromkeys(value for value in values if value))

    def recency(record: dict[str, Any]) -> tuple[float, float, float, int]:
        def stamp(value: datetime | None) -> float:
            if value is None:
                return float("-inf")
            try:
                return value.timestamp()
            except (OSError, OverflowError, ValueError):
                return float("-inf")
        return (
            stamp(record.get("ps_at")),
            stamp(record.get("re_at")),
            stamp(record.get("imported_at")),
            int(record.get("fallback_index") or 0),
        )

    for record in records:
        key = record["canonical_id"]
        current = latest.get(key)
        if current is None:
            selected = dict(record)
            selected["related_work_orders"] = related_work_orders(record)
            latest[key] = selected
            continue
        aliases = related_work_orders(current, record)
        if recency(record) >= recency(current):
            selected = dict(record)
            selected["related_work_orders"] = aliases
            latest[key] = selected
        else:
            current["related_work_orders"] = aliases
    return list(latest.values()), len(records) - len(latest)


def _merge_source_records(
    bima_records: list[dict[str, Any]],
    kpro_records: list[dict[str, Any]],
    *,
    bima_freshness: dict[str, Any] | None = None,
    kpro_freshness: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Merge sources while a usable BIMA snapshot owns operational fields.

    Imported-at describes snapshot freshness, not order chronology.  KPRO is
    therefore an operational fallback only while BIMA is stale or unavailable.
    """
    merged = {record["canonical_id"]: dict(record) for record in bima_records}
    fill_fields = (
        "work_order_no", "transaction", "product", "bima_product", "kpro_product", "owner_group", "bima_owner_group", "odp", "kpro_odp", "crm_order_type", "kpro_crm_order_type", "status", "bima_status", "kpro_status", "sto", "area",
        "service_area", "re_at", "ps_at", "status_at", "bima_status_at", "kpro_status_at", "modified_at", "schedule_at", "technician", "technician_nik",
        "sc_order", "track_order", "customer", "group", "error", "kpro_suberrorcode", "kpro_technician_note",
        "measurement", "engineer_memo", "evidence", "activity",
    )
    conflict_fields = ("transaction", "product", "crm_order_type", "status", "sto", "re_at", "status_at", "ps_at", "schedule_at", "customer")
    operational_fields = (
        "transaction", "product", "owner_group", "crm_order_type", "status", "sto", "area", "service_area",
        "re_at", "ps_at", "status_at", "modified_at", "schedule_at", "technician", "technician_nik", "group", "error",
        "measurement", "engineer_memo", "evidence", "activity",
    )
    for record in kpro_records:
        key = record["canonical_id"]
        current = merged.get(key)
        if current is None:
            merged[key] = dict(record)
            continue
        result = dict(current)
        result["related_work_orders"] = list(dict.fromkeys([
            *[str(value or "").strip() for value in current.get("related_work_orders", [])],
            str(current.get("work_order_no") or "").strip(),
            *[str(value or "").strip() for value in record.get("related_work_orders", [])],
            str(record.get("work_order_no") or "").strip(),
        ]))
        result["related_work_orders"] = [value for value in result["related_work_orders"] if value]
        result["source"] = "BIMA+KPRO"
        bima_state = str((bima_freshness or {}).get("status") or "UNKNOWN")
        kpro_state = str((kpro_freshness or {}).get("status") or "UNKNOWN")
        bima_usable = bima_state in {"NORMAL", "LATE"}
        kpro_usable = kpro_state in {"NORMAL", "LATE"}
        # Import timestamps are used only for display wording. They never
        # decide the canonical operational status.
        bima_stamp = _datetime_stamp(current.get("imported_at"))
        kpro_stamp = _datetime_stamp(record.get("imported_at"))
        kpro_is_newer = (not bima_usable) and kpro_usable
        freshness_known = bima_usable or kpro_usable
        result["operational_source"] = "KPRO" if kpro_is_newer else "BIMA"
        result["source_status"] = (
            "BIMA+KPRO · KPRO terbaru" if kpro_is_newer
            else "BIMA+KPRO · BIMA terbaru" if freshness_known and bima_stamp != kpro_stamp
            else "BIMA+KPRO"
        )
        conflicts = list(result.get("data_conflicts") or [])
        for field in conflict_fields:
            bima_value, kpro_value = result.get(field), record.get(field)
            if bima_value and kpro_value and _norm_text(bima_value) != _norm_text(kpro_value):
                conflicts.append(field)
        result["data_conflicts"] = sorted(set(conflicts))
        for field in fill_fields:
            if not result.get(field) and record.get(field):
                result[field] = record[field]
        if kpro_is_newer:
            for field in operational_fields:
                if record.get(field) not in (None, ""):
                    result[field] = record[field]
        result["imported_at"] = max(
            (value for value in (current.get("imported_at"), record.get("imported_at")) if value),
            key=_datetime_stamp,
            default=None,
        )
        merged[key] = result
    return list(merged.values())


def build_reporting_month_snapshot(
    bima_rows: list[Any],
    kpro_rows: list[Any],
    *,
    period_month: date,
    terminal_statuses: set[str] | None = None,
) -> dict[str, Any]:
    """Validate a month and prepare immutable source rows for manual FIXED approval."""
    month_start = date(period_month.year, period_month.month, 1)
    month_end = date(month_start.year + (1 if month_start.month == 12 else 0), 1 if month_start.month == 12 else month_start.month + 1, 1)
    terminal = {_norm_text(value) for value in (terminal_statuses or {"COMPWORK"})}
    bima_records, bima_removed = _dedupe_source_records(
        [_order_record(row, source="BIMA", fallback_index=index) for index, row in enumerate(bima_rows)]
    )
    kpro_records, kpro_removed = _dedupe_source_records(
        [_order_record(row, source="KPRO", fallback_index=index) for index, row in enumerate(kpro_rows)]
    )

    def in_month(record: dict[str, Any]) -> bool:
        value = record.get("re_at") or record.get("ps_at")
        return bool(value and month_start <= value.date() < month_end)

    month_bima = [record for record in bima_records if in_month(record)]
    month_kpro = [record for record in kpro_records if in_month(record)]
    merged = _merge_source_records(month_bima, month_kpro)
    status_counts: dict[str, int] = {}
    review_orders: list[dict[str, str]] = []
    for record in merged:
        status = _norm_text(record.get("status")) or "KOSONG"
        status_counts[status] = status_counts.get(status, 0) + 1
        if status not in terminal:
            review_orders.append(
                {
                    "canonical_id": str(record.get("canonical_id") or ""),
                    "status": status,
                    "source": str(record.get("source") or ""),
                    "service_area": str(record.get("service_area") or ""),
                    "sto": str(record.get("sto") or ""),
                }
            )
    snapshot_rows = [
        {"source": record["source"], "canonical_id": record["canonical_id"], "raw_object": record["raw"]}
        for record in [*month_bima, *month_kpro]
    ]
    validation = {
        "period_month": month_start.isoformat(),
        "eligible": bool(merged) and not review_orders,
        "terminal_statuses": sorted(terminal),
        "status_counts": dict(sorted(status_counts.items())),
        "review_count": len(review_orders),
        "review_orders": review_orders[:200],
        "conflicting_orders": sum(bool(record.get("data_conflicts")) for record in merged),
        "row_counts": {
            "bima": len(month_bima),
            "kpro": len(month_kpro),
            "canonical": len(merged),
            "bima_duplicates_removed": bima_removed,
            "kpro_duplicates_removed": kpro_removed,
        },
    }
    return {"validation": validation, "rows": snapshot_rows}


def build_bima_kpro_report(
    bima_rows: list[dict[str, Any]],
    kpro_rows: list[dict[str, Any]],
    *,
    kpro_mapping_rows: list[dict[str, Any]] | None = None,
    report_date: date | datetime | str | None = None,
    target_rate: float = 0.85,
    transaction: str | list[str] = "NEW SALES",
    product: str | list[str] = "INDIHOME",
    crm_order_type: str | list[str] = "ALL",
    order_category: str | list[str] = "ALL",
    kpi_scope: str = "BRANCH PALANGKARAYA",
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

    bima_records = [_order_record(row, source="BIMA", fallback_index=index) for index, row in enumerate(bima_rows)]
    kpro_records = [_order_record(row, source="KPRO", fallback_index=index) for index, row in enumerate(kpro_rows)]
    bima_records, bima_duplicates_removed = _dedupe_source_records(bima_records)
    kpro_records, kpro_duplicates_removed = _dedupe_source_records(kpro_records)
    source_freshness = {
        "BIMA": _source_freshness(bima_records),
        "KPRO": _source_freshness(kpro_records),
    }
    combined_records = _merge_source_records(
        bima_records,
        kpro_records,
        bima_freshness=source_freshness["BIMA"],
        kpro_freshness=source_freshness["KPRO"],
    )
    _apply_source_status(combined_records, source_freshness)

    for rec in combined_records:
        _apply_order_classification(rec)
        rec["manja"], rec["overdue_days"] = _manja_bucket(rec.get("schedule_at"), target)

    # A stale KPRO-only row may already have disappeared from a newer BIMA
    # snapshot. Keep it auditable, but do not let it inflate current SALDO/RE.
    quarantine_records = [
        rec for rec in combined_records
        if rec.get("source") == "KPRO"
        and source_freshness["BIMA"].get("status") in {"NORMAL", "LATE"}
        and source_freshness["KPRO"].get("status") == "STALE"
    ]
    quarantined_ids = {rec.get("canonical_id") for rec in quarantine_records}
    operational_records = [
        rec for rec in combined_records
        if rec.get("canonical_id") not in quarantined_ids
    ]

    scoped_records = [
        rec
        for rec in operational_records
        if rec["service_area"] in {"SA PALANGKARAYA", "SA MUARA TEWEH"}
    ]
    # Historical ENDSTATED_BRANCH rows enrich mapping only; live canonical
    # BIMA+KPRO records remain the sole SALDO WO population.
    mapping_by_order: dict[str, dict[str, Any]] = {}
    mapping_by_odp: dict[str, dict[str, Any]] = {}
    for mapped in kpro_mapping_rows or []:
        canonical_id = _canonical_order_id(mapped.get("sc_order"), mapped.get("wonum"))
        if canonical_id:
            mapping_by_order.setdefault(canonical_id, mapped)
        odp_key = _odp_key(mapped.get("odp"))
        if odp_key and (_norm_text(mapped.get("sto2")) or _norm_text(mapped.get("area"))):
            if _norm_text(mapped.get("transaksi")) == "ODC_MASTER":
                mapping_by_odp[odp_key] = mapped
            else:
                mapping_by_odp.setdefault(odp_key, mapped)

    # Resolve mapping once for every canonical record.  This keeps RE, PS,
    # productivity, dispatch and SALDO WO on the same AREA truth instead of
    # enriching SALDO only.  The sheet's own formula falls back to STO2 when
    # an ODC has no dedicated area row, therefore a known STO is not labelled
    # as "BELUM TERMAPPING".
    for rec in operational_records:
        odp = rec.get("kpro_odp") or rec.get("odp")
        mapped = mapping_by_odp.get(_odp_key(odp)) or mapping_by_order.get(rec.get("canonical_id"))
        if mapped:
            rec["branch"] = _norm_text(mapped.get("branch")) or rec.get("branch") or "BRANCH PALANGKARAYA"
            rec["sub_branch"] = _norm_text(mapped.get("sub_branch")) or rec.get("sub_branch")
            rec["sto"] = _norm_text(mapped.get("sto2")) or rec.get("sto")
            mapped_area = _norm_text(mapped.get("area"))
            raw_area = _norm_text(rec.get("area"))
            invalid_areas = {"", "UNKNOWN", "-", "BELUM TERMAPPING", "PAMASUKA"}
            mapped_area_valid = mapped_area not in invalid_areas and not re.fullmatch(r"AREA\s*\d+", mapped_area)
            raw_area_valid = raw_area not in invalid_areas and not re.fullmatch(r"AREA\s*\d+", raw_area)
            rec["area"] = (
                mapped_area if mapped_area_valid
                else raw_area if raw_area_valid
                else rec.get("sto") or "BELUM TERMAPPING"
            )
            rec["service_area"] = _norm_text(mapped.get("service_area")) or _service_area_for_sto(rec.get("sto"))
            rec["mapping_status"] = (
                "TERMAPPING" if mapped_area_valid else "TERMAPPING_FALLBACK_STO"
            )
            rec["mapping_source"] = "ODC_MASTER"
        else:
            raw_sto = _norm_text(rec.get("sto"))
            rec["sto"] = raw_sto if raw_sto not in {"", "UNKNOWN", "BELUM TERMAPPING", "-"} else (_sto_from_odp(odp) or "UNKNOWN")
            rec["service_area"] = rec.get("service_area") or _service_area_for_sto(rec["sto"]) or "BELUM TERMAPPING"
            raw_area = _norm_text(rec.get("area"))
            raw_area_valid = raw_area not in {"", "UNKNOWN", "-", "BELUM TERMAPPING", "PAMASUKA"} and not re.fullmatch(r"AREA\s*\d+", raw_area)
            rec["area"] = raw_area if raw_area_valid else (
                rec["sto"] if rec["sto"] != "UNKNOWN" else "BELUM TERMAPPING"
            )
            rec["mapping_status"] = "TERMAPPING_FALLBACK_STO" if rec["area"] != "BELUM TERMAPPING" else "BELUM TERMAPPING"
            rec["mapping_source"] = "RAW_OR_STO"

    saldo_wo_records: list[dict[str, Any]] = []
    for rec in operational_records:
        effective_product = rec.get("product") or rec.get("kpro_product") or rec.get("bima_product")
        product_inferred = bool(rec.get("classification_product_inferred"))
        if not effective_product and "FBB FFM" in _norm_text(rec.get("bima_owner_group")):
            effective_product = "INDIHOME"
            product_inferred = True
        if not (
            rec.get("order_prefix") in {"AO", "MO", "PDA", "SC"}
            and rec.get("status") == "STARTWORK"
            and _is_filtered_value(rec.get("transaction"), transaction)
            and _is_strict_filtered_value(effective_product, product)
            and _is_strict_filtered_value(rec.get("crm_order_type"), crm_order_type)
            and _is_strict_filtered_value(rec.get("order_category"), order_category)
        ):
            continue
        saldo_rec = dict(rec)
        saldo_rec["effective_product"] = effective_product
        saldo_rec["effective_product_inferred"] = product_inferred
        if saldo_rec.get("service_area") in {"SA PALANGKARAYA", "SA MUARA TEWEH", "BELUM TERMAPPING"}:
            saldo_wo_records.append(saldo_rec)
    product_options = sorted(
        {
            rec["product"]
            for rec in scoped_records
            if rec.get("order_prefix") in {"AO", "MO", "PDA", "SC"} and rec.get("product")
        }
    )
    crm_order_type_options = sorted({rec["crm_order_type"] for rec in scoped_records if rec.get("crm_order_type")})
    order_category_options = sorted({rec["order_category"] for rec in scoped_records if rec.get("order_category")})
    filtered = [
        rec
        for rec in scoped_records
        if _is_filtered_value(rec["transaction"], transaction)
        and (
            _is_strict_filtered_value(rec["product"], product)
            if rec.get("order_prefix") in {"AO", "MO", "PDA", "SC"}
            else _is_filtered_value(rec["product"], product)
        )
        and (
            _is_strict_filtered_value(rec["crm_order_type"], crm_order_type)
            if rec.get("order_prefix") in {"AO", "MO", "PDA", "SC"}
            else _is_filtered_value(rec["crm_order_type"], crm_order_type)
        )
        and _is_strict_filtered_value(rec["order_category"], order_category)
    ]

    re_records = [rec for rec in filtered if _date_matches(rec["re_at"], target)]
    ps_records = [rec for rec in filtered if rec["status"] == "COMPWORK" and _date_matches(rec["ps_at"], target)]
    issue_records = [
        rec
        for rec in filtered
        if rec["status"] in {"WORKFAIL", "CANCLWORK"} and _date_matches(rec.get("status_at"), target)
    ]
    potential_records = [
        rec
        for rec in filtered
        if rec["status"] in POTENSI_STATUS_MAP
    ]

    # Cakupan ini hanya untuk kartu KPI. Tabel laporan tetap menjadi rincian
    # Branch agar operator dapat membandingkan kedua SA pada halaman yang sama.
    requested_kpi_scope = _norm_text(kpi_scope)
    kpi_scope_service_area = requested_kpi_scope if requested_kpi_scope in {"SA PALANGKARAYA", "SA MUARA TEWEH"} else ""
    kpi_scope_label = kpi_scope_service_area or "BRANCH PALANGKARAYA"

    def kpi_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not kpi_scope_service_area:
            return records
        return [rec for rec in records if rec.get("service_area") == kpi_scope_service_area]

    kpi_re_records = kpi_records(re_records)
    kpi_ps_records = kpi_records(ps_records)
    kpi_issue_records = kpi_records(issue_records)
    kpi_potential_records = kpi_records(potential_records)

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

    for rec in issue_records:
        row = progress_map.setdefault((rec["service_area"], rec["sto"]), {"service_area": rec["service_area"], "sto": rec["sto"]})
        if rec["status"] == "WORKFAIL":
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

    trend_sections = []
    period_keys = [period[0] for period in RE_TIME_PERIODS]
    for service_area, stos in (
        ("SA MUARA TEWEH", MUARA_TEWEH_STO),
        ("SA PALANGKARAYA", PALANGKARAYA_STO_ORDER),
    ):
        rows = []
        sto_totals = {sto: 0 for sto in stos}
        for period_key, period_range, period_label in RE_TIME_PERIODS:
            sto_counts = {
                sto: sum(
                    1
                    for rec in re_records
                    if rec.get("service_area") == service_area
                    and rec.get("sto") == sto
                    and _re_period_key(rec.get("re_at")) == period_key
                )
                for sto in stos
            }
            for sto, count in sto_counts.items():
                sto_totals[sto] += count
            rows.append(
                {
                    "key": period_key,
                    "range": period_range,
                    "label": period_label,
                    "sto_counts": sto_counts,
                    "total": sum(sto_counts.values()),
                }
            )
        trend_sections.append(
            {
                "service_area": service_area,
                "stos": list(stos),
                "rows": rows,
                "sto_totals": sto_totals,
                "total": sum(sto_totals.values()),
            }
        )

    trend_branch = []
    for period_key, period_range, period_label in RE_TIME_PERIODS:
        area_counts = {
            section["service_area"]: next(row["total"] for row in section["rows"] if row["key"] == period_key)
            for section in trend_sections
        }
        total = sum(area_counts.values())
        trend_branch.append(
            {
                "key": period_key,
                "range": period_range,
                "label": period_label,
                "area_counts": area_counts,
                "total": total,
                "percent": _percent(total, len(re_records)),
            }
        )

    manja_counter: dict[tuple[str, str, str], Counter[str]] = defaultdict(Counter)
    for rec in re_records:
        if rec["manja"]:
            manja_counter[(rec["service_area"], rec["sto"], rec["area"])][rec["manja"]] += 1
    manja_rows = []
    for (service_area, sto, area), counts in sorted(manja_counter.items(), key=lambda item: (item[0][0], STO_ORDER.index(item[0][1]) if item[0][1] in STO_ORDER else 99, item[0][2])):
        total = sum(counts.values())
        if total:
            manja_rows.append({"service_area": service_area, "sto": sto, "area": area, "counts": {col: counts.get(col, 0) for col in MANJA_COLUMNS}, "total": total})

    overdue_age = {"1-3 hari": 0, "4-7 hari": 0, ">7 hari": 0}
    for rec in saldo_wo_records:
        days = int(rec.get("overdue_days") or 0)
        if 1 <= days <= 3:
            overdue_age["1-3 hari"] += 1
        elif 4 <= days <= 7:
            overdue_age["4-7 hari"] += 1
        elif days > 7:
            overdue_age[">7 hari"] += 1

    kendala_rows = []
    for rec in issue_records:
        grup = "KENDALA PELANGGAN" if "PLGN" in rec["error"] or "PELANGGAN" in rec["group"] else "KENDALA TEKNIK"
        kendala_rows.append({
            "canonical_id": rec.get("canonical_id") or rec.get("key") or "-",
            "service_area": rec["service_area"],
            "sto": rec["sto"],
            "final_status": rec["status"],
            "grup": grup,
            "kendala": rec["error"],
            "suberrorcode": rec.get("kpro_suberrorcode") or "-",
            "catatan_teknisi": rec.get("kpro_technician_note") or "-",
        })
    kendala_rows.sort(key=lambda row: (row["service_area"], row["sto"], row["canonical_id"]))

    preferred_statuses = (
        "ACTCOMP", "COMPLETE", "COMPWORK", "INSTCOMP",
        "STARTWORK", "VALCOMP", "VALSTART", "WORKFAIL", "CANCLWORK",
    )
    present_statuses = {_norm_text(rec.get("status")) or "KOSONG" for rec in re_records}
    final_status_columns = [
        status for status in preferred_statuses if status in present_statuses
    ] + sorted(present_statuses - set(preferred_statuses))

    preferred_activities = (
        "FIELD VALIDATION", "INSTALL ONT", "ODP VALIDATION",
        "PULL DROP CORE", "TESTING SERVICE BROADBAND",
    )
    present_activities = {_norm_text(rec.get("activity")) for rec in re_records if _norm_text(rec.get("activity"))}
    activity_columns = [
        activity for activity in preferred_activities if activity in present_activities
    ] + sorted(present_activities - set(preferred_activities))

    def distribution_sections(field: str, columns: list[str]) -> list[dict[str, Any]]:
        sections: list[dict[str, Any]] = []
        for service_area, stos in (
            ("SA MUARA TEWEH", MUARA_TEWEH_STO),
            ("SA PALANGKARAYA", PALANGKARAYA_STO_ORDER),
        ):
            sto_rows = []
            for sto in stos:
                scoped = [rec for rec in re_records if rec.get("service_area") == service_area and rec.get("sto") == sto]
                counts = {_norm_text(column): sum(_norm_text(rec.get(field)) == _norm_text(column) for rec in scoped) for column in columns}
                if scoped:
                    sto_rows.append({"sto": sto, "counts": counts, "total": len(scoped)})
            area_records = [rec for rec in re_records if rec.get("service_area") == service_area]
            sections.append(
                {
                    "service_area": service_area,
                    "rows": sto_rows,
                    "counts": {
                        _norm_text(column): sum(_norm_text(rec.get(field)) == _norm_text(column) for rec in area_records)
                        for column in columns
                    },
                    "total": len(area_records),
                }
            )
        return sections

    final_status_sections = distribution_sections("status", final_status_columns)
    activity_sections = distribution_sections("activity", activity_columns)
    final_status_totals = {
        status: sum(section["counts"].get(status, 0) for section in final_status_sections)
        for status in final_status_columns
    }
    activity_totals = {
        activity: sum(section["counts"].get(activity, 0) for section in activity_sections)
        for activity in activity_columns
    }

    bima_keys = {rec["key"] for rec in bima_records if rec["key"]}
    kpro_keys = {rec["key"] for rec in kpro_records if rec["key"]}
    source_audit = {
        "bima_only": len(bima_keys - kpro_keys),
        "kpro_only": len(kpro_keys - bima_keys),
        "bima_kpro": len(bima_keys & kpro_keys),
    }

    productivity_full = Counter()
    productivity_shared = Counter()
    productivity_names: dict[str, str] = {}
    for rec in kpi_ps_records:
        technician_nik = str(rec.get("technician_nik") or "").strip()
        if not technician_nik:
            continue
        technician_name = str(rec.get("technician") or "").strip() or technician_nik
        productivity_names.setdefault(technician_nik, technician_name)
        productivity_full[technician_nik] += 1
        productivity_shared[technician_nik] += 1
    productivity_rows = [
        {
            "technician_nik": nik,
            "technician": productivity_names.get(nik) or nik,
            "full_count": int(count),
            "shared_credit": round(productivity_shared[nik], 2),
        }
        for nik, count in productivity_full.most_common(20)
    ]
    dashboard = _build_dashboard_view(
        kpi_re_records,
        kpi_ps_records,
        kpi_issue_records,
        kpi_potential_records,
        target=target,
        target_rate=target_rate,
    )
    saldo_by_sto = Counter(rec.get("sto") or "UNKNOWN" for rec in saldo_wo_records)
    saldo_by_area = Counter(
        (rec.get("service_area") or "-", rec.get("sto") or "UNKNOWN", rec.get("area") or "-")
        for rec in saldo_wo_records
    )
    saldo_manja_by_area = Counter(
        (rec.get("service_area") or "-", rec.get("sto") or "UNKNOWN", rec.get("area") or "-", rec.get("manja") or "")
        for rec in saldo_wo_records
    )
    saldo_area_rows = [
        {
            "service_area": service_area,
            "sto": sto,
            "area": area,
            "manja_hminus": saldo_manja_by_area[(service_area, sto, area, "H-")],
            "manja_plus": saldo_manja_by_area[(service_area, sto, area, "H+")],
            "manja_plusplus": saldo_manja_by_area[(service_area, sto, area, "H++")],
            "manja_plusplusplus": saldo_manja_by_area[(service_area, sto, area, "H+++ DAN SETERUSNYA")],
            "manja_hi": saldo_manja_by_area[(service_area, sto, area, "HI")],
            "total": total,
        }
        for (service_area, sto, area), total in sorted(
            saldo_by_area.items(), key=lambda item: (-item[1], item[0][1], item[0][2])
        )
    ]
    saldo_area_sections = []
    service_area_order = ["SA MUARA TEWEH", "SA PALANGKARAYA", "BELUM TERMAPPING"]

    def build_saldo_sto_groups(rows):
        groups = []
        for sto in sorted({row["sto"] for row in rows}):
            sto_rows = [row for row in rows if row["sto"] == sto]
            groups.append(
                {
                    "sto": sto,
                    "rows": sto_rows,
                    "manja_hminus": sum(row["manja_hminus"] for row in sto_rows),
                    "manja_plus": sum(row["manja_plus"] for row in sto_rows),
                    "manja_plusplus": sum(row["manja_plusplus"] for row in sto_rows),
                    "manja_plusplusplus": sum(row["manja_plusplusplus"] for row in sto_rows),
                    "manja_hi": sum(row["manja_hi"] for row in sto_rows),
                    "total": sum(row["total"] for row in sto_rows),
                }
            )
        return sorted(groups, key=lambda group: (-group["total"], group["sto"]))

    for service_area in service_area_order:
        rows = [row for row in saldo_area_rows if row["service_area"] == service_area]
        if rows:
            saldo_area_sections.append(
                {
                    "service_area": service_area,
                    "rows": rows,
                    "sto_groups": build_saldo_sto_groups(rows),
                    "manja_hminus": sum(row["manja_hminus"] for row in rows),
                    "manja_plus": sum(row["manja_plus"] for row in rows),
                    "manja_plusplus": sum(row["manja_plusplus"] for row in rows),
                    "manja_plusplusplus": sum(row["manja_plusplusplus"] for row in rows),
                    "manja_hi": sum(row["manja_hi"] for row in rows),
                    "total": sum(row["total"] for row in rows),
                }
            )
    for service_area in sorted({row["service_area"] for row in saldo_area_rows} - set(service_area_order)):
        rows = [row for row in saldo_area_rows if row["service_area"] == service_area]
        saldo_area_sections.append({
            "service_area": service_area,
            "rows": rows,
            "sto_groups": build_saldo_sto_groups(rows),
            "manja_hminus": sum(row["manja_hminus"] for row in rows),
            "manja_plus": sum(row["manja_plus"] for row in rows),
            "manja_plusplus": sum(row["manja_plusplus"] for row in rows),
            "manja_plusplusplus": sum(row["manja_plusplusplus"] for row in rows),
            "manja_hi": sum(row["manja_hi"] for row in rows),
            "total": sum(row["total"] for row in rows),
        })
    kpi_saldo_wo_records = kpi_records(saldo_wo_records)
    top_saldo_sto = Counter(rec.get("sto") or "UNKNOWN" for rec in kpi_saldo_wo_records).most_common(3)
    saldo_unmapped = sum(not str(rec.get("mapping_status") or "").startswith("TERMAPPING") for rec in saldo_wo_records)
    top_productivity = productivity_rows[:3]
    top_productivity_card = {
        "title": "TOP 3 PRODUKTIVITAS TEKNISI",
        "value": sum(row["full_count"] for row in top_productivity),
        "accent": "orange",
        "subtitle": "COMPWORK tanggal terpilih · berdasarkan NIK teknisi",
        "parts": [
            {
                "label": row["technician"],
                "technician_nik": row["technician_nik"],
                "value": row["full_count"],
                "percent": 0.0,
            }
            for row in top_productivity
        ],
    }
    manja_card_index = next(
        (index for index, card in enumerate(dashboard["cards"]) if card.get("title") == "MANJA"),
        None,
    )
    if manja_card_index is not None:
        dashboard["cards"][manja_card_index] = top_productivity_card
    else:
        dashboard["cards"].append(top_productivity_card)
    dashboard["cards"].append(
        {
            "title": "SALDO WO",
            "value": len(kpi_saldo_wo_records),
            "accent": "cyan",
            "subtitle": "STARTWORK · mengikuti filter aktif · lintas tanggal",
            "percent": 0.0,
            "hide_percent": True,
            "parts": [
                {"label": sto, "sto": sto, "value": value, "percent": 0.0}
                for sto, value in top_saldo_sto
            ],
        }
    )

    return {
        "date": target,
        "target_rate": target_rate,
        "kpi_scope": kpi_scope_label,
        "kpi_scope_service_area": kpi_scope_service_area,
        "transaction": sorted(_filter_values(transaction)),
        "product": sorted(_filter_values(product)),
        "product_options": product_options,
        "crm_order_type": sorted(_filter_values(crm_order_type)),
        "crm_order_type_options": crm_order_type_options,
        "order_category": sorted(_filter_values(order_category)),
        "order_category_options": order_category_options,
        "summary": {
            "re": grand["re"],
            "ps_bima": grand["ps_bima"],
            "target_ps": grand["target_ps"],
            "gap": grand["gap"],
            "ach": grand["ach"],
            "startwork": sum(row.get("startwork", 0) for row in progress_rows),
            "workfail": sum(row.get("workfail", 0) for row in progress_rows),
            "cancel": sum(row.get("cancel", 0) for row in progress_rows),
            "kendala_total": len(kendala_rows),
        },
        "progress_sections": progress_sections,
        "progress_total": grand,
        "trend_sections": trend_sections,
        "trend_branch": trend_branch,
        "trend_period_keys": period_keys,
        "manja_rows": manja_rows,
        "manja_age": overdue_age,
        "kendala_rows": kendala_rows,
        "final_status_columns": final_status_columns,
        "final_status_sections": final_status_sections,
        "final_status_totals": final_status_totals,
        "activity_columns": activity_columns,
        "activity_sections": activity_sections,
        "activity_totals": activity_totals,
        "source_audit": source_audit,
        "source_freshness": source_freshness,
        "dedupe_audit": {
            "bima_duplicates_removed": bima_duplicates_removed,
            "kpro_duplicates_removed": kpro_duplicates_removed,
            "canonical_orders": len(combined_records),
            "conflicting_orders": sum(bool(rec.get("data_conflicts")) for rec in combined_records),
        },
        "productivity_rows": productivity_rows,
        "dashboard_cards": dashboard["cards"],
        "dashboard_rows": dashboard["rows"],
        "dashboard_totals": dashboard["totals"],
        "updated_regions": dashboard["updated_regions"],
        "detail_records": filtered,
        "quarantine_records": quarantine_records,
        "saldo_wo_records": saldo_wo_records,
        "saldo_area_rows": saldo_area_rows,
        "saldo_area_sections": saldo_area_sections,
        "saldo_mapping_audit": {
            "total": len(saldo_wo_records),
            "mapped": len(saldo_wo_records) - saldo_unmapped,
            "unmapped": saldo_unmapped,
            "manja_hminus": sum(row["manja_hminus"] for row in saldo_area_rows),
            "manja_plus": sum(row["manja_plus"] for row in saldo_area_rows),
            "manja_plusplus": sum(row["manja_plusplus"] for row in saldo_area_rows),
            "manja_plusplusplus": sum(row["manja_plusplusplus"] for row in saldo_area_rows),
            "manja_hi": sum(row["manja_hi"] for row in saldo_area_rows),
        },
    }


def select_bima_kpro_detail_rows(
    report: dict[str, Any],
    *,
    metric: str,
    service_area: str = "",
    sto: str = "",
    area: str = "",
    manja: str = "",
    re_period: str = "",
    technician_nik: str = "",
) -> list[dict[str, Any]]:
    """Select and serialize the orders behind a dashboard metric."""
    target = report["date"]
    metric_key = _norm_text(metric).replace(" ", "_")
    wanted_area = _norm_text(service_area)
    wanted_sto = _norm_text(sto)
    wanted_detail_area = _norm_text(area)
    wanted_manja = _norm_text(manja)
    wanted_re_period = _norm_text(re_period).replace(" ", "_")
    wanted_technician_nik = str(technician_nik or "").strip().casefold()
    rows: list[dict[str, Any]] = []

    saldo_metrics = {
        "SALDO_WO",
        "SALDO_WO_AGE_1_3",
        "SALDO_WO_AGE_4_7",
        "SALDO_WO_AGE_GT_7",
    }
    source_records = report.get("saldo_wo_records", []) if metric_key in saldo_metrics else report.get("detail_records", [])
    for rec in source_records:
        if wanted_area and rec.get("service_area") != wanted_area:
            continue
        if wanted_sto and rec.get("sto") != wanted_sto:
            continue
        if wanted_detail_area and rec.get("area") != wanted_detail_area:
            continue
        if wanted_manja == "FUTURE":
            if not rec.get("schedule_at") or rec["schedule_at"].date() <= target: continue
        elif wanted_manja == "EMPTY":
            if rec.get("schedule_at"): continue
        elif wanted_manja and rec.get("manja") != wanted_manja:
            continue
        if wanted_re_period.startswith("SALDO_RE_"):
            re_day = rec["re_at"].date() if rec.get("re_at") else None
            if wanted_re_period == "SALDO_RE_OLD" and (not re_day or re_day >= target): continue
            if wanted_re_period == "SALDO_RE_TODAY" and re_day != target: continue
            if wanted_re_period == "SALDO_RE_UNKNOWN" and re_day and re_day <= target: continue
        elif wanted_re_period and _re_period_key(rec.get("re_at")) != wanted_re_period:
            continue
        if wanted_technician_nik and str(rec.get("technician_nik") or "").strip().casefold() != wanted_technician_nik:
            continue

        is_re = _date_matches(rec.get("re_at"), target)
        is_ps = rec.get("status") == "COMPWORK" and _date_matches(rec.get("ps_at"), target)
        is_wfm = rec.get("status") in {"CANCLWORK", "WORKFAIL"} and _date_matches(rec.get("status_at"), target)
        is_potential = rec.get("status") in POTENSI_STATUS_MAP
        metric_final_status = metric_key.removeprefix("FINAL_STATUS_") if metric_key.startswith("FINAL_STATUS_") else ""
        metric_activity = _norm_key(metric_key.removeprefix("ACTIVITY_")) if metric_key.startswith("ACTIVITY_") else ""
        match = {
            "RE": is_re,
            "RE_HI": is_re,
            "RE_DINI_HARI": is_re and _re_bucket(rec.get("re_at")) == "re_dini_hari",
            "RE_PAGI": is_re and _re_bucket(rec.get("re_at")) == "re_pagi",
            "RE_SIANG": is_re and _re_bucket(rec.get("re_at")) == "re_siang",
            "RE_SORE": is_re and _re_bucket(rec.get("re_at")) == "re_sore",
            "RE_MALAM": is_re and _re_bucket(rec.get("re_at")) == "re_malam",
            "MANJA": is_re and bool(rec.get("manja")),
            "MANJA_HMINUS": is_re and rec.get("manja") == "H-",
            "MANJA_HI": is_re and rec.get("manja") == "HI",
            "MANJA_PLUS": is_re and rec.get("manja") in {"H+", "H++", "H+++ DAN SETERUSNYA"},
            "WFM": is_wfm,
            "POTENSI": is_potential,
            "PS": is_ps,
            "PS_HI": is_ps,
            "PS_RE": is_ps,
            "TECHNICIAN_PRODUCTIVITY": is_ps,
            "ESTIMASI": is_ps or is_potential,
            "SALDO_WO": True,
            "SALDO_WO_AGE_1_3": 1 <= int(rec.get("overdue_days") or 0) <= 3,
            "SALDO_WO_AGE_4_7": 4 <= int(rec.get("overdue_days") or 0) <= 7,
            "SALDO_WO_AGE_GT_7": int(rec.get("overdue_days") or 0) > 7,
        }.get(
            metric_key,
            is_re and _norm_text(rec.get("status")) == metric_final_status
            if metric_final_status
            else is_re and _norm_key(rec.get("activity")) == metric_activity
            if metric_activity
            else False,
        )
        if not match:
            continue

        def dt_text(value: datetime | None) -> str:
            return value.strftime("%d/%m/%Y %H:%M:%S") if value else ""

        rows.append(
            {
                "order_no": rec.get("canonical_id") or rec.get("key") or "",
                "work_order_no": rec.get("work_order_no") or "",
                "sc_order": rec.get("sc_order") or "",
                "track_order": rec.get("track_order") or "",
                "source": rec.get("source_status") or rec.get("source") or "",
                "service_area": rec.get("service_area") or "",
                "sto": rec.get("sto") or "",
                "area": rec.get("area") or "",
                "mapping_status": rec.get("mapping_status") or "",
                "final_status": rec.get("status") or "",
                "transaction": rec.get("transaction") or "",
                "product": rec.get("product") or "",
                "crm_order_type": rec.get("crm_order_type") or "",
                "order_prefix": rec.get("order_prefix") or "",
                "order_category": rec.get("order_category") or "",
                "date_created": dt_text(rec.get("re_at")),
                "date_modified": dt_text(rec.get("ps_at")),
                "schedule_date": dt_text(rec.get("schedule_at")),
                "manja": rec.get("manja") or "",
                "overdue_days": rec.get("overdue_days") or 0,
                "technician": rec.get("technician") or "",
                "technician_nik": rec.get("technician_nik") or "",
                "customer": rec.get("customer") or "",
                "kendala": rec.get("error") or "",
                "suberrorcode": rec.get("kpro_suberrorcode") or "",
                "catatan_teknisi": rec.get("kpro_technician_note") or "",
                "measurement": rec.get("measurement") or "",
                "engineer_memo": rec.get("engineer_memo") or "",
                "evidence": rec.get("evidence") or "",
                "activity": rec.get("activity") or "",
                "data_conflicts": ", ".join(rec.get("data_conflicts") or []),
            }
        )
    return rows
