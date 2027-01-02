from __future__ import annotations

import hashlib
from dataclasses import dataclass

import bima_hybrid_store
import postgres_store


class VersionUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class LiveVersion:
    label: str
    refreshing: bool


def read_live_version() -> LiveVersion:
    source = bima_hybrid_store.health(postgres_store)
    if source["status"] == "UNAVAILABLE":
        raise VersionUnavailable("Status sumber order tidak terbaca")
    marks = (source.get("version"), postgres_store.fetch_assignment_activity_marks())
    return LiveVersion(
        label=hashlib.sha256(repr(marks).encode()).hexdigest()[:24],
        refreshing=source["status"] == "PROCESSING",
    )
