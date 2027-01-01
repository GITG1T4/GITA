from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

STATE_PATH = Path(__file__).resolve().parents[2] / "run" / "owner_topics.json"

WO_PALANGKARAYA = "WO_PALANGKARAYA"
WO_MUARA_TEWEH = "WO_MUARA_TEWEH"
ALERT = "ALERT"
APPROVAL = "PERSETUJUAN"
REPORT = "LAPORAN"
SYSTEM = "SISTEM"
LOGIN = "LOGIN_OTP"
ASK_AI = "TANYA_AI"

TITLES = {
    WO_PALANGKARAYA: "WO SA PALANGKARAYA",
    WO_MUARA_TEWEH: "WO SA MUARA TEWEH",
    ALERT: "ALERT",
    APPROVAL: "PERSETUJUAN",
    REPORT: "LAPORAN",
    SYSTEM: "SISTEM",
    LOGIN: "LOGIN & OTP",
    ASK_AI: "TANYA AI",
}
JOB_TOPICS = (
    ("session_watchdog", ALERT),
    ("bima_kpro_freshness", ALERT),
    ("ffg_los_alert", ALERT),
    ("personal_reminder", ALERT),
    ("owner_approval_reminder", APPROVAL),
    ("ont_tactical_login", LOGIN),
    ("ffg_cycle_report", REPORT),
    ("order_ont_", REPORT),
    ("ont_daily_brief", REPORT),
    ("work_order_progress_report", REPORT),
    ("hourly_order", REPORT),
    ("daily_ps_", REPORT),
    ("kpro_report_capture", REPORT),
    ("tactical_auto_summary", REPORT),
    ("attendance_control", REPORT),
    ("schedule_notification", REPORT),
    ("final_report", REPORT),
)
FAILURE_MARKS = ("❌", "⚠️")


@dataclass(frozen=True)
class Routes:
    group: int
    topics: dict[str, int] = field(default_factory=dict)
    active: bool = True


class Origin(NamedTuple):
    category: str = APPROVAL
    private: bool = False
    in_group: bool = False
    thread: int | None = None
    from_job: bool = False


class Place(NamedTuple):
    group: int
    thread: int | None


ORIGIN: ContextVar[Origin] = ContextVar("owner_topic_origin", default=Origin())
_cache: dict[str, Any] = {"stamp": None, "routes": None}


def owner_id() -> str:
    return os.getenv("TELEGRAM_OWNER_CHAT_ID", "").strip()


def stored_routes() -> Routes | None:
    try:
        status = STATE_PATH.stat()
        stamp = (str(STATE_PATH), status.st_mtime_ns, status.st_size)
        if _cache["stamp"] != stamp:
            saved = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            topics = {name: int(thread) for name, thread in saved["topics"].items() if name in TITLES}
            _cache.update(stamp=stamp, routes=Routes(int(saved["group"]), topics, bool(saved["active"])))
        return _cache["routes"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def active_routes() -> Routes | None:
    routes = stored_routes()
    return routes if routes and routes.active and routes.group < 0 and owner_id().isdigit() else None


def save_routes(routes: Routes) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps({"group": routes.group, "topics": routes.topics, "active": routes.active}), encoding="utf-8")
    temporary.replace(STATE_PATH)


def job_category(name: str) -> str:
    return next((category for prefix, category in JOB_TOPICS if str(name).startswith(prefix)), SYSTEM)


def origin_of(user_id: Any, chat_id: Any, thread: int | None) -> Origin:
    if str(user_id) != owner_id():
        return Origin()
    if str(chat_id) == owner_id():
        return Origin(private=True)
    routes = active_routes()
    if routes and str(chat_id) == str(routes.group):
        return Origin(in_group=True, thread=thread)
    return Origin()


@contextmanager
def use(category: str) -> Iterator[None]:
    origin = ORIGIN.get()
    token = ORIGIN.set(origin if origin.private or origin.in_group else origin._replace(category=category))
    try:
        yield
    finally:
        ORIGIN.reset(token)


def place_for(chat_id: Any, text: str = "") -> Place | None:
    routes = active_routes()
    origin = ORIGIN.get()
    if routes is None or str(chat_id) != owner_id() or origin.private:
        return None
    if origin.in_group:
        return Place(routes.group, origin.thread)
    category = origin.category
    if category == SYSTEM and str(text or "").startswith(FAILURE_MARKS):
        category = ALERT
    thread = routes.topics.get(category)
    return Place(routes.group, thread) if thread else None


def is_owner_group(chat_id: Any) -> bool:
    routes = active_routes()
    return bool(routes and str(chat_id) == str(routes.group))


def is_personal(chat: Any) -> bool:
    return bool(chat and (chat.type == "private" or is_owner_group(getattr(chat, "id", None))))


def owner_chat(chat_id: Any) -> str:
    routes = stored_routes()
    return owner_id() if routes and str(chat_id) == str(routes.group) else str(chat_id)
