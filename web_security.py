from __future__ import annotations

import hashlib
import logging
import os
import secrets
import threading
import time
from collections import deque
from urllib.parse import urlsplit

from flask import Flask, flash, g, jsonify, redirect, request, session

security_logger = logging.getLogger("security")

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CSRF_SESSION_KEY = "csrf_token"
CSRF_FORM_FIELD = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"
SIGNED_TELEGRAM_HEADER = "X-Telegram-Init-Data"
HEADER_AUTHENTICATED_PREFIXES = ("/api/internal/", "/api/ont/jobs")
TELEGRAM_MINIAPP_PATHS = ("/miniapp/", "/konseling", "/siklus-provisioning")
TELEGRAM_WEB_ORIGINS = "https://web.telegram.org"
STALE_PAGE_MESSAGE = "Sesi halaman kedaluwarsa. Muat ulang halaman lalu coba lagi."


def csrf_token() -> str:
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def csp_nonce() -> str:
    if "csp_nonce" not in g:
        g.csp_nonce = secrets.token_urlsafe(18)
    return g.csp_nonce


def trusted_hosts() -> set[str]:
    hosts = {request.host.lower()}
    public_base_url = os.getenv("WEB_PUBLIC_BASE_URL", "").strip()
    if public_base_url:
        hosts.add(urlsplit(public_base_url).netloc.lower())
    return hosts


def request_source_host() -> str | None:
    source = request.headers.get("Origin") or request.headers.get("Referer") or ""
    if not source or source == "null":
        return None
    return urlsplit(source).netloc.lower()


def submitted_csrf_token() -> str:
    return request.headers.get(CSRF_HEADER) or request.form.get(CSRF_FORM_FIELD, "")


def is_header_authenticated_request() -> bool:
    return request.path.startswith(HEADER_AUTHENTICATED_PREFIXES) or bool(request.headers.get(SIGNED_TELEGRAM_HEADER))


def wants_json_response() -> bool:
    accepted = request.accept_mimetypes
    return request.is_json or request.path.startswith("/api/") or accepted["application/json"] > accepted["text/html"]


def stale_page_response():
    if wants_json_response():
        return jsonify(ok=False, error=STALE_PAGE_MESSAGE), 400
    flash(STALE_PAGE_MESSAGE, "danger")
    referer = urlsplit(request.headers.get("Referer", ""))
    is_local_path = referer.path.startswith("/") and not referer.path.startswith("//") and "\\" not in referer.path
    back_path = referer.path if referer.netloc.lower() in trusted_hosts() and is_local_path else "/"
    return redirect(back_path, code=303)


def enforce_csrf():
    if request.method not in UNSAFE_METHODS or is_header_authenticated_request():
        return None
    source_host = request_source_host()
    if source_host is not None and source_host not in trusted_hosts():
        security_logger.warning("CSRF cross-origin ditolak: %s %s dari %s", request.method, request.path, source_host)
        return jsonify(ok=False, error="Permintaan ditolak."), 403
    expected = session.get(CSRF_SESSION_KEY, "")
    if expected and secrets.compare_digest(expected, submitted_csrf_token()):
        return None
    if request.is_json and source_host is not None:
        return None
    security_logger.info("Token CSRF kedaluwarsa/tidak ada: %s %s", request.method, request.path)
    return stale_page_response()


def content_security_policy(nonce: str, frame_ancestors: str) -> str:
    directives = [
        "default-src 'self'",
        f"script-src 'self' 'nonce-{nonce}' https://telegram.org",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob: https://tile.openstreetmap.org https://*.tile.openstreetmap.org",
        "media-src 'self' blob:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "frame-src https://www.google.com https://maps.google.com",
        "worker-src 'self' blob:",
        "base-uri 'self'",
        "form-action 'self'",
        f"frame-ancestors {frame_ancestors}",
        "object-src 'none'",
    ]
    return "; ".join(directives)


def apply_security_headers(response):
    is_miniapp = request.path.startswith(TELEGRAM_MINIAPP_PATHS)
    frame_ancestors = TELEGRAM_WEB_ORIGINS if is_miniapp else "'none'"
    headers = response.headers
    headers.setdefault("Content-Security-Policy", content_security_policy(csp_nonce(), frame_ancestors))
    if not is_miniapp:
        headers.setdefault("X-Frame-Options", "DENY")
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    headers.setdefault("X-Robots-Tag", "noindex, nofollow, noai")
    return response


def client_fingerprint() -> str:
    user_agent = request.headers.get("User-Agent", "")
    return hashlib.sha256(user_agent.encode("utf-8")).hexdigest()[:32]


class LoginThrottle:
    def __init__(self, max_failures: int = 5, window_seconds: int = 900, lock_seconds: int = 900, max_failures_per_ip: int = 20):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self.lock_seconds = lock_seconds
        self.max_failures_per_ip = max_failures_per_ip
        self.failures: dict[str, deque[float]] = {}
        self.locked_until: dict[str, float] = {}
        self.guard = threading.Lock()

    def keys_for(self, username: str, client_ip: str) -> list[tuple[str, int]]:
        return [("user:" + username.strip().lower(), self.max_failures), ("ip:" + client_ip, self.max_failures_per_ip)]

    def seconds_until_unlocked(self, username: str, client_ip: str) -> int:
        now = time.monotonic()
        with self.guard:
            remaining = [self.locked_until.get(key, 0) - now for key, _ in self.keys_for(username, client_ip)]
        return max(0, int(max(remaining)))

    def record_failure(self, username: str, client_ip: str) -> None:
        now = time.monotonic()
        with self.guard:
            for key, limit in self.keys_for(username, client_ip):
                recent = self.failures.setdefault(key, deque())
                recent.append(now)
                while recent and now - recent[0] > self.window_seconds:
                    recent.popleft()
                if len(recent) >= limit:
                    self.locked_until[key] = now + self.lock_seconds
                    recent.clear()
                    security_logger.warning("Login dikunci sementara untuk %s", key)

    def record_success(self, username: str, client_ip: str) -> None:
        with self.guard:
            user_key = self.keys_for(username, client_ip)[0][0]
            self.failures.pop(user_key, None)
            self.locked_until.pop(user_key, None)


def install(app: Flask) -> None:
    app.jinja_env.globals.update(csrf_token=csrf_token, csp_nonce=csp_nonce)
    app.before_request(enforce_csrf)
    app.after_request(apply_security_headers)
