from __future__ import annotations

import json
import logging
import sqlite3
import time

from gita.web.local_store import LocalStore, default_store_path

logger = logging.getLogger(__name__)

MAX_DOCUMENTS = 3
KEEP_SECONDS = 12 * 3600


class UploadContextStore:
    def __init__(self, path=None):
        self.store = LocalStore(path or default_store_path().with_name("gita_web_upload_context.sqlite3"), (
            "CREATE TABLE IF NOT EXISTS upload_contexts (conversation TEXT PRIMARY KEY, documents TEXT NOT NULL, saved_at REAL NOT NULL) WITHOUT ROWID",
        ))

    def documents(self, conversation: str) -> list[dict[str, str]]:
        try:
            row = self.store.connection().execute(
                "SELECT documents FROM upload_contexts WHERE conversation = ? AND saved_at >= ?",
                (conversation, time.time() - KEEP_SECONDS),
            ).fetchone()
        except sqlite3.Error:
            logger.exception("Dokumen percakapan tidak bisa dibaca")
            return []
        return json.loads(row[0]) if row else []

    def add(self, conversation: str, name: str, text: str) -> None:
        documents = [*self.documents(conversation), {"name": name, "text": text}][-MAX_DOCUMENTS:]
        now = time.time()
        connection = self.store.connection()
        connection.execute("DELETE FROM upload_contexts WHERE saved_at < ?", (now - KEEP_SECONDS,))
        connection.execute(
            "INSERT INTO upload_contexts (conversation, documents, saved_at) VALUES (?, ?, ?) "
            "ON CONFLICT (conversation) DO UPDATE SET documents = excluded.documents, saved_at = excluded.saved_at",
            (conversation, json.dumps(documents), now),
        )

    def clear(self, conversation: str) -> None:
        try:
            self.store.connection().execute("DELETE FROM upload_contexts WHERE conversation = ?", (conversation,))
        except sqlite3.Error:
            logger.exception("Dokumen percakapan tidak bisa dihapus")
