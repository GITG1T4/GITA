from datetime import datetime
import threading
import time

from gita.config import GSHEET_WRITE_MIN_INTERVAL_SECONDS


GSHEET_WRITE_LOCK = threading.Lock()


GSHEET_LAST_WRITE_AT = 0.0


def is_transient_google_sheet_error(exc: Exception) -> bool:
    status_code = getattr(getattr(exc, "response", None), "status_code", None)
    if status_code in {429, 500, 502, 503, 504}:
        return True
    text = str(exc).lower()
    transient_markers = (
        "service is currently unavailable",
        "temporarily unavailable",
        "internal error",
        "backend error",
        "rate limit",
        "quota",
        "timeout",
        "timed out",
        "connection reset",
    )
    return any(marker in text for marker in transient_markers)


def is_google_sheet_quota_error(exc: Exception) -> bool:
    status_code = getattr(getattr(exc, "response", None), "status_code", None)
    text = str(exc).lower()
    return status_code == 429 or "quota exceeded" in text or "write requests per minute" in text


def get_google_retry_after_seconds(exc: Exception) -> int | None:
    headers = getattr(getattr(exc, "response", None), "headers", None) or {}
    retry_after = headers.get("Retry-After") if hasattr(headers, "get") else None
    if not retry_after:
        return None
    try:
        return max(0, int(float(str(retry_after).strip())))
    except ValueError:
        return None


def wait_for_gsheet_write_slot() -> None:
    global GSHEET_LAST_WRITE_AT
    if GSHEET_WRITE_MIN_INTERVAL_SECONDS <= 0:
        return

    with GSHEET_WRITE_LOCK:
        elapsed = time.monotonic() - GSHEET_LAST_WRITE_AT
        remaining = GSHEET_WRITE_MIN_INTERVAL_SECONDS - elapsed
        if remaining > 0:
            time.sleep(remaining)
        GSHEET_LAST_WRITE_AT = time.monotonic()


def parse_sheet_timestamp(value: str) -> datetime | None:
    for fmt in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    return None
