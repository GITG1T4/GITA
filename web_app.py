from __future__ import annotations

import asyncio
import html
import calendar
import concurrent.futures
import io
import json
import os
import re
import secrets
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlencode, urlsplit
from work_order_reporting import classify_order, summarize_dispatch, CATEGORIES

from dotenv import load_dotenv
from flask import Flask, Response, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from markupsafe import Markup
from telegram import Bot as TelegramBot, InlineKeyboardButton, InlineKeyboardMarkup
from werkzeug.security import check_password_hash

import bot
import attendance_control
from bima_kpro_analysis import build_bima_kpro_report, build_reporting_month_snapshot, select_bima_kpro_detail_rows, _source_freshness
from report_snapshot_cache import ReportSnapshotCache
from ffg_worker_api import init_ffg_worker_api
from kpro_worker_api import init_kpro_worker_api

try:
    import postgres_store
except Exception as exc:
    postgres_store = None
    bot.logger.warning("Postgres store web tidak aktif: %s", exc)

load_dotenv()

app = Flask(__name__)
web_secret_key = os.getenv("WEB_SECRET_KEY")
if not web_secret_key:
    web_secret_key = secrets.token_hex(32)
app.config["SECRET_KEY"] = web_secret_key
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.getenv("WEB_SESSION_COOKIE_SECURE", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(
    hours=max(1, int(os.getenv("WEB_SESSION_HOURS", "12") or "12"))
)

WEB_AUTH_ENABLED = os.getenv("WEB_AUTH_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
WEB_LOGIN_USERNAME = os.getenv("WEB_LOGIN_USERNAME", "").strip()
WEB_LOGIN_PASSWORD = os.getenv("WEB_LOGIN_PASSWORD", "")
WEB_LOGIN_PASSWORD_HASH = os.getenv("WEB_LOGIN_PASSWORD_HASH", "").strip()
WEB_LOGIN_TITLE = os.getenv("WEB_LOGIN_TITLE", "SA Palangkaraya Control Center").strip()
WEB_PUBLIC_ENDPOINTS = {"login", "health", "static"}

AI_EXAMPLES = [
    "/ai siapa yang belum absen hari ini",
    "/ai tampilkan rekap absen hari ini",
    "/ai siapa yang paling sering telat",
    "/ai data NUGROHO ATMOJO",
    "/ai drive SOP LENSA",
    "/ai ringkas dokumen drive SOP LENSA",
]
WEB_AI_UPLOAD_CONTEXTS: dict[str, list[dict[str, str]]] = {}
WEB_APPROVAL_ACTOR = os.getenv("WEB_APPROVAL_ACTOR_LABEL", "WEB PANEL")
WEB_APPROVAL_REJECT_REASON = os.getenv("WEB_APPROVAL_REJECT_REASON", "Ditolak via web approval.")
WEB_DATA_TIMEOUT_SECONDS = max(1, int(os.getenv("WEB_DATA_TIMEOUT_SECONDS", "4") or "4"))
WEB_DATA_CIRCUIT_BREAK_SECONDS = max(15, int(os.getenv("WEB_DATA_CIRCUIT_BREAK_SECONDS", "90") or "90"))
WEB_DATA_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="web-data")
WEB_DATA_DISABLED_UNTIL = 0.0
WEB_ACTION_TIMEOUT_SECONDS = max(5, int(os.getenv("WEB_ACTION_TIMEOUT_SECONDS", "90") or "90"))
WEB_ACTION_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="web-action")
WEB_LOG_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="web-log")
KPRO_ANALYSIS_CACHE_TTL_SECONDS = max(10, int(os.getenv("KPRO_ANALYSIS_CACHE_TTL_SECONDS", "90") or "90"))
KPRO_ANALYSIS_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
KPRO_DEFAULT_START_DATE = os.getenv("KPRO_DEFAULT_START_DATE", "2026-01-01").strip() or "2026-01-01"
OPS_CAPTURE_ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
OPS_CAPTURE_KIND_CONFIG: dict[str, dict[str, Any]] = {
    "plat": {
        "label": "Evident Plat",
        "field_name": "plat evident",
        "analysis_field_name": "plat evident analysis",
        "ai_kind": "PLAT",
        "button_label": "Ambil Plat",
        "requires_odo_input": False,
        "allowed_statuses": {"", "DRAFT", "PENDING", "APPROVED"},
        "helper_text": "Wajib lokasi aktif. Kamera akan dipakai untuk mengambil foto plat kendaraan langsung dari HP.",
    },
    "odo_sebelum": {
        "label": "ODO Sebelum",
        "field_name": "odo sebelum evident",
        "analysis_field_name": "odo sebelum analysis",
        "ai_kind": "ODO_SEBELUM",
        "button_label": "Ambil ODO Sebelum",
        "requires_odo_input": False,
        "allowed_statuses": {"", "DRAFT", "PENDING", "APPROVED"},
        "helper_text": "Gunakan kamera langsung dan pastikan angka odometer terlihat jelas.",
    },
    "odo_sesudah": {
        "label": "ODO Sesudah",
        "field_name": "odo sesudah evident",
        "analysis_field_name": "odo sesudah analysis",
        "ai_kind": "ODO_SESUDAH",
        "button_label": "Ambil ODO Sesudah",
        "requires_odo_input": True,
        "allowed_statuses": {"APPROVED", "COMPLETED"},
        "helper_text": "Isi angka ODO sesudah, lalu ambil foto langsung dengan kamera sambil lokasi aktif.",
    },
    "nota": {
        "label": "Nota",
        "field_name": "nota",
        "analysis_field_name": "",
        "ai_kind": "",
        "button_label": "Ambil Nota",
        "requires_odo_input": False,
        "allowed_statuses": {"APPROVED", "COMPLETED"},
        "helper_text": "Foto nota langsung dari kamera agar waktu pengambilan dan lokasi ikut tercatat dari sesi web.",
    },
}


def web_auth_is_configured() -> bool:
    return bool(WEB_LOGIN_USERNAME and (WEB_LOGIN_PASSWORD_HASH or WEB_LOGIN_PASSWORD))


def is_safe_login_target(target: str) -> bool:
    if not target:
        return False
    parsed = urlsplit(target)
    return not parsed.scheme and not parsed.netloc and target.startswith("/")


def verify_web_credentials(username: str, password: str) -> bool:
    username_ok = secrets.compare_digest(username.strip(), WEB_LOGIN_USERNAME)
    if not username_ok:
        return False
    if WEB_LOGIN_PASSWORD_HASH:
        try:
            return check_password_hash(WEB_LOGIN_PASSWORD_HASH, password)
        except (TypeError, ValueError):
            app.logger.error("WEB_LOGIN_PASSWORD_HASH tidak valid.")
            return False
    return secrets.compare_digest(password, WEB_LOGIN_PASSWORD)


@app.before_request
def require_web_login():
    if not WEB_AUTH_ENABLED or request.endpoint in WEB_PUBLIC_ENDPOINTS:
        return None
    if not web_auth_is_configured():
        app.logger.error("Web auth aktif tetapi username/password belum dikonfigurasi.")
        return (
            "Login web belum dikonfigurasi. Isi WEB_LOGIN_USERNAME dan "
            "WEB_LOGIN_PASSWORD_HASH atau WEB_LOGIN_PASSWORD.",
            503,
        )
    if session.get("web_authenticated") is True:
        return None
    return redirect(url_for("login", next=request.full_path.rstrip("?")))


@app.after_request
def private_page_cache_policy(response):
    if request.endpoint != "static" and session.get("web_authenticated") is True:
        response.headers["Cache-Control"] = "private, no-store"
        response.vary.add("Cookie")
    return response


@app.route("/login", methods=["GET", "POST"])
def login():
    if not WEB_AUTH_ENABLED:
        return redirect(url_for("dashboard"))
    if not web_auth_is_configured():
        return render_template(
            "login.html",
            app_title=WEB_LOGIN_TITLE,
            login_error="Login belum dikonfigurasi oleh administrator.",
            next_url="",
        ), 503
    if session.get("web_authenticated") is True:
        return redirect(url_for("dashboard"))

    next_url = request.values.get("next", "")
    login_error = ""
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        if verify_web_credentials(username, password):
            session.clear()
            session.permanent = True
            session["web_authenticated"] = True
            session["web_username"] = WEB_LOGIN_USERNAME
            session["web_login_at"] = datetime.now(bot.LOCAL_TIMEZONE).isoformat()
            return redirect(next_url if is_safe_login_target(next_url) else url_for("dashboard"))
        app.logger.warning("Percobaan login web gagal dari IP %s", request.remote_addr or "-")
        login_error = "Username atau password tidak sesuai."

    return render_template(
        "login.html",
        app_title=WEB_LOGIN_TITLE,
        login_error=login_error,
        next_url=next_url if is_safe_login_target(next_url) else "",
    )


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("Sesi Anda sudah berakhir.", "success")
    return redirect(url_for("login"))


def safe_web_data(label: str, builder: Any, fallback: Any, warnings: list[str]) -> Any:
    global WEB_DATA_DISABLED_UNTIL

    now = time.monotonic()
    if now < WEB_DATA_DISABLED_UNTIL:
        remaining = int(WEB_DATA_DISABLED_UNTIL - now)
        message = f"{label} dilewati sementara karena sumber data sedang lambat ({remaining}s)"
        if message not in warnings:
            warnings.append(message)
        return fallback

    future = WEB_DATA_EXECUTOR.submit(builder)
    try:
        return future.result(timeout=WEB_DATA_TIMEOUT_SECONDS)
    except concurrent.futures.TimeoutError:
        message = f"{label} timeout lebih dari {WEB_DATA_TIMEOUT_SECONDS} detik"
        app.logger.warning(message)
        warnings.append(message)
        WEB_DATA_DISABLED_UNTIL = max(
            WEB_DATA_DISABLED_UNTIL,
            time.monotonic() + WEB_DATA_CIRCUIT_BREAK_SECONDS,
        )
        return fallback
    except Exception as exc:
        message = f"{label} belum tersedia: {exc}"
        app.logger.warning(message, exc_info=True)
        warnings.append(message)
        WEB_DATA_DISABLED_UNTIL = max(
            WEB_DATA_DISABLED_UNTIL,
            time.monotonic() + WEB_DATA_CIRCUIT_BREAK_SECONDS,
        )
        return fallback


def build_empty_absen_stats(target_date: datetime | None = None) -> dict[str, Any]:
    target = target_date or bot.get_target_absen_date()
    return {
        "tanggal_absen": target.strftime("%d/%m/%Y"),
        "semua_teknisi": [],
        "hadir_set": set(),
        "belum_absen_list": [],
        "hadir_count": 0,
        "belum_count": 0,
        "tepat_waktu_count": 0,
        "telat_count": 0,
        "total_count": 0,
        "persen_hadir": 0.0,
        "persen_belum": 0.0,
        "job_real_stats": [],
        "technician_profiles": {},
    }


def web_db_read_enabled() -> bool:
    return bool(postgres_store is not None and postgres_store.is_read_enabled())


def is_late_attendance_row(row: dict[str, Any]) -> bool:
    status_waktu = str(row.get("status_waktu") or "").upper()
    status_absen = str(row.get("status_absen") or "").upper()
    if "TERLAMBAT" in status_waktu or "TELAT" in status_waktu or "TELAT" in status_absen:
        return True
    input_time = row.get("input_time")
    return bool(input_time and bot.is_late_submission(input_time.replace(tzinfo=None)))


def build_db_technician_profiles(technicians: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    profiles: dict[str, dict[str, Any]] = {}
    for technician in technicians:
        name = str(technician.get("full_name") or "").strip()
        if not name:
            continue
        raw_data = technician.get("raw") if isinstance(technician.get("raw"), dict) else {}
        real_job = bot.normalize_real_job_label(str(technician.get("job_id_real") or ""))
        profiles[name] = {
            "id": technician.get("id"),
            "nik": str(technician.get("nik") or ""),
            "real_job": real_job,
            "job_tactical": str(technician.get("job_tactical") or ""),
            "sto": str(technician.get("sto") or ""),
            "service_area": str(technician.get("service_area") or ""),
            "sub_area": str(technician.get("sub_area") or ""),
            "sektor": str(technician.get("sektor") or ""),
            "mitra": str(technician.get("mitra") or ""),
            "unit": str(technician.get("unit") or ""),
            "craft": str(technician.get("craft") or ""),
            "vehicle_plate": str(technician.get("vehicle_plate") or ""),
            "notes": str(technician.get("notes") or ""),
            "active": bool(technician.get("active")),
            "stream_default": str(technician.get("stream") or ""),
            "telegram_username": str(technician.get("telegram_username") or ""),
            "telegram_chat_id": str(technician.get("telegram_chat_id") or technician.get("chat_id") or technician.get("telegram_user_id") or ""),
            "raw": raw_data,
            "data_fields": build_technician_data_fields(raw_data),
        }
    return profiles


def format_data_field_label(value: str) -> str:
    text = str(value or "").strip().replace("_", " ")
    return " ".join(word.upper() if word.isupper() else word.capitalize() for word in text.split())


def build_technician_data_fields(raw_data: dict[str, Any]) -> list[dict[str, str]]:
    if not isinstance(raw_data, dict):
        return []

    excluded_keys = {"last_attendance", "telegram_contact"}
    source_columns = raw_data.get("_source_columns")
    ordered_keys = [str(key) for key in source_columns if str(key) in raw_data] if isinstance(source_columns, list) else []
    known_order = [
        "nama teknisi",
        "nama",
        "nik",
        "job id real",
        "real job",
        "job tactical",
        "job_tactical",
        "stream",
        "sto",
        "service area",
        "sektor",
        "telegram username",
        "username",
        "chat id",
        "telegram user id",
        "user id",
    ]
    for key in known_order:
        if key in raw_data and key not in ordered_keys:
            ordered_keys.append(key)
    for key in raw_data:
        if str(key).startswith("_") or key in ordered_keys:
            continue
        ordered_keys.append(str(key))

    fields: list[dict[str, str]] = []
    for key in ordered_keys:
        if str(key).startswith("_") or str(key) in excluded_keys:
            continue
        value = raw_data.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, (dict, list)):
            value_text = json.dumps(value, ensure_ascii=False)
        else:
            value_text = str(value)
        fields.append(
            {
                "key": str(key),
                "label": format_data_field_label(str(key)),
                "value": value_text,
            }
        )
    return fields


def build_db_job_real_attendance_stats(
    technicians: list[dict[str, Any]],
    hadir_set: set[str],
) -> list[dict[str, Any]]:
    groups: dict[str, list[str]] = {}
    for technician in technicians:
        name = str(technician.get("full_name") or "").strip()
        if not name:
            continue
        job_id_real = bot.normalize_real_job_label(str(technician.get("job_id_real") or "")) or "TIDAK DIKETAHUI"
        groups.setdefault(job_id_real, []).append(name)

    rows: list[dict[str, Any]] = []
    for job_id_real, names in groups.items():
        unique_names = list(dict.fromkeys(names))
        total = len(unique_names)
        hadir = sum(1 for name in unique_names if name in hadir_set)
        belum = max(total - hadir, 0)
        rows.append(
            {
                "job_id_real": job_id_real,
                "total": total,
                "hadir": hadir,
                "belum": belum,
                "persen_hadir": round((hadir / total) * 100, 1) if total else 0.0,
                "persen_belum": round((belum / total) * 100, 1) if total else 0.0,
            }
        )
    rows.sort(key=lambda item: item["job_id_real"])
    return rows


def build_db_absen_stats(target_date: datetime | None = None) -> dict[str, Any]:
    if not web_db_read_enabled():
        raise RuntimeError("DB read belum aktif")

    target = target_date or bot.get_target_absen_date()
    technicians = bot.fetch_valid_db_tacc_technicians(
        target,
        service_areas=bot.BRANCH_ATTENDANCE_SERVICE_AREAS,
    )
    profiles = build_db_technician_profiles(technicians)
    stats = bot.build_absen_stats(target, technicians_override=technicians)
    stats["technician_profiles"] = profiles
    return stats


def build_web_absen_stats(target_date: datetime | None = None) -> dict[str, Any]:
    if web_db_read_enabled():
        return build_db_absen_stats(target_date)
    return bot.build_absen_stats(target_date)


BRIEFING_ABSENCE_REASONS = (
    "MENANGANI GANGGUAN",
    "PERJALANAN MENUJU LOKASI",
    "IZIN ATASAN / KORLAP",
    "SAKIT / KONDISI DARURAT",
    "LIBUR / CUTI",
    "LAINNYA",
)


def normalize_branch_service_area(value: Any) -> str:
    raw = " ".join(str(value or "").strip().upper().replace("_", " ").split())
    compact = raw.replace(" ", "")
    if compact in {"PALANGKARAYA", "SAPALANGKARAYA"}:
        return "SA PALANGKARAYA"
    if compact in {"MUARATEWEH", "SAMUARATEWEH"}:
        return "SA MUARA TEWEH"
    return raw or "BELUM MAPPING"


def _hierarchy_sto_labels(value: Any) -> list[str]:
    labels = [
        " ".join(item.strip().upper().split())
        for item in re.split(r"[,;|/]+", str(value or ""))
        if item.strip()
    ]
    return list(dict.fromkeys(labels)) or ["BELUM MAPPING"]


def _tactical_raw_value(row: dict[str, Any] | None, wanted_key: str) -> str:
    raw = (row or {}).get("raw")
    if not isinstance(raw, dict):
        return ""
    normalized_wanted = " ".join(str(wanted_key or "").replace("_", " ").upper().split())
    for key, value in raw.items():
        normalized_key = " ".join(str(key or "").replace("_", " ").upper().split())
        if normalized_key == normalized_wanted:
            return " ".join(str(value or "").strip().upper().split())
    return ""


def build_tactical_readonly_profile(tactical: dict[str, Any]) -> tuple[dict[str, str], set[str]]:
    """Return latest TACC-owned profile values and fields protected from web edits."""
    if not tactical:
        return {}, set()
    raw = tactical.get("raw") if isinstance(tactical.get("raw"), dict) else {}
    normalized_raw_keys = {
        " ".join(str(key or "").strip().upper().replace("_", " ").split())
        for key in raw
    }
    values = {
        "full_name": str(tactical.get("full_name") or "").strip(),
        "nik": postgres_store.normalize_nik(tactical.get("nik")),
        "job_tactical": str(tactical.get("craft") or "").strip(),
        "service_area": str(tactical.get("service_area") or "").strip(),
        "mitra": str(tactical.get("mitra") or "").strip(),
        "unit": str(tactical.get("unit") or "").strip(),
        "craft": str(tactical.get("craft") or "").strip(),
    }
    optional_raw_fields = {
        "sektor": "SEKTOR",
        "stream": "STREAM",
        "sub_area": "SUB AREA",
        "vehicle_plate": "PLAT KBM",
    }
    for profile_key, raw_key in optional_raw_fields.items():
        if raw_key in normalized_raw_keys:
            values[profile_key] = _tactical_raw_value(tactical, raw_key)
    return values, set(values)


