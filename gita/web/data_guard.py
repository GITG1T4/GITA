from __future__ import annotations

import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, request, session

security_logger = logging.getLogger("security")

MAX_PAGE_LENGTH = 100
MAX_SEARCH_LENGTH = 100
MAX_FILTER_LENGTH = 60
REQUESTS_PER_MINUTE = 120
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
STALE_TABLE_MESSAGE = "Data tabel tidak bisa dimuat. Muat ulang halaman lalu coba lagi."

ajax = Blueprint("ajax", __name__, url_prefix="/ajax")


class AccountRateLimiter:
    def __init__(self, limit: int, store_path: Path, window_seconds: int = 60):
        self.limit = limit
        self.store_path = store_path
        self.window_seconds = window_seconds
        self.connections = threading.local()

    def connection(self) -> sqlite3.Connection:
        connection = getattr(self.connections, "value", None)
        if connection is None:
            connection = sqlite3.connect(self.store_path, timeout=0.2, isolation_level=None)
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=OFF")
            connection.execute("CREATE TABLE IF NOT EXISTS request_windows (account TEXT NOT NULL, window INTEGER NOT NULL, hits INTEGER NOT NULL, PRIMARY KEY (account, window)) WITHOUT ROWID")
            self.connections.value = connection
        return connection

    def allow(self, account: str) -> bool:
        window = int(time.time()) // self.window_seconds
        try:
            connection = self.connection()
            hits = connection.execute(
                "INSERT INTO request_windows (account, window, hits) VALUES (?, ?, 1) "
                "ON CONFLICT (account, window) DO UPDATE SET hits = hits + 1 RETURNING hits",
                (account, window),
            ).fetchone()[0]
            if hits == 1:
                connection.execute("DELETE FROM request_windows WHERE window < ?", (window - 1,))
        except sqlite3.Error:
            security_logger.exception("Penyimpanan batas permintaan tidak tersedia; permintaan tetap dilayani")
            return True
        return hits <= self.limit


rate_limiter = AccountRateLimiter(REQUESTS_PER_MINUTE, Path(os.getenv("WEB_RATE_LIMIT_STORE") or Path(tempfile.gettempdir()) / "gita_web_rate_limit.sqlite3"))


class InvalidTableRequest(ValueError):
    pass


@dataclass(frozen=True)
class TableRequest:
    draw: int
    start: int
    length: int
    search: str

    def respond(self, rows: list[Any], total: int):
        return jsonify(draw=self.draw, recordsTotal=total, recordsFiltered=total, data=rows)


def bounded_int(name: str, minimum: int, maximum: int) -> int:
    try:
        value = int(request.form.get(name, ""))
    except ValueError as error:
        raise InvalidTableRequest(name) from error
    if not minimum <= value <= maximum:
        raise InvalidTableRequest(name)
    return value


def read_table_request() -> TableRequest:
    search = request.form.get("search[value]", "").strip()
    if len(search) > MAX_SEARCH_LENGTH:
        raise InvalidTableRequest("search")
    return TableRequest(
        draw=bounded_int("draw", 0, 2_000_000_000),
        start=bounded_int("start", 0, 10_000_000),
        length=bounded_int("length", 1, MAX_PAGE_LENGTH),
        search=search,
    )


def read_filter(name: str, allowed: frozenset[str] | None = None) -> str:
    value = request.form.get(name, "").strip()
    if len(value) > MAX_FILTER_LENGTH or (allowed is not None and value and value not in allowed):
        raise InvalidTableRequest(name)
    return value


def read_filter_list(name: str, max_items: int = 50) -> list[str]:
    values = [value.strip() for value in request.form.getlist(name) if value.strip()]
    if len(values) > max_items or any(len(value) > MAX_FILTER_LENGTH for value in values):
        raise InvalidTableRequest(name)
    return values


def read_date(name: str) -> str:
    value = request.form.get(name, "").strip()
    if value and not ISO_DATE.fullmatch(value):
        raise InvalidTableRequest(name)
    return value


def requesting_account() -> str:
    username = str(session.get("web_username") or "").strip().lower()
    return "user:" + username if username else "ip:" + str(request.remote_addr or "-")


@ajax.before_request
def guard_data_request():
    if request.headers.get("X-Requested-With") != "XMLHttpRequest":
        security_logger.info("Permintaan data tanpa penanda AJAX ditolak: %s", request.path)
        return jsonify(ok=False, error=STALE_TABLE_MESSAGE), 400
    account = requesting_account()
    if not rate_limiter.allow(account):
        security_logger.warning("Batas permintaan data terlampaui untuk %s di %s", account, request.path)
        return jsonify(ok=False, error="Terlalu banyak permintaan. Tunggu sebentar."), 429
    return None


@ajax.errorhandler(InvalidTableRequest)
def reject_invalid_table_request(error: InvalidTableRequest):
    security_logger.info("Parameter tabel tidak valid (%s) di %s", error, request.path)
    return jsonify(ok=False, error=STALE_TABLE_MESSAGE), 400


@ajax.after_request
def forbid_caching(response):
    response.headers["Cache-Control"] = "no-store"
    return response
