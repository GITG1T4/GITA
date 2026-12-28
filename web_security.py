from __future__ import annotations

import hashlib
import ipaddress
import logging
import os
import secrets
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, flash, g, jsonify, redirect, request, session

from gita.web.local_store import LocalStore, default_store_path

security_logger = logging.getLogger("security")

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CSRF_SESSION_KEY = "csrf_token"
CSRF_FORM_FIELD = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"
SIGNED_TELEGRAM_HEADER = "X-Telegram-Init-Data"
HEADER_AUTHENTICATED_PREFIXES = ("/api/internal/", "/api/ont/jobs")
TELEGRAM_MINIAPP_PATHS = ("/miniapp/", "/konseling", "/siklus-provisioning")
TELEGRAM_WEB_ORIGINS = "https://web.telegram.org"
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
LARGE_UPLOAD_PREFIXES = ("/api/internal/", "/api/ont", "/ont")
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
    return request.is_json or request.path.startswith(("/api/", "/ajax/")) or accepted["application/json"] > accepted["text/html"]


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
        f"script-src 'self' 'nonce-{nonce}'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob: https://tile.openstreetmap.org https://*.tile.openstreetmap.org",
        "media-src 'self' blob:",
        "font-src 'self' data:",
        "connect-src 'self'",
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


def trusted_proxy_networks() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks = []
    for entry in os.getenv("WEB_TRUSTED_PROXIES", "").split(","):
        try:
            network = ipaddress.ip_network(entry.strip()) if entry.strip() else None
        except ValueError:
            security_logger.error("Isi WEB_TRUSTED_PROXIES tidak valid dan diabaikan")
            continue
        if network is not None and network.prefixlen > 0:
            networks.append(network)
    return networks


def client_ip() -> str:
    peer = request.remote_addr or "-"
    try:
        from_trusted_proxy = any(ipaddress.ip_address(peer) in network for network in trusted_proxy_networks())
        if from_trusted_proxy:
            return str(ipaddress.ip_address(request.headers.get("CF-Connecting-IP", "").strip()))
    except ValueError:
        pass
    return peer


def limit_upload_size() -> None:
    if not request.path.startswith(LARGE_UPLOAD_PREFIXES):
        request.max_content_length = MAX_UPLOAD_BYTES


def upload_too_large(_error):
    message = "Berkas terlalu besar. Batasnya 15 MB."
    if wants_json_response():
        return jsonify(ok=False, error=message, message=message), 413
    return message, 413, {"Content-Type": "text/plain; charset=utf-8"}


class LoginThrottle:
    def __init__(self, max_failures: int = 5, window_seconds: int = 900, lock_seconds: int = 900, max_failures_per_ip: int = 20, store_path: Path | None = None):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self.lock_seconds = lock_seconds
        self.max_failures_per_ip = max_failures_per_ip
        self.store = LocalStore(store_path or default_store_path(), (
            "CREATE TABLE IF NOT EXISTS login_failures (throttle_key TEXT NOT NULL, failed_at REAL NOT NULL)",
            "CREATE INDEX IF NOT EXISTS login_failures_by_key ON login_failures (throttle_key, failed_at)",
            "CREATE TABLE IF NOT EXISTS login_locks (throttle_key TEXT PRIMARY KEY, locked_until REAL NOT NULL) WITHOUT ROWID",
        ))

    def keys_for(self, username: str, client_ip: str) -> list[tuple[str, int]]:
        return [("user:" + username.strip().lower(), self.max_failures), ("ip:" + client_ip, self.max_failures_per_ip)]

    def seconds_until_unlocked(self, username: str, client_ip: str) -> int:
        keys = [key for key, _ in self.keys_for(username, client_ip)]
        try:
            locked_until = self.store.connection().execute(
                "SELECT max(locked_until) FROM login_locks WHERE throttle_key IN (?, ?)", keys
            ).fetchone()[0]
        except sqlite3.Error:
            security_logger.exception("Penyimpanan kunci login tidak tersedia")
            return 0
        return max(0, int((locked_until or 0) - time.time()))

    def record_failure(self, username: str, client_ip: str) -> None:
        now = time.time()
        try:
            connection = self.store.connection()
            for key, limit in self.keys_for(username, client_ip):
                connection.execute("DELETE FROM login_failures WHERE throttle_key = ? AND failed_at < ?", (key, now - self.window_seconds))
                connection.execute("INSERT INTO login_failures (throttle_key, failed_at) VALUES (?, ?)", (key, now))
                recent = connection.execute("SELECT count(*) FROM login_failures WHERE throttle_key = ?", (key,)).fetchone()[0]
                if recent >= limit:
                    connection.execute(
                        "INSERT INTO login_locks (throttle_key, locked_until) VALUES (?, ?) "
                        "ON CONFLICT (throttle_key) DO UPDATE SET locked_until = excluded.locked_until",
                        (key, now + self.lock_seconds),
                    )
                    connection.execute("DELETE FROM login_failures WHERE throttle_key = ?", (key,))
                    security_logger.warning("Login dikunci sementara untuk %s", key)
        except sqlite3.Error:
            security_logger.exception("Penyimpanan kunci login tidak tersedia")

    def record_success(self, username: str, client_ip: str) -> None:
        user_key = self.keys_for(username, client_ip)[0][0]
        try:
            connection = self.store.connection()
            connection.execute("DELETE FROM login_failures WHERE throttle_key = ?", (user_key,))
            connection.execute("DELETE FROM login_locks WHERE throttle_key = ?", (user_key,))
        except sqlite3.Error:
            security_logger.exception("Penyimpanan kunci login tidak tersedia")


def install(app: Flask) -> None:
    app.jinja_env.globals.update(csrf_token=csrf_token, csp_nonce=csp_nonce)
    app.register_error_handler(413, upload_too_large)
    app.before_request(limit_upload_size)
    app.before_request(enforce_csrf)
    app.after_request(apply_security_headers)