def build_partner_personnel_hierarchy(
    technicians: list[dict[str, Any]],
    tactical_master_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build unique-NIK hierarchy: Branch > SA > STO > Real Job > Mitra > TACC type."""
    tactical_by_nik = {
        postgres_store.normalize_nik(row.get("nik")): row
        for row in tactical_master_rows
        if postgres_store.normalize_nik(row.get("nik"))
    }

    def new_node(label: str, kind: str) -> dict[str, Any]:
        return {"label": label, "kind": kind, "members": {}, "children": {}}

    branch = new_node("BRANCH PALANGKARAYA", "branch")
    fixed_service_areas = ("SA PALANGKARAYA", "SA MUARA TEWEH")
    for service_area in fixed_service_areas:
        branch["children"][service_area] = new_node(service_area, "service_area")

    for technician in technicians:
        nik = postgres_store.normalize_nik(technician.get("nik"))
        technician_id = int(technician.get("id") or 0)
        unique_key = nik or f"ID:{technician_id}"
        if not unique_key:
            continue
        tactical = tactical_by_nik.get(nik, {})
        db_mitra = " ".join(str(technician.get("mitra") or "").strip().upper().split())
        tacc_mitra = " ".join(str(tactical.get("mitra") or "").strip().upper().split())
        mitra = tacc_mitra or db_mitra or "BELUM TERMAPPING"
        technician_type = _tactical_raw_value(tactical, "JENIS TEKNISI") or "BELUM TERMAPPING"
        service_area = normalize_branch_service_area(technician.get("service_area"))
        real_job = bot.normalize_real_job_label(str(technician.get("job_id_real") or "")) or "TIDAK DIKETAHUI"
        member = {
            "technician_id": technician_id,
            "name": str(technician.get("full_name") or "").strip() or "TANPA NAMA",
            "nik": nik,
            "service_area": service_area,
            "sto": str(technician.get("sto") or ""),
            "real_job": real_job,
            "job_tactical": str(tactical.get("craft") or technician.get("job_tactical") or technician.get("craft") or "").strip(),
            "mitra": mitra,
            "technician_type": technician_type,
            "mitra_source": "TACC" if tacc_mitra else ("DB" if db_mitra else "BELUM TERMAPPING"),
            "mitra_conflict": bool(db_mitra and tacc_mitra and db_mitra != tacc_mitra),
        }
        branch["members"][unique_key] = member
        area_node = branch["children"].setdefault(service_area, new_node(service_area, "service_area"))
        area_node["members"][unique_key] = member
        for sto in _hierarchy_sto_labels(technician.get("sto")):
            sto_node = area_node["children"].setdefault(sto, new_node(sto, "sto"))
            sto_node["members"][unique_key] = member
            job_node = sto_node["children"].setdefault(real_job, new_node(real_job, "real_job"))
            job_node["members"][unique_key] = member
            mitra_node = job_node["children"].setdefault(mitra, new_node(mitra, "mitra"))
            mitra_node["members"][unique_key] = member
            type_node = mitra_node["children"].setdefault(
                technician_type, new_node(technician_type, "technician_type")
            )
            type_node["members"][unique_key] = member

    flat_rows: list[dict[str, Any]] = []
    sequence = 0

    def flatten(node: dict[str, Any], parent_id: str, depth: int, service_area_scope: str = "") -> None:
        nonlocal sequence
        sequence += 1
        node_id = f"personnel-node-{sequence}"
        if node["kind"] == "service_area":
            service_area_scope = node["label"]
        member_rows = sorted(node["members"].values(), key=lambda item: (item["name"], item["nik"]))
        children = list(node["children"].values())
        if node["kind"] == "branch":
            area_order = {name: index for index, name in enumerate(fixed_service_areas)}
            children.sort(key=lambda item: (area_order.get(item["label"], 99), item["label"]))
        elif node["kind"] == "service_area":
            children.sort(key=lambda item: (item["label"] == "BELUM MAPPING", item["label"]))
        else:
            children.sort(key=lambda item: (item["label"] == "BELUM TERMAPPING", item["label"]))
        flat_rows.append(
            {
                "id": node_id,
                "parent_id": parent_id,
                "depth": depth,
                "kind": node["kind"],
                "label": node["label"],
                "total": len(member_rows) if member_rows else None,
                "has_data": bool(member_rows),
                "has_children": bool(children),
                "default_expanded": depth < 2,
                "service_area_scope": service_area_scope,
                "technicians": member_rows,
            }
        )
        for child in children:
            flatten(child, node_id, depth + 1, service_area_scope)

    flatten(branch, "", 0)

    matrix_rows: list[dict[str, Any]] = []
    matrix_sequence = 0
    matrix_columns = (
        ("telkom_ta", "TELKOM AKSES · TEKNISI_TA"),
        ("wahana_freelance", "WAHANA · TEKNISI_FREELANCE"),
        ("wahana_mitra", "WAHANA · TEKNISI_MITRA"),
        ("other", "MITRA / JENIS LAIN"),
    )

    def matrix_bucket(member: dict[str, Any]) -> str:
        mitra = str(member.get("mitra") or "").strip().upper()
        technician_type = str(member.get("technician_type") or "").strip().upper()
        if mitra == "TELKOM AKSES" and technician_type == "TEKNISI_TA":
            return "telkom_ta"
        if mitra == "WAHANA SOLUSI MANDIRI" and technician_type == "TEKNISI_FREELANCE":
            return "wahana_freelance"
        if mitra == "WAHANA SOLUSI MANDIRI" and technician_type == "TEKNISI_MITRA":
            return "wahana_mitra"
        return "other"

    def matrix_row(
        *,
        label: str,
        kind: str,
        members: dict[str, dict[str, Any]],
        parent_id: str,
        depth: int,
        service_area_scope: str,
        has_children: bool,
        default_expanded: bool,
    ) -> str:
        nonlocal matrix_sequence
        matrix_sequence += 1
        row_id = f"personnel-matrix-{matrix_sequence}"
        sorted_members = sorted(members.values(), key=lambda item: (item["name"], item["nik"]))
        grouped: dict[str, list[dict[str, Any]]] = {key: [] for key, _ in matrix_columns}
        for member in sorted_members:
            grouped[matrix_bucket(member)].append(member)
        cells = [
            {
                "key": key,
                "label": label_text,
                "total": len(grouped[key]),
                "technicians": grouped[key],
            }
            for key, label_text in matrix_columns
        ]
        matrix_rows.append(
            {
                "id": row_id,
                "parent_id": parent_id,
                "depth": depth,
                "kind": kind,
                "label": label,
                "total": len(sorted_members) if sorted_members else None,
                "technicians": sorted_members,
                "cells": cells,
                "has_data": bool(sorted_members),
                "has_children": has_children,
                "default_expanded": default_expanded,
                "service_area_scope": service_area_scope,
            }
        )
        return row_id

    def grouped_real_jobs(members: dict[str, dict[str, Any]]) -> list[tuple[str, dict[str, dict[str, Any]]]]:
        grouped: dict[str, dict[str, dict[str, Any]]] = {}
        for unique_key, member in members.items():
            grouped.setdefault(member["real_job"], {})[unique_key] = member
        return sorted(grouped.items(), key=lambda item: (item[0] == "TIDAK DIKETAHUI", item[0]))

    branch_jobs = grouped_real_jobs(branch["members"])
    branch_id = matrix_row(
        label=branch["label"],
        kind="branch",
        members=branch["members"],
        parent_id="",
        depth=0,
        service_area_scope="",
        has_children=bool(branch_jobs or branch["children"]),
        default_expanded=True,
    )
    for job_label, job_members in branch_jobs:
        matrix_row(
            label=job_label,
            kind="real_job",
            members=job_members,
            parent_id=branch_id,
            depth=1,
            service_area_scope="",
            has_children=False,
            default_expanded=False,
        )
    area_order = {name: index for index, name in enumerate(fixed_service_areas)}
    area_nodes = sorted(
        branch["children"].values(),
        key=lambda item: (area_order.get(item["label"], 99), item["label"]),
    )
    for area_node in area_nodes:
        area_scope = area_node["label"]
        area_jobs = grouped_real_jobs(area_node["members"])
        sto_nodes = sorted(
            area_node["children"].values(),
            key=lambda item: (item["label"] == "BELUM MAPPING", item["label"]),
        )
        area_id = matrix_row(
            label=area_scope,
            kind="service_area",
            members=area_node["members"],
            # Service Areas are top-level peers in the visual matrix. The
            # Branch toggle controls only its Real Job summary, never hides SA.
            parent_id="",
            depth=1,
            service_area_scope=area_scope,
            has_children=bool(area_jobs or sto_nodes),
            default_expanded=bool(area_node["members"]),
        )
        for job_label, job_members in area_jobs:
            matrix_row(
                label=job_label,
                kind="real_job",
                members=job_members,
                parent_id=area_id,
                depth=2,
                service_area_scope=area_scope,
                has_children=False,
                default_expanded=False,
            )
        for sto_node in sto_nodes:
            sto_jobs = grouped_real_jobs(sto_node["members"])
            sto_id = matrix_row(
                label=sto_node["label"],
                kind="sto",
                members=sto_node["members"],
                # STO remains visible when its SA summary is collapsed. The
                # SA toggle controls only SA-level Real Job rows.
                parent_id="",
                depth=2,
                service_area_scope=area_scope,
                has_children=bool(sto_jobs),
                default_expanded=False,
            )
            for job_label, job_members in sto_jobs:
                matrix_row(
                    label=job_label,
                    kind="real_job",
                    members=job_members,
                    parent_id=sto_id,
                    depth=3,
                    service_area_scope=area_scope,
                    has_children=False,
                    default_expanded=False,
                )

    return {
        "rows": flat_rows,
        "matrix_rows": matrix_rows,
        "unique_total": len(branch["members"]),
        "placement_total": sum(
            len(node["members"])
            for area in branch["children"].values()
            for node in area["children"].values()
        ),
    }


def build_briefing_real_job_overview(target_date: datetime) -> dict[str, Any]:
    technicians = bot.fetch_valid_db_tacc_technicians(
        target_date,
        service_areas=bot.BRANCH_ATTENDANCE_SERVICE_AREAS,
    )
    tactical_snapshot_date, tactical_master_rows = postgres_store.fetch_latest_tactical_master_rows()
    personnel_hierarchy = build_partner_personnel_hierarchy(technicians, tactical_master_rows)
    stats = build_web_absen_stats(target_date)
    submitted_names = {str(name).strip() for name in stats.get("status_terisi_set", set())}
    masuk_names = {str(name).strip() for name in stats.get("masuk_set", set())}
    status_by_name = stats.get("status_by_name", {})
    briefing_rows = postgres_store.fetch_briefing_attendance_for_date(target_date)
    briefing_by_technician = {int(row["technician_id"]): row for row in briefing_rows}
    from attendance_control import day, code, activity_rows
    from control_center_contracts import activity_state
    roster = {}
    schedule_rows = postgres_store.fetch_jadwal_kehadiran_for_month(target_date.year, target_date.month)
    for row in sorted(schedule_rows, key=lambda r: (str(r.get("updated_at") or ""), int(r.get("id") or 0)), reverse=True):
        if day(row.get("schedule_date")) == target_date.date():
            roster.setdefault(postgres_store.normalize_nik(row.get("nik")), code(row.get("status")))
    activities = {int(row["technician_id"]): row for row in activity_rows(target_date)}
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    detail_rows: list[dict[str, Any]] = []
    for technician in technicians:
        technician_id = int(technician.get("id") or 0)
        name = str(technician.get("full_name") or "").strip()
        service_area = normalize_branch_service_area(technician.get("service_area"))
        sto = str(technician.get("sto") or "BELUM MAPPING").strip().upper()
        real_job = bot.normalize_real_job_label(str(technician.get("job_id_real") or "")) or "TIDAK DIKETAHUI"
        briefing = briefing_by_technician.get(technician_id, {})
        validation_status = str(briefing.get("validation_status") or "NOT_SUBMITTED").upper()
        is_submitted = name in submitted_names
        is_masuk = name in masuk_names
        attendance_status = str(status_by_name.get(name) or "BELUM ADA STATUS")
        required, activity_label = activity_state(
            target_date.date(), roster.get(postgres_store.normalize_nik(technician.get("nik"))),
            attendance_status, briefing, activities.get(technician_id, {}))
        is_briefing_valid = required is True and validation_status == "VALID"
        key = (service_area, sto, real_job)
        group = groups.setdefault(
            key,
            {
                "service_area": service_area,
                "sto": sto,
                "real_job": real_job,
                "scheduled": 0,
                "submitted": 0,
                "masuk": 0,
                "non_masuk": 0,
                "missing": 0,
                "briefing_valid": 0,
                "no_briefing": 0,
                "evidence_rejected": 0,
            },
        )
        group["scheduled"] += 1
        group["submitted" if is_submitted else "missing"] += 1
        if is_masuk:
            group["masuk"] += 1
        elif is_submitted:
            group["non_masuk"] += 1
        if is_briefing_valid:
            group["briefing_valid"] += 1
        elif required is True:
            group["no_briefing"] += 1
        if required is True and validation_status == "REJECTED":
            group["evidence_rejected"] += 1
        detail_rows.append(
            {
                "technician_id": technician_id,
                "name": name,
                "nik": str(technician.get("nik") or ""),
                "service_area": service_area,
                "sto": sto,
                "real_job": real_job,
                "attendance_status": attendance_status,
                "briefing_status": validation_status,
                "briefing_required": required,
                "activity_label": activity_label,
                "briefing_reason": str(briefing.get("absence_reason") or ""),
                "briefing_note": str(briefing.get("absence_note") or briefing.get("validation_reason") or ""),
            }
        )
    group_rows = sorted(groups.values(), key=lambda row: (row["service_area"], row["sto"], row["real_job"]))
    fixed_service_areas = ("SA PALANGKARAYA", "SA MUARA TEWEH")
    area_rows: list[dict[str, Any]] = []
    for service_area in fixed_service_areas:
        matching = [row for row in group_rows if row["service_area"] == service_area]
        has_data = bool(matching)
        area_rows.append(
            {
                "service_area": service_area,
                "has_data": has_data,
                "source_label": (
                    "DB + TACC"
                    if has_data
                    else ("INPUT MANUAL" if service_area == "SA MUARA TEWEH" else "BELUM TERSEDIA")
                ),
                "scheduled": sum(int(row["scheduled"]) for row in matching) if has_data else None,
                "submitted": sum(int(row["submitted"]) for row in matching) if has_data else None,
                "missing": sum(int(row["missing"]) for row in matching) if has_data else None,
                "briefing_valid": sum(int(row["briefing_valid"]) for row in matching) if has_data else None,
            }
        )
    extra_service_areas = sorted(
        {row["service_area"] for row in group_rows if row["service_area"] not in fixed_service_areas}
    )
    for service_area in extra_service_areas:
        matching = [row for row in group_rows if row["service_area"] == service_area]
        area_rows.append(
            {
                "service_area": service_area,
                "has_data": True,
                "source_label": "DB + TACC",
                "scheduled": sum(int(row["scheduled"]) for row in matching),
                "submitted": sum(int(row["submitted"]) for row in matching),
                "missing": sum(int(row["missing"]) for row in matching),
                "briefing_valid": sum(int(row["briefing_valid"]) for row in matching),
            }
        )
    return {
        "data_available": True,
        "groups": group_rows,
        "details": detail_rows,
        "areas": area_rows,
        "service_areas": list(fixed_service_areas) + extra_service_areas,
        "stos": sorted({row["sto"] for row in group_rows}),
        "personnel_hierarchy": personnel_hierarchy,
        "tactical_snapshot_date": tactical_snapshot_date,
        "totals": {
            "scheduled": len(detail_rows),
            "submitted": sum(1 for row in detail_rows if row["attendance_status"] != "BELUM ADA STATUS"),
            "masuk": sum(1 for row in detail_rows if row["attendance_status"] == "MASUK"),
            "non_masuk": sum(
                1
                for row in detail_rows
                if row["attendance_status"] not in {"MASUK", "BELUM ADA STATUS"}
            ),
            "missing": sum(1 for row in detail_rows if row["attendance_status"] == "BELUM ADA STATUS"),
            "briefing_valid": sum(row["briefing_required"] is True and row["briefing_status"] == "VALID" for row in detail_rows),
            "no_briefing": sum(row["briefing_required"] is True and row["briefing_status"] != "VALID" for row in detail_rows),
            "evidence_rejected": sum(row["briefing_required"] is True and row["briefing_status"] == "REJECTED" for row in detail_rows),
            "briefing_required": sum(row["briefing_required"] is True for row in detail_rows),
            "briefing_unknown": sum(row["briefing_required"] is None for row in detail_rows),
        },
    }


def build_empty_ops_overview(target_date: datetime | None = None) -> dict[str, Any]:
    selected_date = (target_date or bot.get_target_absen_date()).strftime("%d/%m/%Y")
    return {
        "data_available": False,
        "date": selected_date,
        "total_requests": 0,
        "total_nominal": "Rp 0",
        "total_approved": "Rp 0",
        "status_counts": {"PENDING": 0, "APPROVED": 0, "COMPLETED": 0, "REJECTED": 0},
        "status_chart": [
            {"label": "Pending", "value": 0},
            {"label": "Approved", "value": 0},
            {"label": "Completed", "value": 0},
            {"label": "Rejected", "value": 0},
        ],
        "top_methods": [],
        "top_purposes": [],
        "latest_requests": [],
        "source": "PostgreSQL ArenHost",
    }


def build_empty_surat_tugas_overview(target_date: datetime | None = None) -> dict[str, Any]:
    selected_date = (target_date or bot.get_target_absen_date()).strftime("%d/%m/%Y")
    return {
        "data_available": False,
        "date": selected_date,
        "total_requests": 0,
        "total_personnel": 0,
        "latest_requests": [],
        "top_destinations": [],
        "top_transport": [],
        "source": "PostgreSQL ArenHost",
    }


def build_empty_approval_overview() -> dict[str, Any]:
    return {
        "data_available": False,
        "pending_accounts": [],
        "pending_ops": [],
        "pending_account_count": 0,
        "pending_ops_count": 0,
        "total_pending": 0,
    }


def build_empty_jadwal_kehadiran_overview(target_month: datetime) -> dict[str, Any]:
    month_label = f"{bot.SURAT_TUGAS_MONTH_NAMES[target_month.month]} {target_month.year}"
    return {
        "month_value": target_month.strftime("%Y-%m"),
        "month_label": month_label,
        "group_sections": [],
        "global_totals": {"total": 0, "hadir": 0, "cuti": 0, "izin": 0, "libur": 0, "lainnya": 0},
        "global_percent": 0.0,
        "group_count": 0,
        "sheet_headers": bot.JADWAL_KEHADIRAN_HEADERS,
        "entry_count": 0,
        "skipped_rows": 0,
        "sheet_name": bot.JADWAL_KEHADIRAN_WORKSHEET_NAME,
    }


def build_empty_tactical_monthly_overview(target_month: datetime) -> dict[str, Any]:
    period = target_month.date().replace(day=1)
    day_count = calendar.monthrange(period.year, period.month)[1]
    return {
        "period_value": period.strftime("%Y-%m"),
        "period_label": target_month.strftime("%B %Y"),
        "days": list(range(1, day_count + 1)),
        "rows": [],
        "real_job_rows": [],
        "service_areas": ["SA PALANGKARAYA", "SA MUARA TEWEH"],
        "stos": [],
        "real_jobs": [],
        "selected_service_area": "ALL",
        "selected_sto": "ALL",
        "selected_real_job": "ALL",
        "technician_count": 0,
        "known_status_count": 0,
        "masuk_count": 0,
        "non_masuk_count": 0,
        "unknown_status_count": 0,
        "available_day_count": 0,
        "available_days": [],
        "batch": None,
        "data_available": False,
    }


def build_tactical_monthly_overview(
    target_month: datetime,
    *,
    service_area: str = "ALL",
    sto: str = "ALL",
    real_job: str = "ALL",
) -> dict[str, Any]:
    if postgres_store is None or not web_db_read_enabled():
        raise RuntimeError("Pembacaan PostgreSQL belum aktif")

    period = target_month.date().replace(day=1)
    day_count = calendar.monthrange(period.year, period.month)[1]
    source_rows = postgres_store.fetch_tactical_monthly_presence(period)
    batch = postgres_store.fetch_latest_tactical_monthly_batch(period)
    profiles: dict[str, dict[str, Any]] = {}
    status_by_nik_day: dict[tuple[str, int], dict[str, Any]] = {}

    for source_row in source_rows:
        nik = postgres_store.normalize_nik(source_row.get("nik"))
        status_date = source_row.get("status_date")
        if not nik or not isinstance(status_date, date):
            continue
        service_area_db = normalize_branch_service_area(source_row.get("service_area_db"))
        if service_area_db not in {"SA PALANGKARAYA", "SA MUARA TEWEH"}:
            service_area_db = "BELUM MAPPING"
        sto_labels = _hierarchy_sto_labels(source_row.get("sto_db"))
        real_job_db = (
            bot.normalize_real_job_label(str(source_row.get("real_job_db") or ""))
            or "TIDAK DIKETAHUI"
        )
        profiles[nik] = {
            "nik": nik,
            "full_name": str(source_row.get("full_name") or "-").strip() or "-",
            "service_area": service_area_db,
            "sto_labels": sto_labels,
            "sto_label": ", ".join(sto_labels),
            "real_job": real_job_db,
            "mitra": str(source_row.get("mitra_db") or "-").strip() or "-",
            "master_active": source_row.get("master_active"),
        }
        status_by_nik_day[(nik, status_date.day)] = source_row

    service_areas = ["SA PALANGKARAYA", "SA MUARA TEWEH"]
    service_areas.extend(
        sorted({item["service_area"] for item in profiles.values()} - set(service_areas))
    )
    stos = sorted(
        {
            sto_label
            for item in profiles.values()
            for sto_label in item["sto_labels"]
            if sto_label != "BELUM MAPPING"
        }
    )
    real_jobs = sorted({item["real_job"] for item in profiles.values()})
    selected_service_area = str(service_area or "ALL").strip().upper()
    selected_sto = str(sto or "ALL").strip().upper()
    selected_real_job = str(real_job or "ALL").strip().upper()

    filtered_profiles = []
    for profile in profiles.values():
        if selected_service_area != "ALL" and profile["service_area"] != selected_service_area:
            continue
        if selected_sto != "ALL" and selected_sto not in profile["sto_labels"]:
            continue
        if selected_real_job != "ALL" and profile["real_job"] != selected_real_job:
            continue
        filtered_profiles.append(profile)

    matrix_rows: list[dict[str, Any]] = []
    known_status_count = masuk_count = non_masuk_count = unknown_status_count = 0
    available_days: set[int] = set()
    real_job_totals: dict[str, dict[str, Any]] = {}
    for profile in sorted(filtered_profiles, key=lambda item: (item["real_job"], item["full_name"], item["nik"])):
        cells: list[dict[str, Any]] = []
        status_totals = {code: 0 for code in ("M", "L", "S", "C", "I", "A")}
        group = real_job_totals.setdefault(
            profile["real_job"],
            {
                "real_job": profile["real_job"],
                "technician_count": 0,
                "masuk": 0,
                "non_masuk": 0,
                "unknown": 0,
            },
        )
        group["technician_count"] += 1
        for day in range(1, day_count + 1):
            presence = status_by_nik_day.get((profile["nik"], day))
            normalized = str((presence or {}).get("normalized_status") or "").strip().upper()
            raw_code = str((presence or {}).get("raw_code") or "").strip().upper()
            if normalized:
                known_status_count += 1
                available_days.add(day)
                normalized_code = {
                    "MASUK": "M",
                    "LIBUR": "L",
                    "SAKIT": "S",
                    "CUTI": "C",
                    "IZIN": "I",
                }.get(normalized)
                if normalized_code:
                    status_totals[normalized_code] += 1
                if normalized == "MASUK":
                    masuk_count += 1
                    group["masuk"] += 1
                else:
                    non_masuk_count += 1
                    group["non_masuk"] += 1
                label = raw_code or normalized[:1]
                state = normalized.lower()
                title = normalized
            elif raw_code:
                unknown_status_count += 1
                group["unknown"] += 1
                if raw_code == "A":
                    status_totals["A"] += 1
                label = raw_code
                state = "unknown"
                title = f"Kode Tactical {raw_code} belum dipetakan"
            else:
                label = "·"
                state = "empty"
                title = "Data tidak tersedia"
            cells.append({"day": day, "label": label, "state": state, "title": title})
        matrix_rows.append({**profile, "cells": cells, "status_totals": status_totals})

    real_job_rows = sorted(real_job_totals.values(), key=lambda item: item["real_job"])
    return {
        "period_value": period.strftime("%Y-%m"),
        "period_label": target_month.strftime("%B %Y"),
        "days": list(range(1, day_count + 1)),
        "rows": matrix_rows,
        "real_job_rows": real_job_rows,
        "service_areas": service_areas,
        "stos": stos,
        "real_jobs": real_jobs,
        "selected_service_area": selected_service_area,
        "selected_sto": selected_sto,
        "selected_real_job": selected_real_job,
        "technician_count": len(matrix_rows),
        "known_status_count": known_status_count,
        "masuk_count": masuk_count,
        "non_masuk_count": non_masuk_count,
        "unknown_status_count": unknown_status_count,
        "available_day_count": len(available_days),
        "available_days": sorted(available_days),
        "batch": batch,
        "data_available": bool(source_rows),
    }


def parse_selected_date(raw_value: str | None) -> datetime | None:
    if not raw_value:
        return None
    try:
        parsed = datetime.strptime(raw_value, "%Y-%m-%d")
    except ValueError:
        return None
    return parsed.replace(tzinfo=bot.LOCAL_TIMEZONE)


def parse_selected_month(raw_value: str | None) -> datetime:
    if raw_value:
        try:
            parsed = datetime.strptime(raw_value, "%Y-%m")
            return parsed.replace(day=1, tzinfo=bot.LOCAL_TIMEZONE)
        except ValueError:
            pass
    now = datetime.now(bot.LOCAL_TIMEZONE)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def build_page_context(selected_date: datetime | None = None) -> dict[str, Any]:
    target_date = selected_date or bot.get_target_absen_date()
    return {
        "now_label": datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
        "target_date": target_date,
        "target_label": target_date.strftime("%d/%m/%Y"),
        "selected_date_value": target_date.strftime("%Y-%m-%d"),
        "selected_month_value": target_date.strftime("%Y-%m"),
        "app_title": "Web Control Center Absen Lensa",
        "real_ai_enabled": bot.is_real_ai_enabled(),
        "real_ai_model": bot.get_live_ai_model(),
        "real_ai_provider": bot.get_live_ai_provider_label(),
        "real_ai_base_url": bot.get_live_ai_base_url(),
    }


def run_async_task(coro: Any) -> Any:
    try:
        return asyncio.run(coro)
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()


def run_telegram_task(task_factory: Any) -> None:
    if not bot.TOKEN:
        return

    async def runner() -> None:
        telegram_bot = TelegramBot(token=bot.TOKEN)
        try:
            await telegram_bot.initialize()
            await task_factory(telegram_bot)
        finally:
            try:
                await telegram_bot.shutdown()
            except Exception:
                pass

    run_async_task(runner())


def build_work_order_assignment_message(assignment: dict[str, Any]) -> str:
    """Use one copyable monotype block for order data and plain technician text."""
    def value(key: str, fallback: str = "-") -> str:
        text = str(assignment.get(key) or "").strip()
        return text or fallback

    def order_block(rows: list[tuple[str, str]]) -> str:
        width = 12
        content = "\n".join(f"{label:<{width}} : {item}" for label, item in rows)
        return f"<pre>{html.escape(content)}</pre>"

    def technician_mention(prefix: str) -> str:
        username = value(f"{prefix}_technician_username", "").lstrip("@")
        if username:
            return f"@{html.escape(username)}"
        user_id = value(f"{prefix}_technician_user_id", value(f"{prefix}_technician_chat_id", ""))
        if user_id.isdigit() and int(user_id) > 0:
            label = html.escape(value(f"{prefix}_technician_name", "Teknisi"))
            return f'<a href="tg://user?id={user_id}">{label}</a>'
        return "-"

    canonical_order = value("order_code", value("sc_order"))
    lines = [
        "🆕 <b>WO BARU DITUGASKAN</b>", "", "👷 <b>TEKNISI</b>",
        f"Nama : {html.escape(value('main_technician_name'))}",
        f"NIK : {html.escape(value('main_technician_nik'))}",
        f"Telegram : {technician_mention('main')}",
    ]
    if assignment.get("partner_technician_name"):
        lines.extend([
            f"Partner : {html.escape(value('partner_technician_name'))}",
            f"Telegram partner : {technician_mention('partner')}",
        ])
    from assignment_message import assignment_instruction_lines
    lines.extend(assignment_instruction_lines(assignment))
    lines.extend(["", "📋 <b>DETAIL ORDER</b>", order_block([
        ("📋 IDENTITAS ORDER", ""), ("WONUM", value("wonum")), ("SC Order", canonical_order),
        ("OSS Order ID", value("oss_order_id")), ("Service No", value("service_no_display", value("service_no"))), ("Homepass ID", value("homepass_id")),
        ("", ""), ("📍 LOKASI PEKERJAAN", ""), ("Service Area", value("service_area")), ("Workzone / STO", value("sto2")),
        ("Area", value("area")), ("Sector", value("sector")), ("ODP", value("odp")), ("Koordinat", value("coordinates")),
        ("", ""), ("👤 DATA PELANGGAN", ""), ("Nama", value("customer_name")), ("Kontak", value("contact_phone")), ("Alamat", value("customer_address")),
        ("", ""), ("📦 DETAIL PEKERJAAN", ""), ("Order Date", value("order_date_display", value("order_date"))), ("Booking Date", value("booking_date_display", value("booking_date"))),
        ("Status", value("kpro_status", "STARTWORK")), ("CRM Type", value("crm_type")), ("Product", value("product")), ("Paket", value("package_name")),
        ("Description", value("description")), ("Aktivitas", value("activity")),
    ])])
    if assignment.get("maps_url"):
        lines.append(f'🗺️ <a href="{html.escape(str(assignment["maps_url"]), quote=True)}">Buka lokasi di Google Maps</a>')
    lines.extend(["", "WO otomatis diterima saat ditugaskan. Perbarui kondisi melalui tombol di bawah."])
    return "\n".join(lines)


def build_work_order_update_keyboard(assignment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Reassign", callback_data=f"wo:reassign:{assignment_id}")],
        [InlineKeyboardButton("📝 Progress", callback_data=f"wo:update:{assignment_id}:PROGRESS")],
        [InlineKeyboardButton("⚠️ Kendala", callback_data=f"wo:update:{assignment_id}:BLOCKED"),
         InlineKeyboardButton("✅ DONE AHR", callback_data=f"wo:update:{assignment_id}:AHR_DONE")],
    ])


def send_work_order_assignment_notification(assignment_id: int) -> dict[str, Any]:
    if postgres_store is None:
        return {"sent": 0, "skipped": 0, "error": "Postgres store tidak aktif"}
    assignment = postgres_store.get_work_order_assignment(assignment_id)
    if not assignment:
        return {"sent": 0, "skipped": 0, "error": "Assignment tidak ditemukan"}

    sent = 0
    skipped = 0
    recipients = [
        assignment.get("main_technician_chat_id"),
        assignment.get("partner_technician_chat_id"),
    ]
    message = build_work_order_assignment_message(assignment)
    keyboard = build_work_order_update_keyboard(int(assignment_id))

    async def notify(telegram_bot: TelegramBot) -> None:
        nonlocal sent, skipped
        for raw_chat_id in recipients:
            chat_id = str(raw_chat_id or "").strip()
            if not chat_id:
                skipped += 1
                continue
            sent_message = await telegram_bot.send_message(chat_id=chat_id, text=message, parse_mode="HTML", reply_markup=keyboard)
            from wo_live_messages import track_assignment_message
            await asyncio.to_thread(track_assignment_message, assignment, chat_id, sent_message.message_id)
            from technician_location import send_prompt as send_location_prompt
            await send_location_prompt(telegram_bot, postgres_store, assignment, chat_id)
            sent += 1

    run_telegram_task(notify)
    if sent:
        postgres_store.mark_work_order_assignment_sent(assignment_id)
    return {"sent": sent, "skipped": skipped, "error": ""}


def send_work_order_assignment_group_notification(assignment: dict[str, Any]) -> dict[str, Any]:
    """Send a web-created assignment to the same STO topic used by the bot flow."""
    if postgres_store is None:
        return {"sent": False, "detail": "Postgres store tidak aktif"}
    settings = postgres_store.get_work_order_notification_settings()
    if not bool(settings.get("group_enabled")):
        return {"sent": False, "detail": "Pengiriman grup dinonaktifkan"}
    group_chat_id = str(bot.WORK_ORDER_NEW_GROUP_CHAT_ID or "").strip()
    if not group_chat_id:
        return {"sent": False, "detail": "Chat ID grup belum diatur"}

    work_order_id = int(assignment.get("work_order_id") or 0)
    order = postgres_store.get_work_order_detail(work_order_id) if work_order_id else None
    if not order:
        return {"sent": False, "detail": "Detail work order tidak ditemukan"}
    thread_id, topic_label = bot.route_work_order_topic(order)
    if thread_id is None:
        return {"sent": False, "detail": "Routing topik STO/Area belum tersedia"}

    result = {"sent": False, "detail": topic_label}
    # create_work_order_assignment returns assignment fields only.  Merge the
    # enriched WO used for routing before rendering the group notification.
    message_order = dict(order)
    message_order.update(assignment)
    assignment_id = int(assignment.get("id") or 0)
    enriched_assignment = postgres_store.get_work_order_assignment(assignment_id) if assignment_id else None
    if isinstance(enriched_assignment, dict):
        message_order.update(enriched_assignment)
    message = build_work_order_assignment_message(message_order)

    async def notify(telegram_bot: TelegramBot) -> None:
        try:
            sent_message = await telegram_bot.send_message(
                chat_id=group_chat_id,
                message_thread_id=int(thread_id),
                text=message,
                parse_mode="HTML",
                reply_markup=build_work_order_update_keyboard(assignment_id),
                disable_web_page_preview=True,
            )
            from wo_live_messages import track_assignment_message
            await asyncio.to_thread(track_assignment_message, message_order, group_chat_id, sent_message.message_id)
            result["sent"] = True
        except Exception as exc:
            result["detail"] = f"{topic_label}: {str(exc)[:180]}"

    run_telegram_task(notify)
    return result


def log_web_action(command_name: str, status: str = "SUCCESS", detail: str = "") -> None:
    def write_log() -> None:
        try:
            if postgres_store is None or not postgres_store.is_write_enabled():
                return
            postgres_store.insert_bot_log(
                {
                    "timestamp": datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
                    "command": command_name,
                    "message": "web action",
                    "status": status,
                    "detail": detail[:250],
                    "chat_type": "web",
                    "raw": {"source": "web_app"},
                }
            )
        except Exception:
            app.logger.warning("Gagal menulis LOG web untuk %s", command_name, exc_info=True)

    try:
        WEB_LOG_EXECUTOR.submit(write_log)
    except RuntimeError:
        try:
            write_log()
        except Exception:
            app.logger.warning("Gagal antre LOG web untuk %s", command_name, exc_info=True)


def plain_report(value: Any) -> str:
    return bot.strip_html_report(str(value or "")).strip()


def format_watchdog_results(results: list[dict[str, str]]) -> str:
    lines = ["STATUS SESSION AUTO UPDATE", ""]
    for result in results:
        status_label = "AKTIF" if result.get("status") == "success" else "PERLU LOGIN"
        lines.append(f"{status_label} - {result.get('name', '-')}")
        lines.append(f"Detail: {result.get('message') or '-'}")
        if result.get("current_url"):
            lines.append(f"URL: {result['current_url']}")
        lines.append("")
    return "\n".join(lines).strip()


def build_integration_status_report() -> str:
    recent_run_lines: list[str] = []
    if web_db_read_enabled():
        try:
            recent_runs = postgres_store.fetch_integration_runs(limit=8)
            if recent_runs:
                recent_run_lines.extend(["", "RUN DATABASE ARENHOST TERAKHIR"])
                for row in recent_runs:
                    recent_run_lines.append(
                        "- {time} | {integration} | {status} | rows {rows_written}".format(
                            time=row.get("run_time_text") or "-",
                            integration=row.get("integration") or "-",
                            status=row.get("status") or "-",
                            rows_written=row.get("rows_written") if row.get("rows_written") is not None else "-",
                        )
                    )
            else:
                recent_run_lines.extend(["", "RUN DATABASE ARENHOST TERAKHIR", "- Belum ada run integrasi tercatat."])
        except Exception as exc:
            recent_run_lines.extend(["", "RUN DATABASE ARENHOST TERAKHIR", f"- Belum bisa dibaca: {exc}"])
    else:
        recent_run_lines.extend(["", "RUN DATABASE ARENHOST TERAKHIR", "- Database read belum aktif."])

    lines = [
        "STATUS INTEGRASI BOT",
        "",
        "B.I.M.A / WFM",
        f"- Session login berjalan: {'YA' if bot.BIMA_LOGIN_SESSIONS else 'TIDAK'}",
        f"- Folder session: {bot.WFM_USER_DATA_DIR}",
        f"- Browser: {bot.WFM_BROWSER}",
        f"- Login visible: {'YA' if not bot.WFM_LOGIN_HEADLESS else 'TIDAK'}",
        f"- Download visible: {'YA' if not bot.WFM_HEADLESS else 'TIDAK'}",
        "",
        "KPRO / KRO",
        f"- Session login berjalan: {'YA' if bot.KPRO_LOGIN_SESSIONS else 'TIDAK'}",
        f"- Session tersimpan: {'YA' if bot.KPRO_STORAGE_STATE_PATH.exists() else 'TIDAK'}",
        f"- Browser: {bot.KPRO_BROWSER}",
        f"- Visible: {'YA' if not bot.KPRO_HEADLESS else 'TIDAK'}",
        f"- Copy ENDSTATED sync: {'AKTIF' if bot.KPRO_COPY_ENDSTATED_SYNC_ENABLED else 'OFF'}",
        "",
        "TACTICAL",
        f"- Session login berjalan: {'YA' if bot.TACTICAL_LOGIN_SESSIONS else 'TIDAK'}",
        f"- Session tersimpan: {'YA' if bot.TACTICAL_STORAGE_STATE_PATH.exists() else 'TIDAK'}",
        f"- Browser: {bot.TACTICAL_BROWSER}",
        f"- Headless: {'YA' if bot.TACTICAL_HEADLESS else 'TIDAK'}",
        "",
        "AI",
        f"- Provider aktif: {bot.get_live_ai_provider_label()}",
        f"- Model: {bot.get_live_ai_model()}",
        f"- Base URL: {bot.get_live_ai_base_url()}",
    ]
    lines.extend(recent_run_lines)
    return "\n".join(lines)


def build_log_status_report() -> str:
    if postgres_store is None:
        return "LOG DATABASE ARENHOST\n\n- postgres_store belum bisa diimport oleh web."
    if not postgres_store.is_write_enabled():
        return "LOG DATABASE ARENHOST\n\n- DB_WRITE_ENABLED belum aktif atau DATABASE_URL belum tersedia."

    test_detail = f"Web command center test {datetime.now(bot.LOCAL_TIMEZONE).strftime('%d/%m/%Y %H:%M:%S')}"
    postgres_store.insert_bot_log(
        {
            "timestamp": datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
            "command": "/web-log-test",
            "message": "Command Center direct PostgreSQL ArenHost log test",
            "status": "SUCCESS",
            "detail": test_detail,
            "chat_type": "web",
            "raw": {"source": "web_command_center"},
        }
    )
    recent_logs = postgres_store.fetch_bot_logs(command="/web-log-test", limit=5) if postgres_store.is_read_enabled() else []
    latest = recent_logs[0].get("log_time_text", "-") if recent_logs else "-"
    return "\n".join(
        [
            "LOG DATABASE ARENHOST",
            "",
            "- Test insert langsung ke tabel bot_logs berhasil.",
            f"- Log test terbaca: {len(recent_logs)} baris terbaru.",
            f"- Waktu terbaru: {latest}",
            "- Google Sheets tidak disentuh oleh test ini.",
        ]
    )


def send_group_reminder_from_web() -> str:
    run_telegram_task(lambda telegram_bot: bot.send_group_reminder(SimpleNamespace(bot=telegram_bot)))
    return "Reminder absen dikirim ke grup atau fallback reminder dikirim bila Google Sheets lambat."


def send_final_report_from_web() -> str:
    run_telegram_task(lambda telegram_bot: bot.send_group_final_report(SimpleNamespace(bot=telegram_bot)))
    return "Laporan akhir absen dikirim ke grup."


def build_command_actions() -> list[dict[str, Any]]:
    return [
        {
            "key": "belum_absen",
            "label": "Laporan Belum Absen",
            "category": "Absensi",
            "description": "Sama seperti /belumabsen, membaca teknisi yang belum absen untuk tanggal aktif.",
            "danger": False,
        },
        {
            "key": "rekap_absen",
            "label": "Rekap Absen",
            "category": "Absensi",
            "description": "Sama seperti /rekapabsen, termasuk sinkron REKAP seperlunya.",
            "danger": False,
        },
        {
            "key": "rekap_telat",
            "label": "Rekap Telat",
            "category": "Absensi",
            "description": "Ranking teknisi yang paling sering terlambat.",
            "danger": False,
        },
        {
            "key": "reminder_preview",
            "label": "Preview Reminder",
            "category": "Absensi",
            "description": "Membentuk isi reminder tanpa mengirim ke Telegram.",
            "danger": False,
        },
        {
            "key": "send_reminder",
            "label": "Kirim Reminder Grup",
            "category": "Telegram",
            "description": "Mengirim reminder absen ke grup Telegram utama.",
            "danger": True,
        },
        {
            "key": "final_report_preview",
            "label": "Preview Laporan Akhir",
            "category": "Absensi",
            "description": "Membentuk laporan akhir jam 14.00 tanpa mengirim.",
            "danger": False,
        },
        {
            "key": "send_final_report",
            "label": "Kirim Laporan Akhir",
            "category": "Telegram",
            "description": "Mengirim laporan akhir absen ke grup Telegram utama.",
            "danger": True,
        },
        {
            "key": "sync_rekap",
            "label": "Sinkron REKAP",
            "category": "PostgreSQL ArenHost",
            "description": "Membuat snapshot REKAP PostgreSQL ArenHost. Export Sheet hanya berjalan jika backup diaktifkan.",
            "danger": True,
        },
        {
            "key": "group_status",
            "label": "Status Per Grup",
            "category": "Absensi",
            "description": "Ringkasan hadir/belum per JOB ID REAL.",
            "danger": False,
        },
        {
            "key": "leaderboard",
            "label": "Leaderboard",
            "category": "Absensi",
            "description": "Leaderboard performa absen dari fungsi bot.",
            "danger": False,
        },
        {
            "key": "ops_rekap",
            "label": "Rekap OPS/SBB",
            "category": "OPS",
            "description": "Sama seperti /rekapops atau /rekapsbb untuk tanggal aktif.",
            "danger": False,
        },
        {
            "key": "pending_approval",
            "label": "Pending Approval",
            "category": "Approval",
            "description": "Daftar akun dan OPS yang menunggu approval.",
            "danger": False,
        },
        {
            "key": "session_status",
            "label": "Cek Session Live",
            "category": "Integrasi",
            "description": "Mengecek Tactical, B.I.M.A/WFM, dan KPRO seperti /sessionstatus.",
            "danger": False,
        },
        {
            "key": "integration_status",
            "label": "Status Integrasi",
            "category": "Integrasi",
            "description": "Status konfigurasi session, browser, AI, dan sync berat.",
            "danger": False,
        },
        {
            "key": "ai_diag",
            "label": "Diagnosa AI",
            "category": "AI",
            "description": "Sama seperti /aidiag.",
            "danger": False,
        },
        {
            "key": "log_test",
            "label": "Tes LOG PostgreSQL ArenHost",
            "category": "PostgreSQL ArenHost",
            "description": "Insert dan baca satu baris test langsung dari tabel bot_logs.",
            "danger": False,
        },
    ]


def build_command_result(action_key: str, target_date: datetime) -> dict[str, str]:
    if action_key == "belum_absen":
        output = bot.build_pretty_belum_absen_message(target_date)
    elif action_key == "rekap_absen":
        output = bot.build_pretty_rekap_absen_message(target_date)
    elif action_key == "rekap_telat":
        output = bot.build_pretty_rekap_telat_message(bot.sheet_call("row_values", 1))
    elif action_key == "reminder_preview":
        output = bot.build_pretty_reminder_message(target_date)
    elif action_key == "send_reminder":
        output = send_group_reminder_from_web()
    elif action_key == "final_report_preview":
        output = bot.build_pretty_final_report_intro(target_date)
    elif action_key == "send_final_report":
        output = send_final_report_from_web()
    elif action_key == "sync_rekap":
        bot.sync_absent_to_rekap(target_date)
        output = f"Snapshot REKAP PostgreSQL ArenHost diperbarui untuk {target_date.strftime('%d/%m/%Y')}."
    elif action_key == "group_status":
        output = bot.build_group_status_report(target_date)
    elif action_key == "leaderboard":
        output = bot.build_leaderboard_message()
    elif action_key == "ops_rekap":
        output = bot.build_sbb_recap_message(target_date.strftime("%d/%m/%Y"))
    elif action_key == "pending_approval":
        account_entries = bot.get_pending_approval_entries()
        ops_entries = bot.get_pending_ops_approval_entries()
        output = (
            bot.build_pending_approval_list_message(account_entries)
            + "\n\n"
            + bot.report_section("PENDING OPS", f"Total pending OPS: {len(ops_entries)}")
        )
    elif action_key == "session_status":
        output = format_watchdog_results(run_async_task(bot.run_session_watchdog_checks()))
    elif action_key == "integration_status":
        output = build_integration_status_report()
    elif action_key == "ai_diag":
        output = bot.build_ai_diagnostic_message()
    elif action_key == "log_test":
        output = build_log_status_report()
    else:
        raise ValueError("Aksi web tidak dikenal.")

    return {
        "status": "SUCCESS",
        "output": plain_report(output),
        "finished_at": datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
    }


def run_command_action(action_key: str, target_date: datetime) -> dict[str, str]:
    future = WEB_ACTION_EXECUTOR.submit(build_command_result, action_key, target_date)
    try:
        return future.result(timeout=WEB_ACTION_TIMEOUT_SECONDS)
    except concurrent.futures.TimeoutError:
        return {
            "status": "TIMEOUT",
            "output": (
                f"Aksi belum selesai dalam {WEB_ACTION_TIMEOUT_SECONDS} detik. "
                "Database, Google Sheets fallback, atau browser automation sedang lambat. Coba refresh beberapa saat lagi."
            ),
            "finished_at": datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
        }
    except Exception as exc:
        app.logger.exception("Command center action failed: %s", action_key)
        return {
            "status": "ERROR",
            "output": str(exc),
            "finished_at": datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
        }


def build_approval_overview() -> dict[str, Any]:
    pending_accounts = bot.get_pending_approval_entries()
    pending_ops = bot.get_pending_ops_approval_entries()
    return {
        "data_available": True,
        "pending_accounts": pending_accounts,
        "pending_ops": pending_ops,
        "pending_account_count": len(pending_accounts),
        "pending_ops_count": len(pending_ops),
        "total_pending": len(pending_accounts) + len(pending_ops),
    }


def build_empty_log_monitor_overview(limit: int = 200) -> dict[str, Any]:
    return {
        "summary": {
            "total": 0,
            "success": 0,
            "error": 0,
            "hit": 0,
            "since_hours": 24,
        },
        "bot_logs": [],
        "integration_runs": [],
        "limit": limit,
        "database_ok": False,
    }


def build_log_monitor_overview(
    *,
    limit: int = 200,
    command_filter: str = "",
    status_filter: str = "",
    integration_filter: str = "",
    bot_page: int = 1,
    integration_page: int = 1,
) -> dict[str, Any]:
    if not web_db_read_enabled():
        return build_empty_log_monitor_overview(limit)

    return {
        "summary": postgres_store.get_bot_log_summary(since_hours=24),
        "bot_logs": postgres_store.fetch_bot_logs(
            command=command_filter,
            status=status_filter,
            limit=limit + 1, offset=(bot_page - 1) * limit,
        ),
        "integration_runs": postgres_store.fetch_integration_runs(
            integration=integration_filter,
            status=status_filter,
            limit=limit + 1, offset=(integration_page - 1) * limit,
        ),
        "limit": limit,
        "database_ok": True,
    }


def build_integration_detail_overview(
    run_id: int,
    *,
    limit: int = 100,
    page_number: int = 1,
    search: str = "",
) -> dict[str, Any]:
    if not web_db_read_enabled():
        raise RuntimeError("DB read belum aktif")

    run = postgres_store.get_integration_run(run_id)
    if run is None:
        raise LookupError(f"Integration run {run_id} tidak ditemukan")

    safe_limit = max(25, min(int(limit), 500))
    safe_page = max(1, int(page_number))
    offset = (safe_page - 1) * safe_limit
    result = postgres_store.fetch_integration_data_rows(
        run_id,
        limit=safe_limit,
        offset=offset,
        search=search,
    )
    rows = result.get("rows", [])

    columns: list[str] = []
    for row in rows:
        raw_object = row.get("raw_object")
        if isinstance(raw_object, dict) and raw_object:
            for key in raw_object.keys():
                text_key = str(key)
                if text_key not in columns:
                    columns.append(text_key)
        elif isinstance(row.get("raw_values"), list):
            for index in range(len(row["raw_values"])):
                text_key = f"Kolom {index + 1}"
                if text_key not in columns:
                    columns.append(text_key)

    display_rows: list[dict[str, Any]] = []
    for row in rows:
        raw_object = row.get("raw_object") if isinstance(row.get("raw_object"), dict) else {}
        raw_values = row.get("raw_values") if isinstance(row.get("raw_values"), list) else []
        cells: list[str] = []
        for index, column in enumerate(columns):
            if raw_object:
                value = raw_object.get(column, "")
            else:
                value = raw_values[index] if index < len(raw_values) else ""
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            cells.append(str(value or ""))
        display_rows.append(
            {
                "row_number": row.get("row_number"),
                "cells": cells,
                "row_hash": row.get("row_hash"),
                "imported_at_text": row.get("imported_at_text"),
            }
        )

    total = int(result.get("total") or 0)
    has_previous = offset > 0
    has_next = offset + safe_limit < total
    return {
        "run": run,
        "columns": columns,
        "rows": display_rows,
        "total": total,
        "limit": safe_limit,
        "page_number": safe_page,
        "search": search,
        "has_previous": has_previous,
        "has_next": has_next,
        "previous_page": max(1, safe_page - 1),
        "next_page": safe_page + 1,
        "showing_from": offset + 1 if total else 0,
        "showing_to": min(offset + len(display_rows), total),
    }


def build_kpro_analysis_web_overview(
    *,
    limit: int = 100,
    page_number: int = 1,
    search: str = "",
    branch: str | list[str] = "",
    service_area: str | list[str] = "",
    sto2: str | list[str] = "",
    tgl_re: str | list[str] = "",
    tgl_re_start: str | list[str] = "",
    tgl_re_end: str | list[str] = "",
    validation: str | list[str] = "",
    crm_type: str | list[str] = "",
) -> dict[str, Any]:
    if not web_db_read_enabled():
        raise RuntimeError("DB read belum aktif")

    safe_limit = max(25, min(int(limit), 500))
    safe_page = max(1, int(page_number))
    def _cache_values(value: str | list[str]) -> tuple[str, ...]:
        values = value if isinstance(value, list) else [value]
        return tuple(str(item or "").strip() for item in values if str(item or "").strip())

    cache_key = (
        safe_limit,
        safe_page,
        str(search or "").strip(),
        _cache_values(branch),
        _cache_values(service_area),
        _cache_values(sto2),
        _cache_values(tgl_re),
        _cache_values(tgl_re_start),
        _cache_values(tgl_re_end),
        _cache_values(validation),
        _cache_values(crm_type),
    )
    cached = KPRO_ANALYSIS_CACHE.get(cache_key)
    if cached and time.monotonic() - cached[0] <= KPRO_ANALYSIS_CACHE_TTL_SECONDS:
        return cached[1]

    offset = (safe_page - 1) * safe_limit
    overview = postgres_store.fetch_kpro_analysis_overview(
        limit=safe_limit,
        offset=offset,
        search=search,
        branch=branch,
        service_area=service_area,
        sto2=sto2,
        tgl_re=tgl_re,
        tgl_re_start=tgl_re_start,
        tgl_re_end=tgl_re_end,
        validation=validation,
        crm_type=crm_type,
    )
    total = int(overview.get("total") or 0)
    summary = overview.get("summary") or {}
    summary_total = max(1, int(summary.get("total") or 0))
    summary["complete_percent"] = round((int(summary.get("complete_total") or 0) / summary_total) * 100, 1)
    summary["kendala_percent"] = round((int(summary.get("kendala_total") or 0) / summary_total) * 100, 1)
    summary["new_sales_percent"] = round((int(summary.get("new_sales_total") or 0) / summary_total) * 100, 1)
    rows = overview.get("rows") or []
    result = {
        "run": overview.get("run"),
        "summary": summary,
        "groups": overview.get("groups") or {},
        "filter_options": overview.get("filter_options") or {},
        "filters": overview.get("filters") or {},
        "rows": rows,
        "total": total,
        "limit": safe_limit,
        "page_number": safe_page,
        "search": search,
        "has_previous": safe_page > 1,
        "has_next": offset + safe_limit < total,
        "previous_page": max(1, safe_page - 1),
        "next_page": safe_page + 1,
        "showing_from": offset + 1 if total else 0,
        "showing_to": min(offset + len(rows), total),
    }
    KPRO_ANALYSIS_CACHE[cache_key] = (time.monotonic(), result)
    if len(KPRO_ANALYSIS_CACHE) > 30:
        oldest_key = min(KPRO_ANALYSIS_CACHE, key=lambda key: KPRO_ANALYSIS_CACHE[key][0])
        KPRO_ANALYSIS_CACHE.pop(oldest_key, None)
    return result


def get_ops_capture_kind(raw_kind: str | None) -> str:
    kind = str(raw_kind or "").strip().lower()
    return kind if kind in OPS_CAPTURE_KIND_CONFIG else "plat"


def build_browser_location_line(latitude: float, longitude: float, accuracy: float | None = None) -> str:
    coordinate_text = f"{latitude:.6f}, {longitude:.6f}"
    if accuracy is not None and accuracy > 0:
        return f"lokasi browser: {coordinate_text} (akurasi {accuracy:.0f} m)"
    return f"lokasi browser: {coordinate_text}"


def append_browser_location_to_analysis(
    raw_analysis: str,
    latitude: float,
    longitude: float,
    accuracy: float | None = None,
) -> str:
    base = str(raw_analysis or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    location_line = build_browser_location_line(latitude, longitude, accuracy)
    if not base:
        return location_line
    return f"{base}\n{location_line}"


def save_ops_capture_upload(request_id: str, kind: str, upload_file: Any) -> tuple[str, str]:
    original_name = str(getattr(upload_file, "filename", "") or "").strip()
    extension = os.path.splitext(original_name)[1].lower() or ".jpg"
    if extension not in OPS_CAPTURE_ALLOWED_IMAGE_EXTENSIONS:
        extension = ".jpg"

    filename = (
        f"{bot.slugify_file_part(request_id, 60)}_"
        f"{bot.slugify_file_part(kind, 30)}_"
        f"webcapture{extension}"
    )
    target_path = bot.get_sbb_file_dir() / filename
    upload_file.save(target_path)
    return filename, str(target_path.resolve())


def build_ops_capture_entry_summary(entry: dict[str, Any]) -> dict[str, str]:
    return {
        "request_id": str(entry.get("request id", "")).strip(),
        "status": str(entry.get("status", "")).strip() or "PENDING",
        "nama_teknisi": str(entry.get("nama teknisi", "")).strip(),
        "keperluan": str(entry.get("keperluan", "")).strip(),
        "plat": str(entry.get("plat", "")).strip(),
        "jenis": str(entry.get("jenis", "")).strip(),
        "odo_sebelum": str(entry.get("odo sebelum", "")).strip(),
        "odo_sesudah": str(entry.get("odo sesudah", "")).strip(),
        "metode": str(entry.get("metode", "")).strip(),
    }


async def notify_pending_account_approved_web(
    telegram_bot: TelegramBot,
    pending_entry: dict[str, str],
    matched_name: str,
) -> None:
    chat_id = str(pending_entry.get("chat_id", "")).strip()
    if not chat_id:
        return
    await telegram_bot.send_message(
        chat_id=chat_id,
        text=(
            f"{bot.report_title('✅ AKUN TELEGRAM DI-APPROVE')}\n\n"
            f"{bot.REPORT_SEPARATOR}\n"
            f"👤 Nama teknisi: {bot.escape(matched_name)}\n"
            f"🆔 NIK: {bot.escape(pending_entry.get('nik', '-'))}\n\n"
            "Akun Telegram Anda sudah dihubungkan ke data teknisi.\n"
            "Silakan gunakan /isi untuk melakukan absen."
        ),
        parse_mode="HTML",
    )


async def notify_pending_account_rejected_web(
    telegram_bot: TelegramBot,
    pending_entry: dict[str, str],
    reason: str,
) -> None:
    chat_id = str(pending_entry.get("chat_id", "")).strip()
    if not chat_id:
        return
    await telegram_bot.send_message(
        chat_id=chat_id,
        text=(
            f"{bot.report_title('❌ PENGAJUAN AKUN BELUM DISETUJUI')}\n\n"
            f"{bot.REPORT_SEPARATOR}\n"
            f"🆔 NIK: {bot.escape(pending_entry.get('nik', '-'))}\n"
            f"📋 Alasan: {bot.escape(reason)}\n\n"
            "Silakan hubungi owner/admin lalu coba lagi bila data sudah benar."
        ),
        parse_mode="HTML",
    )


def build_group_overview(stats: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in stats.get("job_real_stats") or []:
        total = int(item.get("total") or 0)
        submitted = int(item.get("hadir") or 0)
        missing = int(item.get("belum") or max(total - submitted, 0))
        rows.append(
            {
                "name": str(item.get("job_id_real") or "TIDAK DIKETAHUI"),
                "total": total,
                "present": submitted,
                "absent": missing,
                "percent": float(item.get("persen_hadir") or 0.0),
            }
        )
    return rows


def build_attendance_trend(target_date: datetime | None = None, days: int = 14) -> list[dict[str, Any]]:
    if web_db_read_enabled():
        return build_db_attendance_trend(target_date, days)

    end_date = (target_date or bot.get_target_absen_date()).date()
    start_date = end_date - timedelta(days=days - 1)
    headers = bot.sheet_call("row_values", 1)
    all_rows = bot.sheet_call("get_all_values")
    nama_column = bot.get_nama_teknisi_column_index(headers)
    tanggal_column = bot.get_tanggal_absen_column_index(headers)
    timestamp_column = bot.get_timestamp_column_index(headers)
    total_teknisi = len(bot.get_teknisi_options())

    attendance_by_day: dict[str, dict[str, datetime | None]] = {}
    if None not in {nama_column, tanggal_column, timestamp_column}:
        for row in all_rows[1:]:
            nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
            tanggal = row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
            timestamp_value = row[timestamp_column - 1].strip() if len(row) >= timestamp_column else ""
            if not nama or not tanggal:
                continue
            parsed_timestamp = bot.parse_sheet_timestamp(timestamp_value)
            if parsed_timestamp is None:
                continue
            current = attendance_by_day.setdefault(tanggal, {})
            previous = current.get(nama)
            if previous is None or parsed_timestamp < previous:
                current[nama] = parsed_timestamp

    series: list[dict[str, Any]] = []
    for offset in range(days):
        current_date = start_date + timedelta(days=offset)
        tanggal_label = current_date.strftime("%d/%m/%Y")
        entries = attendance_by_day.get(tanggal_label, {})
        hadir = len(entries)
        telat = sum(1 for timestamp in entries.values() if timestamp and bot.is_late_submission(timestamp))
        tepat = max(hadir - telat, 0)
        belum = max(total_teknisi - hadir, 0)
        percent = round((hadir / total_teknisi) * 100, 1) if total_teknisi else 0.0
        series.append(
            {
                "date": tanggal_label,
                "short_label": current_date.strftime("%d/%m"),
                "hadir": hadir,
                "belum": belum,
                "telat": telat,
                "tepat": tepat,
                "percent": percent,
                "total": total_teknisi,
            }
        )
    return series


def build_db_attendance_trend(target_date: datetime | None = None, days: int = 14) -> list[dict[str, Any]]:
    target = target_date or bot.get_target_absen_date()
    end_date = target.date()
    start_date = end_date - timedelta(days=days - 1)
    technicians = bot.fetch_valid_db_tacc_technicians(
        target,
        service_areas=bot.BRANCH_ATTENDANCE_SERVICE_AREAS,
    )
    valid_niks = {
        postgres_store.normalize_nik(row.get("nik"))
        for row in technicians
        if postgres_store.normalize_nik(row.get("nik"))
    }
    all_rows = postgres_store.fetch_tactical_status_between_dates(start_date, end_date)

    attendance_by_day: dict[str, dict[str, dict[str, Any]]] = {}
    for row in all_rows:
        attendance_date = row.get("status_date")
        clean_nik = postgres_store.normalize_nik(row.get("nik"))
        if not attendance_date or not clean_nik or clean_nik not in valid_niks:
            continue
        tanggal_label = attendance_date.strftime("%d/%m/%Y")
        attendance_by_day.setdefault(tanggal_label, {})[clean_nik] = row

    series: list[dict[str, Any]] = []
    for offset in range(days):
        current_date = start_date + timedelta(days=offset)
        tanggal_label = current_date.strftime("%d/%m/%Y")
        entries = attendance_by_day.get(tanggal_label, {})
        total_teknisi = len(valid_niks)
        hadir = sum(
            1
            for row in entries.values()
            if postgres_store.tactical_row_is_submitted(row, current_date)
        )
        telat = sum(
            1
            for row in entries.values()
            if postgres_store.tactical_row_is_submitted(row, current_date)
            and isinstance(row.get("presence_at"), datetime)
            and bot.is_late_submission(row["presence_at"])
        )
        tepat = sum(
            1
            for row in entries.values()
            if postgres_store.tactical_row_is_submitted(row, current_date)
            and isinstance(row.get("presence_at"), datetime)
            and not bot.is_late_submission(row["presence_at"])
        )
        belum = max(total_teknisi - hadir, 0)
        percent = round((hadir / total_teknisi) * 100, 1) if total_teknisi else 0.0
        series.append(
            {
                "date": tanggal_label,
                "short_label": current_date.strftime("%d/%m"),
                "hadir": hadir,
                "belum": belum,
                "telat": telat,
                "tepat": tepat,
                "percent": percent,
                "total": total_teknisi,
            }
        )
    return series


def build_attendance_heatmap(target_date: datetime | None = None, days: int = 35) -> list[dict[str, Any]]:
    trend = build_attendance_trend(target_date, days)
    heatmap: list[dict[str, Any]] = []
    for item in trend:
        percent = item["percent"]
        if percent >= 90:
            level = 4
        elif percent >= 75:
            level = 3
        elif percent >= 50:
            level = 2
        elif percent > 0:
            level = 1
        else:
            level = 0
        heatmap.append(
            {
                "date": item["date"],
                "short_label": item["short_label"],
                "hadir": item["hadir"],
                "total": item["total"],
                "percent": percent,
                "level": level,
            }
        )
    return heatmap


def build_web_late_ranking(target_date: datetime | None = None, limit: int = 10) -> list[tuple[str, int]]:
    if not web_db_read_enabled():
        return bot.build_late_ranking(bot.sheet_call("row_values", 1))[:limit]

    end_date = (target_date or bot.get_target_absen_date()).date()
    start_date = datetime(2020, 1, 1).date()
    rows = postgres_store.fetch_attendance_between_dates(start_date, end_date)
    late_dates_by_name: dict[str, set[str]] = {}
    display_name_by_key: dict[str, str] = {}
    for row in rows:
        if not is_late_attendance_row(row):
            continue
        full_name = str(row.get("full_name") or "").strip()
        attendance_date = row.get("attendance_date")
        if not full_name or not attendance_date:
            continue
        normalized_name = str(row.get("normalized_name") or postgres_store.normalize_name(full_name))
        display_name_by_key.setdefault(normalized_name, full_name)
        late_dates_by_name.setdefault(normalized_name, set()).add(attendance_date.strftime("%Y-%m-%d"))

    ranking = [
        (display_name_by_key.get(normalized_name, normalized_name), len(dates))
        for normalized_name, dates in late_dates_by_name.items()
    ]
    ranking.sort(key=lambda item: (-item[1], item[0]))
    return ranking[:limit]


def summarize_ops_entries(selected_date: str, filtered_rows: list[dict[str, Any]]) -> dict[str, Any]:
    filtered_rows.sort(key=lambda item: item["parsed_timestamp"], reverse=True)

    status_counts = {"PENDING": 0, "APPROVED": 0, "COMPLETED": 0, "REJECTED": 0}
    method_counts: dict[str, int] = {}
    purpose_counts: dict[str, int] = {}
    total_nominal = 0
    total_approved = 0
    for item in filtered_rows:
        status_counts[item["status"]] = status_counts.get(item["status"], 0) + 1
        total_nominal += item["nominal"] or 0
        total_approved += item["approved"] or 0
        metode = item["metode"] or "LAINNYA"
        method_counts[metode] = method_counts.get(metode, 0) + 1
        for purpose in [segment.strip().upper() for segment in str(item["keperluan"]).split(",") if segment.strip()]:
            purpose_counts[purpose] = purpose_counts.get(purpose, 0) + 1

    top_methods = sorted(method_counts.items(), key=lambda pair: (-pair[1], pair[0]))[:5]
    top_purposes = sorted(purpose_counts.items(), key=lambda pair: (-pair[1], pair[0]))[:5]
    return {
        "data_available": True,
        "date": selected_date,
        "total_requests": len(filtered_rows),
        "total_nominal": bot.format_rupiah(total_nominal),
        "total_approved": bot.format_rupiah(total_approved),
        "status_counts": status_counts,
        "status_chart": [
            {"label": label.title(), "value": value}
            for label, value in status_counts.items()
        ],
        "top_methods": top_methods,
        "top_purposes": top_purposes,
        "latest_requests": filtered_rows[:50],
        "source": "PostgreSQL ArenHost" if web_db_read_enabled() else "Google Sheets",
    }


def build_ops_overview_from_db(target_date: datetime | None = None) -> dict[str, Any]:
    target = target_date or bot.get_target_absen_date()
    selected_date = target.strftime("%d/%m/%Y")
    fallback_timestamp = datetime.min.replace(tzinfo=bot.LOCAL_TIMEZONE)
    db_rows = postgres_store.fetch_ops_requests(target_date=target.date(), limit=2000)
    filtered_rows: list[dict[str, Any]] = []
    for row in db_rows:
        payload = bot.build_ops_payload_from_db_row(row)
        timestamp_value = payload.get("timestamp", "")
        filtered_rows.append(
            {
                "request_id": payload.get("request_id", ""),
                "timestamp": timestamp_value,
                "parsed_timestamp": bot.parse_sheet_timestamp(timestamp_value) or fallback_timestamp,
                "nama_teknisi": payload.get("nama_teknisi", ""),
                "keperluan": payload.get("keperluan", ""),
                "nominal": bot.parse_positive_integer(payload.get("nominal", "")) or 0,
                "approved": bot.parse_positive_integer(payload.get("nominal_approved", "")) or 0,
                "metode": payload.get("metode", ""),
                "status": (payload.get("status") or "PENDING").upper(),
                "plat": payload.get("plat", ""),
                "approved_by": payload.get("approved_by", ""),
            }
        )
    return summarize_ops_entries(selected_date, filtered_rows)


def summarize_surat_tugas_entries(selected_date: str, filtered_rows: list[dict[str, Any]]) -> dict[str, Any]:
    filtered_rows.sort(key=lambda item: item["parsed_timestamp"], reverse=True)

    destination_counts: dict[str, int] = {}
    transport_counts: dict[str, int] = {}
    total_personnel = 0
    for item in filtered_rows:
        total_personnel += item["jumlah_teknisi"] or 0
        destination = item["kota_tujuan"] or "TANPA TUJUAN"
        transport = item["transportasi"] or "LAINNYA"
        destination_counts[destination] = destination_counts.get(destination, 0) + 1
        transport_counts[transport] = transport_counts.get(transport, 0) + 1

    top_destinations = sorted(destination_counts.items(), key=lambda pair: (-pair[1], pair[0]))[:5]
    top_transport = sorted(transport_counts.items(), key=lambda pair: (-pair[1], pair[0]))[:5]
    return {
        "data_available": True,
        "date": selected_date,
        "total_requests": len(filtered_rows),
        "total_personnel": total_personnel,
        "latest_requests": filtered_rows[:50],
        "top_destinations": top_destinations,
        "top_transport": top_transport,
        "source": "PostgreSQL ArenHost" if web_db_read_enabled() else "Google Sheets",
    }


def build_surat_tugas_overview_from_db(target_date: datetime | None = None) -> dict[str, Any]:
    target = target_date or bot.get_target_absen_date()
    selected_date = target.strftime("%d/%m/%Y")
    fallback_timestamp = datetime.min.replace(tzinfo=bot.LOCAL_TIMEZONE)
    db_rows = postgres_store.fetch_surat_tugas_requests(target_date=target.date(), limit=2000)
    filtered_rows: list[dict[str, Any]] = []
    for row in db_rows:
        payload = bot.build_surat_tugas_payload_from_db_row(row)
        timestamp_value = payload.get("TIMESTAMP", "")
        filtered_rows.append(
            {
                "request_id": payload.get("REQUEST ID", ""),
                "timestamp": timestamp_value,
                "parsed_timestamp": bot.parse_sheet_timestamp(timestamp_value) or fallback_timestamp,
                "nama_teknisi": payload.get("NAMA TEKNISI", ""),
                "jumlah_teknisi": bot.parse_positive_integer(payload.get("JUMLAH TEKNISI", "")) or 0,
                "perihal": payload.get("PERIHAL PEKERJAAN", ""),
                "lokasi": payload.get("DI LOKASI", ""),
                "kota_asal": payload.get("KOTA ASAL", ""),
                "kota_tujuan": payload.get("KOTA TUJUAN", ""),
                "tanggal_mulai": payload.get("TANGGAL MULAI", ""),
                "tanggal_selesai": payload.get("TANGGAL SELESAI", ""),
                "rifo_ta": payload.get("RIFO /TA", ""),
                "penginapan": payload.get("PENGINAPAN", ""),
                "transportasi": payload.get("TRANSPORTASI", ""),
                "cc": payload.get("CC", ""),
                "requester": payload.get("REQUESTER FULL NAME", "") or payload.get("REQUESTER USERNAME", ""),
            }
        )
    return summarize_surat_tugas_entries(selected_date, filtered_rows)


def build_ops_detail_overview(request_id: str) -> dict[str, Any] | None:
    if not web_db_read_enabled():
        return None

    row = postgres_store.get_ops_request(request_id)
    if not row:
        return None

    payload = bot.build_ops_payload_from_db_row(row)
    events = []
    try:
        events = postgres_store.fetch_ops_request_events(payload.get("request_id") or request_id, limit=100)
    except Exception as exc:
        bot.logger.warning("Gagal membaca event OPS dari PostgreSQL ArenHost", exc_info=exc)

    def amount(key: str) -> str:
        value = bot.parse_positive_integer(payload.get(key, ""))
        return bot.format_rupiah(value or 0)

    evidence_fields = [
        ("Plat", "plat_evident", "plat_evident_analysis"),
        ("ODO Sebelum", "odo_sebelum_evident", "odo_sebelum_analysis"),
        ("Bukti Transfer", "bukti_tf", ""),
        ("ODO Sesudah", "odo_sesudah_evident", "odo_sesudah_analysis"),
        ("Nota", "nota", ""),
    ]
    evidences = [
        {
            "label": label,
            "path": payload.get(path_key, ""),
            "analysis": payload.get(analysis_key, "") if analysis_key else "",
        }
        for label, path_key, analysis_key in evidence_fields
        if payload.get(path_key, "") or (analysis_key and payload.get(analysis_key, ""))
    ]
    formatted_events = []
    for event in events:
        event_time = event.get("event_time")
        formatted_events.append(
            {
                "time": event_time.strftime("%d/%m/%Y %H:%M:%S") if hasattr(event_time, "strftime") else "",
                "type": str(event.get("event_type") or "").upper(),
                "actor": str(event.get("actor_full_name") or event.get("actor_username") or event.get("actor_user_id") or ""),
                "detail": str(event.get("detail") or ""),
            }
        )
    return {
        "request_id": payload.get("request_id") or request_id,
        "status": payload.get("status") or "PENDING",
        "timestamp": payload.get("timestamp", ""),
        "tanggal": payload.get("tanggal", ""),
        "nama_teknisi": payload.get("nama_teknisi", ""),
        "jumlah_teknisi": payload.get("jumlah_teknisi", ""),
        "nik": payload.get("nik", ""),
        "keperluan": payload.get("keperluan", ""),
        "detail_keperluan": payload.get("detail_keperluan", ""),
        "tujuan": payload.get("tujuan", ""),
        "nominal": amount("nominal"),
        "nominal_approved": amount("nominal_approved"),
        "metode": payload.get("metode", ""),
        "no_rek": payload.get("no_rek", ""),
        "plat": payload.get("plat", ""),
        "jenis": payload.get("jenis", ""),
        "odo_sebelum": payload.get("odo_sebelum", ""),
        "odo_sesudah": payload.get("odo_sesudah", ""),
        "requester": payload.get("requester_full_name") or payload.get("requester_username") or payload.get("requester_chat_id"),
        "requester_chat_id": payload.get("requester_chat_id", ""),
        "sto": payload.get("sto", ""),
        "service_area": payload.get("service_area", ""),
        "job_id_real": payload.get("job_id_real", ""),
        "approved_by": payload.get("approved_by", ""),
        "approved_at": payload.get("approved_at", ""),
        "completed_at": payload.get("completed_at", ""),
        "catatan_owner": payload.get("catatan_owner", ""),
        "evidences": evidences,
        "events": formatted_events,
        "raw_payload": row.get("raw_payload") if isinstance(row.get("raw_payload"), dict) else {},
    }


def build_surat_tugas_detail_overview(request_id: str) -> dict[str, Any] | None:
    if not web_db_read_enabled():
        return None

    row = postgres_store.get_surat_tugas_request(request_id)
    if not row:
        return None

    payload = bot.build_surat_tugas_payload_from_db_row(row)
    tanggal_berangkat = payload.get("TANGGAL BERANGKAT") or payload.get("TANGGAL MULAI", "")
    tanggal_kembali = payload.get("TANGGAL KEMBALI") or payload.get("TANGGAL SELESAI", "")
    return {
        "request_id": payload.get("REQUEST ID") or request_id,
        "timestamp": payload.get("TIMESTAMP", ""),
        "tanggal_input": payload.get("TANGGAL INPUT", ""),
        "nama_teknisi": payload.get("NAMA TEKNISI", ""),
        "nik": payload.get("NIK", ""),
        "jumlah_teknisi": payload.get("JUMLAH TEKNISI", ""),
        "perihal": payload.get("PERIHAL PEKERJAAN", ""),
        "lokasi": payload.get("DI LOKASI", ""),
        "kota_asal": payload.get("KOTA ASAL", ""),
        "kota_tujuan": payload.get("KOTA TUJUAN", ""),
        "tanggal_berangkat": tanggal_berangkat,
        "tanggal_kembali": tanggal_kembali,
        "tanggal_mulai": payload.get("TANGGAL MULAI", ""),
        "tanggal_selesai": payload.get("TANGGAL SELESAI", ""),
        "rifo_ta": payload.get("RIFO /TA", ""),
        "penginapan": payload.get("PENGINAPAN", ""),
        "transportasi": payload.get("TRANSPORTASI", ""),
        "cc": payload.get("CC", ""),
        "requester": payload.get("REQUESTER FULL NAME") or payload.get("REQUESTER USERNAME") or payload.get("REQUESTER CHAT ID"),
        "requester_username": payload.get("REQUESTER USERNAME", ""),
        "requester_chat_id": payload.get("REQUESTER CHAT ID", ""),
        "formatted_message": payload.get("FORMAT HASIL", ""),
        "status": str(row.get("status") or "CREATED").upper(),
        "raw_payload": row.get("raw_payload") if isinstance(row.get("raw_payload"), dict) else {},
    }


def build_ops_overview(target_date: datetime | None = None) -> dict[str, Any]:
    selected_date = (target_date or bot.get_target_absen_date()).strftime("%d/%m/%Y")
    fallback_timestamp = datetime.min.replace(tzinfo=bot.LOCAL_TIMEZONE)
    if web_db_read_enabled():
        return build_ops_overview_from_db(target_date)

    headers, all_rows = bot.get_sbb_headers_and_rows()
    tanggal_column = bot.find_form_column_index(headers, "tanggal", "date")
    timestamp_column = bot.find_form_column_index(headers, "timestamp", "waktu", "datetime")
    request_id_column = bot.find_form_column_index(headers, "request id", "id request", "id")
    nama_column = bot.find_form_column_index(headers, "nama teknisi", "nama")
    keperluan_column = bot.find_form_column_index(headers, "keperluan", "purpose")
    nominal_column = bot.find_form_column_index(headers, "nominal", "amount")
    approved_column = bot.find_form_column_index(headers, "nominal approved", "approved nominal", "nominal acc")
    metode_column = bot.find_form_column_index(headers, "metode")
    status_column = bot.find_form_column_index(headers, "status")
    plat_column = bot.find_form_column_index(headers, "plat", "plate", "nopol")
    approved_by_column = bot.find_form_column_index(headers, "approved by", "approval by")

    filtered_rows: list[dict[str, Any]] = []
    for row in all_rows[1:]:
        tanggal = row[tanggal_column - 1].strip() if tanggal_column and len(row) >= tanggal_column else ""
        if tanggal != selected_date:
            continue
        timestamp_value = row[timestamp_column - 1].strip() if timestamp_column and len(row) >= timestamp_column else ""
        filtered_rows.append(
            {
                "request_id": row[request_id_column - 1].strip() if request_id_column and len(row) >= request_id_column else "",
                "timestamp": timestamp_value,
                "parsed_timestamp": bot.parse_sheet_timestamp(timestamp_value) or fallback_timestamp,
                "nama_teknisi": row[nama_column - 1].strip() if nama_column and len(row) >= nama_column else "",
                "keperluan": row[keperluan_column - 1].strip() if keperluan_column and len(row) >= keperluan_column else "",
                "nominal": bot.parse_positive_integer(row[nominal_column - 1]) if nominal_column and len(row) >= nominal_column else 0,
                "approved": bot.parse_positive_integer(row[approved_column - 1]) if approved_column and len(row) >= approved_column else 0,
                "metode": row[metode_column - 1].strip() if metode_column and len(row) >= metode_column else "",
                "status": row[status_column - 1].strip().upper() if status_column and len(row) >= status_column else "PENDING",
                "plat": row[plat_column - 1].strip() if plat_column and len(row) >= plat_column else "",
                "approved_by": row[approved_by_column - 1].strip() if approved_by_column and len(row) >= approved_by_column else "",
            }
        )

    return summarize_ops_entries(selected_date, filtered_rows)


def build_surat_tugas_overview(target_date: datetime | None = None) -> dict[str, Any]:
    selected_date = (target_date or bot.get_target_absen_date()).strftime("%d/%m/%Y")
    fallback_timestamp = datetime.min.replace(tzinfo=bot.LOCAL_TIMEZONE)
    if web_db_read_enabled():
        return build_surat_tugas_overview_from_db(target_date)

    headers, all_rows = bot.get_surat_tugas_headers_and_rows()
    tanggal_input_column = bot.find_form_column_index(headers, "tanggal input", "tanggal", "date")
    timestamp_column = bot.find_form_column_index(headers, "timestamp", "waktu", "datetime")
    request_id_column = bot.find_form_column_index(headers, "request id", "id request", "id")
    nama_column = bot.find_form_column_index(headers, "nama teknisi", "nama")
    jumlah_column = bot.find_form_column_index(headers, "jumlah teknisi", "jumlah")
    perihal_column = bot.find_form_column_index(headers, "perihal pekerjaan", "perihal")
    lokasi_column = bot.find_form_column_index(headers, "di lokasi", "lokasi")
    asal_column = bot.find_form_column_index(headers, "kota asal")
    tujuan_column = bot.find_form_column_index(headers, "kota tujuan")
    mulai_column = bot.find_form_column_index(headers, "tanggal mulai")
    selesai_column = bot.find_form_column_index(headers, "tanggal selesai")
    rifo_column = bot.find_form_column_index(headers, "rifo /ta", "rifo/ta", "rifo ta")
    penginapan_column = bot.find_form_column_index(headers, "penginapan")
    transportasi_column = bot.find_form_column_index(headers, "transportasi")
    cc_column = bot.find_form_column_index(headers, "cc")
    requester_column = bot.find_form_column_index(headers, "requester full name", "requester")

    filtered_rows: list[dict[str, Any]] = []
    for row in all_rows[1:]:
        tanggal = row[tanggal_input_column - 1].strip() if tanggal_input_column and len(row) >= tanggal_input_column else ""
        if tanggal != selected_date:
            continue
        timestamp_value = row[timestamp_column - 1].strip() if timestamp_column and len(row) >= timestamp_column else ""
        jumlah_teknisi = bot.parse_positive_integer(row[jumlah_column - 1]) if jumlah_column and len(row) >= jumlah_column else 0
        filtered_rows.append(
            {
                "request_id": row[request_id_column - 1].strip() if request_id_column and len(row) >= request_id_column else "",
                "timestamp": timestamp_value,
                "parsed_timestamp": bot.parse_sheet_timestamp(timestamp_value) or fallback_timestamp,
                "nama_teknisi": row[nama_column - 1].strip() if nama_column and len(row) >= nama_column else "",
                "jumlah_teknisi": jumlah_teknisi or 0,
                "perihal": row[perihal_column - 1].strip() if perihal_column and len(row) >= perihal_column else "",
                "lokasi": row[lokasi_column - 1].strip() if lokasi_column and len(row) >= lokasi_column else "",
                "kota_asal": row[asal_column - 1].strip() if asal_column and len(row) >= asal_column else "",
                "kota_tujuan": row[tujuan_column - 1].strip() if tujuan_column and len(row) >= tujuan_column else "",
                "tanggal_mulai": row[mulai_column - 1].strip() if mulai_column and len(row) >= mulai_column else "",
                "tanggal_selesai": row[selesai_column - 1].strip() if selesai_column and len(row) >= selesai_column else "",
                "rifo_ta": row[rifo_column - 1].strip() if rifo_column and len(row) >= rifo_column else "",
                "penginapan": row[penginapan_column - 1].strip() if penginapan_column and len(row) >= penginapan_column else "",
                "transportasi": row[transportasi_column - 1].strip() if transportasi_column and len(row) >= transportasi_column else "",
                "cc": row[cc_column - 1].strip() if cc_column and len(row) >= cc_column else "",
                "requester": row[requester_column - 1].strip() if requester_column and len(row) >= requester_column else "",
            }
        )

    return summarize_surat_tugas_entries(selected_date, filtered_rows)


def build_jadwal_kehadiran_overview(target_month: datetime) -> dict[str, Any]:
    headers, all_rows = bot.get_jadwal_kehadiran_headers_and_rows(target_month)
    timestamp_column = bot.find_form_column_index(headers, "timestamp input", "timestamp", "waktu")
    tanggal_column = bot.find_form_column_index(headers, "tanggal", "date")
    group_column = bot.find_form_column_index(headers, "group", "grup")
    nama_column = bot.find_form_column_index(headers, "nama teknisi", "nama")
    nik_column = bot.find_form_column_index(headers, "nik")
    status_column = bot.find_form_column_index(headers, "status")
    input_by_column = bot.find_form_column_index(headers, "input by", "input")

    fallback_timestamp = datetime.min.replace(tzinfo=bot.LOCAL_TIMEZONE)
    deduped_entries: dict[tuple[str, str, str], dict[str, Any]] = {}
    skipped_rows = 0

    for row in all_rows[1:]:
        tanggal_value = row[tanggal_column - 1].strip() if tanggal_column and len(row) >= tanggal_column else ""
        parsed_date = bot.parse_surat_tugas_date(tanggal_value)
        if parsed_date is None or parsed_date.year != target_month.year or parsed_date.month != target_month.month:
            if tanggal_value.strip():
                skipped_rows += 1
            continue

        group_name = (
            row[group_column - 1].strip().upper()
            if group_column and len(row) >= group_column
            else ""
        )
        if not group_name:
            skipped_rows += 1
            continue

        nama = row[nama_column - 1].strip() if nama_column and len(row) >= nama_column else ""
        nik = row[nik_column - 1].strip() if nik_column and len(row) >= nik_column else ""
        person_key = nik or nama.upper()
        if not person_key:
            skipped_rows += 1
            continue

        timestamp_value = row[timestamp_column - 1].strip() if timestamp_column and len(row) >= timestamp_column else ""
        parsed_timestamp = bot.parse_sheet_timestamp(timestamp_value) or fallback_timestamp
        status = bot.normalize_jadwal_status(row[status_column - 1].strip() if status_column and len(row) >= status_column else "")
        if not status:
            skipped_rows += 1
            continue

        dedupe_key = (parsed_date.strftime("%Y-%m-%d"), group_name, person_key)
        previous = deduped_entries.get(dedupe_key)
        if previous is None or parsed_timestamp >= previous["parsed_timestamp"]:
            deduped_entries[dedupe_key] = {
                "date": parsed_date,
                "group": group_name,
                "nama": nama,
                "nik": nik,
                "status": status,
                "input_by": row[input_by_column - 1].strip() if input_by_column and len(row) >= input_by_column else "",
                "parsed_timestamp": parsed_timestamp,
            }

    per_group_daily: dict[str, dict[str, dict[str, Any]]] = {}
    for entry in deduped_entries.values():
        group_name = entry["group"]
        date_key = entry["date"].strftime("%Y-%m-%d")
        bucket = per_group_daily.setdefault(group_name, {}).setdefault(
            date_key,
            {
                "date": entry["date"],
                "total": 0,
                "hadir": 0,
                "cuti": 0,
                "izin": 0,
                "libur": 0,
                "lainnya": 0,
            },
        )
        bucket["total"] += 1
        if entry["status"] == "HADIR":
            bucket["hadir"] += 1
        elif entry["status"] == "CUTI":
            bucket["cuti"] += 1
        elif entry["status"] == "IZIN":
            bucket["izin"] += 1
        elif entry["status"] == "LIBUR":
            bucket["libur"] += 1
        else:
            bucket["lainnya"] += 1

    known_groups = list(bot.JADWAL_GROUP_ORDER)
    extra_groups = sorted(group for group in per_group_daily if group not in known_groups)
    group_order = known_groups + extra_groups

    days_in_month = calendar.monthrange(target_month.year, target_month.month)[1]
    group_sections: list[dict[str, Any]] = []
    global_totals = {"total": 0, "hadir": 0, "cuti": 0, "izin": 0, "libur": 0, "lainnya": 0}

    for group_name in group_order:
        daily_map = per_group_daily.get(group_name, {})
        daily_rows: list[dict[str, Any]] = []
        monthly_totals = {"total": 0, "hadir": 0, "cuti": 0, "izin": 0, "libur": 0, "lainnya": 0, "active_days": 0}

        for day in range(1, days_in_month + 1):
            current_date = target_month.replace(day=day)
            date_key = current_date.strftime("%Y-%m-%d")
            counts = daily_map.get(
                date_key,
                {"date": current_date, "total": 0, "hadir": 0, "cuti": 0, "izin": 0, "libur": 0, "lainnya": 0},
            )
            hadir_percent = round((counts["hadir"] / counts["total"]) * 100, 1) if counts["total"] else 0.0
            if counts["total"]:
                monthly_totals["active_days"] += 1
            daily_rows.append(
                {
                    "date": current_date.strftime("%d/%m/%Y"),
                    "day_label": current_date.strftime("%d %b"),
                    "weekday": current_date.strftime("%a"),
                    "total": counts["total"],
                    "hadir": counts["hadir"],
                    "cuti": counts["cuti"],
                    "izin": counts["izin"],
                    "libur": counts["libur"],
                    "lainnya": counts["lainnya"],
                    "hadir_percent": hadir_percent,
                }
            )
            for key in ("total", "hadir", "cuti", "izin", "libur", "lainnya"):
                monthly_totals[key] += counts[key]

        monthly_percent = round((monthly_totals["hadir"] / monthly_totals["total"]) * 100, 1) if monthly_totals["total"] else 0.0
        for key in global_totals:
            global_totals[key] += monthly_totals[key]
        group_sections.append(
            {
                "name": group_name,
                "daily_rows": daily_rows,
                "monthly_totals": monthly_totals,
                "monthly_percent": monthly_percent,
            }
        )

    global_percent = round((global_totals["hadir"] / global_totals["total"]) * 100, 1) if global_totals["total"] else 0.0
    month_label = f"{bot.SURAT_TUGAS_MONTH_NAMES[target_month.month]} {target_month.year}"
    return {
        "month_value": target_month.strftime("%Y-%m"),
        "month_label": month_label,
        "group_sections": group_sections,
        "global_totals": global_totals,
        "global_percent": global_percent,
        "group_count": len(group_sections),
        "sheet_headers": bot.JADWAL_KEHADIRAN_HEADERS,
        "entry_count": len(deduped_entries),
        "skipped_rows": skipped_rows,
        "sheet_name": bot.JADWAL_KEHADIRAN_WORKSHEET_NAME,
    }


def db_attendance_to_web_entry(row: dict[str, Any]) -> dict[str, str]:
    if not row:
        return {}
    return {
        "timestamp": str(row.get("input_time_text") or ""),
        "tanggal_absen": str(row.get("attendance_date_text") or ""),
        "keterangan": str(row.get("keterangan") or ""),
        "stream": str(row.get("stream") or ""),
        "status_absen": str(row.get("status_absen") or ""),
        "freetext": "",
        "evident": str(row.get("evident_drive_url") or row.get("evident_file_name") or ""),
    }


def get_db_teknisi_profile(nama: str) -> dict[str, Any]:
    target_key = postgres_store.normalize_name(nama)
    for technician in postgres_store.fetch_technicians():
        full_name = str(technician.get("full_name") or "").strip()
        if postgres_store.normalize_name(full_name) != target_key:
            continue
        return build_db_technician_profiles([technician]).get(full_name, {})
    return {}


def get_web_teknisi_profile(nama: str) -> dict[str, Any]:
    if web_db_read_enabled():
        return get_db_teknisi_profile(nama)
    return bot.get_teknisi_profile(nama)


def get_web_teknisi_names() -> list[str]:
    if web_db_read_enabled():
        return [
            str(technician.get("full_name") or "").strip()
            for technician in postgres_store.fetch_technicians()
            if str(technician.get("full_name") or "").strip()
        ]
    return bot.get_teknisi_options()


def get_web_latest_absen_for_teknisi(nama: str) -> dict[str, str]:
    if web_db_read_enabled():
        rows = postgres_store.fetch_recent_attendance_for_name(nama, 1)
        return db_attendance_to_web_entry(rows[0]) if rows else {}
    return bot.get_latest_absen_for_teknisi(nama)


def build_db_teknisi_rows(target_date: datetime | None = None) -> list[dict[str, Any]]:
    target = target_date or bot.get_target_absen_date()
    technicians = bot.fetch_valid_db_tacc_technicians(
        target,
        service_areas=bot.BRANCH_ATTENDANCE_SERVICE_AREAS,
    )
    today_rows = postgres_store.fetch_attendance_for_date(target)
    tactical_rows = postgres_store.fetch_tactical_status_for_date(target)
    latest_rows = postgres_store.fetch_latest_attendance()
    today_by_name = {
        str(row.get("normalized_name") or postgres_store.normalize_name(row.get("full_name"))): row
        for row in today_rows
        if row.get("full_name")
    }
    latest_by_name = {
        str(row.get("normalized_name") or postgres_store.normalize_name(row.get("full_name"))): row
        for row in latest_rows
        if row.get("full_name")
    }
    today_by_nik = {
        postgres_store.normalize_nik(row.get("nik")): row
        for row in today_rows
        if postgres_store.normalize_nik(row.get("nik"))
    }
    latest_by_nik = {
        postgres_store.normalize_nik(row.get("nik")): row
        for row in latest_rows
        if postgres_store.normalize_nik(row.get("nik"))
    }
    tactical_by_nik = {
        postgres_store.normalize_nik(row.get("nik")): row
        for row in tactical_rows
        if postgres_store.normalize_nik(row.get("nik"))
    }
    rows: list[dict[str, Any]] = []

    for technician in technicians:
        nama = str(technician.get("full_name") or "").strip()
        if not nama:
            continue
        normalized_name = postgres_store.normalize_name(nama)
        profile = build_db_technician_profiles([technician]).get(nama) or {}
        clean_nik = postgres_store.normalize_nik(technician.get("nik"))
        today_attendance = today_by_nik.get(clean_nik) if clean_nik else None
        today_attendance = today_attendance or today_by_name.get(normalized_name)
        latest = today_attendance or (latest_by_nik.get(clean_nik) if clean_nik else None) or latest_by_name.get(normalized_name) or {}
        tactical_today = tactical_by_nik.get(postgres_store.normalize_nik(profile.get("nik")))
        latest_entry = db_attendance_to_web_entry(latest)
        real_job = profile.get("real_job") or bot.normalize_real_job_label(str(latest.get("job_id_real") or ""))
        group_name = bot.map_real_job_to_report_group(real_job) or real_job or "-"
        tactical_code = postgres_store.normalize_tactical_attendance_code(
            (tactical_today or {}).get("attendance_code")
        )
        tactical_category = postgres_store.tactical_row_status_category(tactical_today, target)
        is_present_today = tactical_category != "BELUM ADA STATUS"
        if is_present_today:
            status_today = tactical_code
            status_category = tactical_category.lower()
            status_chip_class = "success" if tactical_code == "MASUK" else "warn"
        else:
            status_today = "BELUM ADA STATUS"
            status_category = "belum ada status"
            status_chip_class = "error"

        tactical_sync_at = (tactical_today or {}).get("last_sync_at")
        if isinstance(tactical_sync_at, datetime):
            tactical_sync_label = tactical_sync_at.astimezone(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M WIB")
        else:
            tactical_sync_label = str(tactical_sync_at or "")
        display_nik = profile.get("nik", "") or str(latest.get("nik") or "")
        rows.append(
            {
                "id": profile.get("id"),
                "nama": nama,
                "nik": display_nik,
                "real_job": real_job,
                "group_name": group_name,
                "sto": profile.get("sto", ""),
                "username": profile.get("telegram_username", "") or str(latest.get("telegram_username") or ""),
                "chat_id": profile.get("telegram_chat_id", "") or str(latest.get("telegram_user_id") or ""),
                "is_present_today": is_present_today,
                "status_today": status_today,
                "status_category": status_category,
                "status_chip_class": status_chip_class,
                "tactical_code": tactical_code,
                "tactical_last_sync": tactical_sync_label,
                "nik_valid": bool(postgres_store.normalize_nik(display_nik)),
                "attendance_source": (
                    "TACTICAL + BOT"
                    if is_present_today and today_attendance
                    else "TACTICAL"
                    if is_present_today
                    else "BOT/LENSA (BUKAN STATUS TACTICAL)"
                    if today_attendance
                    else "-"
                ),
                "latest_timestamp": latest_entry.get("timestamp", ""),
                "latest_keterangan": latest_entry.get("keterangan", ""),
                "latest_status_absen": latest_entry.get("status_absen", ""),
                "latest_stream": latest_entry.get("stream", ""),
            }
        )

    status_order = {"masuk": 0, "libur": 1, "cuti": 2, "status lainnya": 3, "belum ada status": 4}
    rows.sort(key=lambda item: (status_order.get(item["status_category"], 3), item["nama"]))
    return rows


def build_teknisi_rows(target_date: datetime | None = None) -> list[dict[str, Any]]:
    if web_db_read_enabled():
        return build_db_teknisi_rows(target_date)

    stats = bot.build_absen_stats(target_date)
    target_label = stats["tanggal_absen"]
    rows: list[dict[str, Any]] = []

    for nama in stats["semua_teknisi"]:
        profile = bot.get_teknisi_profile(nama)
        latest = bot.get_latest_absen_for_teknisi(nama)
        is_present_today = nama in stats["hadir_set"]
        latest_for_today = latest if latest.get("tanggal_absen") == target_label else {}
        group_name = bot.map_real_job_to_report_group(profile.get("real_job", "")) or profile.get("real_job", "") or "-"
        fallback_status = str(latest_for_today.get("status_absen") or "").strip().upper()
        if is_present_today:
            status_today = fallback_status or "ABSEN BOT"
            status_category = "masuk" if status_today in {"MASUK", "HADIR"} else "status lainnya"
            status_chip_class = "success"
        else:
            status_today = "BELUM ADA STATUS"
            status_category = "belum ada status"
            status_chip_class = "error"
        display_nik = profile.get("nik", "")
        rows.append(
            {
                "nama": nama,
                "nik": display_nik,
                "real_job": profile.get("real_job", ""),
                "group_name": group_name,
                "sto": profile.get("sto", ""),
                "username": profile.get("telegram_username", ""),
                "chat_id": profile.get("telegram_chat_id", ""),
                "is_present_today": is_present_today,
                "status_today": status_today,
                "status_category": status_category,
                "status_chip_class": status_chip_class,
                "tactical_code": "",
                "tactical_last_sync": "",
                "nik_valid": bool(postgres_store.normalize_nik(display_nik)),
                "attendance_source": "BOT" if is_present_today else "-",
                "latest_timestamp": latest_for_today.get("timestamp", latest.get("timestamp", "")),
                "latest_keterangan": latest_for_today.get("keterangan", latest.get("keterangan", "")),
                "latest_status_absen": latest_for_today.get("status_absen", latest.get("status_absen", "")),
                "latest_stream": latest_for_today.get("stream", latest.get("stream", "")),
            }
        )

    rows.sort(key=lambda item: (item["status_category"] == "belum ada status", item["nama"]))
    return rows


def build_recent_attendance(nama: str, limit: int = 7) -> list[dict[str, str]]:
    if web_db_read_enabled():
        return [
            db_attendance_to_web_entry(row)
            for row in postgres_store.fetch_recent_attendance_for_name(nama, limit)
        ]

    headers = bot.sheet_call("row_values", 1)
    all_rows = bot.sheet_call("get_all_values")
    nama_column = bot.get_nama_teknisi_column_index(headers)
    timestamp_column = bot.get_timestamp_column_index(headers)
    tanggal_column = bot.get_tanggal_absen_column_index(headers)
    keterangan_column = bot.find_form_column_index(headers, "keterangan", "status")
    status_absen_column = bot.find_form_column_index(headers, "status absen")
    stream_column = bot.find_form_column_index(headers, "stream")
    evident_column = bot.get_evident_column_index(headers)
    freetext_column = bot.find_form_column_index(headers, "freetext")
    if nama_column is None:
        return []

    entries: list[tuple[datetime | None, dict[str, str]]] = []
    fallback_timestamp = datetime.min.replace(tzinfo=bot.LOCAL_TIMEZONE)
    for row in all_rows[1:]:
        row_name = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        if row_name != nama:
            continue
        timestamp_value = row[timestamp_column - 1].strip() if timestamp_column and len(row) >= timestamp_column else ""
        entry = {
            "timestamp": timestamp_value,
            "tanggal_absen": row[tanggal_column - 1].strip() if tanggal_column and len(row) >= tanggal_column else "",
            "keterangan": row[keterangan_column - 1].strip() if keterangan_column and len(row) >= keterangan_column else "",
            "status_absen": row[status_absen_column - 1].strip() if status_absen_column and len(row) >= status_absen_column else "",
            "stream": row[stream_column - 1].strip() if stream_column and len(row) >= stream_column else "",
            "evident": row[evident_column - 1].strip() if evident_column and len(row) >= evident_column else "",
            "freetext": row[freetext_column - 1].strip() if freetext_column and len(row) >= freetext_column else "",
        }
        entries.append((bot.parse_sheet_timestamp(timestamp_value), entry))

    entries.sort(key=lambda item: item[0] or fallback_timestamp, reverse=True)
    return [entry for _, entry in entries[:limit]]


def append_ai_chat_message(role: str, content: str) -> list[dict[str, str]]:
    history = session.get("ai_chat_history", [])
    history.append({"role": role, "content": content})
    history = history[-20:]
    session["ai_chat_history"] = history
    return history


def get_web_upload_context(conversation_key: str) -> str:
    docs = WEB_AI_UPLOAD_CONTEXTS.get(conversation_key, [])
    if not docs:
        return ""

    blocks: list[str] = []
    for index, item in enumerate(docs, start=1):
        name = item.get("name", f"Dokumen {index}")
        text = item.get("text", "").strip()
        if not text:
            continue
        blocks.append(f"Dokumen upload {index}: {name}\n{text}")
    return "\n\n".join(blocks).strip()


def extract_uploaded_file_text(uploaded_file: Any, max_chars: int = 12000) -> str:
    filename = str(getattr(uploaded_file, "filename", "") or "").strip()
    if not filename:
        return ""

    raw_bytes = uploaded_file.read()
    uploaded_file.stream.seek(0)
    extension = os.path.splitext(filename)[1].lower()

    if extension in {".txt", ".md", ".csv", ".json", ".log"}:
        return raw_bytes.decode("utf-8", errors="ignore")[:max_chars].strip()

    if extension == ".pdf" and getattr(bot, "PdfReader", None) is not None:
        try:
            reader = bot.PdfReader(io.BytesIO(raw_bytes))
            chunks: list[str] = []
            for page in reader.pages[:10]:
                page_text = (page.extract_text() or "").strip()
                if page_text:
                    chunks.append(page_text)
                if sum(len(chunk) for chunk in chunks) >= max_chars:
                    break
            return "\n".join(chunks)[:max_chars].strip()
        except Exception:
            return ""

    return ""


def approve_pending_account_web_action(identifier: str) -> tuple[bool, str]:
    pending_entry = bot.find_pending_approval_entry(identifier)
    if pending_entry is None:
        return False, "Request akun pending tidak ditemukan."

    if bot.db_write_available() and postgres_store is not None:
        technician = postgres_store.get_technician_by_nik(pending_entry["nik"])
        if technician is None:
            return False, f"NIK {pending_entry['nik']} tidak ditemukan di PostgreSQL ArenHost technicians."

        existing_chat = postgres_store.get_technician_by_chat_id(pending_entry.get("chat_id", ""))
        if (
            existing_chat
            and bot.normalize_nik_key(str(existing_chat.get("nik") or "")) != bot.normalize_nik_key(pending_entry["nik"])
        ):
            return False, f"Chat ID pending ini sudah terhubung ke {existing_chat.get('full_name', '-') or '-'}."

        if not postgres_store.update_technician_contact_by_nik(
            pending_entry["nik"],
            pending_entry.get("username", ""),
            pending_entry.get("chat_id", ""),
        ):
            return False, "Kontak teknisi belum berhasil diupdate di PostgreSQL ArenHost."
        postgres_store.resolve_pending_account_approval(
            pending_entry.get("key") or pending_entry["nik"],
            "APPROVED",
            actor_full_name=WEB_APPROVAL_ACTOR,
        )
        matched_name = str(technician.get("full_name") or "").strip() or pending_entry["nik"]
        if bot.DATA_CONTACT_SYNC_ENABLED:
            try:
                bot.update_data_telegram_contact_for_teknisi(
                    matched_name,
                    pending_entry.get("username", ""),
                    pending_entry.get("chat_id", ""),
                )
            except Exception:
                app.logger.warning("Approval web DB sukses, sync DATA Sheet gagal", exc_info=True)
    else:
        headers = bot.data_sheet_call("row_values", 1)
        all_rows = bot.data_sheet_call("get_all_values")
        target_row_index = bot.find_data_row_index_by_nik(pending_entry["nik"], headers, all_rows)
        if target_row_index is None:
            return False, f"NIK {pending_entry['nik']} tidak ditemukan di master teknisi."

        existing_chat_row = bot.find_data_row_index_by_chat_id(pending_entry.get("chat_id", ""), headers, all_rows)
        if existing_chat_row is not None and existing_chat_row != target_row_index:
            return False, "Chat ID pending ini sudah terhubung ke teknisi lain."

        bot.update_data_contact_row(
            target_row_index,
            headers,
            pending_entry.get("username", ""),
            pending_entry.get("chat_id", ""),
        )
        matched_name = bot.find_teknisi_by_nik(pending_entry["nik"]) or pending_entry["nik"]

    log_web_action("/approveakun", detail=f"{pending_entry['nik']} | {pending_entry.get('chat_id', '')}")
    run_telegram_task(lambda telegram_bot: notify_pending_account_approved_web(telegram_bot, pending_entry, matched_name))
    return True, f"Akun NIK {pending_entry['nik']} berhasil di-approve."


def reject_pending_account_web_action(identifier: str) -> tuple[bool, str]:
    pending_entry = bot.find_pending_approval_entry(identifier)
    if pending_entry is None:
        return False, "Request akun pending tidak ditemukan."

    reason = WEB_APPROVAL_REJECT_REASON
    if bot.db_write_available() and postgres_store is not None:
        postgres_store.resolve_pending_account_approval(
            pending_entry.get("key") or pending_entry["nik"],
            "REJECTED",
            reason=reason,
            actor_full_name=WEB_APPROVAL_ACTOR,
        )
    log_web_action("/rejectakun", detail=f"{pending_entry['nik']} | {reason}")
    run_telegram_task(lambda telegram_bot: notify_pending_account_rejected_web(telegram_bot, pending_entry, reason))
    return True, f"Pengajuan akun NIK {pending_entry['nik']} berhasil ditolak."


def approve_ops_web_action(request_id: str) -> tuple[bool, str]:
    normalized_request_id = request_id.strip().upper()
    entry = bot.get_sbb_request_entry(normalized_request_id)
    if entry is None:
        return False, "Request OPS tidak ditemukan."
    if str(entry.get("status", "")).upper() not in {"", "PENDING"}:
        return False, f"Request {normalized_request_id} tidak bisa di-approve karena status saat ini {entry.get('status', '-')}."

    nominal_approved = bot.parse_positive_integer(str(entry.get("nominal", ""))) or 0
    approved_by = WEB_APPROVAL_ACTOR
    now_text = datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S")
    bot.update_sbb_row_fields(
        normalized_request_id,
        {
            "status": "APPROVED",
            "nominal approved": str(nominal_approved),
            "approved by": approved_by,
            "approved at": now_text,
            "catatan owner": "Approved via web panel.",
        },
    )
    updated_entry = bot.get_sbb_request_entry(normalized_request_id) or entry
    log_web_action("/approveops", detail=f"{normalized_request_id} | {bot.format_rupiah(nominal_approved)}")

    async def notify_ops(telegram_bot: TelegramBot) -> None:
        await bot.send_ops_notifications_to_participants(
            telegram_bot,
            "✅ REQUEST OPS DI-APPROVE",
            updated_entry,
            extra_lines=[
                f"💰 Nominal approved: {bot.escape(bot.format_rupiah(nominal_approved))}",
                f"✅ Approval by: {bot.escape(bot.format_display_value(approved_by, 'Belum tercatat'))}",
                "Dana operasional sudah di-approve.",
                "Setelah selesai, silakan kirim /opsselesai untuk input ODO sesudah dan nota.",
            ],
            include_reply_markup=bot.build_sbb_requester_inline_keyboard(normalized_request_id),
        )
        await bot.send_ops_notifications_to_targets(
            telegram_bot,
            "✅ REQUEST OPS DI-APPROVE",
            updated_entry,
            extra_lines=[
                f"💰 Nominal approved: {bot.escape(bot.format_rupiah(nominal_approved))}",
                f"✅ Approval by: {bot.escape(bot.format_display_value(approved_by, 'Belum tercatat'))}",
                "📢 Status: APPROVED",
            ],
            include_odo_before_evident=True,
            include_bukti_tf_for_full_targets=False,
        )

    run_telegram_task(notify_ops)
    return True, f"Request OPS {normalized_request_id} berhasil di-approve."


def reject_ops_web_action(request_id: str) -> tuple[bool, str]:
    normalized_request_id = request_id.strip().upper()
    entry = bot.get_sbb_request_entry(normalized_request_id)
    if entry is None:
        return False, "Request OPS tidak ditemukan."
    if str(entry.get("status", "")).upper() not in {"", "PENDING"}:
        return False, f"Request {normalized_request_id} tidak bisa di-reject karena status saat ini {entry.get('status', '-')}."

    reason = WEB_APPROVAL_REJECT_REASON
    approved_by = WEB_APPROVAL_ACTOR
    now_text = datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S")
    bot.update_sbb_row_fields(
        normalized_request_id,
        {
            "status": "REJECTED",
            "catatan owner": reason,
            "approved by": approved_by,
            "approved at": now_text,
        },
    )
    updated_entry = bot.get_sbb_request_entry(normalized_request_id) or entry
    log_web_action("/rejectops", detail=f"{normalized_request_id} | {reason}")

    async def notify_ops(telegram_bot: TelegramBot) -> None:
        await bot.send_ops_notifications_to_participants(
            telegram_bot,
            "❌ REQUEST OPS DITOLAK",
            updated_entry,
            extra_lines=[
                f"📋 Alasan: {bot.escape(reason)}",
                "📢 Status: REJECTED",
            ],
        )
        await bot.send_ops_notifications_to_targets(
            telegram_bot,
            "❌ REQUEST OPS DITOLAK",
            updated_entry,
            extra_lines=[
                f"📋 Alasan: {bot.escape(reason)}",
                "📢 Status: REJECTED",
            ],
            include_odo_before_evident=True,
        )

    run_telegram_task(notify_ops)
    return True, f"Request OPS {normalized_request_id} berhasil ditolak."


def build_ops_capture_page_data(request_id: str, kind: str) -> tuple[dict[str, Any] | None, dict[str, Any], str]:
    normalized_request_id = request_id.strip().upper()
    entry = bot.get_sbb_request_entry(normalized_request_id)
    capture_kind = get_ops_capture_kind(kind)
    capture_config = OPS_CAPTURE_KIND_CONFIG[capture_kind]

    if entry is None:
        return None, capture_config, "Request OPS tidak ditemukan."

    current_status = str(entry.get("status", "")).strip().upper()
    if current_status not in capture_config["allowed_statuses"]:
        allowed_label = ", ".join(sorted(status or "PENDING" for status in capture_config["allowed_statuses"]))
        return None, capture_config, (
            f"Capture {capture_config['label']} hanya tersedia untuk status: {allowed_label}. "
            f"Status request saat ini: {current_status or 'PENDING'}."
        )

    return entry, capture_config, ""


def upload_ops_capture_web_action(request_id: str, kind: str) -> tuple[bool, str, dict[str, Any] | None]:
    entry, capture_config, error_message = build_ops_capture_page_data(request_id, kind)
    if entry is None:
        return False, error_message, None

    upload_file = request.files.get("capture_file")
    if upload_file is None or not str(getattr(upload_file, "filename", "") or "").strip():
        return False, "File capture belum diterima.", None

    try:
        latitude = float(str(request.form.get("latitude", "")).strip())
        longitude = float(str(request.form.get("longitude", "")).strip())
    except ValueError:
        return False, "Lokasi browser wajib tersedia sebelum upload.", None

    accuracy_raw = str(request.form.get("accuracy", "")).strip()
    try:
        accuracy = float(accuracy_raw) if accuracy_raw else None
    except ValueError:
        accuracy = None

    typed_odo: int | None = None
    if capture_config["requires_odo_input"]:
        typed_odo = bot.parse_positive_integer(str(request.form.get("typed_odo", "")).strip())
        if typed_odo is None:
            return False, "ODO sesudah wajib diisi dengan angka yang valid.", None

    filename, file_path = save_ops_capture_upload(str(entry.get("request id", "")).strip(), kind, upload_file)

    updates: dict[str, str] = {
        capture_config["field_name"]: file_path,
    }
    extra_response: dict[str, Any] = {
        "filename": filename,
        "file_path": file_path,
    }

    if capture_config["analysis_field_name"]:
        request_date_text = str(entry.get("tanggal", "")).strip()
        if not request_date_text:
            timestamp_text = str(entry.get("timestamp", "")).strip()
            parsed_timestamp = bot.parse_sheet_timestamp(timestamp_text)
            if parsed_timestamp:
                request_date_text = parsed_timestamp.strftime("%d/%m/%Y")
        if not request_date_text:
            request_date_text = datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y")

        analysis_text = bot.analyze_ops_evidence(
            file_path=file_path,
            image_kind=capture_config["ai_kind"],
            request_date_text=request_date_text,
            typed_odo=typed_odo,
            is_document=True,
            vehicle_type=str(entry.get("jenis", "")).strip(),
            detail_nominal=str(entry.get("detail nominal", "")).strip(),
            odo_before_reference=bot.parse_positive_integer(str(entry.get("odo sebelum", "")).strip()),
        )
        analysis_text = append_browser_location_to_analysis(analysis_text, latitude, longitude, accuracy)
        updates[capture_config["analysis_field_name"]] = analysis_text
        extra_response["analysis"] = analysis_text

    if kind == "odo_sesudah" and typed_odo is not None:
        updates["odo sesudah"] = str(typed_odo)

    bot.update_sbb_row_fields(str(entry.get("request id", "")).strip(), updates)
    log_web_action(
        "/ops-web-capture",
        detail=(
            f"{str(entry.get('request id', '')).strip()} | {kind} | "
            f"{latitude:.6f},{longitude:.6f}"
        ),
    )

    success_message = (
        f"{capture_config['label']} berhasil diupload. "
        f"Lokasi browser terekam di {latitude:.6f}, {longitude:.6f}."
    )
    return True, success_message, extra_response


@app.route("/")
def dashboard() -> str:
    selected_date = parse_selected_date(request.args.get("date"))
    page = build_page_context(selected_date)
    data_warnings: list[str] = []
    briefing_fallback = {
        "data_available": False,
        "groups": [],
        "details": [],
        "areas": [
            {"service_area": "SA PALANGKARAYA", "has_data": False, "source_label": "BELUM TERSEDIA", "scheduled": None, "submitted": None, "missing": None, "briefing_valid": None},
            {"service_area": "SA MUARA TEWEH", "has_data": False, "source_label": "INPUT MANUAL", "scheduled": None, "submitted": None, "missing": None, "briefing_valid": None},
        ],
        "service_areas": ["SA PALANGKARAYA", "SA MUARA TEWEH"],
        "stos": [],
        "totals": {},
        "personnel_hierarchy": {"rows": [], "unique_total": 0, "placement_total": 0},
        "tactical_snapshot_date": None,
    }
    if web_db_read_enabled():
        briefing_overview = safe_web_data(
            "Rekap briefing",
            lambda: build_briefing_real_job_overview(page["target_date"]),
            briefing_fallback,
            data_warnings,
        )
    else:
        briefing_overview = briefing_fallback
        data_warnings.append("Rekap Valid DB TACC belum tersedia karena pembacaan PostgreSQL nonaktif")
    if web_db_read_enabled():
        try:
            stats = build_web_absen_stats(page["target_date"])
            top_late = build_web_late_ranking(page["target_date"])[:10]
            trend = build_attendance_trend(page["target_date"], 14)
            heatmap = build_attendance_heatmap(page["target_date"], 35)
        except Exception as exc:
            app.logger.warning("Data PostgreSQL ArenHost dashboard belum tersedia: %s", exc, exc_info=True)
            data_warnings.append(f"Data PostgreSQL ArenHost dashboard belum tersedia: {exc}")
            stats = build_empty_absen_stats(page["target_date"])
            top_late = []
            trend = []
            heatmap = []
    else:
        stats = safe_web_data(
            "Data absensi dashboard",
            lambda: bot.build_absen_stats(page["target_date"]),
            build_empty_absen_stats(page["target_date"]),
            data_warnings,
        )
        if data_warnings:
            top_late = []
            trend = []
            heatmap = []
        else:
            top_late = safe_web_data(
                "Ranking telat",
                lambda: build_web_late_ranking(page["target_date"])[:10],
                [],
                data_warnings,
            )
            trend = safe_web_data(
                "Tren kehadiran",
                lambda: build_attendance_trend(page["target_date"], 14),
                [],
                data_warnings,
            )
            heatmap = safe_web_data(
                "Heatmap kehadiran",
                lambda: build_attendance_heatmap(page["target_date"], 35),
                [],
                data_warnings,
            )
    ops_overview = safe_web_data(
        "Ringkasan OPS",
        lambda: build_ops_overview(page["target_date"]),
        build_empty_ops_overview(page["target_date"]),
        data_warnings,
    )
    surat_tugas_overview = safe_web_data(
        "Ringkasan surat tugas",
        lambda: build_surat_tugas_overview(page["target_date"]),
        build_empty_surat_tugas_overview(page["target_date"]),
        data_warnings,
    )
    approval_overview = safe_web_data(
        "Ringkasan approval",
        build_approval_overview,
        build_empty_approval_overview(),
        data_warnings,
    )
    return render_template(
        "dashboard.html",
        **page,
        stats=stats,
        top_late=top_late,
        group_overview=build_group_overview(stats),
        attendance_trend=trend,
        attendance_heatmap=heatmap,
        ops_overview=ops_overview,
        surat_tugas_overview=surat_tugas_overview,
        approval_overview=approval_overview,
        briefing_overview=briefing_overview,
        region_status={row["service_area"]: row for row in briefing_overview.get("areas", [])},
        briefing_absence_reasons=BRIEFING_ABSENCE_REASONS,
        data_warnings=data_warnings,
    )


@app.route("/briefing/reason", methods=["POST"])
def briefing_reason_update():
    technician_id = request.form.get("technician_id", "").strip()
    target_date = parse_selected_date(request.form.get("date"))
    reason = request.form.get("reason", "").strip().upper()
    note = request.form.get("note", "").strip()
    if not technician_id.isdigit() or reason not in BRIEFING_ABSENCE_REASONS:
        flash("Teknisi atau alasan briefing tidak valid.", "error")
        return redirect(url_for("dashboard", date=target_date.strftime("%Y-%m-%d")))
    if reason == "LAINNYA" and not note:
        flash("Catatan wajib diisi untuk alasan Lainnya.", "error")
        return redirect(url_for("dashboard", date=target_date.strftime("%Y-%m-%d")))
    postgres_store.upsert_briefing_attendance(
        {
            "briefing_date": target_date,
            "technician_id": int(technician_id),
            "validation_status": "NOT_SUBMITTED",
            "absence_reason": reason,
            "absence_note": note,
            "source": "WEB",
        }
    )
    flash("Alasan tidak mengikuti briefing berhasil disimpan.", "success")
    return redirect(url_for("dashboard", date=target_date.strftime("%Y-%m-%d")))


@app.route("/teknisi")
def teknisi_list() -> str:
    selected_date = parse_selected_date(request.args.get("date"))
    page = build_page_context(selected_date)
    data_warnings: list[str] = []
    if web_db_read_enabled():
        try:
            rows = build_teknisi_rows(page["target_date"])
        except Exception as exc:
            app.logger.warning("Daftar teknisi PostgreSQL ArenHost belum tersedia: %s", exc, exc_info=True)
            data_warnings.append(f"Daftar teknisi PostgreSQL ArenHost belum tersedia: {exc}")
            rows = []
    else:
        rows = safe_web_data(
            "Daftar teknisi",
            lambda: build_teknisi_rows(page["target_date"]),
            [],
            data_warnings,
        )
    query = request.args.get("q", "").strip().lower()
    status_filter = request.args.get("status", "all").strip().lower()
    real_job_filter = request.args.get(
        "real_job", request.args.get("group", "all")
    ).strip().upper()
    sto_filter = request.args.get("sto", "all").strip().upper()

    filtered = rows
    if query:
        filtered = [
            row
            for row in filtered
            if query in row["nama"].lower()
            or query in row["nik"].lower()
            or query in row["real_job"].lower()
            or query in row["sto"].lower()
            or query in row["username"].lower()
        ]
    if status_filter in {"masuk", "libur", "cuti", "status lainnya", "belum ada status"}:
        filtered = [row for row in filtered if row.get("status_category") == status_filter]
    if real_job_filter != "ALL":
        filtered = [
            row for row in filtered if str(row.get("real_job") or "").upper() == real_job_filter
        ]
    if sto_filter != "ALL":
        filtered = [row for row in filtered if row["sto"].upper() == sto_filter]

    real_jobs = sorted(
        {
            str(row.get("real_job") or "").strip()
            for row in rows
            if str(row.get("real_job") or "").strip() not in {"", "-"}
        }
    )
    stos = sorted({row["sto"] for row in rows if row["sto"]})
    status_summary = {
        "total": len(rows),
        "masuk": sum(1 for row in rows if row.get("status_category") == "masuk"),
        "libur": sum(1 for row in rows if row.get("status_category") == "libur"),
        "cuti": sum(1 for row in rows if row.get("status_category") == "cuti"),
        "lainnya": sum(1 for row in rows if row.get("status_category") == "status lainnya"),
        "belum": sum(1 for row in rows if row.get("status_category") == "belum ada status"),
        "nik_invalid": sum(1 for row in rows if not row.get("nik_valid")),
    }
    tactical_sync_values = [row.get("tactical_last_sync") for row in rows if row.get("tactical_last_sync")]
    tactical_last_sync = max(tactical_sync_values) if tactical_sync_values else "Belum ada sinkronisasi"
    return render_template(
        "teknisi_list.html",
        **page,
        rows=filtered,
        real_jobs=real_jobs,
        stos=stos,
        query=query,
        status_filter=status_filter,
        real_job_filter=real_job_filter,
        sto_filter=sto_filter,
        total_rows=len(filtered),
        status_summary=status_summary,
        tactical_last_sync=tactical_last_sync,
        data_warnings=data_warnings,
    )


def _master_tactical_comparison() -> tuple[list[dict[str, Any]], dict[str, int], Any, list[str]]:
    technicians = postgres_store.fetch_technicians(active_only=False, include_archived=True)
    attendance_date, attendance_rows = postgres_store.fetch_latest_tactical_status()
    master_date, master_rows = postgres_store.fetch_latest_tactical_master_rows()
    attendance_by_nik = {
        postgres_store.normalize_nik(row.get("nik")): row
        for row in attendance_rows
        if postgres_store.normalize_nik(row.get("nik"))
    }
    master_by_nik = {
        postgres_store.normalize_nik(row.get("nik")): row
        for row in master_rows
        if postgres_store.normalize_nik(row.get("nik"))
    }
    tactical_rows: list[dict[str, Any]] = []
    for clean_nik in sorted(set(attendance_by_nik) | set(master_by_nik)):
        attendance = attendance_by_nik.get(clean_nik, {})
        master = master_by_nik.get(clean_nik, {})
        attendance_raw = attendance.get("raw") if isinstance(attendance.get("raw"), dict) else {}
        master_raw = master.get("raw") if isinstance(master.get("raw"), dict) else {}
        tactical_rows.append(
            {
                **attendance,
                **{key: value for key, value in master.items() if value not in (None, "")},
                "nik": clean_nik,
                "full_name": master.get("full_name") or attendance.get("full_name") or "",
                # Operational STO stays sourced from the editable DB master.
                # Tactical STO remains available only as a TACC reference column.
                "sto": master.get("sto_bd") or "",
                "craft": master.get("craft") or attendance.get("craft") or "",
                "service_area": master.get("service_area") or attendance.get("service_area") or "",
                "unit": master.get("unit") or attendance.get("unit") or "",
                "raw": {**attendance_raw, **master_raw},
            }
        )
    tactical_date = master_date or attendance_date
    tactical_by_nik = {
        postgres_store.normalize_nik(row.get("nik")): row
        for row in tactical_rows
        if postgres_store.normalize_nik(row.get("nik"))
    }
    tacc_columns: list[str] = []
    for tactical_row in tactical_rows:
        raw = tactical_row.get("raw") if isinstance(tactical_row.get("raw"), dict) else {}
        for key in raw:
            label = str(key or "").strip()
            if label and label not in tacc_columns:
                tacc_columns.append(label)
    master_niks: set[str] = set()
    rows: list[dict[str, Any]] = []

    def normalized(value: Any) -> str:
        return " ".join(str(value or "").upper().split())

    comparison_fields = (
        ("nama", "full_name", "full_name"),
        ("service_area", "service_area", "service_area"),
        ("job_id_real", "job_id_real", "craft"),
    )
    for technician in technicians:
        clean_nik = postgres_store.normalize_nik(technician.get("nik"))
        if clean_nik:
            master_niks.add(clean_nik)
        tactical = tactical_by_nik.get(clean_nik) if clean_nik else None
        display_profile = dict(technician)
        tactical_values, _ = build_tactical_readonly_profile(tactical or {})
        display_profile.update(tactical_values)
        differences: list[str] = []
        if tactical:
            for label, master_key, tactical_key in comparison_fields:
                master_value = normalized(technician.get(master_key))
                tactical_value = normalized(tactical.get(tactical_key))
                if (master_value or tactical_value) and master_value != tactical_value:
                    differences.append(label)
        status = "COCOK"
        if not clean_nik:
            status = "NIK KOSONG"
        elif not tactical:
            status = "MASTER SAJA"
        elif differences:
            status = "BERBEDA"
        rows.append(
            {
                "id": technician.get("id"),
                "nik": str(technician.get("nik") or ""),
                "nama": str(technician.get("full_name") or ""),
                "active": bool(technician.get("active")),
                "archived": bool(technician.get("archived_at")),
                "archived_at": technician.get("archived_at"),
                "archived_by": str(technician.get("archived_by") or ""),
                "archive_reason": str(technician.get("archive_reason") or ""),
                "service_area_db": str(technician.get("service_area") or ""),
                "sto_db": str(technician.get("sto") or ""),
                "job_tactical_db": str(technician.get("job_id_real") or ""),
                "unit_db": str(display_profile.get("unit") or ""),
                "craft_db": str(technician.get("craft") or ""),
                "vehicle_plate": str(technician.get("vehicle_plate") or ""),
                "source": str(technician.get("source_key") or technician.get("source_row") or "DATABASE"),
                "tactical": tactical or {},
                "tacc_values": (
                    tactical.get("raw")
                    if tactical and isinstance(tactical.get("raw"), dict)
                    else {}
                ),
                "status": status,
                "differences": differences,
            }
        )

    for tactical in tactical_rows:
        clean_nik = postgres_store.normalize_nik(tactical.get("nik"))
        if clean_nik and clean_nik in master_niks:
            continue
        rows.append(
            {
                "id": None,
                "nik": str(tactical.get("nik") or ""),
                "nama": str(tactical.get("full_name") or ""),
                "active": False,
                "archived": False,
                "archived_at": None,
                "archived_by": "",
                "archive_reason": "",
                "service_area_db": "",
                "sto_db": "",
                "job_tactical_db": "",
                "unit_db": "",
                "craft_db": "",
                "vehicle_plate": "",
                "source": "TACTICAL",
                "tactical": tactical,
                "tacc_values": (
                    tactical.get("raw") if isinstance(tactical.get("raw"), dict) else {}
                ),
                "status": "TACTICAL SAJA",
                "differences": [],
            }
        )
    status_order = {"BERBEDA": 0, "NIK KOSONG": 1, "MASTER SAJA": 2, "TACTICAL SAJA": 3, "COCOK": 4}
    rows.sort(key=lambda item: (status_order.get(item["status"], 9), item["nama"]))
    summary = {
        "master": len(technicians),
        "master_active": sum(1 for item in technicians if item.get("active") and not item.get("archived_at")),
        "master_unarchived": sum(1 for item in technicians if not item.get("archived_at")),
        "archived": sum(1 for item in technicians if item.get("archived_at")),
        "tactical": len(tactical_rows),
        "nik_cocok": sum(1 for item in rows if item["status"] in {"COCOK", "BERBEDA"}),
        "cocok": sum(1 for item in rows if item["status"] == "COCOK"),
        "berbeda": sum(1 for item in rows if item["status"] == "BERBEDA"),
        "master_saja": sum(1 for item in rows if item["status"] == "MASTER SAJA"),
        "tactical_saja": sum(1 for item in rows if item["status"] == "TACTICAL SAJA"),
        "nik_kosong": sum(1 for item in rows if item["status"] == "NIK KOSONG"),
    }
    return rows, summary, tactical_date, tacc_columns


@app.route("/master-teknisi")
def master_teknisi_page() -> str:
    if not web_db_read_enabled():
        abort(503)
    rows, summary, tactical_date, tacc_columns = _master_tactical_comparison()
    query = request.args.get("q", "").strip().lower()
    status_filter = request.args.get("status", "all").strip().upper()
    visibility = request.args.get("visibility", "active").strip().lower()
    if visibility not in {"active", "review", "archived", "all"}:
        visibility = "active"
    if visibility == "active":
        rows = [row for row in rows if (not row["id"] or row["active"]) and not row["archived"]]
    elif visibility == "review":
        rows = [
            row for row in rows
            if not row["archived"] and row["status"] in {"BERBEDA", "NIK KOSONG", "MASTER SAJA", "TACTICAL SAJA"}
        ]
    elif visibility == "archived":
        rows = [row for row in rows if row["archived"]]
    if query:
        rows = [
            row for row in rows
            if query in row["nama"].lower()
            or query in row["nik"].lower()
            or query in row["service_area_db"].lower()
            or query in row["sto_db"].lower()
            or query in str(row["tactical"].get("service_area") or "").lower()
            or query in str(row["tactical"].get("sto") or "").lower()
        ]
    if status_filter == "MASTER DATABASE":
        rows = [row for row in rows if row["id"]]
    elif status_filter == "TACTICAL TERBARU":
        rows = [row for row in rows if row["tactical"]]
    elif status_filter == "NIK COCOK":
        rows = [row for row in rows if row["status"] in {"COCOK", "BERBEDA"}]
    elif status_filter == "PERLU VALIDASI":
        rows = [row for row in rows if row["status"] in {"BERBEDA", "NIK KOSONG"}]
    elif status_filter != "ALL":
        rows = [row for row in rows if row["status"] == status_filter]
    from control_center_contracts import paginate
    rows, pagination = paginate(rows, request.args.get("page"), request.args.get("per_page"))
    full_columns = request.args.get("columns") == "all"
    if not full_columns:
        tacc_columns = []
    if visibility == "archived":
        for row in rows:
            row["dependency_counts"] = postgres_store.fetch_technician_dependency_counts(row["id"])
            row["dependency_total"] = sum(row["dependency_counts"].values())
    return render_template(
        "master_teknisi.html",
        **build_page_context(parse_selected_date(request.args.get("date"))),
        rows=rows,
        summary=summary,
        tactical_date=tactical_date,
        tacc_columns=tacc_columns,
        query=query,
        status_filter=status_filter,
        visibility=visibility,
        owner_delete_allowed=_owner_delete_allowed(),
        pagination=pagination,
        full_columns=full_columns,
    )


@app.route("/master-teknisi/new", methods=["POST"])
def master_teknisi_create():
    if not web_db_read_enabled():
        abort(503)
    payload = {
        "nik": request.form.get("nik", ""),
        "full_name": request.form.get("full_name", ""),
        "service_area": request.form.get("service_area", ""),
        "sto": request.form.get("sto", ""),
        "job_tactical": request.form.get("craft", "") or request.form.get("job_tactical", ""),
        "unit": request.form.get("unit", ""),
        "craft": request.form.get("craft", ""),
        "active": True,
        "source": "WEB_MASTER",
    }
    try:
        technician_id = postgres_store.upsert_technician(payload)
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("master_teknisi_page"))
    flash("Master teknisi berhasil ditambahkan.", "success")
    if technician_id:
        return redirect(url_for("teknisi_edit", technician_id=technician_id))
    return redirect(url_for("master_teknisi_page"))


def _master_cleanup_redirect():
    target = request.form.get("return_to", "")
    return redirect(target if is_safe_login_target(target) else url_for("master_teknisi_page"))


@app.route("/master-teknisi/archive", methods=["POST"])
def master_teknisi_archive():
    if not web_db_read_enabled():
        abort(503)
    raw_ids = request.form.getlist("technician_id")
    technician_ids = sorted({int(value) for value in raw_ids if str(value).isdigit()})
    if not technician_ids:
        flash("Pilih minimal satu data Master DB yang akan diarsipkan.", "error")
        return _master_cleanup_redirect()
    reason = request.form.get("reason", "")
    actor = str(session.get("web_username") or "WEB")
    archived = 0
    try:
        for technician_id in technician_ids:
            if postgres_store.archive_technician(technician_id, reason=reason, changed_by=actor):
                archived += 1
    except ValueError as exc:
        flash(str(exc), "error")
        return _master_cleanup_redirect()
    flash(f"{archived} data teknisi diarsipkan dan disembunyikan dari tampilan aktif.", "success")
    return _master_cleanup_redirect()


@app.route("/master-teknisi/<int:technician_id>/restore", methods=["POST"])
def master_teknisi_restore(technician_id: int):
    if not web_db_read_enabled():
        abort(503)
    restored = postgres_store.restore_archived_technician(
        technician_id,
        changed_by=str(session.get("web_username") or "WEB"),
    )
    flash("Data teknisi dipulihkan dari arsip." if restored else "Data teknisi tidak ditemukan.", "success" if restored else "error")
    return _master_cleanup_redirect()


def _owner_delete_allowed() -> bool:
    return bool(
        WEB_AUTH_ENABLED
        and WEB_LOGIN_USERNAME
        and session.get("web_authenticated") is True
        and secrets.compare_digest(str(session.get("web_username") or ""), WEB_LOGIN_USERNAME)
    )


@app.route("/master-teknisi/<int:technician_id>/delete", methods=["POST"])
def master_teknisi_delete(technician_id: int):
    if not _owner_delete_allowed():
        abort(403)
    try:
        result = postgres_store.permanently_delete_technician(
            technician_id,
            confirmation=request.form.get("confirmation", ""),
            reason=request.form.get("reason", ""),
            changed_by=str(session.get("web_username") or "OWNER"),
        )
    except ValueError as exc:
        flash(str(exc), "error")
        return _master_cleanup_redirect()
    technician = result["technician"]
    flash(f"Data {technician.get('full_name') or technician_id} dihapus permanen.", "success")
    return redirect(url_for("master_teknisi_page", visibility="archived"))


@app.route("/teknisi/<path:nama>")
def teknisi_detail(nama: str):
    technician = postgres_store.get_technician_by_name(nama) if web_db_read_enabled() else None
    if technician and technician.get("id"):
        return redirect(
            url_for(
                "teknisi_detail_by_id",
                technician_id=technician["id"],
                date=request.args.get("date", ""),
            )
        )
    abort(404)


@app.route("/teknisi/id/<int:technician_id>")
def teknisi_detail_by_id(technician_id: int) -> str:
    selected_date = parse_selected_date(request.args.get("date"))
    page = build_page_context(selected_date)
    data_warnings: list[str] = []
    if not web_db_read_enabled():
        abort(503)
    profile_360 = postgres_store.fetch_technician_360(technician_id, page["target_date"])
    if not profile_360:
        abort(404)
    technician = profile_360["technician"]
    nama = str(technician.get("full_name") or "")
    profile = build_db_technician_profiles([technician]).get(nama, {})
    attendance_rows = postgres_store.fetch_recent_attendance_for_technician(
        technician_id,
        str(technician.get("nik") or ""),
        7,
    )
    latest = db_attendance_to_web_entry(attendance_rows[0]) if attendance_rows else {}
    recent_entries = [db_attendance_to_web_entry(row) for row in attendance_rows]
    stats = build_web_absen_stats(page["target_date"])
    tactical_today = profile_360.get("tactical_today") or {}
    clean_nik = postgres_store.normalize_nik(technician.get("nik"))
    current_status = (
        "SUDAH ABSEN"
        if tactical_today.get("is_present")
        or any(
            postgres_store.normalize_nik(row.get("nik")) == clean_nik
            for row in postgres_store.fetch_attendance_for_date(page["target_date"])
        )
        else "BELUM ABSEN"
    )
    return render_template(
        "teknisi_detail.html",
        **page,
        nama=nama,
        profile=profile,
        latest=latest,
        recent_entries=recent_entries,
        current_status=current_status,
        profile_360=profile_360,
        technician_id=technician_id,
        data_warnings=data_warnings,
    )


@app.route("/teknisi/id/<int:technician_id>/edit", methods=["GET", "POST"])
def teknisi_edit(technician_id: int):
    if not web_db_read_enabled():
        abort(503)
    technician = postgres_store.get_technician_by_id(technician_id)
    if not technician:
        abort(404)
    latest_tactical_date, latest_tactical_rows = postgres_store.fetch_latest_tactical_status()
    latest_master_date, latest_master_rows = postgres_store.fetch_latest_tactical_master_rows()
    clean_technician_nik = postgres_store.normalize_nik(technician.get("nik"))
    tactical_latest = next(
        (
            row
            for row in latest_tactical_rows
            if clean_technician_nik
            and postgres_store.normalize_nik(row.get("nik")) == clean_technician_nik
        ),
        {},
    )
    tactical_master = next(
        (
            row
            for row in latest_master_rows
            if clean_technician_nik
            and postgres_store.normalize_nik(row.get("nik")) == clean_technician_nik
        ),
        {},
    )
    if tactical_master:
        attendance_raw = (
            tactical_latest.get("raw")
            if isinstance(tactical_latest.get("raw"), dict)
            else {}
        )
        master_raw = (
            tactical_master.get("raw")
            if isinstance(tactical_master.get("raw"), dict)
            else {}
        )
        tactical_latest = {
            **tactical_latest,
            **tactical_master,
            "sto": tactical_master.get("sto_bd") or "",
            "raw": {**attendance_raw, **master_raw},
        }
        latest_tactical_date = latest_master_date or latest_tactical_date
    tactical_raw = (
        tactical_latest.get("raw")
        if isinstance(tactical_latest.get("raw"), dict)
        else {}
    )
    tactical_field_values, tactical_readonly_fields = build_tactical_readonly_profile(tactical_latest)
    display_technician = dict(technician)
    display_technician.update(tactical_field_values)
    if request.method == "POST":
        payload = {
            "nik": request.form.get("nik", ""),
            "full_name": request.form.get("full_name", ""),
            "telegram_username": request.form.get("telegram_username", ""),
            "telegram_chat_id": request.form.get("telegram_chat_id", ""),
            "job_id_real": request.form.get("job_id_real", ""),
            "job_tactical": request.form.get("job_tactical", ""),
            "stream": request.form.get("stream", ""),
            "sto": request.form.get("sto", ""),
            "service_area": request.form.get("service_area", ""),
            "sub_area": request.form.get("sub_area", ""),
            "sektor": request.form.get("sektor", ""),
            "mitra": request.form.get("mitra", ""),
            "unit": request.form.get("unit", ""),
            "craft": request.form.get("craft", ""),
            "vehicle_plate": request.form.get("vehicle_plate", ""),
            "notes": request.form.get("notes", ""),
            "active": request.form.get("active") == "on",
        }
        for protected_field in tactical_readonly_fields:
            payload.pop(protected_field, None)
        postgres_store.update_technician_profile(
            technician_id,
            payload,
            changed_by=str(session.get("web_username") or ""),
        )
        asset_payload = {
            key.removeprefix("asset__"): value
            for key, value in request.form.items()
            if key.startswith("asset__")
        }
        if asset_payload:
            postgres_store.replace_technician_assets(technician_id, asset_payload, source="WEB")
        flash("Data Master DB berhasil diperbarui. Field Tactical tetap mengikuti snapshot terbaru.", "success")
        return redirect(url_for("teknisi_detail_by_id", technician_id=technician_id))
    merge_candidates = postgres_store.fetch_technician_identity_merge_candidates(technician_id)
    selected_legacy_id = request.args.get("legacy_id", "").strip()
    merge_preview = None
    if selected_legacy_id.isdigit():
        try:
            merge_preview = postgres_store.preview_technician_identity_merge(technician_id, int(selected_legacy_id))
        except ValueError as exc:
            flash(str(exc), "error")
    return render_template(
        "teknisi_edit.html",
        **build_page_context(parse_selected_date(request.args.get("date"))),
        technician=display_technician,
        tactical_readonly_fields=tactical_readonly_fields,
        tactical_field_values=tactical_field_values,
        assets=postgres_store.fetch_technician_assets(technician_id),
        tactical_latest=tactical_latest,
        tactical_raw=tactical_raw,
        latest_tactical_date=latest_tactical_date,
        merge_candidates=merge_candidates,
        merge_preview=merge_preview,
    )


@app.route("/teknisi/id/<int:technician_id>/merge-legacy", methods=["POST"])
def teknisi_merge_legacy(technician_id: int):
    legacy_id = request.form.get("legacy_technician_id", "").strip()
    if not legacy_id.isdigit():
        flash("Pilih NIK lama yang akan ditautkan.", "error")
        return redirect(url_for("teknisi_edit", technician_id=technician_id))
    try:
        result = postgres_store.merge_technician_identity(
            technician_id,
            int(legacy_id),
            changed_by=str(session.get("web_username") or ""),
        )
    except (ValueError, RuntimeError) as exc:
        flash(str(exc), "error")
        return redirect(url_for("teknisi_edit", technician_id=technician_id, legacy_id=legacy_id))
    flash(
        f"NIK lama {result.get('legacy_nik') or '-'} berhasil ditautkan. "
        f"{len(result.get('copied_fields') or [])} profil, {len(result.get('copied_assets') or [])} alker terstruktur, dan "
        f"{len(result.get('copied_data_fields') or [])} field DATA yang kosong dilengkapi; "
        f"{len(result.get('conflicts_preserved') or [])} konflik mempertahankan data NIK aktif.",
        "success",
    )
    return redirect(url_for("teknisi_detail_by_id", technician_id=technician_id))


@app.route("/ops")
def ops_page() -> str:
    selected_date = parse_selected_date(request.args.get("date"))
    page = build_page_context(selected_date)
    data_warnings: list[str] = []
    ops_overview = safe_web_data(
        "Ringkasan OPS",
        lambda: build_ops_overview(page["target_date"]),
        build_empty_ops_overview(page["target_date"]),
        data_warnings,
    )
    approval_overview = safe_web_data(
        "Ringkasan approval",
        build_approval_overview,
        build_empty_approval_overview(),
        data_warnings,
    )
    return render_template(
        "ops.html",
        **page,
        ops_overview=ops_overview,
        approval_overview=approval_overview,
        data_warnings=data_warnings,
    )


@app.route("/ops/<path:request_id>")
def ops_detail_page(request_id: str) -> str:
    page = build_page_context(parse_selected_date(request.args.get("date")))
    data_warnings: list[str] = []
    detail = safe_web_data(
        "Detail OPS",
        lambda: build_ops_detail_overview(request_id),
        None,
        data_warnings,
    )
    if detail is None:
        abort(404)
    return render_template(
        "ops_detail.html",
        **page,
        ops_detail=detail,
        data_warnings=data_warnings,
    )


@app.route("/ops/capture/<path:request_id>")
def ops_capture_page(request_id: str) -> str:
    selected_date = parse_selected_date(request.args.get("date"))
    page = build_page_context(selected_date)
    capture_kind = get_ops_capture_kind(request.args.get("kind"))
    entry, capture_config, error_message = build_ops_capture_page_data(request_id, capture_kind)
    if entry is None:
        flash(error_message, "error")
        return redirect(url_for("ops_page", date=page["selected_date_value"]))

    current_file_path = str(entry.get(capture_config["field_name"], "")).strip()
    current_analysis = (
        str(entry.get(capture_config["analysis_field_name"], "")).strip()
        if capture_config["analysis_field_name"]
        else ""
    )
    capture_tabs = [
        {
            "kind": key,
            "label": config["button_label"],
            "enabled": str(entry.get("status", "")).strip().upper() in config["allowed_statuses"],
        }
        for key, config in OPS_CAPTURE_KIND_CONFIG.items()
    ]
    return render_template(
        "ops_capture.html",
        **page,
        ops_entry=build_ops_capture_entry_summary(entry),
        capture_kind=capture_kind,
        capture_config=capture_config,
        capture_tabs=capture_tabs,
        current_file_name=bot.get_attachment_display_name(current_file_path) if current_file_path else "",
        current_analysis=current_analysis,
    )


@app.route("/ops/capture/<path:request_id>/upload", methods=["POST"])
def ops_capture_upload(request_id: str):
    capture_kind = get_ops_capture_kind(request.form.get("kind"))
    success, message, payload = upload_ops_capture_web_action(request_id, capture_kind)
    response_payload = {
        "ok": success,
        "message": message,
        "kind": capture_kind,
        "request_id": request_id.strip().upper(),
    }
    if payload:
        response_payload.update(payload)
    return jsonify(response_payload), (200 if success else 400)


@app.route("/approval")
def approval_page() -> str:
    page = build_page_context(parse_selected_date(request.args.get("date")))
    data_warnings: list[str] = []
    approval_overview = safe_web_data(
        "Ringkasan approval",
        build_approval_overview,
        build_empty_approval_overview(),
        data_warnings,
    )
    return render_template(
        "approval.html",
        **page,
        approval_overview=approval_overview,
        data_warnings=data_warnings,
    )


@app.route("/approval/account/<path:identifier>/approve", methods=["POST"])
def approval_account_approve(identifier: str):
    success, message = approve_pending_account_web_action(identifier)
    flash(message, "success" if success else "error")
    return redirect(url_for("approval_page"))


@app.route("/approval/account/<path:identifier>/reject", methods=["POST"])
def approval_account_reject(identifier: str):
    success, message = reject_pending_account_web_action(identifier)
    flash(message, "warn" if success else "error")
    return redirect(url_for("approval_page"))


@app.route("/approval/ops/<path:request_id>/approve", methods=["POST"])
def approval_ops_approve(request_id: str):
    success, message = approve_ops_web_action(request_id)
    flash(message, "success" if success else "error")
    return redirect(url_for("approval_page"))


@app.route("/approval/ops/<path:request_id>/reject", methods=["POST"])
def approval_ops_reject(request_id: str):
    success, message = reject_ops_web_action(request_id)
    flash(message, "warn" if success else "error")
    return redirect(url_for("approval_page"))


@app.route("/surattugas")
def surat_tugas_page() -> str:
    selected_date = parse_selected_date(request.args.get("date"))
    page = build_page_context(selected_date)
    data_warnings: list[str] = []
    surat_tugas_overview = safe_web_data(
        "Ringkasan surat tugas",
        lambda: build_surat_tugas_overview(page["target_date"]),
        build_empty_surat_tugas_overview(page["target_date"]),
        data_warnings,
    )
    return render_template(
        "surat_tugas.html",
        **page,
        surat_tugas_overview=surat_tugas_overview,
        data_warnings=data_warnings,
    )


@app.route("/surattugas/<path:request_id>")
def surat_tugas_detail_page(request_id: str) -> str:
    page = build_page_context(parse_selected_date(request.args.get("date")))
    data_warnings: list[str] = []
    detail = safe_web_data(
        "Detail surat tugas",
        lambda: build_surat_tugas_detail_overview(request_id),
        None,
        data_warnings,
    )
    if detail is None:
        abort(404)
    return render_template(
        "surat_tugas_detail.html",
        **page,
        surat_tugas_detail=detail,
        data_warnings=data_warnings,
    )


from schedule_technician_orders import register as register_schedule_orders
register_schedule_orders(app)
from popup_dispatch import register as register_popup_dispatch
register_popup_dispatch(app, postgres_store, lambda: WEB_APPROVAL_ACTOR, log_web_action)
from wo_map import register as register_wo_map
register_wo_map(app, postgres_store, build_page_context, parse_selected_date, WEB_LOGIN_USERNAME)

@app.route("/jadwal-kehadiran")
@app.route("/jadwal")
def jadwal_kehadiran_page() -> str:
    target = parse_selected_month(request.args.get("month")) if request.args.get("month") else (attendance_control.day(request.args.get("date")) or datetime.now(bot.LOCAL_TIMEZONE).date())
    target = attendance_control.day(target).replace(day=1)
    selected_job = request.args.get("real_job", "ALL")
    selected_sa = request.args.get("sa", "ALL")
    selected_sto = request.args.get("sto", "ALL")
    matrix_filters = {"search":request.args.get("search", "").strip()[:100],"schedule_status":request.args.get("schedule_status","ALL"),
        "comparison":request.args.get("comparison","ALL"),"activity":request.args.get("activity","ALL"),
        "compare_day":request.args.get("compare_day", type=int)}
    session.setdefault("schedule_csrf", secrets.token_urlsafe(32))
    warnings = []
    try:
        overview = attendance_control.month_matrix(target, selected_sa, selected_job, selected_sto, **matrix_filters)
    except Exception:
        app.logger.exception("Gagal membaca jadwal terpadu")
        warnings.append("Data jadwal belum dapat dibaca. Angka tidak ditampilkan sebagai nol.")
        overview = None
    return render_template("jadwal_kehadiran.html", **build_page_context(datetime.combine(target, datetime.min.time(), bot.LOCAL_TIMEZONE)), attendance=overview,
        selected_month=target.strftime("%Y-%m"), selected_job=selected_job, selected_sa=selected_sa, selected_sto=selected_sto,
        schedule_csrf=session["schedule_csrf"], data_warnings=warnings, matrix_filters=matrix_filters)


@app.route("/jadwal-kehadiran/edit", methods=["POST"])
def schedule_edit():
    if not secrets.compare_digest(str(session.get("schedule_csrf") or ""), request.form.get("csrf_token", "")) or not session.get("schedule_csrf"):
        abort(403)
    try:
        attendance_control.update_schedule(int(request.form["technician_id"]), request.form["date"], request.form["status"],
            request.form.get("reason", ""), str(session.get("web_username") or "WEB"), request.form.get("replacement_date"),
            expected=request.form.get("old_status"), owner=bot.get_primary_owner_chat_id())
        flash("Jadwal tersimpan. Notifikasi personal teknisi dan owner masuk antrean pengiriman.", "success")
    except (ValueError, KeyError) as exc:
        flash(str(exc), "error")
    except Exception:
        app.logger.exception("Gagal menyimpan jadwal")
        flash("Gagal menyimpan jadwal. Tidak ada perubahan sebagian yang disimpan.", "error")
    return redirect(url_for("jadwal_kehadiran_page", month=request.form.get("month"), sa=request.form.get("sa", "ALL"),
        sto=request.form.get("sto", "ALL"), real_job=request.form.get("real_job", "ALL"),
        **{key:request.form.get(key,"") for key in ("search","schedule_status","comparison","activity","compare_day")}))


@app.route("/kehadiran/bulanan")
def tactical_monthly_attendance_page() -> str:
    selected_month = parse_selected_month(request.args.get("month"))
    page = build_page_context(selected_month)
    data_warnings: list[str] = []
    selected_service_area = request.args.get("service_area", "ALL").strip().upper()
    selected_sto = request.args.get("sto", "ALL").strip().upper()
    selected_real_job = request.args.get("real_job", "ALL").strip().upper()
    fallback = build_empty_tactical_monthly_overview(selected_month)
    fallback.update(
        {
            "selected_service_area": selected_service_area,
            "selected_sto": selected_sto,
            "selected_real_job": selected_real_job,
        }
    )
    monthly_overview = safe_web_data(
        "Rekap bulanan Tactical",
        lambda: build_tactical_monthly_overview(
            selected_month,
            service_area=selected_service_area,
            sto=selected_sto,
            real_job=selected_real_job,
        ),
        fallback,
        data_warnings,
    )
    return render_template(
        "kehadiran_bulanan.html",
        **page,
        monthly_overview=monthly_overview,
        data_warnings=data_warnings,
    )


@app.route("/command-center", methods=["GET", "POST"])
@app.route("/commands", methods=["GET", "POST"])
def command_center_page() -> str:
    selected_date = parse_selected_date(request.values.get("date"))
    page = build_page_context(selected_date)
    actions = build_command_actions()
    action_map = {item["key"]: item for item in actions}
    selected_action = request.values.get("action", "").strip()
    result: dict[str, str] | None = None
    data_warnings: list[str] = []

    if request.method == "POST":
        action = action_map.get(selected_action)
        if action is None:
            result = {
                "status": "ERROR",
                "output": "Aksi tidak dikenal.",
                "finished_at": datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
            }
        elif action.get("danger") and request.form.get("confirm") != "1":
            result = {
                "status": "NEED_CONFIRMATION",
                "output": "Centang konfirmasi sebelum menjalankan aksi yang mengirim pesan atau mengubah data.",
                "finished_at": datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
            }
        else:
            result = run_command_action(selected_action, page["target_date"])
            log_web_action(
                f"/web-{selected_action}",
                status=result["status"],
                detail=result["output"][:220],
            )

    return render_template(
        "command_center.html",
        **page,
        actions=actions,
        selected_action=selected_action,
        result=result,
        action_timeout_seconds=WEB_ACTION_TIMEOUT_SECONDS,
        data_warnings=data_warnings,
    )


@app.route("/logs")
@app.route("/log-monitor")
def log_monitor_page() -> str:
    page = build_page_context(parse_selected_date(request.args.get("date")))
    try:
        limit = int(request.args.get("limit", "25") or "25")
    except ValueError:
        limit = 25
    limit = max(25, min(limit, 100))
    from control_center_contracts import positive_int
    bot_page = positive_int(request.args.get("bot_page"), 1, 10000)
    integration_page = positive_int(request.args.get("integration_page"), 1, 10000)
    command_filter = request.args.get("command", "").strip()
    status_filter = request.args.get("status", "").strip()
    integration_filter = request.args.get("integration", "").strip()
    data_warnings: list[str] = []
    log_overview = safe_web_data(
        "Log monitor",
        lambda: build_log_monitor_overview(
            limit=limit, bot_page=bot_page, integration_page=integration_page,
            command_filter=command_filter,
            status_filter=status_filter,
            integration_filter=integration_filter,
        ),
        build_empty_log_monitor_overview(limit),
        data_warnings,
    )
    log_overview["bot_has_next"] = len(log_overview["bot_logs"]) > limit
    log_overview["integration_has_next"] = len(log_overview["integration_runs"]) > limit
    log_overview["bot_logs"] = log_overview["bot_logs"][:limit]
    log_overview["integration_runs"] = log_overview["integration_runs"][:limit]
    return render_template(
        "logs.html",
        **page,
        log_overview=log_overview,
        data_warnings=data_warnings,
        command_filter=command_filter,
        status_filter=status_filter,
        integration_filter=integration_filter,
        limit=limit, bot_page=bot_page, integration_page=integration_page,
    )


@app.route("/integrations/<int:run_id>")
@app.route("/logs/integration/<int:run_id>")
def integration_detail_page(run_id: int) -> str:
    page = build_page_context(parse_selected_date(request.args.get("date")))
    try:
        limit = int(request.args.get("limit", "100") or "100")
    except ValueError:
        limit = 100
    try:
        page_number = int(request.args.get("page", "1") or "1")
    except ValueError:
        page_number = 1
    search = request.args.get("q", "").strip()
    data_warnings: list[str] = []
    try:
        detail_overview = safe_web_data(
            "Detail integrasi",
            lambda: build_integration_detail_overview(
                run_id,
                limit=limit,
                page_number=page_number,
                search=search,
            ),
            None,
            data_warnings,
        )
    except LookupError:
        abort(404)

    if detail_overview is None:
        detail_overview = {
            "run": {"id": run_id, "integration": "-", "command": "-", "status": "ERROR"},
            "columns": [],
            "rows": [],
            "total": 0,
            "limit": max(25, min(limit, 500)),
            "page_number": max(1, page_number),
            "search": search,
            "has_previous": False,
            "has_next": False,
            "previous_page": 1,
            "next_page": 1,
            "showing_from": 0,
            "showing_to": 0,
        }

    return render_template(
        "integration_detail.html",
        **page,
        detail_overview=detail_overview,
        data_warnings=data_warnings,
    )


_BIMA_KPRO_REPORT_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any], list[str], int, int]] = {}

from report_read_model import SnapshotUnavailable


@app.errorhandler(SnapshotUnavailable)
def report_snapshot_unavailable(exc):
    if request.path.startswith('/api/'):
        return jsonify(ok=False, state='WAITING', error='Snapshot lengkap belum tersedia untuk filter ini.'), 503, {'Retry-After':'15','Cache-Control':'private, no-store'}
    return render_template('report_snapshot_waiting.html', **build_page_context(parse_selected_date(request.args.get('date')))), 503, {'Retry-After':'15','Cache-Control':'private, no-store'}


@app.get('/api/report-snapshot/status')
def report_snapshot_status():
    import web_app as web
    from report_read_model import SnapshotStore, directory, request_view, query_for_view, queue_worker, observed_revision
    cache=SnapshotStore(directory());view=request_view(web)
    item=cache.metadata(view)
    job=cache.read(cache.root/(cache.digest(view)+'.job')) or {}
    startup_error=cache.read(cache.root/'worker.error') or {}
    state='WAITING'
    try:
        revision,health=observed_revision(web)
        state='READY' if item and item['revision']==revision else 'UPDATING'
    except SnapshotUnavailable:
        state='UPDATING' if item else 'WAITING'
    except Exception:
        state='ERROR'
    if job.get('state')=='ERROR' and state!='READY':state='ERROR'
    if startup_error.get('finished_at',0)>job.get('finished_at',0) and state!='READY':state='ERROR'
    if state in {'WAITING','UPDATING'} or request.args.get('retry')=='1':
        cache.request(view,query_for_view(view));queue_worker()
    return jsonify(state=state, token=item.get('token') if item else None,
                   published_at=item.get('published_at') if item else None),200,{'Cache-Control':'private, no-store'}


from report_read_model import SnapshotUnavailable

@app.errorhandler(SnapshotUnavailable)
def report_snapshot_unavailable(exc):
    if request.path.startswith('/api/'):
        return jsonify(ok=False, state='WAITING', error='Snapshot lengkap belum tersedia untuk filter ini.'), 503, {'Retry-After':'15','Cache-Control':'private, no-store'}
    return render_template('report_snapshot_waiting.html', **build_page_context(parse_selected_date(request.args.get('date')))), 503, {'Retry-After':'15','Cache-Control':'private, no-store'}


@app.get('/api/report-snapshot/status')
def report_snapshot_status():
    import web_app as web
    from report_read_model import SnapshotStore, directory, request_view, query_for_view, queue_worker, observed_revision
    cache=SnapshotStore(directory());view=request_view(web)
    item=cache.metadata(view)
    job=cache.read(cache.root/(cache.digest(view)+'.job')) or {}
    startup_error=cache.read(cache.root/'worker.error') or {}
    state='WAITING'
    try:
        revision,health=observed_revision(web)
        state='READY' if item and item['revision']==revision else 'UPDATING'
    except SnapshotUnavailable:
        state='UPDATING' if item else 'WAITING'
    except Exception:
        state='ERROR'
    if job.get('state')=='ERROR' and state!='READY':state='ERROR'
    if startup_error.get('finished_at',0)>job.get('finished_at',0) and state!='READY':state='ERROR'
    if state in {'WAITING','UPDATING'} or request.args.get('retry')=='1':
        cache.request(view,query_for_view(view));queue_worker()
    return jsonify(state=state, token=item.get('token') if item else None,
                   published_at=item.get('published_at') if item else None),200,{'Cache-Control':'private, no-store'}


def _build_bima_kpro_report_from_args() -> tuple[dict[str, Any], dict[str, Any], list[str], int, int]:
    page = build_page_context(parse_selected_date(request.args.get("date")))
    def multi_filter_arg(name: str, default: str) -> list[str]:
        values = [value.strip() for value in request.args.getlist(name) if value.strip()]
        if not values:
            values = [default]
        return ["ALL"] if any(value.upper() == "ALL" for value in values) else list(dict.fromkeys(values))

    transaction = multi_filter_arg("transaction", "NEW SALES")
    product = multi_filter_arg("product", "INDIHOME")
    crm_order_type = multi_filter_arg("crm_order_type", "ALL")
    order_category = multi_filter_arg("order_category", "ALL")
    try:
        target_rate_percent = float(request.args.get("target_rate", "85") or "85")
    except ValueError:
        target_rate_percent = 85.0
    target_rate = max(1.0, min(target_rate_percent, 100.0)) / 100.0
    # Reports must include complete source snapshots; paginate the detail UI separately.
    limit = None
    cache_key = (
        page["selected_date_value"],
        tuple(transaction),
        tuple(product),
        tuple(crm_order_type),
        tuple(order_category),
        target_rate,
        limit,
    )
    if not getattr(g, 'report_snapshot_worker', False):
        from report_read_model import SnapshotStore, SnapshotUnavailable, directory, query_for_view, queue_worker
        cache = SnapshotStore(directory())
        # Scope is explicit even though current web reports share Branch access.
        scope = SnapshotStore.digest([session.get('web_username'), session.get('web_role'), session.get('web_authenticated')])
        view = [cache_key, scope, ReportSnapshotCache('').code_version(Path(__file__).resolve().parent)]
        query = query_for_view(view)
        cache.request(view, query)
        token = request.args.get('report_snapshot')
        item = cache.latest(view, token=token)
        if item is None:
            queue_worker()
            raise SnapshotUnavailable('Snapshot belum tersedia untuk filter ini')
        report, warnings, bima_count, kpro_count = item['payload']
        metadata = dict(token=item['token'], published_at=item['published_at'], revision=item['revision'])
        g.report_snapshot = metadata
        # Enqueue only; HTTP readers never parse sources or aggregate history.
        job = cache.read(cache.root/(cache.digest(view)+'.job')) or {}
        if time.time()-job.get('finished_at',0)>60:
            queue_worker()
        report = dict(report, read_snapshot=metadata)
        return report, page, list(warnings), bima_count, kpro_count
    revision = None
    freshness = None
    if postgres_store:
        try:
            revision = postgres_store.fetch_bima_kpro_report_revision()
            freshness = {source: _source_freshness([{'imported_at': stamp}])
                         for source, stamp in revision['latest_at'].items()}
            cache_key += (json.dumps(revision['versions'], default=str),
                          tuple((source, data['status']) for source, data in freshness.items()),
                          ReportSnapshotCache('').code_version(Path(__file__).resolve().parent))
        except Exception as exc:
            revision = None
            freshness = None
            bot.logger.warning('Versi snapshot report belum bisa dibaca; cache bersama dilewati: %s', exc)
    cache_ttl = max(15, int(os.getenv('BIMA_KPRO_REPORT_CACHE_SECONDS', '90') or '90'))
    cached = _BIMA_KPRO_REPORT_CACHE.get(cache_key)
    if cached and time.monotonic() - cached[0] <= cache_ttl:
        _, report, warnings, bima_count, kpro_count = cached
        if freshness:
            report = dict(report, source_freshness=freshness)
        return report, page, list(warnings), bima_count, kpro_count

    def build_snapshot():
        data_warnings: list[str] = []
        bima_rows: list[dict[str, Any]] = []
        kpro_rows: list[dict[str, Any]] = []
        kpro_mapping_rows: list[dict[str, Any]] | None = None
        if postgres_store:
            try:
                bima_rows = postgres_store.fetch_latest_integration_data_rows(
                    [
                        "BIMA",
                        "WFM",
                        "BIMA/WFM",
                        "WFM/BIMA",
                        "WFM_DOWNLOAD",
                        "BIMA_DOWNLOAD",
                        "AUTO_WFM_DOWNLOAD",
                    ],
                    limit=limit,
                )
                bima_rows = postgres_store.fetch_reporting_fixed_rows(source="BIMA") + bima_rows
            except Exception as exc:
                data_warnings.append(f"Data BIMA belum bisa dibaca dari database: {exc}")
            try:
                kpro_rows = postgres_store.fetch_latest_integration_data_rows(
                    [
                        "KPRO",
                        "KPRO_DOWNLOAD",
                        "KPRO_ENDSTATE",
                        "KPRO_ENDSTATED",
                        "KPRO_FULFILLMENT_ENDSTATE",
                        "AUTO_KPRO_UPDATE",
                    ],
                    limit=limit,
                )
                kpro_rows = postgres_store.fetch_reporting_fixed_rows(source="KPRO") + kpro_rows
                kpro_mapping_rows = postgres_store.fetch_kpro_endstated_order_mapping()
            except Exception as exc:
                data_warnings.append(f"Data KPRO belum bisa dibaca dari database: {exc}")
        else:
            data_warnings.append("Database belum aktif, report BIMA+KPRO belum bisa membaca data.")

        report = build_bima_kpro_report(
            bima_rows,
            kpro_rows,
            kpro_mapping_rows=kpro_mapping_rows,
            report_date=page["target_date"],
            target_rate=target_rate,
            transaction=transaction,
            product=product,
            crm_order_type=crm_order_type,
            order_category=order_category,
        )
        from saldo_report_layout import enrich_saldo
        enrich_saldo(report)
        return report, data_warnings, len(bima_rows), len(kpro_rows)

    if revision:
        cache = ReportSnapshotCache(Path(__file__).resolve().parent / 'run' / 'bima_kpro_report_cache')
        try:
            (report, data_warnings, bima_count, kpro_count), hit = cache.get_or_build(cache_key, build_snapshot)
            bot.logger.info('BIMA KPRO report cache shared_hit=%s bima=%s kpro=%s', hit, bima_count, kpro_count)
        except (OSError, ValueError, TypeError) as exc:
            bot.logger.warning('Cache bersama report gagal; membentuk langsung: %s', exc)
            report, data_warnings, bima_count, kpro_count = build_snapshot()
    else:
        report, data_warnings, bima_count, kpro_count = build_snapshot()
    if freshness and not data_warnings:
        report = dict(report, source_freshness=freshness)
    if not data_warnings:
        _BIMA_KPRO_REPORT_CACHE[cache_key] = (time.monotonic(), report, [], bima_count, kpro_count)
    if len(_BIMA_KPRO_REPORT_CACHE) > 8:
        oldest_key = min(_BIMA_KPRO_REPORT_CACHE, key=lambda key: _BIMA_KPRO_REPORT_CACHE[key][0])
        _BIMA_KPRO_REPORT_CACHE.pop(oldest_key, None)
    return report, page, data_warnings, bima_count, kpro_count



@app.route("/bima-kpro-report")
def bima_kpro_report_page() -> str:
    report, page, data_warnings, bima_count, kpro_count = _build_bima_kpro_report_from_args()
    reporting_periods = postgres_store.list_reporting_periods() if postgres_store else []
    latest_runs = postgres_store.fetch_latest_integration_runs() if postgres_store else {}
    successful_runs = postgres_store.fetch_integration_runs(status="SUCCESS", limit=200) if postgres_store else []
    bima_cycle_runs = postgres_store.fetch_integration_runs(integration="BIMA_AUTO_CYCLE", limit=20) if postgres_store else []
    kpro_jobs = postgres_store.fetch_latest_integration_jobs([bot.KPRO_REMOTE_WORKER_JOB_TYPE], limit=20) if postgres_store else []

    def latest_run_text(names: tuple[str, ...]) -> str:
        accepted = set(names)
        candidates = [
            row
            for row in successful_runs
            if str(row.get("integration") or "").strip().upper() in accepted
        ]
        if not candidates:
            return "Belum ada"
        latest = max(
            candidates,
            key=lambda row: row.get("run_time") or datetime.min.replace(tzinfo=bot.LOCAL_TIMEZONE),
        )
        run_time = latest.get("run_time")
        return run_time.strftime("%d/%m/%Y %H:%M") if run_time else "Belum ada"

    latest_bima_cycle = bima_cycle_runs[0] if bima_cycle_runs else {}
    latest_kpro_job = next(
        (
            job for job in kpro_jobs
            if isinstance(job.get("payload"), dict) and job["payload"].get("sync_cycle_id")
        ),
        {},
    )
    bima_raw = latest_bima_cycle.get("raw") if isinstance(latest_bima_cycle.get("raw"), dict) else {}
    kpro_payload = latest_kpro_job.get("payload") if isinstance(latest_kpro_job.get("payload"), dict) else {}
    bima_cycle_id = str(bima_raw.get("sync_cycle_id") or "")
    kpro_cycle_id = str(kpro_payload.get("sync_cycle_id") or "")
    bima_cycle_status = str(latest_bima_cycle.get("status") or "UNKNOWN").upper()
    kpro_cycle_status = str(latest_kpro_job.get("status") or "UNKNOWN").upper()
    now = datetime.now(bot.LOCAL_TIMEZONE)

    def age_minutes(value: Any) -> int | None:
        if not isinstance(value, datetime):
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=bot.LOCAL_TIMEZONE)
        return max(0, int((now - value.astimezone(bot.LOCAL_TIMEZONE)).total_seconds() // 60))

    bima_age = age_minutes(latest_bima_cycle.get("run_time"))
    kpro_age = age_minutes(latest_kpro_job.get("completed_at") or latest_kpro_job.get("updated_at"))
    hybrid_state = __import__('bima_hybrid_store').health(postgres_store) if postgres_store else {'enabled':False}
    inject_active = hybrid_state.get('primary_source') == 'INJECT' and hybrid_state.get('ready')
    bima_source_at = max(
        (value for value in (hybrid_state.get('download_at'), hybrid_state.get('inject_at')) if isinstance(value, datetime)),
        default=None,
    )
    if inject_active:
        bima_age = age_minutes(bima_source_at)
        bima_cycle_status = 'RUNNING' if hybrid_state['status'] == 'PROCESSING' else 'SUCCESS' if hybrid_state['status'] == 'READY' else 'PARTIAL' if hybrid_state.get('last_error') == 'INJECT_ROWS_QUARANTINED' else 'ERROR'
        bima_cycle_id = 'INJECT-' + str(hybrid_state['generation'])
    if bima_age is not None and bima_cycle_status == "SUCCESS":
        if bima_age > 90:
            bima_cycle_status = "STALE"
        elif bima_age > 40:
            bima_cycle_status = "LATE"
    if kpro_age is not None and kpro_age > 40 and kpro_cycle_status == "SUCCESS":
        kpro_cycle_status = "STALE"
    if (inject_active or bima_cycle_id and bima_cycle_id == kpro_cycle_id) and bima_cycle_status == "SUCCESS" and kpro_cycle_status == "SUCCESS":
        combined_sync_status = "SYNCED"
    elif bima_cycle_status == "RUNNING" or kpro_cycle_status in {"PENDING", "RUNNING"}:
        combined_sync_status = "PROCESSING"
    elif bima_cycle_status in {"ERROR", "SKIPPED", "STALE", "PARTIAL"} or kpro_cycle_status in {"ERROR", "STALE"}:
        combined_sync_status = "FAILED" if bima_cycle_status == "ERROR" and kpro_cycle_status == "ERROR" else "PARTIAL"
    else:
        combined_sync_status = "UNKNOWN"

    return render_template(
        "bima_kpro_report.html",
        **page,
        report=report,
        technicians=postgres_store.fetch_active_technicians() if postgres_store and web_db_read_enabled() else [],
        data_warnings=data_warnings,
        bima_count=bima_count,
        kpro_count=kpro_count,
        reporting_periods=reporting_periods,
        hybrid_health=hybrid_state,
        latest_runs=latest_runs,
        bima_last_update=bima_source_at.strftime('%d/%m/%Y %H:%M WIB') if inject_active and bima_source_at else latest_run_text(
            ("BIMA", "WFM", "BIMA/WFM", "WFM/BIMA", "WFM_DOWNLOAD", "BIMA_DOWNLOAD", "AUTO_WFM_DOWNLOAD")
        ),
        kpro_last_update=latest_run_text(
            ("KPRO", "KPRO_DOWNLOAD", "KPRO_ENDSTATE", "KPRO_ENDSTATED", "KPRO_FULFILLMENT_ENDSTATE", "AUTO_KPRO_UPDATE")
        ),
        auto_chain_enabled=bot.BIMA_KPRO_AUTO_CHAIN_ENABLED,
        sync_health={
            "combined": combined_sync_status,
            "cycle_id": bima_cycle_id or kpro_cycle_id or "-",
            "bima_status": bima_cycle_status,
            "kpro_status": kpro_cycle_status,
            "bima_age": bima_age,
            "kpro_age": kpro_age,
            "kpro_error": str(latest_kpro_job.get("last_error") or ""),
        },
    )


def include_scheduled_productivity_rows(
    productive_rows: list[dict[str, Any]],
    schedule_rows: list[dict[str, Any]],
    technicians: list[dict[str, Any]],
    schedule_date: date,
) -> list[dict[str, Any]]:
    """Keep PS metrics intact and include zero-PS members of the dated roster."""
    profiles = {postgres_store.normalize_nik(t.get("nik")): t for t in technicians if postgres_store.normalize_nik(t.get("nik")) and t.get("active", True) and not t.get("archived_at")}
    rows = [dict(row) for row in productive_rows]
    by_nik = {postgres_store.normalize_nik(row.get("technician_nik")): row for row in rows}
    latest: dict[str, dict[str, Any]] = {}
    for entry in schedule_rows:
        if str(entry.get("schedule_date"))[:10] != schedule_date.isoformat():
            continue
        nik = postgres_store.normalize_nik(entry.get("nik"))
        if nik not in profiles:
            continue
        previous = latest.get(nik)
        def version(item: dict[str, Any]) -> tuple[str, int]:
            return (str(item.get("input_timestamp") or item.get("updated_at") or ""), int(item.get("id") or 0))
        if previous is None or version(entry) > version(previous):
            latest[nik] = entry
    for nik, entry in latest.items():
        status = str(entry.get("status") or "").strip().upper()
        if status not in {"M", "MASUK", "H", "HADIR", "PRESENT"}:
            continue
        if nik in by_nik:
            by_nik[nik]["scheduled_on_h"] = True
            continue
        profile = profiles.get(nik, {})
        row = {
            "technician_nik": nik,
            "technician_name": profile.get("full_name") or entry.get("full_name") or nik,
            "service_area": normalize_branch_service_area(profile.get("service_area")),
            "sto": profile.get("sto") or "",
            "ps_count": 0, "ao_count": 0, "mo_count": 0, "pda_count": 0, "sc_count": 0,
            "active_days": 0, "scheduled_on_h": True,
        }
        rows.append(row)
        by_nik[nik] = row
    return sorted(rows, key=lambda row: (-int(row.get("ps_count") or 0), str(row.get("technician_name") or ""), str(row.get("technician_nik") or "")))


def productivity_range_category(ps_count: int, days: int) -> str:
    days = max(1.0, float(days))
    ps_count = max(0, int(ps_count or 0))
    if ps_count == 0:
        return "Perlu konseling"
    if ps_count < 2 * days:
        return "Peringatan keras"
    if ps_count < 3 * days:
        return "Kurang produktif"
    if ps_count <= 3 * days:
        return "Sesuai target"
    return "Mantap jiwa"


@app.route("/performance")
def performance_dashboard_page() -> str:
    selected = parse_selected_date(request.args.get("date")) or datetime.now(bot.LOCAL_TIMEZONE)
    def selected_values(name: str) -> list[str]:
        values = [str(value).strip() for value in request.args.getlist(name) if str(value).strip()]
        return values or ["ALL"]

    transactions = selected_values("transaction")
    products = selected_values("product")
    order_categories = selected_values("order_category")
    crm_order_types = selected_values("crm_order_type")
    period = str(request.args.get("period") or "month").strip().lower()
    if period not in {"year", "month", "day", "custom"}:
        period = "month"
    try:
        target_rate = max(0.0, min(float(request.args.get("target_rate", "85") or "85") / 100, 1.0))
    except ValueError:
        target_rate = 0.85
    if period == "year":
        start_date = date(selected.year, 1, 1)
        end_date = date(selected.year, 12, 31)
        grain = "month"
        period_label = str(selected.year)
    elif period == "day":
        start_date = selected.date()
        end_date = selected.date()
        grain = "two_hour"
        period_label = selected.strftime("%d %B %Y")
    else:
        start_date = date(selected.year, selected.month, 1)
        end_date = date(selected.year, selected.month, calendar.monthrange(selected.year, selected.month)[1])
        grain = "day"
        period_label = selected.strftime("%B %Y")

    requested_start = str(request.args.get("start_date") or "").strip()
    requested_end = str(request.args.get("end_date") or "").strip()
    if requested_start or requested_end or period == "custom":
        try:
            start_date = date.fromisoformat(requested_start)
            end_date = date.fromisoformat(requested_end)
        except ValueError:
            abort(400, description="Tanggal awal dan akhir wajib diisi dengan tanggal yang valid.")
        if end_date < start_date:
            abort(400, description="Tanggal akhir tidak boleh sebelum tanggal awal.")
        period = "custom"
        grain = "two_hour" if start_date == end_date else ("month" if (end_date - start_date).days > 366 else "day")
        period_label = f"{start_date:%d/%m/%Y} – {end_date:%d/%m/%Y}"
        selected = datetime.combine(end_date, datetime.min.time()).replace(tzinfo=bot.LOCAL_TIMEZONE)

    dashboard: dict[str, Any] = {
        "summary": {},
        "areas": [],
        "top_technicians": [],
        "trends": [],
        "target_rate": target_rate,
    }
    filter_options: dict[str, list[str]] = {}
    data_warnings: list[str] = []
    if postgres_store and web_db_read_enabled():
        try:
            filter_options = postgres_store.fetch_work_order_filter_options()
            dashboard = postgres_store.fetch_performance_dashboard(
                start_date=start_date,
                end_date=end_date,
                grain=grain,
                target_rate=target_rate,
                transactions=transactions,
                products=products,
                order_categories=order_categories,
                crm_order_types=crm_order_types,
            )
        except Exception as exc:
            app.logger.warning("Dashboard performansi gagal dibaca: %s", exc, exc_info=True)
            data_warnings.append(f"Dashboard performansi belum dapat membaca canonical PostgreSQL: {exc}")
    else:
        data_warnings.append("PostgreSQL belum aktif; dashboard performansi belum memiliki sumber canonical.")

    schedule_date = end_date
    scheduled_only = request.args.get("scheduled_only") == "1"
    if postgres_store and web_db_read_enabled():
        try:
            from manual_productivity import load as load_manual_jobs, merge as merge_manual_jobs
            dashboard['technician_rows'] = merge_manual_jobs(dashboard.get('technician_rows') or [], load_manual_jobs(start_date,end_date))
        except Exception:
            app.logger.warning('Pekerjaan manual belum dapat dibaca',exc_info=True)
            data_warnings.append('Pekerjaan manual belum dapat dihitung; PS otomatis tetap ditampilkan.')
    if (start_date == end_date or scheduled_only) and postgres_store and web_db_read_enabled():
        try:
            schedule_rows = postgres_store.fetch_jadwal_kehadiran_for_month(schedule_date.year, schedule_date.month)
            dashboard["technician_rows"] = include_scheduled_productivity_rows(
                dashboard.get("technician_rows") or [], schedule_rows,
                postgres_store.fetch_technicians(active_only=False, include_archived=True), schedule_date,
            )
        except Exception as exc:
            app.logger.warning("Jadwal produktivitas gagal dibaca: %s", exc, exc_info=True)
            data_warnings.append("Teknisi terjadwal belum dapat ditambahkan karena jadwal gagal dibaca.")

    for row in dashboard.get("trends", []):
        period_start = row.get("period_start")
        if not isinstance(period_start, datetime):
            row["label"] = str(period_start or "-")
        elif grain == "month":
            row["label"] = period_start.strftime("%b %Y")
        elif grain == "two_hour":
            row["label"] = f"{period_start:%H}:00"
        else:
            row["label"] = period_start.strftime("%d/%m/%Y")
        row["period_iso"] = period_start.isoformat() if hasattr(period_start, "isoformat") else ""

    summary = dashboard.get("summary") or {}
    refreshed_at = summary.get("refreshed_at")
    if isinstance(refreshed_at, datetime):
        if refreshed_at.tzinfo is None:
            refreshed_at = refreshed_at.replace(tzinfo=bot.LOCAL_TIMEZONE)
        refreshed_label = refreshed_at.astimezone(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S WIB")
    else:
        refreshed_label = "Belum tersedia"

    if scheduled_only:
        dashboard["technician_rows"] = [r for r in dashboard.get("technician_rows", []) if r.get("scheduled_on_h")]
    from performance_range import working_days
    range_days = working_days(start_date, end_date)
    range_target_ps = round(3 * range_days, 2)
    for technician_row in dashboard.get('technician_rows',[]):
        technician_row.setdefault('manual_count',0)
        technician_row.setdefault('total_productivity',int(technician_row.get('ps_count') or 0)+technician_row['manual_count'])
    dashboard['technician_rows'] = sorted(dashboard.get('technician_rows') or [],key=lambda r:(-r['total_productivity'],-int(r.get('ps_count') or 0),str(r.get('technician_nik') or '')))
    dashboard['top_technicians'] = dashboard['technician_rows'][:10]
    for technician_row in dashboard.get("technician_rows", []):
        technician_row["range_category"] = productivity_range_category(technician_row['total_productivity'], range_days)
        technician_row["range_ps_per_day"] = technician_row['total_productivity'] / range_days
    daily_ps_rows = [dict(row, category=row["range_category"]) for row in dashboard.get("technician_rows", [])]
    daily_ps_categories = [{"label": label, "rows": [r for r in daily_ps_rows if r["category"] == label]} for label in ["Perlu konseling", "Peringatan keras", "Kurang produktif", "Sesuai target", "Mantap jiwa"]]
    page = build_page_context(selected)
    return render_template(
        "performance_dashboard.html",
        **page,
        dashboard=dashboard,
        summary=summary,
        period=period,
        period_label=period_label,
        schedule_date=schedule_date,
        scheduled_only=scheduled_only,
        daily_ps_rows=daily_ps_rows,
        daily_ps_categories=daily_ps_categories,
        range_days=range_days,
        range_target_ps=range_target_ps,
        start_date=start_date,
        end_date=end_date,
        target_percent=round(target_rate * 100, 1),
        refreshed_label=refreshed_label,
        data_warnings=data_warnings,
        filter_options=filter_options,
        selected_transactions=transactions,
        selected_products=products,
        selected_order_categories=order_categories,
        selected_crm_order_types=crm_order_types,
    )


@app.get("/api/performance/technician-ps")
def performance_technician_ps_details():
    try:
        start = date.fromisoformat(request.args.get("start_date", ""))
        end = date.fromisoformat(request.args.get("end_date", ""))
    except ValueError:
        abort(400, description="Tanggal tidak valid")
    if end < start: abort(400, description="Rentang tanggal tidak valid")
    nik = postgres_store.normalize_nik(request.args.get("nik"))
    if not nik: abort(400, description="NIK wajib diisi")
    from performance_range import fetch_details
    try:
        return jsonify(fetch_details(start, end, nik, {name: request.args.getlist(name) for name in ["transaction", "product", "order_category", "crm_order_type"]}))
    except Exception:
        app.logger.exception("Rincian PS teknisi gagal dibaca")
        return jsonify(error="Rincian PS belum dapat dibaca."), 503


@app.route("/ffg-warranty")
def ffg_warranty_page() -> str:
    selected = parse_selected_date(request.args.get("date")) or datetime.now(bot.LOCAL_TIMEZONE)
    mode = "days60"
    categories = [value.strip().upper() for value in request.args.getlist("category") if value.strip()]
    if not categories:
        categories = ["AO", "MO", "PDA", "INDIBIZ"]
    try:
        page_number = max(1, int(request.args.get("page", "1")))
        per_page = max(10, min(200, int(request.args.get("per_page", "50"))))
    except ValueError:
        page_number, per_page = 1, 50
    dashboard = {"rows": [], "summary": {}, "total": 0, "page": 1, "page_count": 1, "service_areas": [], "stos": []}
    measurement_control = {
        "valid": 0, "invalid": 0, "measured_today": 0, "pending_today": 0, "jobs": [],
        "filter_scope": {
            "categories": categories,
            "service_area": str(request.args.get("service_area") or "").strip().upper(),
            "sto": str(request.args.get("sto") or "").strip().upper(),
        },
        "legacy_cycle": False,
    }
    monitoring_settings = {
        "enabled": False, "interval_minutes": 30, "next_run_at": None,
        "full_refresh_hours": 4, "confirmation_count": 2, "reminder_minutes": 60,
    }
    warning = ""
    if postgres_store and web_db_read_enabled():
        try:
            dashboard = postgres_store.fetch_ffg_warranty_dashboard(
                as_of=selected.date(), warranty_mode=mode, categories=categories,
                service_area=str(request.args.get("service_area") or "").strip(),
                sto=str(request.args.get("sto") or "").strip(),
                measurement_status=str(request.args.get("measurement_status") or "").strip(),
                search=str(request.args.get("q") or "").strip(), page=page_number, per_page=per_page,
            )
            measurement_control = postgres_store.fetch_ffg_measurement_control(
                as_of=selected.date(), categories=categories,
                service_area=str(request.args.get("service_area") or "").strip(),
                sto=str(request.args.get("sto") or "").strip(),
            )
            monitoring_settings = postgres_store.get_ffg_monitoring_settings() or monitoring_settings
        except Exception as exc:
            app.logger.warning("Dashboard FFG gagal dibaca: %s", exc, exc_info=True)
            warning = f"Dashboard FFG belum dapat membaca PostgreSQL: {exc}"
    page = build_page_context(selected)
    last_result_at = measurement_control.get("last_result_at")
    last_heartbeat_at = measurement_control.get("last_heartbeat_at")
    measurement_last_label = (
        last_result_at.astimezone(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M WIB")
        if isinstance(last_result_at, datetime) else "Belum ada hasil"
    )
    measurement_heartbeat_label = (
        last_heartbeat_at.astimezone(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S WIB")
        if isinstance(last_heartbeat_at, datetime) else "Belum ada heartbeat"
    )
    return render_template(
        "ffg_warranty.html", **page, dashboard=dashboard, warranty_mode=mode,
        selected_categories=categories, selected_service_area=str(request.args.get("service_area") or ""),
        selected_sto=str(request.args.get("sto") or ""),
        selected_measurement=str(request.args.get("measurement_status") or ""),
        search_value=str(request.args.get("q") or ""), warning=warning,
        measurement_control=measurement_control,
        measurement_last_label=measurement_last_label,
        measurement_heartbeat_label=measurement_heartbeat_label,
        monitoring_settings=monitoring_settings,
    )


@app.post("/api/ffg-warranty/measure")
def enqueue_ffg_warranty_measurement():
    if postgres_store is None or not web_db_read_enabled():
        return jsonify({"ok": False, "error": "PostgreSQL belum aktif"}), 503
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    selected = parse_selected_date(str(data.get("date") or "")) or datetime.now(bot.LOCAL_TIMEZONE)
    mode = str(data.get("mode") or "unmeasured").strip().lower()
    if mode not in {"unmeasured", "all"}:
        return jsonify({"ok": False, "error": "Mode pengukuran tidak valid"}), 400
    try:
        categories = [
            str(value).strip().upper() for value in (data.get("categories") or [])
            if str(value).strip().upper() in {"AO", "MO", "PDA", "INDIBIZ"}
        ]
        if not categories:
            categories = ["AO", "MO", "PDA", "INDIBIZ"]
        result = postgres_store.enqueue_ffg_measurement_jobs(
            as_of=selected.date(),
            requested_by=str(session.get("web_username") or "WEB FFG"),
            only_unmeasured=mode == "unmeasured",
            batch_size=1000,
            categories=categories,
            service_area=str(data.get("service_area") or "").strip(),
            sto=str(data.get("sto") or "").strip(),
        )
        return jsonify({"ok": True, **result})
    except Exception as exc:
        app.logger.exception("Gagal membuat antrean pengukuran FFG")
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/api/ffg-warranty/monitoring")
def update_ffg_warranty_monitoring():
    if postgres_store is None or not web_db_read_enabled():
        return jsonify({"ok": False, "error": "PostgreSQL belum aktif"}), 503
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    try:
        categories = [
            str(value).strip().upper() for value in (data.get("categories") or [])
            if str(value).strip().upper() in {"AO", "MO", "PDA", "INDIBIZ"}
        ]
        result = postgres_store.update_ffg_monitoring_settings(
            enabled=bool(data.get("enabled")),
            interval_minutes=int(data.get("interval_minutes") or 30),
            categories=categories,
            service_area=str(data.get("service_area") or "").strip(),
            sto=str(data.get("sto") or "").strip(),
            updated_by=str(session.get("web_username") or "WEB FFG"),
        )
        return jsonify({"ok": True, "settings": result})
    except Exception as exc:
        app.logger.exception("Gagal memperbarui monitoring FFG")
        return jsonify({"ok": False, "error": str(exc)}), 400


_FFG_MEASUREMENT_METRICS = {
    "online_spec": "ONLINE_SPEC",
    "online_underspec": "ONLINE_UNDERSPEC",
    "los": "LOS",
    "offline": "OFFLINE",
    "dying_gasp": "DYING_GASP",
    "invalid_null": "INVALID_NULL",
    "measure_error": "MEASURE_ERROR",
    "unmeasured": "BELUM_DIUKUR",
}


def _ffg_detail_dashboard(page: int, per_page: int) -> tuple[dict[str, Any], date, str]:
    if postgres_store is None or not web_db_read_enabled():
        raise RuntimeError("PostgreSQL belum aktif")
    selected = parse_selected_date(request.args.get("date")) or datetime.now(bot.LOCAL_TIMEZONE)
    categories = [value.strip().upper() for value in request.args.getlist("category") if value.strip()]
    if not categories:
        categories = ["AO", "MO", "PDA", "INDIBIZ"]
    metric = str(request.args.get("metric") or "active").strip().lower()
    measurement = _FFG_MEASUREMENT_METRICS.get(metric, str(request.args.get("measurement_status") or "").strip())
    bucket = metric if metric in {"active", "new_ps", "release_1_month", "release_7_days", "release_24h"} else ""
    dashboard = postgres_store.fetch_ffg_warranty_dashboard(
        as_of=selected.date(), warranty_mode="days60", categories=categories,
        service_area=str(request.args.get("service_area") or "").strip(),
        sto=str(request.args.get("sto") or "").strip(), measurement_status=measurement,
        search=str(request.args.get("q") or "").strip(), page=page, per_page=per_page,
        detail_service_area=str(request.args.get("detail_service_area") or "").strip(),
        detail_sto=str(request.args.get("detail_sto") or "").strip(), detail_bucket=bucket,
    )
    return dashboard, selected.date(), metric


def _ffg_json_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


@app.route("/ffg-warranty/details")
def ffg_warranty_details():
    try:
        page = max(1, int(request.args.get("page", "1")))
        per_page = max(10, min(100, int(request.args.get("per_page", "10"))))
        dashboard, selected, metric = _ffg_detail_dashboard(page, per_page)
        rows = [{key: _ffg_json_value(value) for key, value in row.items()} for row in dashboard.get("rows", [])]
        return jsonify({"ok": True, "rows": rows, "total": dashboard.get("total", 0),
                        "page": dashboard.get("page", page), "page_count": dashboard.get("page_count", 1),
                        "per_page": per_page, "date": selected.isoformat(), "metric": metric})
    except Exception as exc:
        app.logger.exception("Detail FFG gagal dibaca")
        return jsonify({"ok": False, "error": str(exc)}), 400


def _ffg_signal_status(row: dict[str, Any]) -> str:
    status = str(row.get("measurement_status") or "").strip().upper()
    if status == "ONLINE_SPEC":
        return "NORMAL"
    if status == "ONLINE_UNDERSPEC":
        return "UNDERSPEC"
    return "-"


def _build_ffg_excel_workbook_legacy(
    rows: list[dict[str, Any]], *, selected: date, metric: str, scope: dict[str, str]
) -> Any:
    from collections import Counter

    from openpyxl import Workbook
    from openpyxl.chart import BarChart, DoughnutChart, Reference
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    navy = "071522"
    panel = "0B2132"
    cyan = "22D3EE"
    white = "E8F1FA"
    muted = "94A3B8"
    green = "34D399"
    amber = "FBBF24"
    red = "FB7185"
    line = "1F3A4D"

    workbook = Workbook()
    dashboard = workbook.active
    dashboard.title = "Dashboard"
    detail = workbook.create_sheet("Detail Pengukuran")
    dashboard.sheet_view.showGridLines = False
    detail.sheet_view.showGridLines = False

    columns = [
        ("canonical_order_id", "Canonical Order ID"), ("work_order_no", "WONUM"),
        ("service_number", "No. Internet"), ("source", "Sumber"), ("category", "Kategori"),
        ("product", "Produk"), ("crm_order_type", "CRM Order Type"),
        ("service_area", "Service Area"), ("sto", "STO"), ("area", "Area"),
        ("ps_at", "Tanggal PS"), ("age_days", "Umur PS (hari)"),
        ("warranty_end", "Akhir Garansi"), ("remaining_days", "Sisa (hari)"),
        ("measurement_status", "Status Ukur"), ("onu_link_status", "Status Link"),
        ("olt_rx_power", "OLT RX (dBm)"), ("onu_rx_power", "ONU RX (dBm)"),
        ("signal_status", "Status Signal"), ("measurement_odp", "ODP Hasil Ukur"),
        ("fiber_length", "Fiber Length"), ("ont_serial_number", "ONT Serial"),
        ("measured_at", "Waktu Ukur"), ("integration_job_id", "Batch"),
        ("measurement_error", "Error Ukur"), ("technician_nik", "NIK Teknisi"),
        ("technician_name", "Nama Teknisi"), ("customer", "Pelanggan"),
        ("refreshed_at", "Refresh Canonical"),
    ]
    detail.append([label for _, label in columns])
    detail_rows: list[list[Any]] = []
    for row in rows:
        category = "INDIBIZ" if str(row.get("order_prefix") or "").upper() == "SC" or str(row.get("product") or "").upper() == "INDIBIZ" else str(row.get("order_prefix") or "-").upper()
        enriched = {**row, "category": category, "signal_status": _ffg_signal_status(row)}
        values: list[Any] = []
        for key, _ in columns:
            value = enriched.get(key)
            if isinstance(value, datetime) and value.tzinfo is not None:
                value = value.astimezone(bot.LOCAL_TIMEZONE).replace(tzinfo=None)
            if key in {"olt_rx_power", "onu_rx_power"} and value is not None:
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    value = None
            if value is None or value == "":
                value = "-" if key not in {"age_days", "remaining_days", "integration_job_id"} else None
            values.append(value)
        detail_rows.append(values)
        detail.append(values)

    header_fill = PatternFill("solid", fgColor="0A5266")
    for cell in detail[1]:
        cell.fill = header_fill
        cell.font = Font(color=white, bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    detail.row_dimensions[1].height = 34
    detail.freeze_panes = "E2"
    detail.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{max(1, len(rows) + 1)}"
    widths = [28, 16, 16, 13, 12, 15, 18, 22, 10, 16, 19, 14, 17, 13, 20, 14, 14, 14, 16, 24, 15, 22, 20, 11, 34, 15, 25, 28, 20]
    for index, width in enumerate(widths, 1):
        detail.column_dimensions[get_column_letter(index)].width = width
    detail_border = Border(bottom=Side(style="thin", color="D7E2EA"))
    alternate_fill = PatternFill("solid", fgColor="F3F8FB")
    for row_index, row_cells in enumerate(detail.iter_rows(min_row=2), start=2):
        for cell in row_cells:
            cell.alignment = Alignment(vertical="top")
            cell.font = Font(color="1E293B", size=10)
            cell.border = detail_border
            if row_index % 2 == 0:
                cell.fill = alternate_fill
    for col in (11, 13, 23, 29):
        for cell in detail.iter_cols(min_col=col, max_col=col, min_row=2, max_row=max(2, len(rows) + 1)):
            for item in cell:
                if item.value not in (None, "-"):
                    item.number_format = "dd/mm/yyyy hh:mm"
    for col in (17, 18):
        for cell in detail.iter_cols(min_col=col, max_col=col, min_row=2, max_row=max(2, len(rows) + 1)):
            for item in cell:
                if isinstance(item.value, (int, float)):
                    item.number_format = '0.00 "dBm"'
    if rows:
        last_row = len(rows) + 1
        detail.conditional_formatting.add(f"S2:S{last_row}", FormulaRule(formula=['$S2="NORMAL"'], fill=PatternFill("solid", fgColor="DCFCE7"), font=Font(color="166534", bold=True)))
        detail.conditional_formatting.add(f"S2:S{last_row}", FormulaRule(formula=['$S2="UNDERSPEC"'], fill=PatternFill("solid", fgColor="FEF3C7"), font=Font(color="92400E", bold=True)))
        detail.conditional_formatting.add(f"O2:O{last_row}", FormulaRule(formula=['OR($O2="INVALID_NULL",$O2="ERROR",$O2="NOT_FOUND",$O2="NO_USAGE",$O2="BUKAN_TREG6")'], fill=PatternFill("solid", fgColor="FFE4E6"), font=Font(color="9F1239", bold=True)))

    status_counts = Counter(str(row.get("measurement_status") or "BELUM_DIUKUR").upper() for row in rows)
    sa_counts = Counter(str(row.get("service_area") or "BELUM MAPPING").upper() for row in rows)
    measure_error = sum(status_counts[name] for name in ("NOT_FOUND", "NO_USAGE", "BUKAN_TREG6", "ERROR"))
    dashboard.sheet_properties.pageSetUpPr.fitToPage = True
    dashboard.merge_cells("A1:N2")
    dashboard["A1"] = f"DASHBOARD FFG · {selected.strftime('%d/%m/%Y')}"
    dashboard["A1"].font = Font(color=white, bold=True, size=20)
    dashboard["A1"].fill = PatternFill("solid", fgColor=navy)
    dashboard["A1"].alignment = Alignment(vertical="center")
    dashboard.row_dimensions[1].height = 28
    dashboard.merge_cells("A4:N4")
    dashboard["A4"] = " · ".join([
        f"Metric: {metric.upper()}", f"Kategori: {scope.get('categories') or 'SEMUA'}",
        f"SA: {scope.get('service_area') or 'SEMUA'}", f"STO: {scope.get('sto') or 'SEMUA'}",
        f"Status: {scope.get('measurement_status') or 'SEMUA'}",
    ])
    dashboard["A4"].font = Font(color=muted, italic=True)
    dashboard["A4"].fill = PatternFill("solid", fgColor=panel)

    kpis = [
        ("TOTAL ORDER", len(rows), cyan), ("ONLINE SPEC", status_counts["ONLINE_SPEC"], green),
        ("UNDERSPEC", status_counts["ONLINE_UNDERSPEC"], amber),
        ("INVALID", status_counts["INVALID_NULL"], red), ("ERROR UKUR", measure_error, red),
        ("BELUM DIUKUR", status_counts["BELUM_DIUKUR"], muted),
    ]
    for index, (label, value, color) in enumerate(kpis):
        start = 1 + index * 2
        dashboard.merge_cells(start_row=6, start_column=start, end_row=6, end_column=start + 1)
        dashboard.merge_cells(start_row=7, start_column=start, end_row=8, end_column=start + 1)
        label_cell = dashboard.cell(6, start, label)
        value_cell = dashboard.cell(7, start, value)
        for cell in (label_cell, value_cell):
            cell.fill = PatternFill("solid", fgColor=panel)
            cell.alignment = Alignment(horizontal="center", vertical="center")
        label_cell.font = Font(color=muted, bold=True, size=10)
        value_cell.font = Font(color=color, bold=True, size=22)
    dashboard.row_dimensions[7].height = 28

    status_rows = [
        ("ONLINE SPEC", status_counts["ONLINE_SPEC"]), ("UNDERSPEC", status_counts["ONLINE_UNDERSPEC"]),
        ("LOS", status_counts["LOS"]), ("OFFLINE", status_counts["OFFLINE"]),
        ("DYING GASP", status_counts["DYING_GASP"]), ("INVALID", status_counts["INVALID_NULL"]),
        ("ERROR UKUR", measure_error), ("BELUM DIUKUR", status_counts["BELUM_DIUKUR"]),
    ]
    dashboard["A11"] = "STATUS HASIL UKUR"
    dashboard["A11"].font = Font(color=cyan, bold=True, size=12)
    dashboard.append([])
    dashboard["A12"], dashboard["B12"], dashboard["C12"] = "Status", "Jumlah", "%"
    for row_index, (label, count) in enumerate(status_rows, 13):
        dashboard.cell(row_index, 1, label)
        dashboard.cell(row_index, 2, count)
        dashboard.cell(row_index, 3, count / len(rows) if rows else 0)
        dashboard.cell(row_index, 3).number_format = "0.0%"

    dashboard["E11"] = "RINGKASAN PER SERVICE AREA"
    dashboard["E11"].font = Font(color=cyan, bold=True, size=12)
    dashboard["E12"], dashboard["F12"], dashboard["G12"], dashboard["H12"], dashboard["I12"] = "Service Area", "Total", "Online Spec", "Underspec", "Belum/Error"
    for row_index, sa_name in enumerate(sorted(sa_counts), 13):
        sa_rows = [row for row in rows if str(row.get("service_area") or "BELUM MAPPING").upper() == sa_name]
        sa_status = Counter(str(row.get("measurement_status") or "BELUM_DIUKUR").upper() for row in sa_rows)
        sa_error = sum(sa_status[name] for name in ("BELUM_DIUKUR", "INVALID_NULL", "NOT_FOUND", "NO_USAGE", "BUKAN_TREG6", "ERROR"))
        dashboard.cell(row_index, 5, sa_name)
        dashboard.cell(row_index, 6, len(sa_rows))
        dashboard.cell(row_index, 7, sa_status["ONLINE_SPEC"])
        dashboard.cell(row_index, 8, sa_status["ONLINE_UNDERSPEC"])
        dashboard.cell(row_index, 9, sa_error)

    for header_range in ("A12:C12", "E12:I12"):
        for cell in dashboard[header_range][0]:
            cell.fill = header_fill
            cell.font = Font(color=white, bold=True)
            cell.alignment = Alignment(horizontal="center")
    thin = Side(style="thin", color=line)
    for row_cells in dashboard.iter_rows(min_row=12, max_row=max(20, 12 + len(sa_counts)), min_col=1, max_col=9):
        for cell in row_cells:
            cell.border = Border(bottom=thin)
            if cell.row > 12:
                cell.font = Font(color=white)
                cell.fill = PatternFill("solid", fgColor=navy)

    status_chart = BarChart()
    status_chart.type = "bar"
    status_chart.style = 10
    status_chart.title = "Distribusi hasil ukur"
    status_chart.y_axis.title = "Status"
    status_chart.x_axis.title = "Jumlah order"
    status_chart.x_axis.scaling.min = 0
    status_chart.x_axis.majorUnit = 1
    status_chart.x_axis.numFmt = "0"
    status_chart.legend = None
    status_chart.add_data(Reference(dashboard, min_col=2, min_row=12, max_row=20), titles_from_data=True)
    status_chart.set_categories(Reference(dashboard, min_col=1, min_row=13, max_row=20))
    status_chart.height = 8
    status_chart.width = 13
    dashboard.add_chart(status_chart, "A23")

    if sa_counts:
        sa_last = 12 + len(sa_counts)
        sa_chart = DoughnutChart()
        sa_chart.title = "Komposisi order per SA"
        sa_chart.holeSize = 58
        sa_chart.add_data(Reference(dashboard, min_col=6, min_row=12, max_row=sa_last), titles_from_data=True)
        sa_chart.set_categories(Reference(dashboard, min_col=5, min_row=13, max_row=sa_last))
        sa_chart.height = 8
        sa_chart.width = 11
        dashboard.add_chart(sa_chart, "H23")

    for column in range(1, 15):
        dashboard.column_dimensions[get_column_letter(column)].width = 13
    dashboard.column_dimensions["A"].width = 22
    dashboard.column_dimensions["E"].width = 24
    dashboard.freeze_panes = "A6"
    dashboard.sheet_properties.pageSetUpPr.fitToPage = True
    dashboard.page_setup.fitToWidth = 1
    dashboard.page_setup.fitToHeight = 0
    return workbook


def _build_ffg_excel_workbook(
    rows: list[dict[str, Any]], *, selected: date, metric: str, scope: dict[str, str]
) -> Any:
    """Use the same formula-driven 60-day workbook for web and Telegram exports."""
    from collections import Counter

    error_statuses = {"NOT_FOUND", "NO_USAGE", "BUKAN_TREG6", "ERROR"}

    def summarize(label: str, selected_rows: list[dict[str, Any]]) -> dict[str, Any]:
        counts = Counter(str(row.get("measurement_status") or "BELUM_DIUKUR").upper() for row in selected_rows)
        return {
            "service_area": label,
            "total": len(selected_rows),
            "online_spec": counts["ONLINE_SPEC"],
            "underspec": counts["ONLINE_UNDERSPEC"],
            "los": counts["LOS"],
            "offline": counts["OFFLINE"],
            "dying_gasp": counts["DYING_GASP"],
            "invalid": counts["INVALID_NULL"],
            "error": sum(counts[value] for value in error_statuses),
            "belum_diukur": counts["BELUM_DIUKUR"],
        }

    categories = [value.strip() for value in str(scope.get("categories") or "").split(",") if value.strip()]
    service_areas = sorted({str(row.get("service_area") or "BELUM MAPPING").upper() for row in rows})
    return bot.build_ffg_completion_workbook({
        "as_of": selected.isoformat(),
        "scope": {
            "categories": categories,
            "service_area": scope.get("service_area") or "",
            "sto": scope.get("sto") or "",
            "measurement_status": scope.get("measurement_status") or "",
            "metric": metric,
        },
        "total": len(rows),
        "completed": len(rows),
        "summary": summarize("BRANCH PALANGKARAYA", rows),
        "per_sa": [
            summarize(sa, [row for row in rows if str(row.get("service_area") or "BELUM MAPPING").upper() == sa])
            for sa in service_areas
        ],
        "rows": rows,
    })


@app.route("/ffg-warranty/details.xlsx")
def ffg_warranty_details_excel():
    try:
        all_rows: list[dict[str, Any]] = []
        page = 1
        selected: date | None = None
        metric = "active"
        while True:
            dashboard_data, selected, metric = _ffg_detail_dashboard(page, 200)
            all_rows.extend(dashboard_data.get("rows", []))
            if page >= int(dashboard_data.get("page_count") or 1):
                break
            page += 1
        selected = selected or datetime.now(bot.LOCAL_TIMEZONE).date()
        scope = {
            "categories": ", ".join(request.args.getlist("category")),
            "service_area": str(request.args.get("detail_service_area") or request.args.get("service_area") or ""),
            "sto": str(request.args.get("detail_sto") or request.args.get("sto") or ""),
            "measurement_status": str(request.args.get("measurement_status") or ""),
        }
        workbook = _build_ffg_excel_workbook(all_rows, selected=selected, metric=metric, scope=scope)
        output = io.BytesIO()
        workbook.save(output)
        filename = f"FFG-{metric.upper()}-{selected.isoformat()}.xlsx"
        return Response(output.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})
    except Exception as exc:
        app.logger.exception("Export detail FFG gagal")
        return Response(f"Export gagal: {exc}", status=400, mimetype="text/plain")


def _report_source_rows(limit: int | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if postgres_store is None:
        raise RuntimeError("PostgreSQL belum aktif")
    bima = postgres_store.fetch_latest_integration_data_rows(
        ["BIMA", "WFM", "BIMA/WFM", "WFM/BIMA", "WFM_DOWNLOAD", "BIMA_DOWNLOAD", "AUTO_WFM_DOWNLOAD"],
        limit=limit,
    )
    kpro = postgres_store.fetch_latest_integration_data_rows(
        ["KPRO", "KPRO_DOWNLOAD", "KPRO_ENDSTATE", "KPRO_ENDSTATED", "KPRO_FULFILLMENT_ENDSTATE", "AUTO_KPRO_UPDATE"],
        limit=limit,
    )
    return bima, kpro


def _parse_period_month(value: str) -> date:
    parsed = datetime.strptime(str(value or "").strip(), "%Y-%m").date()
    return date(parsed.year, parsed.month, 1)


@app.post("/api/bima-kpro-report/period/validate")
def validate_bima_kpro_period():
    try:
        period = _parse_period_month(request.form.get("period", ""))
        bima_rows, kpro_rows = _report_source_rows()
        snapshot = build_reporting_month_snapshot(bima_rows, kpro_rows, period_month=period)
        actor = str(session.get("web_username") or WEB_APPROVAL_ACTOR)
        postgres_store.save_reporting_period_validation(period, actor=actor, validation=snapshot["validation"])
        return jsonify({"ok": True, **snapshot["validation"]})
    except Exception as exc:
        app.logger.exception("Validasi periode BIMA KPRO gagal")
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/api/bima-kpro-report/period/fix")
def fix_bima_kpro_period():
    try:
        period = _parse_period_month(request.form.get("period", ""))
        bima_rows, kpro_rows = _report_source_rows()
        snapshot = build_reporting_month_snapshot(bima_rows, kpro_rows, period_month=period)
        actor = str(session.get("web_username") or WEB_APPROVAL_ACTOR)
        result = postgres_store.fix_reporting_period(
            period, actor=actor, validation=snapshot["validation"], rows=snapshot["rows"]
        )
        _BIMA_KPRO_REPORT_CACHE.clear()
        return jsonify({"ok": True, **result, "validation": snapshot["validation"]})
    except Exception as exc:
        app.logger.exception("Penetapan periode FIXED gagal")
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/api/bima-kpro-report/period/reopen")
def reopen_bima_kpro_period():
    try:
        period = _parse_period_month(request.form.get("period", ""))
        actor = str(session.get("web_username") or WEB_APPROVAL_ACTOR)
        result = postgres_store.reopen_reporting_period(period, actor=actor)
        _BIMA_KPRO_REPORT_CACHE.clear()
        return jsonify({"ok": True, **result})
    except Exception as exc:
        app.logger.exception("Buka kembali periode gagal")
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.get("/api/bima-kpro-report/bima-status")
def bima_download_status_api():
    info = bot.bima_download_health()
    if postgres_store and postgres_store.is_read_enabled():
        jobs = postgres_store.fetch_latest_integration_jobs(["WFM_DOWNLOAD_MANUAL"], limit=1)
        if jobs:
            job = jobs[0]
            info["web_sync"] = {"id": job["id"], "status": job["status"]}
    response = jsonify(info)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.post("/api/bima-kpro-report/sync")
def enqueue_bima_kpro_manual_sync():
    if postgres_store is None or not postgres_store.is_write_enabled():
        return jsonify({"ok": False, "error": "Database/antrean belum aktif"}), 503
    source = str(request.form.get("source") or "ALL").strip().upper()
    if source not in {"BIMA", "KPRO", "ALL"}:
        return jsonify({"ok": False, "error": "Sumber tidak valid"}), 400
    actor = str(session.get("web_username") or WEB_APPROVAL_ACTOR)
    start, end = bot.reporting_sync_date_range(bot.KPRO_DEFAULT_DATE_START)
    jobs = []
    if source in {"BIMA", "ALL"}:
        jobs.append(postgres_store.enqueue_integration_job({
            "job_type": "WFM_DOWNLOAD_MANUAL", "priority": 20, "dedupe_key": "WFM_DOWNLOAD_MANUAL",
            "requested_by": actor, "max_attempts": 2,
            "payload": {"source": "MANUAL_WEB", "date_start": start, "date_end": end, "followup_kpro": source == "ALL"},
        }))
    if source == "KPRO":
        jobs.append(postgres_store.enqueue_integration_job({
            "job_type": bot.KPRO_REMOTE_WORKER_JOB_TYPE, "priority": 20, "dedupe_key": "KPRO_ENDSTATE_MANUAL",
            "requested_by": actor, "max_attempts": 2,
            "payload": {
                "source": "MANUAL_WEB", "date_start": start, "date_end": end,
                "target_chat_ids": [], "send_file_to_telegram": False, "capture_report": False,
                "territory": bot.KPRO_DEFAULT_TERRITORY, "area": bot.KPRO_DEFAULT_AREA,
                "regional": bot.KPRO_DEFAULT_REGIONAL, "branch": bot.KPRO_DEFAULT_BRANCH,
                "mode": bot.KPRO_DEFAULT_MODE, "transaksi": bot.KPRO_DEFAULT_TRANSAKSI,
                "product": bot.KPRO_DEFAULT_PRODUCT, "reseller": bot.KPRO_DEFAULT_RESELLER,
                "tbg": bot.KPRO_DEFAULT_TBG, "homepassid": bot.KPRO_DEFAULT_HOMEPASSID,
            },
        }))
    return jsonify({"ok": True, "jobs": jobs, "date_start": start, "date_end": end})


def _filtered_bima_kpro_detail_rows() -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, list[str]]]:
    report, _, _, _, _ = _build_bima_kpro_report_from_args()
    rows = select_bima_kpro_detail_rows(
        report,
        metric=request.args.get("metric", "RE_HI"),
        service_area=request.args.get("service_area", ""),
        sto=request.args.get("sto", ""),
        area=request.args.get("area", ""),
        manja=request.args.get("manja", ""),
        re_period=request.args.get("re_period", ""),
        technician_nik="",
    )
    from popup_assignment import attach_assignments
    attach_assignments(rows)
    selected_nik = request.args.get("technician_nik", "").strip()
    if selected_nik:
        rows = [row for row in rows if selected_nik in row.get("assigned_technician_niks", [])]
    facet_fields = ("source", "service_area", "sto", "final_status", "manja", "crm_order_type", "order_category")
    facets = {field: sorted({str(row.get(field) or "") for row in rows if row.get(field)}) for field in facet_fields}
    exact_fields = set(facet_fields)
    filter_fields = (
        "order_no", "work_order_no", "source", "service_area", "sto", "area", "final_status", "date_created",
        "date_modified", "schedule_date", "manja", "overdue_days", "technician", "field_status", "customer", "crm_order_type", "kendala",
        "suberrorcode", "catatan_teknisi", "measurement", "activity", "engineer_memo", "evidence",
        "order_category", "data_conflicts",
    )
    for field in filter_fields:
        expected = request.args.get(f"filter_{field}", "").strip()
        if not expected:
            continue
        if field in exact_fields:
            rows = [row for row in rows if str(row.get(field) or "").casefold() == expected.casefold()]
        else:
            rows = [row for row in rows if expected.casefold() in str(row.get(field) or "").casefold()]
    search = request.args.get("search", "").strip().casefold()
    if search:
        rows = [row for row in rows if any(search in str(value or "").casefold() for value in row.values())]
    return rows, report, facets


@app.get("/api/bima-kpro-report/re-distribution")
def re_distribution_api():
    from re_distribution import validate_range, fetch_distribution
    try:
        first, last = validate_range(request.args.get("start", ""), request.args.get("end", ""))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    try:
        result = jsonify(fetch_distribution(postgres_store, first, last))
        result.headers["Cache-Control"] = "private, no-store"
        return result
    except Exception:
        app.logger.warning("RE distribution aggregate unavailable", exc_info=True)
        return jsonify(error="Agregat RE belum tersedia. Silakan coba lagi."), 503


@app.get("/api/bima-kpro-report/re-distribution/details")
def re_distribution_details_api():
    from re_distribution import validate_range, fetch_details, detail_conditions
    try:
        first,last=validate_range(request.args.get("start", ""),request.args.get("end", ""))
        metric=request.args.get("metric", "RE").upper()
        area=request.args.get("sa", "").strip();sto=request.args.get("sto", "").strip()
        flag=request.args.get("flag", "").strip();search=request.args.get("q", "").strip()
        page=max(1,min(int(request.args.get("page", "1")),2000))
        detail_conditions(first,last,metric,area,sto,flag,search)
    except ValueError as exc:
        return jsonify(error=str(exc)),400
    try:
        result=jsonify(fetch_details(postgres_store,first,last,metric,area,sto,flag,search,page))
        result.headers["Cache-Control"]="private, no-store"
        return result
    except Exception:
        app.logger.warning("RE distribution details unavailable",exc_info=True)
        return jsonify(error="Rincian WO belum tersedia. Silakan coba lagi."),503


@app.route("/api/bima-kpro-report/details")
def bima_kpro_report_details_api():
    def multi_values(name: str, default: str) -> list[str]:
        values = [value.strip() for value in request.args.getlist(name) if value.strip()]
        return values or [default]

    try:
        if request.args.get('report_snapshot'):
            raise LookupError('Pinned snapshot uses immutable report details')
        selected_date = parse_selected_date(request.args.get("date"))
        page_number = max(1, int(request.args.get("page", "1") or "1"))
        per_page = max(10, min(100, int(request.args.get("per_page", "10") or "10")))
        canonical_page = postgres_store.fetch_bima_kpro_reporting_details(
            report_date=selected_date,
            metric=request.args.get("metric", "RE_HI"),
            transactions=multi_values("transaction", "NEW SALES"),
            products=multi_values("product", "INDIHOME"),
            crm_order_types=multi_values("crm_order_type", "ALL"),
            order_categories=multi_values("order_category", "ALL"),
            service_area=request.args.get("service_area", ""),
            sto=request.args.get("sto", ""),
            area=request.args.get("area", ""),
            manja=request.args.get("manja", ""),
            re_period=request.args.get("re_period", ""),
            technician_nik=request.args.get("technician_nik", ""),
            search=request.args.get("search", ""),
            column_filters={
                key.removeprefix("filter_"): value
                for key, value in request.args.items()
                if key.startswith("filter_") and str(value).strip()
            },
            page=page_number,
            per_page=per_page,
            sort_key=request.args.get("sort", "date_created"),
            sort_order=request.args.get("order", "desc"),
        )
        if canonical_page is not None:
            canonical_page["report_date"] = selected_date.isoformat()
            canonical_page["query_source"] = "POSTGRESQL_CANONICAL"
            from saldo_report_layout import attach_work_order_ids
            attach_work_order_ids(canonical_page.get("rows", []))
            return jsonify(canonical_page)
    except Exception:
        if not request.args.get('report_snapshot'):
            app.logger.warning("Query canonical gagal; memakai kompatibilitas report lama", exc_info=True)

    rows, report, facets = _filtered_bima_kpro_detail_rows()
    sort_key = request.args.get("sort", "date_created")
    allowed_sort = set(rows[0]) if rows else {"date_created"}
    if sort_key not in allowed_sort:
        sort_key = "date_created"
    reverse = request.args.get("order", "desc").lower() != "asc"
    rows.sort(key=lambda row: str(row.get(sort_key) or ""), reverse=reverse)
    try:
        page_number = max(1, int(request.args.get("page", "1") or "1"))
        per_page = max(10, min(100, int(request.args.get("per_page", "10") or "10")))
    except ValueError:
        page_number, per_page = 1, 10
    total = len(rows)
    page_count = max(1, (total + per_page - 1) // per_page)
    page_number = min(page_number, page_count)
    start = (page_number - 1) * per_page
    return jsonify(
        {
            "rows": rows[start : start + per_page],
            "total": total,
            "page": page_number,
            "page_count": page_count,
            "per_page": per_page,
            "report_date": report["date"].isoformat(),
            "facets": facets,
        }
    )


@app.route("/bima-kpro-report/details.xlsx")
def bima_kpro_report_details_excel():
    from openpyxl import Workbook

    def multi_values(name: str, default: str) -> list[str]:
        values = [value.strip() for value in request.args.getlist(name) if value.strip()]
        return values or [default]

    selected_date = parse_selected_date(request.args.get("date"))
    canonical_page = None
    try:
        if request.args.get('report_snapshot'):
            raise LookupError('Pinned snapshot uses immutable report export')
        canonical_page = postgres_store.fetch_bima_kpro_reporting_details(
            report_date=selected_date,
            metric=request.args.get("metric", "RE_HI"),
            transactions=multi_values("transaction", "NEW SALES"),
            products=multi_values("product", "INDIHOME"),
            crm_order_types=multi_values("crm_order_type", "ALL"),
            order_categories=multi_values("order_category", "ALL"),
            service_area=request.args.get("service_area", ""),
            sto=request.args.get("sto", ""),
            area=request.args.get("area", ""),
            manja=request.args.get("manja", ""),
            re_period=request.args.get("re_period", ""),
            technician_nik=request.args.get("technician_nik", ""),
            search=request.args.get("search", ""),
            column_filters={
                key.removeprefix("filter_"): value
                for key, value in request.args.items()
                if key.startswith("filter_") and str(value).strip()
            },
            page=1,
            per_page=None,
            sort_key=request.args.get("sort", "date_created"),
            sort_order=request.args.get("order", "desc"),
        )
    except Exception:
        if not request.args.get('report_snapshot'):
            app.logger.warning("Export canonical gagal; memakai kompatibilitas report lama", exc_info=True)
    if canonical_page is not None:
        rows = canonical_page["rows"]
        report = {"date": selected_date}
    else:
        rows, report, _ = _filtered_bima_kpro_detail_rows()
    columns = [
        ("order_no", "Canonical Order ID"), ("work_order_no", "WONUM"),
        ("sc_order", "SC Order"), ("track_order", "Track Order"),
        ("source", "Sumber"), ("service_area", "Service Area"), ("sto", "STO"), ("area", "Area"),
        ("final_status", "Final Status"), ("transaction", "Transaksi"), ("product", "Produk"),
        ("crm_order_type", "CRM Order Type"), ("order_prefix", "Prefix Order"),
        ("order_category", "Kategori Order"),
        ("date_created", "Date Created"), ("date_modified", "Date Modified"),
        ("schedule_date", "TGL_MANJA / Booking Date"), ("manja", "Kategori MANJA"),
        ("overdue_days", "Umur Terlambat (hari)"), ("technician", "Teknisi"),
        ("field_status", "STATUS LAPANGAN"),
        ("technician_nik", "NIK Teknisi"), ("customer", "Pelanggan"), ("kendala", "Kendala"),
        ("suberrorcode", "SUBERRORCODE (KPRO)"), ("catatan_teknisi", "CATATAN_TEKNISI (KPRO)"),
        ("measurement", "Measurement"), ("activity", "Description / Aktivitas"),
        ("engineer_memo", "Engineer Memo"), ("evidence", "Evidence"),
        ("data_conflicts", "Perbedaan BIMA-KPRO (BIMA dipakai)"),
    ]
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Detail Order")
    sheet.append([label for _, label in columns])
    for row in rows:
        sheet.append([row.get(key, "") for key, _ in columns])
    output = io.BytesIO()
    workbook.save(output)
    metric = re.sub(r"[^A-Za-z0-9_-]+", "-", request.args.get("metric", "detail"))
    filename = f"BIMA-KPRO-{metric}-{report['date'].isoformat()}.xlsx"
    return Response(
        output.getvalue(),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@app.route("/kpro-analysis")
@app.route("/kpro")
def kpro_analysis_page() -> str:
    page = build_page_context(parse_selected_date(request.args.get("date")))
    today_value = datetime.now(bot.LOCAL_TIMEZONE).strftime("%Y-%m-%d")
    start_default = KPRO_DEFAULT_START_DATE
    end_default = today_value
    try:
        limit = int(request.args.get("limit", "100") or "100")
    except ValueError:
        limit = 100
    try:
        page_number = int(request.args.get("page", "1") or "1")
    except ValueError:
        page_number = 1
    def _selected_values(name: str, fallback: str = "") -> list[str]:
        values = [value.strip() for value in request.args.getlist(name) if value.strip()]
        if not values and fallback:
            values = [value.strip() for value in request.args.getlist(fallback) if value.strip()]
        return values

    def _selected_date(name: str, fallback: str = "", default: str = "") -> list[str]:
        values = _selected_values(name, fallback)
        if values:
            return [values[0]]
        return [default] if default else []

    def _has_any_params(names: tuple[str, ...]) -> bool:
        return any(name in request.args for name in names)

    main_search = request.args.get("main_q", "").strip()
    detail_search = request.args.get("detail_q", request.args.get("q", "")).strip()
    reset_group = request.args.get("reset_group", "").strip().lower()
    main_branch = _selected_values("main_branch")
    main_service_area = _selected_values("main_service_area", "service_area")
    main_sto2 = _selected_values("main_sto2", "sto2")
    main_tgl_re_start = _selected_date("main_tgl_re_start", "tgl_re_start", start_default)
    main_tgl_re_end = _selected_date("main_tgl_re_end", "main_tgl_re", end_default)
    main_validation = _selected_values("main_validation", "validation")
    main_crm_type = _selected_values("main_crm_type")
    daily_branch = _selected_values("daily_branch")
    daily_service_area = _selected_values("daily_service_area")
    daily_sto2 = _selected_values("daily_sto2")
    daily_tgl_re_start = _selected_date("daily_tgl_re_start", "", start_default)
    daily_tgl_re_end = _selected_date("daily_tgl_re_end", "daily_tgl_re", end_default)
    daily_validation = _selected_values("daily_validation")
    daily_crm_type = _selected_values("daily_crm_type")
    detail_branch = _selected_values("detail_branch")
    detail_service_area = _selected_values("detail_service_area")
    detail_sto2 = _selected_values("detail_sto2")
    detail_tgl_re_start = _selected_date("detail_tgl_re_start", "", start_default)
    detail_tgl_re_end = _selected_date("detail_tgl_re_end", "detail_tgl_re", end_default)
    detail_validation = _selected_values("detail_validation")
    detail_crm_type = _selected_values("detail_crm_type")
    kendala_branch = _selected_values("kendala_branch")
    kendala_service_area = _selected_values("kendala_service_area")
    kendala_sto2 = _selected_values("kendala_sto2")
    kendala_validation = _selected_values("kendala_validation") or ["WORKFAIL", "CANCLWORK"]
    kendala_crm_type = _selected_values("kendala_crm_type") or ["NEW SALES"]
    kendala_date = _selected_date("kendala_date", "", today_value)
    daily_params_present = _has_any_params(
        (
            "daily_branch",
            "daily_service_area",
            "daily_sto2",
            "daily_tgl_re",
            "daily_tgl_re_start",
            "daily_tgl_re_end",
            "daily_validation",
            "daily_crm_type",
        )
    )
    detail_params_present = _has_any_params(
        (
            "detail_q",
            "q",
            "detail_branch",
            "detail_service_area",
            "detail_sto2",
            "detail_tgl_re",
            "detail_tgl_re_start",
            "detail_tgl_re_end",
            "detail_validation",
            "detail_crm_type",
            "page",
        )
    )
    # Tabel 3 has its own slicers. Do not inherit the main KPRO filters here,
    # otherwise changing the top section silently changes Daily PS/RE results.
    if not detail_params_present:
        detail_search = main_search
        detail_branch = list(main_branch)
        detail_service_area = list(main_service_area)
        detail_sto2 = list(main_sto2)
        detail_tgl_re_start = list(main_tgl_re_start)
        detail_tgl_re_end = list(main_tgl_re_end)
        detail_validation = list(main_validation)
        detail_crm_type = list(main_crm_type)
    if reset_group == "main":
        main_search = ""
        main_branch = []
        main_service_area = []
        main_sto2 = []
        main_tgl_re_start = [start_default]
        main_tgl_re_end = [end_default]
        main_validation = []
        main_crm_type = []
    elif reset_group == "daily":
        daily_branch = []
        daily_service_area = []
        daily_sto2 = []
        daily_tgl_re_start = [start_default]
        daily_tgl_re_end = [end_default]
        daily_validation = []
        daily_crm_type = []
    elif reset_group == "detail":
        detail_search = ""
        detail_branch = []
        detail_service_area = []
        detail_sto2 = []
        detail_tgl_re_start = [start_default]
        detail_tgl_re_end = [end_default]
        detail_validation = []
        detail_crm_type = []
    elif reset_group == "kendala":
        kendala_branch = []
        kendala_service_area = []
        kendala_sto2 = []
        kendala_validation = ["WORKFAIL", "CANCLWORK"]
        kendala_crm_type = ["NEW SALES"]
        kendala_date = [today_value]
    data_warnings: list[str] = []
    try:
        overview = build_kpro_analysis_web_overview(
            limit=limit,
            page_number=1,
            search=main_search,
            branch=main_branch,
            service_area=main_service_area,
            sto2=main_sto2,
            tgl_re_start=main_tgl_re_start,
            tgl_re_end=main_tgl_re_end,
            validation=main_validation,
            crm_type=main_crm_type,
        )
        if (
            not daily_params_present
            and not main_search
            and daily_branch == main_branch
            and daily_service_area == main_service_area
            and daily_sto2 == main_sto2
            and daily_tgl_re_start == main_tgl_re_start
            and daily_tgl_re_end == main_tgl_re_end
            and daily_validation == main_validation
            and daily_crm_type == main_crm_type
        ):
            daily_overview = overview
        else:
            daily_overview = build_kpro_analysis_web_overview(
                limit=25,
                page_number=1,
                search="",
                branch=daily_branch,
                service_area=daily_service_area,
                sto2=daily_sto2,
                tgl_re_start=daily_tgl_re_start,
                tgl_re_end=daily_tgl_re_end,
                validation=daily_validation,
                crm_type=daily_crm_type,
            )
        if (
            not detail_params_present
            and page_number == 1
            and detail_search == main_search
            and detail_branch == main_branch
            and detail_service_area == main_service_area
            and detail_sto2 == main_sto2
            and detail_tgl_re_start == main_tgl_re_start
            and detail_tgl_re_end == main_tgl_re_end
            and detail_validation == main_validation
            and detail_crm_type == main_crm_type
        ):
            detail_overview = overview
        else:
            detail_overview = build_kpro_analysis_web_overview(
                limit=limit,
                page_number=page_number,
                search=detail_search,
                branch=detail_branch,
                service_area=detail_service_area,
                sto2=detail_sto2,
                tgl_re_start=detail_tgl_re_start,
                tgl_re_end=detail_tgl_re_end,
                validation=detail_validation,
                crm_type=detail_crm_type,
            )
        kendala_overview = postgres_store.fetch_kpro_kendala_overview(
            branch=kendala_branch,
            service_area=kendala_service_area,
            sto2=kendala_sto2,
            validation=kendala_validation,
            crm_type=kendala_crm_type,
            report_date=kendala_date[0] if kendala_date else today_value,
        )
    except Exception as exc:
        app.logger.warning("Analisa KPRO belum tersedia", exc_info=True)
        data_warnings.append(f"Analisa KPRO belum tersedia: {exc}")
        overview = {
            "run": None,
            "summary": {},
            "groups": {},
            "filter_options": {},
            "filters": {
                "branch": main_branch,
                "service_area": main_service_area,
                "sto2": main_sto2,
                "tgl_re": main_tgl_re_end,
                "tgl_re_start": main_tgl_re_start,
                "tgl_re_end": main_tgl_re_end,
                "validation": main_validation,
                "crm_type": main_crm_type,
            },
            "rows": [],
            "total": 0,
            "limit": max(25, min(limit, 500)),
            "page_number": max(1, page_number),
            "search": detail_search,
            "has_previous": False,
            "has_next": False,
            "previous_page": 1,
            "next_page": 1,
            "showing_from": 0,
            "showing_to": 0,
        }
        daily_overview = overview
        detail_overview = overview
        kendala_overview = {
            "summary": {},
            "groups": {"kendala_by_area": []},
            "filters": {
                "branch": kendala_branch,
                "service_area": kendala_service_area,
                "sto2": kendala_sto2,
                "validation": kendala_validation,
                "crm_type": kendala_crm_type,
                "report_date": kendala_date,
            },
        }
    kpro_filter_state = {
        "main": {
            "main_q": [main_search] if main_search else [],
            "main_branch": main_branch,
            "main_service_area": main_service_area,
            "main_sto2": main_sto2,
            "main_validation": main_validation,
            "main_crm_type": main_crm_type,
            "main_tgl_re_start": main_tgl_re_start,
            "main_tgl_re_end": main_tgl_re_end,
        },
        "daily": {
            "daily_branch": daily_branch,
            "daily_service_area": daily_service_area,
            "daily_sto2": daily_sto2,
            "daily_validation": daily_validation,
            "daily_crm_type": daily_crm_type,
            "daily_tgl_re_start": daily_tgl_re_start,
            "daily_tgl_re_end": daily_tgl_re_end,
        },
        "detail": {
            "detail_q": [detail_search] if detail_search else [],
            "detail_branch": detail_branch,
            "detail_service_area": detail_service_area,
            "detail_sto2": detail_sto2,
            "detail_validation": detail_validation,
            "detail_crm_type": detail_crm_type,
            "detail_tgl_re_start": detail_tgl_re_start,
            "detail_tgl_re_end": detail_tgl_re_end,
        },
        "kendala": {
            "kendala_branch": kendala_branch,
            "kendala_service_area": kendala_service_area,
            "kendala_sto2": kendala_sto2,
            "kendala_validation": kendala_validation,
            "kendala_crm_type": kendala_crm_type,
            "kendala_date": kendala_date,
        },
    }
    return render_template(
        "kpro_analysis.html",
        **page,
        kpro_overview=overview,
        daily_overview=daily_overview,
        detail_overview=detail_overview,
        kendala_overview=kendala_overview,
        data_warnings=data_warnings,
        kpro_filter_state=kpro_filter_state,
        kpro_default_start_date=start_default,
        kpro_default_end_date=end_default,
    )


def _normalize_dispatch_service_area(value: Any) -> str:
    """Normalize known source spelling variants without hiding unknown areas."""
    text = " ".join(str(value or "").strip().upper().split())
    compact = text.replace(" ", "")
    if compact == "SAMUARATAWEH":
        return "SA MUARA TEWEH"
    return text


def _reconcile_dispatch_technicians(row: dict[str, Any]) -> dict[str, str]:
    """Keep assignment ownership separate from the technician recorded by BIMA/KPRO."""
    assigned_nik = str(row.get("main_technician_nik") or "").strip()
    assigned_name = str(row.get("main_technician_name") or "").strip()
    partner_nik = str(row.get("partner_technician_nik") or "").strip()
    partner_name = str(row.get("partner_technician_name") or "").strip()
    actual_nik = str(row.get("canonical_technician_nik") or "").strip()
    actual_name = str(row.get("canonical_technician_name") or "").strip()

    if not actual_nik:
        status = "TEKNISI BELUM TERIDENTIFIKASI"
    elif assigned_nik and actual_nik == assigned_nik:
        status = "SESUAI"
    elif partner_nik and actual_nik == partner_nik:
        status = "SELESAI OLEH TIM"
    elif assigned_nik:
        status = "BERBEDA TEKNISI"
    else:
        status = "TANPA ASSIGNMENT"
    return {
        "assigned_nik": assigned_nik,
        "assigned_name": assigned_name or "BELUM ASSIGN",
        "partner_nik": partner_nik,
        "partner_name": partner_name,
        "actual_nik": actual_nik,
        "actual_name": actual_name or "TEKNISI BELUM TERIDENTIFIKASI",
        "status": status,
        "assignment_display_status": "CLOSED_BY_OTHER" if status == "BERBEDA TEKNISI" else str(row.get("assignment_status") or "UNASSIGNED"),
    }


DISPATCH_FINAL_STATUS_CLASSES = {
    "STARTWORK": "status-startwork",
    "CONTWORK": "status-contwork",
    "WAPPR": "status-wappr",
    "VALSTART": "status-valstart",
    "VALCOMP": "status-valcomp",
    "ACTCOMP": "status-actcomp",
    "INSTCOMP": "status-instcomp",
    "DEINSTCOMP": "status-deinstcomp",
    "COMPLETE": "status-complete",
    "COMPWORK": "status-compwork",
    "CANCLWORK": "status-canclwork",
    "WORKFAIL": "status-workfail",
}


def dispatch_final_status_class(value: Any) -> str:
    normalized = str(value or "").strip().upper()
    return DISPATCH_FINAL_STATUS_CLASSES.get(normalized, "status-unknown")

@app.route("/work-orders")
@app.route("/dispatch")
def work_orders_page(_context_only=False) -> str:
    page = build_page_context(parse_selected_date(request.args.get("date")))
    selected_ps_date = page["selected_date_value"]
    search = request.args.get("q", "").strip()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()
    branch = [value.strip() for value in request.args.getlist("branch") if value.strip()]
    service_area = [value.strip() for value in request.args.getlist("service_area") if value.strip()]
    sto2 = [value.strip() for value in request.args.getlist("sto2") if value.strip()]
    assignment_status = [value.strip() for value in request.args.getlist("assignment_status") if value.strip()]
    final_status = [value.strip() for value in request.args.getlist("final_status") if value.strip()]
    order_prefix = [value.strip() for value in request.args.getlist("order_prefix") if value.strip()]
    product = [value.strip() for value in request.args.getlist("product") if value.strip()]
    order_category = [value.strip() for value in request.args.getlist("order_category") if value.strip()]
    crm_order_type = [value.strip() for value in request.args.getlist("crm_order_type") if value.strip()]
    technician_id = request.args.get("technician_id", "").strip()
    dispatch_group = request.args.get("dispatch_group", "").strip().upper()
    if dispatch_group not in CATEGORIES:
        dispatch_group = ""
    try:
        limit = max(10, min(int(request.args.get("limit", "100") or "100"), 500))
    except ValueError:
        limit = 100
    try:
        page_number = max(1, int(request.args.get("page", "1") or "1"))
    except ValueError:
        page_number = 1
    offset = 0
    warnings: list[str] = []
    try:
        work_orders = postgres_store.fetch_work_orders(
            search=search,
            active_queue_only=not bool(search),
            start_date=start_date,
            end_date=end_date,
            branch=branch,
            service_area=service_area,
            sto2=sto2,
            assignment_status=assignment_status,
            final_status=final_status,
            order_prefix=order_prefix,
            product=product,
            order_category=order_category,
            crm_order_type=crm_order_type,
            technician_id=int(technician_id) if technician_id.isdigit() else None,
            limit=None,
            offset=offset,
        )
        filter_options = postgres_store.fetch_work_order_filter_options()
        ps_work_orders = postgres_store.fetch_work_orders(
            search=search,
            start_date=start_date,
            end_date=end_date,
            branch=branch,
            service_area=service_area,
            sto2=sto2,
            final_status="COMPWORK",
            assignment_status=assignment_status,
            technician_id=int(technician_id) if technician_id.isdigit() else None,
            order_prefix=order_prefix or ["AO", "MO", "PDA", "SC"],
            product=product,
            order_category=order_category,
            crm_order_type=crm_order_type,
            active_queue_only=False,
            date_basis="PS",
            ps_date=None if start_date or end_date else selected_ps_date,
            limit=None,
            offset=0,
        )
        technicians = postgres_store.fetch_active_technicians()
    except Exception as exc:
        app.logger.warning("Work order queue belum tersedia", exc_info=True)
        warnings.append(f"Work order queue belum tersedia: {exc}")
        work_orders = {"rows": [], "total": 0, "summary": {}, "limit": limit, "offset": offset}
        filter_options = {}
        progress_by_flag = []
        progress_by_sa_sto = []
        progress_by_sa_sto_category = []
        ps_by_technician = []
        ps_work_orders = {"rows": []}
        technicians = []
    # Derive every visible total from the same complete, deduplicated population.
    search_results = list(work_orders.get("rows") or []) if search else []
    if dispatch_group:
        search_results = [r for r in search_results if classify_order(r) == dispatch_group]
    all_active = [r for r in work_orders.get("rows") or []
                  if not search or str(r.get("kpro_status") or "").upper() == "STARTWORK"]
    all_completed = [r for r in ps_work_orders.get("rows") or []
                     if _normalize_dispatch_service_area(r.get("service_area")) in {"SA PALANGKARAYA", "SA MUARA TEWEH"}]
    if final_status and "COMPWORK" not in final_status:
        all_completed = []
    card_snapshot = summarize_dispatch(all_active, all_completed)
    snapshot = summarize_dispatch(
        [r for r in all_active if not dispatch_group or classify_order(r) == dispatch_group],
        [r for r in all_completed if not dispatch_group or classify_order(r) == dispatch_group],
    )
    work_orders.update(rows=snapshot["active"], total=len(snapshot["active"]), summary=snapshot["summary"])
    ps_work_orders.update(rows=snapshot["completed"], total=len(snapshot["completed"]))
    progress_by_flag = [dict(saldo_active=len(snapshot["active"]))]
    progress_by_sa_sto = snapshot["sto"]
    progress_by_sa_sto_category = snapshot["categories"]
    ps_by_technician = snapshot["technicians"]
    total = int(work_orders.get("total") or 0)
    roadmap_saldo = sum(int(row.get("saldo_active") or 0) for row in progress_by_flag)
    work_orders.setdefault("summary", {})["ps_today"] = int(ps_work_orders.get("total") or 0)

    metric_keys = (
        "saldo", "unassigned", "assigned", "accepted", "otw",
        "on_site", "in_progress", "kendala", "done_ahr", "ps",
    )
    sa_progress_sections: list[dict[str, Any]] = []
    branch_total = {key: 0 for key in metric_keys}
    for section_service_area in ("SA PALANGKARAYA", "SA MUARA TEWEH"):
        sto_rows = [row for row in progress_by_sa_sto if row.get("service_area") == section_service_area]
        for sto_row in sto_rows:
            sto_row["categories"] = [
                row for row in progress_by_sa_sto_category
                if row.get("service_area") == section_service_area and row.get("sto") == sto_row.get("sto")
            ]
        subtotal = {key: sum(int(row.get(key) or 0) for row in sto_rows) for key in metric_keys}
        for key in metric_keys:
            branch_total[key] += subtotal[key]
        sa_progress_sections.append(
            {"service_area": section_service_area, "rows": sto_rows, "total": subtotal}
        )

    ps_lookup = {
        (_normalize_dispatch_service_area(row.get("service_area")), str(row.get("technician_nik") or "")): int(row.get("ps") or 0)
        for row in ps_by_technician
    }
    now_local = datetime.now(bot.LOCAL_TIMEZONE)
    active_rows = work_orders.get("rows") or []
    ps_rows = ps_work_orders.get("rows") or []
    monitoring_rows = [*active_rows, *ps_rows]
    for row in monitoring_rows:
        row["dispatch_category"] = classify_order(row)
        row["service_area"] = _normalize_dispatch_service_area(row.get("service_area"))
        manja_value = row.get("booking_date") or row.get("tgl_manja") or row.get("target_date")
        manja_date = manja_value.date() if isinstance(manja_value, datetime) else manja_value
        if isinstance(manja_date, date):
            day_gap = (manja_date - now_local.date()).days
            row["manja_label"] = "H-" if day_gap < 0 else ("HI" if day_gap == 0 else f"H+{day_gap}")
        else:
            row["manja_label"] = ""
        row["manja_display"] = (
            manja_value.strftime("%d/%m/%Y %H:%M")
            if isinstance(manja_value, datetime)
            else (manja_value.strftime("%d/%m/%Y") if isinstance(manja_value, date) else "—")
        )
        updated_value = row.get("status_updated_at") or row.get("assigned_at")
        if isinstance(updated_value, datetime):
            if updated_value.tzinfo is None:
                updated_value = updated_value.replace(tzinfo=bot.LOCAL_TIMEZONE)
            elapsed_seconds = max(0, int((now_local - updated_value.astimezone(bot.LOCAL_TIMEZONE)).total_seconds()))
            hours, remainder = divmod(elapsed_seconds, 3600)
            minutes = remainder // 60
            row["update_display"] = updated_value.astimezone(bot.LOCAL_TIMEZONE).strftime("%H:%M")
            row["duration_display"] = f"{hours:02d}:{minutes:02d}"
        else:
            row["update_display"] = "—"
            row["duration_display"] = "—"
        status_code = str(row.get("assignment_status") or "").upper()
        final_status_code = str(row.get("kpro_status") or "").upper()
        row["final_status_class"] = dispatch_final_status_class(final_status_code)
        row["is_ps_order"] = final_status_code == "COMPWORK"
        row["technician_reconciliation"] = _reconcile_dispatch_technicians(row)
        row["monitoring_status"] = "PS" if row["is_ps_order"] else status_code
        row["is_kendala"] = status_code in {"BLOCKED", "QUEUE", "REJECTED"}
        row["kendala_note"] = (
            row.get("latest_update")
            or row.get("assignment_note")
            or row.get("suberrorcode")
            or row.get("errorcode")
            or "Perlu tindak lanjut Korlap"
        ) if row["is_kendala"] else ""

    # KPI bagian atas harus mengikuti populasi antrean yang sedang difilter.
    # Ringkasan Branch dan individual memakai snapshot serta filter yang sama.
    filtered_summary = work_orders.setdefault("summary", {})
    filtered_rows = work_orders.get("rows") or []
    actionable_statuses = {"ASSIGNED", "ACCEPTED", "OTW", "ON_SITE", "PROGRESS"}
    filtered_summary["due_unassigned"] = sum(
        1
        for row in filtered_rows
        if str(row.get("assignment_status") or "UNASSIGNED").upper() == "UNASSIGNED"
        and str(row.get("manja_label") or "") in {"H-", "HI"}
    )
    filtered_summary["stale_progress"] = sum(
        1
        for row in filtered_rows
        if str(row.get("assignment_status") or "").upper() in actionable_statuses
        and isinstance(row.get("status_updated_at") or row.get("assigned_at"), datetime)
        and (
            now_local
            - (
                (row.get("status_updated_at") or row.get("assigned_at")).replace(tzinfo=bot.LOCAL_TIMEZONE)
                if (row.get("status_updated_at") or row.get("assigned_at")).tzinfo is None
                else (row.get("status_updated_at") or row.get("assigned_at")).astimezone(bot.LOCAL_TIMEZONE)
            )
        ).total_seconds() >= 7200
    )
    filtered_summary["done_waiting_ps"] = int(filtered_summary.get("ahr_done") or 0)
    filtered_summary["coverage_pct"] = round(
        ((total - int(filtered_summary.get("unassigned") or 0)) / total * 100.0) if total else 0.0,
        1,
    )
    active_filter_count = sum(
        bool(value)
        for value in (
            search, start_date, end_date, branch, service_area, sto2,
            assignment_status, final_status, order_prefix, product,
            order_category, crm_order_type, technician_id, dispatch_group,
        )
    )

    # Orders with no active technician are operationally different from a
    # technician's progress.  Keep them in their own table and exclude them
    # from the individual-technician hierarchy.
    unassigned_rows = [
        row for row in active_rows
        if str(row.get("assignment_status") or "UNASSIGNED").upper() == "UNASSIGNED"
    ]
    individual_monitoring_rows = [
        row for row in monitoring_rows
        if row.get("is_ps_order") or str(row.get("assignment_status") or "UNASSIGNED").upper() != "UNASSIGNED"
    ]

    individual_sections: list[dict[str, Any]] = []
    for section_service_area in ("SA PALANGKARAYA", "SA MUARA TEWEH"):
        groups: dict[str, dict[str, Any]] = {}
        for row in individual_monitoring_rows:
            if row.get("service_area") != section_service_area:
                continue
            nik = str(
                (
                    row.get("canonical_technician_nik")
                    if row.get("is_ps_order")
                    else row.get("main_technician_nik")
                )
                or ""
            )
            name = str(
                (
                    row.get("canonical_technician_name")
                    if row.get("is_ps_order")
                    else row.get("main_technician_name")
                )
                or "BELUM ASSIGN"
            )
            if row.get("is_ps_order"):
                key = f"TECH:{nik}" if nik else "PS:UNIDENTIFIED"
                if not nik:
                    name = "TEKNISI BELUM TERIDENTIFIKASI"
            else:
                key = f"TECH:{nik}" if nik else "ACTIVE:UNASSIGNED"
            group = groups.setdefault(
                key,
                {
                    "nik": nik,
                    "name": name,
                    "orders": [],
                    "ps": 0,
                    "active_count": 0,
                    "partner_names": [],
                },
            )
            group["orders"].append(row)
            if row.get("is_ps_order"):
                group["ps"] += 1
            else:
                group["active_count"] += 1
            partner_name = str(row.get("partner_technician_name") or "").strip()
            if partner_name and partner_name not in group["partner_names"]:
                group["partner_names"].append(partner_name)
        for (ps_sa, nik), ps_count in ps_lookup.items():
            ps_key = f"TECH:{nik}" if nik else "PS:UNIDENTIFIED"
            if ps_sa != section_service_area or ps_key in groups:
                continue
            ps_row = next(
                (
                    item for item in ps_by_technician
                    if item.get("service_area") == section_service_area and str(item.get("technician_nik") or "") == nik
                ),
                {},
            )
            groups[ps_key] = {
                "nik": nik,
                "name": str(ps_row.get("technician_name") or nik or "TEKNISI BELUM TERIDENTIFIKASI"),
                "orders": [],
                "ps": ps_count,
                "active_count": 0,
                "partner_names": [],
            }
        for group in groups.values():
            group["orders"].sort(
                key=lambda row: (
                    not bool(row.get("is_ps_order")),
                    str(row.get("update_display") or ""),
                )
            )
        ordered_groups = sorted(
            groups.values(),
            key=lambda item: (
                item["name"] == "BELUM ASSIGN",
                -int(item.get("ps") or 0),
                -int(item.get("active_count") or 0),
                item["name"],
            ),
        )
        individual_sections.append({"service_area": section_service_area, "technicians": ordered_groups})

    individual_ps_total = sum(
        int(tech.get("ps") or 0)
        for section in individual_sections
        for tech in section.get("technicians", [])
    )
    expected_ps_total = int(branch_total.get("ps") or 0)

    from dispatch_compact import enrich_sections, scheduled_kpis
    technician_kpis = {"available":False,"date":selected_ps_date,"scheduled":0,"no_wo":[],"no_ps":[]}
    try:
        schedule_day = (parse_selected_date(selected_ps_date) or now_local).date()
        schedules = postgres_store.fetch_jadwal_kehadiran_for_month(schedule_day.year, schedule_day.month)
        enrich_sections(individual_sections, technicians, schedules, schedule_day, service_area, sto2,
                        include_idle=not any((search, technician_id, assignment_status, final_status,
                                              order_prefix, product, order_category, crm_order_type, dispatch_group)))
        # These two roster KPIs describe real workload across categories/statuses,
        # not apparent idle caused by a narrowed order filter.
        if any((search,start_date,end_date,service_area,sto2,assignment_status,final_status,order_prefix,product,order_category,crm_order_type,technician_id)):
            roster_active=postgres_store.fetch_work_orders(service_area=["SA PALANGKARAYA","SA MUARA TEWEH"],limit=None,offset=0).get("rows",[])
            roster_ps=postgres_store.fetch_work_orders(service_area=["SA PALANGKARAYA","SA MUARA TEWEH"],final_status="COMPWORK",
                order_prefix=["AO","MO","PDA","SC"],active_queue_only=False,date_basis="PS",ps_date=selected_ps_date,limit=None,offset=0).get("rows",[])
        else:
            roster_active=all_active;roster_ps=all_completed
        technician_kpis=scheduled_kpis(technicians,schedules,schedule_day,roster_active,roster_ps,service_area,sto2)
    except Exception:
        app.logger.warning("Jadwal compact dispatch belum tersedia", exc_info=True)
        enrich_sections(individual_sections, technicians, [], (parse_selected_date(selected_ps_date) or now_local).date(), service_area, sto2, include_idle=False)
    for row in monitoring_rows:
        updated = row.get("status_updated_at") or row.get("assigned_at")
        row["dispatch_stale"] = (str(row.get("assignment_status") or "").upper() in actionable_statuses
            and isinstance(updated, datetime)
            and (now_local - (updated.replace(tzinfo=bot.LOCAL_TIMEZONE) if updated.tzinfo is None else updated.astimezone(bot.LOCAL_TIMEZONE))).total_seconds() >= 7200)

    if _context_only:
        return {"individual_sections": individual_sections, "data_warnings": warnings,
                "monitoring_last_update": datetime.now(bot.LOCAL_TIMEZONE).isoformat()}

    return render_template(
        "work_orders.html",
        **page,
        work_orders=work_orders,
        dispatch_search_results=search_results,
        dispatch_group=dispatch_group,
        dispatch_cards=card_snapshot["cards"],
        technician_kpis=technician_kpis,
        filter_options=filter_options,
        progress_by_flag=progress_by_flag,
        sa_progress_sections=sa_progress_sections,
        branch_progress_total=branch_total,
        active_filter_count=active_filter_count,
        individual_sections=individual_sections,
        unassigned_rows=unassigned_rows,
        individual_ps_validation={
            "expected": expected_ps_total,
            "actual": individual_ps_total,
            "difference": individual_ps_total - expected_ps_total,
            "is_aligned": individual_ps_total == expected_ps_total,
        },
        monitoring_last_update=datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
        dispatch_reconciliation={
            "saldo_canonical": roadmap_saldo,
            "queue_total": total,
            "is_aligned": roadmap_saldo == total,
        },
        technicians=technicians,
        data_warnings=warnings,
        filters={
            "q": search,
            "start_date": start_date,
            "end_date": end_date,
            "branch": branch,
            "service_area": service_area,
            "sto2": sto2,
            "assignment_status": assignment_status,
            "final_status": final_status,
            "order_prefix": order_prefix,
            "product": product,
            "order_category": order_category,
            "crm_order_type": crm_order_type,
            "technician_id": technician_id,
            "limit": limit,
        },
        page_number=page_number,
        has_previous=page_number > 1,
        has_next=offset + len(work_orders.get("rows") or []) < total,
    )


@app.route("/work-orders/sync", methods=["POST"])
def work_orders_sync() -> Any:
    try:
        result = postgres_store.sync_work_orders_from_sources()
        flash(
            f"Sync WO selesai: KPRO {result.get('kpro_upserted', 0)} row, "
            f"WFM/BIMA {result.get('wfm_upserted', 0)} row.",
            "success",
        )
        log_web_action("WORK_ORDER_SYNC", "SUCCESS", json.dumps(result, ensure_ascii=False))
    except Exception as exc:
        app.logger.exception("Sync work order gagal")
        flash(f"Sync WO gagal: {str(exc)[:300]}", "error")
        log_web_action("WORK_ORDER_SYNC", "ERROR", str(exc)[:500])
    return redirect(url_for("work_orders_page"))


@app.route("/work-orders/<int:work_order_id>")
def work_order_detail_page(work_order_id: int) -> str:
    page = build_page_context(parse_selected_date(request.args.get("date")))
    detail = postgres_store.get_work_order_detail(work_order_id)
    if not detail:
        abort(404)
    technicians = postgres_store.fetch_active_technicians()
    session.setdefault("release_assignment_csrf", secrets.token_urlsafe(32))
    return render_template(
        "work_order_detail.html",
        **page,
        work_order=detail,
        technicians=technicians,
        release_assignment_csrf=session["release_assignment_csrf"],
        data_warnings=[],
    )


@app.route("/api/bima-kpro-report/<int:work_order_id>/assign", methods=["POST"], endpoint="bima_kpro_report_assign_api")
@app.route("/work-orders/<int:work_order_id>/assign", methods=["POST"])
def work_order_assign(work_order_id: int) -> Any:
    api_request = request.endpoint == "bima_kpro_report_assign_api"
    return_to = str(request.form.get("return_to", "")).strip()
    redirect_target = return_to if return_to.startswith("/dispatch") and not return_to.startswith("//") else url_for("work_order_detail_page", work_order_id=work_order_id)
    detail = postgres_store.get_work_order_detail(work_order_id)
    if not detail:
        abort(404)
    main_technician_id = request.form.get("main_technician_id", "").strip()
    partner_technician_id = request.form.get("partner_technician_id", "").strip()
    notify_telegram = request.form.get("notify_telegram", "").strip() == "1"
    if not main_technician_id.isdigit():
        if api_request:
            return jsonify(ok=False, error="Pilih teknisi utama terlebih dahulu."), 400
        flash("Pilih teknisi utama terlebih dahulu.", "error")
        return redirect(redirect_target)
    try:
        assignment = postgres_store.create_work_order_assignment(
            work_order_id,
            main_technician_id=int(main_technician_id),
            partner_technician_id=int(partner_technician_id) if partner_technician_id.isdigit() else None,
            assigned_by=WEB_APPROVAL_ACTOR,
            priority=request.form.get("priority", "NORMAL"),
            target_date=request.form.get("target_date", ""),
            note=request.form.get("note", ""),
        )
        notify_result = (
            send_work_order_assignment_notification(int(assignment["id"]))
            if notify_telegram
            else {"sent": 0, "skipped": True}
        )
        group_result = send_work_order_assignment_group_notification(assignment)
        if not notify_telegram:
            flash(
                "WO berhasil di-assign untuk kontrol Admin/Korlap tanpa notifikasi Telegram.",
                "success",
            )
        elif notify_result.get("sent"):
            flash(
                f"WO berhasil di-assign dan dikirim ke {notify_result['sent']} akun Telegram.",
                "success",
            )
        else:
            flash(
                "WO berhasil di-assign, tetapi chat ID teknisi belum tersedia atau Telegram belum bisa dikirimi pesan.",
                "warn",
            )
        if group_result.get("sent"):
            flash(f"WO juga dikirim ke grup topik {group_result['detail']}.", "success")
        elif group_result.get("detail") not in {"Pengiriman grup dinonaktifkan", "Routing topik STO/Area belum tersedia"}:
            flash(f"Assignment tersimpan, tetapi pengiriman grup gagal: {group_result.get('detail')}", "warn")
        log_web_action(
            "WORK_ORDER_ASSIGN",
            "SUCCESS",
            f"work_order_id={work_order_id}; assignment_id={assignment['id']}; "
            f"notify_telegram={int(notify_telegram)}; sent={notify_result.get('sent', 0)}; "
            f"group_sent={int(bool(group_result.get('sent')))}; group={group_result.get('detail', '')}",
        )
        if api_request:
            return jsonify(ok=True, assignment_id=assignment["id"], telegram_sent=notify_result.get("sent", 0), group_sent=bool(group_result.get("sent")), group_detail=group_result.get("detail", ""))
    except Exception as exc:
        app.logger.exception("Assign work order gagal")
        flash(f"Assign WO gagal: {str(exc)[:300]}", "error")
        log_web_action("WORK_ORDER_ASSIGN", "ERROR", str(exc)[:500])
        if api_request:
            return jsonify(ok=False, error="Assignment gagal disimpan. Periksa log server."), 500
    return redirect(redirect_target)


def send_work_order_release_notification(assignment: dict[str, Any]) -> dict[str, Any]:
    recipients = list(dict.fromkeys(str(assignment.get(key) or "").strip() for key in (
        "main_technician_chat_id", "partner_technician_chat_id")))
    recipients = [chat for chat in recipients if chat]
    result = {"sent": 0, "failed": 0, "recipients": len(recipients)}
    message = (
        "🔓 <b>ASSIGNMENT DILEPAS</b>\n"
        f"<pre>WO : {html.escape(str(assignment.get('wonum') or '-'))}\n"
        f"AO : {html.escape(str(assignment.get('sc_order') or '-'))}</pre>\n"
        f"Teknisi: {html.escape(str(assignment.get('main_technician_name') or '-'))}\n"
        f"Partner: {html.escape(str(assignment.get('partner_technician_name') or '-'))}\n"
        f"Alasan: {html.escape(assignment['release_reason'])}\n"
        f"Oleh: {html.escape(assignment['released_by'])}\n\n"
        "Penugasan tim dibatalkan. Order kembali ke antrean belum di-assign. "
        "Tombol progres pada pesan assignment lama tidak berlaku. Status BIMA/KPRO tidak berubah."
    )

    async def notify(telegram_bot: TelegramBot) -> None:
        for chat_id in recipients:
            try:
                await telegram_bot.send_message(chat_id=chat_id, text=message, parse_mode="HTML")
                result["sent"] += 1
            except Exception:
                result["failed"] += 1
                app.logger.exception("Notifikasi release assignment %s gagal", assignment["id"])

    run_telegram_task(notify)
    return result


@app.route("/api/bima-kpro-report/<int:work_order_id>/release", methods=["POST"], endpoint="work_order_release_api")
@app.route("/work-orders/<int:work_order_id>/release", methods=["POST"])
def work_order_release(work_order_id: int) -> Any:
    api_request = request.endpoint == "work_order_release_api"
    # This panel uses one shared Admin/Korlap login; never allow anonymous release,
    # including installations where the general web login switch is disabled.
    if session.get("web_authenticated") is not True or session.get("web_username") != WEB_LOGIN_USERNAME:
        abort(403)
    token = str(session.get("release_assignment_csrf") or "")
    if not token or not secrets.compare_digest(token, request.form.get("csrf_token", "")):
        abort(403)
    assignment_id = request.form.get("assignment_id", "")
    if not assignment_id.isdigit() or request.form.get("confirm_release") != "1":
        if api_request:
            return jsonify(ok=False,error="Konfirmasi pelepasan assignment diperlukan."),400
        flash("Konfirmasi pelepasan assignment diperlukan.", "error")
        return redirect(url_for("work_order_detail_page", work_order_id=work_order_id))
    try:
        assignment = postgres_store.release_work_order_assignment(
            work_order_id, assignment_id=int(assignment_id),
            reason=request.form.get("reason", ""), actor=str(session["web_username"]),
        )
    except (ValueError, RuntimeError) as exc:
        if api_request:
            return jsonify(ok=False,error=str(exc)),409
        flash(str(exc), "error")
    else:
        # Notification errors must not imply that a committed release failed.
        try:
            result = send_work_order_release_notification(assignment)
        except Exception:
            app.logger.exception("Telegram release assignment gagal")
            result = {"sent": 0, "failed": 1, "recipients": 0}
        flash(f"Assignment tim dilepas; order kembali belum di-assign. Notifikasi Telegram: {result['sent']} akun.", "success")
        if result["failed"] or not assignment.get("main_technician_chat_id") or (assignment.get("partner_technician_id") and not assignment.get("partner_technician_chat_id")):
            flash("Sebagian teknisi belum menerima notifikasi Telegram. Periksa chat ID/koneksi dan informasikan pelepasan kepada tim.", "warn")
        log_web_action("WORK_ORDER_RELEASE", "SUCCESS", f"work_order_id={work_order_id}; assignment_id={assignment_id}; notify={result}")
        if api_request:
            return jsonify(ok=True,status="RELEASED",telegram_sent=result["sent"],telegram_failed=result["failed"])
    return redirect(url_for("work_order_detail_page", work_order_id=work_order_id))


@app.route("/work-orders/<int:work_order_id>/update", methods=["POST"])
def work_order_admin_update(work_order_id: int) -> Any:
    detail = postgres_store.get_work_order_detail(work_order_id)
    assignment = (detail or {}).get("active_assignment") or {}
    status_code = request.form.get("status_code", "").strip().upper()
    return_to = str(request.form.get("return_to", "")).strip()
    redirect_target = return_to if return_to.startswith("/dispatch") and not return_to.startswith("//") else url_for("work_order_detail_page", work_order_id=work_order_id)
    allowed = {"PROGRESS", "AHR_DONE", "BLOCKED"}
    if not assignment:
        flash("Order belum memiliki assignment aktif.", "error")
    elif status_code not in allowed:
        flash("Status real teknisi tidak valid.", "error")
    else:
        try:
            postgres_store.insert_work_order_update(
                int(assignment["id"]),
                status_code=status_code,
                note=request.form.get("note", ""),
                raw_payload={"source": "web_admin", "actor": WEB_APPROVAL_ACTOR},
            )
            flash(f"Status real teknisi diperbarui menjadi {status_code}.", "success")
            log_web_action(
                "WORK_ORDER_ADMIN_UPDATE",
                "SUCCESS",
                f"work_order_id={work_order_id}; assignment_id={assignment['id']}; status={status_code}",
            )
        except Exception as exc:
            app.logger.exception("Update status real WO gagal")
            flash(f"Update status gagal: {str(exc)[:300]}", "error")
    return redirect(redirect_target)


@app.route("/ai", methods=["GET", "POST"])
def ai_page() -> str:
    page = build_page_context(parse_selected_date(request.values.get("date")))
    query = request.values.get("q", "").strip()
    reset_requested = request.values.get("reset", "").strip() == "1"
    result_html: Markup | None = None
    error_message = ""
    conversation_key = session.get("ai_conversation_key")
    if not conversation_key:
        conversation_key = f"web:{secrets.token_hex(12)}"
        session["ai_conversation_key"] = conversation_key

    if reset_requested:
        bot.clear_ai_conversation(conversation_key)
        session["ai_chat_history"] = []
        WEB_AI_UPLOAD_CONTEXTS.pop(conversation_key, None)
        query = ""
        result_html = Markup(
            f"{bot.report_title('♻️ SESI AI WEB DIRESET')}\n\n{bot.REPORT_SEPARATOR}\nSekarang kamu bisa mulai obrolan baru."
        )

    uploaded_file = request.files.get("attachment")
    if uploaded_file and str(getattr(uploaded_file, "filename", "") or "").strip():
        extracted_text = extract_uploaded_file_text(uploaded_file)
        if extracted_text:
            docs = WEB_AI_UPLOAD_CONTEXTS.setdefault(conversation_key, [])
            docs.append(
                {
                    "name": uploaded_file.filename,
                    "text": extracted_text,
                }
            )
            docs[:] = docs[-3:]
            append_ai_chat_message("assistant", f"Dokumen upload masuk ke konteks AI: {uploaded_file.filename}")
        else:
            error_message = "File belum bisa dibaca. Gunakan TXT, MD, CSV, JSON, LOG, atau PDF yang teksnya bisa diekstrak."

    if query and not reset_requested:
        try:
            append_ai_chat_message("user", query)
            ai_result = bot.build_ai_response(
                query,
                conversation_key=conversation_key,
                extra_context=get_web_upload_context(conversation_key),
            )
            append_ai_chat_message("assistant", bot.strip_html_report(ai_result))
            result_html = Markup(ai_result)
        except Exception as exc:
            error_message = str(exc)
    return render_template(
        "ai.html",
        **page,
        query=query,
        result_html=result_html,
        error_message=error_message,
        examples=AI_EXAMPLES,
        chat_history=session.get("ai_chat_history", []),
        uploaded_docs=WEB_AI_UPLOAD_CONTEXTS.get(conversation_key, []),
    )


@app.route("/health")
def health():
    database = {"ok": False, "configured": False}
    if postgres_store is not None:
        try:
            database = postgres_store.health_check()
        except Exception as exc:
            database = {"ok": False, "configured": True, "error": str(exc)}

    google_sheets: dict[str, Any] = {
        "optional": True,
        "read_fallback_enabled": bot.GSHEET_READ_FALLBACK_ENABLED,
        "write_backup_enabled": bot.GSHEET_WRITE_BACKUP_ENABLED,
        "checked": False,
        "ok": None,
    }
    if request.args.get("check_google") == "1":
        try:
            bot.get_google_worksheet(bot.WORKSHEET_NAME)
            google_sheets.update({"checked": True, "ok": True})
        except Exception as exc:
            google_sheets.update({"checked": True, "ok": False, "error": str(exc)})

    payload = {
        "status": "ok",
        "timestamp": datetime.now(bot.LOCAL_TIMEZONE).isoformat(),
        "app": "ok",
        "database": database,
        "google_sheets": google_sheets,
        "bot_config": {
            "telegram_token_configured": bool(bot.TOKEN),
            "group_chat_configured": bool(bot.GROUP_CHAT_ID),
            "owner_chat_configured": bool(bot.OWNER_CHAT_ID),
        },
    }
    status_code = 200 if database.get("ok") else 503
    return jsonify(payload), status_code


if postgres_store is not None:
    WEB_PUBLIC_ENDPOINTS.update(init_kpro_worker_api(app, bot, postgres_store))
    WEB_PUBLIC_ENDPOINTS.update(init_ffg_worker_api(app, postgres_store))
    from kegiatan_app import register as register_kegiatan_app
    WEB_PUBLIC_ENDPOINTS.update(register_kegiatan_app(app, bot))
    from technician_evaluation_web import register as register_technician_evaluation
    WEB_PUBLIC_ENDPOINTS.update(register_technician_evaluation(app, bot))
    from manual_productivity_web import register as register_manual_productivity
    WEB_PUBLIC_ENDPOINTS.update(register_manual_productivity(app,bot))
    from mapping_review_web import register as register_mapping_review
    WEB_PUBLIC_ENDPOINTS.update(register_mapping_review(app, bot, postgres_store))
    from bima_hybrid_web import register as register_bima_hybrid
    register_bima_hybrid(app, postgres_store)

# BEGIN ONT EXISTING SITE - feature flags OFF by default
if postgres_store is not None:
    try:
        from ont_mission.integration import install as install_ont_existing
        install_ont_existing(app, postgres_store, os.environ)
        WEB_PUBLIC_ENDPOINTS.update(app.extensions.get('ont_existing_integration', {}).get('public_endpoints', ()))
    except (ValueError, OSError, ImportError):
        app.logger.warning('ONT disabled: invalid ONT configuration; existing website continues')
# END ONT EXISTING SITE

if __name__ == "__main__":
    app.run(
        host=os.getenv("WEB_HOST", "0.0.0.0"),
        port=int(os.getenv("WEB_PORT", "5000")),
        debug=os.getenv("FLASK_DEBUG", "0") == "1",
    )
