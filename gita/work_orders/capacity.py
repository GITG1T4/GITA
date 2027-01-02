from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import datetime
from typing import Any, NamedTuple

from daily_ps_report import TARGET
from gita.assistant.agent import AssistantTool
from gita.shared.service_areas import (
    ALL_STO,
    SERVICE_AREAS,
    Scope,
    describe_choices,
    find_areas,
    resolve_scope,
    split_words,
)
from gita.shared.timezone import LOCAL_TIMEZONE
from gita.work_orders.assistant_tools import ALL_WORDS, is_active, load_orders
from postgres_store import normalize_nik
from work_order_reporting import CATEGORIES

KIND_GROUPS = {"INDIHOME": "PROVISIONING"}
KINDS = CATEGORIES[:-1]
SCOPE_HINT = "SA PALANGKARAYA, SA MUARA TEWEH, SEMUA, atau kode STO dipisah koma"


class Technician(NamedTuple):
    nik: str
    group: str
    status: str
    sto: str
    service_area: str

    @property
    def codes(self) -> frozenset[str]:
        return split_words(self.sto) & ALL_STO

    @property
    def present(self) -> bool:
        return self.status == "MASUK"

    def belongs_to(self, scope: Scope) -> bool:
        if scope.areas:
            return any(area in scope.areas for area in find_areas(self.service_area))
        return bool(self.codes & scope.codes)


def choose_group(wanted: str, technicians: list[Technician]) -> str | None:
    group = wanted.strip().upper()
    if group in ALL_WORDS:
        return ""
    return group if group in {technician.group for technician in technicians} else None


def list_groups(technicians: list[Technician]) -> str:
    return "Grup tidak dikenal. Pilihan: SEMUA, " + ", ".join(sorted({technician.group for technician in technicians}))


def describe_attendance(technicians: list[Technician], wilayah: str, grup: str) -> str:
    scope = resolve_scope(wilayah)
    if scope is None:
        return describe_choices()
    group = choose_group(grup, technicians)
    if group is None:
        return list_groups(technicians)
    members = [item for item in technicians if item.belongs_to(scope) and group in {"", item.group}]
    present = [item for item in members if item.present]
    unknown = sum(item.status == "BELUM ADA STATUS" for item in members)
    lines = [
        f"Teknisi MASUK hari ini, {scope.label}, grup {group or 'SEMUA'}: {len(present)} dari {len(members)} teknisi.",
        f"Belum ada status absen: {unknown}.",
    ]
    places: dict[str, Counter[str]] = {code: Counter() for code in sorted(scope.codes)}
    for item in present:
        places.setdefault(" + ".join(sorted(item.codes)) or "STO belum jelas", Counter())[item.group] += 1
    for place, groups in sorted(places.items()):
        detail = ", ".join(f"{name} {total}" for name, total in groups.most_common())
        shared = ", memegang lebih dari satu STO" if "+" in place else ""
        lines.append(f"- {place}: {groups.total()} masuk" + (f" ({detail}{shared})" if detail else ""))
    return "\n".join(lines)


def join_shared_sto(codes: frozenset[str], technicians: list[Technician]) -> list[frozenset[str]]:
    places = [frozenset({code}) for code in sorted(codes)]
    for technician in technicians:
        linked = [place for place in places if place & technician.codes]
        if len(linked) > 1:
            places = [place for place in places if place not in linked] + [frozenset().union(*linked)]
    return sorted(places, key=sorted)


def compare(room: int, need: int) -> str:
    return f"KURANG {need - room} order" if need > room else f"CUKUP, sisa kapasitas {room - need}"


