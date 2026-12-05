from dataclasses import dataclass
from math import asin, cos, isfinite, radians, sin, sqrt
from urllib.parse import urlencode


@dataclass(frozen=True)
class Order:
    no_internet: str
    sto: str
    status: str
    insera: str = ""
    contact: str = ""
    note: str = ""
    name: str = ""
    address: str = ""
    package: str = ""
    coordinates: tuple[float, float] | None = None
    replacement_type: str = ""
    old_type: str = ""
    old_serial: str = ""
    speed_mbps: str = ""
    ticket_dsc: str = ""
    tactical_ticket: str = ""
    new_serial: str = ""
    calling_result: str = ""


def coordinates(latitude, longitude):
    try:
        lat, lon = float(latitude), float(longitude)
    except (ValueError, TypeError, OverflowError):
        return None
    if not (isfinite(lat) and isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return (lat, lon)


def distance_meters(origin, target):
    lat1, lon1 = map(radians, origin)
    lat2, lon2 = map(radians, target)
    a = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 12_742_000 * asin(sqrt(min(1.0, a)))


def open_orders(orders, sto, origin=None, *, radius_meters=1000):
    selected = []
    if origin is not None and coordinates(*origin) is None:
        raise ValueError("INVALID_TECHNICIAN_LOCATION")
    for order in orders:
        if (sto and order.sto.strip().upper() != sto.strip().upper()) or order.status.strip().upper() != "OPEN":
            continue
        if origin is None:
            selected.append((order, None))
        elif order.coordinates is not None and coordinates(*order.coordinates) is not None:
            meters = distance_meters(origin, order.coordinates)
            if meters <= radius_meters:
                selected.append((order, meters))
    return sorted(selected, key=lambda item: (item[1] or 0, item[0].no_internet))


def map_link(order):
    point = coordinates(*order.coordinates) if order.coordinates is not None else None
    if point is not None:
        return "https://www.google.com/maps/search/?" + urlencode({
            "api": 1, "query": f"{point[0]},{point[1]}",
        })
    return None
