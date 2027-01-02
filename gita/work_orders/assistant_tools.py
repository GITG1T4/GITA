from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

import postgres_store
from gita.assistant.agent import AssistantTool
from gita.shared.service_areas import (
    ALL_STO,
    SERVICE_AREAS,
    describe_choices,
    resolve_scope,
)
from gita.shared.timezone import LOCAL_TIMEZONE
from gita.work_orders.listing import (
    STATUS_LABELS,
    count_kinds,
    describe_promise,
    select_rows,
)
from work_order_reporting import classify_order, summarize_dispatch

CACHE_SECONDS = 60
LIST_LIMIT = 15
TECHNICIAN_LIMIT = 30
PS_PREFIXES = ["AO", "MO", "PDA", "SC"]
BLOCKED_STATUSES = {"BLOCKED", "QUEUE", "REJECTED"}
ORDER_CODE = re.compile(r"[A-Z0-9][A-Z0-9_./-]{4,39}")
ALL_WORDS = {"SEMUA", "ALL", "-"}
KEPT_FIELDS = (
    "order_code", "sc_order", "order_key", "wonum", "sto2", "assignment_status", "kpro_status", "priority",
    "main_technician_name", "main_technician_nik", "partner_technician_name", "canonical_technician_name",
    "canonical_technician_nik", "booking_date", "tgl_manja", "target_date", "errorcode", "suberrorcode",
)
ORDER_LISTS = {
    "belum_dibagi": ("unassigned", "Belum dibagi"),
    "dikerjakan": ("working", "Sudah dibagi dan berjalan"),
    "kendala": ("blocked", "Terkendala"),
    "mendesak": ("urgent", "Mendesak"),
    "jatuh_tempo": ("due", "Belum dibagi dengan janji hari ini atau sudah lewat"),
    "menunggu_ps": ("waiting_ps", "Selesai, menunggu PS"),
    "ps_hari_ini": ("done", "PS hari ini"),
    "semua_aktif": ("active", "Semua order aktif"),
}

snapshot_cache: dict[str, Any] = {"expires_at": 0.0, "day": None, "rows": []}


def prepare_row(row: dict[str, Any], completed: bool, today: date) -> dict[str, Any]:
    prepared = {field: row.get(field) for field in KEPT_FIELDS}
    status = "PS" if completed else str(row.get("assignment_status") or "UNASSIGNED").upper()
    promised = row.get("booking_date") or row.get("tgl_manja") or row.get("target_date")
    promised_day = promised.date() if isinstance(promised, datetime) else promised
    label = ""
    if isinstance(promised_day, date):
        gap = (promised_day - today).days
        label = "H-" if gap < 0 else "HI" if gap == 0 else f"H+{gap}"
    prepared.update(
        monitoring_status=status,
        is_kendala=not completed and status in BLOCKED_STATUSES,
        manja_label=label,
        manja_display=promised.strftime("%d/%m/%Y %H:%M") if isinstance(promised, datetime) else "",
        category=classify_order(row),
        service_area=row.get("service_area"),
    )
    return prepared


def load_orders() -> list[dict[str, Any]]:
    today = datetime.now(LOCAL_TIMEZONE).date()
    if snapshot_cache["day"] == today and time.monotonic() < snapshot_cache["expires_at"]:
        return snapshot_cache["rows"]
    active = postgres_store.fetch_work_orders(limit=None)["rows"]
    completed = postgres_store.fetch_work_orders(
        final_status="COMPWORK", order_prefix=PS_PREFIXES, active_queue_only=False,
        date_basis="PS", ps_date=today, limit=None,
    )["rows"]
    snapshot = summarize_dispatch(active, completed)
    rows = [prepare_row(row, False, today) for row in snapshot["active"]]
    rows += [prepare_row(row, True, today) for row in snapshot["completed"] if row["service_area"] in SERVICE_AREAS]
    snapshot_cache.update(expires_at=time.monotonic() + CACHE_SECONDS, day=today, rows=rows)
    return rows


