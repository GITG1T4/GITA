from __future__ import annotations

import time
from collections import OrderedDict
from datetime import date, datetime
from typing import Any

PAGE_LENGTH = 25
CACHE_SECONDS = 60
CACHE_ENTRIES = 4
FAR_FUTURE = date.max.toordinal()

STATUS_LABELS = {
    "UNASSIGNED": "Belum dibagi",
    "ASSIGNED": "Sudah dibagi",
    "REASSIGNED": "Dibagi ulang",
    "ACCEPTED": "Diterima teknisi",
    "OTW": "Menuju lokasi",
    "ON_SITE": "Di lokasi",
    "PROGRESS": "Dikerjakan",
    "CONFIG": "Konfigurasi",
    "BLOCKED": "Terkendala",
    "QUEUE": "Kendala, menunggu antrean",
    "REJECTED": "Ditolak teknisi",
    "AHR_DONE": "Selesai, menunggu PS",
    "PS": "PS",
}
IN_PROGRESS = {"PROGRESS", "OTW", "ON_SITE", "CONFIG"}
WAITING_UPDATE = {"ASSIGNED", "ACCEPTED", "REASSIGNED"}

LIST_KINDS = {
    "unassigned": lambda row: _status(row) == "UNASSIGNED",
    "working": lambda row: _status(row) not in {"UNASSIGNED", "PS"} and not row.get("is_kendala"),
    "blocked": lambda row: _status(row) != "PS" and bool(row.get("is_kendala")),
    "done": lambda row: _status(row) == "PS",
    "urgent": lambda row: _status(row) != "PS" and str(row.get("priority") or "").upper() == "URGENT",
    "due": lambda row: _status(row) == "UNASSIGNED" and row.get("manja_label") in {"H-", "HI"},
    "stale": lambda row: _status(row) != "PS" and bool(row.get("dispatch_stale")),
    "waiting_ps": lambda row: _status(row) == "AHR_DONE",
    "active": lambda row: _status(row) != "PS",
    "progress": lambda row: _status(row) in IN_PROGRESS,
    "no_update": lambda row: _status(row) in WAITING_UPDATE,
    "all": lambda row: True,
    "found": lambda row: True,
}


def _status(row: dict[str, Any]) -> str:
    return str(row.get("monitoring_status") or "UNASSIGNED").upper()


def _promise_day(row: dict[str, Any]) -> date | None:
    value = row.get("booking_date") or row.get("tgl_manja") or row.get("target_date")
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def describe_promise(row: dict[str, Any], today: date) -> tuple[str, str]:
    promised = _promise_day(row)
    if promised is None:
        return "Belum ada janji", "none"
    gap = (promised - today).days
    clock = str(row.get("manja_display") or "")[11:16].replace(":", ".")
    time_text = f" {clock}" if clock and clock != "00.00" else ""
    if gap < 0:
        return f"Lewat {-gap} hari", "late"
    if gap == 0:
        return f"Hari ini{time_text}", "today"
    if gap == 1:
        return f"Besok{time_text}", "later"
    return f"{promised:%d/%m/%Y}{time_text}", "later"


def _search_text(row: dict[str, Any]) -> str:
    keys = ("order_code", "sc_order", "order_key", "wonum", "customer_name", "main_technician_name",
            "partner_technician_name", "canonical_technician_name", "main_technician_nik", "sto2", "area")
    return " ".join(str(row.get(key) or "") for key in keys).casefold()


def technician_orders(sections: list[dict[str, Any]], technician_key: str) -> list[dict[str, Any]]:
    for section in sections:
        for technician in section["technicians"]:
            if technician["key"] == technician_key:
                return technician["orders"]
    return []


def number_technicians(sections: list[dict[str, Any]]) -> None:
    for section_number, section in enumerate(sections):
        for number, technician in enumerate(section["technicians"]):
            technician["key"] = f"{section_number}-{technician.get('nik') or 'x' + str(number)}"


def select_rows(rows: list[dict[str, Any]], kind: str, search: str = "") -> list[dict[str, Any]]:
    matches = LIST_KINDS[kind]
    needle = search.strip().casefold()
    selected = [row for row in rows if matches(row) and (not needle or needle in _search_text(row))]
    return sorted(selected, key=_urgency)


def _urgency(row: dict[str, Any]) -> tuple[int, int, str]:
    promised = _promise_day(row)
    return (
        0 if row.get("dispatch_stale") else 1,
        promised.toordinal() if promised else FAR_FUTURE,
        str(row.get("order_code") or row.get("order_key") or ""),
    )


def count_kinds(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {kind: sum(1 for row in rows if matches(row)) for kind, matches in LIST_KINDS.items()}


def longest_overdue(rows: list[dict[str, Any]], today: date) -> dict[str, Any] | None:
    overdue = [row for row in rows if LIST_KINDS["due"](row) and _promise_day(row)]
    if not overdue:
        return None
    oldest = min(overdue, key=_promise_day)
    return {"days": (today - _promise_day(oldest)).days, "sto": str(oldest.get("sto2") or "")}


def least_loaded(sections: list[dict[str, Any]], limit: int = 8) -> list[dict[str, Any]]:
    present = [technician for section in sections for technician in section["technicians"] if technician.get("schedule") == "MASUK"]
    return sorted(present, key=lambda technician: (technician.get("active_count") or 0, technician["name"]))[:limit]


class ContextCache:
    def __init__(self):
        self.entries: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()

    def store(self, key: str, context: dict[str, Any]) -> float:
        saved_at = time.time()
        self.entries[key] = (saved_at, context)
        self.entries.move_to_end(key)
        while len(self.entries) > CACHE_ENTRIES:
            self.entries.popitem(last=False)
        return saved_at

    def fetch(self, key: str, not_before: float) -> dict[str, Any] | None:
        entry = self.entries.get(key)
        if entry is None or entry[0] < not_before or time.time() - entry[0] > CACHE_SECONDS:
            return None
        return entry[1]
