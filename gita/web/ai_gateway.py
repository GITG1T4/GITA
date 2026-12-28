from __future__ import annotations

import json
import logging
import os
import re
import socket
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from flask import Flask, Response, abort, jsonify, render_template, request, session

from gita.web.data_guard import AccountRateLimiter, ajax, requesting_account
from gita.web.local_store import default_store_path

audit_logger = logging.getLogger("audit")
security_logger = logging.getLogger("security")

SERVICE_TIMEOUT_SECONDS = 8
SERVICE_CHECK_SECONDS = 30
MAX_REPLY_BYTES = 2 * 1024 * 1024
MAX_MESSAGE_CHARS = 600
CHAT_REQUESTS_PER_MINUTE = 10
OFFICE_ROLES = {"HSA"}
KNOWN_ROLES = {"HSA", "LEADER", "OSA", "TEKNISI"}
JOB_ID = re.compile(r"CHAT-[0-9A-F]{12}")
TASK_ID = re.compile(r"TASK-[0-9A-F]{10}")
SCOPE = re.compile(r"(SA-[A-Z-]{3,30}|STO-[A-Z]{2,4})")
OFFICE_ACTIONS = {"create", "approve", "reject", "cancel", "pause", "resume", "stop"}
UNAVAILABLE_MESSAGE = "GITA AI sedang tidak tersedia. Coba lagi beberapa saat."

chat_limiter = AccountRateLimiter(CHAT_REQUESTS_PER_MINUTE, default_store_path())
service_opener = build_opener(ProxyHandler({}))
service_status = {"checked_until": 0.0, "reachable": False}


def service_url() -> str:
    return os.getenv("GITA_AI_SERVICE_URL", "http://127.0.0.1:8775").rstrip("/")


def service_is_reachable() -> bool:
    now = time.monotonic()
    if now < service_status["checked_until"]:
        return service_status["reachable"]
    address = urlsplit(service_url())
    try:
        with socket.create_connection((address.hostname, address.port or 80), timeout=0.3):
            service_status["reachable"] = True
    except OSError:
        service_status["reachable"] = False
    service_status["checked_until"] = now + SERVICE_CHECK_SECONDS
    return service_status["reachable"]


def gateway_token() -> str:
    try:
        token = Path(os.getenv("GITA_AI_GATEWAY_TOKEN_FILE", "/etc/sa-aihq/gateway.token")).read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return token if len(token) >= 32 else ""


def configured_roles() -> dict[str, tuple[str, str]]:
    roles = {}
    primary = os.getenv("WEB_LOGIN_USERNAME", "").strip().lower()
    if primary:
        roles[primary] = ("HSA", "")
    for entry in os.getenv("GITA_AI_ROLES", "").split(";"):
        username, _, rest = entry.strip().partition(":")
        role, _, scopes = rest.partition(":")
        if username and role.upper() in KNOWN_ROLES:
            allowed = [scope for scope in scopes.upper().split("|") if SCOPE.fullmatch(scope)]
            roles[username.strip().lower()] = (role.upper(), ",".join(allowed))
    return roles


def current_identity() -> dict[str, str] | None:
    username = str(session.get("web_username") or "").strip().lower()
    if session.get("web_authenticated") is not True or not username:
        return None
    role, scopes = configured_roles().get(username, ("", ""))
    return dict(username=username, role=role, scopes=scopes) if role else None


def call_service(method: str, path: str, identity: dict[str, str], payload: dict | None = None) -> tuple[int, bytes, str]:
    token = gateway_token()
    if not token:
        security_logger.error("Token gateway GITA AI tidak tersedia")
        return 503, json.dumps(dict(ok=False, error=UNAVAILABLE_MESSAGE)).encode(), "application/json"
    headers = {"X-AIHQ-Gateway": token, "X-GITA-User": identity["username"], "X-GITA-Role": identity["role"],
               "X-GITA-Scopes": identity["scopes"]}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    outgoing = Request(service_url() + path, data=data, headers=headers, method=method)
    try:
        with service_opener.open(outgoing, timeout=SERVICE_TIMEOUT_SECONDS) as reply:
            return reply.status, reply.read(MAX_REPLY_BYTES), reply.headers.get("Content-Type", "application/json")
    except HTTPError as error:
        return error.code, json.dumps(dict(ok=False, error=service_error_text(error.code))).encode(), "application/json"
    except (URLError, TimeoutError, OSError):
        security_logger.warning("Service GITA AI tidak dapat dihubungi")
        return 503, json.dumps(dict(ok=False, error=UNAVAILABLE_MESSAGE)).encode(), "application/json"


