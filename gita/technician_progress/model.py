from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any, NamedTuple

CLOSED = frozenset({"close", "complete"})
CARRIED = "assign"
OPEN = "open"
KNOWN_STATUSES = CLOSED | {CARRIED, OPEN, "kendala"}
REQUEST_ALIASES = frozenset({"REQUEST MATI", "REQ MATI"})
DONE_LABEL = "Done Replace"
TECHNICIAN_CLOSER = "TECHNICIAN"
UNNAMED = "Tanpa nama"
SERVICE_AREAS = {
    "SA PALANGKARAYA": ("KKN", "KRI", "KSO", "PLK", "PYM"),
    "SA MUARA TEWEH": ("AMP", "BNT", "KKP", "MTW", "PPS", "PRC", "TML"),
}
ODP_PATTERN = re.compile(r"ODP-([A-Z0-9]+-[A-Z0-9]+)/(\d+)")


class Order(NamedTuple):
    internet: str
    sto: str
    status: str
    ticket: str
    nik: str
    name: str
    activity: str
    closer: str

    @property
    def day(self) -> str:
        return self.activity[:10]


class Request(NamedTuple):
    row: int
    internet: str
    sto: str
    odp: str
    status: str
    tier: str


def split_odp(value: str) -> tuple[str, str]:
    match = ODP_PATTERN.search(str(value or "").upper())
    return (match[0], "ODC-" + match[1]) if match else ("", "")


def area_of(sto: str) -> str:
    return next((area for area, codes in SERVICE_AREAS.items() if sto in codes), "")


def in_scope(sto: str, chosen_sto: str = "", area: str = "") -> bool:
    return (not chosen_sto or sto == chosen_sto) and (not area or area_of(sto) == area)


def is_request(status: str) -> bool:
    return " ".join(status.upper().split()) in REQUEST_ALIASES


def requests_to_close(requests: list[Request], orders: dict[str, Order]) -> list[Request]:
    return [item for item in requests if is_request(item.status) and item.internet in orders and orders[item.internet].status in CLOSED]


def date_window(today: date, days: int) -> list[str]:
    return [(today - timedelta(days=offset)).isoformat() for offset in range(days - 1, -1, -1)]


def technician_table(orders: list[Order], days: list[str]) -> list[dict[str, Any]]:
    closed: dict[str, Counter] = defaultdict(Counter)
    carried: Counter = Counter()
    names: dict[str, str] = {}
    for order in orders:
        if not order.nik:
            continue
        if order.name:
            names[order.nik] = order.name
        if order.status in CLOSED and order.day in days:
            closed[order.nik][order.day] += 1
        elif order.status == CARRIED:
            carried[order.nik] += 1
    table = [
        {"nik": nik, "nama": names.get(nik, UNNAMED), "harian": [closed[nik][day] for day in days],
         "total": sum(closed[nik].values()), "dibawa": carried[nik]}
        for nik in set(closed) | set(carried)
    ]
    return sorted(table, key=lambda item: (-item["total"], -item["dibawa"], item["nama"]))


def daily_trend(orders: list[Order], days: list[str]) -> list[dict[str, Any]]:
    manual, other = Counter(), Counter()
    for order in orders:
        if order.status in CLOSED:
            (manual if order.closer == TECHNICIAN_CLOSER else other)[order.day] += 1
    return [{"tanggal": day, "teknisi": manual[day], "lain": other[day]} for day in days]


class Neighbours:
    def __init__(self, orders: dict[str, Order], requests: list[Request]):
        self.at_odp: dict[str, Counter] = defaultdict(Counter)
        self.at_odc: dict[str, Counter] = defaultdict(Counter)
        self.load = Counter(order.nik for order in orders.values() if order.status == CARRIED and order.nik)
        self.names = {order.nik: order.name for order in orders.values() if order.nik and order.name}
        for item in requests:
            order = orders.get(item.internet)
            odp, odc = split_odp(item.odp)
            if order and order.status == CARRIED and order.nik and odp:
                self.at_odp[odp][order.nik] += 1
                self.at_odc[odc][order.nik] += 1

    def suggest(self, odp: str, odc: str) -> dict[str, Any] | None:
        for level, holders in (("ODP", self.at_odp.get(odp)), ("ODC", self.at_odc.get(odc))):
            if holders:
                nik = min(holders, key=lambda value: (-holders[value], self.load[value], self.names.get(value, "")))
                return {"nama": self.names.get(nik, UNNAMED), "lokasi": level, "jumlah": holders[nik], "dibawa": self.load[nik]}
        return None


