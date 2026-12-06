from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
from pathlib import Path


def default_store_path() -> Path:
    return Path(os.getenv("WEB_RATE_LIMIT_STORE") or Path(tempfile.gettempdir()) / "gita_web_rate_limit.sqlite3")


class LocalStore:
    def __init__(self, path: Path, schema: tuple[str, ...]):
        self.path = path
        self.schema = schema
        self.connections = threading.local()

    def connection(self) -> sqlite3.Connection:
        connection = getattr(self.connections, "value", None)
        if connection is None:
            connection = sqlite3.connect(self.path, timeout=0.2, isolation_level=None)
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=OFF")
            for statement in self.schema:
                connection.execute(statement)
            self.connections.value = connection
        return connection
