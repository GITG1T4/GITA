from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gita.technician_progress.model import Order, Request, read_orders

FOLDER = Path(__file__).resolve().parents[2] / "run"
ORDERS_FILE = "progres_teknisi_order.json"
REQUESTS_FILE = "progres_teknisi_request_mati.json"


@dataclass(frozen=True)
class Snapshot:
    orders: dict[str, Order]
    orders_time: str
    requests: list[Request]
    requests_time: str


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
    write_private((folder or FOLDER) / REQUESTS_FILE, {"waktu": time, "permintaan": [list(item) for item in requests]})


def load_requests(folder: Path | None = None) -> tuple[list[Request], str]:
    try:
        payload = json.loads(((folder or FOLDER) / REQUESTS_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], ""
    return [Request(*item) for item in payload["permintaan"]], payload["waktu"]


_lock = threading.Lock()
_cached: tuple[Any, Snapshot] | None = None


def _version(folder: Path) -> tuple[Any, ...]:
    versions = []
    for name in (ORDERS_FILE, REQUESTS_FILE):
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
            _cached = (version, Snapshot(read_orders(payload), payload["waktu"], requests, requests_time))
        return _cached[1]
