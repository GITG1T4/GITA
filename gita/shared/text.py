import base64
from html import escape
from html import unescape
import json
from pathlib import Path
import re
from typing import Any

from gita.config import REPORT_SEPARATOR


def normalize_text(value: str) -> str:
    return " ".join(value.strip().split())


def normalize_name_key(value: str) -> str:
    return normalize_text(value).upper()


def report_title(title: str) -> str:
    return f"<b>{escape(title)}</b>"


def report_section(title: str, body: str) -> str:
    return f"{REPORT_SEPARATOR}\n{report_title(title)}\n{body}"


def split_telegram_text(text: str, limit: int = 3800) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in text.splitlines():
        extra = len(line) + 1
        if current and current_len + extra > limit:
            chunks.append("\n".join(current))
            current = []
            current_len = 0
        current.append(line)
        current_len += extra
    if current:
        chunks.append("\n".join(current))
    return chunks


def format_rupiah(value: int | str) -> str:
    digits = int(re.sub(r"\D+", "", str(value)) or "0")
    return f"Rp {digits:,}".replace(",", ".")


def parse_positive_integer(value: str) -> int | None:
    digits = re.sub(r"\D+", "", value or "")
    if not digits:
        return None
    try:
        parsed = int(digits)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def safe_parse_json_object(text: str) -> dict[str, Any]:
    cleaned = normalize_text(text)
    if not cleaned:
        return {}
    try:
        payload = json.loads(cleaned)
        return payload if isinstance(payload, dict) else {}
    except Exception:
        pass
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not match:
        return {}
    try:
        payload = json.loads(match.group(0))
        return payload if isinstance(payload, dict) else {}
    except Exception:
        return {}


def image_file_to_base64(file_path: str) -> str:
    return base64.b64encode(Path(file_path).read_bytes()).decode("utf-8")


def strip_html_report(text: str) -> str:
    without_breaks = text.replace("<br>", "\n").replace("<br/>", "\n").replace("<br />", "\n")
    without_tags = re.sub(r"<[^>]+>", "", without_breaks)
    return unescape(without_tags).strip()