def describe_area(area: str, chosen: frozenset[str], group: str, kind: str, technicians: list[Technician], orders: list[dict[str, Any]]) -> list[str]:
    finished = Counter(normalize_nik(row["canonical_technician_nik"]) for row in orders if not is_active(row))
    area_codes = frozenset(SERVICE_AREAS[area])
    area_team = [item for item in technicians if item.present and item.group == group and item.codes & area_codes]
    places = [place for place in join_shared_sto(area_codes, area_team) if place & chosen]
    codes = frozenset().union(*places)
    present = [item for item in area_team if item.codes & codes]
    active = [row for row in orders if is_active(row) and str(row["sto2"] or "").upper() in codes]
    wanted = [row for row in active if row["category"] == kind]
    doable = [row for row in wanted if not row["is_kendala"] and row["monitoring_status"] != "AHR_DONE"]
    shortages, details, total_room = [], [], 0
    for place in places:
        team = [item for item in present if item.codes & place]
        room = sum(max(0, TARGET - finished[item.nik]) for item in team)
        here = [row for row in doable if str(row["sto2"]).upper() in place]
        total_room += room
        if not team and not here:
            continue
        name = " + ".join(sorted(place))
        unassigned = sum(row["monitoring_status"] == "UNASSIGNED" for row in here)
        urgent = sum(row["manja_label"] in {"H-", "HI"} for row in here)
        if len(here) > room:
            shortages.append((len(here) - room, name))
        details.append(
            f"- {name}: {len(team)} teknisi masuk, sisa kapasitas {room}, perlu dikerjakan {len(here)} "
            f"(belum dibagi {unassigned}, janji hari ini atau lewat {urgent}): {compare(room, len(here))}"
        )
    result = compare(total_room, len(doable))
    ranking = ", ".join(f"{name} {total}" for total, name in sorted(shortages, reverse=True))
    if shortages and len(doable) <= total_room:
        result = "CUKUP secara total hanya bila teknisi pindah STO"
    niks = {item.nik for item in present}
    other = sum(row["category"] != kind and not row["is_kendala"] and row["monitoring_status"] != "AHR_DONE"
                and normalize_nik(row["main_technician_nik"]) in niks for row in active)
    waiting = sum(row["monitoring_status"] == "AHR_DONE" for row in wanted)
    done = sum(finished[nik] for nik in niks)
    lines = [
        f"{area}: KESIMPULAN {result}.",
        f"{len(present)} teknisi {group} masuk dan sudah {done} PS hari ini. Sisa kapasitas {total_room}, order {kind} perlu dikerjakan {len(doable)}.",
        f"Urutan kekurangan per STO: {ranking or 'tidak ada'}.",
        *details,
        f"Di luar hitungan: {sum(row['is_kendala'] for row in wanted)} terkendala, {waiting} selesai menunggu PS.",
    ]
    if other:
        lines.append(f"Teknisi ini juga memegang {other} order jenis lain yang belum mengurangi sisa kapasitas.")
    return lines


def describe_capacity(technicians: list[Technician], wilayah: str, jenis: str, grup: str) -> str:
    scope = resolve_scope(wilayah)
    if scope is None:
        return describe_choices()
    kind = jenis.strip().upper().removeprefix("AO ")
    if kind not in KINDS:
        return "Jenis order tidak dikenal. Pilihan: " + ", ".join(KINDS)
    group = KIND_GROUPS.get(kind) or choose_group(grup, technicians)
    if group is None:
        return list_groups(technicians)
    if not group:
        return f"Grup pengerja order {kind} belum ditetapkan. Tanyakan ke pengguna grup mana yang mengerjakannya."
    orders = load_orders()
    unplaced = sum(is_active(row) and row["category"] == kind and str(row["sto2"] or "").upper() not in ALL_STO for row in orders)
    unmarked = sum(item.group == group and item.status == "BELUM ADA STATUS" and item.belongs_to(scope) for item in technicians)
    lines = [
        f"Kapasitas order {kind}, {scope.label}, dikerjakan grup {group}. Data {datetime.now(LOCAL_TIMEZONE):%d/%m/%Y %H:%M} WIB.",
        f"Patokan {TARGET} PS per teknisi per hari, sama dengan laporan produktivitas. Ini perkiraan, bukan kepastian.",
    ]
    for area, codes in SERVICE_AREAS.items():
        chosen = scope.codes & frozenset(codes)
        if chosen:
            lines += describe_area(area, chosen, group, kind, technicians, orders)
    if unmarked:
        lines.append(f"{unmarked} teknisi {group} belum ada status absen, jadi belum dihitung masuk.")
    if unplaced:
        lines.append(f"{unplaced} order {kind} tidak dihitung karena STO-nya belum jelas.")
    return "\n".join(lines)


def build_capacity_tools(load_technicians: Callable[[], list[Technician]]) -> list[AssistantTool]:
    return [
        AssistantTool(
            "kapasitas_order",
            "Menghitung apakah teknisi yang masuk hari ini sanggup mengerjakan order, per SA dan per STO. Wajib dipakai untuk pertanyaan sanggup, cukup, kapasitas, atau kurang tenaga. Satu panggilan dengan nama SA sudah memuat semua STO di dalamnya.",
            {"wilayah": SCOPE_HINT, "jenis": "Salah satu: " + ", ".join(KINDS),
             "grup": "Grup teknisi pengerja bila disebut pengguna, selain itu isi -"},
            lambda wilayah, jenis, grup: describe_capacity(load_technicians(), wilayah, jenis, grup),
        ),
        AssistantTool(
            "hadir_per_sto",
            "Jumlah teknisi yang MASUK hari ini per STO dan per grup, untuk SA Palangkaraya maupun SA Muara Teweh.",
            {"wilayah": SCOPE_HINT, "grup": "Nama grup, misal PROVISIONING, atau SEMUA"},
            lambda wilayah, grup: describe_attendance(load_technicians(), wilayah, grup),
        ),
    ]
