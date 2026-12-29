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
LIST_NAME = "List Replace AI BOT"
TACTICAL = "Tactical"
BOTH = "Keduanya"
CATEGORIES = {"req_mati": "Ada tiket & sudah Request Mati", "belum": "Ada tiket, belum Request Mati", "total": "Total ada tiket"}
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
    technician: str = ""


class Ticket(NamedTuple):
    internet: str
    external: str
    incident: str
    odp: str
    state: str


def split_odp(value: str) -> tuple[str, str]:
    match = ODP_PATTERN.search(str(value or "").upper())
    return (match[0], "ODC-" + match[1]) if match else ("", "")


def area_of(sto: str) -> str:
    return next((area for area, codes in SERVICE_AREAS.items() if sto in codes), "")


def in_scope(sto: str, chosen_sto: str = "", area: str = "") -> bool:
    return (not chosen_sto or sto == chosen_sto) and (not area or area_of(sto) == area)


def is_request(status: str) -> bool:
    return " ".join(status.upper().split()) in REQUEST_ALIASES


def ticket_pair(order: Order, ticket: Ticket | None) -> tuple[str, str]:
    if ticket:
        return ticket.external, ticket.incident
    return ("", order.ticket) if order.ticket.startswith("INC") else (order.ticket, "")


def name_key(value: str) -> str:
    return " ".join(re.sub(r"[^A-Z]+", " ", str(value or "").upper()).split())


def technician_names(orders: dict[str, Order]) -> dict[str, str]:
    return {order.nik: order.name for order in orders.values() if order.nik and order.name}


def listed_technicians(orders: dict[str, Order], requests: list[Request]) -> dict[str, tuple[str, str]]:
    names = technician_names(orders)
    owners: dict[str, set[str]] = defaultdict(set)
    for nik, name in names.items():
        owners[name_key(name)].add(nik)
    result = {}
    for item in requests:
        key, order = name_key(item.technician), orders.get(item.internet)
        if not key or order is None or order.status in CLOSED:
            continue
        nik = next(iter(owners[key])) if len(owners.get(key, ())) == 1 else ""
        result[item.internet] = (nik, names.get(nik, key))
    return result


def compare_list(orders: list[Order], listed: dict[str, tuple[str, str]]) -> dict[str, int]:
    counts: Counter = Counter()
    for order in orders:
        if order.internet in listed:
            held = order.status == CARRIED and order.nik
            counts["belum" if not held else "sama" if order.nik == listed[order.internet][0] else "beda"] += 1
    return {"total": sum(counts.values()), **{name: counts[name] for name in ("sama", "beda", "belum")}}


def requests_to_close(requests: list[Request], orders: dict[str, Order]) -> list[Request]:
    return [item for item in requests if is_request(item.status) and item.internet in orders and orders[item.internet].status in CLOSED]


def date_window(today: date, days: int) -> list[str]:
    return [(today - timedelta(days=offset)).isoformat() for offset in range(days - 1, -1, -1)]


def technician_table(orders: list[Order], days: list[str], listed: dict[str, tuple[str, str]], names: dict[str, str]) -> list[dict[str, Any]]:
    closed: dict[str, Counter] = defaultdict(Counter)
    carried: Counter = Counter()
    planned = Counter(listed[order.internet] for order in orders if order.internet in listed)
    for order in orders:
        if not order.nik:
            continue
        if order.status in CLOSED and order.day in days:
            closed[order.nik][order.day] += 1
        elif order.status == CARRIED:
            carried[order.nik] += 1
    people = {(nik, names.get(nik, UNNAMED)) for nik in set(closed) | set(carried)} | set(planned)
    table = [
        {"nik": nik, "nama": name, "harian": [closed[nik][day] if nik else 0 for day in days],
         "total": sum(closed[nik].values()) if nik else 0, "dibawa": carried[nik] if nik else 0, "daftar": planned[(nik, name)]}
        for nik, name in people
    ]
    return sorted(table, key=lambda item: (-item["total"], -item["dibawa"] - item["daftar"], item["nama"], item["nik"]))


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
        self.names = technician_names(orders)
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


def recommend(rows: list[dict[str, Any]], neighbours: Neighbours) -> list[dict[str, Any]]:
    cabinets: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        odp, odc = row["lokasi"]
        cabinets[odc or "ODC belum terbaca"][odp or "ODP belum terbaca"].append({name: value for name, value in row.items() if name != "lokasi"})
    result = []
    for odc, points in cabinets.items():
        groups = [{"odp": odp, "jumlah": len(part), "order": sorted(part, key=lambda row: (not row["req_mati"], row["internet"])),
                   "saran": None if all(row["teknisi"] or row["dibawa"] for row in part) else neighbours.suggest(odp, odc)}
                  for odp, part in points.items()]
        groups.sort(key=lambda group: (-group["jumlah"], group["odp"]))
        result.append({"odc": odc, "jumlah": sum(group["jumlah"] for group in groups), "odp": groups})
    return sorted(result, key=lambda cabinet: (-cabinet["jumlah"], cabinet["odc"]))