def is_active(row: dict[str, Any]) -> bool:
    return row["monitoring_status"] != "PS"


def order_line(row: dict[str, Any], today: date) -> str:
    technician = row["canonical_technician_name"] if row["monitoring_status"] == "PS" else row["main_technician_name"]
    parts = [
        str(row["order_code"] or row["order_key"] or "-"),
        str(row["sto2"] or "STO belum ada"),
        row["category"],
        STATUS_LABELS.get(row["monitoring_status"], row["monitoring_status"]),
        f"teknisi {technician or 'belum ada'}",
    ]
    if is_active(row):
        parts.append(f"janji {describe_promise(row, today)[0].lower()}")
        if str(row["priority"] or "").upper() == "URGENT":
            parts.append("MENDESAK")
        error = row["suberrorcode"] or row["errorcode"]
        if error:
            parts.append(f"kode kendala {error}")
    return "- " + " | ".join(parts)


def count_text(rows: list[dict[str, Any]]) -> str:
    return ", ".join(f"{name} {total}" for name, total in Counter(row["category"] for row in rows).most_common()) or "tidak ada"


def summarize_places(rows: list[dict[str, Any]]) -> list[str]:
    lines = []
    for area, codes in SERVICE_AREAS.items():
        inside = [row for row in rows if str(row["sto2"] or "").upper() in codes]
        active = [row for row in inside if is_active(row)]
        finished = [row for row in inside if not is_active(row)]
        waiting = len(select_rows(active, "unassigned"))
        lines.append(f"{area}: saldo {len(active)} ({count_text(active)}), belum dibagi {waiting}, PS hari ini {len(finished)} ({count_text(finished)})")
        for code in codes:
            here = [row for row in inside if str(row["sto2"]).upper() == code]
            if here:
                balance, done = ([row for row in here if is_active(row) is state] for state in (True, False))
                lines.append(f"- {code}: saldo {len(balance)} ({count_text(balance)}), PS hari ini {len(done)} ({count_text(done)})")
    return lines


def order_summary() -> str:
    rows = load_orders()
    counts = count_kinds(rows)
    active = [row for row in rows if is_active(row)]
    lines = [
        f"Data {datetime.now(LOCAL_TIMEZONE):%d/%m/%Y %H:%M} WIB, wilayah Palangkaraya dan Muara Teweh.",
        f"Saldo order aktif: {counts['active']}",
        f"Belum dibagi: {counts['unassigned']}",
        f"Sudah dibagi dan berjalan: {counts['working']} (termasuk selesai menunggu PS: {counts['waiting_ps']})",
        f"Terkendala: {counts['blocked']}",
        f"Mendesak: {counts['urgent']}",
        f"Belum dibagi dengan janji hari ini atau sudah lewat: {counts['due']}",
        f"PS hari ini: {counts['done']} order sudah selesai, semua jenis ({count_text([row for row in rows if not is_active(row)])})",
    ]
    if active:
        by_category = Counter(row["category"] for row in active)
        by_sto = Counter(str(row["sto2"] or "BELUM ADA STO") for row in active)
        waiting = Counter(str(row["sto2"] or "BELUM ADA STO") for row in select_rows(active, "unassigned"))
        lines.append("Saldo per jenis: " + ", ".join(f"{name} {total}" for name, total in by_category.most_common()))
        lines.append("Saldo per STO: " + ", ".join(f"{name} {total} (belum dibagi {waiting[name]})" for name, total in by_sto.most_common()))
    lines += summarize_places(rows)
    return "\n".join(lines)


