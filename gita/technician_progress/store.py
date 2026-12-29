from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gita.technician_progress.model import Order, Request, Ticket, read_orders, read_tickets

FOLDER = Path(__file__).resolve().parents[2] / "run"
ORDERS_FILE = "progres_teknisi_order.json"
REQUESTS_FILE = "progres_teknisi_request_mati.json"
TICKETS_FILE = "progres_teknisi_tiket.json"


@dataclass(frozen=True)
class Snapshot:
    orders: dict[str, Order]
    orders_time: str
    requests: list[Request]
    requests_time: str
    tickets: dict[str, Ticket]
    tickets_time: str
    devices: dict[str, str] = field(default_factory=dict)


def write_private(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
    os.replace(temporary, path)


def save_orders(payload: dict[str, Any], folder: Path | None = None) -> None:
    write_private((folder or FOLDER) / ORDERS_FILE, payload)


def save_requests(requests: list[Request], time: str, folder: Path | None = None) -> None:
    write_private((folder or FOLDER) / REQUESTS_FILE, {"waktu": time, "permintaan": [list(item)[:-1] for item in requests],
                                                      "teknisi": [item.technician for item in requests]})


def save_tickets(payload: dict[str, Any], folder: Path | None = None) -> None:
    write_private((folder or FOLDER) / TICKETS_FILE, payload)


def load_tickets(folder: Path | None = None) -> tuple[dict[str, Ticket], str]:
    try:
        payload = json.loads(((folder or FOLDER) / TICKETS_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}, ""
    return read_tickets(payload), payload["waktu"]


def load_devices(folder: Path | None = None) -> dict[str, str]:
    try:
        devices = json.loads(((folder or FOLDER) / TICKETS_FILE).read_text(encoding="utf-8")).get("tipe_ont")
    except FileNotFoundError:
        return {}
    if not isinstance(devices, dict):
        return {}
    return {internet: name for internet, name in devices.items() if internet.isdigit() and isinstance(name, str) and 0 < len(name) <= 60}


def load_requests(folder: Path | None = None) -> tuple[list[Request], str]:
    try:
        payload = json.loads(((folder or FOLDER) / REQUESTS_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], ""
    rows = payload["permintaan"]
    names = payload.get("teknisi") or [""] * len(rows)
    return [Request(*item, name) for item, name in zip(rows, names, strict=True)], payload["waktu"]


_lock = threading.Lock()
_cached: tuple[Any, Snapshot] | None = None


def _version(folder: Path) -> tuple[Any, ...]:
    versions = []
    for name in (ORDERS_FILE, REQUESTS_FILE, TICKETS_FILE):
        try:
            state = (folder / name).stat()
            versions.append((state.st_mtime_ns, state.st_size))
        except FileNotFoundError:
            versions.append(None)
    return (str(folder), *versions)


def load_snapshot(folder: Path | None = None) -> Snapshot:
    global _cached
    folder = folder or FOLDER
    with _lock:
        version = _version(folder)
        if _cached is None or _cached[0] != version:
            payload = json.loads((folder / ORDERS_FILE).read_text(encoding="utf-8"))
            requests, requests_time = load_requests(folder)
            _cached = (version, Snapshot(read_orders(payload), payload["waktu"], requests, requests_time, *load_tickets(folder), load_devices(folder)))
        return _cached[1]