def ticket_view(orders: dict[str, Order], requests: list[Request], tickets: dict[str, Ticket], neighbours: Neighbours,
                listed: dict[str, tuple[str, str]], sto: str, area: str) -> tuple[dict[str, int], dict[str, Any]]:
    by_internet = {item.internet: item for item in requests}
    rows = []
    for ticket in tickets.values():
        order, item = orders.get(ticket.internet), by_internet.get(ticket.internet)
        if order is None or order.status in CLOSED or not in_scope(order.sto, sto, area):
            continue
        planned = listed.get(order.internet)
        holder = (order.nik, order.name or UNNAMED) if order.status == CARRIED and order.nik else None
        rows.append({"internet": order.internet, "external": ticket.external, "incident": ticket.incident, "sto": order.sto,
                     "hvc": item.tier.replace("HVC_", "") if item else "", "teknisi": planned[1] if planned else "", "dibawa": holder[1] if holder else "",
                     "tactical": tactical_note(order, holder, None, holder or ("", "")), "req_mati": bool(item and is_request(item.status)),
                     "lokasi": split_odp(item.odp if item and split_odp(item.odp)[0] else ticket.odp)})
    chosen = {"req_mati": [row for row in rows if row["req_mati"]], "belum": [row for row in rows if not row["req_mati"]], "total": rows}
    counts = {**{name: len(part) for name, part in chosen.items()}, "external": sum(bool(row["external"]) for row in rows),
              "incident": sum(bool(row["incident"]) for row in rows), "di_luar": sum(internet not in orders for internet in tickets)}
    views = {}
    for name, part in chosen.items():
        cabinets = recommend(part, neighbours)
        views[name] = {"jumlah": len(part), "berteknisi": sum(bool(row["teknisi"]) for row in part), "odp_sama": shared_points(cabinets), "odc": cabinets}
    return counts, views


def shared_points(cabinets: list[dict[str, Any]]) -> dict[str, int]:
    shared = [group["jumlah"] for cabinet in cabinets for group in cabinet["odp"] if group["jumlah"] > 1 and group["odp"].startswith("ODP-")]
    return {"order": sum(shared), "titik": len(shared)}


def tactical_note(order: Order, holder: tuple[str, str] | None, planned: tuple[str, str] | None, who: tuple[str, str]) -> str:
    if holder and who != holder:
        return f"Dibawa {holder[1]}"
    if holder:
        return f"Dibawa, di {LIST_NAME}: {planned[1]}" if planned and planned[0] != holder[0] else "Dibawa"
    return {OPEN: "Masih open", CARRIED: "Assign tanpa NIK"}.get(order.status, order.status.capitalize())


def carried_orders(orders: dict[str, Order], requests: list[Request], person: tuple[str, str] | None = None, sto: str = "", area: str = "", tickets: dict[str, Ticket] | None = None) -> list[dict[str, Any]]:
    by_internet, listed = {item.internet: item for item in requests}, listed_technicians(orders, requests)
    rows, points = [], Counter()
    for order in orders.values():
        if order.status in CLOSED or not in_scope(order.sto, sto, area):
            continue
        planned = listed.get(order.internet)
        holder = (order.nik, order.name or UNNAMED) if order.status == CARRIED and order.nik else None
        same = bool(holder and planned and holder[0] == planned[0])
        item = by_internet.get(order.internet)
        ticket = (tickets or {}).get(order.internet)
        odp = (split_odp(item.odp)[0] if item else "") or (split_odp(ticket.odp)[0] if ticket else "")
        for who, source in ((holder, BOTH if same else TACTICAL), (None if same else planned, LIST_NAME)):
            if who is None or (person and (who[0] != person[0] or (not who[0] and who[1] != person[1]))):
                continue
            external, incident = ticket_pair(order, ticket)
            points[(who[0] or who[1], odp)] += bool(odp)
            rows.append({"nik": who[0], "nama": who[1], "internet": order.internet, "sto": order.sto, "sa": area_of(order.sto), "external": external, "incident": incident,
                         "odp": odp, "aktivitas": order.activity, "request_mati": bool(item and is_request(item.status)),
                         "sumber": source, "tactical": tactical_note(order, holder, planned, who)})
    for row in rows:
        row["odp_sama"] = points[(row["nik"] or row["nama"], row["odp"])] if row["odp"] else 0
    return sorted(rows, key=lambda row: (row["nama"], row["nik"], not row["request_mati"], row["odp"] or "~", row["internet"]))


def build(orders: dict[str, Order], requests: list[Request], today: date, days: int = 14, sto: str = "", area: str = "", tickets: dict[str, Ticket] | None = None) -> dict[str, Any]:
    tickets = tickets or {}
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
        elif order.status == OPEN and order.internet in tickets:
            groups["siap"].append((item, order))
        else:
            groups["tanpa_tiket" if order.status == OPEN else "kendala"].append((item, order))
    carried = [order for order in scoped if order.status == CARRIED]
    listed = listed_technicians(orders, requests)
    ticket_counts, views = ticket_view(orders, requests, tickets, Neighbours(orders, requests), listed, sto, area)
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
        "tiket": ticket_counts,
        "rekomendasi": views,
        "daftar": compare_list(scoped, listed),
        "teknisi": technician_table(scoped, window, listed, technician_names(orders)),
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


def read_tickets(payload: Any) -> dict[str, Ticket]:
    datetime.fromisoformat(str(payload.get("waktu") or ""))
    rows = payload.get("baris")
    if not isinstance(rows, list) or not rows or len(rows) != payload.get("jumlah"):
        raise ValueError("JUMLAH_TIKET_TIDAK_SESUAI")
    tickets: dict[str, Ticket] = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != len(Ticket._fields) or not all(isinstance(value, str) and len(value) <= 200 for value in row):
            raise ValueError("BARIS_TIKET_TIDAK_VALID")
        ticket = Ticket(*row)
        if not ticket.internet.isdigit() or ticket.internet in tickets or not (ticket.external or ticket.incident):
            raise ValueError("BARIS_TIKET_TIDAK_VALID")
        tickets[ticket.internet] = ticket
    return tickets