def recommend(ready: list[tuple[Request, Order]], neighbours: Neighbours) -> list[dict[str, Any]]:
    cabinets: dict[str, dict[str, list[dict[str, str]]]] = defaultdict(lambda: defaultdict(list))
    for item, order in ready:
        odp, odc = split_odp(item.odp)
        cabinets[odc or "ODC belum terbaca"][odp or "ODP belum terbaca"].append(
            {"internet": item.internet, "tiket": order.ticket, "sto": order.sto, "hvc": item.tier.replace("HVC_", "")})
    result = []
    for odc, points in cabinets.items():
        groups = [{"odp": odp, "jumlah": len(rows), "order": sorted(rows, key=lambda row: row["internet"]), "saran": neighbours.suggest(odp, odc)}
                  for odp, rows in points.items()]
        groups.sort(key=lambda group: (-group["jumlah"], group["odp"]))
        result.append({"odc": odc, "jumlah": sum(group["jumlah"] for group in groups), "odp": groups})
    return sorted(result, key=lambda cabinet: (-cabinet["jumlah"], cabinet["odc"]))


def shared_points(cabinets: list[dict[str, Any]]) -> dict[str, int]:
    shared = [group["jumlah"] for cabinet in cabinets for group in cabinet["odp"] if group["jumlah"] > 1 and group["odp"].startswith("ODP-")]
    return {"order": sum(shared), "titik": len(shared)}


def carried_orders(orders: dict[str, Order], requests: list[Request], nik: str = "", sto: str = "", area: str = "") -> list[dict[str, Any]]:
    by_internet = {item.internet: item for item in requests}
    rows, points = [], Counter()
    for order in orders.values():
        if order.status != CARRIED or not order.nik or (nik and order.nik != nik) or not in_scope(order.sto, sto, area):
            continue
        item = by_internet.get(order.internet)
        odp = split_odp(item.odp)[0] if item else ""
        points[(order.nik, odp)] += bool(odp)
        rows.append({"nik": order.nik, "nama": order.name or UNNAMED, "internet": order.internet, "sto": order.sto, "sa": area_of(order.sto), "tiket": order.ticket,
                     "odp": odp, "aktivitas": order.activity, "request_mati": bool(item and is_request(item.status))})
    for row in rows:
        row["odp_sama"] = points[(row["nik"], row["odp"])] if row["odp"] else 0
    return sorted(rows, key=lambda row: (row["nama"], row["nik"], not row["request_mati"], row["odp"] or "~", row["internet"]))


def build(orders: dict[str, Order], requests: list[Request], today: date, days: int = 14, sto: str = "", area: str = "") -> dict[str, Any]:
    scoped = [order for order in orders.values() if in_scope(order.sto, sto, area)]
    window = date_window(today, days)
    trend = daily_trend(scoped, window)
    totals = [day["teknisi"] + day["lain"] for day in trend]
    groups: dict[str, list[tuple[Request, Order]]] = defaultdict(list)
    for item in requests:
        order = orders.get(item.internet)
        if not is_request(item.status) or not in_scope(order.sto if order else item.sto, sto, area):
            continue
        if order is None:
            groups["tidak_ditemukan"].append((item, order))
        elif order.status in CLOSED:
            groups["selesai"].append((item, order))
        elif order.status == CARRIED:
            groups["dibawa"].append((item, order))
        elif order.status == OPEN and order.ticket:
            groups["siap"].append((item, order))
        else:
            groups["tanpa_tiket" if order.status == OPEN else "kendala"].append((item, order))
    carried = [order for order in scoped if order.status == CARRIED]
    cabinets = recommend(groups["siap"], Neighbours(orders, requests))
    return {
        "hari": window,
        "tren": trend,
        "ringkas": {
            "closed_hari_ini": totals[-1], "closed_kemarin": totals[-2] if days > 1 else 0, "closed_periode": sum(totals),
            "dibawa": len(carried), "teknisi_membawa": len({order.nik for order in carried if order.nik}),
            "dibawa_bertiket": sum(bool(order.ticket) for order in carried),
        },
        "request_mati": {
            "total": sum(map(len, groups.values())),
            **{name: len(groups[name]) for name in ("siap", "dibawa", "tanpa_tiket", "kendala", "selesai", "tidak_ditemukan")},
            "teknisi": len({order.nik for _, order in groups["dibawa"]}),
        },
        "odp_sama": shared_points(cabinets),
        "rekomendasi": cabinets,
        "teknisi": technician_table(scoped, window),
        "sto": sorted({order.sto for order in orders.values() if order.sto and in_scope(order.sto, area=area)}),
    }


def read_orders(payload: Any) -> dict[str, Order]:
    if not isinstance(payload, dict) or payload.get("skema") != "progres-teknisi-v1":
        raise ValueError("SKEMA_TIDAK_DIKENAL")
    datetime.fromisoformat(str(payload.get("waktu") or ""))
    rows = payload.get("order")
    if not isinstance(rows, list) or not rows or len(rows) != payload.get("jumlah"):
        raise ValueError("JUMLAH_ORDER_TIDAK_SESUAI")
    orders: dict[str, Order] = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != len(Order._fields) or not all(isinstance(value, str) and len(value) <= 120 for value in row):
            raise ValueError("BARIS_ORDER_TIDAK_VALID")
        order = Order(*row)
        if not order.internet.isdigit() or order.internet in orders or order.status not in KNOWN_STATUSES:
            raise ValueError("BARIS_ORDER_TIDAK_VALID")
        orders[order.internet] = order
    return orders
