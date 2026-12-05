"""Safely forward a manually forwarded KPRO OTP to one waiting n8n session.

The Telegram Bot API cannot read a user's chat with another bot.  This module
therefore accepts only a message *forwarded by an owner* from the configured
KPRO verification bot.  It never persists or logs the OTP.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

import requests


_OTP_PATTERNS = (
    re.compile(r"\bYour\s+OTP\s+Code\s+is\s*(?P<otp>\d{4,8})\b", re.IGNORECASE),
    re.compile(r"\bOTP\s*(?:Code)?\s*[:=]\s*(?P<otp>\d{4,8})\b", re.IGNORECASE),
)
_SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{11,127}$")


@dataclass(frozen=True)
class KproOtpRelayConfig:
    enabled: bool
    source_username: str
    n8n_base_url: str
    ttl_seconds: int


@dataclass
class KproOtpRelaySession:
    session_id: str
    callback_url: str
    expires_at: datetime


def load_config(environ: dict[str, str] | None = None) -> KproOtpRelayConfig:
    values = environ if environ is not None else os.environ
    ttl_text = str(values.get("KPRO_OTP_RELAY_TTL_SECONDS", "300") or "300").strip()
    try:
        ttl_seconds = int(ttl_text)
    except ValueError:
        ttl_seconds = 300
    return KproOtpRelayConfig(
        enabled=str(values.get("KPRO_OTP_RELAY_ENABLED", "false")).strip().lower()
        in {"1", "true", "yes", "on"},
        source_username=str(
            values.get("KPRO_OTP_RELAY_SOURCE_USERNAME", "kproverification_newbot")
        ).strip().lstrip("@").lower(),
        n8n_base_url=str(values.get("KPRO_OTP_RELAY_N8N_BASE_URL", "")).strip().rstrip("/"),
        ttl_seconds=max(60, min(ttl_seconds, 600)),
    )


def validate_session_id(value: str) -> str | None:
    session_id = str(value or "").strip()
    return session_id if _SESSION_ID_PATTERN.fullmatch(session_id) else None


def validate_callback_url(value: str, *, n8n_base_url: str) -> str | None:
    """Only accept an HTTPS n8n wait-webhook URL under the configured host."""
    try:
        candidate = urlparse(str(value or "").strip())
        base = urlparse(n8n_base_url)
    except ValueError:
        return None
    if (
        candidate.scheme != "https"
        or not candidate.netloc
        or candidate.netloc != base.netloc
        or not candidate.path.startswith("/webhook-waiting/")
    ):
        return None
    return candidate.geturl()


def extract_otp(text: str) -> str | None:
    for pattern in _OTP_PATTERNS:
        match = pattern.search(text or "")
        if match:
            return match.group("otp")
    return None


def make_session(
    session_id: str, callback_url: str, *, now: datetime, ttl_seconds: int
) -> KproOtpRelaySession:
    return KproOtpRelaySession(
        session_id=session_id,
        callback_url=callback_url,
        expires_at=now + timedelta(seconds=ttl_seconds),
    )


def session_is_active(session: KproOtpRelaySession | None, *, now: datetime) -> bool:
    return session is not None and now < session.expires_at


def forwarded_source_username(message: Any) -> str:
    """Return original bot username from a PTB forward-origin object."""
    origin = getattr(message, "forward_origin", None)
    sender = getattr(origin, "sender_user", None)
    username = getattr(sender, "username", None)
    return str(username or "").strip().lstrip("@").lower()


def deliver_otp(config: KproOtpRelayConfig, session: KproOtpRelaySession, otp: str) -> None:
    """Deliver the OTP once.  Response content and OTP are deliberately ignored."""
    if not config.n8n_base_url:
        raise RuntimeError("Webhook n8n relay belum dikonfigurasi.")
    try:
        response = requests.post(
            session.callback_url,
            json={"session_id": session.session_id, "otp": otp},
            timeout=15,
        )
    except requests.RequestException as exc:
        raise RuntimeError("Webhook n8n tidak dapat dihubungi.") from exc
    if not response.ok:
        raise RuntimeError(f"Webhook n8n menolak callback (HTTP {response.status_code}).")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