def order_list(jenis: str, sto: str) -> str:
    choice = ORDER_LISTS.get(jenis.strip().lower().replace(" ", "_"))
    if choice is None:
        return "Jenis tidak dikenal. Pilihan: " + ", ".join(ORDER_LISTS)
    kind, title = choice
    rows = select_rows(load_orders(), kind)
    scope = resolve_scope(sto)
    if scope is None:
        return describe_choices()
    place = "semua STO"
    if scope.codes != ALL_STO:
        rows = [row for row in rows if str(row["sto2"] or "").upper() in scope.codes]
        place = scope.label
    today = datetime.now(LOCAL_TIMEZONE).date()
    lines = [f"{title}, {place}: {len(rows)} order."]
    lines += [order_line(row, today) for row in rows[:LIST_LIMIT]]
    if len(rows) > LIST_LIMIT:
        lines.append(f"Hanya {LIST_LIMIT} order pertama yang ditulis dari {len(rows)}. Daftar lengkap ada di halaman Order.")
    return "\n".join(lines)


def technician_load(nama: str) -> str:
    loads: dict[str, dict[str, Any]] = {}
    for row in load_orders():
        finished = not is_active(row)
        nik = row["canonical_technician_nik"] if finished else row["main_technician_nik"]
        name = row["canonical_technician_name"] if finished else row["main_technician_name"]
        if not (nik or name):
            continue
        load = loads.setdefault(str(nik or name), {"name": str(name or nik), "active": 0, "blocked": 0, "ps": 0})
        load["ps" if finished else "active"] += 1
        load["blocked"] += int(row["is_kendala"])
    selected = sorted(loads.values(), key=lambda load: (-load["active"], -load["ps"], load["name"]))
    if nama.strip().upper() not in ALL_WORDS:
        words = nama.casefold().split()
        selected = [load for load in selected if all(word in load["name"].casefold() for word in words)]
        if not selected:
            return f"Tidak ada order aktif atau PS hari ini atas nama teknisi '{nama}'."
    lines = [f"Teknisi dengan order aktif atau PS hari ini: {len(selected)} orang."]
    lines += [f"- {load['name']}: {load['active']} order aktif, {load['blocked']} terkendala, {load['ps']} PS hari ini"
              for load in selected[:TECHNICIAN_LIMIT]]
    if len(selected) > TECHNICIAN_LIMIT:
        lines.append(f"Hanya {TECHNICIAN_LIMIT} teknisi pertama yang ditulis.")
    return "\n".join(lines)


def find_order(nomor: str) -> str:
    code = nomor.strip().upper()
    if not ORDER_CODE.fullmatch(code) or not any(character.isdigit() for character in code):
        return "Nomor order tidak valid. Pakai nomor order, SC, atau WO."
    today = datetime.now(LOCAL_TIMEZONE).date()
    fields = ("order_code", "sc_order", "order_key", "wonum")
    matches = [row for row in load_orders() if any(code in str(row[field] or "").upper() for field in fields)]
    if not matches:
        return f"Order {code} tidak ada di saldo aktif atau PS hari ini."
    return "\n".join([f"Ditemukan {len(matches)} order."] + [order_line(row, today) for row in matches[:LIST_LIMIT]])


def build_order_tools() -> list[AssistantTool]:
    definitions: list[tuple[str, str, dict[str, str], Callable[..., str]]] = [
        ("ringkasan_order", "Jumlah saldo order aktif, belum dibagi, berjalan, terkendala, mendesak, PS hari ini, serta rinciannya per SA, per STO, dan per jenis.", {}, order_summary),
        ("daftar_order", "Daftar order menurut jenis dan STO, lengkap dengan status, teknisi, dan janji pelanggan.",
         {"jenis": "Salah satu: " + ", ".join(ORDER_LISTS), "sto": "Kode STO dipisah koma, nama SA, atau SEMUA"}, order_list),
        ("beban_teknisi", "Jumlah order aktif, terkendala, dan PS hari ini per teknisi.", {"nama": "Nama teknisi, atau SEMUA"}, technician_load),
        ("cari_order", "Status satu order berdasarkan nomor order, SC, atau WO.", {"nomor": "Nomor order, SC, atau WO"}, find_order),
    ]
    return [AssistantTool(*definition) for definition in definitions]