def service_error_text(status: int) -> str:
    return {403: "Akses GITA AI ditolak untuk akun ini.", 404: "Data tidak ditemukan atau sudah kedaluwarsa.",
            409: "Perintah tidak dapat diterapkan pada status tugas saat ini.",
            429: "Terlalu banyak pertanyaan. Tunggu sebentar."}.get(status, UNAVAILABLE_MESSAGE)


def refusal(message: str) -> Response:
    response = jsonify(ok=False, error=message)
    response.status_code = 403
    return response


def relay(method: str, path: str, payload: dict | None = None, office: bool = False) -> Response:
    identity = current_identity()
    if identity is None:
        return refusal("GITA AI belum diaktifkan untuk akun ini.")
    if office and identity["role"] not in OFFICE_ROLES:
        return refusal("Virtual Office hanya untuk HSA.")
    status, body, content_type = call_service(method, path, identity, payload)
    if status >= 400 and not content_type.startswith("application/json"):
        body, content_type = json.dumps(dict(ok=False, error=service_error_text(status))).encode(), "application/json"
    return Response(body, status=status, content_type=content_type)


def read_json_body() -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400)
    return body


@ajax.route("/gita-ai/chat", methods=["POST"])
def gita_ai_chat():
    body = read_json_body()
    message = body.get("message")
    if not isinstance(message, str) or not 2 <= len(message.strip()) <= MAX_MESSAGE_CHARS:
        return jsonify(ok=False, error="Pertanyaan harus 2–600 karakter."), 400
    if not chat_limiter.allow("chat:" + requesting_account()):
        return jsonify(ok=False, error="Terlalu banyak pertanyaan. Tunggu sebentar."), 429
    page = body.get("page") if isinstance(body.get("page"), dict) else {}
    return relay("POST", "/gateway/chat", dict(message=message.strip(), page=page))


@ajax.route("/gita-ai/chat/<job>", methods=["GET"])
def gita_ai_chat_job(job: str):
    if not JOB_ID.fullmatch(job):
        abort(404)
    return relay("GET", "/gateway/chat/" + job)


@ajax.route("/gita-ai/history", methods=["GET"])
def gita_ai_history():
    return relay("GET", "/gateway/chat-history")


@ajax.route("/gita-ai/office/state", methods=["GET"])
def gita_ai_office_state():
    return relay("GET", "/gateway/office/state", office=True)


@ajax.route("/gita-ai/office/events", methods=["GET"])
def gita_ai_office_events():
    try:
        after = max(0, min(2**63 - 1, int(request.args.get("after", "0"))))
    except ValueError:
        abort(400)
    return relay("GET", f"/gateway/office/events?after={after}", office=True)


@ajax.route("/gita-ai/office/command", methods=["POST"])
def gita_ai_office_command():
    body = read_json_body()
    if body.get("action") not in OFFICE_ACTIONS:
        abort(400)
    response = relay("POST", "/gateway/office/command", body, office=True)
    if response.status_code < 400:
        audit_logger.info("virtual_office action=%s task=%s user=%s", body.get("action"), body.get("task", "-"),
                          str(session.get("web_username") or "-"))
    return response


def virtual_office_page():
    identity = current_identity()
    if identity is None or identity["role"] not in OFFICE_ROLES:
        abort(403)
    return render_template("virtual_office.html")


def virtual_office_report(task: str):
    identity = current_identity()
    if identity is None or identity["role"] not in OFFICE_ROLES or not TASK_ID.fullmatch(task):
        abort(404)
    status, body, _ = call_service("GET", "/gateway/office/report/" + quote(task), identity)
    if status != 200:
        abort(404)
    return Response(body, content_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename={task}.md"})


def install(app: Flask) -> None:
    app.add_url_rule("/virtual-office", "virtual_office_page", virtual_office_page)
    app.add_url_rule("/virtual-office/report/<task>.md", "virtual_office_report", virtual_office_report)

    @app.context_processor
    def inject_gita_ai_identity() -> dict[str, object]:
        identity = current_identity() if gateway_token() else None
        return {"gita_ai_enabled": identity is not None and service_is_reachable(),
                "gita_ai_office": identity is not None and identity["role"] in OFFICE_ROLES}
