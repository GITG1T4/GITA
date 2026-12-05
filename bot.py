import logging
import os
import random
import time
import re
import io
import json
import base64
import mimetypes
import asyncio
import sys
import threading
import hashlib
import subprocess
from datetime import date, datetime, time as dt_time, timedelta
from html import escape, unescape
from math import ceil
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode
try:
    from zoneinfo import ZoneInfo
except Exception as exc:  # pragma: no cover - best-effort fallback when zoneinfo is unavailable
    ZoneInfo = None
    logging.getLogger(__name__).warning("zoneinfo import failed: %s", exc)

import gspread
import requests
from tactical_attendance_gsheet import sync_tactical_attendance_workbook
from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.service_account import Credentials
from gspread.exceptions import WorksheetNotFound
from gspread.http_client import HTTPClient
from gspread.utils import rowcol_to_a1
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

try:
    from pypdf import PdfReader
except Exception:
    PdfReader = None

try:
    from PIL import (
        Image,
        ImageDraw,
        ImageFilter,
        ImageFont,
        ImageStat,
        ExifTags,
        ImageOps,
        UnidentifiedImageError,
    )
except Exception:
    Image = None
    ImageDraw = None
    ImageFilter = None
    ImageFont = None
    ImageStat = None
    ExifTags = None
    ImageOps = None
    UnidentifiedImageError = Exception

try:
    import pytesseract
except Exception:
    pytesseract = None

from bima_client import BimaLoginSession
from kpro_client import KproEndstateClient, KproLoginSession
from kpro_n8n_bot import create_handler as create_kpro_n8n_login_handler
from kpro_otp_relay import (
    deliver_otp as deliver_kpro_relay_otp,
    extract_otp as extract_kpro_relay_otp,
    forwarded_source_username,
    load_config as load_kpro_otp_relay_config,
    make_session as make_kpro_otp_relay_session,
    session_is_active as kpro_otp_relay_session_is_active,
    utc_now as kpro_otp_relay_utc_now,
    validate_callback_url as validate_kpro_otp_relay_callback_url,
    validate_session_id as validate_kpro_otp_relay_session_id,
)
from tactical_client import TacticalLoginSession, TacticalSummaryClient
from tactical_auto_login import recover as recover_tactical_login
from tactical_monthly import parse_tactical_monthly_presence


logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

load_dotenv(dotenv_path=Path(__file__).with_name(".env"), encoding="utf-8-sig")

try:
    import postgres_store
except Exception as exc:
    postgres_store = None
    logging.getLogger(__name__).warning("Postgres store tidak aktif: %s", exc)


def parse_env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def parse_env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def parse_env_int_tuple(name: str, default: tuple[int, ...]) -> tuple[int, ...]:
    value = os.getenv(name)
    if not value:
        return default

    parsed: list[int] = []
    for item in re.split(r"[,|;]+", value):
        item = item.strip()
        if not item:
            continue
        try:
            parsed.append(int(item))
        except ValueError:
            logger.warning("Nilai %s tidak valid dan dilewati: %s", name, item)
    return tuple(parsed) or default


def parse_env_hour_tuple(name: str, default: tuple[int, ...]) -> tuple[int, ...]:
    value = os.getenv(name)
    if value and value.strip().lower() in {"*", "all", "24", "24h", "nonstop", "non-stop"}:
        return tuple(range(24))
    raw_items = re.split(r"[,|;]+", value) if value else [str(item) for item in default]

    parsed: list[int] = []
    for item in raw_items:
        item = str(item).strip()
        if not item:
            continue
        try:
            hour = int(item)
        except ValueError:
            logger.warning("Jam %s tidak valid dan dilewati: %s", name, item)
            continue
        if hour == 24:
            hour = 0
        if hour < 0 or hour > 23:
            logger.warning("Jam %s di luar rentang 0-23 dan dilewati: %s", name, item)
            continue
        if hour not in parsed:
            parsed.append(hour)

    return tuple(parsed) or tuple(hour % 24 for hour in default)


TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
SPREADSHEET_ID = os.getenv("GOOGLE_SPREADSHEET_ID", "").strip()
SPREADSHEET_NAME = os.getenv("GOOGLE_SPREADSHEET_NAME", "SA PALANGKA").strip() or "SA PALANGKA"
WORKSHEET_NAME = "FORM ABSEN"
DATA_WORKSHEET_NAME = "DATA"
REKAP_WORKSHEET_NAME = "REKAP"
LOG_WORKSHEET_NAME = "LOG"
SBB_WORKSHEET_NAME = "OPS"
LEGACY_SBB_WORKSHEET_NAME = "SBB"
SURAT_TUGAS_WORKSHEET_NAME = "SURAT_TUGAS"
JADWAL_KEHADIRAN_WORKSHEET_NAME = "JADWAL_KEHADIRAN"
OPS_REQUEST_PREFIX = "OPS"
SURAT_TUGAS_REQUEST_PREFIX = "ST"
BOT_ROOT = Path(__file__).resolve().parent
UPLOAD_DIR = Path("uploads")
RESTART_SERVICES_SCRIPT = BOT_ROOT / "scripts" / "restart_services.ps1"
RESTART_SERVICES_LINUX_SCRIPT = BOT_ROOT / "scripts" / "restart_services.sh"
RESTART_BACKEND = os.getenv("RESTART_BACKEND", "auto").strip().lower()
CREDENTIALS_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "credentials.json")
GOOGLE_API_CONNECT_TIMEOUT_SECONDS = min(30, max(3, parse_env_int("GOOGLE_API_CONNECT_TIMEOUT_SECONDS", 10)))
GOOGLE_API_READ_TIMEOUT_SECONDS = min(120, max(10, parse_env_int("GOOGLE_API_READ_TIMEOUT_SECONDS", 45)))
SHEET_RETRY_COUNT = max(1, parse_env_int("SHEET_RETRY_COUNT", 1))
SHEET_RETRY_DELAY_SECONDS = max(0, parse_env_int("SHEET_RETRY_DELAY_SECONDS", 2))
GSHEET_SYNC_RETRY_COUNT = max(1, parse_env_int("GSHEET_SYNC_RETRY_COUNT", 2))
GSHEET_SYNC_RETRY_DELAY_SECONDS = max(0, parse_env_int("GSHEET_SYNC_RETRY_DELAY_SECONDS", 8))
GSHEET_WRITE_RETRY_COUNT = max(1, parse_env_int("GSHEET_WRITE_RETRY_COUNT", 5))
GSHEET_WRITE_RETRY_BASE_DELAY_SECONDS = max(10, parse_env_int("GSHEET_WRITE_RETRY_BASE_DELAY_SECONDS", 65))
GSHEET_WRITE_MIN_INTERVAL_SECONDS = max(0, parse_env_int("GSHEET_WRITE_MIN_INTERVAL_SECONDS", 2))
LOG_SHEET_RETRY_COUNT = max(1, parse_env_int("LOG_SHEET_RETRY_COUNT", 1))
LOG_SHEET_CIRCUIT_BREAK_SECONDS = max(15, parse_env_int("LOG_SHEET_CIRCUIT_BREAK_SECONDS", 90))
LOG_HEADER_CHECK_TTL_SECONDS = max(60, parse_env_int("LOG_HEADER_CHECK_TTL_SECONDS", 3600))
DATA_CONTACT_SYNC_ENABLED = parse_env_bool("DATA_CONTACT_SYNC_ENABLED", True)
BOT_USAGE_LOG_HITS_ENABLED = parse_env_bool("BOT_USAGE_LOG_HITS_ENABLED", False)
LOG_SHEET_WRITE_ENABLED = parse_env_bool("LOG_SHEET_WRITE_ENABLED", True)
DATA_CONTACT_SYNC_TTL_SECONDS = max(60, parse_env_int("DATA_CONTACT_SYNC_TTL_SECONDS", 21600))
DATA_MASTER_CACHE_FILE = Path(os.getenv("DATA_MASTER_CACHE_FILE", "cache/data_master_records.json"))
DATA_MASTER_CACHE_TTL_SECONDS = max(300, parse_env_int("DATA_MASTER_CACHE_TTL_SECONDS", 21600))
FORM_ABSEN_CACHE_FILE = Path(os.getenv("FORM_ABSEN_CACHE_FILE", "cache/form_absen_values.json"))
FORM_ABSEN_CACHE_MAX_ROWS = max(1000, parse_env_int("FORM_ABSEN_CACHE_MAX_ROWS", 10000))
FORM_ABSEN_LIVE_READ_ENABLED = parse_env_bool("FORM_ABSEN_LIVE_READ_ENABLED", True)
FORM_ABSEN_GSHEET_WRITE_ENABLED = parse_env_bool("FORM_ABSEN_GSHEET_WRITE_ENABLED", True)
ALLOW_UNLINKED_ISI_MANUAL_SELECTION = parse_env_bool("ALLOW_UNLINKED_ISI_MANUAL_SELECTION", True)
CACHE_TTL_SECONDS = max(30, parse_env_int("CACHE_TTL_SECONDS", 120))
SHEET_CIRCUIT_BREAK_SECONDS = max(15, parse_env_int("SHEET_CIRCUIT_BREAK_SECONDS", 90))
SHEET_STALE_CACHE_TTL_SECONDS = max(CACHE_TTL_SECONDS, parse_env_int("SHEET_STALE_CACHE_TTL_SECONDS", 900))
GSHEET_READ_FALLBACK_ENABLED = parse_env_bool("GSHEET_READ_FALLBACK_ENABLED", True)
GSHEET_WRITE_BACKUP_ENABLED = parse_env_bool("GSHEET_WRITE_BACKUP_ENABLED", False)
GSHEET_SYNC_NON_BLOCKING = parse_env_bool("GSHEET_SYNC_NON_BLOCKING", True)
OPS_GSHEET_WRITE_BACKUP_ENABLED = parse_env_bool("OPS_GSHEET_WRITE_BACKUP_ENABLED", False)
SURAT_TUGAS_GSHEET_WRITE_BACKUP_ENABLED = parse_env_bool("SURAT_TUGAS_GSHEET_WRITE_BACKUP_ENABLED", False)
INTEGRATION_DB_WRITE_ENABLED = parse_env_bool("INTEGRATION_DB_WRITE_ENABLED", True)
INTEGRATION_DB_ROW_LIMIT = max(0, parse_env_int("INTEGRATION_DB_ROW_LIMIT", 0))
INTEGRATION_DB_REPLACE_LATEST_ENABLED = parse_env_bool("INTEGRATION_DB_REPLACE_LATEST_ENABLED", True)
INTEGRATION_DB_REPLACE_LATEST_INTEGRATIONS = tuple(
    item.strip().upper()
    for item in os.getenv("INTEGRATION_DB_REPLACE_LATEST_INTEGRATIONS", "KPRO,WFM,BIMA").split(",")
    if item.strip()
)
INTEGRATION_DATA_CLEANUP_ENABLED = parse_env_bool("INTEGRATION_DATA_CLEANUP_ENABLED", True)
INTEGRATION_DATA_RETENTION_DAYS = max(0, parse_env_int("INTEGRATION_DATA_RETENTION_DAYS", 2))
INTEGRATION_DATA_KEEP_LATEST_RUNS = max(0, parse_env_int("INTEGRATION_DATA_KEEP_LATEST_RUNS", 2))
INTEGRATION_DATA_CLEANUP_HOUR = min(23, max(0, parse_env_int("INTEGRATION_DATA_CLEANUP_HOUR", 3)))
INTEGRATION_DATA_CLEANUP_INTEGRATIONS = tuple(
    item.strip().upper()
    for item in os.getenv("INTEGRATION_DATA_CLEANUP_INTEGRATIONS", "KPRO,WFM,BIMA").split(",")
    if item.strip()
)
LOCAL_DOWNLOAD_CLEANUP_ENABLED = parse_env_bool("LOCAL_DOWNLOAD_CLEANUP_ENABLED", True)
LOCAL_DOWNLOAD_RETENTION_DAYS = max(0, parse_env_int("LOCAL_DOWNLOAD_RETENTION_DAYS", 1))
LOCAL_DOWNLOAD_CLEANUP_HOUR = min(23, max(0, parse_env_int("LOCAL_DOWNLOAD_CLEANUP_HOUR", 3)))
LOCAL_DOWNLOAD_CLEANUP_DIRS = tuple(
    item.strip()
    for item in os.getenv(
        "LOCAL_DOWNLOAD_CLEANUP_DIRS",
        "downloads/kpro,downloads/wfm,downloads/wfm_login,downloads/kpro_reports",
    ).split(",")
    if item.strip()
)
DB_READ_CIRCUIT_BREAK_SECONDS = max(15, parse_env_int("DB_READ_CIRCUIT_BREAK_SECONDS", 60))
DB_WRITE_CIRCUIT_BREAK_SECONDS = max(15, parse_env_int("DB_WRITE_CIRCUIT_BREAK_SECONDS", 60))
DATA_MASTER_MEMORY_TTL_SECONDS = max(30, parse_env_int("DATA_MASTER_MEMORY_TTL_SECONDS", 300))
LATE_CUTOFF_HOUR = 7
GROUP_CHAT_ID = os.getenv("TELEGRAM_GROUP_CHAT_ID")
OWNER_CHAT_ID = os.getenv("TELEGRAM_OWNER_CHAT_ID")
FFG_COMPLETION_REPORT_ENABLED = parse_env_bool("FFG_COMPLETION_REPORT_ENABLED", True)
FFG_COMPLETION_REPORT_CC = os.getenv(
    "FFG_COMPLETION_REPORT_CC",
    "@AlrasyidS @De_ky @rezaliansyah",
).strip()
FFG_LOS_ALERT_GROUP_CHAT_ID = os.getenv(
    "FFG_LOS_ALERT_GROUP_CHAT_ID", "-1003652585127"
).strip()
FFG_LOS_ALERT_GROUP_THREAD_ID = max(
    0, parse_env_int("FFG_LOS_ALERT_GROUP_THREAD_ID", 0)
)
WORK_ORDER_NEW_NOTIFICATION_ENABLED = parse_env_bool("WORK_ORDER_NEW_NOTIFICATION_ENABLED", False)
WORK_ORDER_NEW_ADMIN_CHAT_IDS = tuple(
    chat_id.strip()
    for chat_id in os.getenv("WORK_ORDER_NEW_ADMIN_CHAT_IDS", "").split(",")
    if chat_id.strip()
)
WORK_ORDER_NEW_ADMIN_LABELS = tuple(
    label.strip()
    for label in os.getenv("WORK_ORDER_NEW_ADMIN_LABELS", "Owner,Fachry,Alrasyid").split(",")
    if label.strip()
)
WORK_ORDER_DECKY_CHAT_ID = os.getenv("WORK_ORDER_DECKY_CHAT_ID", "178398311").strip()
WORK_ORDER_DECKY_STO_CODES = {"PLK", "PYM", "KKN", "KSO", "KRI", "KKP", "PPS"}
WORK_ORDER_NEW_GROUP_CHAT_ID = os.getenv("WORK_ORDER_NEW_GROUP_CHAT_ID", "").strip()
WORK_ORDER_TOPIC_PLK_PYM = parse_env_int("WORK_ORDER_TOPIC_PLK_PYM", 2)
WORK_ORDER_TOPIC_KKN = parse_env_int("WORK_ORDER_TOPIC_KKN", 3)
WORK_ORDER_TOPIC_KRI_KSO = parse_env_int("WORK_ORDER_TOPIC_KRI_KSO", 4)
WORK_ORDER_TOPIC_SAMBA_MANGGU = parse_env_int("WORK_ORDER_TOPIC_SAMBA_MANGGU", 5)
WORK_ORDER_TOPIC_KERENG_PANGI = parse_env_int("WORK_ORDER_TOPIC_KERENG_PANGI", 38552)
WORK_ORDER_NEW_POLL_SECONDS = max(30, parse_env_int("WORK_ORDER_NEW_POLL_SECONDS", 60))
OPS_FULL_REPORT_CHAT_IDS = tuple(
    chat_id.strip()
    for chat_id in os.getenv("OPS_FULL_REPORT_CHAT_IDS", "-4801195617").split(",")
    if chat_id.strip()
)
OPS_LIMITED_REPORT_CHAT_IDS = tuple(
    chat_id.strip()
    for chat_id in os.getenv("OPS_LIMITED_REPORT_CHAT_IDS", "-5142566938").split(",")
    if chat_id.strip()
)
OPS_APPROVER_ROLES = {"HSA", "OSA", "KORLAP"}
OPS_BBM_MAX_PRICE_PER_LITER = 20000
OPS_KM_PER_LITER_RULES = {
    "R2": {"min": 25, "max": 60},
    "R4": {"min": 6, "max": 18},
}
OPS_EDIT_SOFTWARE_MARKERS = {
    "PHOTOSHOP",
    "LIGHTROOM",
    "SNAPSEED",
    "PICSART",
    "CANVA",
    "CAPCUT",
    "MEITU",
    "B612",
    "BEAUTYCAM",
    "VSCO",
}
OPS_AI_METADATA_MARKERS = {
    "MIDJOURNEY",
    "STABLE DIFFUSION",
    "DALL-E",
    "DALLE",
    "CHATGPT",
    "OPENAI",
    "COMFYUI",
    "FLUX",
    "LEONARDO",
    "RECRAFT",
}
OPS_OCR_EXACT_TOLERANCE = 5
OPS_OCR_REVIEW_TOLERANCE = 25
LOCAL_TIMEZONE = ZoneInfo("Asia/Jakarta")
REMINDER_HOURS = parse_env_hour_tuple("ABSEN_REMINDER_HOURS", (0, 4, 6, 8))
PERSONAL_REMINDER_HOURS = parse_env_hour_tuple("ABSEN_PERSONAL_REMINDER_HOURS", REMINDER_HOURS)
REKAP_SYNC_HOURS = parse_env_hour_tuple("REKAP_SYNC_HOURS", REMINDER_HOURS + (14,))
APPROVAL_REMINDER_HOURS = (0, 4, 8, 12, 16, 20)
BRIEFING_DEADLINE_HOUR = 10
BRIEFING_DEADLINE_MINUTE = 0
BRIEFING_GROUP_MESSAGE_REFS_PATH = Path(
    os.getenv("BRIEFING_GROUP_MESSAGE_REFS_PATH", "run/briefing_group_message_refs.json")
)
REPORT_SEPARATOR = "=" * 28
OPS_DETAIL_SEPARATOR = "=" * 39
REPORT_GROUP_ORDER = ["PROVISIONING", "B2C", "B2B", "MYREP", "MAINTENANCE", "WILSUS", "BELUM TERMAPPING"]
DB_READ_DISABLED_UNTIL = 0.0
DB_WRITE_DISABLED_UNTIL = 0.0
DATA_MASTER_MEMORY_RECORDS: list[dict[str, Any]] = []
DATA_MASTER_MEMORY_UPDATED = 0.0


def db_read_available() -> bool:
    return bool(
        postgres_store is not None
        and postgres_store.is_read_enabled()
        and time.monotonic() >= DB_READ_DISABLED_UNTIL
    )


def db_write_available() -> bool:
    return bool(
        postgres_store is not None
        and postgres_store.is_write_enabled()
        and time.monotonic() >= DB_WRITE_DISABLED_UNTIL
    )


def mark_db_read_error(exc: Exception, label: str = "PostgreSQL ArenHost read") -> None:
    global DB_READ_DISABLED_UNTIL
    DB_READ_DISABLED_UNTIL = max(
        DB_READ_DISABLED_UNTIL,
        time.monotonic() + DB_READ_CIRCUIT_BREAK_SECONDS,
    )
    logger.warning("%s gagal; DB read cooldown %ss", label, DB_READ_CIRCUIT_BREAK_SECONDS, exc_info=exc)


def mark_db_write_error(exc: Exception, label: str = "PostgreSQL ArenHost write") -> None:
    global DB_WRITE_DISABLED_UNTIL
    DB_WRITE_DISABLED_UNTIL = max(
        DB_WRITE_DISABLED_UNTIL,
        time.monotonic() + DB_WRITE_CIRCUIT_BREAK_SECONDS,
    )
    logger.warning("%s gagal; DB write cooldown %ss", label, DB_WRITE_CIRCUIT_BREAK_SECONDS, exc_info=exc)


WFM_AUTO_DOWNLOAD_ENABLED = parse_env_bool("WFM_AUTO_DOWNLOAD_ENABLED", True)
WFM_SESSION_KEEPALIVE_ENABLED = parse_env_bool("WFM_SESSION_KEEPALIVE_ENABLED", True)
WFM_SESSION_KEEPALIVE_MINUTES = max(5, parse_env_int("WFM_SESSION_KEEPALIVE_MINUTES", 10))
WFM_SYNC_TIMEOUT_SECONDS = max(120, parse_env_int("WFM_SYNC_TIMEOUT_SECONDS", 480))
WFM_AUTO_DOWNLOAD_MINUTE = parse_env_int("WFM_AUTO_DOWNLOAD_MINUTE", 5)
WFM_AUTO_DOWNLOAD_HOURS = parse_env_hour_tuple(
    "WFM_AUTO_DOWNLOAD_HOURS",
    tuple(range(24)),
)
WFM_AUTO_SEND_FILE_TO_TELEGRAM = parse_env_bool("WFM_AUTO_SEND_FILE_TO_TELEGRAM", False)
WFM_AUTO_DOWNLOAD_TARGET_CHAT_IDS = tuple(
    chat_id.strip()
    for chat_id in os.getenv("WFM_AUTO_DOWNLOAD_TARGET_CHAT_IDS", "").split(",")
    if chat_id.strip()
)
WFM_WORKORDER_URL = os.getenv(
    "WFM_WORKORDER_URL",
    "https://wfm.telkom.co.id/jw/web/userview/new_wfm/v/_/workorderlist",
)
WFM_LOGIN_URL = os.getenv("WFM_LOGIN_URL", "https://insera-sso.telkom.co.id/jw/web/login")
WFM_OSS_WELCOME_URL = os.getenv(
    "WFM_OSS_WELCOME_URL",
    "https://oss-incident.telkom.co.id/jw/web/userview/ticketIncidentService/ticketIncidentService/_/welcome",
)
WFM_WELCOME_URL = os.getenv("WFM_WELCOME_URL", "https://wfm.telkom.co.id/jw/web/userview/new_wfm/v/_/welcome")
WFM_USERNAME = os.getenv("WFM_USERNAME", "")
WFM_PASSWORD = os.getenv("WFM_PASSWORD", "")
WFM_DATE_START = os.getenv("WFM_DATE_START", "")
WFM_DATE_END = os.getenv("WFM_DATE_END", "")


def reporting_sync_date_range(configured_start: str = "") -> tuple[str, str]:
    """Use the earliest ACTIVE month; FIXED months remain in PostgreSQL snapshots."""
    fallback_text = str(configured_start or "").strip() or "2026-01-01"
    try:
        fallback = date.fromisoformat(fallback_text[:10])
    except ValueError:
        fallback = date(2026, 1, 1)
    start = fallback
    if postgres_store is not None and postgres_store.is_read_enabled():
        try:
            start = postgres_store.earliest_active_reporting_date(fallback)
        except Exception:
            logger.warning("Gagal membaca periode ACTIVE; memakai tanggal awal konfigurasi", exc_info=True)
    return start.isoformat(), datetime.now(LOCAL_TIMEZONE).date().isoformat()


def reporting_wfm_sync_date_range(configured_start: str = "") -> tuple[str, str]:
    """Return WFM's half-open Date Created range.

    The WFM export treats ``date_end`` as an exclusive upper bound.  Passing
    the operational date itself therefore omits every order created on that
    date.  Keep the shared reporting range inclusive for KPRO and advance only
    the WFM upper bound by one day.
    """
    start, inclusive_end = reporting_sync_date_range(configured_start)
    return start, (date.fromisoformat(inclusive_end) + timedelta(days=1)).isoformat()


def wfm_exclusive_end_date(inclusive_end: str) -> str:
    """Translate an operator supplied inclusive date into WFM's upper bound."""
    value = str(inclusive_end or "").strip()
    if not value:
        return value
    return (date.fromisoformat(value[:10]) + timedelta(days=1)).isoformat()
WFM_REGION_SITE = os.getenv(
    "WFM_REGION_SITE",
    "PLK,PYM,KKN,KRI,KSO,AMP,BNT,MTW,KKP,PPS,TML,PRC",
)
WFM_USER_DATA_DIR = Path(os.getenv("WFM_USER_DATA_DIR", ".wfm-browser"))
WFM_BROWSER = os.getenv("WFM_BROWSER", "edge")
WFM_HEADLESS = parse_env_bool("WFM_HEADLESS", False)
WFM_LOGIN_HEADLESS = parse_env_bool("WFM_LOGIN_HEADLESS", False)
WFM_PAGE_TIMEOUT_SECONDS = parse_env_int("WFM_PAGE_TIMEOUT_SECONDS", 120)
WFM_LOGIN_SCREENSHOT_DIR = Path(os.getenv("WFM_LOGIN_SCREENSHOT_DIR", "downloads/wfm_login"))
WFM_SYNC_TO_GSHEET = parse_env_bool("WFM_SYNC_TO_GSHEET", True)
WFM_GSHEET_ID = os.getenv("WFM_GSHEET_ID", "1ut7CkTnKN7gNe3oQv8nRlGFZG1mqFSLjgcEtMcZcM90")
WFM_GSHEET_WORKSHEET = os.getenv("WFM_GSHEET_WORKSHEET", "DOWNLOAD BIMA")
WFM_GSHEET_CHUNK_SIZE = parse_env_int("WFM_GSHEET_CHUNK_SIZE", 1000)
TACTICAL_LOGIN_URL = os.getenv("TACTICAL_LOGIN_URL", "https://tacticalpro.co.id/auth/login")
TACTICAL_OTP_URL = os.getenv("TACTICAL_OTP_URL", "https://tacticalpro.co.id/auth/otp")
TACTICAL_SUMMARY_URL = os.getenv("TACTICAL_SUMMARY_URL", "https://tacticalpro.co.id/lensa/summary3")
TACTICAL_TECHNICIAN_URL = os.getenv("TACTICAL_TECHNICIAN_URL", "")
TACTICAL_MONTHLY_URL = os.getenv(
    "TACTICAL_MONTHLY_URL",
    "https://tacticalpro.co.id/lensa/teknisi/bylist/dashboard/index",
)
TACTICAL_MONTHLY_AREA = os.getenv("TACTICAL_MONTHLY_AREA", "AREA PAMASUKA")
TACTICAL_MONTHLY_REGIONAL = os.getenv("TACTICAL_MONTHLY_REGIONAL", "KALBAGBAR")
TACTICAL_MONTHLY_WITEL = os.getenv("TACTICAL_MONTHLY_WITEL", "PALANGKARAYA")
TACTICAL_USERNAME = os.getenv("TACTICAL_USERNAME", "")
TACTICAL_PASSWORD = os.getenv("TACTICAL_PASSWORD", "")
TACTICAL_BROWSER = os.getenv("TACTICAL_BROWSER", "chromium")
TACTICAL_HEADLESS = parse_env_bool("TACTICAL_HEADLESS", True)
TACTICAL_PAGE_TIMEOUT_SECONDS = parse_env_int("TACTICAL_PAGE_TIMEOUT_SECONDS", 120)
TACTICAL_STEP_TIMEOUT_SECONDS = parse_env_int("TACTICAL_STEP_TIMEOUT_SECONDS", 45)
TACTICAL_STORAGE_STATE_PATH = Path(os.getenv("TACTICAL_STORAGE_STATE", "sessions/tactical_storage_state.json"))
TACTICAL_SCREENSHOT_DIR = Path(os.getenv("TACTICAL_SCREENSHOT_DIR", "downloads/tactical"))
TACTICAL_DEFAULT_UNIT = os.getenv("TACTICAL_DEFAULT_UNIT", "B2C")
TACTICAL_DEFAULT_CRAFT = os.getenv("TACTICAL_DEFAULT_CRAFT", "TEKNISI_PROVISIONING")
TACTICAL_ASSURANCE_UNIT = os.getenv("TACTICAL_ASSURANCE_UNIT", "B2C")
TACTICAL_ASSURANCE_CRAFT = os.getenv("TACTICAL_ASSURANCE_CRAFT", "TEKNISI_ASSURANCE,TEKNISI_B2C")
TACTICAL_AUTO_SUMMARY_ENABLED = parse_env_bool("TACTICAL_AUTO_SUMMARY_ENABLED", True)
TACTICAL_AUTO_SUMMARY_HOURS = parse_env_int_tuple(
    "TACTICAL_AUTO_SUMMARY_HOURS",
    (4, 5, 6, 7, 8, 9, 10),
)
TACTICAL_AUTO_SUMMARY_TARGET_CHAT_IDS = tuple(
    chat_id.strip()
    for chat_id in os.getenv("TACTICAL_AUTO_SUMMARY_TARGET_CHAT_IDS", "-1003652585127").split(",")
    if chat_id.strip()
)
TACTICAL_ATTENDANCE_SYNC_ENABLED = parse_env_bool("TACTICAL_ATTENDANCE_SYNC_ENABLED", False)
TACTICAL_ATTENDANCE_SYNC_INTERVAL_MINUTES = max(
    parse_env_int("TACTICAL_ATTENDANCE_SYNC_INTERVAL_MINUTES", 15),
    5,
)
TACTICAL_MASTER_SYNC_ENABLED = parse_env_bool("TACTICAL_MASTER_SYNC_ENABLED", True)
TACTICAL_MONTHLY_SYNC_ENABLED = parse_env_bool("TACTICAL_MONTHLY_SYNC_ENABLED", False)
TACTICAL_ATTENDANCE_GSHEET_SYNC_ENABLED = parse_env_bool(
    "TACTICAL_ATTENDANCE_GSHEET_SYNC_ENABLED",
    True,
)
TACTICAL_ATTENDANCE_GSHEET_ID = os.getenv(
    "TACTICAL_ATTENDANCE_GSHEET_ID",
    "1VBl1dBD5h9iwGxfmUCe9nVPf6zTG9p3wIvkHWDlq_AE",
).strip()
KPRO_LOGIN_URL = os.getenv("KPRO_LOGIN_URL", "https://kpro.telkom.co.id/kpro/public/login")
KPRO_OTP_URL = os.getenv(
    "KPRO_OTP_URL",
    "https://kpro.telkom.co.id/kpro/public/otp/u/czoxNToiMTkxMTkxX0FMUkFTWUlEIjs=",
)
KPRO_ENDSTATE_URL = os.getenv("KPRO_ENDSTATE_URL", "https://kpro.telkom.co.id/kpro/newteknisi/fulendstate")
KPRO_USERNAME = os.getenv("KPRO_USERNAME", "")
KPRO_PASSWORD = os.getenv("KPRO_PASSWORD", "")
KPRO_BROWSER = os.getenv("KPRO_BROWSER", "edge")
KPRO_HEADLESS = parse_env_bool("KPRO_HEADLESS", False)
KPRO_PAGE_TIMEOUT_SECONDS = parse_env_int("KPRO_PAGE_TIMEOUT_SECONDS", 120)
KPRO_STORAGE_STATE_PATH = Path(os.getenv("KPRO_STORAGE_STATE", "sessions/kpro_storage_state.json"))
if not KPRO_STORAGE_STATE_PATH.is_absolute():
    KPRO_STORAGE_STATE_PATH = BOT_ROOT / KPRO_STORAGE_STATE_PATH
KPRO_SCREENSHOT_DIR = Path(os.getenv("KPRO_SCREENSHOT_DIR", "downloads/kpro"))
if not KPRO_SCREENSHOT_DIR.is_absolute():
    KPRO_SCREENSHOT_DIR = BOT_ROOT / KPRO_SCREENSHOT_DIR
KPRO_DEFAULT_TERRITORY = os.getenv("KPRO_DEFAULT_TERRITORY", "TIF")
KPRO_DEFAULT_AREA = os.getenv("KPRO_DEFAULT_AREA", "AREA 4")
KPRO_DEFAULT_REGIONAL = os.getenv("KPRO_DEFAULT_REGIONAL", "KALIMANTAN")
KPRO_DEFAULT_BRANCH = os.getenv("KPRO_DEFAULT_BRANCH", "PALANGKARAYA")
KPRO_DEFAULT_WITEL = os.getenv("KPRO_DEFAULT_WITEL", KPRO_DEFAULT_BRANCH)
KPRO_DEFAULT_MODE = os.getenv("KPRO_DEFAULT_MODE", "ALL")
KPRO_DEFAULT_DATE_START = os.getenv("KPRO_DEFAULT_DATE_START", "2026-01-01")
KPRO_DEFAULT_DATE_END = os.getenv("KPRO_DEFAULT_DATE_END", "2027-01-01")
KPRO_DEFAULT_TRANSAKSI = os.getenv("KPRO_DEFAULT_TRANSAKSI", "ALL")
KPRO_DEFAULT_PRODUCT = os.getenv("KPRO_DEFAULT_PRODUCT", "ALL")
KPRO_DEFAULT_RESELLER = os.getenv("KPRO_DEFAULT_RESELLER", "ALL")
KPRO_DEFAULT_TBG = os.getenv("KPRO_DEFAULT_TBG", "ALL")
KPRO_DEFAULT_HOMEPASSID = os.getenv("KPRO_DEFAULT_HOMEPASSID", "ALL")
KPRO_SYNC_TO_GSHEET = parse_env_bool("KPRO_SYNC_TO_GSHEET", True)
KPRO_GSHEET_ID = os.getenv("KPRO_GSHEET_ID", "1ut7CkTnKN7gNe3oQv8nRlGFZG1mqFSLjgcEtMcZcM90")
KPRO_GSHEET_WORKSHEET = os.getenv("KPRO_GSHEET_WORKSHEET", "DOWNLOAD KPRO")
KPRO_COPY_ENDSTATED_SYNC_ENABLED = parse_env_bool("KPRO_COPY_ENDSTATED_SYNC_ENABLED", True)
KPRO_COPY_ENDSTATED_GSHEET_ID = os.getenv(
    "KPRO_COPY_ENDSTATED_GSHEET_ID",
    "1lDPqbegXv2nMG5ksjFrp-crxne1sEqe7YBa5YzZILoo",
)
KPRO_COPY_ENDSTATED_WORKSHEET = os.getenv("KPRO_COPY_ENDSTATED_WORKSHEET", "COPY ENDSTATED")
KPRO_ENDSTATED_BRANCH_DB_SYNC_ENABLED = parse_env_bool("KPRO_ENDSTATED_BRANCH_DB_SYNC_ENABLED", True)
KPRO_ENDSTATED_BRANCH_WORKSHEET = os.getenv("KPRO_ENDSTATED_BRANCH_WORKSHEET", "ENDSTATED_BRANCH")
KPRO_COPY_ENDSTATED2_WORKSHEET = os.getenv("KPRO_COPY_ENDSTATED2_WORKSHEET", "COPY ENDSTATED2")
KPRO_ENDSTATED_BRANCH_DB_SYNC_DELAY_SECONDS = max(0, parse_env_int("KPRO_ENDSTATED_BRANCH_DB_SYNC_DELAY_SECONDS", 10))
KPRO_ENDSTATED_BRANCH_DB_PERIODIC_SYNC_ENABLED = parse_env_bool(
    "KPRO_ENDSTATED_BRANCH_DB_PERIODIC_SYNC_ENABLED",
    True,
)
KPRO_ENDSTATED_BRANCH_DB_SYNC_INTERVAL_MINUTES = max(
    5,
    parse_env_int("KPRO_ENDSTATED_BRANCH_DB_SYNC_INTERVAL_MINUTES", 15),
)
KPRO_ENDSTATED_BRANCH_DB_SYNC_FIRST_SECONDS = max(
    30,
    parse_env_int("KPRO_ENDSTATED_BRANCH_DB_SYNC_FIRST_SECONDS", 180),
)
KPRO_GSHEET_CHUNK_SIZE = parse_env_int("KPRO_GSHEET_CHUNK_SIZE", 1000)
KPRO_AUTO_UPDATE_ENABLED = parse_env_bool("KPRO_AUTO_UPDATE_ENABLED", True)
KPRO_REMOTE_WORKER_ENABLED = parse_env_bool("KPRO_REMOTE_WORKER_ENABLED", False)
BIMA_KPRO_AUTO_CHAIN_ENABLED = parse_env_bool("BIMA_KPRO_AUTO_CHAIN_ENABLED", True)
KPRO_REMOTE_WORKER_JOB_TYPE = (
    os.getenv("KPRO_REMOTE_WORKER_JOB_TYPE", "KPRO_ENDSTATE").strip().upper() or "KPRO_ENDSTATE"
)
KPRO_AUTO_UPDATE_HOURS = parse_env_hour_tuple(
    "KPRO_AUTO_UPDATE_HOURS",
    tuple(range(24)),
)
KPRO_AUTO_UPDATE_MINUTE = parse_env_int("KPRO_AUTO_UPDATE_MINUTE", 45)
KPRO_AUTO_SEND_FILE_TO_TELEGRAM = parse_env_bool("KPRO_AUTO_SEND_FILE_TO_TELEGRAM", False)
KPRO_AUTO_UPDATE_TARGET_CHAT_IDS = tuple(
    chat_id.strip()
    for chat_id in os.getenv("KPRO_AUTO_UPDATE_TARGET_CHAT_IDS", "").split(",")
    if chat_id.strip()
)
KPRO_REPORT_CAPTURE_ENABLED = parse_env_bool("KPRO_REPORT_CAPTURE_ENABLED", True)
KPRO_REPORT_CAPTURE_SCHEDULED_ENABLED = parse_env_bool("KPRO_REPORT_CAPTURE_SCHEDULED_ENABLED", True)
KPRO_REPORT_CAPTURE_HOURS = parse_env_hour_tuple(
    "KPRO_REPORT_CAPTURE_HOURS",
    (0, 8, 10, 12, 14, 16, 18, 20, 22),
)
KPRO_REPORT_CAPTURE_WATCH_ENABLED = parse_env_bool(
    "KPRO_REPORT_CAPTURE_WATCH_ENABLED",
    True,
)
KPRO_REPORT_CAPTURE_GSHEET_ID = os.getenv(
    "KPRO_REPORT_CAPTURE_GSHEET_ID",
    KPRO_COPY_ENDSTATED_GSHEET_ID,
).strip()
KPRO_REPORT_CAPTURE_TARGET_CHAT_IDS = tuple(
    chat_id.strip()
    for chat_id in os.getenv("KPRO_REPORT_CAPTURE_TARGET_CHAT_IDS", "-1003936924358").split(",")
    if chat_id.strip()
)
WORK_ORDER_PROGRESS_REPORT_TARGET_CHAT_IDS = tuple(
    chat_id.strip()
    for chat_id in os.getenv(
        "WORK_ORDER_PROGRESS_REPORT_TARGET_CHAT_IDS", "-1003936924358"
    ).split(",")
    if chat_id.strip()
)
WORK_ORDER_PROGRESS_REPORT_HOURS = parse_env_hour_tuple(
    "WORK_ORDER_PROGRESS_REPORT_HOURS", (10, 12, 14, 16, 18, 20)
)
WORK_ORDER_PROGRESS_REPORT_MESSAGE_THREAD_ID = parse_env_int(
    "WORK_ORDER_PROGRESS_REPORT_MESSAGE_THREAD_ID", 0
)
KPRO_REPORT_CAPTURE_MESSAGE_THREAD_ID = parse_env_int("KPRO_REPORT_CAPTURE_MESSAGE_THREAD_ID", 193)
KPRO_REPORT_CAPTURE_DASHBOARD_SHEET = os.getenv("KPRO_REPORT_CAPTURE_DASHBOARD_SHEET", "DASHBOARD REPORT")
KPRO_REPORT_CAPTURE_DASHBOARD_RANGE = os.getenv("KPRO_REPORT_CAPTURE_DASHBOARD_RANGE", "M9:AC45")
KPRO_REPORT_CAPTURE_TEXT_SHEET = os.getenv("KPRO_REPORT_CAPTURE_TEXT_SHEET", "DASHBOARD REPORT")
KPRO_REPORT_CAPTURE_TEXT_RANGE = os.getenv("KPRO_REPORT_CAPTURE_TEXT_RANGE", "AE12:AE49")
KPRO_REPORT_CAPTURE_DAILY_SHEET = os.getenv("KPRO_REPORT_CAPTURE_DAILY_SHEET", "DAILY PS/RE")
KPRO_REPORT_CAPTURE_DAILY_RANGE_1 = os.getenv("KPRO_REPORT_CAPTURE_DAILY_RANGE_1", "B1:G18")
KPRO_REPORT_CAPTURE_DAILY_RANGE_2 = os.getenv("KPRO_REPORT_CAPTURE_DAILY_RANGE_2", "K3:S20")
KPRO_REPORT_CAPTURE_WATCH_RANGES = tuple(
    item.strip()
    for item in os.getenv(
        "KPRO_REPORT_CAPTURE_WATCH_RANGES",
        f"{KPRO_REPORT_CAPTURE_DAILY_SHEET}!{KPRO_REPORT_CAPTURE_DAILY_RANGE_1},"
        f"{KPRO_REPORT_CAPTURE_DAILY_SHEET}!{KPRO_REPORT_CAPTURE_DAILY_RANGE_2},"
        f"{KPRO_REPORT_CAPTURE_TEXT_SHEET}!{KPRO_REPORT_CAPTURE_TEXT_RANGE}",
    ).split(",")
    if item.strip()
)
KPRO_REPORT_CAPTURE_INTERVAL_SECONDS = max(60, parse_env_int("KPRO_REPORT_CAPTURE_INTERVAL_SECONDS", 300))
KPRO_REPORT_CAPTURE_FIRST_SECONDS = max(30, parse_env_int("KPRO_REPORT_CAPTURE_FIRST_SECONDS", 180))
KPRO_REPORT_CAPTURE_STATE_FILE = Path(os.getenv("KPRO_REPORT_CAPTURE_STATE_FILE", "cache/kpro_report_capture_state.json"))
KPRO_REPORT_CAPTURE_OUTPUT_DIR = Path(os.getenv("KPRO_REPORT_CAPTURE_OUTPUT_DIR", "downloads/kpro_reports"))
KPRO_REPORT_CAPTURE_USE_PDF_EXPORT = parse_env_bool("KPRO_REPORT_CAPTURE_USE_PDF_EXPORT", True)
KPRO_REPORT_CAPTURE_AUTO_CROP_ENABLED = parse_env_bool("KPRO_REPORT_CAPTURE_AUTO_CROP_ENABLED", True)
KPRO_REPORT_CAPTURE_CROP_MARGIN_PX = max(0, parse_env_int("KPRO_REPORT_CAPTURE_CROP_MARGIN_PX", 8))
KPRO_REPORT_CAPTURE_CROP_WHITE_THRESHOLD = min(
    255,
    max(180, parse_env_int("KPRO_REPORT_CAPTURE_CROP_WHITE_THRESHOLD", 248)),
)
SESSION_WATCHDOG_ENABLED = parse_env_bool("SESSION_WATCHDOG_ENABLED", True)
SESSION_WATCHDOG_INTERVAL_MINUTES = parse_env_int("SESSION_WATCHDOG_INTERVAL_MINUTES", 30)
SESSION_WATCHDOG_NOTIFY_RECOVERY = parse_env_bool("SESSION_WATCHDOG_NOTIFY_RECOVERY", True)
SESSION_WATCHDOG_STATE_FILE = Path(os.getenv("SESSION_WATCHDOG_STATE_FILE", "cache/session_watchdog_state.json"))
if not SESSION_WATCHDOG_STATE_FILE.is_absolute():
    SESSION_WATCHDOG_STATE_FILE = BOT_ROOT / SESSION_WATCHDOG_STATE_FILE
SESSION_WATCHDOG_TARGET_CHAT_IDS = tuple(
    chat_id.strip()
    for chat_id in os.getenv("SESSION_WATCHDOG_TARGET_CHAT_IDS", "").split(",")
    if chat_id.strip()
)
JADWAL_GROUP_ORDER = ["PROVISIONING", "B2C", "B2B", "MAINTENANCE"]
STATUS_REPORT_ORDER = [
    "MASUK",
    "LIBUR",
    "CUTI",
    "IZIN",
    "SAKIT",
    "STATUS LAINNYA",
    "BELUM",
    "HADIR",
]
EXCLUDED_TEKNISI_NAMES = {
    "SAMEDRY",
    "BOY TULUS PERDANA SITOHANG",
    "SUPIAN",
    "MOCH SYAHROZY RAMADHAN",
    "JOE BETRAND ALEXANDRO",
    "YAKUB SUBITHO",
}
LOG_HEADERS = [
    "TIMESTAMP",
    "COMMAND",
    "MESSAGE",
    "STATUS",
    "DETAIL",
    "USER ID",
    "USERNAME",
    "FULL NAME",
    "CHAT ID",
    "CHAT TYPE",
    "CHAT TITLE",
    "THREAD ID",
]
LOG_HEADERS_CACHE: list[str] = list(LOG_HEADERS)
LOG_HEADERS_LAST_CHECK_AT = time.monotonic()
LOG_SHEET_DISABLED_UNTIL = 0.0
SHEET_DISABLED_UNTIL: dict[str, float] = {}
DATA_CONTACT_SYNC_CACHE: dict[str, float] = {}
FORM_ABSEN_DEFAULT_HEADERS = [
    "Timestamp",
    "NAMA TEKNISI",
    "KETERANGAN",
    "EVIDENT LENSA",
    "STREAM",
    "NIK",
    "TANGGAL ABSEN",
    "JOB ID REAL",
    "STO",
    "STATUS ABSEN",
    "FREETEXT",
    "TELEGRAM USER",
    "CHAT ID",
]
SBB_HEADERS = [
    "REQUEST ID",
    "TIMESTAMP",
    "TANGGAL",
    "NAMA TEKNISI",
    "JUMLAH TEKNISI",
    "NIK",
    "KEPERLUAN",
    "DETAIL KEPERLUAN",
    "NOMINAL",
    "DETAIL NOMINAL",
    "TUJUAN",
    "PLAT",
    "PLAT EVIDENT",
    "PLAT EVIDENT ANALYSIS",
    "JENIS",
    "ODO SEBELUM",
    "ODO SEBELUM EVIDENT",
    "ODO SEBELUM ANALYSIS",
    "METODE",
    "NO REK",
    "REQUESTER USERNAME",
    "REQUESTER CHAT ID",
    "REQUESTER FULL NAME",
    "STO",
    "SERVICE AREA",
    "JOB ID REAL",
    "STATUS",
    "NOMINAL APPROVED",
    "APPROVED BY",
    "APPROVED AT",
    "BUKTI TF",
    "ODO SESUDAH",
    "ODO SESUDAH EVIDENT",
    "ODO SESUDAH ANALYSIS",
    "NOTA",
    "COMPLETED AT",
    "CATATAN OWNER",
]
SURAT_TUGAS_HEADERS = [
    "REQUEST ID",
    "TIMESTAMP",
    "TANGGAL INPUT",
    "NAMA TEKNISI",
    "NIK",
    "JUMLAH TEKNISI",
    "PERIHAL PEKERJAAN",
    "DI LOKASI",
    "KOTA ASAL",
    "KOTA TUJUAN",
    "TANGGAL MULAI",
    "TANGGAL SELESAI",
    "RIFO /TA",
    "PENGINAPAN",
    "TRANSPORTASI",
    "CC",
    "REQUESTER USERNAME",
    "REQUESTER CHAT ID",
    "REQUESTER FULL NAME",
    "FORMAT HASIL",
]
JADWAL_KEHADIRAN_HEADERS = [
    "TIMESTAMP INPUT",
    "BULAN",
    "TANGGAL",
    "GROUP",
    "NAMA TEKNISI",
    "NIK",
    "STATUS",
    "CATATAN",
    "INPUT BY",
    "INPUT CHAT ID",
]
AI_PROVIDER = os.getenv("AI_PROVIDER", "auto").strip().lower() or "auto"
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini").strip() or "gpt-4.1-mini"
OPENAI_API_BASE_URL = os.getenv("OPENAI_API_BASE_URL", "https://api.openai.com/v1").rstrip("/")
OPENAI_TIMEOUT_SECONDS = 45
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "").strip()
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
if OLLAMA_BASE_URL.endswith("/v1"):
    OLLAMA_BASE_URL = OLLAMA_BASE_URL[:-3].rstrip("/")
OLLAMA_TIMEOUT_SECONDS = int(os.getenv("OLLAMA_TIMEOUT_SECONDS", "120") or "120")
OPS_VISION_PROVIDER = os.getenv("OPS_VISION_PROVIDER", "auto").strip().lower() or "auto"
OPS_VISION_OPENAI_MODEL = (
    os.getenv("OPS_VISION_OPENAI_MODEL", OPENAI_MODEL).strip() or OPENAI_MODEL
)
OPS_VISION_OLLAMA_MODEL = os.getenv("OPS_VISION_OLLAMA_MODEL", "").strip()
AI_PREVIOUS_RESPONSE_IDS: dict[str, str] = {}
AI_MESSAGE_HISTORY: dict[str, list[dict[str, str]]] = {}
LAST_AI_ERROR = ""
WEB_PUBLIC_BASE_URL = os.getenv("WEB_PUBLIC_BASE_URL", "").rstrip("/")

STATE_TEKNISI = 0
STATE_KETERANGAN = 1
STATE_KENDALA = 2
STATE_STREAM = 3
STATE_EVIDENT = 4
STATE_PENDING_NIK = 5
STATE_PENDING_STO = 6
STATE_PENDING_SERVICE_AREA = 7
STATE_SBB_PRIMARY_NAME = 20
STATE_SBB_NAME_MODE = 21
STATE_SBB_EXTRA_NAME = 22
STATE_SBB_KEPERLUAN = 23
STATE_SBB_NOMINAL = 24
STATE_SBB_TUJUAN = 25
STATE_SBB_PLAT = 26
STATE_SBB_JENIS = 27
STATE_SBB_ODO = 28
STATE_SBB_ODO_EVIDENT = 29
STATE_SBB_METODE = 30
STATE_SBB_REKENING = 31
STATE_SBB_CONFIRM = 32
STATE_SBB_APPROVE_NOMINAL = 33
STATE_SBB_APPROVE_EVIDENT = 34
STATE_SBB_COMPLETE_PICK = 35
STATE_SBB_COMPLETE_ODO = 36
STATE_SBB_COMPLETE_NOTA = 37
STATE_SBB_KEPERLUAN_DETAIL = 38
STATE_SBB_PLAT_EVIDENT = 39
STATE_SBB_COMPLETE_ODO_EVIDENT = 40
STATE_SBB_OWNER_BROADCAST = 41
STATE_SBB_PLAT_REVIEW = 42
STATE_SBB_ODO_REVIEW = 43
STATE_ST_PRIMARY_NAME = 50
STATE_ST_NAME_MODE = 51
STATE_ST_EXTRA_NAME = 52
STATE_ST_PERIHAL = 53
STATE_ST_LOKASI = 54
STATE_ST_KOTA_ASAL = 55
STATE_ST_KOTA_TUJUAN = 56
STATE_ST_TANGGAL_MULAI = 57
STATE_ST_TANGGAL_SELESAI = 58
STATE_ST_RIFO_TA = 59
STATE_ST_PENGINAPAN = 60
STATE_ST_TRANSPORTASI = 61
STATE_ST_CC = 62
STATE_ST_CONFIRM = 63
STATE_TACTICAL_CAPTCHA = 70
STATE_TACTICAL_OTP = 71
STATE_BIMA_OTP = 72
STATE_KPRO_CAPTCHA = 73
STATE_KPRO_OTP = 74
STATE_WO_UPDATE_NOTE = 80
STATE_WO_ADMIN_ASSIGN_SEARCH = 81
STATE_BRIEFING_EVIDENCE = 90

TEKNISI_OPTIONS = [
    "ABDA SABIKUL HASAN MAULANA",
    "NUGROHO ATMOJO",
    "HENDRA KURNIANTO NEDI ARDI",
    "MUHAMMAD HARMOKO",
    "AGUS IRFAN",
    "HENDRIK IRAWAN",
    "WAHYU RENO BASUKI",
    "KURNIAWAN NOVIANTO",
    "IBNU NOORHIDAYAT",
    "HAIRANI",
    "MUHAMMAD AYUB",
    "BUDIMAN SUJAT NIVAN",
    "ARIS WINATAE",
    "ARIF",
    "ADITYA",
    "IRVAN WAHYU DINATA",
    "MUHAMMAD LUTFIE",
    "SYAIFUL YUSUF",
    "AHMAD DJALALUDIN AKBAR",
    "NOPRIYANTO",
    "RIDWAN SYANDY",
    "AHMAD RIJANI",
    "FADILLAH",
    "MUHASIM",
    "SYAHRANI",
    "ADJIE BUDIMAN NOOR",
    "DIDIK HENDRA LESMANA",
    "WAHYU PRATAMA",
    "AGUS KURNIAWAN",
    "ANDI PRATAMA",
    "IMAM SAFII",
    "SUHARYANTO",
    "MUHAMAD MUKHLIS",
    "HANGGA REKSA PUTRA PRADANA",
    "AMIN SAIFULLOH",
    "MUHAMAD AHRANI",
    "DODY FITRIANOOR",
    "MUHAMAD RIZKI",
    "NOOR WANDY",
    "NUR RAHMANI",
    "ARDIWAN MAHENDRA",
    "ANDRY LASMANA S",
    "SLAMET MUGIANTO",
    "YOYON SETIAWAN",
    "ARIF RAHMAN HAKIM",
    "HAIRANI",
    "MUHAMMAD YASIR",
    "SATRIADI",
    "RANGGEANTO",
    "KIFLI",
    "DADANG PERMANA",
    "DARMAWAN HERIZAL",
    "RADITHA",
    "M. YUSUF ERLANGGAN",
    "ARDIANSYAH",
    "SLAMET RIYADI",
    "RYAN",
    "SUYADI",
    "BOBI PRATAMA",
    "PERI WAHYUGI",
    "CRISTIAN DILLAH NAPASHA",
    "RIPANI",
    "MUHAMMAD DZIKRI",
    "MUHAMMAD FAJAR HIKMAWAN",
    "DENI ANDREAS",
    "AHMAD FAHMI",
    "GAGAS SATRIA WIBOWO",
    "SIGIT PRASETYA",
    "JOE BETRAND ALEXANDRO",
    "IRWAN MAULANA",
    "MUHAMMAD LATIF",
    "MUHAMMAD TARMIZI",
    "RUDIANSYAH",
    "DONI MARTIN",
    "WISNU DARMAJI",
    "JEFPRI INDRA LESMANA",
    "SONI DEWANTARA",
    "GATOT SUKOYONO",
    "MUHAMMAD YUSUF ABRIANSAH",
    "PANJI SAPUTRA",
    "YAKUB SUBITHO",
    "NORDIN HABIBI",
    "SISWANTO",
    "RIAN SARWANDI",
    "RIAN FIRMANTO",
    "AHMAD SYAZALLI",
    "SLAMET RIANTO",
]

KETERANGAN_OPTIONS = [
    "HADIR",
    "SAKIT",
    "CUTI",
    "IZIN",
    "LIBUR",
    "BELUM ADA USER LENSA",
    "GAGAL LOGIN",
]
KENDALA_FREETEXT_OPTIONS = {"BELUM ADA USER LENSA", "GAGAL LOGIN"}
STREAM_OPTIONS = [
    "PROVISIONING",
    "ASSURANCE B2C",
    "ASSURANCE B2B",
    "EXSTERNAL (MTEL,LA,MYREP)",
    "MAINTENANCE",
]
SBB_KEPERLUAN_OPTIONS = ["BBM", "MATERIAL", "KONSUMSI", "TOL/PARKIR", "LAINNYA"]
SBB_JENIS_OPTIONS = ["R2", "R4"]
SBB_EVIDENT_REVIEW_OPTIONS = ["INPUT ULANG FOTO", "YAKIN FOTO INI REAL"]
SBB_WEB_UPLOAD_CONTINUE_OPTION = "SUDAH UPLOAD VIA WEB"
SBB_METODE_OPTIONS = [
    "MANDIRI",
    "BCA",
    "BRI",
    "BNI",
    "BSI",
    "CIMB NIAGA",
    "PERMATA",
    "BANK LAIN",
    "DANA",
    "GOPAY",
    "SHOPEEPAY",
    "LINKAJA",
]
SURAT_TUGAS_NAME_MODE_OPTIONS = ["HANYA SAYA", "TAMBAH TEKNISI LAIN"]
SURAT_TUGAS_RIFO_OPTIONS = ["RIFO", "TA"]

KATA_BIJAK = [
    "🔥 Perjuangan yang konsisten hari ini membangun hasil besar di kemudian hari.",
    "💪 Kerja keras tidak selalu langsung terlihat, tapi hasilnya jarang mengkhianati usaha.",
    "🚀 Langkah kecil yang terus dilakukan lebih kuat daripada rencana besar yang tidak dijalankan.",
    "🌄 Tetap tekun saat lelah, karena keberhasilan sering datang setelah titik yang paling berat.",
    "🎯 Disiplin dan kerja keras adalah pasangan terbaik untuk mencapai tujuan.",
    "⚡ Jangan takut proses yang panjang, karena hasil yang kuat lahir dari perjuangan yang sabar.",
    "🛠️ Hari ini mungkin berat, tapi usaha hari ini sedang membangun masa depan yang lebih baik.",
    "🌟 Kesuksesan bukan soal siapa paling cepat, tapi siapa yang tidak berhenti berjuang.",
    "🏆 Kerja keras yang dilakukan dengan ikhlas akan selalu menemukan jalannya menuju hasil terbaik.",
    "📈 Sedikit demi sedikit, usaha yang konsisten akan tumbuh menjadi pencapaian besar.",
    "🙌 Jangan menyerah hanya karena lelah, istirahatlah lalu lanjutkan lagi.",
    "🌱 Usaha yang dirawat setiap hari akan berbuah pada waktu yang tepat.",
    "🔧 Orang hebat bukan yang tidak pernah jatuh, tapi yang selalu bangkit dan melanjutkan langkah.",
    "☀️ Pagi yang dimulai dengan niat kuat sering berakhir dengan hasil yang membanggakan.",
    "🧭 Fokus, sabar, dan kerja keras adalah kompas terbaik dalam perjalanan menuju sukses.",
    "🏅 Tidak semua perjuangan langsung terlihat, tapi setiap kerja keras selalu meninggalkan jejak.",
    "✨ Hasil besar sering dimulai dari keberanian untuk tetap mencoba hari ini.",
    "📍 Selama masih bergerak maju, sekecil apa pun langkahmu tetap berarti.",
    "🤝 Kerja keras, doa, dan konsistensi adalah kombinasi yang sulit dikalahkan.",
    "🌈 Setelah lelah yang panjang, ada hasil manis yang layak diperjuangkan.",
    "🌻 Perjuangan yang tulus akan membawa kita lebih jauh daripada bakat tanpa usaha.",
    "🧱 Satu pekerjaan yang diselesaikan dengan sungguh-sungguh lebih berarti daripada banyak rencana tanpa aksi.",
    "💼 Kerja keras hari ini adalah investasi untuk ketenangan esok hari.",
    "⛰️ Jalan terjal bukan tanda untuk berhenti, tapi bukti bahwa puncak sedang menunggu.",
    "🪜 Setiap langkah kecil yang kamu jaga hari ini sedang membawamu ke tempat yang lebih tinggi.",
    "🏹 Orang yang fokus pada proses biasanya sampai lebih jauh daripada yang sibuk mengeluh.",
    "🌅 Fajar terbaik sering datang setelah malam yang paling melelahkan.",
    "🧠 Kerja cerdas itu penting, tapi kerja keras yang konsisten membuat hasilnya bertahan lama.",
    "🛤️ Jangan ukur cepat atau lambatnya langkah, ukur kesungguhanmu untuk terus berjalan.",
    "📚 Setiap tantangan adalah latihan yang membuat kita lebih siap menghadapi target besar.",
    "🪨 Tekanan tidak selalu menghancurkan, kadang justru membentuk kita jadi lebih kuat.",
    "🕯️ Tetap nyalakan semangat, walau hari terasa berat dan jalan belum terlihat terang.",
    "🛡️ Ketekunan adalah pelindung terbaik saat motivasi sedang turun.",
    "🏗️ Masa depan yang kokoh dibangun dari kebiasaan baik yang diulang setiap hari.",
    "🎖️ Tidak semua usaha mendapat tepuk tangan, tapi setiap usaha memberi nilai pada diri sendiri.",
    "🌊 Terus bergerak, karena air yang mengalir lebih kuat daripada genangan yang diam.",
    "💡 Ide bagus menjadi luar biasa saat ditemani keberanian untuk mengeksekusinya.",
    "🚧 Hambatan bukan alasan berhenti, melainkan tanda bahwa kita sedang bertumbuh.",
    "🫶 Kerja keras yang disertai hati yang tulus selalu punya arti lebih besar.",
    "📣 Saat lelah datang, ingat kembali alasan kenapa kamu memulai.",
    "🧰 Ketelitian, kesabaran, dan kerja keras adalah alat terbaik untuk hasil yang rapi.",
    "🔭 Orang yang terus menatap tujuan akan lebih mudah melewati rasa lelah di perjalanan.",
    "🌤️ Hasil yang baik sering datang pada mereka yang tetap bertahan meski cuaca tidak selalu cerah.",
    "🏁 Menang bukan hanya soal finis duluan, tapi soal tidak berhenti sebelum selesai.",
    "📦 Usaha hari ini mungkin belum terlihat, tapi sedang dikirim menuju masa depanmu.",
    "🧗 Puncak dicapai bukan dengan satu lompatan, tapi dengan banyak pijakan kecil yang konsisten.",
    "🫡 Tanggung jawab yang dijalankan dengan baik adalah bentuk kerja keras yang paling nyata.",
    "🌿 Konsistensi yang tenang sering lebih kuat daripada semangat besar yang hanya sebentar.",
    "🔥 Kalau hari ini berat, itu berarti kamu sedang mengangkat sesuatu yang membuatmu lebih kuat.",
    "🚦Lelah boleh, menyerah jangan. Berhenti sebentar untuk napas, lalu lanjut lagi.",
    "📌 Hasil terbaik lahir dari orang yang mau tetap rapi, disiplin, dan tekun pada hal-hal kecil.",
]


KATA_BIJAK.extend(
    [
        "🏔️ Keberhasilan besar sering bersembunyi di balik beberapa kali gagal yang tidak kamu tinggalkan.",
        "🌠 Sukses datang pada mereka yang berani bertahan lebih lama dari rasa putus asa.",
        "🪴 Proses yang lambat tetap berharga selama kamu tidak berhenti tumbuh.",
        "🧲 Semangat yang dijaga setiap hari akan menarik hasil yang semakin baik.",
        "🚪 Setiap usaha membuka pintu, meski kadang kuncinya adalah sabar.",
        "🛫 Kerja keras membuat mimpi punya landasan untuk benar-benar terbang.",
        "🏋️ Hari yang berat sering menjadi latihan untuk masa depan yang lebih besar.",
        "🧩 Keberhasilan tidak selalu datang dari hal besar, sering kali ia lahir dari disiplin pada hal kecil.",
        "🌍 Orang yang terus belajar dan bekerja keras akan selalu menemukan jalan.",
        "📶 Jangan menyerah hanya karena hasil belum terlihat, kadang sinyal keberhasilan memang datang perlahan.",
        "🪙 Setiap tetes keringat adalah tabungan untuk hasil yang lebih baik.",
        "🏹 Fokus pada tujuan, bukan pada rasa ingin menyerah yang datang sesaat.",
        "🚴 Terus kayuh langkahmu, karena berhenti terlalu lama sering membuat tujuan terasa lebih jauh.",
        "🕰️ Waktu akan menghormati orang yang menghargainya dengan kerja keras.",
        "🪄 Tidak ada keajaiban tanpa usaha, tapi usaha yang tekun sering terlihat seperti keajaiban.",
        "🌞 Mulai dari niat yang baik, jalani dengan kerja keras, tutup dengan rasa syukur.",
        "🛶 Gelombang hidup tidak selalu tenang, tapi orang yang tekun akan belajar tetap melaju.",
        "📐 Ketekunan membuat langkahmu lebih presisi menuju hasil yang kamu inginkan.",
        "🎒 Bawa sabar, bawa semangat, dan lanjutkan perjalananmu sedikit demi sedikit.",
        "🏞️ Pemandangan terbaik sering hanya bisa dilihat oleh mereka yang mau naik lebih tinggi.",
        "🔩 Keberhasilan dirakit dari disiplin, kesabaran, dan keteguhan yang diulang terus.",
        "📣 Jangan kecil hati bila belum berhasil, mungkin kamu hanya sedang dipersiapkan lebih matang.",
        "🌺 Hasil indah membutuhkan proses yang setia dirawat setiap hari.",
        "🪖 Pantang menyerah adalah senjata yang sering membuat orang biasa mencapai hasil luar biasa.",
        "🏵️ Keberhasilan yang kuat tumbuh dari proses yang tidak mudah ditinggalkan.",
        "🧭 Saat bingung, kembali ke tujuan awal lalu terus bekerja dengan tenang.",
        "🌙 Malam yang panjang tidak menghapus harapan bahwa pagi akan datang membawa peluang baru.",
        "🔋 Istirahat boleh untuk mengisi tenaga, tapi jangan mematikan semangat.",
        "🧱 Jangan remehkan kemajuan kecil, karena dinding besar pun dibangun dari satu batu ke batu berikutnya.",
        "🏃 Konsisten lebih kuat daripada semangat sesaat yang datang lalu hilang.",
        "🚜 Orang yang tekun mengolah hari ini akan memanen hasil di waktu yang tepat.",
        "🎯 Tidak perlu sempurna untuk mulai, tapi kamu harus mulai untuk mendekati hasil yang sempurna.",
        "🪄 Kesungguhan yang dijaga lama-lama akan berubah menjadi pencapaian yang nyata.",
        "🌄 Setiap pagi memberi kesempatan baru untuk bekerja lebih baik daripada kemarin.",
        "📘 Belajar dari gagal adalah bagian penting dari cara orang tangguh mencapai keberhasilan.",
        "🛤️ Jalur sukses tidak selalu lurus, tapi tetap bisa ditempuh oleh orang yang tidak menyerah.",
        "🪴 Semangat yang sederhana namun dijaga setiap hari akan tumbuh menjadi kekuatan besar.",
        "🏆 Hasil terbaik biasanya datang pada orang yang tetap hadir, tetap sabar, dan tetap berusaha.",
        "💎 Tekanan, waktu, dan ketekunan sering mengubah usaha biasa menjadi hasil yang berharga.",
        "🧗 Jika belum sampai puncak, itu artinya tugasmu baru satu: terus naik.",
        "🌟 Keberhasilan lebih dekat kepada orang yang setia pada proses daripada yang mudah bosan di tengah jalan.",
    ]
)

KATA_BIJAK_AKHIR = [
    "🌅 Disiplin kecil yang diulang setiap pagi sering menjadi pembeda hasil besar di kemudian hari.",
    "⏰ Datang tepat waktu adalah bentuk tanggung jawab yang sederhana, tapi dampaknya sangat besar.",
    "🏁 Orang yang menjaga disiplin dari awal biasanya lebih tenang saat menghadapi target besar.",
    "💼 Profesionalisme terlihat dari kebiasaan kecil, termasuk disiplin absen sebelum jam 7 pagi.",
    "🧭 Ketepatan waktu bukan hanya soal jam, tapi soal komitmen pada tugas dan tanggung jawab.",
    "🔥 Semangat kerja keras jadi lebih kuat saat ditemani disiplin yang konsisten setiap hari.",
    "🌱 Hasil besar tumbuh dari kebiasaan baik yang dijaga terus, bukan dari niat sesaat.",
    "🚀 Memulai hari dengan disiplin adalah langkah awal untuk menyelesaikan pekerjaan dengan lebih baik.",
    "🏆 Keberhasilan jangka panjang sering lahir dari kebiasaan sederhana yang tidak pernah diremehkan.",
    "📈 Disiplin pagi hari memberi ritme yang baik untuk performa sepanjang hari.",
    "🙌 Bukan hanya cepat, yang penting konsisten hadir dan bertanggung jawab tepat waktu.",
    "🛡️ Disiplin adalah benteng terbaik saat rasa malas mulai datang mengganggu.",
    "🌞 Awal hari yang rapi biasanya melahirkan hasil kerja yang lebih rapi juga.",
    "🧱 Kebiasaan hadir tepat waktu adalah fondasi kecil dari karakter kerja yang kuat.",
    "🎯 Orang yang menghargai waktu biasanya lebih siap menangkap peluang.",
    "📣 Jangan tunggu diingatkan keadaan, biasakan diri bergerak lebih awal dengan kesadaran.",
    "🏗️ Disiplin bukan beban, tapi alat untuk membangun reputasi kerja yang kokoh.",
    "💎 Ketepatan waktu mungkin terlihat sederhana, tapi nilainya sangat mahal dalam dunia kerja.",
    "🕰️ Jam terus berjalan, dan orang yang siap lebih awal biasanya selangkah lebih unggul.",
    "🌟 Disiplin absen sebelum jam 7 adalah bukti bahwa kita serius dengan tanggung jawab hari ini.",
    "🔋 Mulai lebih awal membuat energi kerja terasa lebih terarah dan tidak tergesa-gesa.",
    "🪜 Naik kelas dalam pekerjaan sering dimulai dari kedisiplinan pada hal-hal yang mendasar.",
    "🏹 Target besar lebih mudah dicapai oleh orang yang tertib pada langkah awalnya.",
    "🤝 Disiplin waktu adalah bentuk penghargaan pada tim, proses kerja, dan diri sendiri.",
    "🌄 Hadir tepat waktu adalah kemenangan kecil yang patut dijaga setiap hari.",
]

def get_google_credentials() -> Credentials:
    global google_credentials
    scope = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    if google_credentials is None:
        google_credentials = Credentials.from_service_account_file(CREDENTIALS_FILE, scopes=scope)
    return google_credentials


google_credentials: Credentials | None = None
google_client: gspread.Client | None = None
google_spreadsheet: gspread.Spreadsheet | None = None
worksheet_cache_map: dict[str, gspread.Worksheet] = {}
external_worksheet_cache_map: dict[tuple[str, str], gspread.Worksheet] = {}
TELEGRAM_CHAT_ID_ALIASES = (
    "telegram chat id",
    "chat id telegram",
    "telegram id",
    "chat id",
)


class TimeoutGoogleHTTPClient(HTTPClient):
    def __init__(self, auth: Credentials, session: requests.Session | None = None) -> None:
        super().__init__(auth, session)
        self.timeout = (GOOGLE_API_CONNECT_TIMEOUT_SECONDS, GOOGLE_API_READ_TIMEOUT_SECONDS)


def get_google_client(force_refresh: bool = False) -> gspread.Client:
    global google_client
    if force_refresh:
        google_client = None
    if google_client is None:
        google_client = gspread.authorize(
            get_google_credentials(),
            http_client=TimeoutGoogleHTTPClient,
        )
    return google_client


def get_google_spreadsheet(force_refresh: bool = False) -> gspread.Spreadsheet:
    global google_spreadsheet, worksheet_cache_map
    if force_refresh:
        google_spreadsheet = None
        worksheet_cache_map = {}
    if google_spreadsheet is None:
        client = get_google_client(force_refresh=force_refresh)
        if SPREADSHEET_ID:
            google_spreadsheet = client.open_by_key(SPREADSHEET_ID)
        else:
            google_spreadsheet = client.open(SPREADSHEET_NAME)
    return google_spreadsheet


def get_google_worksheet(
    worksheet_name: str,
    *,
    force_refresh: bool = False,
    fallback_names: tuple[str, ...] = (),
    create_if_missing: bool = False,
    create_rows: int = 2000,
    create_cols: int = 40,
) -> gspread.Worksheet:
    global worksheet_cache_map
    if force_refresh:
        worksheet_cache_map.pop(worksheet_name, None)
        for fallback_name in fallback_names:
            worksheet_cache_map.pop(fallback_name, None)

    if worksheet_name in worksheet_cache_map:
        return worksheet_cache_map[worksheet_name]

    spreadsheet = get_google_spreadsheet(force_refresh=force_refresh)
    worksheet_names = (worksheet_name,) + tuple(fallback_names)

    for current_name in worksheet_names:
        if current_name in worksheet_cache_map:
            return worksheet_cache_map[current_name]
        try:
            worksheet = spreadsheet.worksheet(current_name)
            worksheet_cache_map[worksheet_name] = worksheet
            worksheet_cache_map[current_name] = worksheet
            return worksheet
        except WorksheetNotFound:
            continue

    if create_if_missing:
        worksheet = spreadsheet.add_worksheet(title=worksheet_name, rows=create_rows, cols=create_cols)
        worksheet_cache_map[worksheet_name] = worksheet
        return worksheet

    raise WorksheetNotFound(f"Worksheet '{worksheet_name}' tidak ditemukan.")


def get_sheet() -> gspread.Worksheet:
    return get_google_worksheet(WORKSHEET_NAME)


def get_data_sheet() -> gspread.Worksheet:
    return get_google_worksheet(DATA_WORKSHEET_NAME)


def get_rekap_sheet() -> gspread.Worksheet:
    return get_google_worksheet(REKAP_WORKSHEET_NAME)


def get_log_sheet() -> gspread.Worksheet:
    return get_google_worksheet(LOG_WORKSHEET_NAME)


def get_sbb_sheet() -> gspread.Worksheet:
    return get_google_worksheet(
        SBB_WORKSHEET_NAME,
        fallback_names=(LEGACY_SBB_WORKSHEET_NAME,),
        create_if_missing=True,
        create_rows=2000,
        create_cols=40,
    )


def get_surat_tugas_sheet() -> gspread.Worksheet:
    return get_google_worksheet(
        SURAT_TUGAS_WORKSHEET_NAME,
        create_if_missing=True,
        create_rows=2000,
        create_cols=24,
    )


def get_jadwal_kehadiran_sheet() -> gspread.Worksheet:
    return get_google_worksheet(
        JADWAL_KEHADIRAN_WORKSHEET_NAME,
        create_if_missing=True,
        create_rows=4000,
        create_cols=16,
    )


class LazyWorksheet:
    def __init__(self, loader: Any) -> None:
        self.loader = loader
        self._worksheet: gspread.Worksheet | None = None

    def get(self) -> gspread.Worksheet:
        if self._worksheet is None:
            self._worksheet = self.loader()
        return self._worksheet

    def set(self, worksheet: gspread.Worksheet) -> None:
        self._worksheet = worksheet

    def __getattr__(self, name: str) -> Any:
        return getattr(self.get(), name)


sheet = LazyWorksheet(get_sheet)
data_sheet = LazyWorksheet(get_data_sheet)
rekap_sheet = LazyWorksheet(get_rekap_sheet)
log_sheet = LazyWorksheet(get_log_sheet)
sbb_sheet = LazyWorksheet(get_sbb_sheet)
surat_tugas_sheet = LazyWorksheet(get_surat_tugas_sheet)
jadwal_kehadiran_sheet = LazyWorksheet(get_jadwal_kehadiran_sheet)
sheet_cache: dict[tuple[str, str], tuple[float, Any]] = {}
GSHEET_WRITE_LOCK = threading.Lock()
GSHEET_OPERATION_LOCK = threading.RLock()
GSHEET_LAST_WRITE_AT = 0.0
READ_CACHEABLE_SHEET_METHODS = {"get_all_records", "get_all_values", "row_values", "col_values", "get"}
WRITE_SHEET_METHODS = {"insert_row", "update_cell", "append_row", "append_rows", "batch_update", "update"}


def refresh_sheet() -> gspread.Worksheet:
    global sheet
    sheet = get_google_worksheet(WORKSHEET_NAME, force_refresh=True)
    return sheet


def refresh_data_sheet() -> gspread.Worksheet:
    global data_sheet
    data_sheet = get_google_worksheet(DATA_WORKSHEET_NAME, force_refresh=True)
    return data_sheet


def refresh_rekap_sheet() -> gspread.Worksheet:
    global rekap_sheet
    rekap_sheet = get_google_worksheet(REKAP_WORKSHEET_NAME, force_refresh=True)
    return rekap_sheet


def refresh_log_sheet() -> gspread.Worksheet:
    global log_sheet
    log_sheet = get_google_worksheet(LOG_WORKSHEET_NAME, force_refresh=True)
    return log_sheet


def refresh_sbb_sheet() -> gspread.Worksheet:
    global sbb_sheet
    sbb_sheet = get_google_worksheet(
        SBB_WORKSHEET_NAME,
        force_refresh=True,
        fallback_names=(LEGACY_SBB_WORKSHEET_NAME,),
        create_if_missing=True,
        create_rows=2000,
        create_cols=40,
    )
    return sbb_sheet


def refresh_surat_tugas_sheet() -> gspread.Worksheet:
    global surat_tugas_sheet
    surat_tugas_sheet = get_google_worksheet(
        SURAT_TUGAS_WORKSHEET_NAME,
        force_refresh=True,
        create_if_missing=True,
        create_rows=2000,
        create_cols=24,
    )
    return surat_tugas_sheet


def refresh_jadwal_kehadiran_sheet() -> gspread.Worksheet:
    global jadwal_kehadiran_sheet
    jadwal_kehadiran_sheet = get_google_worksheet(
        JADWAL_KEHADIRAN_WORKSHEET_NAME,
        force_refresh=True,
        create_if_missing=True,
        create_rows=4000,
        create_cols=16,
    )
    return jadwal_kehadiran_sheet


def build_cache_key(namespace: str, method_name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[str, str]:
    return (
        namespace,
        f"{method_name}|{repr(args)}|{repr(sorted(kwargs.items()))}",
    )


def get_cached_value(
    namespace: str,
    method_name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    *,
    ttl_seconds: int | None = None,
) -> Any | None:
    cache_key = build_cache_key(namespace, method_name, args, kwargs)
    cached = sheet_cache.get(cache_key)
    if not cached:
        return None

    cached_at, value = cached
    ttl = CACHE_TTL_SECONDS if ttl_seconds is None else ttl_seconds
    cache_age = time.time() - cached_at
    if cache_age > ttl:
        if cache_age > SHEET_STALE_CACHE_TTL_SECONDS:
            sheet_cache.pop(cache_key, None)
        return None

    return value


def set_cached_value(namespace: str, method_name: str, args: tuple[Any, ...], kwargs: dict[str, Any], value: Any) -> None:
    cache_key = build_cache_key(namespace, method_name, args, kwargs)
    sheet_cache[cache_key] = (time.time(), value)


def get_derived_cached_value(
    namespace: str,
    method_name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    *,
    ttl_seconds: int | None = None,
) -> tuple[bool, Any]:
    if kwargs:
        return False, None

    all_values = get_cached_value(namespace, "get_all_values", (), {}, ttl_seconds=ttl_seconds)
    if all_values is None:
        return False, None

    if method_name == "row_values" and len(args) == 1:
        row_number = parse_positive_integer(str(args[0]))
        if row_number is None or row_number <= 0:
            return True, []
        row_index = row_number - 1
        if row_index >= len(all_values):
            return True, []
        return True, list(all_values[row_index])

    if method_name == "col_values" and len(args) == 1:
        column_number = parse_positive_integer(str(args[0]))
        if column_number is None or column_number <= 0:
            return True, []
        column_index = column_number - 1
        return True, [
            row[column_index] if len(row) > column_index else ""
            for row in all_values
        ]

    return False, None


def invalidate_cache(*namespaces: str) -> None:
    if not namespaces:
        sheet_cache.clear()
        return

    cache_keys = [key for key in sheet_cache if key[0] in namespaces]
    for key in cache_keys:
        sheet_cache.pop(key, None)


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


def run_gsheet_write(stage: str, operation: Any) -> Any:
    last_error: Exception | None = None
    for attempt in range(1, GSHEET_WRITE_RETRY_COUNT + 1):
        wait_for_gsheet_write_slot()
        try:
            return operation()
        except Exception as exc:
            last_error = exc
            if not is_transient_google_sheet_error(exc):
                raise

            if is_google_sheet_quota_error(exc):
                retry_after = get_google_retry_after_seconds(exc)
                wait_seconds = retry_after or (GSHEET_WRITE_RETRY_BASE_DELAY_SECONDS * attempt)
                logger.warning(
                    "%s terkena quota Google Sheets 429, tunggu %s detik sebelum retry %s/%s",
                    stage,
                    wait_seconds,
                    attempt,
                    GSHEET_WRITE_RETRY_COUNT,
                    exc_info=exc,
                )
            else:
                wait_seconds = min(GSHEET_WRITE_RETRY_BASE_DELAY_SECONDS, 10 * attempt)
                logger.warning(
                    "%s gagal karena error transient Google Sheets, tunggu %s detik sebelum retry %s/%s",
                    stage,
                    wait_seconds,
                    attempt,
                    GSHEET_WRITE_RETRY_COUNT,
                    exc_info=exc,
                )

            if attempt < GSHEET_WRITE_RETRY_COUNT:
                time.sleep(wait_seconds)

    raise last_error if last_error else RuntimeError(f"{stage}: Google Sheet write gagal tanpa detail.")


def open_log_sheet_circuit(exc: Exception) -> None:
    global LOG_SHEET_DISABLED_UNTIL
    if not is_transient_google_sheet_error(exc):
        return
    LOG_SHEET_DISABLED_UNTIL = max(
        LOG_SHEET_DISABLED_UNTIL,
        time.monotonic() + LOG_SHEET_CIRCUIT_BREAK_SECONDS,
    )


def get_sheet_cooldown_remaining(namespace: str) -> float:
    if namespace == "log":
        return max(0.0, LOG_SHEET_DISABLED_UNTIL - time.monotonic())
    return max(0.0, SHEET_DISABLED_UNTIL.get(namespace, 0.0) - time.monotonic())


def open_sheet_circuit(namespace: str, exc: Exception) -> None:
    if not is_transient_google_sheet_error(exc):
        return

    if namespace == "log":
        open_log_sheet_circuit(exc)
        return

    circuit_until = time.monotonic() + SHEET_CIRCUIT_BREAK_SECONDS
    SHEET_DISABLED_UNTIL[namespace] = max(
        SHEET_DISABLED_UNTIL.get(namespace, 0.0),
        circuit_until,
    )


def get_stale_cached_sheet_value(
    namespace: str,
    method_name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> tuple[bool, Any]:
    if method_name not in READ_CACHEABLE_SHEET_METHODS:
        return False, None

    has_derived, derived_value = get_derived_cached_value(
        namespace,
        method_name,
        args,
        kwargs,
        ttl_seconds=SHEET_STALE_CACHE_TTL_SECONDS,
    )
    if has_derived:
        return True, derived_value

    cached_value = get_cached_value(
        namespace,
        method_name,
        args,
        kwargs,
        ttl_seconds=SHEET_STALE_CACHE_TTL_SECONDS,
    )
    if cached_value is not None:
        return True, cached_value

    return False, None


def cached_sheet_call(
    namespace: str,
    method_name: str,
    worksheet_getter: Any,
    worksheet_refresher: Any,
    *args: Any,
    retry_count: int | None = None,
    retry_delay: int | None = None,
    **kwargs: Any,
) -> Any:
    retry_count = retry_count or SHEET_RETRY_COUNT
    retry_delay = SHEET_RETRY_DELAY_SECONDS if retry_delay is None else retry_delay

    if method_name in READ_CACHEABLE_SHEET_METHODS:
        has_derived, derived_value = get_derived_cached_value(namespace, method_name, args, kwargs)
        if has_derived:
            return derived_value

        cached_value = get_cached_value(namespace, method_name, args, kwargs)
        if cached_value is not None:
            return cached_value

    cooldown_remaining = get_sheet_cooldown_remaining(namespace)
    if cooldown_remaining > 0:
        has_stale, stale_value = get_stale_cached_sheet_value(namespace, method_name, args, kwargs)
        if has_stale:
            logger.info(
                "%s sheet memakai stale cache untuk %s saat cooldown %s detik",
                namespace.upper(),
                method_name,
                int(cooldown_remaining),
            )
            return stale_value

        raise RuntimeError(
            f"{namespace.upper()} sheet sedang cooldown {int(cooldown_remaining)} detik karena Google Sheets sempat error."
        )

    last_error: Exception | None = None
    for attempt in range(1, retry_count + 1):
        try:
            with GSHEET_OPERATION_LOCK:
                worksheet = worksheet_refresher() if attempt > 1 else worksheet_getter()
                actual_worksheet = worksheet.get() if isinstance(worksheet, LazyWorksheet) else worksheet
                if method_name == "row_values" and len(args) == 1 and not kwargs:
                    row_number = parse_positive_integer(str(args[0]))
                    if row_number is None or row_number <= 0:
                        result = []
                    else:
                        max_col = max(1, min(getattr(actual_worksheet, "col_count", 50) or 50, 200))
                        range_name = f"A{row_number}:{rowcol_to_a1(row_number, max_col)}"
                        values = actual_worksheet.get(range_name)
                        result = list(values[0]) if values else []
                else:
                    method = getattr(actual_worksheet, method_name)
                    result = method(*args, **kwargs)

                if method_name in READ_CACHEABLE_SHEET_METHODS:
                    set_cached_value(namespace, method_name, args, kwargs, result)
                if method_name in WRITE_SHEET_METHODS:
                    invalidate_cache(namespace)

            return result
        except Exception as exc:
            last_error = exc
            logger.warning(
                "%s sheet call failed: %s attempt %s/%s",
                namespace.upper(),
                method_name,
                attempt,
                retry_count,
                exc_info=exc,
            )

            if is_transient_google_sheet_error(exc):
                open_sheet_circuit(namespace, exc)
                has_stale, stale_value = get_stale_cached_sheet_value(namespace, method_name, args, kwargs)
                if has_stale:
                    logger.info(
                        "%s sheet memakai stale cache untuk %s setelah error transient",
                        namespace.upper(),
                        method_name,
                    )
                    return stale_value

            if attempt < retry_count:
                time.sleep(retry_delay)

    if last_error is not None:
        open_sheet_circuit(namespace, last_error)
    raise last_error if last_error else RuntimeError(f"Unknown {namespace} sheet error")


def sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    return cached_sheet_call("form", method_name, lambda: sheet, refresh_sheet, *args, **kwargs)


def data_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    return cached_sheet_call("data", method_name, lambda: data_sheet, refresh_data_sheet, *args, **kwargs)


def rekap_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    return cached_sheet_call("rekap", method_name, lambda: rekap_sheet, refresh_rekap_sheet, *args, **kwargs)


def log_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    return cached_sheet_call(
        "log",
        method_name,
        lambda: log_sheet,
        refresh_log_sheet,
        *args,
        retry_count=LOG_SHEET_RETRY_COUNT,
        **kwargs,
    )

async def async_cached_sheet_call(
    namespace: str,
    method_name: str,
    worksheet_getter: Any,
    worksheet_refresher: Any,
    *args: Any,
    retry_count: int | None = None,
    retry_delay: int | None = None,
    **kwargs: Any,
) -> Any:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        lambda: cached_sheet_call(
            namespace,
            method_name,
            worksheet_getter,
            worksheet_refresher,
            *args,
            retry_count=retry_count,
            retry_delay=retry_delay,
            **kwargs,
        ),
    )

async def async_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    return await async_cached_sheet_call("form", method_name, lambda: sheet, refresh_sheet, *args, **kwargs)

async def async_data_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    return await async_cached_sheet_call("data", method_name, lambda: data_sheet, refresh_data_sheet, *args, **kwargs)

async def async_rekap_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    return await async_cached_sheet_call("rekap", method_name, lambda: rekap_sheet, refresh_rekap_sheet, *args, **kwargs)

async def async_log_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    return await async_cached_sheet_call(
        "log",
        method_name,
        lambda: log_sheet,
        refresh_log_sheet,
        *args,
        retry_count=LOG_SHEET_RETRY_COUNT,
        **kwargs,
    )


def sbb_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    return cached_sheet_call("sbb", method_name, lambda: sbb_sheet, refresh_sbb_sheet, *args, **kwargs)


def surat_tugas_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    return cached_sheet_call(
        "surat_tugas",
        method_name,
        lambda: surat_tugas_sheet,
        refresh_surat_tugas_sheet,
        *args,
        **kwargs,
    )


def jadwal_kehadiran_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    return cached_sheet_call(
        "jadwal",
        method_name,
        lambda: jadwal_kehadiran_sheet,
        refresh_jadwal_kehadiran_sheet,
        *args,
        **kwargs,
    )


def normalize_text(value: str) -> str:
    return " ".join(value.strip().split())


def normalize_name_key(value: str) -> str:
    return normalize_text(value).upper()


def normalize_nik_key(value: str) -> str:
    return "".join(char for char in str(value).strip() if char.isdigit())


def find_record_value(record: dict[str, Any], *aliases: str) -> str:
    normalized_record = {str(key).strip().lower(): value for key, value in record.items()}
    for alias in aliases:
        if alias in normalized_record and str(normalized_record[alias]).strip():
            return str(normalized_record[alias]).strip()
    return ""


def build_teknisi_display_name(nama: str, occurrence: int) -> str:
    normalized = normalize_name_key(nama)
    if normalized == "HAIRANI" and occurrence == 2:
        return "MANG HAIRANI"
    return normalize_text(nama)


STATIC_TEKNISI_REAL_JOB_GROUPS: dict[str, list[str]] = {
    "ASSURANCE [SEKTOR]": [
        "ABDA SABIKUL HASAN MAULANA",
        "NUGROHO ATMOJO",
        "HENDRA KURNIANTO NEDI ARDI",
        "MUHAMMAD HARMOKO",
        "AGUS IRFAN",
        "HENDRIK IRAWAN",
        "WAHYU RENO BASUKI",
        "KURNIAWAN NOVIANTO",
        "IBNU NOORHIDAYAT",
        "HAIRANI",
        "MUHAMMAD AYUB",
        "BUDIMAN SUJAT NIVAN",
        "ARIS WINATAE",
        "ARIF",
        "ADITYA",
        "IRVAN WAHYU DINATA",
        "MUHAMMAD LUTFIE",
        "SYAIFUL YUSUF",
        "AHMAD DJALALUDIN AKBAR",
        "NOPRIYANTO",
        "RIDWAN SYANDY",
        "AHMAD RIJANI",
    ],
    "BGES CCAN": [
        "FADILLAH",
        "MUHASIM",
        "SYAHRANI",
        "ADJIE BUDIMAN NOOR",
        "DIDIK HENDRA LESMANA",
        "WAHYU PRATAMA",
    ],
    "BGES SPBU": ["AGUS KURNIAWAN", "ANDI PRATAMA"],
    "HSA": ["MOHAMAD NOOR"],
    "KORLAP": ["AMIE", "ALRASYID SIDIK HELWANSYAH"],
    "MTEL": ["IMAM SAFII", "SUHARYANTO"],
    "WIFI ID": ["MUHAMAD MUKHLIS", "HANGGA REKSA PUTRA PRADANA"],
    "MT MYREP": [
        "AMIN SAIFULLOH",
        "MUHAMAD AHRANI",
        "DODY FITRIANOOR",
        "MUHAMAD RIZKI",
        "NOOR WANDY",
        "AHMAD NUR HUDA",
    ],
    "MAINTENANCE": [
        "NUR RAHMANI",
        "ARDIWAN MAHENDRA",
        "ANDRY LASMANA S",
        "SLAMET MUGIANTO",
        "YOYON SETIAWAN",
        "ARIF RAHMAN HAKIM",
        "MANG HAIRANI",
        "MUHAMMAD YASIR",
        "SATRIADI",
        "RANGGEANTO",
    ],
    "NODE B": [
        "KIFLI",
        "DADANG PERMANA",
        "DARMAWAN HERIZAL",
        "RADITHA",
        "M. YUSUF ERLANGGAN",
        "ARDIANSYAH",
        "SLAMET RIYADI",
        "RYAN",
    ],
    "PROVISIONING": [
        "SUYADI",
        "BOBI PRATAMA",
        "PERI WAHYUGI",
        "CRISTIAN DILLAH NAPASHA",
        "RIPANI",
        "MUHAMMAD DZIKRI",
        "MUHAMMAD FAJAR HIKMAWAN",
        "DENI ANDREAS",
        "AHMAD FAHMI",
        "GAGAS SATRIA WIBOWO",
        "SIGIT PRASETYA",
        "IRWAN MAULANA",
        "MUHAMMAD LATIF",
        "RUDIANSYAH",
        "DONI MARTIN",
        "WISNU DARMAJI",
        "JEFPRI INDRA LESMANA",
        "SONI DEWANTARA",
        "GATOT SUKOYONO",
        "MUHAMMAD YUSUF ABRIANSAH",
        "PANJI SAPUTRA",
        "NORDIN HABIBI",
    ],
    "MO": ["SISWANTO"],
    "OSA": ["ANDRI ANGGARA"],
    "RESIGN": ["MUHAMMAD TARMIZI"],
    "WILSUS": ["RIAN SARWANDI", "RIAN FIRMANTO", "AHMAD SYAZALLI", "SLAMET RIANTO"],
}


STATIC_TEKNISI_NAME_ALIASES = {
    "MUHAMAD LUTHFIE": "MUHAMMAD LUTFIE",
    "SYAIFULLAH YUSUF": "SYAIFUL YUSUF",
    "CHRISTIAN DILLAH NAPASHA": "CRISTIAN DILLAH NAPASHA",
    "MUHAMMAD FAJAR": "MUHAMMAD FAJAR HIKMAWAN",
    "GAGAS SATRIO WIBOWO": "GAGAS SATRIA WIBOWO",
    "RADITHA WIDIARNO": "RADITHA",
    "MUHAMMAD YUSUF ERLANGGA": "M. YUSUF ERLANGGAN",
    "FEBRI HARIYANTO": "RYAN",
}


REAL_JOB_LABEL_ALIASES = {
    "ASSURANCE [SEKTOR]": "TEKNISI_B2C",
    "TEKNISI_ASSURANCE": "TEKNISI_B2C",
    "ASSURANCE B2C": "TEKNISI_B2C",
    "PROVISIONING": "TEKNISI_PROVISIONING",
    "TEKNISI_PROV": "TEKNISI_PROVISIONING",
    "NODE B": "TEKNISI_TSEL",
    "TEKNISI_NODE B": "TEKNISI_TSEL",
    "TEKNISI_NODEB": "TEKNISI_TSEL",
    "BGES SPBU": "TEKNISI_SPBU",
    "MTEL": "TEKNISI_MITRATEL",
    "TEKNISI_MTEL": "TEKNISI_MITRATEL",
    "MT MYREP": "TEKNISI_PROV_MYREPUBLIC",
    "TEKNISI_MYREP": "TEKNISI_PROV_MYREPUBLIC",
    "WIFI ID": "TEKNISI_WIFI",
    "WILSUS": "TEKNISI_WILSUS",
    "MAINTENANCE": "TEKNISI_MAINTENANCE",
    "BGES CCAN": "TEKNISI_BGES_SERVICES",
    "TEKNISI_FTM": "TEKNISI_BGES_SERVICES",
}


def normalize_real_job_label(real_job: str) -> str:
    normalized = normalize_text(real_job).upper()
    return REAL_JOB_LABEL_ALIASES.get(normalized, normalized)


TARGET_ATTENDANCE_SERVICE_AREA = "PALANGKARAYA"
BRANCH_ATTENDANCE_SERVICE_AREAS = ("PALANGKARAYA", "MUARA TEWEH")


def is_target_attendance_technician(
    technician: dict[str, Any],
    service_areas: tuple[str, ...] | None = None,
) -> bool:
    if technician.get("active") is not True:
        return False
    service_area = normalize_text(str(technician.get("service_area") or "")).upper()
    allowed = service_areas or (TARGET_ATTENDANCE_SERVICE_AREA,)
    normalized_allowed = {
        value
        for label in allowed
        for value in (normalize_text(label).upper(), f"SA {normalize_text(label).upper()}")
    }
    return service_area in normalized_allowed


def fetch_valid_db_tacc_technicians(
    target_date: datetime | None = None,
    *,
    service_areas: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    """Active DB technicians in the requested Service Area scope.

    For a dated attendance report, the daily Tactical roster is authoritative.
    The latest TACC master remains the fallback for pages without daily rows.
    """
    if postgres_store is None or not db_read_available():
        return []
    technicians = postgres_store.fetch_active_technicians()
    target_technicians = [
        technician
        for technician in technicians
        if is_target_attendance_technician(technician, service_areas)
    ]
    if target_date is not None:
        # A daily roster must not be derived from attendance rows: doing so
        # removes precisely the technicians who have not submitted a status.
        return target_technicians
    tactical_rows: list[dict[str, Any]] = []
    if not tactical_rows:
        _, tactical_rows = postgres_store.fetch_latest_tactical_master_rows()
    tactical_niks = {
        postgres_store.normalize_nik(row.get("nik"))
        for row in tactical_rows
        if postgres_store.normalize_nik(row.get("nik"))
    }
    if not tactical_niks:
        return []
    return [
        technician
        for technician in target_technicians
        if postgres_store.normalize_nik(technician.get("nik")) in tactical_niks
    ]


def build_static_teknisi_records() -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    seen: set[str] = set()
    for real_job, names in STATIC_TEKNISI_REAL_JOB_GROUPS.items():
        for name in names:
            normalized_name = normalize_name_key(name)
            if normalized_name in seen:
                continue
            seen.add(normalized_name)
            records.append(
                {
                    "nama teknisi": name,
                    "job id real": real_job,
                    "real job": real_job,
                }
            )
    for name in TEKNISI_OPTIONS:
        normalized_name = normalize_name_key(name)
        if normalized_name in seen:
            continue
        seen.add(normalized_name)
        records.append({"nama teknisi": name, "job id real": "", "real job": ""})
    return records


def db_technicians_to_master_records(technicians: list[dict[str, Any]]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for technician in technicians:
        full_name = normalize_text(technician.get("full_name", ""))
        if not full_name:
            continue
        raw = technician.get("raw") if isinstance(technician.get("raw"), dict) else {}
        record = dict(raw)
        telegram_chat_id = str(
            technician.get("telegram_chat_id")
            or technician.get("chat_id")
            or technician.get("telegram_user_id")
            or ""
        ).strip()
        record.update(
            {
                "nama teknisi": full_name,
                "nik": str(technician.get("nik") or "").strip(),
                "real job": str(technician.get("job_id_real") or "").strip(),
                "job id real": str(technician.get("job_id_real") or "").strip(),
                "job tactical": str(technician.get("job_tactical") or "").strip(),
                "stream": str(technician.get("stream") or "").strip(),
                "sto": str(technician.get("sto") or "").strip(),
                "service area": str(technician.get("service_area") or "").strip(),
                "mitra": str(technician.get("mitra") or "").strip(),
                "telegram username": str(technician.get("telegram_username") or "").strip().lstrip("@"),
                "telegram user id": telegram_chat_id,
                "chat id": telegram_chat_id,
            }
        )
        records.append(record)
    return records


def load_data_master_records_cache(max_age_seconds: int | None = None) -> list[dict[str, Any]]:
    try:
        if not DATA_MASTER_CACHE_FILE.exists():
            return []
        payload = json.loads(DATA_MASTER_CACHE_FILE.read_text(encoding="utf-8"))
        if max_age_seconds is not None and isinstance(payload, dict):
            updated_at = str(payload.get("updated_at", "")).strip()
            if updated_at:
                try:
                    cache_age = datetime.now(LOCAL_TIMEZONE) - datetime.fromisoformat(updated_at)
                    if cache_age.total_seconds() > max_age_seconds:
                        return []
                except Exception:
                    return []
        records = payload.get("records") if isinstance(payload, dict) else None
        if isinstance(records, list):
            return [record for record in records if isinstance(record, dict)]
    except Exception:
        logger.warning("Cache DATA master lokal belum bisa dibaca", exc_info=True)
    return []


def save_data_master_records_cache(records: list[dict[str, Any]]) -> None:
    try:
        DATA_MASTER_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "updated_at": datetime.now(LOCAL_TIMEZONE).isoformat(),
            "records": records,
        }
        DATA_MASTER_CACHE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        logger.warning("Cache DATA master lokal belum bisa disimpan", exc_info=True)


def load_data_master_records_memory() -> list[dict[str, Any]]:
    if not DATA_MASTER_MEMORY_RECORDS:
        return []
    if time.monotonic() - DATA_MASTER_MEMORY_UPDATED > DATA_MASTER_MEMORY_TTL_SECONDS:
        return []
    return [dict(record) for record in DATA_MASTER_MEMORY_RECORDS]


def save_data_master_records_memory(records: list[dict[str, Any]]) -> None:
    global DATA_MASTER_MEMORY_RECORDS, DATA_MASTER_MEMORY_UPDATED
    DATA_MASTER_MEMORY_RECORDS = [dict(record) for record in records if isinstance(record, dict)]
    DATA_MASTER_MEMORY_UPDATED = time.monotonic()


def update_data_master_contact_cache(nama_teknisi: str, username: str, chat_id: str) -> bool:
    normalized_target = normalize_name_key(nama_teknisi)
    if not normalized_target or (not username and not chat_id):
        return False

    records = load_data_master_records_cache()
    if not records:
        return False

    updated = False
    normalized_username = username.strip().lstrip("@")
    normalized_chat_id = chat_id.strip()
    for record in records:
        candidate_names = {
            normalize_name_key(find_record_value(record, "nama teknisi", "nama", "teknisi")),
            normalize_name_key(str(record.get("_display_nama", ""))),
        }
        alias_target = STATIC_TEKNISI_NAME_ALIASES.get(normalized_target)
        if alias_target:
            candidate_names.add(normalize_name_key(alias_target))
        if normalized_target not in candidate_names:
            continue

        if normalized_username:
            record["telegram username"] = normalized_username
            record["username"] = normalized_username
        if normalized_chat_id:
            record["chat id"] = normalized_chat_id
            record["telegram user id"] = normalized_chat_id
        updated = True
        break

    if updated:
        save_data_master_records_cache(records)
    return updated


def sync_teknisi_contact_after_isi(nama_teknisi: str, username: str, chat_id: str) -> None:
    if not nama_teknisi or (not username and not chat_id):
        return

    try:
        update_data_master_contact_cache(nama_teknisi, username, chat_id)
    except Exception:
        logger.warning("Gagal update kontak Telegram di cache DATA lokal", exc_info=True)

    if db_write_available():
        try:
            postgres_store.update_technician_contact(nama_teknisi, username=username, chat_id=chat_id)
        except Exception as exc:
            mark_db_write_error(exc, "Kontak teknisi PostgreSQL ArenHost")
            logger.warning("Gagal update kontak Telegram di Postgres", exc_info=True)

    if DATA_CONTACT_SYNC_ENABLED:
        try:
            update_data_telegram_contact_for_teknisi(nama_teknisi, username, chat_id)
        except Exception:
            logger.warning("Gagal update kontak Telegram ke Google DATA; cache lokal/DB tetap dipakai", exc_info=True)


def load_form_absen_values_cache() -> list[list[str]]:
    try:
        if not FORM_ABSEN_CACHE_FILE.exists():
            return []
        payload = json.loads(FORM_ABSEN_CACHE_FILE.read_text(encoding="utf-8"))
        rows = payload.get("rows") if isinstance(payload, dict) else None
        if isinstance(rows, list):
            return [
                [str(cell) for cell in row]
                for row in rows
                if isinstance(row, list)
            ]
    except Exception:
        logger.warning("Cache FORM ABSEN lokal belum bisa dibaca", exc_info=True)
    return []


def save_form_absen_values_cache(rows: list[list[Any]]) -> None:
    try:
        normalized_rows = [[str(cell) for cell in row] for row in rows if isinstance(row, list)]
        if not normalized_rows:
            return
        existing_rows = load_form_absen_values_cache()
        if len(normalized_rows) <= 1 and len(existing_rows) > 1:
            logger.warning(
                "Cache FORM ABSEN tidak ditimpa karena data baru hanya header, existing rows=%s",
                len(existing_rows),
            )
            return
        header = normalized_rows[:1]
        body = normalized_rows[1:]
        if len(body) > FORM_ABSEN_CACHE_MAX_ROWS:
            body = body[-FORM_ABSEN_CACHE_MAX_ROWS:]
        FORM_ABSEN_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "updated_at": datetime.now(LOCAL_TIMEZONE).isoformat(),
            "rows": header + body,
        }
        FORM_ABSEN_CACHE_FILE.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except Exception:
        logger.warning("Cache FORM ABSEN lokal belum bisa disimpan", exc_info=True)


def append_form_absen_values_cache(headers: list[str], row: list[Any]) -> None:
    if not headers or not row:
        return
    cached_rows = load_form_absen_values_cache()
    if not cached_rows:
        cached_rows = [[str(cell) for cell in headers]]
    cached_rows.append([str(cell) for cell in row])
    save_form_absen_values_cache(cached_rows)


def get_form_absen_values_for_report() -> tuple[list[str], list[list[str]]]:
    if FORM_ABSEN_LIVE_READ_ENABLED:
        try:
            rows = sheet_call("get_all_values")
            if rows:
                normalized_rows = [[str(cell) for cell in row] for row in rows]
                save_form_absen_values_cache(normalized_rows)
                return normalized_rows[0], normalized_rows
        except Exception as exc:
            logger.warning("Gagal membaca FORM ABSEN live, pakai cache lokal bila ada", exc_info=exc)

    cached_rows = load_form_absen_values_cache()
    if cached_rows:
        return cached_rows[0], cached_rows
    raise RuntimeError("FORM ABSEN belum bisa dibaca dan cache lokal belum tersedia.")


def prepare_teknisi_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    processed: list[dict[str, Any]] = []
    name_counts: dict[str, int] = {}
    excluded_keys = {normalize_name_key(name) for name in EXCLUDED_TEKNISI_NAMES}

    for record in records:
        nama = find_record_value(record, "nama teknisi", "nama", "teknisi")
        if not nama:
            continue

        normalized_name = normalize_name_key(nama)
        if normalized_name in excluded_keys:
            continue

        name_counts[normalized_name] = name_counts.get(normalized_name, 0) + 1
        display_name = build_teknisi_display_name(nama, name_counts[normalized_name])

        record_copy = dict(record)
        record_copy["_display_nama"] = display_name
        processed.append(record_copy)

    return processed


def get_teknisi_master_records() -> list[dict[str, Any]]:
    memory_records = load_data_master_records_memory()
    if memory_records:
        return prepare_teknisi_records(memory_records)

    if db_read_available():
        try:
            db_records = db_technicians_to_master_records(postgres_store.fetch_technicians())
            if db_records:
                save_data_master_records_memory(db_records)
                save_data_master_records_cache(db_records)
                return prepare_teknisi_records(db_records)
        except Exception as exc:
            mark_db_read_error(exc, "Master teknisi PostgreSQL ArenHost")
            logger.warning("Gagal membaca master teknisi dari PostgreSQL ArenHost, fallback ke cache/Sheets", exc_info=exc)

    cached_records = load_data_master_records_cache(DATA_MASTER_CACHE_TTL_SECONDS)
    if cached_records:
        save_data_master_records_memory(cached_records)
        return prepare_teknisi_records(cached_records)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return prepare_teknisi_records(build_static_teknisi_records())

    try:
        records = data_sheet_call("get_all_records")
    except Exception as exc:
        logger.warning("Gagal membaca sheet DATA, pakai cache master lokal/static", exc_info=exc)
        cached_records = load_data_master_records_cache()
        if cached_records:
            return prepare_teknisi_records(cached_records)
        return prepare_teknisi_records(build_static_teknisi_records())

    teknisi_records = prepare_teknisi_records(records)
    if not teknisi_records:
        cached_records = load_data_master_records_cache()
        if cached_records:
            save_data_master_records_memory(cached_records)
            return prepare_teknisi_records(cached_records)
        return prepare_teknisi_records(build_static_teknisi_records())

    save_data_master_records_memory(records)
    save_data_master_records_cache(records)
    return teknisi_records


def get_teknisi_options(
    available_only: bool = False,
    target_date: datetime | None = None,
) -> list[str]:
    nama_list = [
        record.get("_display_nama") or find_record_value(record, "nama teknisi", "nama", "teknisi")
        for record in get_teknisi_master_records()
    ]
    cleaned = list(dict.fromkeys([nama for nama in nama_list if nama]))
    if not available_only:
        return cleaned

    target = target_date or get_target_absen_date()
    if db_read_available():
        try:
            attendance_rows = postgres_store.fetch_attendance_for_date(target)
            hadir_keys = {
                postgres_store.normalize_name(row.get("full_name") or row.get("normalized_name") or "")
                for row in attendance_rows
            }
            tactical_rows = postgres_store.fetch_tactical_status_for_date(target)
            technician_by_nik = {
                postgres_store.normalize_nik(item.get("nik")): postgres_store.normalize_name(item.get("full_name"))
                for item in postgres_store.fetch_technicians()
                if postgres_store.normalize_nik(item.get("nik"))
            }
            for row in tactical_rows:
                if not row.get("is_present"):
                    continue
                tactical_name = postgres_store.normalize_name(row.get("full_name"))
                mapped_name = technician_by_nik.get(postgres_store.normalize_nik(row.get("nik")), "")
                if mapped_name or tactical_name:
                    hadir_keys.add(mapped_name or tactical_name)
            return [nama for nama in cleaned if postgres_store.normalize_name(nama) not in hadir_keys]
        except Exception as exc:
            mark_db_read_error(exc, "Filter teknisi tersedia PostgreSQL ArenHost")
            logger.warning("Gagal filter teknisi tersedia dari PostgreSQL ArenHost, fallback cache/Sheets", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return cleaned

    headers = sheet_call("row_values", 1)
    hadir_hari_ini = get_absen_today_map(headers, target.strftime("%d/%m/%Y"))
    return [nama for nama in cleaned if nama not in hadir_hari_ini]


def get_teknisi_profile(nama_teknisi: str) -> dict[str, str]:
    target_keys = {normalize_name_key(nama_teknisi)}
    alias_target = STATIC_TEKNISI_NAME_ALIASES.get(normalize_text(nama_teknisi).upper())
    if alias_target:
        target_keys.add(normalize_name_key(alias_target))
    for record in get_teknisi_master_records():
        nama = find_record_value(record, "nama teknisi", "nama", "teknisi")
        display_name = str(record.get("_display_nama", "")).strip()
        if normalize_name_key(nama) in target_keys or normalize_name_key(display_name) in target_keys:
            raw_real_job = find_record_value(
                record,
                "real job",
                "real_job",
                "job id real",
            )
            return {
                "nik": find_record_value(record, "nik"),
                "real_job": normalize_real_job_label(raw_real_job),
                "job_tactical": find_record_value(
                    record,
                    "job tactical",
                    "job_tactical",
                    "job id tactical",
                ),
                "sto": find_record_value(record, "sto"),
                "service_area": find_record_value(record, "service area", "sub area", "area"),
                "mitra": find_record_value(record, "mitra"),
                "stream_default": find_record_value(record, "stream"),
                "telegram_username": find_record_value(
                    record,
                    "telegram username",
                    "username telegram",
                    "telegram user",
                    "username",
                ).lstrip("@"),
                "telegram_chat_id": find_record_value(
                    record,
                    *TELEGRAM_CHAT_ID_ALIASES,
                ),
            }
    return {
        "nik": "",
        "real_job": "",
        "job_tactical": "",
        "sto": "",
        "stream_default": "",
        "telegram_username": "",
        "telegram_chat_id": "",
    }


def get_ops_approver_role_from_record(record: dict[str, Any]) -> str:
    candidate_values = [
        find_record_value(
            record,
            "job id real",
            "real job",
            "real_job",
            "jabatan",
            "role",
            "approval role",
            "posisi",
            "position",
            "job tactical",
            "job_tactical",
            "job id tactical",
            "status",
            "status approval",
            "akses",
            "level",
        )
    ]
    for value in candidate_values:
        normalized = normalize_text(value).upper()
        if normalized in OPS_APPROVER_ROLES:
            return normalized
    return ""


def get_ops_approver_contacts() -> list[dict[str, str]]:
    contacts: list[dict[str, str]] = []
    seen_chat_ids: set[str] = set()

    for record in get_teknisi_master_records():
        approver_role = get_ops_approver_role_from_record(record)
        if not approver_role:
            continue

        chat_id = normalize_text(
            find_record_value(
                record,
                *TELEGRAM_CHAT_ID_ALIASES,
            )
        )
        if not chat_id or chat_id in seen_chat_ids:
            continue

        username = normalize_text(
            find_record_value(
                record,
                "telegram username",
                "username telegram",
                "username",
            )
        ).lstrip("@")
        nama = normalize_text(
            str(record.get("_display_nama") or find_record_value(record, "nama teknisi", "nama", "teknisi"))
        )
        contacts.append(
            {
                "chat_id": chat_id,
                "username": username,
                "label": nama or chat_id,
                "role": approver_role,
            }
        )
        seen_chat_ids.add(chat_id)

    return contacts


def is_ops_approver_user(update: Update) -> bool:
    if update.effective_user is None:
        return False
    if is_owner_user(update):
        return True

    current_chat_id = str(update.effective_user.id).strip()
    current_username = normalize_text(update.effective_user.username or "").lstrip("@").lower()
    for contact in get_ops_approver_contacts():
        approver_chat_id = normalize_text(contact.get("chat_id", ""))
        approver_username = normalize_text(contact.get("username", "")).lstrip("@").lower()
        if approver_chat_id and approver_chat_id == current_chat_id:
            return True
        if current_username and approver_username and approver_username == current_username:
            return True
    return False


def get_telegram_columns_from_form(headers: list[str]) -> tuple[int | None, int | None]:
    username_column = None
    chat_id_column = None
    for index, header in enumerate(headers, start=1):
        if header_matches(header, "telegram user", "username telegram", "username"):
            username_column = index
        elif header_matches(header, "telegram id", "chat id", "user id", "telegram chat id"):
            chat_id_column = index
    return username_column, chat_id_column


def get_log_contact_columns(headers: list[str]) -> tuple[int | None, int | None, int | None, int | None]:
    command_column = None
    detail_column = None
    username_column = None
    chat_id_column = None
    for index, header in enumerate(headers, start=1):
        if header_matches(header, "command", "perintah", "menu"):
            command_column = index
        elif header_matches(header, "detail", "keterangan", "catatan"):
            detail_column = index
        elif header_matches(header, "username", "telegram user", "user"):
            username_column = index
        elif header_matches(header, "chat id", "id chat"):
            chat_id_column = index
    return command_column, detail_column, username_column, chat_id_column


def get_data_contact_columns(headers: list[str]) -> tuple[int | None, int | None, int | None]:
    nama_column = None
    username_column = None
    chat_id_column = None
    for index, header in enumerate(headers, start=1):
        if header_matches(header, "nama teknisi", "nama", "teknisi"):
            nama_column = index
        elif header_matches(header, "telegram username", "username telegram", "telegram user", "username"):
            username_column = index
        elif header_matches(header, *TELEGRAM_CHAT_ID_ALIASES):
            chat_id_column = index
    return nama_column, username_column, chat_id_column


def find_data_row_index_by_nik(
    nik: str,
    headers: list[str],
    all_rows: list[list[str]],
) -> int | None:
    nik_column = find_form_column_index(headers, "nik")
    if nik_column is None:
        return None

    target_nik = normalize_nik_key(nik)
    if not target_nik:
        return None

    for row_index, row in enumerate(all_rows[1:], start=2):
        existing_nik = row[nik_column - 1].strip() if len(row) >= nik_column else ""
        if normalize_nik_key(existing_nik) == target_nik:
            return row_index
    return None


def find_data_row_index_by_chat_id(
    chat_id: str,
    headers: list[str],
    all_rows: list[list[str]],
) -> int | None:
    _, _, chat_id_column = get_data_contact_columns(headers)
    if chat_id_column is None:
        return None

    target_chat_id = str(chat_id).strip()
    if not target_chat_id:
        return None

    for row_index, row in enumerate(all_rows[1:], start=2):
        existing_chat_id = row[chat_id_column - 1].strip() if len(row) >= chat_id_column else ""
        if existing_chat_id == target_chat_id:
            return row_index
    return None


def find_data_row_index_by_teknisi_name(
    nama_teknisi: str,
    headers: list[str],
    all_rows: list[list[str]],
) -> int | None:
    nama_column, _, _ = get_data_contact_columns(headers)
    if nama_column is None:
        return None

    hairani_count = 0
    for row_index, row in enumerate(all_rows[1:], start=2):
        raw_name = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        if not raw_name:
            continue

        occurrence = 1
        if normalize_name_key(raw_name) == "HAIRANI":
            hairani_count += 1
            occurrence = hairani_count

        display_name = build_teknisi_display_name(raw_name, occurrence)
        if raw_name == nama_teknisi or display_name == nama_teknisi:
            return row_index
    return None


def update_data_contact_row(row_index: int, headers: list[str], username: str, chat_id: str) -> None:
    _, username_column, chat_id_column = get_data_contact_columns(headers)
    if username_column is None and chat_id_column is None:
        return

    updates: list[dict[str, Any]] = []
    if username_column is not None and username.strip():
        updates.append(
            {
                "range": rowcol_to_a1(row_index, username_column),
                "values": [[username.lstrip("@")]],
            }
        )
    if chat_id_column is not None and chat_id.strip():
        updates.append(
            {
                "range": rowcol_to_a1(row_index, chat_id_column),
                "values": [[chat_id]],
            }
        )

    if updates:
        data_sheet_call("batch_update", updates)


def update_data_telegram_contact_for_teknisi(nama_teknisi: str, username: str, chat_id: str) -> None:
    if not nama_teknisi or (not username and not chat_id):
        return

    headers = data_sheet_call("row_values", 1)
    all_rows = data_sheet_call("get_all_values")
    row_index = find_data_row_index_by_teknisi_name(nama_teknisi, headers, all_rows)
    if row_index is None:
        return

    _, username_column, chat_id_column = get_data_contact_columns(headers)
    current_username = (
        all_rows[row_index - 1][username_column - 1].strip().lstrip("@")
        if username_column is not None and len(all_rows[row_index - 1]) >= username_column
        else ""
    )
    current_chat_id = (
        all_rows[row_index - 1][chat_id_column - 1].strip()
        if chat_id_column is not None and len(all_rows[row_index - 1]) >= chat_id_column
        else ""
    )

    normalized_username = username.strip().lstrip("@")
    normalized_chat_id = chat_id.strip()
    username_changed = bool(normalized_username) and current_username != normalized_username
    chat_id_changed = bool(normalized_chat_id) and current_chat_id != normalized_chat_id
    if not username_changed and not chat_id_changed:
        return

    update_data_contact_row(row_index, headers, normalized_username, normalized_chat_id)


def update_data_telegram_contact_by_chat_id(chat_id: str, username: str) -> None:
    normalized_chat_id = chat_id.strip()
    normalized_username = username.strip().lstrip("@")
    if not normalized_chat_id or not DATA_CONTACT_SYNC_ENABLED:
        return

    cache_key = f"{normalized_chat_id}|{normalized_username}"
    now = time.monotonic()
    last_attempt = DATA_CONTACT_SYNC_CACHE.get(cache_key, 0.0)
    if now - last_attempt < DATA_CONTACT_SYNC_TTL_SECONDS:
        return

    headers = data_sheet_call("row_values", 1)
    _, username_column, chat_id_column = get_data_contact_columns(headers)
    if chat_id_column is None:
        DATA_CONTACT_SYNC_CACHE[cache_key] = now
        return

    all_rows = data_sheet_call("get_all_values")
    DATA_CONTACT_SYNC_CACHE[cache_key] = now
    for row_index, row in enumerate(all_rows[1:], start=2):
        existing_chat_id = row[chat_id_column - 1].strip() if len(row) >= chat_id_column else ""
        if existing_chat_id != normalized_chat_id:
            continue

        current_username = (
            row[username_column - 1].strip().lstrip("@")
            if username_column is not None and len(row) >= username_column
            else ""
        )
        if not normalized_username or current_username == normalized_username:
            return

        update_data_contact_row(row_index, headers, normalized_username, normalized_chat_id)
        return


def sync_data_contacts_from_log() -> None:
    if not DATA_CONTACT_SYNC_ENABLED or not GSHEET_READ_FALLBACK_ENABLED:
        return

    try:
        log_headers = log_sheet_call("row_values", 1)
        command_column, detail_column, username_column, chat_id_column = get_log_contact_columns(log_headers)
        if (
            command_column is None
            or detail_column is None
            or username_column is None
            or chat_id_column is None
        ):
            return

        all_log_rows = log_sheet_call("get_all_values")
        synced_names: set[str] = set()
        for row in reversed(all_log_rows[1:]):
            command = row[command_column - 1].strip() if len(row) >= command_column else ""
            detail = row[detail_column - 1].strip() if len(row) >= detail_column else ""
            username = row[username_column - 1].strip().lstrip("@") if len(row) >= username_column else ""
            chat_id = row[chat_id_column - 1].strip() if len(row) >= chat_id_column else ""
            if command != "/isi" or "|" not in detail or not chat_id:
                continue

            teknisi_name = detail.split("|", 1)[0].strip()
            if not teknisi_name or teknisi_name in synced_names:
                continue

            update_data_telegram_contact_for_teknisi(teknisi_name, username, chat_id)
            synced_names.add(teknisi_name)
    except Exception as exc:
        logger.warning("Gagal sinkron kontak Telegram dari LOG ke DATA", exc_info=exc)


def parse_structured_log_detail(detail: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    label_map = {
        "NIK": "nik",
        "STO": "sto",
        "SERVICE_AREA": "service_area",
        "CHAT_ID": "chat_id",
        "ACTION": "action",
        "USERNAME": "username",
        "REASON": "reason",
    }
    for part in detail.split("|"):
        cleaned = normalize_text(part)
        if ":" not in cleaned:
            continue
        raw_label, raw_value = cleaned.split(":", 1)
        normalized_label = normalize_name_key(raw_label).replace(" ", "_")
        key = label_map.get(normalized_label)
        if key:
            parsed[key] = raw_value.strip()
    return parsed


def build_pending_approval_key(nik: str, chat_id: str) -> str:
    normalized_chat_id = str(chat_id).strip()
    normalized_nik = normalize_nik_key(nik)
    if normalized_chat_id:
        return f"chat:{normalized_chat_id}"
    if normalized_nik:
        return f"nik:{normalized_nik}"
    return ""


def build_pending_approval_entry_from_db_row(row: dict[str, Any]) -> dict[str, str]:
    requested_at = row.get("requested_at")
    timestamp = requested_at.strftime("%d/%m/%Y %H:%M:%S") if hasattr(requested_at, "strftime") else ""
    return {
        "key": normalize_text(str(row.get("approval_key") or build_pending_approval_key(row.get("nik", ""), row.get("telegram_chat_id", "")))),
        "nik": normalize_text(str(row.get("nik") or "")),
        "sto": normalize_text(str(row.get("sto") or "")),
        "service_area": normalize_text(str(row.get("service_area") or "")),
        "timestamp": timestamp,
        "full_name": normalize_text(str(row.get("full_name") or "")),
        "username": normalize_text(str(row.get("telegram_username") or "")).lstrip("@"),
        "chat_id": normalize_text(str(row.get("telegram_chat_id") or "")),
    }


def get_pending_approval_entries_from_log() -> list[dict[str, str]]:
    headers = ensure_log_sheet_headers()
    all_rows = log_sheet_call("get_all_values")

    timestamp_column = find_form_column_index(headers, "timestamp", "waktu", "datetime", "tanggal")
    command_column = find_form_column_index(headers, "command", "perintah", "menu")
    status_column = find_form_column_index(headers, "status")
    detail_column = find_form_column_index(headers, "detail", "keterangan", "catatan")
    full_name_column = find_form_column_index(headers, "full name", "nama", "nama user")
    username_column = find_form_column_index(headers, "username", "telegram user", "user")
    chat_id_column = find_form_column_index(headers, "chat id", "id chat")

    if command_column is None or status_column is None or detail_column is None:
        return []

    resolved_keys: set[str] = set()
    collected_keys: set[str] = set()
    entries: list[dict[str, str]] = []

    for row in reversed(all_rows[1:]):
        command = row[command_column - 1].strip() if len(row) >= command_column else ""
        status = row[status_column - 1].strip() if len(row) >= status_column else ""
        detail = row[detail_column - 1].strip() if len(row) >= detail_column else ""
        username = row[username_column - 1].strip().lstrip("@") if username_column is not None and len(row) >= username_column else ""
        chat_id = row[chat_id_column - 1].strip() if chat_id_column is not None and len(row) >= chat_id_column else ""
        parsed_detail = parse_structured_log_detail(detail)
        entry_key = build_pending_approval_key(parsed_detail.get("nik", ""), parsed_detail.get("chat_id", "") or chat_id)

        if command in {"/approveakun", "/rejectakun"} and entry_key:
            resolved_keys.add(entry_key)
            continue

        if command != "/isi" or status != "PENDING_APPROVAL":
            continue

        nik = parsed_detail.get("nik", "")
        if not nik:
            continue

        entry_key = build_pending_approval_key(nik, chat_id)
        if not entry_key or entry_key in resolved_keys or entry_key in collected_keys:
            continue

        entries.append(
            {
                "key": entry_key,
                "nik": nik,
                "sto": parsed_detail.get("sto", ""),
                "service_area": parsed_detail.get("service_area", ""),
                "timestamp": row[timestamp_column - 1].strip() if timestamp_column is not None and len(row) >= timestamp_column else "",
                "full_name": row[full_name_column - 1].strip() if full_name_column is not None and len(row) >= full_name_column else "",
                "username": username,
                "chat_id": chat_id,
            }
        )
        collected_keys.add(entry_key)

    return entries


def get_pending_approval_entries() -> list[dict[str, str]]:
    if db_read_available():
        try:
            db_rows = postgres_store.fetch_pending_account_approvals(limit=300)
            return [build_pending_approval_entry_from_db_row(row) for row in db_rows]
        except Exception as exc:
            mark_db_read_error(exc, "Pending approval akun PostgreSQL ArenHost")
            logger.warning("Gagal membaca pending approval akun dari PostgreSQL ArenHost, fallback LOG bila aktif", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return []
    return get_pending_approval_entries_from_log()


def find_pending_approval_entry(identifier: str) -> dict[str, str] | None:
    lookup = normalize_text(identifier)
    lookup_nik = normalize_nik_key(identifier)
    for entry in get_pending_approval_entries():
        if lookup_nik and normalize_nik_key(entry.get("nik", "")) == lookup_nik:
            return entry
        if lookup and entry.get("chat_id", "").strip() == lookup:
            return entry
    return None


def get_pending_ops_approval_entries(limit: int | None = None) -> list[dict[str, Any]]:
    headers, all_rows = get_sbb_headers_and_rows()
    status_column = find_form_column_index(headers, "status")
    timestamp_column = find_form_column_index(headers, "timestamp", "waktu", "datetime")
    if status_column is None:
        return []

    fallback_timestamp = datetime.min.replace(tzinfo=LOCAL_TIMEZONE)
    entries: list[dict[str, Any]] = []
    for row_index, row in enumerate(all_rows[1:], start=2):
        status = row[status_column - 1].strip().upper() if len(row) >= status_column else ""
        if status not in {"", "PENDING"}:
            continue
        entry: dict[str, Any] = {"row_index": row_index}
        for index, header in enumerate(headers, start=1):
            entry[header.strip().lower()] = row[index - 1].strip() if len(row) >= index else ""
        timestamp_value = row[timestamp_column - 1].strip() if timestamp_column is not None and len(row) >= timestamp_column else ""
        entry["_parsed_timestamp"] = parse_sheet_timestamp(timestamp_value) or fallback_timestamp
        entries.append(entry)

    entries.sort(key=lambda item: item.get("_parsed_timestamp") or fallback_timestamp, reverse=True)
    if limit is not None:
        return entries[:limit]
    return entries


def build_owner_pending_approval_reminder_message() -> str:
    pending_accounts = get_pending_approval_entries()
    pending_ops = get_pending_ops_approval_entries(limit=8)
    if not pending_accounts and not pending_ops:
        return ""

    sections: list[str] = [
        f"👤 Pending akun: {len(pending_accounts)}",
        f"🧾 Pending OPS: {len(get_pending_ops_approval_entries())}",
    ]

    if pending_accounts:
        account_lines = []
        for entry in pending_accounts[:5]:
            account_lines.append(
                f"• NIK {entry.get('nik', '-')} | {format_display_value(entry.get('full_name'), 'Tanpa nama')} | "
                f"{format_display_value(entry.get('sto'), 'Tanpa STO')}"
            )
        sections.append(report_section("AKUN MENUNGGU APPROVAL", "\n".join(account_lines)))

    if pending_ops:
        ops_lines = []
        for entry in pending_ops:
            ops_lines.append(
                f"• {format_display_value(entry.get('request id'), 'Tanpa ID')} | "
                f"{format_display_value(entry.get('nama teknisi'), 'Tanpa nama')} | "
                f"{format_rupiah(entry.get('nominal', '0'))}"
            )
        sections.append(report_section("OPS MENUNGGU APPROVAL", "\n".join(ops_lines)))

    sections.append("Buka web approval atau proses dari bot agar antrean tidak menumpuk.")
    return f"{report_title('⏰ REMINDER APPROVAL OWNER')}\n\n" + "\n\n".join(sections)


def build_pending_approval_list_message(entries: list[dict[str, str]]) -> str:
    if not entries:
        return (
            f"{report_title('📋 PENDING APPROVAL OWNER')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "✅ Tidak ada akun Telegram yang menunggu approval saat ini."
        )

    sections: list[str] = []
    for index, entry in enumerate(entries[:20], start=1):
        username_text = f"@{entry['username']}" if entry.get("username") else "-"
        body = "\n".join(
            [
                f"🆔 NIK: {escape(entry.get('nik', '-') or '-')}",
                f"👤 Nama Telegram: {escape(entry.get('full_name', '-') or '-')}",
                f"👨‍💻 Username: {escape(username_text)}",
                f"💬 Chat ID: {escape(entry.get('chat_id', '-') or '-')}",
                f"🏢 STO: {escape(entry.get('sto', '-') or '-')}",
                f"🗺️ Service Area: {escape(entry.get('service_area', '-') or '-')}",
                f"⏰ Waktu request: {escape(entry.get('timestamp', '-') or '-')}",
                f"✅ Approve: /approveakun {escape(entry.get('nik', '-'))}",
                f"❌ Reject: /rejectakun {escape(entry.get('nik', '-'))} alasan",
            ]
        )
        sections.append(report_section(f"REQUEST {index}", body))

    extra = ""
    if len(entries) > 20:
        extra = f"\n\n{REPORT_SEPARATOR}\n... dan {len(entries) - 20} request lainnya."

    return f"{report_title('📋 PENDING APPROVAL OWNER')}\n\n" + "\n\n".join(sections) + extra


def build_teknisi_telegram_contact_map() -> dict[str, dict[str, str]]:
    contacts: dict[str, dict[str, str]] = {}

    try:
        master_records = get_teknisi_master_records()
    except Exception as exc:
        logger.warning("Gagal membaca DATA untuk peta kontak Telegram", exc_info=exc)
        master_records = []

    for record in master_records:
        display_name = str(record.get("_display_nama", "")).strip()
        raw_name = find_record_value(record, "nama teknisi", "nama", "teknisi")
        username = find_record_value(
            record,
            "telegram username",
            "username telegram",
            "telegram user",
            "username",
        ).lstrip("@")
        chat_id = find_record_value(record, *TELEGRAM_CHAT_ID_ALIASES)
        if username or chat_id:
            contact = {"username": username, "chat_id": chat_id}
            if raw_name:
                contacts[raw_name] = contact
            if display_name:
                contacts[display_name] = contact

    if db_read_available():
        return contacts

    if not GSHEET_READ_FALLBACK_ENABLED:
        return contacts

    try:
        form_headers = sheet_call("row_values", 1)
        nama_column = get_nama_teknisi_column_index(form_headers)
        username_column, chat_id_column = get_telegram_columns_from_form(form_headers)
        if nama_column is not None and (username_column is not None or chat_id_column is not None):
            all_form_rows = sheet_call("get_all_values")
            for row in reversed(all_form_rows[1:]):
                existing_nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
                if not existing_nama or existing_nama in contacts:
                    continue

                username = (
                    row[username_column - 1].strip().lstrip("@")
                    if username_column is not None and len(row) >= username_column
                    else ""
                )
                chat_id = (
                    row[chat_id_column - 1].strip()
                    if chat_id_column is not None and len(row) >= chat_id_column
                    else ""
                )
                if username or chat_id:
                    contacts[existing_nama] = {"username": username, "chat_id": chat_id}
    except Exception as exc:
        logger.warning("Gagal membaca fallback kontak Telegram dari FORM ABSEN", exc_info=exc)

    try:
        log_headers = log_sheet_call("row_values", 1)
        command_column, detail_column, username_column, chat_id_column = get_log_contact_columns(log_headers)
        if (
            command_column is not None
            and detail_column is not None
            and (username_column is not None or chat_id_column is not None)
        ):
            all_log_rows = log_sheet_call("get_all_values")
            for row in reversed(all_log_rows[1:]):
                command = row[command_column - 1].strip() if len(row) >= command_column else ""
                detail = row[detail_column - 1].strip() if len(row) >= detail_column else ""
                if command != "/isi" or "|" not in detail:
                    continue

                existing_nama = detail.split("|", 1)[0].strip()
                if not existing_nama or existing_nama in contacts:
                    continue

                username = (
                    row[username_column - 1].strip().lstrip("@")
                    if username_column is not None and len(row) >= username_column
                    else ""
                )
                chat_id = (
                    row[chat_id_column - 1].strip()
                    if chat_id_column is not None and len(row) >= chat_id_column
                    else ""
                )
                if username or chat_id:
                    contacts[existing_nama] = {"username": username, "chat_id": chat_id}
    except Exception as exc:
        logger.warning("Gagal membaca fallback kontak Telegram dari sheet LOG", exc_info=exc)

    return contacts


def get_teknisi_telegram_contact(
    nama_teknisi: str,
    contact_map: dict[str, dict[str, str]] | None = None,
) -> dict[str, str]:
    if contact_map is None:
        contact_map = build_teknisi_telegram_contact_map()
    return contact_map.get(nama_teknisi, {"username": "", "chat_id": ""})


async def build_teknisi_telegram_contact_map_async() -> dict[str, dict[str, str]]:
    return await asyncio.to_thread(build_teknisi_telegram_contact_map)


async def get_teknisi_telegram_contact_async(
    nama_teknisi: str,
    contact_map: dict[str, dict[str, str]] | None = None,
) -> dict[str, str]:
    if contact_map is None:
        contact_map = await build_teknisi_telegram_contact_map_async()
    return contact_map.get(nama_teknisi, {"username": "", "chat_id": ""})


def find_teknisi_by_telegram_identity(chat_id: str = "", username: str = "") -> list[str]:
    normalized_chat_id = str(chat_id).strip()
    normalized_username = str(username).strip().lstrip("@").lower()
    matches: list[str] = []

    if db_read_available():
        try:
            db_matches = postgres_store.get_technician_by_telegram_identity(
                chat_id=normalized_chat_id,
                username=normalized_username,
            )
            names = [normalize_text(row.get("full_name", "")) for row in db_matches if row.get("full_name")]
            if names:
                return list(dict.fromkeys(names))
        except Exception as exc:
            mark_db_read_error(exc, "Telegram identity PostgreSQL ArenHost")
            logger.warning("Gagal cocokkan Telegram identity dari PostgreSQL ArenHost, fallback master/cache", exc_info=exc)

    for record in get_teknisi_master_records():
        nama = str(record.get("_display_nama") or find_record_value(record, "nama teknisi", "nama", "teknisi")).strip()
        if not nama:
            continue

        profile_chat_id = find_record_value(
            record,
            *TELEGRAM_CHAT_ID_ALIASES,
        ).strip()
        profile_username = find_record_value(
            record,
            "telegram username",
            "username telegram",
            "telegram user",
            "username",
        ).strip().lstrip("@").lower()

        if normalized_chat_id and profile_chat_id == normalized_chat_id:
            matches.append(nama)
            continue
        if normalized_username and profile_username and profile_username == normalized_username:
            matches.append(nama)

    if matches:
        return list(dict.fromkeys(matches))

    try:
        contact_map = build_teknisi_telegram_contact_map()
    except Exception as exc:
        logger.warning("Gagal membaca fallback identitas Telegram dari FORM/LOG", exc_info=exc)
        return []

    for nama, contact in contact_map.items():
        profile_chat_id = str(contact.get("chat_id", "")).strip()
        profile_username = str(contact.get("username", "")).strip().lstrip("@").lower()
        if normalized_chat_id and profile_chat_id == normalized_chat_id:
            matches.append(nama)
            continue
        if normalized_username and profile_username and profile_username == normalized_username:
            matches.append(nama)

    return list(dict.fromkeys(matches))


async def find_teknisi_by_telegram_identity_async(chat_id: str = "", username: str = "") -> list[str]:
    normalized_chat_id = str(chat_id).strip()
    normalized_username = str(username).strip().lstrip("@").lower()
    matches: list[str] = []

    if db_read_available():
        try:
            db_matches = await asyncio.to_thread(
                postgres_store.get_technician_by_telegram_identity,
                normalized_chat_id,
                normalized_username,
            )
            names = [normalize_text(row.get("full_name", "")) for row in db_matches if row.get("full_name")]
            if names:
                return list(dict.fromkeys(names))
        except Exception as exc:
            mark_db_read_error(exc, "Telegram identity PostgreSQL ArenHost async")
            logger.warning("Gagal cocokkan Telegram identity dari PostgreSQL ArenHost async, fallback master/cache", exc_info=exc)

    records = await get_teknisi_master_records_async()
    for record in records:
        nama = str(
            record.get("_display_nama")
            or find_record_value(record, "nama teknisi", "nama", "teknisi")
        ).strip()
        if not nama:
            continue

        profile_chat_id = find_record_value(
            record,
            *TELEGRAM_CHAT_ID_ALIASES,
        ).strip()
        profile_username = find_record_value(
            record,
            "telegram username",
            "username telegram",
            "telegram user",
            "username",
        ).strip().lstrip("@").lower()

        if normalized_chat_id and profile_chat_id == normalized_chat_id:
            matches.append(nama)
            continue
        if normalized_username and profile_username and profile_username == normalized_username:
            matches.append(nama)

    if matches:
        return list(dict.fromkeys(matches))

    try:
        contact_map = await build_teknisi_telegram_contact_map_async()
    except Exception as exc:
        logger.warning("Gagal membaca fallback identitas Telegram dari FORM/LOG", exc_info=exc)
        return []

    for nama, contact in contact_map.items():
        profile_chat_id = str(contact.get("chat_id", "")).strip()
        profile_username = str(contact.get("username", "")).strip().lstrip("@").lower()
        if normalized_chat_id and profile_chat_id == normalized_chat_id:
            matches.append(nama)
            continue
        if normalized_username and profile_username and profile_username == normalized_username:
            matches.append(nama)

    return list(dict.fromkeys(matches))


async def get_teknisi_profile_async(nama_teknisi: str) -> dict[str, str]:
    target_keys = {normalize_name_key(nama_teknisi)}
    alias_target = STATIC_TEKNISI_NAME_ALIASES.get(normalize_text(nama_teknisi).upper())
    if alias_target:
        target_keys.add(normalize_name_key(alias_target))
    for record in await get_teknisi_master_records_async():
        nama = find_record_value(record, "nama teknisi", "nama", "teknisi")
        display_name = str(record.get("_display_nama", "")).strip()
        if normalize_name_key(nama) in target_keys or normalize_name_key(display_name) in target_keys:
            raw_real_job = find_record_value(
                record,
                "real job",
                "real_job",
                "job id real",
            )
            return {
                "nik": find_record_value(record, "nik"),
                "real_job": normalize_real_job_label(raw_real_job),
                "job_tactical": find_record_value(
                    record,
                    "job tactical",
                    "job_tactical",
                    "job id tactical",
                ),
                "sto": find_record_value(record, "sto"),
                "service_area": find_record_value(record, "service area", "sub area", "area"),
                "mitra": find_record_value(record, "mitra"),
                "stream_default": find_record_value(record, "stream"),
                "telegram_username": find_record_value(
                    record,
                    "telegram username",
                    "username telegram",
                    "telegram user",
                    "username",
                ).lstrip("@"),
                "telegram_chat_id": find_record_value(
                    record,
                    *TELEGRAM_CHAT_ID_ALIASES,
                ),
            }
    return {
        "nik": "",
        "real_job": "",
        "job_tactical": "",
        "sto": "",
        "stream_default": "",
        "telegram_username": "",
        "telegram_chat_id": "",
    }


async def get_latest_absen_for_teknisi_async(nama_teknisi: str) -> dict[str, str]:
    if db_read_available():
        try:
            rows = await asyncio.to_thread(postgres_store.fetch_recent_attendance_for_name, nama_teknisi, 1)
            if rows:
                row = rows[0]
                return {
                    "nama_teknisi": nama_teknisi,
                    "tanggal_absen": str(row.get("attendance_date_text") or ""),
                    "timestamp": str(row.get("input_time_text") or ""),
                    "status_absen": str(row.get("status_absen") or ""),
                    "keterangan": str(row.get("keterangan") or ""),
                    "stream": str(row.get("stream") or ""),
                }
        except Exception as exc:
            mark_db_read_error(exc, "Absen terakhir PostgreSQL ArenHost async")
            logger.warning("Gagal membaca absen terakhir dari PostgreSQL ArenHost async, fallback FORM/cache", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return {
            "nama_teknisi": nama_teknisi,
            "tanggal_absen": "",
            "timestamp": "",
            "status_absen": "",
            "keterangan": "",
            "stream": "",
        }

    headers = await async_sheet_call("row_values", 1)
    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)
    timestamp_column = get_timestamp_column_index(headers)
    status_column = get_status_absen_column_index(headers)
    keterangan_column = get_keterangan_column_index(headers)
    stream_column = get_stream_column_index(headers)
    if nama_column is None or tanggal_column is None or timestamp_column is None:
        return {
            "nama_teknisi": nama_teknisi,
            "tanggal_absen": "",
            "timestamp": "",
            "status_absen": "",
            "keterangan": "",
            "stream": "",
        }

    all_rows = await async_sheet_call("get_all_values")
    latest_row: dict[str, str] = {
        "nama_teknisi": nama_teknisi,
        "tanggal_absen": "",
        "timestamp": "",
        "status_absen": "",
        "keterangan": "",
        "stream": "",
    }
    latest_timestamp = None
    for row in all_rows[1:]:
        existing_nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        if existing_nama != nama_teknisi:
            continue
        existing_timestamp_value = row[timestamp_column - 1].strip() if len(row) >= timestamp_column else ""
        parsed_timestamp = parse_sheet_timestamp(existing_timestamp_value)
        if parsed_timestamp is None:
            continue
        if latest_timestamp is None or parsed_timestamp > latest_timestamp:
            latest_timestamp = parsed_timestamp
            latest_row = {
                "nama_teknisi": existing_nama,
                "tanggal_absen": row[tanggal_column - 1].strip() if len(row) >= tanggal_column else "",
                "timestamp": existing_timestamp_value,
                "status_absen": row[status_column - 1].strip() if status_column is not None and len(row) >= status_column else "",
                "keterangan": row[keterangan_column - 1].strip() if keterangan_column is not None and len(row) >= keterangan_column else "",
                "stream": row[stream_column - 1].strip() if stream_column is not None and len(row) >= stream_column else "",
            }
    return latest_row


async def get_auto_stream_for_teknisi_async(nama_teknisi: str) -> str:
    profile = await get_teknisi_profile_async(nama_teknisi)
    profile_stream = normalize_text(profile.get("stream_default", ""))
    if profile_stream:
        return profile_stream

    inferred = infer_stream_from_real_job(profile.get("real_job", ""))
    if inferred:
        return inferred
    profile_real_job = profile.get("real_job", "").strip()
    if profile_real_job:
        return profile_real_job

    try:
        latest_absen = await get_latest_absen_for_teknisi_async(nama_teknisi)
        latest_stream = normalize_text(latest_absen.get("stream", ""))
        if latest_stream:
            return latest_stream
    except Exception:
        logger.warning(
            "Gagal membaca absen terakhir untuk stream otomatis; pakai master/fallback",
            exc_info=True,
        )

    return ""


async def initialize_form_data_for_teknisi_async(
    context: ContextTypes.DEFAULT_TYPE,
    nama_teknisi: str,
) -> dict[str, str]:
    form_data = context.user_data.setdefault("form_data", {})
    form_data.clear()
    form_data["nama_teknisi"] = nama_teknisi
    form_data["stream"] = await get_auto_stream_for_teknisi_async(nama_teknisi)
    return form_data


async def resolve_teknisi_for_absen_async(
    chat_id: str = "",
    username: str = "",
    available_today: list[str] | set[str] | None = None,
) -> dict[str, Any]:
    matched_names = await find_teknisi_by_telegram_identity_async(chat_id=chat_id, username=username)
    if not matched_names:
        return {"status": "unlinked", "nama_teknisi": "", "options": []}

    available_names = set(available_today) if available_today is not None else set(await get_available_teknisi_options_for_today_async())
    available_matches = [nama for nama in matched_names if nama in available_names]

    if len(available_matches) == 1:
        return {"status": "resolved", "nama_teknisi": available_matches[0], "options": available_matches}
    if len(available_matches) > 1:
        return {"status": "ambiguous", "nama_teknisi": "", "options": available_matches}
    if len(matched_names) == 1:
        return {"status": "already_absen", "nama_teknisi": matched_names[0], "options": matched_names}
    return {"status": "ambiguous_absent", "nama_teknisi": "", "options": matched_names}


def infer_stream_from_real_job(real_job: str) -> str:
    normalized = normalize_real_job_label(real_job)
    if normalized in {"TEKNISI_PROVISIONING", "MO", "RESIGN"}:
        return "PROVISIONING"
    if normalized in {"TEKNISI_B2C", "TEKNISI_WILSUS"}:
        return "ASSURANCE B2C"
    if normalized in {
        "TEKNISI_BGES_SERVICES",
        "TEKNISI_SPBU",
        "TEKNISI_TSEL",
        "TEKNISI_WIFI",
        "TEKNISI_OLO",
    }:
        return "ASSURANCE B2B"
    if normalized in {"TEKNISI_MITRATEL", "TEKNISI_PROV_MYREPUBLIC"}:
        return "EXSTERNAL (MTEL,LA,MYREP)"
    if normalized == "TEKNISI_MAINTENANCE":
        return "MAINTENANCE"
    return ""


def get_auto_stream_for_teknisi(nama_teknisi: str) -> str:
    profile = get_teknisi_profile(nama_teknisi)
    profile_stream = normalize_text(profile.get("stream_default", ""))
    if profile_stream:
        return profile_stream

    inferred = infer_stream_from_real_job(profile.get("real_job", ""))
    if inferred:
        return inferred
    profile_real_job = profile.get("real_job", "").strip()
    if profile_real_job:
        return profile_real_job

    try:
        latest_absen = get_latest_absen_for_teknisi(nama_teknisi)
        latest_stream = normalize_text(latest_absen.get("stream", ""))
        if latest_stream:
            return latest_stream
    except Exception:
        logger.warning(
            "Gagal membaca absen terakhir untuk stream otomatis; pakai master/fallback",
            exc_info=True,
        )

    return ""


def initialize_form_data_for_teknisi(
    context: ContextTypes.DEFAULT_TYPE,
    nama_teknisi: str,
) -> dict[str, str]:
    form_data = context.user_data.setdefault("form_data", {})
    form_data.clear()
    form_data["nama_teknisi"] = nama_teknisi
    form_data["stream"] = get_auto_stream_for_teknisi(nama_teknisi)
    return form_data


def get_current_isi_teknisi_options(context: ContextTypes.DEFAULT_TYPE) -> list[str]:
    scoped_options = context.user_data.get("isi_candidate_options")
    if scoped_options:
        return list(scoped_options)
    return get_available_teknisi_options_for_today()


async def get_current_isi_teknisi_options_async(
    context: ContextTypes.DEFAULT_TYPE,
) -> list[str]:
    scoped_options = context.user_data.get("isi_candidate_options")
    if scoped_options:
        return list(scoped_options)
    return await get_available_teknisi_options_for_today_async()


def get_unique_master_field_options(*aliases: str) -> list[str]:
    values: list[str] = []
    for record in get_teknisi_master_records():
        value = find_record_value(record, *aliases)
        if value:
            values.append(normalize_text(value))
    return list(dict.fromkeys([value for value in values if value]))


def get_pending_sto_options() -> list[str]:
    return get_unique_master_field_options("sto")


async def get_pending_sto_options_async() -> list[str]:
    return await asyncio.to_thread(get_pending_sto_options)


def get_pending_service_area_options() -> list[str]:
    options = get_unique_master_field_options("service area", "sub area", "area")
    return options


async def get_pending_service_area_options_async() -> list[str]:
    return await asyncio.to_thread(get_pending_service_area_options)


def resolve_teknisi_for_absen(
    chat_id: str = "",
    username: str = "",
    available_today: list[str] | set[str] | None = None,
) -> dict[str, Any]:
    matched_names = find_teknisi_by_telegram_identity(chat_id=chat_id, username=username)
    if not matched_names:
        return {"status": "unlinked", "nama_teknisi": "", "options": []}

    available_names = set(available_today) if available_today is not None else set(get_available_teknisi_options_for_today())
    available_matches = [nama for nama in matched_names if nama in available_names]

    if len(available_matches) == 1:
        return {"status": "resolved", "nama_teknisi": available_matches[0], "options": available_matches}
    if len(available_matches) > 1:
        return {"status": "ambiguous", "nama_teknisi": "", "options": available_matches}
    if len(matched_names) == 1:
        return {"status": "already_absen", "nama_teknisi": matched_names[0], "options": matched_names}
    return {"status": "ambiguous_absent", "nama_teknisi": "", "options": matched_names}


async def submit_pending_approval_request(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    if update.message is None or update.effective_user is None:
        context.user_data.clear()
        return ConversationHandler.END

    pending_data = context.user_data.get("pending_registration", {})
    detail = (
        f"NIK: {pending_data.get('nik', '-') or '-'} | "
        f"STO: {pending_data.get('sto', '-') or '-'} | "
        f"SERVICE AREA: {pending_data.get('service_area', '-') or '-'}"
    )
    pending_payload = {
        "nik": pending_data.get("nik", ""),
        "sto": pending_data.get("sto", ""),
        "service_area": pending_data.get("service_area", ""),
        "telegram_username": update.effective_user.username or "",
        "telegram_chat_id": str(update.effective_user.id),
        "full_name": update.effective_user.full_name or "",
        "status": "PENDING",
        "requested_at": datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
    }
    if db_write_available():
        try:
            await asyncio.to_thread(postgres_store.upsert_pending_account_approval, pending_payload)
        except Exception as exc:
            mark_db_write_error(exc, "Pending approval akun PostgreSQL ArenHost")
            logger.warning("Gagal menyimpan pending approval akun ke PostgreSQL ArenHost", exc_info=exc)

    await log_bot_usage(
        update,
        "/isi",
        status="PENDING_APPROVAL",
        detail=detail,
        extra_payload={
            "message": "/isi - pending approval akun baru",
        },
        bot=context.bot,
    )
    await update.message.reply_text(
        build_pending_approval_message(pending_data),
        parse_mode="HTML",
        reply_markup=ReplyKeyboardRemove(),
    )
    context.user_data.clear()
    return ConversationHandler.END


def parse_day_number(value: str) -> int | None:
    cleaned = str(value).strip()
    if cleaned.isdigit():
        day = int(cleaned)
        if 1 <= day <= 31:
            return day
    return None


def find_rekap_layout() -> dict[str, Any]:
    values = rekap_sheet_call("get_all_values")
    header_row = None
    nik_col = None
    nama_col = None
    day_cols: dict[int, int] = {}
    summary_cols: dict[str, int] = {}
    tahun_cell: tuple[int, int] | None = None
    bulan_cell: tuple[int, int] | None = None
    left_summary_cells: dict[str, tuple[int, int]] = {}

    for row_index, row in enumerate(values, start=1):
        normalized = [normalize_text(cell).upper() for cell in row]

        for col_index, cell in enumerate(normalized, start=1):
            if cell == "TAHUN" and len(row) >= col_index + 1:
                tahun_cell = (row_index, col_index + 1)
            if cell == "BULAN" and len(row) >= col_index + 1:
                bulan_cell = (row_index, col_index + 1)
            if cell in {"HADIR", "SAKIT", "IZIN", "CUTI", "LIBUR", "TIDAK ABSEN/MANGKIR"} and len(row) >= col_index + 1:
                left_summary_cells[cell] = (row_index, col_index + 1)

        if "NIK" in normalized and "NAMA" in normalized:
            header_row = row_index
            nik_col = normalized.index("NIK") + 1
            nama_col = normalized.index("NAMA") + 1

            for col_index, cell in enumerate(row, start=1):
                day = parse_day_number(cell)
                if day is not None:
                    day_cols[day] = col_index
                if str(cell).strip().upper() in {"H", "S", "I", "C", "L", "A"}:
                    summary_cols[str(cell).strip().upper()] = col_index
            break

    if header_row is None or nik_col is None or nama_col is None:
        raise ValueError("Layout sheet REKAP tidak ditemukan")

    return {
        "values": values,
        "original_values": [list(row) for row in values],
        "header_row": header_row,
        "nik_col": nik_col,
        "nama_col": nama_col,
        "sheet_id": rekap_sheet.id,
        "day_cols": day_cols,
        "summary_cols": summary_cols,
        "tahun_cell": tahun_cell,
        "bulan_cell": bulan_cell,
        "left_summary_cells": left_summary_cells,
    }


def find_rekap_row(
    layout: dict[str, Any],
    nama_teknisi: str,
    nik: str,
) -> int | None:
    values: list[list[str]] = layout["values"]
    header_row: int = layout["header_row"]
    nik_col: int = layout["nik_col"]
    nama_col: int = layout["nama_col"]

    target_nik = normalize_nik_key(nik)
    target_nama = normalize_name_key(nama_teknisi)

    for row_index in range(header_row + 1, len(values) + 1):
        row = values[row_index - 1]
        existing_nik = row[nik_col - 1].strip() if len(row) >= nik_col else ""
        existing_nama = row[nama_col - 1].strip() if len(row) >= nama_col else ""
        existing_nik_key = normalize_nik_key(existing_nik)
        existing_nama_key = normalize_name_key(existing_nama)
        if target_nik and existing_nik_key == target_nik:
            return row_index
        if existing_nama_key and existing_nama_key == target_nama:
            return row_index
        if target_nama and existing_nama_key and (
            target_nama in existing_nama_key or existing_nama_key in target_nama
        ):
            return row_index
    return None


def get_rekap_status_code(keterangan: str, default: str = "A") -> str:
    mapping = {
        "HADIR": "H",
        "SAKIT": "S",
        "IZIN": "I",
        "CUTI": "C",
        "LIBUR": "L",
        "TIDAK ABSEN/MANGKIR": "A",
        "ALPA": "A",
    }
    return mapping.get(keterangan.upper(), default)


def get_layout_cell_value(layout: dict[str, Any], row_index: int, col_index: int) -> str:
    values = layout["values"]
    if len(values) < row_index or len(values[row_index - 1]) < col_index:
        return ""
    return str(values[row_index - 1][col_index - 1]).strip()


def get_original_layout_cell_value(layout: dict[str, Any], row_index: int, col_index: int) -> str:
    values = layout.get("original_values") or layout["values"]
    if len(values) < row_index or len(values[row_index - 1]) < col_index:
        return ""
    return str(values[row_index - 1][col_index - 1]).strip()


def set_layout_cell_value(layout: dict[str, Any], row_index: int, col_index: int, value: Any) -> None:
    values = layout["values"]
    while len(values) < row_index:
        values.append([])
    while len(values[row_index - 1]) < col_index:
        values[row_index - 1].append("")
    values[row_index - 1][col_index - 1] = str(value)


def batch_update_rekap_cells(layout: dict[str, Any], updates: list[tuple[int, int, Any]]) -> None:
    if not updates:
        return

    filtered_updates: list[dict[str, Any]] = []
    format_requests: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()
    day_col_set = set(layout.get("day_cols", {}).values())
    sheet_id = layout.get("sheet_id")
    for row_index, col_index, value in updates:
        key = (row_index, col_index)
        if key in seen:
            continue
        seen.add(key)
        current_value = get_original_layout_cell_value(layout, row_index, col_index)
        new_value = str(value)
        value_changed = current_value != new_value
        if value_changed:
            set_layout_cell_value(layout, row_index, col_index, new_value)
            a1 = rowcol_to_a1(row_index, col_index)
            filtered_updates.append({"range": a1, "values": [[new_value]]})

        if sheet_id is not None and value_changed and col_index in day_col_set and new_value.upper() == "A":
            format_requests.append(
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": row_index - 1,
                            "endRowIndex": row_index,
                            "startColumnIndex": col_index - 1,
                            "endColumnIndex": col_index,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": {
                                    "red": 1.0,
                                    "green": 0.8,
                                    "blue": 0.8,
                                },
                            }
                        },
                        "fields": "userEnteredFormat.backgroundColor",
                    }
                }
            )

    if filtered_updates:
        rekap_sheet_call("batch_update", filtered_updates)
    if format_requests:
        rekap_sheet.spreadsheet.batch_update({"requests": format_requests})
        invalidate_cache("rekap")


def update_rekap_summary_row(layout: dict[str, Any], row_index: int) -> list[tuple[int, int, Any]]:
    row = layout["values"][row_index - 1] if len(layout["values"]) >= row_index else []
    day_cols = layout["day_cols"]
    summary_cols = layout["summary_cols"]

    counts = {"H": 0, "S": 0, "I": 0, "C": 0, "L": 0, "A": 0}
    for day_col in day_cols.values():
        value = row[day_col - 1].strip().upper() if len(row) >= day_col else ""
        if value in counts:
            counts[value] += 1

    updates: list[tuple[int, int, Any]] = []
    for code, col_index in summary_cols.items():
        updates.append((row_index, col_index, counts.get(code, 0)))
    return updates


def update_rekap_meta(layout: dict[str, Any], target_date: datetime) -> list[tuple[int, int, Any]]:
    tahun_cell = layout.get("tahun_cell")
    bulan_cell = layout.get("bulan_cell")
    updates: list[tuple[int, int, Any]] = []

    if tahun_cell is not None:
        updates.append((tahun_cell[0], tahun_cell[1], target_date.year))
    if bulan_cell is not None:
        updates.append((bulan_cell[0], bulan_cell[1], target_date.strftime("%B").upper()))
    return updates


def update_rekap_left_summary(layout: dict[str, Any], target_date: datetime) -> list[tuple[int, int, Any]]:
    stats = build_absen_stats(target_date)
    left_summary_cells = layout.get("left_summary_cells", {})
    summary_values = {
        "HADIR": 0,
        "SAKIT": 0,
        "IZIN": 0,
        "CUTI": 0,
        "LIBUR": 0,
        "TIDAK ABSEN/MANGKIR": stats["belum_count"],
    }

    headers = sheet_call("row_values", 1)
    keterangan_column = None
    tanggal_column = get_tanggal_absen_column_index(headers)
    for index, header in enumerate(headers, start=1):
        if header_matches(header, "keterangan", "status"):
            keterangan_column = index
            break

    if keterangan_column is not None and tanggal_column is not None:
        all_rows = sheet_call("get_all_values")
        for row in all_rows[1:]:
            existing_tanggal = (
                row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
            )
            if existing_tanggal != stats["tanggal_absen"]:
                continue
            existing_keterangan = (
                row[keterangan_column - 1].strip().upper()
                if len(row) >= keterangan_column
                else ""
            )
            if existing_keterangan == "HADIR":
                summary_values["HADIR"] += 1
            elif existing_keterangan == "SAKIT":
                summary_values["SAKIT"] += 1
            elif existing_keterangan == "IZIN":
                summary_values["IZIN"] += 1
            elif existing_keterangan == "CUTI":
                summary_values["CUTI"] += 1
            elif existing_keterangan == "LIBUR":
                summary_values["LIBUR"] += 1

    updates: list[tuple[int, int, Any]] = []
    for label, cell in left_summary_cells.items():
        updates.append((cell[0], cell[1], summary_values.get(label, 0)))
    return updates


def update_rekap_for_status(
    nama_teknisi: str,
    nik: str,
    tanggal_absen: str,
    status_code: str,
) -> None:
    layout = find_rekap_layout()
    updates: list[tuple[int, int, Any]] = []
    try:
        target_date = datetime.strptime(tanggal_absen, "%d/%m/%Y")
        updates.extend(update_rekap_meta(layout, target_date))
    except ValueError:
        target_date = None
    row_index = find_rekap_row(layout, nama_teknisi, nik)
    if row_index is None:
        logger.warning("Baris REKAP tidak ditemukan untuk %s / %s", nama_teknisi, nik)
        return

    try:
        day = datetime.strptime(tanggal_absen, "%d/%m/%Y").day
    except ValueError:
        logger.warning("Tanggal absen tidak valid untuk REKAP: %s", tanggal_absen)
        return

    col_index = layout["day_cols"].get(day)
    if col_index is None:
        logger.warning("Kolom hari %s tidak ditemukan di REKAP", day)
        return

    updates.append((row_index, col_index, status_code))
    set_layout_cell_value(layout, row_index, col_index, status_code)
    updates.extend(update_rekap_summary_row(layout, row_index))
    if target_date is not None:
        updates.extend(update_rekap_left_summary(layout, target_date))
    batch_update_rekap_cells(layout, updates)


def build_form_status_lookup(target_date: datetime) -> tuple[dict[str, str], dict[str, str]]:
    headers = sheet_call("row_values", 1)
    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)
    nik_column = None
    keterangan_column = None

    for index, header in enumerate(headers, start=1):
        if header_matches(header, "nik"):
            nik_column = index
        if header_matches(header, "keterangan", "status"):
            keterangan_column = index

    by_name: dict[str, str] = {}
    by_nik: dict[str, str] = {}
    if nama_column is None or tanggal_column is None or keterangan_column is None:
        return by_name, by_nik

    tanggal_absen = target_date.strftime("%d/%m/%Y")
    all_rows = sheet_call("get_all_values")
    for row in all_rows[1:]:
        existing_tanggal = (
            row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
        )
        if existing_tanggal != tanggal_absen:
            continue

        nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        keterangan = (
            row[keterangan_column - 1].strip().upper()
            if len(row) >= keterangan_column
            else ""
        )
        status_code = get_rekap_status_code(keterangan, "")
        if not status_code:
            continue

        nama_key = normalize_name_key(nama)
        if nama_key:
            by_name[nama_key] = status_code

        if nik_column is not None:
            nik_value = row[nik_column - 1].strip() if len(row) >= nik_column else ""
            nik_key = normalize_nik_key(nik_value)
            if nik_key:
                by_nik[nik_key] = status_code

    return by_name, by_nik


def persist_rekap_snapshot_to_db(target_date: datetime | None = None, source: str = "sync_rekap") -> bool:
    if not db_write_available():
        return False

    target = target_date or get_target_absen_date()
    stats = build_absen_stats(target)
    payload = {
        "rekap_date": target.strftime("%d/%m/%Y"),
        "tanggal_absen": stats["tanggal_absen"],
        "total_count": stats["total_count"],
        "hadir_count": stats["hadir_count"],
        "belum_count": stats["belum_count"],
        "tepat_waktu_count": stats["tepat_waktu_count"],
        "telat_count": stats["telat_count"],
        "persen_hadir": stats["persen_hadir"],
        "persen_belum": stats["persen_belum"],
        "job_real_stats": stats.get("job_real_stats", []),
        "group_status_report": build_group_status_report(target),
        "source": source,
    }
    try:
        postgres_store.upsert_rekap_daily_snapshot(payload)
        return True
    except Exception as exc:
        mark_db_write_error(exc, "Snapshot REKAP PostgreSQL ArenHost")
        logger.warning("Gagal menyimpan snapshot REKAP ke PostgreSQL ArenHost", exc_info=exc)
        return False


def sync_absent_to_rekap(target_date: datetime | None = None) -> None:
    target = target_date or get_target_absen_date()
    persist_rekap_snapshot_to_db(target, "sync_absent_to_rekap")

    if not GSHEET_WRITE_BACKUP_ENABLED:
        logger.info("Sync REKAP ke Google Sheets dilewati karena GSHEET_WRITE_BACKUP_ENABLED=false")
        return

    deadline = target.replace(hour=LATE_CUTOFF_HOUR, minute=0, second=0, microsecond=0)
    now = datetime.now(LOCAL_TIMEZONE)
    layout = find_rekap_layout()
    updates: list[tuple[int, int, Any]] = []
    updates.extend(update_rekap_meta(layout, target))
    day = target.day
    col_index = layout["day_cols"].get(day)
    if col_index is None:
        logger.warning("Kolom hari %s tidak ditemukan di REKAP saat sync", day)
        return

    by_name_status, by_nik_status = build_form_status_lookup(target)
    values: list[list[str]] = layout["values"]
    header_row: int = layout["header_row"]
    nik_col: int = layout["nik_col"]
    nama_col: int = layout["nama_col"]

    for row_index in range(header_row + 1, len(values) + 1):
        row = values[row_index - 1]
        existing_nama = row[nama_col - 1].strip() if len(row) >= nama_col else ""
        if not existing_nama:
            continue

        existing_nik = row[nik_col - 1].strip() if len(row) >= nik_col else ""
        status_code = ""
        nik_key = normalize_nik_key(existing_nik)
        nama_key = normalize_name_key(existing_nama)

        if nik_key and nik_key in by_nik_status:
            status_code = by_nik_status[nik_key]
        elif nama_key and nama_key in by_name_status:
            status_code = by_name_status[nama_key]
        elif now >= deadline:
            status_code = "A"

        if not status_code:
            continue

        updates.append((row_index, col_index, status_code))
        set_layout_cell_value(layout, row_index, col_index, status_code)
        updates.extend(update_rekap_summary_row(layout, row_index))

    updates.extend(update_rekap_left_summary(layout, target))
    batch_update_rekap_cells(layout, updates)


def safe_sync_absent_to_rekap(target_date: datetime | None = None, caller: str = "") -> bool:
    try:
        sync_absent_to_rekap(target_date)
        return True
    except Exception as exc:
        logger.warning(
            "Sync REKAP dilewati agar %s tetap berjalan",
            caller or "fitur bot",
            exc_info=exc,
        )
        return False


def build_job_real_groups(technicians: list[dict[str, Any]] | None = None) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    records = technicians if technicians is not None else get_teknisi_master_records()
    for record in records:
        if technicians is not None:
            nama = normalize_text(str(record.get("full_name") or ""))
            job_id_real = str(record.get("job_id_real") or "TIDAK DIKETAHUI")
        else:
            nama = find_record_value(record, "nama teknisi", "nama", "teknisi")
            job_id_real = find_record_value(
                record,
                "job id real",
                "real job",
                "real_job",
            ) or "TIDAK DIKETAHUI"
        job_id_real = normalize_real_job_label(job_id_real)
        if nama:
            groups.setdefault(job_id_real, []).append(nama)
    return groups


def build_job_real_attendance_stats(
    hadir_set: set[str],
    technicians: list[dict[str, Any]] | None = None,
    status_by_name: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    stats: list[dict[str, Any]] = []
    groups = build_job_real_groups(technicians)

    for job_id_real, teknisi_list in groups.items():
        unique_teknisi = list(dict.fromkeys(teknisi_list))
        total = len(unique_teknisi)
        hadir = sum(1 for nama in unique_teknisi if nama in hadir_set)
        belum = total - hadir
        status_counts = {
            status: sum(1 for nama in unique_teknisi if (status_by_name or {}).get(nama) == status)
            for status in ("MASUK", "LIBUR", "CUTI", "IZIN", "SAKIT", "STATUS LAINNYA")
        }
        persen_hadir = round((hadir / total) * 100, 1) if total else 0.0
        persen_belum = round((belum / total) * 100, 1) if total else 0.0
        stats.append(
            {
                "job_id_real": job_id_real,
                "total": total,
                "hadir": hadir,
                "belum": belum,
                "persen_hadir": persen_hadir,
                "persen_belum": persen_belum,
                "status_counts": status_counts,
            }
        )

    stats.sort(key=lambda item: item["job_id_real"])
    return stats


def map_real_job_to_report_group(real_job: str) -> str:
    normalized = normalize_real_job_label(real_job)
    if normalized == "RESIGN":
        return ""
    if normalized == "TEKNISI_B2C":
        return "B2C"
    if normalized in {
        "TEKNISI_BGES_SERVICES",
        "TEKNISI_SPBU",
        "TEKNISI_MITRATEL",
        "TEKNISI_TSEL",
        "TEKNISI_WIFI",
        "TEKNISI_OLO",
    }:
        return "B2B"
    if normalized == "TEKNISI_PROV_MYREPUBLIC":
        return "MYREP"
    if normalized == "TEKNISI_MAINTENANCE":
        return "MAINTENANCE"
    if normalized == "TEKNISI_WILSUS":
        return "WILSUS"
    if normalized in {"TEKNISI_PROVISIONING", "MO"}:
        return "PROVISIONING"
    return "BELUM TERMAPPING"


def split_sto_labels(sto_value: str) -> list[str]:
    cleaned = normalize_text(sto_value).upper()
    return [cleaned] if cleaned else []


def build_group_status_report(target_date: datetime | None = None) -> str:
    target = target_date or get_target_absen_date()
    tanggal_absen = target.strftime("%d/%m/%Y")
    if db_read_available():
        try:
            technicians = fetch_valid_db_tacc_technicians(target)
            attendance_stats = build_absen_stats(target)
            status_by_name = attendance_stats.get("status_by_name", {})
            grouped_counts: dict[str, dict[str, Any]] = {
                group: {
                    "total_master": 0,
                    "status_counts": {status: 0 for status in STATUS_REPORT_ORDER},
                    "sto_counts": {status: {} for status in STATUS_REPORT_ORDER},
                }
                for group in REPORT_GROUP_ORDER
            }

            for technician in technicians:
                name_key = normalize_name_key(str(technician.get("full_name") or ""))
                if not name_key:
                    continue
                group_name = map_real_job_to_report_group(str(technician.get("job_id_real") or ""))
                if not group_name:
                    continue
                profile = technician
                grouped_counts[group_name]["total_master"] += 1
                status_code = status_by_name.get(normalize_text(str(technician.get("full_name") or "")), "BELUM")
                if status_code == "BELUM ADA STATUS":
                    status_code = "BELUM"
                if status_code not in grouped_counts[group_name]["status_counts"]:
                    grouped_counts[group_name]["status_counts"][status_code] = 0
                    grouped_counts[group_name]["sto_counts"][status_code] = {}
                grouped_counts[group_name]["status_counts"][status_code] += 1
                sto_label = normalize_text(profile.get("sto") or "") or "-"
                sto_bucket = grouped_counts[group_name]["sto_counts"][status_code]
                sto_bucket[sto_label] = sto_bucket.get(sto_label, 0) + 1

            sections = []
            for group_name in REPORT_GROUP_ORDER:
                group_payload = grouped_counts.get(group_name, {})
                total_master = group_payload.get("total_master", 0)
                if not total_master:
                    continue
                lines = [f"Total teknisi: {total_master}"]
                for status in STATUS_REPORT_ORDER:
                    count = group_payload["status_counts"].get(status, 0)
                    if count:
                        lines.append(f"- {status}: {count}")
                sections.append(report_section(group_name, "\n".join(lines)))
            return "\n\n".join(sections) if sections else "- Tidak ada data grup."
        except Exception as exc:
            mark_db_read_error(exc, "Status grup PostgreSQL ArenHost")
            logger.warning("Gagal build status per grup dari PostgreSQL ArenHost, fallback FORM/cache", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED or not FORM_ABSEN_LIVE_READ_ENABLED:
        return "- Data grup belum tersedia."

    headers = sheet_call("row_values", 1)
    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)
    keterangan_column = None

    for index, header in enumerate(headers, start=1):
        if header_matches(header, "keterangan", "status"):
            keterangan_column = index
            break

    group_totals = {group: 0 for group in REPORT_GROUP_ORDER}
    for record in get_teknisi_master_records():
        nama = find_record_value(record, "nama teknisi", "nama", "teknisi")
        if not nama:
            continue
        real_job = find_record_value(record, "job id real", "real job", "real_job")
        group_name = map_real_job_to_report_group(real_job)
        if not group_name:
            continue
        group_totals[group_name] = group_totals.get(group_name, 0) + 1

    grouped_counts: dict[str, dict[str, Any]] = {
        group: {
            "total_master": group_totals.get(group, 0),
            "status_counts": {status: 0 for status in STATUS_REPORT_ORDER},
            "sto_counts": {status: {} for status in STATUS_REPORT_ORDER},
        }
        for group in REPORT_GROUP_ORDER
    }

    if nama_column is None or tanggal_column is None or keterangan_column is None:
        return ""

    all_rows = sheet_call("get_all_values")
    seen_names: set[str] = set()
    for row in all_rows[1:]:
        existing_tanggal = (
            row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
        )
        if existing_tanggal != tanggal_absen:
            continue

        nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        if not nama or nama in seen_names:
            continue
        seen_names.add(nama)

        status = (
            row[keterangan_column - 1].strip().upper()
            if len(row) >= keterangan_column
            else ""
        )
        if status not in STATUS_REPORT_ORDER:
            continue

        profile = get_teknisi_profile(nama)
        group_name = map_real_job_to_report_group(profile.get("real_job", ""))
        if not group_name:
            continue
        group_entry = grouped_counts.setdefault(
            group_name,
            {
                "total_master": 0,
                "status_counts": {item: 0 for item in STATUS_REPORT_ORDER},
                "sto_counts": {item: {} for item in STATUS_REPORT_ORDER},
            },
        )
        group_entry["status_counts"][status] += 1
        for sto_label in split_sto_labels(profile.get("sto", "")) or ["TIDAK DIKETAHUI"]:
            sto_bucket = group_entry["sto_counts"][status]
            sto_bucket[sto_label] = sto_bucket.get(sto_label, 0) + 1

    lines: list[str] = []
    for group_name in REPORT_GROUP_ORDER:
        group_entry = grouped_counts[group_name]
        total_master = group_entry["total_master"]
        total_masuk = sum(group_entry["status_counts"].values())
        persen_masuk = round((total_masuk / total_master) * 100, 1) if total_master else 0.0
        belum_group = max(total_master - total_masuk, 0)
        persen_belum_group = (
            round((belum_group / total_master) * 100, 1) if total_master else 0.0
        )
        lines.append(
            f"<b>{escape(group_name)}</b> - ({total_masuk}/{total_master}) orang ({persen_masuk}%)"
        )
        lines.append(f"SUDAH ABSEN - {total_masuk} ({persen_masuk}%)")
        lines.append(f"BELUM ABSEN - {belum_group} ({persen_belum_group}%)")

        for status in STATUS_REPORT_ORDER:
            status_count = group_entry["status_counts"][status]
            if status_count <= 0:
                continue
            persen_status = round((status_count / total_master) * 100, 1) if total_master else 0.0
            lines.append(f"- {status}: {status_count} ({persen_status}%)")

            sto_items = sorted(
                group_entry["sto_counts"][status].items(),
                key=lambda item: (-item[1], item[0]),
            )
            for sto_label, sto_count in sto_items:
                lines.append(f"  {sto_label}: {sto_count}")

        lines.append(REPORT_SEPARATOR)

    while lines and lines[-1] == REPORT_SEPARATOR:
        lines.pop()

    return "\n".join(lines)


def chunk_buttons(options: list[str], size: int = 2) -> list[list[str]]:
    return [options[index:index + size] for index in range(0, len(options), size)]


def make_keyboard(options: list[str]) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        chunk_buttons(options),
        resize_keyboard=True,
        one_time_keyboard=True,
        input_field_placeholder="Pilih salah satu",
    )


def make_dynamic_keyboard(options: list[str], placeholder: str = "Pilih salah satu") -> ReplyKeyboardMarkup:
    cleaned = [normalize_text(option) for option in options if normalize_text(option)]
    return ReplyKeyboardMarkup(
        chunk_buttons(list(dict.fromkeys(cleaned))),
        resize_keyboard=True,
        one_time_keyboard=True,
        input_field_placeholder=placeholder,
    )


def slugify_file_part(value: str, limit: int = 40) -> str:
    cleaned = normalize_text(value)
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", cleaned)
    cleaned = cleaned.strip("_")
    return cleaned[:limit] or "FILE"


def report_title(title: str) -> str:
    return f"<b>{escape(title)}</b>"


def report_section(title: str, body: str) -> str:
    return f"{REPORT_SEPARATOR}\n{report_title(title)}\n{body}"


def get_wfm_download_dir() -> Path:
    target_dir = UPLOAD_DIR / "wfm"
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


def resolve_bot_path(path_value: str | Path) -> Path:
    path = Path(path_value)
    if not path.is_absolute():
        path = BOT_ROOT / path
    return path


def find_latest_download_files(kind: str, limit: int = 1) -> list[Path]:
    normalized_kind = normalize_text(kind).lower()
    safe_limit = max(1, limit)
    if normalized_kind not in {"wfm", "bima", "kpro"}:
        # "semua" berarti jumlah per sumber, bukan satu file terbaru global.
        # Tanpa pemisahan ini file WFM yang lebih baru selalu menutupi KPRO.
        combined = [
            *find_latest_download_files("wfm", limit=safe_limit),
            *find_latest_download_files("kpro", limit=safe_limit),
        ]
        return list(dict.fromkeys(combined))

    extensions = {".xlsx", ".xls", ".csv", ".zip"}
    search_dirs: list[Path] = []
    if normalized_kind in {"wfm", "bima"}:
        search_dirs.extend([get_wfm_download_dir(), resolve_bot_path(os.getenv("WFM_DOWNLOAD_DIR", "downloads/wfm"))])
    elif normalized_kind == "kpro":
        search_dirs.append(KPRO_SCREENSHOT_DIR)

    candidates: dict[Path, float] = {}
    for directory in search_dirs:
        if not directory.exists():
            continue
        for path in directory.rglob("*"):
            if path.is_file() and path.suffix.lower() in extensions:
                try:
                    candidates[path.resolve()] = path.stat().st_mtime
                except OSError:
                    continue

    sorted_paths = sorted(candidates, key=lambda item: candidates[item], reverse=True)
    return sorted_paths[:safe_limit]


def export_latest_kpro_snapshot_file() -> Path | None:
    """Materialize the newest PostgreSQL KPRO snapshot when the VPN worker file is remote."""
    if postgres_store is None or not postgres_store.is_read_enabled():
        return None
    rows = postgres_store.fetch_latest_integration_snapshot(
        [
            "KPRO", "KPRO_DOWNLOAD", "KPRO_ENDSTATE", "KPRO_ENDSTATED",
            "KPRO_FULFILLMENT_ENDSTATE", "AUTO_KPRO_UPDATE",
        ],
        limit=None,
    )
    if not rows:
        return None

    imported_values = [row.get("imported_at") for row in rows if row.get("imported_at")]
    imported_at = max(imported_values) if imported_values else datetime.now(LOCAL_TIMEZONE)
    if imported_at.tzinfo is None:
        imported_at = imported_at.replace(tzinfo=LOCAL_TIMEZONE)

    existing = find_latest_download_files("kpro", limit=1)
    if existing and existing[0].stat().st_mtime >= imported_at.timestamp() - 1:
        return existing[0]

    raw_objects = [row.get("raw_object") for row in rows if isinstance(row.get("raw_object"), dict)]
    if not raw_objects:
        return None
    headers: list[str] = []
    seen: set[str] = set()
    for raw_object in raw_objects:
        for key in raw_object:
            label = str(key)
            if label not in seen:
                seen.add(label)
                headers.append(label)

    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise RuntimeError("Library openpyxl diperlukan untuk membuat file KPRO") from exc

    def excel_value(value: Any) -> Any:
        if value is None:
            return ""
        if isinstance(value, (dict, list, tuple)):
            return json.dumps(value, ensure_ascii=False, default=str)
        if isinstance(value, datetime) and value.tzinfo is not None:
            return value.astimezone(LOCAL_TIMEZONE).replace(tzinfo=None)
        return value

    KPRO_SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = imported_at.astimezone(LOCAL_TIMEZONE).strftime("%Y%m%d_%H%M%S")
    target = KPRO_SCREENSHOT_DIR / f"{stamp}_KPRO_snapshot.xlsx"
    temporary = target.with_suffix(".tmp.xlsx")
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("KPRO Terbaru")
    sheet.append(headers)
    for raw_object in raw_objects:
        sheet.append([excel_value(raw_object.get(header)) for header in headers])
    workbook.save(temporary)
    temporary.replace(target)
    os.utime(target, (imported_at.timestamp(), imported_at.timestamp()))
    return target


def download_file_source(file_path: Path) -> str:
    try:
        if file_path.resolve().is_relative_to(KPRO_SCREENSHOT_DIR.resolve()):
            return "KPRO"
    except (OSError, ValueError):
        pass
    return "BIMA/WFM"


def build_wfm_target_chat_ids() -> tuple[str, ...]:
    if WFM_AUTO_DOWNLOAD_TARGET_CHAT_IDS:
        return WFM_AUTO_DOWNLOAD_TARGET_CHAT_IDS
    owner_chat_id = normalize_text(str(OWNER_CHAT_ID or ""))
    return (owner_chat_id,) if owner_chat_id else ()


def build_owner_chat_ids() -> tuple[str, ...]:
    owner_ids: list[str] = []
    owner_chat_id = normalize_text(str(OWNER_CHAT_ID or ""))
    if owner_chat_id:
        owner_ids.append(owner_chat_id)
    for chat_id in WFM_AUTO_DOWNLOAD_TARGET_CHAT_IDS:
        normalized_chat_id = normalize_text(str(chat_id))
        if normalized_chat_id and normalized_chat_id not in owner_ids:
            owner_ids.append(normalized_chat_id)
    return tuple(owner_ids)


def get_primary_owner_chat_id() -> str:
    owner_ids = build_owner_chat_ids()
    return owner_ids[0] if owner_ids else ""


def build_work_order_admin_chat_ids() -> tuple[str, ...]:
    chat_ids: list[str] = []
    for raw_chat_id in (OWNER_CHAT_ID, *WORK_ORDER_NEW_ADMIN_CHAT_IDS):
        chat_id = normalize_text(str(raw_chat_id or ""))
        if chat_id and chat_id not in chat_ids:
            chat_ids.append(chat_id)
    return tuple(chat_ids)


def build_work_order_admin_destinations() -> tuple[tuple[str, str], ...]:
    chat_ids = build_work_order_admin_chat_ids()
    labels = WORK_ORDER_NEW_ADMIN_LABELS
    return tuple(
        (chat_id, labels[index] if index < len(labels) else f"Admin {index + 1}")
        for index, chat_id in enumerate(chat_ids)
    )


def is_work_order_admin_user(update: Update) -> bool:
    if update.effective_user is None:
        return False
    return normalize_text(str(update.effective_user.id)) in { *build_work_order_admin_chat_ids(), normalize_text(str(WORK_ORDER_DECKY_CHAT_ID or "")) }


def build_kpro_target_chat_ids() -> tuple[str, ...]:
    if KPRO_AUTO_UPDATE_TARGET_CHAT_IDS:
        return KPRO_AUTO_UPDATE_TARGET_CHAT_IDS
    owner_chat_id = normalize_text(str(OWNER_CHAT_ID or ""))
    return (owner_chat_id,) if owner_chat_id else ()


def build_session_watchdog_target_chat_ids() -> tuple[str, ...]:
    if SESSION_WATCHDOG_TARGET_CHAT_IDS:
        return SESSION_WATCHDOG_TARGET_CHAT_IDS
    return build_owner_chat_ids()


def normalize_wfm_sheet_cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, str):
        return value.strip()
    return value


def is_empty_wfm_row(row: list[Any]) -> bool:
    return all(normalize_text(str(value)) == "" for value in row)


class SimpleHTMLTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._current_row: list[str] | None = None
        self._current_cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "tr":
            self._current_row = []
        elif tag in {"td", "th"} and self._current_row is not None:
            self._current_cell = []

    def handle_data(self, data: str) -> None:
        if self._current_cell is not None:
            self._current_cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"td", "th"} and self._current_cell is not None:
            text = " ".join("".join(self._current_cell).split())
            if self._current_row is not None:
                self._current_row.append(normalize_wfm_sheet_cell(unescape(text)))
            self._current_cell = None
        elif tag == "tr" and self._current_row is not None:
            if not is_empty_wfm_row(self._current_row):
                self.rows.append(self._current_row)
            self._current_row = None
            self._current_cell = None


def normalize_table_rows(rows: list[list[Any]]) -> list[list[Any]]:
    while rows and is_empty_wfm_row(rows[0]):
        rows.pop(0)
    while rows and is_empty_wfm_row(rows[-1]):
        rows.pop()

    if not rows:
        return []

    max_cols = max(len(row) for row in rows)
    return [list(row) + [""] * (max_cols - len(row)) for row in rows]


def looks_like_html_table(file_path: Path) -> bool:
    try:
        with file_path.open("rb") as handle:
            prefix = handle.read(2048).lstrip().lower()
    except Exception:
        return False
    return prefix.startswith((b"<html", b"<!doctype", b"<table", b"<style")) or b"<table" in prefix


def load_html_table_values(file_path: Path) -> list[list[Any]]:
    raw = file_path.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")

    # KPRO exports an HTML table with an .xls extension. Feeding a 20-30 MB
    # export character-by-character through HTMLParser can take many minutes
    # and makes the VPN worker appear stuck. Its rows/cells are regular, so use
    # a compiled block parser first and retain HTMLParser as a compatibility
    # fallback for unusual exports.
    row_pattern = re.compile(r"<tr\b[^>]*>(.*?)</tr\s*>", re.IGNORECASE | re.DOTALL)
    cell_pattern = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]\s*>", re.IGNORECASE | re.DOTALL)
    br_pattern = re.compile(r"<br\s*/?>", re.IGNORECASE)
    tag_pattern = re.compile(r"<[^>]+>")
    rows: list[list[Any]] = []
    for row_html in row_pattern.findall(text):
        row = []
        for cell_html in cell_pattern.findall(row_html):
            cell_text = br_pattern.sub("\n", cell_html)
            cell_text = tag_pattern.sub("", cell_text)
            cell_text = " ".join(unescape(cell_text).split())
            row.append(normalize_wfm_sheet_cell(cell_text))
        if row and not is_empty_wfm_row(row):
            rows.append(row)
    if rows:
        return normalize_table_rows(rows)

    parser = SimpleHTMLTableParser()
    parser.feed(text)
    parser.close()
    return normalize_table_rows(parser.rows)


def load_wfm_xlsx_values(file_path: Path) -> list[list[Any]]:
    if looks_like_html_table(file_path):
        values = load_html_table_values(file_path)
        if values:
            return values

    try:
        from openpyxl import load_workbook
    except Exception as exc:
        raise RuntimeError(
            "Library openpyxl belum tersedia. Jalankan: pip install openpyxl"
        ) from exc

    # Tactical master export is an OpenXML workbook but is served with the
    # legacy .xls suffix. openpyxl rejects it by suffix when given a path,
    # so pass a binary stream after verifying the ZIP/OpenXML signature.
    workbook_source: Any = file_path
    try:
        if file_path.suffix.lower() == ".xls" and file_path.read_bytes()[:4] == b"PK\x03\x04":
            workbook_source = io.BytesIO(file_path.read_bytes())
    except OSError:
        workbook_source = file_path
    workbook = load_workbook(workbook_source, read_only=True, data_only=True)
    try:
        worksheet = workbook.active
        rows = normalize_table_rows([
            [normalize_wfm_sheet_cell(value) for value in raw_row]
            for raw_row in worksheet.iter_rows(values_only=True)
        ])
        if not rows:
            return []
        headers = [str(value).strip().casefold() for value in rows[0]]
        # BIMA/KPRO exports split large datasets into continuation sheets.
        # Other workbook formats retain their existing active-sheet behavior.
        if "workorder" in headers or "wonum" in headers:
            for extra_sheet in workbook.worksheets:
                if extra_sheet is worksheet:
                    continue
                extra_rows = normalize_table_rows([
                    [normalize_wfm_sheet_cell(value) for value in raw_row]
                    for raw_row in extra_sheet.iter_rows(values_only=True)
                ])
                if not extra_rows:
                    continue
                extra_headers = [str(value).strip().casefold() for value in extra_rows[0]]
                if headers != extra_headers:
                    raise RuntimeError(f"Header sheet {extra_sheet.title} berbeda; import dibatalkan agar data tidak terlewat.")
                rows.extend(row for row in extra_rows[1:] if not is_empty_wfm_row(row))
        return normalize_table_rows(rows)
    finally:
        workbook.close()


def persist_integration_values_to_db(
    *,
    integration: str,
    command: str,
    values: list[list[Any]] | None = None,
    file_path: Path | None = None,
    screenshot_path: Path | None = None,
    filters: dict[str, Any] | None = None,
    source: str = "bot",
    status: str = "SUCCESS",
    detail: str = "",
    sync_targets: list[str] | None = None,
) -> dict[str, Any]:
    if not INTEGRATION_DB_WRITE_ENABLED or not db_write_available():
        return {"enabled": False}

    rows = values or []
    file_name = file_path.name if file_path else ""
    artifact_path = str(file_path.resolve()) if file_path else ""
    screenshot_text = str(screenshot_path.resolve()) if screenshot_path else ""
    run_key_source = artifact_path or screenshot_text or f"{integration}:{command}:{datetime.now(LOCAL_TIMEZONE).isoformat()}"
    run_key = f"{integration}:{run_key_source}"
    payload = {
        "run_key": run_key[:500],
        "integration": integration,
        "command": command,
        "status": status,
        "detail": detail,
        "file_name": file_name,
        "file_path": artifact_path,
        "artifact_path": artifact_path,
        "screenshot_path": screenshot_text,
        "rows_read": max(len(rows) - 1, 0) if rows else 0,
        "rows_written": 0,
        "source": source,
        "filters": filters or {},
        "sync_targets": list(sync_targets or []),
    }
    from bima_hybrid import enabled as hybrid_enabled

    hybrid_wfm = integration == "WFM" and hybrid_enabled()
    if hybrid_wfm and (len(rows) < 2 or INTEGRATION_DB_ROW_LIMIT and len(rows) - 1 > INTEGRATION_DB_ROW_LIMIT):
        return {"enabled": True, "error": "Snapshot WFM kosong atau melewati batas baris. Snapshot lama dipertahankan."}
    run_id = None
    try:
        run_id = postgres_store.insert_integration_run(
            {**payload, "status": "RUNNING"} if hybrid_wfm else payload
        )
        written = 0
        if run_id and rows:
            previous_count = postgres_store.fetch_previous_integration_row_count(
                integration,
                exclude_run_id=run_id,
            )
            incoming_count = max(len(rows) - 1, 0)
            minimum_ratio = max(0.1, min(float(os.getenv("INTEGRATION_SNAPSHOT_MIN_RATIO", "0.65")), 1.0))
            if previous_count and incoming_count < int(previous_count * minimum_ratio):
                validation_detail = (
                    f"Snapshot ditolak: {incoming_count} baris hanya "
                    f"{incoming_count / previous_count:.1%} dari snapshot sebelumnya ({previous_count})."
                )
                postgres_store.insert_integration_run(
                    {**payload, "status": "INVALID", "detail": validation_detail, "rows_written": 0}
                )
                return {
                    "enabled": True,
                    "run_id": run_id,
                    "rows_written": 0,
                    "validation_status": "INVALID",
                    "error": validation_detail,
                }
            row_limit = INTEGRATION_DB_ROW_LIMIT or None
            written = postgres_store.replace_integration_data_rows(
                run_id,
                integration,
                rows,
                source=source,
                max_rows=row_limit,
                replace_source_snapshot=(
                    str(integration or "").strip().upper() == "KPRO"
                    and INTEGRATION_DB_REPLACE_LATEST_ENABLED
                ),
            )
            postgres_store.insert_integration_run({**payload, "rows_written": written})
            if (
                not hybrid_wfm and INTEGRATION_DB_REPLACE_LATEST_ENABLED
                and str(integration or "").strip().upper() in INTEGRATION_DB_REPLACE_LATEST_INTEGRATIONS
            ):
                # Delete the old snapshot only after the replacement is fully
                # written and validated; a failed import must leave production
                # canonical data untouched.
                postgres_store.clear_previous_integration_runs(integration, keep_run_id=run_id)
            if str(integration or "").strip().upper() in {"KPRO", "WFM", "BIMA"}:
                try:
                    if hybrid_enabled():
                        from bima_hybrid_store import run_sync
                        try:
                            hybrid_result = run_sync(postgres_store, force=True)
                            if hybrid_wfm and (not hybrid_result.get("enabled") or hybrid_result.get("skipped")):
                                return {"enabled": True, "run_id": run_id, "rows_written": written,
                                        "error": "File tersimpan. Validasi hybrid masih menunggu worker."}
                            if hybrid_wfm and hybrid_result.get("download_run_id") != run_id:
                                return {"enabled": True, "run_id": run_id, "rows_written": written,
                                        "error": "Unduhan dikarantina karena validasi snapshot gagal."}
                            if hybrid_wfm and INTEGRATION_DB_REPLACE_LATEST_ENABLED and integration in INTEGRATION_DB_REPLACE_LATEST_INTEGRATIONS:
                                postgres_store.clear_previous_integration_runs(integration, keep_run_id=run_id)
                        except RuntimeError as exc:
                            if hybrid_wfm or str(exc) not in {"HYBRID_NOT_INSTALLED", "NO_FULL_BASELINE"}:
                                raise
                            postgres_store.sync_work_orders_from_sources()
                            postgres_store.refresh_bima_kpro_reporting_canonical()
                    else:
                        postgres_store.sync_work_orders_from_sources()
                        postgres_store.refresh_bima_kpro_reporting_canonical()
                except Exception as sync_exc:
                    logger.warning("Gagal refresh work_orders/reporting canonical setelah %s", integration, exc_info=sync_exc)
                    if hybrid_wfm:
                        return {"enabled": True, "run_id": run_id, "rows_written": written,
                                "error": "File tersimpan, tetapi publikasi snapshot BIMA belum berhasil."}
        return {"enabled": True, "run_id": run_id, "rows_written": written}
    except Exception as exc:
        mark_db_write_error(exc, f"{integration} PostgreSQL ArenHost")
        try:
            postgres_store.insert_integration_run(
                {**payload, "status": "ERROR", "detail": str(exc)[:500], "rows_written": 0}
            )
        except Exception:
            logger.debug("Gagal menandai run %s sebagai ERROR", integration, exc_info=True)
        logger.warning("Gagal menyimpan hasil %s ke PostgreSQL ArenHost", integration, exc_info=exc)
        return {"enabled": True, "error": str(exc)}


async def persist_integration_values_to_db_async(**kwargs: Any) -> dict[str, Any]:
    return await asyncio.to_thread(persist_integration_values_to_db, **kwargs)


def _path_inside_workspace(path: Path) -> bool:
    try:
        path.resolve().relative_to(BOT_ROOT.resolve())
        return True
    except ValueError:
        return False


def cleanup_local_download_files(
    *,
    retention_days: int = LOCAL_DOWNLOAD_RETENTION_DAYS,
    directories: tuple[str, ...] = LOCAL_DOWNLOAD_CLEANUP_DIRS,
) -> dict[str, Any]:
    from download_retention import cleanup
    result = cleanup(BOT_ROOT)
    return dict(result, enabled=True, bytes_deleted=result['bytes'])


def cleanup_integration_data_storage() -> dict[str, Any]:
    if not db_write_available():
        return {"enabled": False, "rows_deleted": 0, "runs_deleted": 0}
    try:
        return postgres_store.cleanup_integration_data_rows(
            retention_days=INTEGRATION_DATA_RETENTION_DAYS,
            keep_latest_runs=INTEGRATION_DATA_KEEP_LATEST_RUNS,
            integrations=INTEGRATION_DATA_CLEANUP_INTEGRATIONS,
        )
    except Exception as exc:
        mark_db_write_error(exc, "Integration cleanup PostgreSQL ArenHost")
        return {"enabled": True, "error": str(exc), "rows_deleted": 0, "runs_deleted": 0}


def run_storage_cleanup() -> dict[str, Any]:
    local_result = {"enabled": False, "deleted": 0, "bytes_deleted": 0}
    db_result = {"enabled": False, "rows_deleted": 0, "runs_deleted": 0}
    if LOCAL_DOWNLOAD_CLEANUP_ENABLED:
        local_result = cleanup_local_download_files()
    if INTEGRATION_DATA_CLEANUP_ENABLED:
        db_result = cleanup_integration_data_storage()
    return {"local": local_result, "database": db_result}


async def storage_cleanup_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    result = await asyncio.to_thread(run_storage_cleanup)
    logger.info("Storage cleanup selesai: %s", result)
    await log_bot_usage(
        None,
        "STORAGE_CLEANUP",
        status="SUCCESS" if not result.get("database", {}).get("error") else "WARNING",
        detail=json.dumps(result, ensure_ascii=False)[:500],
        bot=context.bot,
    )


async def cleanup_storage_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return
    await log_bot_usage(update, "/cleanupstorage", bot=context.bot)
    result = await asyncio.to_thread(run_storage_cleanup)
    local_result = result.get("local", {})
    db_result = result.get("database", {})
    lines = [
        "🧹 Cleanup storage selesai.",
        f"File lokal dihapus: {local_result.get('deleted', 0)}",
        f"Ukuran lokal dibersihkan: {int(local_result.get('bytes_deleted') or 0) / (1024 * 1024):.2f} MB",
        f"Rows detail integrasi dihapus: {db_result.get('rows_deleted', 0)}",
        f"Run integrasi lama dihapus: {db_result.get('runs_deleted', 0)}",
    ]
    if db_result.get("error"):
        lines.append(f"PostgreSQL ArenHost belum bisa cleanup: {str(db_result['error'])[:300]}")
    await update.message.reply_text("\n".join(lines))


def launch_restart_script(mode: str, delay_seconds: int = 5) -> None:
    use_windows = os.name == "nt" and RESTART_BACKEND in {"auto", "windows", "powershell"}
    if use_windows:
        if not RESTART_SERVICES_SCRIPT.exists():
            raise FileNotFoundError(f"Script restart tidak ditemukan: {RESTART_SERVICES_SCRIPT}")
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(RESTART_SERVICES_SCRIPT),
                "-Mode",
                mode,
                "-ProjectDir",
                str(BOT_ROOT),
                "-DelaySeconds",
                str(max(1, delay_seconds)),
            ],
            cwd=str(BOT_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            close_fds=True,
        )
        return

    if os.name != "nt" and RESTART_BACKEND in {
        "auto",
        "linux",
        "systemd",
        "cpanel",
    }:
        if not RESTART_SERVICES_LINUX_SCRIPT.exists():
            raise FileNotFoundError(
                f"Script restart Linux tidak ditemukan: {RESTART_SERVICES_LINUX_SCRIPT}"
            )
        subprocess.Popen(
            [
                "/bin/bash",
                str(RESTART_SERVICES_LINUX_SCRIPT),
                mode,
                str(max(1, delay_seconds)),
            ],
            cwd=str(BOT_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        return

    raise RuntimeError(f"Backend restart tidak didukung: {RESTART_BACKEND or 'kosong'}")


async def restart_service_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    command = (update.message.text or "").split()[0].lower().lstrip("/")
    mode_by_command = {
        "restartbot": "bot",
        "restartweb": "web",
        "restartotp": "otp",
        "restartall": "all",
    }
    mode = mode_by_command.get(command, "bot")
    label = {
        "bot": "bot",
        "web": "web dashboard",
        "otp": "OTP relay HCM",
        "all": "bot, web dashboard, dan OTP relay HCM",
    }[mode]

    await log_bot_usage(update, f"/{command}", bot=context.bot)
    await update.message.reply_text(
        f"♻️ Restart {label} dijadwalkan.\n"
        "Proses akan dimatikan dan dinyalakan ulang beberapa detik lagi."
    )
    logger.warning("Restart command requested by owner: mode=%s", mode)
    launch_restart_script(mode, delay_seconds=5)


async def run_gsheet_sync_with_retry(
    label: str,
    sync_func: Any,
    *args: Any,
) -> tuple[dict[str, Any] | None, str | None]:
    last_error: Exception | None = None
    for attempt in range(1, GSHEET_SYNC_RETRY_COUNT + 1):
        try:
            result = await asyncio.to_thread(sync_func, *args)
            return result, None
        except Exception as exc:
            last_error = exc
            logger.warning(
                "Gagal sinkron %s ke Google Sheet attempt %s/%s",
                label,
                attempt,
                GSHEET_SYNC_RETRY_COUNT,
                exc_info=exc,
            )
            if attempt < GSHEET_SYNC_RETRY_COUNT:
                await asyncio.sleep(GSHEET_SYNC_RETRY_DELAY_SECONDS)

    return None, str(last_error) if last_error else "Sync Google Sheet gagal tanpa detail."


def get_wfm_gsheet_worksheet(
    *,
    create_rows: int = 2000,
    create_cols: int = 40,
) -> gspread.Worksheet:
    if not WFM_GSHEET_ID:
        raise RuntimeError("WFM_GSHEET_ID belum diisi.")

    cache_key = (WFM_GSHEET_ID, WFM_GSHEET_WORKSHEET)
    cached = external_worksheet_cache_map.get(cache_key)
    if cached is not None:
        return cached

    spreadsheet = get_google_client().open_by_key(WFM_GSHEET_ID)
    try:
        worksheet = spreadsheet.worksheet(WFM_GSHEET_WORKSHEET)
    except WorksheetNotFound:
        worksheet = spreadsheet.add_worksheet(
            title=WFM_GSHEET_WORKSHEET,
            rows=max(create_rows, 100),
            cols=max(create_cols, 10),
        )
    external_worksheet_cache_map[cache_key] = worksheet
    return worksheet


def sync_wfm_download_to_gsheet(file_path: Path) -> dict[str, Any]:
    if not WFM_SYNC_TO_GSHEET:
        return {"enabled": False}

    stage = "membaca file WFM"
    try:
        values = load_wfm_xlsx_values(file_path)
        if not values:
            raise RuntimeError("File WFM kosong, tidak ada data yang bisa dikirim ke Google Sheet.")

        max_cols = max(len(row) for row in values)
        stage = "membuka worksheet WFM"
        worksheet = get_wfm_gsheet_worksheet(
            create_rows=len(values) + 10,
            create_cols=max_cols + 2,
        )
        target_rows = max(len(values) + 10, 100)
        target_cols = max(max_cols, 10)
        if worksheet.row_count < target_rows or worksheet.col_count < target_cols:
            stage = "resize worksheet WFM"
            run_gsheet_write(
                stage,
                lambda: worksheet.resize(
                    rows=max(target_rows, worksheet.row_count),
                    cols=max(target_cols, worksheet.col_count),
                ),
            )
        chunk_size = max(WFM_GSHEET_CHUNK_SIZE, 500)
        for start_index in range(0, len(values), chunk_size):
            chunk = values[start_index:start_index + chunk_size]
            start_row = start_index + 1
            end_row = start_row + len(chunk) - 1
            range_name = f"A{start_row}:{rowcol_to_a1(end_row, max_cols)}"
            stage = f"upload WFM baris {start_row}-{end_row}"
            run_gsheet_write(
                stage,
                lambda chunk=chunk, range_name=range_name: worksheet.update(
                    values=chunk,
                    range_name=range_name,
                    value_input_option="USER_ENTERED",
                ),
            )
        cleanup_ranges: list[str] = []
        if worksheet.row_count > len(values):
            cleanup_ranges.append(f"A{len(values) + 1}:{rowcol_to_a1(worksheet.row_count, worksheet.col_count)}")
        if worksheet.col_count > max_cols:
            cleanup_ranges.append(f"{rowcol_to_a1(1, max_cols + 1)}:{rowcol_to_a1(len(values), worksheet.col_count)}")
        if cleanup_ranges:
            stage = "bersihkan sisa data lama WFM"
            run_gsheet_write(stage, lambda cleanup_ranges=cleanup_ranges: worksheet.batch_clear(cleanup_ranges))
    except Exception as exc:
        raise RuntimeError(f"{stage}: {exc}") from exc

    return {
        "enabled": True,
        "worksheet": WFM_GSHEET_WORKSHEET,
        "total_rows": len(values),
        "data_rows": max(len(values) - 1, 0),
        "columns": max_cols,
    }


async def sync_wfm_download_to_gsheet_async(
    file_path: Path,
    *,
    date_start: str = "",
    date_end: str = "",
    region_site: str = "",
) -> tuple[dict[str, Any] | None, str | None]:
    db_result: dict[str, Any] | None = None
    try:
        values = await asyncio.to_thread(load_wfm_xlsx_values, file_path)
        db_result = await persist_integration_values_to_db_async(
            integration="WFM",
            command="DOWNLOAD_WFM",
            values=values,
            file_path=file_path,
            filters={
                "date_start": date_start,
                "date_end": date_end,
                "region_site": region_site,
            },
            source="wfm_download",
        )
    except Exception as exc:
        logger.warning("Gagal menyimpan hasil WFM ke PostgreSQL ArenHost sebelum sync GSheet", exc_info=exc)
        db_result = {"enabled": True, "error": str(exc)}

    from bima_hybrid import enabled as hybrid_enabled

    if not WFM_SYNC_TO_GSHEET or (hybrid_enabled() and db_result and db_result.get("error")):
        return {"enabled": False, "db_result": db_result}, None
    sync_result, sync_error = await run_gsheet_sync_with_retry("WFM", sync_wfm_download_to_gsheet, file_path)
    if sync_result:
        sync_result["db_result"] = db_result
    elif db_result:
        sync_result = {"db_result": db_result}
    return sync_result, sync_error


def build_wfm_gsheet_caption_line(sync_result: dict[str, Any] | None, sync_error: str | None) -> str:
    lines: list[str] = []
    db_result = sync_result.get("db_result") if sync_result else None
    if isinstance(db_result, dict):
        if db_result.get("error"):
            lines.append(f"PostgreSQL ArenHost: {str(db_result['error'])[:160]}")
        elif db_result.get("rows_written"):
            lines.append(f"PostgreSQL ArenHost: tersimpan {db_result['rows_written']} data")
        elif db_result.get("enabled") is False:
            lines.append("PostgreSQL ArenHost: nonaktif")
    if sync_result and sync_result.get("enabled") is False:
        lines.append("Google Sheet backup: sync nonaktif")
    elif sync_result and sync_result.get("worksheet"):
        lines.append(
            f"Google Sheet backup: {sync_result['worksheet']} "
            f"({sync_result['data_rows']} data, {sync_result['columns']} kolom)"
        )
    elif sync_error:
        lines.append(f"Google Sheet backup: gagal sync ({sync_error[:120]})")
    return "\n".join(lines)


def normalize_kpro_sheet_values(values: list[list[Any]] | None) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for raw_row in values or []:
        row = [normalize_wfm_sheet_cell(value) for value in raw_row]
        if not is_empty_wfm_row(row):
            rows.append(row)

    if not rows:
        return []

    max_cols = max(len(row) for row in rows)
    return [list(row) + [""] * (max_cols - len(row)) for row in rows]


def get_kpro_gsheet_worksheet(
    *,
    spreadsheet_id: str | None = None,
    worksheet_name: str | None = None,
    create_rows: int = 2000,
    create_cols: int = 40,
) -> gspread.Worksheet:
    target_spreadsheet_id = (spreadsheet_id or KPRO_GSHEET_ID or "").strip()
    target_worksheet_name = (worksheet_name or KPRO_GSHEET_WORKSHEET or "").strip()
    if not target_spreadsheet_id:
        raise RuntimeError("KPRO_GSHEET_ID belum diisi.")
    if not target_worksheet_name:
        raise RuntimeError("Nama worksheet KPRO belum diisi.")

    cache_key = (target_spreadsheet_id, target_worksheet_name)
    cached = external_worksheet_cache_map.get(cache_key)
    if cached is not None:
        return cached

    spreadsheet = get_google_client().open_by_key(target_spreadsheet_id)
    try:
        worksheet = spreadsheet.worksheet(target_worksheet_name)
    except WorksheetNotFound:
        worksheet = spreadsheet.add_worksheet(
            title=target_worksheet_name,
            rows=max(create_rows, 100),
            cols=max(create_cols, 10),
        )
    external_worksheet_cache_map[cache_key] = worksheet
    return worksheet


def build_kpro_gsheet_targets() -> list[dict[str, str]]:
    targets: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add_target(spreadsheet_id: str | None, worksheet_name: str | None) -> None:
        target_spreadsheet_id = (spreadsheet_id or "").strip()
        target_worksheet_name = (worksheet_name or "").strip()
        if not target_spreadsheet_id or not target_worksheet_name:
            return
        cache_key = (target_spreadsheet_id, target_worksheet_name)
        if cache_key in seen:
            return
        seen.add(cache_key)
        targets.append(
            {
                "spreadsheet_id": target_spreadsheet_id,
                "worksheet": target_worksheet_name,
            }
        )

    add_target(KPRO_GSHEET_ID, KPRO_GSHEET_WORKSHEET)
    if KPRO_COPY_ENDSTATED_SYNC_ENABLED:
        add_target(KPRO_COPY_ENDSTATED_GSHEET_ID, KPRO_COPY_ENDSTATED_WORKSHEET)
    return targets


def sync_kpro_values_to_gsheet(values: list[list[Any]] | None) -> dict[str, Any]:
    if not KPRO_SYNC_TO_GSHEET:
        return {"enabled": False}

    stage = "menyiapkan data KPRO"
    try:
        rows = normalize_kpro_sheet_values(values)
        if not rows:
            raise RuntimeError("Tabel KPRO kosong, tidak ada data yang bisa dikirim ke Google Sheet.")

        max_cols = max(len(row) for row in rows)
        targets = build_kpro_gsheet_targets()
        if not targets:
            raise RuntimeError("Target Google Sheet KPRO belum diisi.")

        target_rows = max(len(rows) + 10, 100)
        target_cols = max(max_cols, 10)
        chunk_size = max(KPRO_GSHEET_CHUNK_SIZE, 500)
        synced_worksheets: list[str] = []
        failed_worksheets: list[str] = []

        for target in targets:
            worksheet_name = target["worksheet"]
            try:
                stage = f"membuka worksheet KPRO {worksheet_name}"
                worksheet = get_kpro_gsheet_worksheet(
                    spreadsheet_id=target["spreadsheet_id"],
                    worksheet_name=worksheet_name,
                    create_rows=len(rows) + 10,
                    create_cols=max_cols + 2,
                )
                if worksheet.row_count < target_rows or worksheet.col_count < target_cols:
                    stage = f"resize worksheet KPRO {worksheet_name}"
                    run_gsheet_write(
                        stage,
                        lambda worksheet=worksheet: worksheet.resize(
                            rows=max(target_rows, worksheet.row_count),
                            cols=max(target_cols, worksheet.col_count),
                        ),
                    )
                for start_index in range(0, len(rows), chunk_size):
                    chunk = rows[start_index:start_index + chunk_size]
                    start_row = start_index + 1
                    end_row = start_row + len(chunk) - 1
                    range_name = f"A{start_row}:{rowcol_to_a1(end_row, max_cols)}"
                    stage = f"upload KPRO {worksheet_name} baris {start_row}-{end_row}"
                    run_gsheet_write(
                        stage,
                        lambda chunk=chunk, range_name=range_name, worksheet=worksheet: worksheet.update(
                            values=chunk,
                            range_name=range_name,
                            value_input_option="USER_ENTERED",
                        ),
                    )
                cleanup_ranges: list[str] = []
                if worksheet.row_count > len(rows):
                    cleanup_ranges.append(f"A{len(rows) + 1}:{rowcol_to_a1(worksheet.row_count, worksheet.col_count)}")
                if worksheet.col_count > max_cols:
                    cleanup_ranges.append(f"{rowcol_to_a1(1, max_cols + 1)}:{rowcol_to_a1(len(rows), worksheet.col_count)}")
                if cleanup_ranges:
                    stage = f"bersihkan sisa data lama KPRO {worksheet_name}"
                    run_gsheet_write(stage, lambda cleanup_ranges=cleanup_ranges, worksheet=worksheet: worksheet.batch_clear(cleanup_ranges))
                synced_worksheets.append(worksheet_name)
            except Exception as target_exc:
                failed_worksheets.append(f"{worksheet_name}: {target_exc}")
                logger.warning("Sync KPRO target %s gagal: %s", worksheet_name, target_exc)

        if not synced_worksheets:
            raise RuntimeError("; ".join(failed_worksheets) or "Semua target Google Sheet KPRO gagal sync.")
    except Exception as exc:
        raise RuntimeError(f"{stage}: {exc}") from exc

    return {
        "enabled": True,
        "worksheet": ", ".join(synced_worksheets),
        "worksheets": synced_worksheets,
        "failed_worksheets": failed_worksheets,
        "total_rows": len(rows),
        "data_rows": max(len(rows) - 1, 0),
        "columns": max_cols,
    }


def enrich_endstated_branch_with_copy_endstated2(values: list[list[Any]]) -> list[list[Any]]:
    if not values:
        return values

    source_sheet_name = (KPRO_COPY_ENDSTATED2_WORKSHEET or "").strip()
    spreadsheet_id = (KPRO_COPY_ENDSTATED_GSHEET_ID or "").strip()
    if not source_sheet_name or not spreadsheet_id:
        return values

    try:
        source_values = get_external_google_worksheet(spreadsheet_id, source_sheet_name).get_all_values()
    except Exception:
        logger.warning("Gagal membaca %s untuk enrichment teknisi KPRO", source_sheet_name, exc_info=True)
        return values
    if not source_values:
        return values

    def _index_map(headers: list[str]) -> dict[str, int]:
        return {str(header or "").strip().upper(): index for index, header in enumerate(headers)}

    source_headers = [str(cell or "").strip() for cell in source_values[0]]
    source_index = _index_map(source_headers)
    wonum_idx = source_index.get("WONUM")
    nik_idx = source_index.get("CHIEF_CODE")
    name_idx = source_index.get("CHIEF_NAME")
    if wonum_idx is None or nik_idx is None or name_idx is None:
        return values

    technician_by_wonum: dict[str, tuple[str, str]] = {}
    for row in source_values[1:]:
        wonum = str(row[wonum_idx] if wonum_idx < len(row) else "").strip()
        if not wonum:
            continue
        nik = str(row[nik_idx] if nik_idx < len(row) else "").strip()
        name = str(row[name_idx] if name_idx < len(row) else "").strip()
        if nik or name:
            technician_by_wonum[wonum] = (nik, name)
    if not technician_by_wonum:
        return values

    target_headers = [str(cell or "").strip() for cell in values[0]]
    target_index = _index_map(target_headers)
    target_wonum_idx = target_index.get("WONUM")
    if target_wonum_idx is None:
        return values

    enriched_headers = list(target_headers)
    for header in ("CHIEF_CODE", "CHIEF_NAME"):
        if header not in target_index:
            target_index[header] = len(enriched_headers)
            enriched_headers.append(header)

    enriched: list[list[Any]] = [enriched_headers]
    chief_code_idx = target_index["CHIEF_CODE"]
    chief_name_idx = target_index["CHIEF_NAME"]
    target_width = len(enriched_headers)
    for row in values[1:]:
        padded = [str(cell or "") for cell in row] + [""] * max(0, target_width - len(row))
        wonum = str(padded[target_wonum_idx] if target_wonum_idx < len(padded) else "").strip()
        nik, name = technician_by_wonum.get(wonum, ("", ""))
        if nik:
            padded[chief_code_idx] = nik
        if name:
            padded[chief_name_idx] = name
        enriched.append(padded[:target_width])
    return enriched


def sync_kpro_endstated_branch_snapshot_to_db() -> dict[str, Any]:
    if not KPRO_ENDSTATED_BRANCH_DB_SYNC_ENABLED:
        return {"enabled": False}
    if not db_write_available():
        return {"enabled": False, "reason": "database write disabled"}

    spreadsheet_id = (KPRO_COPY_ENDSTATED_GSHEET_ID or "").strip()
    worksheet_name = (KPRO_ENDSTATED_BRANCH_WORKSHEET or "").strip()
    if not spreadsheet_id or not worksheet_name:
        return {"enabled": False, "reason": "ENDSTATED_BRANCH target belum diisi"}

    worksheet = get_external_google_worksheet(spreadsheet_id, worksheet_name)
    values = enrich_endstated_branch_with_copy_endstated2(worksheet.get_all_values())
    imported = postgres_store.upsert_kpro_endstated_branch_rows(
        values,
        source=f"gsheet:{worksheet_name}",
        replace_source_snapshot=True,
    )
    return {
        "enabled": True,
        "worksheet": worksheet_name,
        "rows_written": imported,
    }


async def sync_kpro_endstated_branch_snapshot_to_db_async() -> dict[str, Any]:
    return await asyncio.to_thread(sync_kpro_endstated_branch_snapshot_to_db)


async def sync_kpro_endstated_branch_snapshot_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        result = await sync_kpro_endstated_branch_snapshot_to_db_async()
        if result.get("enabled") is False:
            logger.info("Sync snapshot ENDSTATED_BRANCH dilewati: %s", result)
            return
        logger.info("Sync snapshot ENDSTATED_BRANCH selesai: %s", result)
    except Exception:
        logger.warning("Gagal sync periodik snapshot ENDSTATED_BRANCH ke PostgreSQL ArenHost", exc_info=True)


async def sync_kpro_values_to_gsheet_async(
    values: list[list[Any]] | None,
    file_path: Path | None = None,
    screenshot_path: Path | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    db_result = await persist_integration_values_to_db_async(
        integration="KPRO",
        command="KPRO_ENDSTATE",
        values=values or [],
        file_path=file_path,
        screenshot_path=screenshot_path,
        filters={
            "territory": KPRO_DEFAULT_TERRITORY,
            "area": KPRO_DEFAULT_AREA,
            "regional": KPRO_DEFAULT_REGIONAL,
            "branch": KPRO_DEFAULT_BRANCH,
            "mode": KPRO_DEFAULT_MODE,
            "date_start": KPRO_DEFAULT_DATE_START,
            "date_end": KPRO_DEFAULT_DATE_END,
            "transaksi": KPRO_DEFAULT_TRANSAKSI,
            "product": KPRO_DEFAULT_PRODUCT,
            "reseller": KPRO_DEFAULT_RESELLER,
            "tbg": KPRO_DEFAULT_TBG,
            "homepassid": KPRO_DEFAULT_HOMEPASSID,
        },
        source="kpro_download",
    )
    if not KPRO_SYNC_TO_GSHEET:
        return {"enabled": False, "db_result": db_result}, None
    sync_result, sync_error = await run_gsheet_sync_with_retry("KPRO", sync_kpro_values_to_gsheet, values)
    if sync_result:
        sync_result["db_result"] = db_result
        try:
            if KPRO_ENDSTATED_BRANCH_DB_SYNC_DELAY_SECONDS:
                await asyncio.sleep(KPRO_ENDSTATED_BRANCH_DB_SYNC_DELAY_SECONDS)
            sync_result["endstated_branch_db_result"] = await sync_kpro_endstated_branch_snapshot_to_db_async()
        except Exception as exc:
            sync_result["endstated_branch_db_error"] = str(exc)[:300]
            logger.warning("Gagal sync snapshot ENDSTATED_BRANCH ke PostgreSQL ArenHost", exc_info=True)
    elif db_result:
        sync_result = {"db_result": db_result}
    return sync_result, sync_error


async def record_kpro_no_download_async(
    *,
    screenshot_path: Path | None,
    source: str,
    detail: str,
    table_values: list[list[Any]] | None = None,
) -> None:
    if not db_write_available():
        return
    rows = table_values or []
    payload = {
        "run_key": f"KPRO:NO_DOWNLOAD:{screenshot_path.resolve() if screenshot_path else datetime.now(LOCAL_TIMEZONE).isoformat()}"[:500],
        "integration": "KPRO",
        "command": "KPRO_ENDSTATE",
        "status": "NO_DOWNLOAD",
        "detail": detail[:500],
        "rows_read": max(len(rows) - 1, 0) if rows else 0,
        "rows_written": 0,
        "source": source,
        "screenshot_path": str(screenshot_path.resolve()) if screenshot_path else "",
        "filters": {
            "territory": KPRO_DEFAULT_TERRITORY,
            "area": KPRO_DEFAULT_AREA,
            "regional": KPRO_DEFAULT_REGIONAL,
            "branch": KPRO_DEFAULT_BRANCH,
            "mode": KPRO_DEFAULT_MODE,
            "date_start": KPRO_DEFAULT_DATE_START,
            "date_end": KPRO_DEFAULT_DATE_END,
            "transaksi": KPRO_DEFAULT_TRANSAKSI,
            "product": KPRO_DEFAULT_PRODUCT,
            "reseller": KPRO_DEFAULT_RESELLER,
            "tbg": KPRO_DEFAULT_TBG,
            "homepassid": KPRO_DEFAULT_HOMEPASSID,
        },
    }
    try:
        await asyncio.to_thread(postgres_store.insert_integration_run, payload)
    except Exception as exc:
        mark_db_write_error(exc, "KPRO no-download PostgreSQL ArenHost")
        logger.warning("Gagal mencatat KPRO no-download ke PostgreSQL ArenHost", exc_info=exc)


def build_kpro_gsheet_caption_line(sync_result: dict[str, Any] | None, sync_error: str | None) -> str:
    lines: list[str] = []
    db_result = sync_result.get("db_result") if sync_result else None
    if isinstance(db_result, dict):
        if db_result.get("error"):
            lines.append(f"PostgreSQL ArenHost: {str(db_result['error'])[:160]}")
        elif db_result.get("rows_written"):
            lines.append(f"PostgreSQL ArenHost: tersimpan {db_result['rows_written']} data")
        elif db_result.get("enabled") is False:
            lines.append("PostgreSQL ArenHost: nonaktif")
    if sync_result and sync_result.get("enabled") is False:
        lines.append("Google Sheet backup: sync nonaktif")
    elif sync_result and sync_result.get("worksheet"):
        worksheet_label = sync_result.get("worksheet") or ", ".join(sync_result.get("worksheets") or [])
        failed = sync_result.get("failed_worksheets") or []
        failed_suffix = f"; gagal: {', '.join(failed)[:100]}" if failed else ""
        lines.append(
            f"Google Sheet backup: {worksheet_label} "
            f"({sync_result['data_rows']} data, {sync_result['columns']} kolom){failed_suffix}"
        )
    elif sync_error:
        lines.append(f"Google Sheet backup: gagal sync ({sync_error[:120]})")
    return "\n".join(lines)


def get_external_google_worksheet(spreadsheet_id: str, worksheet_name: str) -> gspread.Worksheet:
    target_spreadsheet_id = (spreadsheet_id or "").strip()
    target_worksheet_name = (worksheet_name or "").strip()
    if not target_spreadsheet_id:
        raise RuntimeError("Spreadsheet report belum diisi.")
    if not target_worksheet_name:
        raise RuntimeError("Nama worksheet report belum diisi.")

    cache_key = (target_spreadsheet_id, target_worksheet_name)
    cached = external_worksheet_cache_map.get(cache_key)
    if cached is not None:
        return cached

    spreadsheet = get_google_client().open_by_key(target_spreadsheet_id)
    worksheet = spreadsheet.worksheet(target_worksheet_name)
    external_worksheet_cache_map[cache_key] = worksheet
    return worksheet


def read_gsheet_range_values(spreadsheet_id: str, worksheet_name: str, range_name: str) -> list[list[str]]:
    worksheet = get_external_google_worksheet(spreadsheet_id, worksheet_name)
    values = worksheet.get(range_name, value_render_option="FORMATTED_VALUE")
    return [[str(cell or "") for cell in row] for row in values]


def parse_report_watch_range(item: str) -> tuple[str, str]:
    raw = item.strip()
    if "!" not in raw:
        return KPRO_REPORT_CAPTURE_DAILY_SHEET, raw
    sheet_name, range_name = raw.split("!", 1)
    return sheet_name.strip().strip("'"), range_name.strip()


def load_kpro_report_capture_state() -> dict[str, Any]:
    try:
        if KPRO_REPORT_CAPTURE_STATE_FILE.exists():
            return json.loads(KPRO_REPORT_CAPTURE_STATE_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Gagal membaca state KPRO report capture", exc_info=exc)
    return {}


def save_kpro_report_capture_state(state: dict[str, Any]) -> None:
    try:
        KPRO_REPORT_CAPTURE_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        KPRO_REPORT_CAPTURE_STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("Gagal menyimpan state KPRO report capture", exc_info=exc)


def build_kpro_report_fingerprint() -> tuple[str, dict[str, Any]]:
    payload: dict[str, Any] = {"ranges": {}}
    for item in KPRO_REPORT_CAPTURE_WATCH_RANGES:
        sheet_name, range_name = parse_report_watch_range(item)
        values = read_gsheet_range_values(KPRO_REPORT_CAPTURE_GSHEET_ID, sheet_name, range_name)
        payload["ranges"][f"{sheet_name}!{range_name}"] = values
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest(), payload


def safe_text_size(draw: Any, text: str, font: Any) -> tuple[int, int]:
    if hasattr(draw, "textbbox"):
        box = draw.textbbox((0, 0), text, font=font)
        return max(0, box[2] - box[0]), max(0, box[3] - box[1])
    return draw.textsize(text, font=font)


def load_kpro_report_font(size: int, *, bold: bool = False) -> Any:
    if ImageFont is None:
        return None
    candidates = ("arialbd.ttf", "arial.ttf", "calibrib.ttf", "calibri.ttf") if bold else ("arial.ttf", "calibri.ttf")
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    return ImageFont.load_default()


def normalize_table_values_for_image(values: list[list[str]]) -> list[list[str]]:
    if not values:
        return [[""]]
    max_cols = max(len(row) for row in values) if values else 1
    return [list(row) + [""] * (max_cols - len(row)) for row in values]


def trim_empty_table_edges(values: list[list[str]]) -> list[list[str]]:
    rows = normalize_table_values_for_image(values)
    if not rows:
        return [[""]]

    def has_value(value: Any) -> bool:
        return bool(str(value or "").strip())

    non_empty_row_indexes = [
        row_index
        for row_index, row in enumerate(rows)
        if any(has_value(cell) for cell in row)
    ]
    if not non_empty_row_indexes:
        return [[""]]

    non_empty_col_indexes = [
        col_index
        for col_index in range(max(len(row) for row in rows))
        if any(has_value(row[col_index] if col_index < len(row) else "") for row in rows)
    ]
    first_row = non_empty_row_indexes[0]
    last_row = non_empty_row_indexes[-1]
    first_col = non_empty_col_indexes[0]
    last_col = non_empty_col_indexes[-1]
    return [row[first_col : last_col + 1] for row in rows[first_row : last_row + 1]]


def render_gsheet_values_image(values: list[list[str]], title: str) -> Any:
    if Image is None or ImageDraw is None:
        raise RuntimeError("Pillow belum tersedia, tidak bisa membuat capture report.")

    rows = normalize_table_values_for_image(trim_empty_table_edges(values))
    font = load_kpro_report_font(18)
    small_font = load_kpro_report_font(14)
    title_font = load_kpro_report_font(24, bold=True)
    probe = Image.new("RGB", (10, 10), "white")
    draw = ImageDraw.Draw(probe)

    max_cols = max(len(row) for row in rows)
    col_widths: list[int] = []
    for col_index in range(max_cols):
        samples = [row[col_index] if col_index < len(row) else "" for row in rows]
        longest = max((str(sample)[:32] for sample in samples), key=len, default="")
        text_width, _ = safe_text_size(draw, longest, font)
        col_widths.append(min(max(text_width + 22, 64), 170))

    row_height = 30
    margin = 18
    title_height = 42
    width = max(sum(col_widths) + (margin * 2), 420)
    height = title_height + (len(rows) * row_height) + (margin * 2)
    image = Image.new("RGB", (width, height), "#f8fafc")
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle((8, 8, width - 8, height - 8), radius=12, fill="#ffffff", outline="#cbd5e1", width=1)
    draw.text((margin, margin - 2), title, fill="#0f172a", font=title_font)

    y = margin + title_height
    for row_index, row in enumerate(rows):
        x = margin
        fill = "#e2e8f0" if row_index == 0 else ("#ffffff" if row_index % 2 else "#f8fafc")
        for col_index, width_px in enumerate(col_widths):
            value = str(row[col_index] if col_index < len(row) else "")
            if len(value) > 42:
                value = value[:39] + "..."
            draw.rectangle((x, y, x + width_px, y + row_height), fill=fill, outline="#cbd5e1")
            text_font = small_font if len(value) > 18 else font
            draw.text((x + 7, y + 7), value, fill="#111827", font=text_font)
            x += width_px
        y += row_height

    return image


def _ffg_scope_label(scope: dict[str, Any]) -> str:
    categories = scope.get("categories") if isinstance(scope.get("categories"), list) else []
    category_text = ", ".join(str(value).upper() for value in categories if str(value).strip()) or "SEMUA KATEGORI"
    service_area = str(scope.get("service_area") or "").strip().upper() or "SEMUA SA"
    sto = str(scope.get("sto") or "").strip().upper() or "SEMUA STO"
    return f"{category_text} · {service_area} · {sto}"


def _ffg_duration_label(seconds: Any) -> str:
    try:
        total_seconds = max(0, int(seconds))
    except (TypeError, ValueError):
        return "-"
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds_value = divmod(remainder, 60)
    if hours:
        return f"{hours} jam {minutes} menit"
    if minutes:
        return f"{minutes} menit {seconds_value} detik"
    return f"{seconds_value} detik"


def build_ffg_completion_caption(report: dict[str, Any]) -> str:
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    los_count = int(summary.get("los") or 0)
    completed_at = report.get("completed_at")
    if isinstance(completed_at, datetime):
        completed_label = completed_at.astimezone(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M WIB")
    else:
        completed_label = str(report.get("as_of") or "-")
    if los_count:
        operational_note = (
            f"⚠️ Ditemukan <b>{los_count:,}</b> nomor internet berstatus LOS. "
            "Mohon prioritaskan tindak lanjut preventif untuk LOS dan Underspec, "
            "serta lakukan verifikasi atau pengukuran ulang terhadap data Invalid dan Error Ukur."
        )
    else:
        operational_note = (
            "✅ Tidak ditemukan nomor internet berstatus LOS pada siklus ini. "
            "Mohon lakukan tindak lanjut preventif terhadap nomor internet Underspec, "
            "serta verifikasi atau pengukuran ulang terhadap data Invalid dan Error Ukur."
        )
    cc_line = f"\n\nCC: {escape(FFG_COMPLETION_REPORT_CC)}" if FFG_COMPLETION_REPORT_CC else ""
    metric_block = "\n".join([
        f"🌐 No. internet unik: {int(report.get('total') or 0):,}",
        f"✅ Selesai: {int(report.get('completed') or 0):,} ({float(report.get('progress') or 0):.1f}%)",
        f"🟢 Online spec: {int(summary.get('online_spec') or 0):,}",
        f"🟡 Underspec: {int(summary.get('underspec') or 0):,}",
        f"🟣 Invalid: {int(summary.get('invalid') or 0):,}",
        f"🔴 Error ukur: {int(summary.get('error') or 0):,}",
    ])
    return (
        "✅ <b>PENGUKURAN FFG SELESAI</b>\n"
        f"📅 {escape(completed_label)}\n"
        f"🎯 Filter: {escape(_ffg_scope_label(report.get('scope') or {}))}\n\n"
        f"<pre>{escape(metric_block)}</pre>\n"
        f"\n{operational_note}\n\n"
        f"⏱ Durasi siklus: <b>{escape(_ffg_duration_label(report.get('duration_seconds')))}</b>"
        f"{cc_line}"
    )


def render_ffg_completion_image(report: dict[str, Any]) -> Any:
    if Image is None or ImageDraw is None:
        raise RuntimeError("Pillow belum tersedia, tidak bisa membuat capture FFG.")

    width = 1600
    per_sa = report.get("per_sa") if isinstance(report.get("per_sa"), list) else []
    table_rows = [report.get("summary") or {}, *per_sa]
    height = 650 + max(3, len(table_rows)) * 58
    background = "#061521"
    panel = "#0b2132"
    line = "#1f3a4d"
    cyan = "#22d3ee"
    white = "#e8f1fa"
    muted = "#94a3b8"
    green = "#34d399"
    amber = "#fbbf24"
    red = "#fb7185"
    purple = "#c084fc"

    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)
    title_font = load_kpro_report_font(34, bold=True)
    section_font = load_kpro_report_font(21, bold=True)
    label_font = load_kpro_report_font(16, bold=True)
    value_font = load_kpro_report_font(30, bold=True)
    body_font = load_kpro_report_font(17)
    small_font = load_kpro_report_font(14)

    draw.rounded_rectangle((24, 24, width - 24, height - 24), radius=24, fill=background, outline=line, width=2)
    draw.text((55, 48), "PENGUKURAN IBOOSTER FFG", fill=white, font=title_font)
    draw.rounded_rectangle((1195, 48, 1515, 92), radius=18, fill="#073a36", outline="#0f766e", width=2)
    draw.text((1260, 59), "SELESAI 100%", fill=green, font=label_font)

    as_of = str(report.get("as_of") or "-")
    draw.text((58, 105), f"SIKLUS {as_of} · {_ffg_scope_label(report.get('scope') or {})}", fill=muted, font=body_font)

    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    kpis = [
        ("NO. INTERNET UNIK", report.get("total"), cyan),
        ("SELESAI", report.get("completed"), green),
        ("ONLINE SPEC", summary.get("online_spec"), green),
        ("UNDERSPEC", summary.get("underspec"), amber),
        ("INVALID", summary.get("invalid"), purple),
        ("ERROR UKUR", summary.get("error"), red),
    ]
    card_y = 155
    card_width = 238
    gap = 15
    for index, (label, value, color) in enumerate(kpis):
        x = 55 + index * (card_width + gap)
        draw.rounded_rectangle((x, card_y, x + card_width, card_y + 125), radius=16, fill=panel, outline=line, width=2)
        draw.text((x + 18, card_y + 18), label, fill=muted, font=small_font)
        draw.text((x + 18, card_y + 55), f"{int(value or 0):,}", fill=color, font=value_font)

    draw.text((55, 315), "HASIL PER BRANCH & SERVICE AREA", fill=cyan, font=section_font)
    headers = ["BRANCH / SA", "TOTAL", "ONLINE SPEC", "UNDERSPEC", "LOS", "OFFLINE", "DYING GASP", "INVALID", "ERROR"]
    widths = [355, 125, 175, 155, 100, 105, 145, 125, 125]
    table_x = 55
    table_y = 355
    x = table_x
    for label, column_width in zip(headers, widths):
        draw.rectangle((x, table_y, x + column_width, table_y + 48), fill="#0a5266", outline=line)
        draw.text((x + 10, table_y + 14), label, fill=white, font=small_font)
        x += column_width

    for row_index, row in enumerate(table_rows):
        y = table_y + 48 + row_index * 58
        row_fill = "#0d2b3d" if row_index == 0 else (panel if row_index % 2 else "#0a1c2a")
        values = [
            str(row.get("service_area") or "-"), int(row.get("total") or 0),
            int(row.get("online_spec") or 0), int(row.get("underspec") or 0),
            int(row.get("los") or 0), int(row.get("offline") or 0),
            int(row.get("dying_gasp") or 0), int(row.get("invalid") or 0),
            int(row.get("error") or 0),
        ]
        x = table_x
        for column_index, (value, column_width) in enumerate(zip(values, widths)):
            draw.rectangle((x, y, x + column_width, y + 58), fill=row_fill, outline=line)
            text_fill = white if column_index == 0 else (cyan if value else muted)
            draw.text((x + 12, y + 18), str(value), fill=text_fill, font=label_font if row_index == 0 else body_font)
            x += column_width

    footer_y = table_y + 48 + len(table_rows) * 58 + 30
    completed_at = report.get("completed_at")
    completed_label = completed_at.astimezone(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S WIB") if isinstance(completed_at, datetime) else "-"
    draw.text(
        (55, footer_y),
        f"{int(report.get('batch_count') or 0)} batch · Durasi {_ffg_duration_label(report.get('duration_seconds'))} · Selesai {completed_label}",
        fill=muted,
        font=body_font,
    )
    draw.text((55, footer_y + 34), "Sumber: hasil pengukuran IBooster pada cycle_id yang sama.", fill=muted, font=small_font)
    return image


async def capture_ffg_dashboard_image(report: dict[str, Any]) -> Any:
    """Capture the real FFG web dashboard; retain the renderer only as a safe fallback."""
    if not WEB_PUBLIC_BASE_URL or Image is None:
        return render_ffg_completion_image(report)
    try:
        from playwright.async_api import async_playwright

        scope = report.get("scope") if isinstance(report.get("scope"), dict) else {}
        params: list[tuple[str, str]] = [("date", str(report.get("as_of") or ""))]
        categories = scope.get("categories") if isinstance(scope.get("categories"), list) else []
        params.extend(("category", str(value)) for value in categories if str(value).strip())
        if str(scope.get("service_area") or "").strip():
            params.append(("service_area", str(scope["service_area"])))
        if str(scope.get("sto") or "").strip():
            params.append(("sto", str(scope["sto"])))
        target_url = f"{WEB_PUBLIC_BASE_URL}/ffg-warranty?{urlencode(params)}"
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width": 1600, "height": 1050}, device_scale_factor=1)
            web_secret = os.getenv("WEB_SECRET_KEY", "").strip()
            if web_secret:
                from flask import Flask
                from flask.sessions import SecureCookieSessionInterface

                signing_app = Flask("ffg-report-capture")
                signing_app.config["SECRET_KEY"] = web_secret
                serializer = SecureCookieSessionInterface().get_signing_serializer(signing_app)
                if serializer is not None:
                    session_value = serializer.dumps({
                        "web_authenticated": True,
                        "web_username": os.getenv("WEB_LOGIN_USERNAME", "FFG REPORT") or "FFG REPORT",
                        "_permanent": True,
                    })
                    await context.add_cookies([{"name": "session", "value": session_value, "url": WEB_PUBLIC_BASE_URL}])
            page = await context.new_page()
            await page.goto(target_url, wait_until="networkidle", timeout=90_000)
            if "/login" in page.url:
                username = os.getenv("WEB_LOGIN_USERNAME", "").strip()
                password = os.getenv("WEB_LOGIN_PASSWORD", "")
                if not username or not password:
                    raise RuntimeError("Credential login web untuk capture belum tersedia")
                await page.locator('input[name="username"]').fill(username)
                await page.locator('input[name="password"]').fill(password)
                await page.locator('button[type="submit"]').click()
                await page.wait_for_url("**/ffg-warranty**", wait_until="networkidle", timeout=90_000)
            capture_font_css = ""
            capture_font_path = Path(os.getenv(
                "FFG_CAPTURE_FONT_PATH",
                str(Path(__file__).with_name("static") / "fonts" / "Inter-Variable.ttf"),
            ))
            capture_font_family = 'Arial,sans-serif'
            if capture_font_path.is_file():
                encoded_font = base64.b64encode(capture_font_path.read_bytes()).decode("ascii")
                capture_font_css = (
                    '@font-face{font-family:"FFGCapture";src:url(data:font/ttf;base64,'
                    f'{encoded_font}) format("truetype");font-weight:100 900;font-style:normal;font-display:block}}'
                )
                capture_font_family = '"FFGCapture",Arial,sans-serif'
            await page.add_style_tag(content=(
                capture_font_css
                + f".ffg,.ffg *{{font-family:{capture_font_family}!important}}"
                ".sidebar,.topbar,.ffg-hero,.ffg-filter{display:none!important}"
                ".page-shell{display:block!important}.main-content{padding:12px!important;max-width:100vw!important;width:100%!important}"
                ".ffg{gap:14px!important}"
            ))
            await page.evaluate("document.fonts.load('16px FFGCapture')")
            await page.evaluate("document.fonts.ready")
            capture = await page.locator(".ffg").screenshot(type="png")
            await browser.close()
        return Image.open(io.BytesIO(capture)).convert("RGB")
    except Exception:
        logger.exception("Capture asli dashboard FFG gagal; memakai fallback")
        return render_ffg_completion_image(report)


def build_ffg_completion_workbook(report: dict[str, Any]) -> Any:
    """Create an auditable dashboard + detail workbook for one exact FFG cycle."""
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, DoughnutChart, Reference
    from openpyxl.chart.label import DataLabelList
    from openpyxl.chart.shapes import GraphicalProperties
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
    line = "1F3A4D"

    workbook = Workbook()
    dashboard = workbook.active
    dashboard.title = "Dashboard"
    detail = workbook.create_sheet("Detail Pengukuran")
    dashboard.sheet_view.showGridLines = False
    detail.sheet_view.showGridLines = False

    as_of = str(report.get("as_of") or "-")
    dashboard.merge_cells("A1:N2")
    dashboard["A1"] = f"LAPORAN HASIL PENGUKURAN Karantina FFG 60 Hari · {as_of}"
    dashboard["A1"].font = Font(color=white, bold=True, size=20)
    dashboard["A1"].fill = PatternFill("solid", fgColor=navy)
    dashboard["A1"].alignment = Alignment(vertical="center")
    dashboard.merge_cells("A4:N4")
    dashboard["A4"] = f"Filter: {_ffg_scope_label(report.get('scope') or {})}"
    dashboard["A4"].font = Font(color=muted, italic=True)
    dashboard["A4"].fill = PatternFill("solid", fgColor=panel)
    dashboard.merge_cells("A5:N5")
    dashboard["A5"] = "Karantina FFG 60 Hari · Dashboard dihitung otomatis dari Detail Pengukuran"
    dashboard["A5"].font = Font(color=cyan, bold=True)
    dashboard["A5"].fill = PatternFill("solid", fgColor=panel)

    detail_last_row = max(2, len(report.get("rows") or []) + 1)
    detail_service_range = f"'Detail Pengukuran'!$A$2:$A${detail_last_row}"
    detail_remaining_range = f"'Detail Pengukuran'!$N$2:$N${detail_last_row}"
    detail_status_range = f"'Detail Pengukuran'!$O$2:$O${detail_last_row}"
    kpis = [
        ("GARANSI AKTIF", f"=COUNTA({detail_service_range})", cyan),
        ("RILIS <1 BULAN", f'=COUNTIFS({detail_remaining_range},">=8",{detail_remaining_range},"<=30")', cyan),
        ("RILIS ≤7 HARI", f'=COUNTIFS({detail_remaining_range},">=1",{detail_remaining_range},"<=7")', amber),
        ("RILIS <24 JAM", f'=COUNTIF({detail_remaining_range},0)', amber),
        ("ONLINE SPEC", f'=COUNTIF({detail_status_range},"ONLINE_SPEC")', green),
        ("UNDERSPEC", f'=COUNTIF({detail_status_range},"ONLINE_UNDERSPEC")', amber),
    ]
    for index, (label, formula, color) in enumerate(kpis):
        start = 1 + index * 2
        dashboard.merge_cells(start_row=7, start_column=start, end_row=7, end_column=start + 1)
        dashboard.merge_cells(start_row=8, start_column=start, end_row=9, end_column=start + 1)
        label_cell = dashboard.cell(7, start, label)
        value_cell = dashboard.cell(8, start, formula)
        for cell in (label_cell, value_cell):
            cell.fill = PatternFill("solid", fgColor=panel)
            cell.alignment = Alignment(horizontal="center", vertical="center")
        label_cell.font = Font(color=muted, bold=True, size=10)
        value_cell.font = Font(color=color, bold=True, size=22)

    quarantine_rows = [
        ("GARANSI AKTIF", f"=COUNTA({detail_service_range})"),
        ("BARU PS", f'=COUNTIFS({detail_remaining_range},">=31",{detail_remaining_range},"<=60")'),
        ("RILIS <1 BULAN", f'=COUNTIFS({detail_remaining_range},">=8",{detail_remaining_range},"<=30")'),
        ("RILIS ≤7 HARI", f'=COUNTIFS({detail_remaining_range},">=1",{detail_remaining_range},"<=7")'),
        ("RILIS <24 JAM", f'=COUNTIF({detail_remaining_range},0)'),
    ]
    dashboard["A12"] = "INFORMASI KARANTINA / GARANSI AKTIF"
    dashboard["A12"].font = Font(color=cyan, bold=True, size=12)
    dashboard["A13"], dashboard["B13"], dashboard["C13"] = "Status", "Jumlah", "%"
    for row_index, (label, formula) in enumerate(quarantine_rows, 14):
        dashboard.cell(row_index, 1, label)
        dashboard.cell(row_index, 2, formula)
        dashboard.cell(row_index, 3, f'=IFERROR(B{row_index}/$B$14,0)')
        dashboard.cell(row_index, 3).number_format = "0.0%"

    per_sa = report.get("per_sa") if isinstance(report.get("per_sa"), list) else []
    dashboard["E12"] = "RINGKASAN PER SERVICE AREA"
    dashboard["E12"].font = Font(color=cyan, bold=True, size=12)
    sa_headers = ["Service Area", "Total", "% Komposisi", "Online Spec", "Underspec", "Invalid", "Error"]
    for column_index, label in enumerate(sa_headers, 5):
        dashboard.cell(13, column_index, label)
    for row_index, row in enumerate(per_sa, 14):
        sa_name = str(row.get("service_area") or "-")
        escaped_sa = sa_name.replace('"', '""')
        detail_sa_range = f"'Detail Pengukuran'!$H$2:$H${detail_last_row}"
        values = [sa_name, f'=COUNTIF({detail_sa_range},"{escaped_sa}")', f'=IFERROR(F{row_index}/$B$14,0)',
                  f'=COUNTIFS({detail_sa_range},"{escaped_sa}",{detail_status_range},"ONLINE_SPEC")',
                  f'=COUNTIFS({detail_sa_range},"{escaped_sa}",{detail_status_range},"ONLINE_UNDERSPEC")',
                  f'=COUNTIFS({detail_sa_range},"{escaped_sa}",{detail_status_range},"INVALID_NULL")',
                  f'=COUNTIFS({detail_sa_range},"{escaped_sa}",{detail_status_range},"NOT_FOUND")'
                  f'+COUNTIFS({detail_sa_range},"{escaped_sa}",{detail_status_range},"NO_USAGE")'
                  f'+COUNTIFS({detail_sa_range},"{escaped_sa}",{detail_status_range},"BUKAN_TREG6")'
                  f'+COUNTIFS({detail_sa_range},"{escaped_sa}",{detail_status_range},"ERROR")']
        for column_index, value in enumerate(values, 5):
            dashboard.cell(row_index, column_index, value)
        dashboard.cell(row_index, 7).number_format = "0.0%"

    header_fill = PatternFill("solid", fgColor="0A5266")
    for header_range in ("A13:C13", "E13:K13"):
        for cell in dashboard[header_range][0]:
            cell.fill = header_fill
            cell.font = Font(color=white, bold=True)
            cell.alignment = Alignment(horizontal="center", vertical="center")
    thin = Side(style="thin", color=line)
    for row_cells in dashboard.iter_rows(min_row=13, max_row=max(20, 13 + len(per_sa)), min_col=1, max_col=14):
        for cell in row_cells:
            cell.border = Border(bottom=thin)
            if cell.row > 13:
                cell.font = Font(color=white)
                cell.fill = PatternFill("solid", fgColor=navy)

    quarantine_chart = BarChart()
    quarantine_chart.type = "col"
    quarantine_chart.title = "Profil Karantina FFG 60 Hari"
    quarantine_chart.legend = None
    quarantine_chart.add_data(Reference(dashboard, min_col=2, min_row=13, max_row=18), titles_from_data=True)
    quarantine_chart.set_categories(Reference(dashboard, min_col=1, min_row=14, max_row=18))
    quarantine_chart.height = 8
    quarantine_chart.width = 13
    quarantine_chart.graphical_properties = GraphicalProperties(solidFill="DCEEFF")
    quarantine_chart.plot_area.graphicalProperties = GraphicalProperties(solidFill="DCEEFF")
    dashboard.add_chart(quarantine_chart, "A21")
    if per_sa:
        sa_chart = DoughnutChart()
        sa_chart.title = "Komposisi order per SA"
        sa_chart.holeSize = 58
        sa_chart.add_data(Reference(dashboard, min_col=6, min_row=13, max_row=13 + len(per_sa)), titles_from_data=True)
        sa_chart.set_categories(Reference(dashboard, min_col=5, min_row=14, max_row=13 + len(per_sa)))
        sa_chart.dataLabels = DataLabelList()
        sa_chart.dataLabels.showPercent = True
        sa_chart.dataLabels.showLeaderLines = True
        sa_chart.height = 8
        sa_chart.width = 11
        sa_chart.graphical_properties = GraphicalProperties(solidFill="DCEEFF")
        sa_chart.plot_area.graphicalProperties = GraphicalProperties(solidFill="DCEEFF")
        dashboard.add_chart(sa_chart, "H21")
    for column in range(1, 15):
        dashboard.column_dimensions[get_column_letter(column)].width = 14
    dashboard.column_dimensions["A"].width = 22
    dashboard.column_dimensions["E"].width = 24
    dashboard.freeze_panes = "A7"
    dashboard.sheet_properties.pageSetUpPr.fitToPage = True
    dashboard.page_setup.orientation = "landscape"
    dashboard.page_setup.fitToWidth = 1
    dashboard.page_setup.fitToHeight = 1
    dashboard.print_area = "A1:N38"
    for row_cells in dashboard.iter_rows(min_row=1, max_row=38, min_col=1, max_col=14):
        for cell in row_cells:
            if cell.fill.fill_type is None:
                cell.fill = PatternFill("solid", fgColor=navy)

    columns = [
        ("service_number", "No. Internet"), ("canonical_order_id", "AO / Order ID"),
        ("work_order_no", "WONUM"), ("source", "Sumber"), ("order_prefix", "Kategori"),
        ("product", "Produk"), ("crm_order_type", "CRM Order Type"),
        ("service_area", "Service Area"), ("sto", "STO"), ("area", "Area"),
        ("ps_at", "Tanggal PS"), ("age_days", "Umur PS (hari)"),
        ("warranty_end", "Akhir Garansi"), ("remaining_days", "Sisa (hari)"),
        ("measurement_status", "Status Ukur"),
        ("onu_link_status", "Status Link"), ("olt_rx_power", "OLT RX (dBm)"),
        ("onu_rx_power", "ONU RX (dBm)"), ("signal_status", "Status Signal"),
        ("measurement_odp", "ODP Hasil Ukur"), ("ont_serial_number", "ONT Serial"),
        ("fiber_length", "Fiber Length"), ("measured_at", "Waktu Ukur"),
        ("integration_job_id", "Batch"), ("measurement_error", "Error Ukur"),
        ("technician_nik", "NIK Teknisi"), ("technician_name", "Nama Teknisi"),
        ("customer", "Pelanggan"), ("refreshed_at", "Refresh Canonical"),
    ]
    detail.append([label for _, label in columns])
    rows = report.get("rows") if isinstance(report.get("rows"), list) else []
    as_of_date = datetime.strptime(as_of, "%Y-%m-%d").date() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of) else datetime.now(LOCAL_TIMEZONE).date()
    for detail_row_index, row in enumerate(rows, 2):
        status = str(row.get("measurement_status") or "BELUM_DIUKUR").upper()
        enriched = {
            **row,
            "signal_status": "NORMAL" if status == "ONLINE_SPEC" else ("UNDERSPEC" if status == "ONLINE_UNDERSPEC" else "-"),
        }
        values = []
        for key, _label in columns:
            value = enriched.get(key)
            if isinstance(value, datetime) and value.tzinfo is not None:
                value = value.astimezone(LOCAL_TIMEZONE).replace(tzinfo=None)
            if key in {"olt_rx_power", "onu_rx_power"} and value is not None:
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    value = None
            values.append(value if value not in (None, "") else "-")
        detail.append(values)
        detail.cell(detail_row_index, 12, f'=IF(K{detail_row_index}="",0,MAX(0,Dashboard!$N$6-K{detail_row_index}))')
        detail.cell(detail_row_index, 13, f'=IF(K{detail_row_index}="","",K{detail_row_index}+60)')
        detail.cell(detail_row_index, 14, f'=IF(M{detail_row_index}="",0,MAX(0,M{detail_row_index}-Dashboard!$N$6))')

    dashboard["N6"] = as_of_date
    dashboard["N6"].number_format = "dd/mm/yyyy"
    dashboard["N6"].font = Font(color=navy)

    for cell in detail[1]:
        cell.fill = header_fill
        cell.font = Font(color=white, bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    detail.freeze_panes = "D2"
    detail.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{max(1, len(rows) + 1)}"
    widths = [17, 28, 17, 14, 12, 15, 18, 23, 10, 17, 19, 14, 17, 12, 20, 14, 14, 14, 16, 24, 22, 15, 20, 11, 34, 15, 25, 28, 20]
    for index, width in enumerate(widths, 1):
        detail.column_dimensions[get_column_letter(index)].width = width
    detail_border = Border(bottom=Side(style="thin", color="D7E2EA"))
    alternate_fill = PatternFill("solid", fgColor="F3F8FB")
    for row_index, cells in enumerate(detail.iter_rows(min_row=2), 2):
        for cell in cells:
            cell.alignment = Alignment(vertical="top")
            cell.font = Font(color="1E293B", size=10)
            cell.border = detail_border
            if row_index % 2 == 0:
                cell.fill = alternate_fill
    for column in (11, 13, 23, 29):
        for cells in detail.iter_cols(min_col=column, max_col=column, min_row=2, max_row=max(2, len(rows) + 1)):
            for cell in cells:
                if isinstance(cell.value, datetime):
                    cell.number_format = "dd/mm/yyyy hh:mm"
    for column in (17, 18):
        for cells in detail.iter_cols(min_col=column, max_col=column, min_row=2, max_row=max(2, len(rows) + 1)):
            for cell in cells:
                if isinstance(cell.value, (int, float)):
                    cell.number_format = '0.00 "dBm"'
    if rows:
        last_row = len(rows) + 1
        detail.conditional_formatting.add(f"S2:S{last_row}", FormulaRule(formula=['$S2="NORMAL"'], fill=PatternFill("solid", fgColor="DCFCE7"), font=Font(color="166534", bold=True)))
        detail.conditional_formatting.add(f"S2:S{last_row}", FormulaRule(formula=['$S2="UNDERSPEC"'], fill=PatternFill("solid", fgColor="FEF3C7"), font=Font(color="92400E", bold=True)))
    detail.sheet_properties.pageSetUpPr.fitToPage = True
    detail.page_setup.orientation = "landscape"
    detail.page_setup.fitToWidth = 1
    detail.page_setup.fitToHeight = 0
    return workbook


def export_gsheet_range_pdf(spreadsheet_id: str, worksheet_name: str, range_name: str) -> bytes:
    worksheet = get_external_google_worksheet(spreadsheet_id, worksheet_name)
    credentials = get_google_credentials()
    credentials.refresh(Request())
    params = {
        "format": "pdf",
        "gid": str(worksheet.id),
        "range": range_name,
        "portrait": "false",
        "fitw": "true",
        "sheetnames": "false",
        "printtitle": "false",
        "pagenumbers": "false",
        "gridlines": "false",
        "fzr": "false",
        "size": "7",
        "top_margin": "0.10",
        "bottom_margin": "0.10",
        "left_margin": "0.10",
        "right_margin": "0.10",
    }
    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/export?{urlencode(params)}"
    response = requests.get(
        url,
        headers={"Authorization": f"Bearer {credentials.token}"},
        timeout=(GOOGLE_API_CONNECT_TIMEOUT_SECONDS, GOOGLE_API_READ_TIMEOUT_SECONDS),
    )
    response.raise_for_status()
    content_type = response.headers.get("content-type", "")
    if "pdf" not in content_type.lower():
        raise RuntimeError(f"Export range tidak menghasilkan PDF: {content_type}")
    return response.content


def render_pdf_first_page_to_image(pdf_bytes: bytes, *, zoom: float = 2.0) -> Any:
    try:
        import fitz
    except Exception as exc:
        raise RuntimeError("PyMuPDF belum terinstall untuk render PDF export Google Sheets.") from exc
    if Image is None:
        raise RuntimeError("Pillow belum tersedia, tidak bisa render PDF.")

    document = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        page = document.load_page(0)
        pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        return Image.open(io.BytesIO(pixmap.tobytes("png"))).convert("RGB")
    finally:
        document.close()


def render_gsheet_range_capture_image(spreadsheet_id: str, worksheet_name: str, range_name: str) -> Any:
    if KPRO_REPORT_CAPTURE_USE_PDF_EXPORT:
        try:
            pdf_bytes = export_gsheet_range_pdf(spreadsheet_id, worksheet_name, range_name)
            return render_pdf_first_page_to_image(pdf_bytes)
        except Exception as exc:
            logger.warning(
                "Capture PDF range %s!%s gagal, fallback ke render values",
                worksheet_name,
                range_name,
                exc_info=exc,
            )
    values = read_gsheet_range_values(spreadsheet_id, worksheet_name, range_name)
    return render_gsheet_values_image(values, f"{worksheet_name}!{range_name}")


def resize_image_to_width(image: Any, width: int) -> Any:
    if image.width == width:
        return image
    height = max(1, int(image.height * (width / image.width)))
    resampling = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS
    return image.resize((width, height), resampling)


def crop_image_to_visible_content(image: Any, *, margin_px: int | None = None) -> Any:
    if not KPRO_REPORT_CAPTURE_AUTO_CROP_ENABLED or Image is None:
        return image
    if image.mode != "RGB":
        image = image.convert("RGB")

    threshold = KPRO_REPORT_CAPTURE_CROP_WHITE_THRESHOLD
    margin = KPRO_REPORT_CAPTURE_CROP_MARGIN_PX if margin_px is None else max(0, margin_px)
    width, height = image.size
    pixels = image.load()
    left = width
    top = height
    right = -1
    bottom = -1

    for y in range(height):
        for x in range(width):
            r, g, b = pixels[x, y]
            if r < threshold or g < threshold or b < threshold:
                if x < left:
                    left = x
                if y < top:
                    top = y
                if x > right:
                    right = x
                if y > bottom:
                    bottom = y

    if right < left or bottom < top:
        return image

    left = max(0, left - margin)
    top = max(0, top - margin)
    right = min(width, right + margin + 1)
    bottom = min(height, bottom + margin + 1)

    if left == 0 and top == 0 and right == width and bottom == height:
        return image
    return image.crop((left, top, right, bottom))


def save_kpro_report_capture_image(image: Any, label: str, stamp: str) -> Path:
    KPRO_REPORT_CAPTURE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe_label = re.sub(r"[^A-Za-z0-9_-]+", "_", label).strip("_").lower() or "capture"
    output_path = KPRO_REPORT_CAPTURE_OUTPUT_DIR / f"kpro_report_{stamp}_{safe_label}.png"
    image.save(output_path, format="PNG", optimize=True)
    return output_path


def build_kpro_report_capture_images() -> list[tuple[str, Path]]:
    captures = [
        (
            "Dashboard Report",
            "dashboard_report",
            KPRO_REPORT_CAPTURE_DASHBOARD_SHEET,
            KPRO_REPORT_CAPTURE_DASHBOARD_RANGE,
        ),
        (
            "Daily PS/RE B1:G18",
            "daily_ps_re_1",
            KPRO_REPORT_CAPTURE_DAILY_SHEET,
            KPRO_REPORT_CAPTURE_DAILY_RANGE_1,
        ),
        (
            "Daily PS/RE K3:S20",
            "daily_ps_re_2",
            KPRO_REPORT_CAPTURE_DAILY_SHEET,
            KPRO_REPORT_CAPTURE_DAILY_RANGE_2,
        ),
    ]
    stamp = datetime.now(LOCAL_TIMEZONE).strftime("%Y%m%d_%H%M%S")
    image_paths: list[tuple[str, Path]] = []
    for title, label, sheet_name, range_name in captures:
        image = render_gsheet_range_capture_image(
            KPRO_REPORT_CAPTURE_GSHEET_ID,
            sheet_name,
            range_name,
        )
        image = crop_image_to_visible_content(image)
        image_paths.append((title, save_kpro_report_capture_image(image, label, stamp)))
    return image_paths


def build_kpro_report_collage(
    dashboard_values: list[list[str]],
    daily_values_1: list[list[str]],
    daily_values_2: list[list[str]],
) -> Path:
    dashboard_image = render_gsheet_range_capture_image(
        KPRO_REPORT_CAPTURE_GSHEET_ID,
        KPRO_REPORT_CAPTURE_DASHBOARD_SHEET,
        KPRO_REPORT_CAPTURE_DASHBOARD_RANGE,
    )
    daily_image_1 = render_gsheet_range_capture_image(
        KPRO_REPORT_CAPTURE_GSHEET_ID,
        KPRO_REPORT_CAPTURE_DAILY_SHEET,
        KPRO_REPORT_CAPTURE_DAILY_RANGE_1,
    )
    daily_image_2 = render_gsheet_range_capture_image(
        KPRO_REPORT_CAPTURE_GSHEET_ID,
        KPRO_REPORT_CAPTURE_DAILY_SHEET,
        KPRO_REPORT_CAPTURE_DAILY_RANGE_2,
    )

    dashboard_image = crop_image_to_visible_content(dashboard_image)
    daily_image_1 = crop_image_to_visible_content(daily_image_1)
    daily_image_2 = crop_image_to_visible_content(daily_image_2)

    max_width = min(max(dashboard_image.width, 1100), 1700)
    dashboard_image = resize_image_to_width(dashboard_image, max_width)
    half_width = max(420, (max_width - 18) // 2)
    daily_image_1 = resize_image_to_width(daily_image_1, half_width)
    daily_image_2 = resize_image_to_width(daily_image_2, half_width)

    bottom_height = max(daily_image_1.height, daily_image_2.height)
    total_height = dashboard_image.height + bottom_height + 36
    collage = Image.new("RGB", (max_width, total_height), "#0f172a")
    collage.paste(dashboard_image, ((max_width - dashboard_image.width) // 2, 0))
    collage.paste(daily_image_1, (0, dashboard_image.height + 18))
    collage.paste(daily_image_2, (max_width - daily_image_2.width, dashboard_image.height + 18))

    KPRO_REPORT_CAPTURE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(LOCAL_TIMEZONE).strftime("%Y%m%d_%H%M%S")
    output_path = KPRO_REPORT_CAPTURE_OUTPUT_DIR / f"kpro_report_{stamp}.png"
    collage.save(output_path, format="PNG", optimize=True)
    return output_path


def build_kpro_report_text(values: list[list[str]]) -> str:
    lines: list[str] = []
    for row in values:
        text = " ".join(str(cell or "").strip() for cell in row if str(cell or "").strip()).strip()
        if text:
            lines.append(text)
    return "\n".join(lines).strip()


def build_kpro_report_capture_payload() -> tuple[list[tuple[str, Path]], str, str]:
    fingerprint, _ = build_kpro_report_fingerprint()
    text_values = read_gsheet_range_values(
        KPRO_REPORT_CAPTURE_GSHEET_ID,
        KPRO_REPORT_CAPTURE_TEXT_SHEET,
        KPRO_REPORT_CAPTURE_TEXT_RANGE,
    )
    image_paths = build_kpro_report_capture_images()
    return image_paths, build_kpro_report_text(text_values), fingerprint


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


async def send_kpro_report_capture_to_targets(
    bot_instance: Any,
    *,
    force_send: bool = False,
    source: str = "watch",
) -> bool:
    if not KPRO_REPORT_CAPTURE_ENABLED:
        return False
    if not KPRO_REPORT_CAPTURE_TARGET_CHAT_IDS:
        logger.warning("KPRO report capture aktif, tapi target chat belum diisi")
        return False

    state = load_kpro_report_capture_state()
    fingerprint, _ = await asyncio.to_thread(build_kpro_report_fingerprint)
    if not force_send and state.get("fingerprint") == fingerprint:
        return False
    image_paths, report_text, fingerprint = await asyncio.to_thread(build_kpro_report_capture_payload)

    timestamp = datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S")
    base_caption = (
        "📊 UPDATE PROGRESS PS NEW SALES (AO) INDIHOME BRANCH PALANGKARAYA\n"
        f"Update: {timestamp} WIB"
    )
    text_message = report_text or "Data teks report kosong."
    thread_kwargs = (
        {"message_thread_id": KPRO_REPORT_CAPTURE_MESSAGE_THREAD_ID}
        if KPRO_REPORT_CAPTURE_MESSAGE_THREAD_ID > 0
        else {}
    )
    sent = False
    for chat_id in KPRO_REPORT_CAPTURE_TARGET_CHAT_IDS:
        try:
            for index, (title, image_path) in enumerate(image_paths, start=1):
                caption = f"{base_caption}\n{index}/{len(image_paths)} - {title}"
                with image_path.open("rb") as photo:
                    await bot_instance.send_photo(chat_id=chat_id, photo=photo, caption=caption, **thread_kwargs)
            for chunk in split_telegram_text(text_message):
                await bot_instance.send_message(chat_id=chat_id, text=chunk, **thread_kwargs)
            sent = True
        except Exception as exc:
            logger.warning("Gagal mengirim KPRO report capture ke %s", chat_id, exc_info=exc)

    if sent:
        save_kpro_report_capture_state(
            {
                "fingerprint": fingerprint,
                "sent_at": datetime.now(LOCAL_TIMEZONE).isoformat(),
                "source": source,
                "image_paths": [str(image_path) for _, image_path in image_paths],
            }
        )
        await log_bot_usage(
            None,
            "KPRO_REPORT_CAPTURE",
            status="SUCCESS",
            detail=f"{source}: {len(image_paths)} images",
            extra_payload={
                "chat_id": ",".join(KPRO_REPORT_CAPTURE_TARGET_CHAT_IDS),
                "chat_type": "group",
                "message_thread_id": str(KPRO_REPORT_CAPTURE_MESSAGE_THREAD_ID or ""),
            },
            bot=bot_instance,
        )
    return sent


async def kpro_report_capture_watch_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        await send_kpro_report_capture_to_targets(context.bot, source="watch")
    except Exception as exc:
        logger.warning("Watch KPRO report capture gagal", exc_info=exc)


async def scheduled_kpro_report_capture_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Single authoritative Telegram capture, every configured two-hour slot."""
    try:
        await send_kpro_report_capture_to_targets(
            context.bot,
            force_send=True,
            source="scheduled_2_hourly",
        )
    except Exception as exc:
        logger.warning("Schedule KPRO report capture gagal", exc_info=exc)


async def test_kpro_report_capture(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return
    await log_bot_usage(update, "/testkproreport", bot=context.bot)
    try:
        sent = await send_kpro_report_capture_to_targets(context.bot, force_send=True, source="/testkproreport")
        if sent:
            await update.message.reply_text("✅ Test report KPRO berhasil dikirim ke grup target.")
        else:
            await update.message.reply_text("⚠️ Report KPRO tidak terkirim. Cek konfigurasi target dan log.")
    except Exception as exc:
        logger.exception("Gagal test KPRO report capture", exc_info=exc)
        await update.message.reply_text(f"❌ Test report KPRO gagal.\n{str(exc)[:700]}")


def parse_wfm_command_args(args: list[str]) -> tuple[str, str, str]:
    date_start = normalize_text(args[0]) if len(args) >= 1 else ""
    date_end = normalize_text(args[1]) if len(args) >= 2 else ""
    region_site = normalize_text(" ".join(args[2:])) if len(args) >= 3 else ""
    return date_start, date_end, region_site


async def run_wfm_download(
    date_start: str = "",
    date_end: str = "",
    region_site: str = "",
    headless: bool = True,
    fail_if_login_required: bool = True,
) -> tuple[Path, str]:
    script_path = Path(__file__).resolve().parent / "wfm_downloader.py"
    if not script_path.exists():
        raise FileNotFoundError(f"File downloader WFM tidak ditemukan: {script_path}")

    batch_dir = get_wfm_download_dir() / datetime.now(LOCAL_TIMEZONE).strftime("%Y%m%d_%H%M%S_%f")
    batch_dir.mkdir(parents=True, exist_ok=False)

    command = [
        sys.executable,
        str(script_path),
        "--download-dir",
        str(batch_dir),
        "--browser",
        WFM_BROWSER,
    ]
    if headless:
        command.append("--headless")
    if fail_if_login_required:
        command.append("--fail-if-login-required")
    if date_start:
        command.extend(["--date-start", date_start])
    if date_end:
        command.extend(["--date-end", date_end])
    if region_site:
        command.extend(["--region-site", region_site])

    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=str(script_path.parent),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            process.communicate(),
            timeout=WFM_SYNC_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError as exc:
        process.kill()
        await process.communicate()
        raise RuntimeError(
            f"Proses download WFM melewati batas {WFM_SYNC_TIMEOUT_SECONDS} detik dan dihentikan."
        ) from exc
    stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
    stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()
    combined_output = "\n".join(part for part in [stdout_text, stderr_text] if part).strip()

    if process.returncode != 0:
        if not combined_output:
            raise RuntimeError(
                f"Proses download WFM berhenti dengan exit code {process.returncode}. "
                "Kemungkinan Chromium dihentikan oleh batas resource hosting."
            )
        raise RuntimeError(combined_output)

    downloaded_files = sorted(
        [path for path in batch_dir.glob("*.xlsx") if path.is_file()],
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    if not downloaded_files:
        raise RuntimeError(
            "Proses WFM selesai tetapi file hasil download tidak ditemukan di folder output."
        )

    return downloaded_files[0], combined_output


async def run_wfm_session_keepalive() -> str:
    script_path = Path(__file__).resolve().parent / "wfm_downloader.py"
    command = [
        sys.executable,
        str(script_path),
        "--browser",
        WFM_BROWSER,
        "--session-only",
        "--fail-if-login-required",
    ]
    if WFM_HEADLESS:
        command.append("--headless")
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=str(script_path.parent),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            process.communicate(), timeout=WFM_SYNC_TIMEOUT_SECONDS
        )
    except asyncio.TimeoutError as exc:
        if process.returncode is None:
            process.kill()
        await process.communicate()
        raise RuntimeError("Pemeriksaan sesi BIMA melewati batas waktu.") from exc
    output = "\n".join(
        part
        for part in (
            stdout_bytes.decode("utf-8", errors="replace").strip(),
            stderr_bytes.decode("utf-8", errors="replace").strip(),
        )
        if part
    )
    if process.returncode != 0:
        raise RuntimeError(output or "Keepalive session WFM gagal tanpa detail.")
    return output


async def run_wfm_download_exclusive(**kwargs: Any) -> tuple[Path, str]:
    from bima_accounts import require_export_available
    from bima_update_pause import download_paused

    wait_seconds = float(kwargs.pop("browser_wait_seconds", 0))
    if wait_seconds <= 0 and BROWSER_AUTOMATION_LOCK.locked():
        raise RuntimeError(
            "Otomasi browser lain masih berjalan. Tunggu proses sebelumnya selesai lalu coba lagi."
        )
    if wait_seconds > 0 and BROWSER_AUTOMATION_LOCK.locked():
        logger.info("BIMA menunggu giliran browser, maksimal %.0f detik", wait_seconds)
    try:
        await asyncio.wait_for(BROWSER_AUTOMATION_LOCK.acquire(), timeout=wait_seconds or 1)
    except asyncio.TimeoutError as exc:
        raise RuntimeError("BIMA gagal mendapat giliran browser dalam batas waktu") from exc
    try:
        if download_paused():
            raise RuntimeError("Unduhan BIMA dijeda. Aktifkan dengan /bimadownload on.")
        if BIMA_LOGIN_SESSIONS:
            raise RuntimeError("Login BIMA interaktif sedang berjalan. Selesaikan login lalu coba lagi.")
        require_export_available()
        from bima_auto_login import run_with_recovery
        logger.info("Unduhan BIMA dimulai dengan profil tersimpan")
        result = await run_with_recovery(lambda: run_wfm_download(**kwargs), globals())
        logger.info("Unduhan BIMA menghasilkan file; validasi data mengikuti jalur pemanggil")
        return result
    finally:
        BROWSER_AUTOMATION_LOCK.release()


async def run_wfm_session_keepalive_exclusive() -> str:
    if BROWSER_AUTOMATION_LOCK.locked():
        return "Keepalive dilewati karena otomasi browser lain sedang berjalan."
    async with BROWSER_AUTOMATION_LOCK:
        from bima_auto_login import run_with_recovery
        return await run_with_recovery(run_wfm_session_keepalive, globals())


def get_active_bima_session_for_update(update: Update) -> tuple[str | None, BimaLoginSession | None]:
    session_key = get_tactical_session_key(update)
    session = BIMA_LOGIN_SESSIONS.get(session_key)
    if session is not None:
        return session_key, session
    if len(BIMA_LOGIN_SESSIONS) == 1:
        fallback_key, fallback_session = next(iter(BIMA_LOGIN_SESSIONS.items()))
        return fallback_key, fallback_session
    return None, None


async def send_wfm_document(
    bot_instance: Any,
    chat_id: str,
    file_path: Path,
    caption: str,
) -> None:
    with file_path.open("rb") as document_file:
        await bot_instance.send_document(
            chat_id=chat_id,
            document=document_file,
            filename=file_path.name,
            caption=caption,
            connect_timeout=30,
            read_timeout=180,
            write_timeout=300,
            pool_timeout=60,
        )


def build_wfm_download_caption(
    source_label: str,
    date_start: str = "",
    date_end: str = "",
    region_site: str = "",
) -> str:
    parts = [
        "📥 DOWNLOAD WFM BERHASIL",
        f"Sumber: {source_label}",
    ]
    if date_start or date_end:
        parts.append(f"Rentang tanggal: {date_start or '-'} s/d {date_end or '-'}")
    if region_site:
        parts.append(f"Region/Site: {region_site}")
    parts.append(f"Waktu proses: {datetime.now(LOCAL_TIMEZONE).strftime('%d/%m/%Y %H:%M:%S WIB')}")
    return "\n".join(parts)


async def append_wfm_gsheet_status_to_caption(
    file_path: Path,
    caption: str,
    *,
    date_start: str = "",
    date_end: str = "",
    region_site: str = "",
) -> tuple[str, str | None]:
    sync_result, sync_error = await sync_wfm_download_to_gsheet_async(
        file_path,
        date_start=date_start,
        date_end=date_end,
        region_site=region_site,
    )
    sync_line = build_wfm_gsheet_caption_line(sync_result, sync_error)
    if sync_line:
        caption = f"{caption}\n{sync_line}"
    db_result = sync_result.get("db_result") if isinstance(sync_result, dict) else None
    if isinstance(db_result, dict) and db_result.get("error"):
        db_error = f"PostgreSQL ArenHost: {str(db_result['error'])[:500]}"
        sync_error = f"{sync_error}; {db_error}" if sync_error else db_error
    return caption, sync_error


def build_log_row_from_headers(headers: list[str], payload: dict[str, str]) -> list[str]:
    row: list[str] = []
    for header in headers:
        normalized = header.strip().lower()
        if header_matches(normalized, "timestamp", "waktu", "datetime", "tanggal"):
            row.append(payload["timestamp"])
        elif header_matches(normalized, "command", "perintah", "menu"):
            row.append(payload["command"])
        elif header_matches(normalized, "message", "pesan", "text", "query"):
            row.append(payload["message"])
        elif header_matches(normalized, "status"):
            row.append(payload["status"])
        elif header_matches(normalized, "detail", "keterangan", "catatan"):
            row.append(payload["detail"])
        elif header_matches(normalized, "user id", "telegram id", "id user"):
            row.append(payload["user_id"])
        elif header_matches(normalized, "username", "telegram user", "user"):
            row.append(payload["username"])
        elif header_matches(normalized, "full name", "nama", "nama user"):
            row.append(payload["full_name"])
        elif header_matches(normalized, "chat id", "id chat"):
            row.append(payload["chat_id"])
        elif header_matches(normalized, "chat type", "tipe chat"):
            row.append(payload["chat_type"])
        elif header_matches(normalized, "chat title", "judul chat", "nama grup"):
            row.append(payload["chat_title"])
        elif header_matches(normalized, "thread id", "forum id", "topic id", "message thread id"):
            row.append(payload["thread_id"])
        else:
            row.append("")
    return row


def ensure_log_sheet_headers() -> list[str]:
    global LOG_HEADERS_CACHE, LOG_HEADERS_LAST_CHECK_AT

    now = time.monotonic()
    if LOG_HEADERS_CACHE and now - LOG_HEADERS_LAST_CHECK_AT < LOG_HEADER_CHECK_TTL_SECONDS:
        return list(LOG_HEADERS_CACHE)

    try:
        headers = log_sheet_call("row_values", 1)
    except Exception as exc:
        logger.warning(
            "Header LOG sheet belum bisa dicek. Pakai header default dan lewati log Google sementara.",
            exc_info=exc,
        )
        LOG_HEADERS_CACHE = list(LOG_HEADERS)
        LOG_HEADERS_LAST_CHECK_AT = now
        return list(LOG_HEADERS_CACHE)

    normalized_headers = [normalize_text(header).upper() for header in headers]
    if normalized_headers == LOG_HEADERS:
        format_log_sheet_headers()
        LOG_HEADERS_CACHE = list(headers)
        LOG_HEADERS_LAST_CHECK_AT = now
        return headers

    last_column_letter = get_last_column_letter(len(LOG_HEADERS))
    try:
        first_rows = log_sheet_call("get", f"A1:{last_column_letter}3")
    except Exception as exc:
        logger.warning(
            "Header LOG sheet belum bisa diverifikasi. Pakai header default dan lewati log Google sementara.",
            exc_info=exc,
        )
        LOG_HEADERS_CACHE = list(LOG_HEADERS)
        LOG_HEADERS_LAST_CHECK_AT = now
        return list(LOG_HEADERS_CACHE)
    has_existing_data = any(
        str(cell).strip()
        for row in first_rows
        for cell in row
    )

    if not has_existing_data:
        log_sheet_call("batch_update", [{"range": f"A1:{last_column_letter}1", "values": [LOG_HEADERS]}])
    elif normalized_headers != LOG_HEADERS:
        log_sheet_call("insert_row", LOG_HEADERS, index=1, value_input_option="USER_ENTERED")

    format_log_sheet_headers()
    LOG_HEADERS_CACHE = list(LOG_HEADERS)
    LOG_HEADERS_LAST_CHECK_AT = now
    return list(LOG_HEADERS_CACHE)


def format_log_sheet_headers() -> None:
    try:
        requests = [
            {
                "repeatCell": {
                    "range": {
                        "sheetId": log_sheet.id,
                        "startRowIndex": 0,
                        "endRowIndex": 1,
                        "startColumnIndex": 0,
                        "endColumnIndex": len(LOG_HEADERS),
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {
                                "red": 0.22,
                                "green": 0.29,
                                "blue": 0.42,
                            },
                            "horizontalAlignment": "CENTER",
                            "textFormat": {
                                "bold": True,
                                "foregroundColor": {
                                    "red": 1.0,
                                    "green": 1.0,
                                    "blue": 1.0,
                                },
                            },
                        }
                    },
                    "fields": (
                        "userEnteredFormat.backgroundColor,"
                        "userEnteredFormat.horizontalAlignment,"
                        "userEnteredFormat.textFormat.bold,"
                        "userEnteredFormat.textFormat.foregroundColor"
                    ),
                }
            },
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": log_sheet.id,
                        "gridProperties": {
                            "frozenRowCount": 1,
                        },
                    },
                    "fields": "gridProperties.frozenRowCount",
                }
            },
            {
                "autoResizeDimensions": {
                    "dimensions": {
                        "sheetId": log_sheet.id,
                        "dimension": "COLUMNS",
                        "startIndex": 0,
                        "endIndex": len(LOG_HEADERS),
                    }
                }
            },
            {
                "setBasicFilter": {
                    "filter": {
                        "range": {
                            "sheetId": log_sheet.id,
                            "startRowIndex": 0,
                            "startColumnIndex": 0,
                            "endColumnIndex": len(LOG_HEADERS),
                        }
                    }
                }
            },
            {
                "addConditionalFormatRule": {
                    "rule": {
                        "ranges": [
                            {
                                "sheetId": log_sheet.id,
                                "startRowIndex": 1,
                                "startColumnIndex": 3,
                                "endColumnIndex": 4,
                            }
                        ],
                        "booleanRule": {
                            "condition": {
                                "type": "TEXT_CONTAINS",
                                "values": [{"userEnteredValue": "SUCCESS"}],
                            },
                            "format": {
                                "backgroundColor": {"red": 0.85, "green": 0.96, "blue": 0.85},
                                "textFormat": {"bold": True},
                            },
                        },
                    },
                    "index": 0,
                }
            },
            {
                "addConditionalFormatRule": {
                    "rule": {
                        "ranges": [
                            {
                                "sheetId": log_sheet.id,
                                "startRowIndex": 1,
                                "startColumnIndex": 3,
                                "endColumnIndex": 4,
                            }
                        ],
                        "booleanRule": {
                            "condition": {
                                "type": "TEXT_CONTAINS",
                                "values": [{"userEnteredValue": "ERROR"}],
                            },
                            "format": {
                                "backgroundColor": {"red": 0.98, "green": 0.85, "blue": 0.85},
                                "textFormat": {"bold": True},
                            },
                        },
                    },
                    "index": 0,
                }
            },
            {
                "addConditionalFormatRule": {
                    "rule": {
                        "ranges": [
                            {
                                "sheetId": log_sheet.id,
                                "startRowIndex": 1,
                                "startColumnIndex": 3,
                                "endColumnIndex": 4,
                            }
                        ],
                        "booleanRule": {
                            "condition": {
                                "type": "TEXT_CONTAINS",
                                "values": [{"userEnteredValue": "HIT"}],
                            },
                            "format": {
                                "backgroundColor": {"red": 0.86, "green": 0.92, "blue": 0.98},
                            },
                        },
                    },
                    "index": 0,
                }
            },
        ]
        log_sheet.spreadsheet.batch_update({"requests": requests})
    except Exception as exc:
        logger.warning("Gagal memformat header sheet LOG", exc_info=exc)


def build_sbb_row_from_headers(headers: list[str], payload: dict[str, str]) -> list[str]:
    row: list[str] = []
    for header in headers:
        normalized = header.strip().lower()
        if header_matches(normalized, "request id", "id request", "id"):
            row.append(payload.get("request_id", ""))
        elif header_matches(normalized, "timestamp", "waktu", "datetime"):
            row.append(payload.get("timestamp", ""))
        elif header_matches(normalized, "tanggal", "date"):
            row.append(payload.get("tanggal", ""))
        elif header_matches(normalized, "nama teknisi", "nama"):
            row.append(payload.get("nama_teknisi", ""))
        elif header_matches(normalized, "jumlah teknisi", "jumlah"):
            row.append(payload.get("jumlah_teknisi", ""))
        elif header_matches(normalized, "nik"):
            row.append(payload.get("nik", ""))
        elif header_matches(normalized, "keperluan", "purpose"):
            row.append(payload.get("keperluan", ""))
        elif header_matches(normalized, "detail keperluan", "detail purpose", "keperluan detail"):
            row.append(payload.get("detail_keperluan", ""))
        elif header_matches(normalized, "nominal", "amount"):
            row.append(payload.get("nominal", ""))
        elif header_matches(normalized, "detail nominal", "nominal detail", "rincian nominal"):
            row.append(payload.get("detail_nominal", ""))
        elif header_matches(normalized, "tujuan", "destination"):
            row.append(payload.get("tujuan", ""))
        elif header_matches(normalized, "plat", "plate", "nopol", "plat nomor"):
            row.append(payload.get("plat", ""))
        elif header_matches(normalized, "plat evident", "evident plat", "bukti plat", "plat photo"):
            row.append(payload.get("plat_evident", ""))
        elif header_matches(normalized, "plat evident analysis", "analisa plat", "analysis plat"):
            row.append(payload.get("plat_evident_analysis", ""))
        elif header_matches(normalized, "jenis", "jenis kendaraan"):
            row.append(payload.get("jenis", ""))
        elif header_matches(normalized, "odo sebelum", "odo", "odometer"):
            row.append(payload.get("odo_sebelum", ""))
        elif header_matches(normalized, "odo sebelum evident", "evident odo sebelum", "bukti odo sebelum"):
            row.append(payload.get("odo_sebelum_evident", ""))
        elif header_matches(normalized, "odo sebelum analysis", "analisa odo sebelum", "analysis odo sebelum"):
            row.append(payload.get("odo_sebelum_analysis", ""))
        elif header_matches(normalized, "metode", "bank", "metode transfer"):
            row.append(payload.get("metode", ""))
        elif header_matches(normalized, "no rek", "rekening", "nomor rekening"):
            row.append(payload.get("no_rek", ""))
        elif header_matches(normalized, "requester username", "username requester"):
            row.append(payload.get("requester_username", ""))
        elif header_matches(normalized, "requester chat id", "chat id requester"):
            row.append(payload.get("requester_chat_id", ""))
        elif header_matches(normalized, "requester full name", "full name requester", "requester"):
            row.append(payload.get("requester_full_name", ""))
        elif header_matches(normalized, "sto"):
            row.append(payload.get("sto", ""))
        elif header_matches(normalized, "service area", "sub area", "area"):
            row.append(payload.get("service_area", ""))
        elif header_matches(normalized, "job id real", "real job", "real_job"):
            row.append(payload.get("job_id_real", ""))
        elif header_matches(normalized, "status"):
            row.append(payload.get("status", ""))
        elif header_matches(normalized, "nominal approved", "approved nominal", "nominal acc"):
            row.append(payload.get("nominal_approved", ""))
        elif header_matches(normalized, "approved by"):
            row.append(payload.get("approved_by", ""))
        elif header_matches(normalized, "approved at"):
            row.append(payload.get("approved_at", ""))
        elif header_matches(normalized, "bukti tf", "evident tf", "bukti transfer"):
            row.append(payload.get("bukti_tf", ""))
        elif header_matches(normalized, "odo sesudah", "odo after"):
            row.append(payload.get("odo_sesudah", ""))
        elif header_matches(normalized, "odo sesudah evident", "evident odo sesudah", "bukti odo sesudah"):
            row.append(payload.get("odo_sesudah_evident", ""))
        elif header_matches(normalized, "odo sesudah analysis", "analisa odo sesudah", "analysis odo sesudah"):
            row.append(payload.get("odo_sesudah_analysis", ""))
        elif header_matches(normalized, "nota", "evident nota", "bukti nota"):
            row.append(payload.get("nota", ""))
        elif header_matches(normalized, "completed at", "selesai at", "closed at"):
            row.append(payload.get("completed_at", ""))
        elif header_matches(normalized, "catatan owner", "owner note", "owner notes"):
            row.append(payload.get("catatan_owner", ""))
        else:
            row.append("")
    return row


def ensure_sbb_sheet_headers() -> list[str]:
    headers = sbb_sheet_call("row_values", 1)
    normalized_headers = [normalize_text(header).upper() for header in headers]
    if normalized_headers == SBB_HEADERS:
        format_sbb_sheet_headers()
        return headers

    last_column_letter = get_last_column_letter(len(SBB_HEADERS))
    first_rows = sbb_sheet_call("get", f"A1:{last_column_letter}3")
    has_existing_data = any(str(cell).strip() for row in first_rows for cell in row)

    if not has_existing_data:
        sbb_sheet_call(
            "batch_update",
            [{"range": f"A1:{last_column_letter}1", "values": [SBB_HEADERS]}],
        )
    elif normalized_headers != SBB_HEADERS:
        sbb_sheet_call("insert_row", SBB_HEADERS, index=1, value_input_option="USER_ENTERED")

    format_sbb_sheet_headers()
    return SBB_HEADERS


def format_sbb_sheet_headers() -> None:
    try:
        requests = [
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sbb_sheet.id,
                        "startRowIndex": 0,
                        "endRowIndex": 1,
                        "startColumnIndex": 0,
                        "endColumnIndex": len(SBB_HEADERS),
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {"red": 0.17, "green": 0.42, "blue": 0.66},
                            "horizontalAlignment": "CENTER",
                            "textFormat": {
                                "bold": True,
                                "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                            },
                        }
                    },
                    "fields": (
                        "userEnteredFormat.backgroundColor,"
                        "userEnteredFormat.horizontalAlignment,"
                        "userEnteredFormat.textFormat.bold,"
                        "userEnteredFormat.textFormat.foregroundColor"
                    ),
                }
            },
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sbb_sheet.id,
                        "gridProperties": {"frozenRowCount": 1},
                    },
                    "fields": "gridProperties.frozenRowCount",
                }
            },
            {
                "autoResizeDimensions": {
                    "dimensions": {
                        "sheetId": sbb_sheet.id,
                        "dimension": "COLUMNS",
                        "startIndex": 0,
                        "endIndex": len(SBB_HEADERS),
                    }
                }
            },
            {
                "setBasicFilter": {
                    "filter": {
                        "range": {
                            "sheetId": sbb_sheet.id,
                            "startRowIndex": 0,
                            "startColumnIndex": 0,
                            "endColumnIndex": len(SBB_HEADERS),
                        }
                    }
                }
            },
        ]
        sbb_sheet.spreadsheet.batch_update({"requests": requests})
    except Exception as exc:
        logger.warning("Gagal memformat header sheet SBB", exc_info=exc)


def ensure_surat_tugas_sheet_headers() -> list[str]:
    headers = surat_tugas_sheet_call("row_values", 1)
    normalized_headers = [normalize_text(header).upper() for header in headers]
    if normalized_headers == SURAT_TUGAS_HEADERS:
        format_surat_tugas_sheet_headers()
        return headers

    last_column_letter = get_last_column_letter(len(SURAT_TUGAS_HEADERS))
    first_rows = surat_tugas_sheet_call("get", f"A1:{last_column_letter}3")
    has_existing_data = any(str(cell).strip() for row in first_rows for cell in row)

    if not has_existing_data:
        surat_tugas_sheet_call(
            "batch_update",
            [{"range": f"A1:{last_column_letter}1", "values": [SURAT_TUGAS_HEADERS]}],
        )
    elif normalized_headers != SURAT_TUGAS_HEADERS:
        surat_tugas_sheet_call("insert_row", SURAT_TUGAS_HEADERS, index=1, value_input_option="USER_ENTERED")

    format_surat_tugas_sheet_headers()
    return SURAT_TUGAS_HEADERS


def format_surat_tugas_sheet_headers() -> None:
    try:
        requests = [
            {
                "repeatCell": {
                    "range": {
                        "sheetId": surat_tugas_sheet.id,
                        "startRowIndex": 0,
                        "endRowIndex": 1,
                        "startColumnIndex": 0,
                        "endColumnIndex": len(SURAT_TUGAS_HEADERS),
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {"red": 0.18, "green": 0.48, "blue": 0.31},
                            "horizontalAlignment": "CENTER",
                            "textFormat": {
                                "bold": True,
                                "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                            },
                        }
                    },
                    "fields": (
                        "userEnteredFormat.backgroundColor,"
                        "userEnteredFormat.horizontalAlignment,"
                        "userEnteredFormat.textFormat.bold,"
                        "userEnteredFormat.textFormat.foregroundColor"
                    ),
                }
            },
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": surat_tugas_sheet.id,
                        "gridProperties": {"frozenRowCount": 1},
                    },
                    "fields": "gridProperties.frozenRowCount",
                }
            },
            {
                "autoResizeDimensions": {
                    "dimensions": {
                        "sheetId": surat_tugas_sheet.id,
                        "dimension": "COLUMNS",
                        "startIndex": 0,
                        "endIndex": len(SURAT_TUGAS_HEADERS),
                    }
                }
            },
            {
                "setBasicFilter": {
                    "filter": {
                        "range": {
                            "sheetId": surat_tugas_sheet.id,
                            "startRowIndex": 0,
                            "startColumnIndex": 0,
                            "endColumnIndex": len(SURAT_TUGAS_HEADERS),
                        }
                    }
                }
            },
        ]
        surat_tugas_sheet.spreadsheet.batch_update({"requests": requests})
    except Exception as exc:
        logger.warning("Gagal memformat header sheet SURAT TUGAS", exc_info=exc)


def get_next_surat_tugas_request_id() -> str:
    today_code = datetime.now(LOCAL_TIMEZONE).strftime("%d%m%y")
    prefix = f"{SURAT_TUGAS_REQUEST_PREFIX}-{today_code}-"
    if db_read_available():
        try:
            current_count = postgres_store.count_surat_tugas_requests_with_prefix(prefix)
            return f"{prefix}{current_count + 1:03d}"
        except Exception as exc:
            mark_db_read_error(exc, "Nomor surat tugas PostgreSQL ArenHost")
            logger.warning("Gagal hitung nomor surat tugas dari PostgreSQL ArenHost, fallback Sheets", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return f"{prefix}001"

    headers = ensure_surat_tugas_sheet_headers()
    request_id_column = find_form_column_index(headers, "request id", "id request", "id")
    if request_id_column is None:
        return f"{prefix}001"

    existing_ids = surat_tugas_sheet_call("col_values", request_id_column)[1:]
    current_count = sum(1 for value in existing_ids if str(value).strip().startswith(prefix))
    return f"{prefix}{current_count + 1:03d}"


def initialize_surat_tugas_request_data(
    context: ContextTypes.DEFAULT_TYPE,
    *,
    requester_chat_id: str,
    requester_username: str,
    requester_full_name: str,
) -> None:
    context.user_data["surat_tugas_data"] = {
        "requester_chat_id": requester_chat_id,
        "requester_username": requester_username.lstrip("@"),
        "requester_full_name": requester_full_name,
        "selected_names": [],
        "cc": "-",
    }


def build_surat_tugas_teknisi_lines(selected_names: list[str]) -> str:
    lines: list[str] = []
    for index, nama in enumerate(selected_names, start=1):
        profile = get_teknisi_profile(nama)
        nik = normalize_text(profile.get("nik", "")) or "-"
        lines.extend(
            [
                f"Nama {index} : {nama}",
                f"NIK {index} : {nik}",
                "",
            ]
        )
    return "\n".join(lines).rstrip()


def build_surat_tugas_message(data: dict[str, Any]) -> str:
    selected_names = [normalize_text(name) for name in data.get("selected_names", []) if normalize_text(name)]
    teknisi_block = build_surat_tugas_teknisi_lines(selected_names)
    cc_value = normalize_text(str(data.get("cc", ""))) or "-"
    return "\n".join(
        [
            f"Perihal Pekerjaan : {normalize_text(str(data.get('perihal_pekerjaan', '')))}",
            f"Di lokasi         : {normalize_text(str(data.get('di_lokasi', '')))}",
            "",
            teknisi_block,
            "",
            f"Kota Asal                : {normalize_text(str(data.get('kota_asal', '')))}",
            f"Kota Tujuan           : {normalize_text(str(data.get('kota_tujuan', '')))}",
            (
                "dari Tanggal Brp sampe Tgl brp : "
                f"{normalize_text(str(data.get('tanggal_mulai', '')))} sampai tgl {normalize_text(str(data.get('tanggal_selesai', '')))}"
            ),
            f"RIFO /TA                 : {normalize_text(str(data.get('rifo_ta', '')))}",
            f"Nginap di hotel / tidak/Basecame : {normalize_text(str(data.get('penginapan', '')) or '-')}",
            f"Transportasi (mobil dinas , Travel ,bis,pesawat) : {normalize_text(str(data.get('transportasi', '')))}",
            "",
            f"cc {cc_value}",
            "==========================================",
        ]
    ).strip()


def build_surat_tugas_payload(data: dict[str, Any], request_id: str, formatted_message: str) -> dict[str, str]:
    selected_names = [normalize_text(name) for name in data.get("selected_names", []) if normalize_text(name)]
    nik_list = []
    for name in selected_names:
        nik = normalize_text(get_teknisi_profile(name).get("nik", ""))
        if nik:
            nik_list.append(nik)

    timestamp = datetime.now(LOCAL_TIMEZONE)
    payload = {
        "REQUEST ID": request_id,
        "TIMESTAMP": timestamp.strftime("%d/%m/%Y %H:%M:%S"),
        "TANGGAL INPUT": timestamp.strftime("%d/%m/%Y"),
        "NAMA TEKNISI": " | ".join(selected_names),
        "NIK": " | ".join(nik_list),
        "JUMLAH TEKNISI": str(len(selected_names)),
        "PERIHAL PEKERJAAN": normalize_text(str(data.get("perihal_pekerjaan", ""))),
        "DI LOKASI": normalize_text(str(data.get("di_lokasi", ""))),
        "KOTA ASAL": normalize_text(str(data.get("kota_asal", ""))),
        "KOTA TUJUAN": normalize_text(str(data.get("kota_tujuan", ""))),
        "TANGGAL MULAI": normalize_text(str(data.get("tanggal_mulai", ""))),
        "TANGGAL SELESAI": normalize_text(str(data.get("tanggal_selesai", ""))),
        "RIFO /TA": normalize_text(str(data.get("rifo_ta", ""))),
        "PENGINAPAN": normalize_text(str(data.get("penginapan", ""))),
        "TRANSPORTASI": normalize_text(str(data.get("transportasi", ""))),
        "CC": normalize_text(str(data.get("cc", ""))),
        "REQUESTER USERNAME": normalize_text(str(data.get("requester_username", ""))).lstrip("@"),
        "REQUESTER CHAT ID": normalize_text(str(data.get("requester_chat_id", ""))),
        "REQUESTER FULL NAME": normalize_text(str(data.get("requester_full_name", ""))),
        "FORMAT HASIL": formatted_message,
    }
    return payload


def build_surat_tugas_row(data: dict[str, Any], request_id: str, formatted_message: str) -> list[str]:
    payload = build_surat_tugas_payload(data, request_id, formatted_message)
    return [payload.get(header, "") for header in SURAT_TUGAS_HEADERS]


def get_surat_tugas_headers_and_rows_from_sheet() -> tuple[list[str], list[list[str]]]:
    headers = ensure_surat_tugas_sheet_headers()
    all_rows = surat_tugas_sheet_call("get_all_values")
    return headers, all_rows


def get_surat_tugas_headers_and_rows() -> tuple[list[str], list[list[str]]]:
    if db_read_available():
        try:
            db_rows = postgres_store.fetch_surat_tugas_requests(limit=2000)
            rows = [SURAT_TUGAS_HEADERS]
            rows.extend(
                [build_surat_tugas_payload_from_db_row(row).get(header, "") for header in SURAT_TUGAS_HEADERS]
                for row in db_rows
            )
            return SURAT_TUGAS_HEADERS, rows
        except Exception as exc:
            mark_db_read_error(exc, "Surat tugas PostgreSQL ArenHost")
            logger.warning("Gagal membaca surat tugas dari PostgreSQL ArenHost, fallback Sheets", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return SURAT_TUGAS_HEADERS, [SURAT_TUGAS_HEADERS]

    return get_surat_tugas_headers_and_rows_from_sheet()


def ensure_jadwal_kehadiran_sheet_headers() -> list[str]:
    headers = jadwal_kehadiran_sheet_call("row_values", 1)
    normalized_headers = [normalize_text(header).upper() for header in headers]
    if normalized_headers == JADWAL_KEHADIRAN_HEADERS:
        format_jadwal_kehadiran_sheet_headers()
        return headers

    last_column_letter = get_last_column_letter(len(JADWAL_KEHADIRAN_HEADERS))
    first_rows = jadwal_kehadiran_sheet_call("get", f"A1:{last_column_letter}3")
    has_existing_data = any(str(cell).strip() for row in first_rows for cell in row)

    if not has_existing_data:
        jadwal_kehadiran_sheet_call(
            "batch_update",
            [{"range": f"A1:{last_column_letter}1", "values": [JADWAL_KEHADIRAN_HEADERS]}],
        )
    elif normalized_headers != JADWAL_KEHADIRAN_HEADERS:
        jadwal_kehadiran_sheet_call("insert_row", JADWAL_KEHADIRAN_HEADERS, index=1, value_input_option="USER_ENTERED")

    format_jadwal_kehadiran_sheet_headers()
    return JADWAL_KEHADIRAN_HEADERS


def format_jadwal_kehadiran_sheet_headers() -> None:
    try:
        requests = [
            {
                "repeatCell": {
                    "range": {
                        "sheetId": jadwal_kehadiran_sheet.id,
                        "startRowIndex": 0,
                        "endRowIndex": 1,
                        "startColumnIndex": 0,
                        "endColumnIndex": len(JADWAL_KEHADIRAN_HEADERS),
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {"red": 0.21, "green": 0.32, "blue": 0.55},
                            "horizontalAlignment": "CENTER",
                            "textFormat": {
                                "bold": True,
                                "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                            },
                        }
                    },
                    "fields": (
                        "userEnteredFormat.backgroundColor,"
                        "userEnteredFormat.horizontalAlignment,"
                        "userEnteredFormat.textFormat.bold,"
                        "userEnteredFormat.textFormat.foregroundColor"
                    ),
                }
            },
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": jadwal_kehadiran_sheet.id,
                        "gridProperties": {"frozenRowCount": 1},
                    },
                    "fields": "gridProperties.frozenRowCount",
                }
            },
            {
                "autoResizeDimensions": {
                    "dimensions": {
                        "sheetId": jadwal_kehadiran_sheet.id,
                        "dimension": "COLUMNS",
                        "startIndex": 0,
                        "endIndex": len(JADWAL_KEHADIRAN_HEADERS),
                    }
                }
            },
            {
                "setBasicFilter": {
                    "filter": {
                        "range": {
                            "sheetId": jadwal_kehadiran_sheet.id,
                            "startRowIndex": 0,
                            "startColumnIndex": 0,
                            "endColumnIndex": len(JADWAL_KEHADIRAN_HEADERS),
                        }
                    }
                }
            },
        ]
        jadwal_kehadiran_sheet.spreadsheet.batch_update({"requests": requests})
    except Exception as exc:
        logger.warning("Gagal memformat header sheet JADWAL_KEHADIRAN", exc_info=exc)


def build_jadwal_kehadiran_payload_from_db_row(row: dict[str, Any]) -> dict[str, str]:
    raw_payload = row.get("raw_payload") if isinstance(row.get("raw_payload"), dict) else {}

    def pick(*keys: str) -> str:
        for key in keys:
            value = raw_payload.get(key)
            if value not in (None, ""):
                return normalize_text(str(value))
        return ""

    input_timestamp = row.get("input_timestamp")
    schedule_date = row.get("schedule_date")
    return {
        "TIMESTAMP INPUT": (
            input_timestamp.strftime("%d/%m/%Y %H:%M:%S")
            if hasattr(input_timestamp, "strftime")
            else pick("TIMESTAMP INPUT", "timestamp input", "timestamp")
        ),
        "BULAN": normalize_text(str(row.get("month_label") or pick("BULAN", "bulan"))),
        "TANGGAL": (
            schedule_date.strftime("%d/%m/%Y")
            if hasattr(schedule_date, "strftime")
            else pick("TANGGAL", "tanggal")
        ),
        "GROUP": normalize_text(str(row.get("group_name") or pick("GROUP", "group"))),
        "NAMA TEKNISI": normalize_text(str(row.get("full_name") or pick("NAMA TEKNISI", "nama teknisi"))),
        "NIK": normalize_text(str(row.get("nik") or pick("NIK", "nik"))),
        "STATUS": normalize_jadwal_status(str(row.get("status") or pick("STATUS", "status"))),
        "CATATAN": normalize_text(str(row.get("note") or pick("CATATAN", "catatan"))),
        "INPUT BY": normalize_text(str(row.get("input_by") or pick("INPUT BY", "input by"))),
        "INPUT CHAT ID": normalize_text(str(row.get("input_chat_id") or pick("INPUT CHAT ID", "input chat id"))),
    }


def get_jadwal_kehadiran_headers_and_rows_from_sheet() -> tuple[list[str], list[list[str]]]:
    headers = ensure_jadwal_kehadiran_sheet_headers()
    all_rows = jadwal_kehadiran_sheet_call("get_all_values")
    return headers, all_rows


def get_jadwal_kehadiran_headers_and_rows(target_month: datetime | None = None) -> tuple[list[str], list[list[str]]]:
    if db_read_available():
        try:
            month_target = target_month or get_target_absen_date()
            db_rows = postgres_store.fetch_jadwal_kehadiran_for_month(month_target.year, month_target.month)
            rows = [JADWAL_KEHADIRAN_HEADERS]
            rows.extend(
                [build_jadwal_kehadiran_payload_from_db_row(row).get(header, "") for header in JADWAL_KEHADIRAN_HEADERS]
                for row in db_rows
            )
            return JADWAL_KEHADIRAN_HEADERS, rows
        except Exception as exc:
            mark_db_read_error(exc, "Jadwal kehadiran PostgreSQL ArenHost")
            logger.warning("Gagal membaca jadwal kehadiran dari PostgreSQL ArenHost, fallback Sheets", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return JADWAL_KEHADIRAN_HEADERS, [JADWAL_KEHADIRAN_HEADERS]

    return get_jadwal_kehadiran_headers_and_rows_from_sheet()


def normalize_jadwal_status(value: str) -> str:
    normalized = normalize_text(value).upper()
    return JADWAL_STATUS_NORMALIZATION.get(normalized, normalized)


def build_surat_tugas_distribution_message(
    request_id: str,
    formatted_message: str,
    requester_label: str,
) -> str:
    requester = normalize_text(requester_label) or "Pengaju tidak terbaca"
    return (
        f"{report_title('📄 SURAT TUGAS BARU')}\n\n"
        f"🆔 Request ID: {request_id}\n"
        f"🙋 Pengaju: {requester}\n\n"
        f"{formatted_message}"
    )


async def send_surat_tugas_notifications(
    bot_instance: Any,
    request_id: str,
    formatted_message: str,
    requester_label: str,
) -> None:
    message_text = build_surat_tugas_distribution_message(request_id, formatted_message, requester_label)
    target_map: dict[str, str] = {}

    owner_chat_id = get_primary_owner_chat_id()
    if owner_chat_id:
        target_map[owner_chat_id] = "owner"

    for approver in get_ops_approver_contacts():
        chat_id = normalize_text(approver.get("chat_id", ""))
        if chat_id:
            target_map.setdefault(chat_id, approver.get("role", "approver"))

    for chat_id, label in target_map.items():
        try:
            await bot_instance.send_message(chat_id=chat_id, text=message_text)
        except Exception as exc:
            logger.warning("Gagal mengirim surat tugas ke %s (%s)", chat_id, label, exc_info=exc)


def format_rupiah(value: int | str) -> str:
    digits = int(re.sub(r"\D+", "", str(value)) or "0")
    return f"Rp {digits:,}".replace(",", ".")


def format_display_value(value: Any, fallback: str = "Belum diisi") -> str:
    cleaned = normalize_text(str(value)) if value is not None else ""
    return cleaned or fallback


def parse_positive_integer(value: str) -> int | None:
    digits = re.sub(r"\D+", "", value or "")
    if not digits:
        return None
    try:
        parsed = int(digits)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


SURAT_TUGAS_MONTHS = {
    "JANUARI": 1,
    "JAN": 1,
    "FEBRUARI": 2,
    "FEB": 2,
    "MARET": 3,
    "MAR": 3,
    "APRIL": 4,
    "APR": 4,
    "MEI": 5,
    "JUNI": 6,
    "JUN": 6,
    "JULI": 7,
    "JUL": 7,
    "AGUSTUS": 8,
    "AGT": 8,
    "AGS": 8,
    "AUG": 8,
    "SEPTEMBER": 9,
    "SEP": 9,
    "OKTOBER": 10,
    "OKT": 10,
    "OCT": 10,
    "NOVEMBER": 11,
    "NOV": 11,
    "DESEMBER": 12,
    "DES": 12,
    "DEC": 12,
}
SURAT_TUGAS_MONTH_NAMES = [
    "",
    "Januari",
    "Februari",
    "Maret",
    "April",
    "Mei",
    "Juni",
    "Juli",
    "Agustus",
    "September",
    "Oktober",
    "November",
    "Desember",
]
JADWAL_STATUS_NORMALIZATION = {
    "H": "HADIR",
    "HADIR": "HADIR",
    "PRESENT": "HADIR",
    "C": "CUTI",
    "CUTI": "CUTI",
    "I": "IZIN",
    "IZIN": "IZIN",
    "IJIN": "IZIN",
    "L": "LIBUR",
    "LIBUR": "LIBUR",
    "OFF": "LIBUR",
    "S": "SAKIT",
    "SAKIT": "SAKIT",
}


def parse_surat_tugas_date(value: str) -> datetime | None:
    cleaned = normalize_text(value).replace(".", "-").replace("/", "-")
    if not cleaned:
        return None

    for pattern in ("%d-%m-%Y", "%d-%m-%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, pattern)
        except ValueError:
            continue

    alpha_match = re.fullmatch(r"(\d{1,2})\s*[- ]\s*([A-Za-z]+)\s*[- ]\s*(\d{2,4})", cleaned)
    if alpha_match:
        day = int(alpha_match.group(1))
        month_token = alpha_match.group(2).upper()
        year = int(alpha_match.group(3))
        if year < 100:
            year += 2000
        month = SURAT_TUGAS_MONTHS.get(month_token)
        if month:
            try:
                return datetime(year, month, day)
            except ValueError:
                return None
    return None


def format_surat_tugas_date(value: datetime | None) -> str:
    if value is None:
        return ""
    return f"{value.day:02d} - {SURAT_TUGAS_MONTH_NAMES[value.month]} - {value.year}"


def parse_nominal_detail(value: str) -> dict[str, int]:
    result: dict[str, int] = {}
    for item in str(value or "").split("|"):
        cleaned = normalize_text(item)
        if "=" not in cleaned:
            continue
        key, raw_amount = cleaned.split("=", 1)
        amount = parse_positive_integer(raw_amount)
        if normalize_text(key) and amount is not None:
            result[normalize_text(key).upper()] = amount
    return result


def build_nominal_detail_text(amounts: dict[str, int], other_detail: str = "") -> str:
    parts: list[str] = []
    for key, amount in amounts.items():
        label = key
        if key == "LAINNYA" and other_detail:
            label = f"LAINNYA ({other_detail})"
        parts.append(f"{label}={amount}")
    return " | ".join(parts)


def build_nominal_detail_rupiah_text(amounts: dict[str, int], other_detail: str = "") -> str:
    parts: list[str] = []
    for key, amount in amounts.items():
        label = key
        if key == "LAINNYA" and other_detail:
            label = f"LAINNYA ({other_detail})"
        parts.append(f"{label}={format_rupiah(amount)}")
    return " | ".join(parts)


def get_total_nominal_from_amounts(amounts: dict[str, int]) -> int:
    return sum(int(value) for value in amounts.values())


def is_supported_ops_image(file_path: str) -> bool:
    suffix = Path(normalize_text(file_path)).suffix.lower()
    return suffix in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}


def prepare_ops_image_for_analysis(file_path: str) -> str:
    normalized_path = normalize_text(file_path)
    if not normalized_path or Image is None:
        return normalized_path

    path_obj = Path(normalized_path)
    if not path_obj.exists():
        return normalized_path

    suffix = path_obj.suffix.lower()
    if suffix not in {".gif", ".tif", ".tiff"}:
        return normalized_path

    target_path = path_obj.with_name(f"{path_obj.stem}.analysis.jpg")
    try:
        with Image.open(path_obj) as source:
            source.seek(0)
            frame = ImageOps.exif_transpose(source).convert("RGB") if ImageOps is not None else source.convert("RGB")
            frame.save(target_path, format="JPEG", quality=95, optimize=True)
        return str(target_path.resolve())
    except Exception as exc:
        logger.warning("Konversi eviden OPS untuk analisis gagal: %s", exc)
        return normalized_path


def analyze_ops_image_forensics(file_path: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "available": False,
        "suspicion": "UNKNOWN",
        "score_penalty": 0,
        "notes": [],
        "animated": False,
        "frame_count": 1,
    }
    normalized_path = normalize_text(file_path)
    if (
        not normalized_path
        or Image is None
        or ImageFilter is None
        or ImageStat is None
        or not Path(normalized_path).exists()
    ):
        return result

    try:
        with Image.open(normalized_path) as source:
            result["available"] = True
            frame_count = max(1, int(getattr(source, "n_frames", 1) or 1))
            result["frame_count"] = frame_count
            result["animated"] = frame_count > 1
            source.seek(0)
            image = ImageOps.exif_transpose(source).convert("RGB") if ImageOps is not None else source.convert("RGB")

        image.thumbnail((900, 900))
        grayscale = ImageOps.grayscale(image) if ImageOps is not None else image.convert("L")
        edge_map = grayscale.filter(ImageFilter.FIND_EDGES)
        width, height = grayscale.size
        if width < 80 or height < 80:
            result["suspicion"] = "MEDIUM"
            result["score_penalty"] = 10
            result["notes"] = ["resolusi gambar terlalu kecil untuk validasi visual yang kuat"]
            return result

        edge_values: list[tuple[int, int, float]] = []
        for grid_y in range(8):
            for grid_x in range(8):
                box = (
                    grid_x * width // 8,
                    grid_y * height // 8,
                    (grid_x + 1) * width // 8,
                    (grid_y + 1) * height // 8,
                )
                edge_mean = float(ImageStat.Stat(edge_map.crop(box)).mean[0])
                edge_values.append((grid_x, grid_y, edge_mean))

        central_values = [
            value
            for grid_x, grid_y, value in edge_values
            if 1 <= grid_x <= 6 and 1 <= grid_y <= 6
        ]
        outer_values = [
            value
            for grid_x, grid_y, value in edge_values
            if grid_x in {0, 7} or grid_y in {0, 7}
        ]
        global_edge = float(ImageStat.Stat(edge_map).mean[0])
        central_low_ratio = (
            sum(1 for value in central_values if value < 2.5) / len(central_values)
            if central_values
            else 0.0
        )
        outer_sharp_ratio = (
            sum(1 for value in outer_values if value > 5.0) / len(outer_values)
            if outer_values
            else 0.0
        )

        notes: list[str] = []
        suspicion = "LOW"
        penalty = 0
        if central_low_ratio >= 0.30 and outer_sharp_ratio >= 0.25 and global_edge >= 3.5:
            suspicion = "HIGH"
            penalty = 30
            notes.append("area utama tampak ditutup atau diburamkan secara tidak wajar")
        elif central_low_ratio >= 0.20 and global_edge >= 3.0:
            suspicion = "MEDIUM"
            penalty = 15
            notes.append("ketajaman gambar tidak konsisten; ada area buram yang perlu ditinjau")

        if Path(normalized_path).suffix.lower() == ".gif":
            suspicion = "HIGH" if suspicion == "HIGH" else "MEDIUM"
            penalty = max(penalty, 15)
            notes.append("format GIF merupakan hasil ekspor/konversi, bukan foto kamera asli")

        if result["animated"]:
            suspicion = "HIGH" if suspicion == "HIGH" else "MEDIUM"
            penalty = max(penalty, 15)
            notes.append(f"file GIF/animasi memiliki {frame_count} frame; bukan foto kamera asli tunggal")

        result["suspicion"] = suspicion
        result["score_penalty"] = penalty
        result["notes"] = notes
        result["central_low_detail_ratio"] = round(central_low_ratio, 3)
        result["global_edge"] = round(global_edge, 3)
        return result
    except Exception as exc:
        logger.warning("Analisis forensik lokal eviden OPS gagal: %s", exc)
        return result


def parse_ops_datetime(value: str) -> datetime | None:
    cleaned = normalize_text(value)
    if not cleaned:
        return None
    for pattern in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
        try:
            return datetime.strptime(cleaned, pattern)
        except ValueError:
            continue
    return None


def format_ops_datetime(value: datetime | None) -> str:
    if value is None:
        return ""
    return value.strftime("%d/%m/%Y %H:%M:%S")


def exif_fraction_to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        if hasattr(value, "numerator") and hasattr(value, "denominator"):
            denominator = float(value.denominator) or 0.0
            if denominator == 0:
                return None
            return float(value.numerator) / denominator
        return float(value)
    except Exception:
        return None


def convert_exif_dms_to_decimal(values: Any, ref: str) -> float | None:
    if not values or not isinstance(values, (list, tuple)) or len(values) != 3:
        return None
    degrees = exif_fraction_to_float(values[0])
    minutes = exif_fraction_to_float(values[1])
    seconds = exif_fraction_to_float(values[2])
    if None in {degrees, minutes, seconds}:
        return None
    decimal = degrees + (minutes / 60.0) + (seconds / 3600.0)
    if normalize_text(ref).upper() in {"S", "W"}:
        decimal *= -1
    return round(decimal, 6)


def extract_exif_gps_coordinates(gps_value: Any) -> tuple[float | None, float | None]:
    if not gps_value or not isinstance(gps_value, dict):
        return None, None

    gps_map: dict[str, Any] = {}
    for key, value in gps_value.items():
        label = ExifTags.GPSTAGS.get(key, str(key)) if ExifTags and hasattr(ExifTags, "GPSTAGS") else str(key)
        gps_map[str(label)] = value

    latitude = convert_exif_dms_to_decimal(gps_map.get("GPSLatitude"), str(gps_map.get("GPSLatitudeRef", "")))
    longitude = convert_exif_dms_to_decimal(gps_map.get("GPSLongitude"), str(gps_map.get("GPSLongitudeRef", "")))
    return latitude, longitude


def extract_ops_image_metadata(file_path: str) -> dict[str, Any]:
    default_result: dict[str, Any] = {
        "available": False,
        "is_image": False,
        "format": "",
        "width": "",
        "height": "",
        "capture_datetime": "",
        "capture_same_day": None,
        "software": "",
        "make": "",
        "model": "",
        "gps_present": False,
        "gps_latitude": "",
        "gps_longitude": "",
        "editor_detected": False,
        "ai_marker_detected": False,
        "warnings": [],
    }
    normalized_path = normalize_text(file_path)
    if not normalized_path or not is_supported_ops_image(normalized_path):
        default_result["warnings"] = ["File bukan gambar yang didukung untuk analisa metadata."]
        return default_result
    if Image is None:
        default_result["warnings"] = ["Library Pillow belum tersedia, metadata foto belum bisa dibaca."]
        return default_result

    path_obj = Path(normalized_path)
    if not path_obj.exists():
        default_result["warnings"] = ["File gambar tidak ditemukan."]
        return default_result

    try:
        with Image.open(path_obj) as image:
            default_result["available"] = True
            default_result["is_image"] = True
            default_result["format"] = str(getattr(image, "format", "") or "").upper()
            width, height = image.size
            default_result["width"] = str(width)
            default_result["height"] = str(height)

            exif_map: dict[str, str] = {}
            try:
                exif_raw = image.getexif() or {}
                for key, value in exif_raw.items():
                    label = ExifTags.TAGS.get(key, str(key)) if ExifTags else str(key)
                    if value is not None:
                        exif_map[str(label)] = str(value)
                    if str(label) == "GPSInfo" and value:
                        latitude, longitude = extract_exif_gps_coordinates(value)
                        if latitude is not None and longitude is not None:
                            default_result["gps_present"] = True
                            default_result["gps_latitude"] = f"{latitude:.6f}"
                            default_result["gps_longitude"] = f"{longitude:.6f}"
            except Exception:
                exif_map = {}

            default_result["software"] = (
                exif_map.get("Software")
                or exif_map.get("ProcessingSoftware")
                or exif_map.get("CreatorTool")
                or exif_map.get("ImageDescription")
                or str(image.info.get("Software", "") or "")
                or str(image.info.get("Comment", "") or "")
                or str(image.info.get("Description", "") or "")
            ).strip()
            default_result["make"] = (exif_map.get("Make") or "").strip()
            default_result["model"] = (exif_map.get("Model") or "").strip()

            capture_candidate = (
                exif_map.get("DateTimeOriginal")
                or exif_map.get("DateTimeDigitized")
                or exif_map.get("DateTime")
            )
            capture_dt = parse_ops_datetime(str(capture_candidate or ""))
            default_result["capture_datetime"] = format_ops_datetime(capture_dt)

            metadata_blob = " ".join(
                [
                    default_result["software"],
                    default_result["make"],
                    default_result["model"],
                ]
            ).upper()
            default_result["editor_detected"] = any(marker in metadata_blob for marker in OPS_EDIT_SOFTWARE_MARKERS)
            default_result["ai_marker_detected"] = any(marker in metadata_blob for marker in OPS_AI_METADATA_MARKERS)

            warnings: list[str] = []
            if not capture_dt:
                warnings.append("Tanggal pengambilan dari metadata tidak ditemukan.")
            if "GPSInfo" in exif_map and not default_result["gps_present"]:
                warnings.append("Tag GPS ada, tapi koordinat tidak berhasil dibaca.")
            if default_result["editor_detected"]:
                warnings.append(f"Metadata software mengarah ke editor: {default_result['software']}.")
            if default_result["ai_marker_detected"]:
                warnings.append("Metadata memiliki penanda aplikasi/generator AI.")
            default_result["warnings"] = warnings
            return default_result
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        default_result["warnings"] = [f"Gagal membaca file gambar: {exc}"]
        return default_result


def summarize_ops_editor_source(metadata: dict[str, Any]) -> str:
    software = normalize_text(str(metadata.get("software", "")))
    if software:
        return software
    if metadata.get("ai_marker_detected"):
        return "generator/AI image"
    if metadata.get("editor_detected"):
        return "aplikasi editor foto"
    return ""


def summarize_ops_tamper_area(ai_result: dict[str, Any], local_forensics: dict[str, Any]) -> str:
    evidence = ai_result.get("tamper_evidence") if ai_result else None
    if isinstance(evidence, list):
        parts = [
            normalize_text(str(item))
            for item in evidence
            if normalize_text(str(item))
        ]
        if parts:
            return "; ".join(parts[:3])

    summary = normalize_text(str(ai_result.get("summary", ""))) if ai_result else ""
    suspicion = normalize_text(str(ai_result.get("edited_or_generated_suspicion", ""))).upper() if ai_result else ""
    if summary and suspicion in {"MEDIUM", "HIGH"}:
        return summary

    local_notes = [
        normalize_text(str(note))
        for note in local_forensics.get("notes", [])
        if normalize_text(str(note))
    ]
    if local_notes:
        return local_notes[0]
    return ""


def build_ops_edit_detail_line(
    metadata: dict[str, Any],
    ai_result: dict[str, Any],
    local_forensics: dict[str, Any],
) -> str:
    ai_suspicion = normalize_text(str(ai_result.get("edited_or_generated_suspicion", ""))).upper() if ai_result else ""
    local_suspicion = normalize_text(str(local_forensics.get("suspicion", ""))).upper()
    suspicious = bool(metadata.get("editor_detected") or metadata.get("ai_marker_detected"))
    suspicious = suspicious or ai_suspicion in {"MEDIUM", "HIGH"} or local_suspicion in {"MEDIUM", "HIGH"}
    if not suspicious:
        return "Edit detail: tidak ada area edit yang terdeteksi"

    source = summarize_ops_editor_source(metadata) or "aplikasi tidak terbaca dari metadata"
    area = summarize_ops_tamper_area(ai_result, local_forensics) or "bagian edit belum bisa dipastikan"
    return f"Edit detail: aplikasi {source}; bagian dicurigai: {area}"


def parse_request_date_only(request_date_text: str) -> datetime | None:
    cleaned = normalize_text(request_date_text)
    if not cleaned:
        return None
    for pattern in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, pattern)
        except ValueError:
            continue
    return None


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


def get_ops_vision_provider() -> str:
    provider = OPS_VISION_PROVIDER
    if provider == "openai":
        return "openai" if OPENAI_API_KEY else ""
    if provider == "ollama":
        return "ollama" if OPS_VISION_OLLAMA_MODEL else ""
    if provider in {"off", "disabled", "local"}:
        return ""
    if OPENAI_API_KEY:
        return "openai"
    if OPS_VISION_OLLAMA_MODEL:
        return "ollama"
    return ""


def analyze_ops_image_with_live_ai(file_path: str, prompt: str) -> dict[str, Any]:
    provider = get_ops_vision_provider()
    if not provider:
        return {}
    normalized_path = prepare_ops_image_for_analysis(file_path)
    if not normalized_path or not Path(normalized_path).exists() or not is_supported_ops_image(normalized_path):
        return {}

    mime_type = mimetypes.guess_type(normalized_path)[0] or "image/jpeg"
    image_b64 = image_file_to_base64(normalized_path)

    try:
        if provider == "ollama":
            response = requests.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json={
                    "model": OPS_VISION_OLLAMA_MODEL,
                    "messages": [
                        {
                            "role": "user",
                            "content": prompt,
                            "images": [image_b64],
                        }
                    ],
                    "stream": False,
                    "options": {"temperature": 0.1},
                },
                timeout=OLLAMA_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            payload = response.json()
            text = normalize_text(str((payload.get("message") or {}).get("content", "")))
            return safe_parse_json_object(text)

        headers = {
            "Authorization": f"Bearer {OPENAI_API_KEY}",
            "Content-Type": "application/json",
        }
        response = requests.post(
            f"{OPENAI_API_BASE_URL}/responses",
            headers=headers,
            json={
                "model": OPS_VISION_OPENAI_MODEL,
                "input": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "input_text", "text": prompt},
                            {"type": "input_image", "image_url": f"data:{mime_type};base64,{image_b64}"},
                        ],
                    }
                ],
            },
            timeout=OPENAI_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        text = extract_openai_text(payload)
        return safe_parse_json_object(text)
    except Exception as exc:
        logger.warning("Analisa AI image OPS gagal", exc_info=exc)
        return {}


def build_ops_vision_prompt(
    image_kind: str,
    request_date_text: str,
    typed_odo: int | None = None,
) -> str:
    if image_kind == "PLAT":
        return (
            "Anda adalah validator eviden plat kendaraan untuk request operasional. "
            f"Tanggal pengajuan OPS: {request_date_text}. "
            "Periksa apakah foto benar-benar menampilkan plat kendaraan, apakah nomor plat terlihat jelas, "
            "dan apakah ada indikasi manipulasi: blur mask, objek ditempel, clone/paint, overlay transparan, "
            "tepi tidak konsisten, screenshot, kompresi lokal berbeda, hasil editor, atau generate AI. "
            "Jika objek utama tertutup/diburamkan atau gambar bukan kendaraan/plat, nyatakan tidak valid. "
            "Jawab STRICT JSON tanpa markdown dengan format: "
            '{"contains_vehicle_plate":true,"plate_text":"","plate_visibility":"CLEAR|UNCLEAR|NOT_VISIBLE",'
            '"confidence":"LOW|MEDIUM|HIGH","edited_or_generated_suspicion":"LOW|MEDIUM|HIGH",'
            '"target_obscured":false,"tamper_evidence":[],"summary":""}'
        )

    expected_text = f"angka ODO input user adalah {typed_odo}" if typed_odo is not None else "tidak ada angka ODO input user"
    return (
        "Anda adalah validator eviden operasional kendaraan. "
        f"Gambar ini adalah eviden {image_kind}. "
        f"Tanggal pengajuan OPS: {request_date_text}. "
        f"Data pembanding: {expected_text}. "
        "Baca angka odometer jika terlihat, identifikasi apakah ini foto panel odometer yang wajar, "
        "dan periksa manipulasi visual: blur mask, objek ditempel, clone/paint, overlay transparan, "
        "tepi tidak konsisten, screenshot, kompresi lokal berbeda, hasil editor, atau generate AI. "
        "Jika angka/panel tertutup, diburamkan, atau gambar bukan panel odometer, nyatakan tidak valid. "
        "Jawab STRICT JSON tanpa markdown dengan format: "
        '{"odo_reading":"","confidence":"LOW|MEDIUM|HIGH","looks_like_odometer_panel":true,'
        '"edited_or_generated_suspicion":"LOW|MEDIUM|HIGH","target_obscured":false,'
        '"tamper_evidence":[],"summary":"","visible_text":""}'
    )


def build_ops_metadata_summary(metadata: dict[str, Any], request_date_text: str) -> tuple[str, str]:
    if not metadata.get("is_image"):
        warning_text = "; ".join(metadata.get("warnings", [])) or "Metadata tidak tersedia."
        return ("WARN", warning_text)

    request_date = parse_request_date_only(request_date_text)
    capture_dt = parse_ops_datetime(str(metadata.get("capture_datetime", "")))
    same_day = None
    if request_date and capture_dt:
        same_day = capture_dt.date() == request_date.date()
    metadata["capture_same_day"] = same_day

    notes: list[str] = []
    status = "PASS"
    if capture_dt:
        notes.append(f"metadata foto: {format_ops_datetime(capture_dt)}")
    else:
        notes.append("tanggal metadata tidak ditemukan")

    if same_day is True:
        notes.append("tanggal foto cocok dengan hari pengajuan")
    elif same_day is False:
        status = "WARN" if status == "PASS" else status
        notes.append("tanggal metadata tidak sama dengan hari pengajuan")

    if metadata.get("editor_detected"):
        status = "WARN" if status == "PASS" else status
        notes.append(f"software editor terdeteksi ({metadata.get('software')})")
    if metadata.get("ai_marker_detected"):
        status = "WARN" if status == "PASS" else status
        notes.append("metadata mengarah ke generator AI / software AI")

    for warning in metadata.get("warnings", [])[:2]:
        if warning not in notes:
            notes.append(warning)
    return status, "; ".join(notes)


def build_ops_device_line(metadata: dict[str, Any]) -> str:
    device_parts = [normalize_text(str(metadata.get("make", ""))), normalize_text(str(metadata.get("model", "")))]
    device_label = " ".join([part for part in device_parts if part]).strip()
    if device_label:
        device_text = f"HP {device_label}"
    else:
        device_text = "HP tidak terbaca"
    gps_lat = normalize_text(str(metadata.get("gps_latitude", "")))
    gps_lng = normalize_text(str(metadata.get("gps_longitude", "")))
    gps_text = f"GPS {gps_lat}, {gps_lng}" if gps_lat and gps_lng else "GPS tidak ditemukan"
    return f"{device_text}, {gps_text}"


def is_likely_plate_text(value: str) -> bool:
    cleaned = re.sub(r"[^A-Z0-9]", "", normalize_text(value).upper())
    if len(cleaned) < 5 or len(cleaned) > 12:
        return False
    if not any(char.isdigit() for char in cleaned):
        return False
    if not any(char.isalpha() for char in cleaned):
        return False
    return True


def build_plate_analysis_clarity_line(ai_result: dict[str, Any]) -> str:
    if not ai_result:
        return "no plat belum bisa dipastikan dengan AI"

    contains_plate = ai_result.get("contains_vehicle_plate")
    visibility = normalize_text(str(ai_result.get("plate_visibility", ""))).upper()
    plate_text = normalize_text(str(ai_result.get("plate_text", "")))
    confidence = normalize_text(str(ai_result.get("confidence", ""))).upper()

    if contains_plate is False or visibility == "NOT_VISIBLE":
        text = "no plat tidak terlihat"
    elif visibility == "CLEAR" and contains_plate is True and confidence == "HIGH" and is_likely_plate_text(plate_text):
        text = "no plat terlihat jelas"
    elif visibility == "UNCLEAR":
        text = "no plat tidak terlihat jelas"
    else:
        text = "no plat tidak terlihat jelas"
    return text


def build_plate_analysis_edit_line(
    metadata: dict[str, Any],
    ai_result: dict[str, Any],
    local_forensics: dict[str, Any],
) -> str:
    suspicion = normalize_text(str(ai_result.get("edited_or_generated_suspicion", ""))).upper() if ai_result else ""
    if metadata.get("editor_detected"):
        software = normalize_text(str(metadata.get("software", "")))
        if software:
            return f"foto ada indikasi editan (software: {software})"
        return "foto ada indikasi editan"
    local_suspicion = normalize_text(str(local_forensics.get("suspicion", ""))).upper()
    local_notes = [normalize_text(str(note)) for note in local_forensics.get("notes", []) if normalize_text(str(note))]
    if local_suspicion == "HIGH":
        detail = local_notes[0] if local_notes else "pola visual tidak wajar"
        return f"foto terindikasi manipulasi visual ({detail})"
    if metadata.get("ai_marker_detected") or suspicion in {"MEDIUM", "HIGH"}:
        return "foto ada indikasi editan / generate AI"
    if local_suspicion == "MEDIUM":
        detail = local_notes[0] if local_notes else "perlu pemeriksaan manual"
        return f"foto mencurigakan ({detail})"
    if not ai_result:
        return "status editan belum dapat dipastikan karena vision AI tidak aktif"
    return "indikasi editan tidak terdeteksi oleh pemeriksaan saat ini"


def build_odo_analysis_visibility_line(extracted_odo: int | None) -> str:
    if extracted_odo is None:
        return "ODO tidak terlihat"
    return "ODO terlihat"


def build_odo_analysis_compare_line(
    typed_odo: int | None,
    extracted_odo: int | None,
    compare_status: str,
) -> str:
    if typed_odo is None or extracted_odo is None:
        return "ODO belum bisa dibandingkan dengan yang diinput"
    if compare_status == "PASS":
        return "ODO sama dengan yang diinput"
    if compare_status == "WARN":
        return "ODO mendekati yang diinput"
    return "ODO tidak sama dengan yang diinput"


def extract_digits_for_odo(text: str) -> int | None:
    cleaned = normalize_text(text)
    if not cleaned:
        return None

    candidates = re.findall(r"\d{3,9}", cleaned.replace(".", "").replace(",", ""))
    if not candidates:
        return None

    ranked = sorted(candidates, key=lambda value: (len(value), value), reverse=True)
    for candidate in ranked:
        parsed = parse_positive_integer(candidate)
        if parsed is not None:
            return parsed
    return None


def analyze_ops_image_with_local_ocr(file_path: str) -> dict[str, Any] | None:
    if pytesseract is None or Image is None:
        return None

    normalized_path = normalize_text(file_path)
    if not normalized_path or not os.path.exists(normalized_path):
        return None

    try:
        with Image.open(normalized_path) as image:
            grayscale = image.convert("L")
            enhanced = ImageOps.autocontrast(grayscale) if ImageOps is not None else grayscale
            width, height = enhanced.size
            upscale = enhanced.resize((max(width * 2, width), max(height * 2, height)))
            thresholded = upscale.point(lambda value: 255 if value > 140 else 0)
            raw_text = pytesseract.image_to_string(
                thresholded,
                config="--psm 6 -c tessedit_char_whitelist=0123456789",
            )
            odo_reading = extract_digits_for_odo(raw_text)
            confidence = "HIGH" if odo_reading is not None else "LOW"
            return {
                "odo_reading": odo_reading,
                "raw_text": normalize_text(raw_text),
                "confidence": confidence,
            }
    except Exception as exc:
        logger.warning("Local OCR gagal untuk %s: %s", normalized_path, exc)
        return {
            "odo_reading": None,
            "raw_text": "",
            "confidence": "LOW",
            "error": str(exc),
        }


def build_ops_distance_plausibility_text(
    vehicle_type: str,
    odo_before: int,
    odo_after: int,
    detail_nominal: str,
) -> tuple[str, str]:
    delta = odo_after - odo_before
    if delta < 0:
        return "FAIL", "ODO sesudah lebih kecil dari ODO sebelum."

    amounts = parse_nominal_detail(detail_nominal)
    bbm_amount = int(amounts.get("BBM", 0))
    if bbm_amount <= 0:
        return "WARN", f"Selisih perjalanan {delta:,} km. Analisa BBM tidak dihitung karena komponen BBM tidak ditemukan.".replace(",", ".")

    liters = bbm_amount / OPS_BBM_MAX_PRICE_PER_LITER
    rule = OPS_KM_PER_LITER_RULES.get(normalize_text(vehicle_type).upper())
    if not rule:
        return "WARN", f"Selisih perjalanan {delta:,} km. Tipe kendaraan tidak dikenali untuk analisa BBM.".replace(",", ".")

    estimated_min = liters * rule["min"]
    estimated_max = liters * rule["max"]
    if delta > estimated_max * 1.35:
        return (
            "FAIL",
            f"Selisih {delta:,} km terlalu besar untuk nominal BBM {format_rupiah(bbm_amount)} pada {vehicle_type}. "
            f"Estimasi maksimal sekitar {estimated_max:,.0f} km.".replace(",", "."),
        )
    if delta < max(5, estimated_min * 0.2):
        return (
            "WARN",
            f"Selisih {delta:,} km relatif kecil dibanding estimasi BBM {format_rupiah(bbm_amount)} "
            f"({estimated_min:,.0f}-{estimated_max:,.0f} km untuk {vehicle_type}).".replace(",", "."),
        )
    return (
        "PASS",
        f"Selisih {delta:,} km masih masuk akal untuk nominal BBM {format_rupiah(bbm_amount)} "
        f"({estimated_min:,.0f}-{estimated_max:,.0f} km, asumsi max {OPS_BBM_MAX_PRICE_PER_LITER:,}/L).".replace(",", "."),
    )


def analyze_ops_evidence(
    *,
    file_path: str,
    image_kind: str,
    request_date_text: str,
    is_document: bool | None = None,
    typed_odo: int | None = None,
    vehicle_type: str = "",
    detail_nominal: str = "",
    odo_before_reference: int | None = None,
) -> str:
    metadata = extract_ops_image_metadata(file_path)
    metadata_status, metadata_summary = build_ops_metadata_summary(metadata, request_date_text)
    local_forensics = analyze_ops_image_forensics(file_path)
    ai_result = analyze_ops_image_with_live_ai(file_path, build_ops_vision_prompt(image_kind, request_date_text, typed_odo))

    if image_kind == "PLAT":
        contains_plate = ai_result.get("contains_vehicle_plate") if ai_result else None
        plate_visibility = normalize_text(str(ai_result.get("plate_visibility", ""))).upper() if ai_result else ""
        suspicion = normalize_text(str(ai_result.get("edited_or_generated_suspicion", ""))).upper() if ai_result else ""
        target_obscured = bool(ai_result.get("target_obscured")) if ai_result else False

        score = 0
        if is_document is True:
            score += 20
        elif is_document is False:
            score -= 20

        if metadata.get("available"):
            score += 10
        if metadata.get("capture_same_day") is True:
            score += 10
        elif metadata.get("capture_same_day") is False:
            score -= 15
        if metadata.get("editor_detected"):
            score -= 10
        if metadata.get("ai_marker_detected"):
            score -= 15

        if contains_plate is False:
            score -= 30
        elif plate_visibility == "CLEAR":
            score += 25
        elif plate_visibility == "UNCLEAR":
            score += 5
        elif plate_visibility == "NOT_VISIBLE":
            score -= 25

        if suspicion == "HIGH":
            score -= 20
        elif suspicion == "MEDIUM":
            score -= 10
        if target_obscured:
            score -= 35
            score = min(score, 0)
        local_forensic_suspicion = normalize_text(str(local_forensics.get("suspicion", ""))).upper()
        score -= int(local_forensics.get("score_penalty", 0) or 0)
        if local_forensic_suspicion == "HIGH":
            score = min(score, 0)

        if score >= 50:
            final_status = "PASS"
        elif score >= 20:
            final_status = "WARN"
        else:
            final_status = "FAIL"

        metadata_line = metadata_summary
        capture_datetime = normalize_text(str(metadata.get("capture_datetime", "")))
        if capture_datetime:
            metadata_line = f"metadata foto: {capture_datetime}"
            if metadata.get("capture_same_day") is True:
                metadata_line += "; tanggal foto cocok dengan hari pengajuan"
            elif metadata.get("capture_same_day") is False:
                metadata_line += "; tanggal foto tidak sama dengan hari pengajuan"

        lines = [
            metadata_line,
            build_ops_device_line(metadata),
            build_plate_analysis_edit_line(metadata, ai_result, local_forensics),
            build_ops_edit_detail_line(metadata, ai_result, local_forensics),
            build_plate_analysis_clarity_line(ai_result),
        ]
        detected_plate = normalize_text(str(ai_result.get("plate_text", ""))) if ai_result else ""
        if is_likely_plate_text(detected_plate):
            lines.insert(2, f"plat AI: {detected_plate.upper()}")
        clean_lines = [normalize_text(line) for line in lines if normalize_text(line)]
        return f"{final_status} | skor validasi {score}\n" + "\n".join(clean_lines[:6])

    local_ocr = analyze_ops_image_with_local_ocr(file_path)
    ai_notes: list[str] = []
    ai_status = "WARN"
    ai_extracted_odo = parse_positive_integer(str(ai_result.get("odo_reading", ""))) if ai_result else None
    if ai_result:
        confidence = normalize_text(str(ai_result.get("confidence", ""))).upper() or "LOW"
        suspicion = normalize_text(str(ai_result.get("edited_or_generated_suspicion", ""))).upper() or "LOW"
        summary = normalize_text(str(ai_result.get("summary", "")))
        if ai_extracted_odo is not None:
            ai_notes.append(f"OCR AI membaca ODO {ai_extracted_odo}")
            ai_status = "PASS" if confidence in {"MEDIUM", "HIGH"} else "WARN"
        else:
            ai_notes.append("OCR AI belum berhasil membaca angka ODO dengan pasti")
        if summary:
            ai_notes.append(summary)
        if suspicion == "HIGH":
            ai_status = "FAIL"
            ai_notes.append("AI visual menilai ada kecurigaan edit/generate tinggi")
        elif suspicion == "MEDIUM":
            ai_status = "WARN" if ai_status == "PASS" else ai_status
            ai_notes.append("AI visual menilai ada kecurigaan edit/generate sedang")
    else:
        ai_notes.append("OCR AI tidak tersedia atau model vision belum aktif")

    local_notes: list[str] = []
    local_extracted_odo = None
    if local_ocr:
        local_extracted_odo = parse_positive_integer(str(local_ocr.get("odo_reading", "")))
        if local_extracted_odo is not None:
            local_notes.append(f"OCR lokal membaca ODO {local_extracted_odo}")
        else:
            local_notes.append("OCR lokal belum berhasil membaca angka ODO")
        if normalize_text(str(local_ocr.get("error", ""))):
            local_notes.append(f"catatan OCR lokal: {normalize_text(str(local_ocr.get('error', '')))}")
    else:
        local_notes.append("OCR lokal tidak tersedia (pytesseract/Tesseract belum aktif)")

    extracted_odo = ai_extracted_odo if ai_extracted_odo is not None else local_extracted_odo
    extracted_odo_source = "AI" if ai_extracted_odo is not None else ("lokal" if local_extracted_odo is not None else "")

    compare_status = "WARN"
    compare_note = ""
    if typed_odo is not None and extracted_odo is not None:
        diff = abs(typed_odo - extracted_odo)
        if diff <= OPS_OCR_EXACT_TOLERANCE:
            compare_status = "PASS"
            compare_note = f"angka input user cocok dengan OCR {extracted_odo_source} (selisih {diff})"
        elif diff <= OPS_OCR_REVIEW_TOLERANCE:
            compare_status = "WARN"
            compare_note = f"angka input user masih dekat dengan OCR {extracted_odo_source} (selisih {diff})"
        else:
            compare_status = "FAIL"
            compare_note = f"angka input user berbeda jauh dari OCR {extracted_odo_source} (selisih {diff})"
    elif typed_odo is not None:
        compare_note = "angka input user belum bisa diverifikasi dari OCR"

    plausibility_status = "WARN"
    plausibility_note = ""
    if image_kind == "ODO_SESUDAH" and typed_odo is not None and odo_before_reference is not None:
        plausibility_status, plausibility_note = build_ops_distance_plausibility_text(
            vehicle_type,
            odo_before_reference,
            typed_odo,
            detail_nominal,
        )
    elif image_kind == "ODO_SEBELUM":
        plausibility_status = "PASS"
        plausibility_note = "analisa jarak BBM akan dihitung setelah ODO sesudah diinput"

    score = 0
    score_notes: list[str] = []
    if is_document is True:
        score += 20
        score_notes.append("file asli diterima (metadata lebih terjaga)")
    elif is_document is False:
        score -= 20
        score_notes.append("gambar dikirim sebagai foto biasa/compressed")

    if metadata.get("available"):
        score += 10
    if metadata.get("capture_same_day") is True:
        score += 10
    elif metadata.get("capture_same_day") is False:
        score -= 15
    if metadata.get("editor_detected"):
        score -= 10
    if metadata.get("ai_marker_detected"):
        score -= 15

    if compare_status == "PASS":
        score += 40
    elif compare_status == "WARN":
        score += 10 if extracted_odo is not None else 0
    elif compare_status == "FAIL":
        score -= 40

    if plausibility_status == "PASS":
        score += 20
    elif plausibility_status == "WARN":
        score -= 5
    elif plausibility_status == "FAIL":
        score -= 35

    suspicion = normalize_text(str(ai_result.get("edited_or_generated_suspicion", ""))).upper() if ai_result else ""
    target_obscured = bool(ai_result.get("target_obscured")) if ai_result else False
    looks_like_odometer = ai_result.get("looks_like_odometer_panel") if ai_result else None
    if suspicion == "HIGH":
        score -= 20
    elif suspicion == "MEDIUM":
        score -= 10
    if target_obscured or looks_like_odometer is False:
        score -= 35
        score = min(score, 0)
    local_forensic_suspicion = normalize_text(str(local_forensics.get("suspicion", ""))).upper()
    score -= int(local_forensics.get("score_penalty", 0) or 0)
    if local_forensic_suspicion == "HIGH":
        score = min(score, 0)
    if extracted_odo is None:
        score = min(score, 49)

    if score >= 50:
        final_status = "PASS"
    elif score >= 20:
        final_status = "WARN"
    else:
        final_status = "FAIL"

    if image_kind == "ODO_SEBELUM":
        metadata_line = metadata_summary
        capture_datetime = normalize_text(str(metadata.get("capture_datetime", "")))
        if capture_datetime:
            metadata_line = f"metadata foto: {capture_datetime}"
            if metadata.get("capture_same_day") is True:
                metadata_line += "; tanggal metadata cocok dengan hari pengajuan"
            elif metadata.get("capture_same_day") is False:
                metadata_line += "; tanggal metadata tidak sama dengan hari pengajuan"

        lines = [
            metadata_line,
            build_ops_device_line(metadata),
            build_ops_edit_detail_line(metadata, ai_result, local_forensics),
            *[
                f"Forensik lokal: {normalize_text(str(note))}"
                for note in local_forensics.get("notes", [])[:1]
                if normalize_text(str(note))
            ],
            build_odo_analysis_visibility_line(extracted_odo),
            build_odo_analysis_compare_line(typed_odo, extracted_odo, compare_status),
        ]
        clean_lines = [normalize_text(line) for line in lines if normalize_text(line)]
        return f"{final_status} | skor validasi {score}\n" + "\n".join(clean_lines[:5])

    forensic_notes = [
        f"Forensik lokal: {normalize_text(str(note))}"
        for note in local_forensics.get("notes", [])
        if normalize_text(str(note))
    ]
    notes = (
        [f"skor validasi {score}"]
        + forensic_notes
        + [build_ops_edit_detail_line(metadata, ai_result, local_forensics)]
        + score_notes
        + [metadata_summary]
        + local_notes
        + ai_notes
    )
    if compare_note:
        notes.append(compare_note)
    if plausibility_note:
        notes.append(plausibility_note)
    clean_notes = [normalize_text(note) for note in notes if normalize_text(note)]
    return f"{final_status} | " + " | ".join(clean_notes[:6])


def split_ops_analysis_value(value: Any) -> tuple[str, str]:
    cleaned = normalize_text(str(value))
    if not cleaned:
        return "", ""
    if "|" in cleaned:
        status, detail = cleaned.split("|", 1)
        normalized_detail = "\n".join(
            normalize_text(line) for line in str(detail).splitlines() if normalize_text(line)
        )
        first_line = normalized_detail.splitlines()[0] if normalized_detail else ""
        return normalize_text(status).upper(), normalize_text(first_line)
    return normalize_text(cleaned).upper(), ""


def get_ops_validation_badge(status: str) -> str:
    normalized = normalize_text(status).upper()
    if normalized == "PASS":
        return "🟢 PASS"
    if normalized == "FAIL":
        return "🔴 FAIL"
    return "🟡 WARN"


def build_ops_validation_summary(entry: dict[str, Any]) -> tuple[str, list[str]]:
    entry = normalize_ops_entry(entry)
    raw_checks = [
        ("Plat", entry.get("plat evident analysis", "")),
        ("ODO", entry.get("odo sebelum analysis", "")),
    ]
    if normalize_text(str(entry.get("odo sesudah analysis", ""))):
        raw_checks.append(("ODO sesudah", entry.get("odo sesudah analysis", "")))

    checks = [(label, split_ops_analysis_value(raw_value)) for label, raw_value in raw_checks]
    severities = {"": 0, "PASS": 1, "WARN": 2, "FAIL": 3}
    worst_status = "PASS"
    scores: list[int] = []
    device_parts: list[str] = []
    gps_parts: list[str] = []
    edit_parts: list[str] = []

    for (label, raw_value), (_check_label, (status, _detail)) in zip(raw_checks, checks):
        normalized_status = status if status in {"PASS", "WARN", "FAIL"} else ""
        if severities.get(normalized_status, 0) > severities.get(worst_status, 0):
            worst_status = normalized_status or worst_status

        analysis_lines = get_ops_analysis_lines(raw_value)
        score_match = re.search(r"skor\s+validasi\s+(-?\d+)", " ".join(analysis_lines), re.IGNORECASE)
        if score_match:
            scores.append(max(0, min(100, int(score_match.group(1)))))

        device_text = "tidak terbaca"
        gps_text = "tidak ditemukan"
        edit_text = "tidak terdeteksi editan"
        for line in analysis_lines[1:]:
            lowered = line.lower()
            if lowered.startswith("hp "):
                device_text = normalize_text(line.split(",", 1)[0].removeprefix("HP "))
                gps_match = re.search(r"\bGPS\s+(.+)$", line, re.IGNORECASE)
                if gps_match:
                    gps_text = normalize_text(gps_match.group(1))
            elif "gps " in lowered:
                gps_match = re.search(r"\bGPS\s+(.+)$", line, re.IGNORECASE)
                if gps_match:
                    gps_text = normalize_text(gps_match.group(1))
            if "indikasi edit" in lowered or "generate ai" in lowered or "editor terdeteksi" in lowered:
                edit_text = line
            elif "tidak ada hasil editan" in lowered:
                edit_text = "tidak terdeteksi editan"

        device_parts.append(f"{label}: {device_text}")
        gps_parts.append(f"{label}: {gps_text}")
        edit_parts.append(f"{label}: {edit_text}")

    if not any(status for _, (status, _) in checks):
        worst_status = "WARN"

    combined_score = round(sum(scores) / len(scores)) if scores else 0
    highlights = [
        f"Nilai gabungan: {combined_score}/100",
        "Jenis HP: " + " | ".join(device_parts),
        "GPS: " + " | ".join(gps_parts),
        "Edit foto: " + " | ".join(edit_parts),
    ]
    return get_ops_validation_badge(worst_status), highlights


def get_attachment_display_name(value: Any) -> str:
    cleaned = normalize_text(str(value)) if value is not None else ""
    if not cleaned:
        return ""
    return Path(cleaned).name if any(sep in cleaned for sep in ("\\", "/")) else cleaned


def normalize_ops_entry(entry: dict[str, Any] | None) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    if not isinstance(entry, dict):
        return normalized

    normalized.update(entry)
    for raw_key, value in list(entry.items()):
        key_text = normalize_text(str(raw_key)).lower()
        if not key_text:
            continue
        normalized.setdefault(key_text, value)
        if "_" in key_text:
            normalized.setdefault(key_text.replace("_", " "), value)
        if " " in key_text:
            normalized.setdefault(key_text.replace(" ", "_"), value)
    return normalized


def build_ops_payload_from_db_row(row: dict[str, Any]) -> dict[str, str]:
    raw_payload: dict[str, Any] = {}
    for key in ("payload", "raw_payload"):
        value = row.get(key)
        if isinstance(value, dict):
            raw_payload.update(value)

    def pick(*keys: str) -> str:
        for key in keys:
            value = raw_payload.get(key)
            if value not in (None, ""):
                return normalize_text(str(value))
        return ""

    request_time = row.get("request_time")
    request_date = row.get("request_date")
    approved_at = row.get("approved_at")
    completed_at = row.get("completed_at")
    return {
        "request_id": normalize_text(str(row.get("request_id") or pick("request_id", "request id"))),
        "timestamp": (
            request_time.strftime("%d/%m/%Y %H:%M:%S")
            if hasattr(request_time, "strftime")
            else pick("timestamp")
        ),
        "tanggal": (
            request_date.strftime("%d/%m/%Y")
            if hasattr(request_date, "strftime")
            else pick("tanggal")
        ),
        "nama_teknisi": normalize_text(str(row.get("technician_names") or pick("nama_teknisi", "nama teknisi"))),
        "jumlah_teknisi": normalize_text(str(row.get("technician_count") or pick("jumlah_teknisi", "jumlah teknisi"))),
        "nik": normalize_text(str(row.get("nik") or pick("nik"))),
        "keperluan": normalize_text(str(row.get("purpose") or pick("keperluan"))),
        "detail_keperluan": normalize_text(str(row.get("purpose_detail") or pick("detail_keperluan", "detail keperluan"))),
        "nominal": str(int(row.get("nominal") or 0)) if row.get("nominal") is not None else pick("nominal"),
        "detail_nominal": normalize_text(str(row.get("nominal_detail") or pick("detail_nominal", "detail nominal"))),
        "tujuan": normalize_text(str(row.get("destination") or pick("tujuan"))),
        "plat": normalize_text(str(row.get("plate") or pick("plat"))),
        "plat_evident": normalize_text(str(row.get("plate_evidence_path") or pick("plat_evident", "plat evident"))),
        "plat_evident_analysis": normalize_text(str(row.get("plate_evidence_analysis") or pick("plat_evident_analysis", "plat evident analysis"))),
        "jenis": normalize_text(str(row.get("vehicle_type") or pick("jenis"))),
        "odo_sebelum": str(row.get("odo_before") or "") or pick("odo_sebelum", "odo sebelum"),
        "odo_sebelum_evident": normalize_text(str(row.get("odo_before_evidence_path") or pick("odo_sebelum_evident", "odo sebelum evident"))),
        "odo_sebelum_analysis": normalize_text(str(row.get("odo_before_analysis") or pick("odo_sebelum_analysis", "odo sebelum analysis"))),
        "metode": normalize_text(str(row.get("payment_method") or pick("metode"))),
        "no_rek": normalize_text(str(row.get("account_number") or pick("no_rek", "no rek"))),
        "requester_username": normalize_text(str(row.get("requester_username") or pick("requester_username", "requester username"))),
        "requester_chat_id": normalize_text(str(row.get("requester_user_id") or pick("requester_chat_id", "requester chat id"))),
        "requester_full_name": normalize_text(str(row.get("requester_full_name") or pick("requester_full_name", "requester full name"))),
        "sto": normalize_text(str(row.get("sto") or pick("sto"))),
        "service_area": normalize_text(str(row.get("service_area") or pick("service_area", "service area"))),
        "job_id_real": normalize_text(str(row.get("job_id_real") or pick("job_id_real", "job id real"))),
        "status": normalize_text(str(row.get("status") or pick("status") or "PENDING")).upper(),
        "nominal_approved": str(int(row.get("nominal_approved") or 0)) if row.get("nominal_approved") is not None else pick("nominal_approved", "nominal approved"),
        "approved_by": normalize_text(str(row.get("approved_by") or pick("approved_by", "approved by"))),
        "approved_at": (
            approved_at.strftime("%d/%m/%Y %H:%M:%S")
            if hasattr(approved_at, "strftime")
            else pick("approved_at", "approved at")
        ),
        "bukti_tf": normalize_text(str(row.get("transfer_evidence_path") or pick("bukti_tf", "bukti tf"))),
        "odo_sesudah": str(row.get("odo_after") or "") or pick("odo_sesudah", "odo sesudah"),
        "odo_sesudah_evident": normalize_text(str(row.get("odo_after_evidence_path") or pick("odo_sesudah_evident", "odo sesudah evident"))),
        "odo_sesudah_analysis": normalize_text(str(row.get("odo_after_analysis") or pick("odo_sesudah_analysis", "odo sesudah analysis"))),
        "nota": normalize_text(str(row.get("receipt_path") or pick("nota"))),
        "completed_at": (
            completed_at.strftime("%d/%m/%Y %H:%M:%S")
            if hasattr(completed_at, "strftime")
            else pick("completed_at", "completed at")
        ),
        "catatan_owner": normalize_text(str(row.get("owner_note") or pick("catatan_owner", "catatan owner"))),
    }


def build_ops_entry_from_payload(payload: dict[str, Any], row_index: int = 0) -> dict[str, Any]:
    entry: dict[str, Any] = {"row_index": row_index}
    for key, value in payload.items():
        text_key = str(key).strip()
        if not text_key:
            continue
        entry[text_key] = value
        entry[text_key.replace("_", " ")] = value
    return normalize_ops_entry(entry)


def build_ops_entry_from_db_row(row: dict[str, Any]) -> dict[str, Any]:
    payload = build_ops_payload_from_db_row(row)
    entry = build_ops_entry_from_payload(payload)
    entry["_db_id"] = row.get("id")
    return entry


def build_surat_tugas_payload_from_db_row(row: dict[str, Any]) -> dict[str, str]:
    raw_payload: dict[str, Any] = row.get("raw_payload") if isinstance(row.get("raw_payload"), dict) else {}

    def pick(*keys: str) -> str:
        for key in keys:
            value = raw_payload.get(key)
            if value not in (None, ""):
                return normalize_text(str(value))
        return ""

    request_time = row.get("request_time")
    request_date = row.get("request_date")
    return {
        "REQUEST ID": normalize_text(str(row.get("request_id") or pick("REQUEST ID", "request_id"))),
        "TIMESTAMP": request_time.strftime("%d/%m/%Y %H:%M:%S") if hasattr(request_time, "strftime") else pick("TIMESTAMP", "timestamp"),
        "TANGGAL INPUT": request_date.strftime("%d/%m/%Y") if hasattr(request_date, "strftime") else pick("TANGGAL INPUT", "tanggal_input"),
        "NAMA TEKNISI": normalize_text(str(row.get("technician_names") or pick("NAMA TEKNISI", "nama_teknisi"))),
        "NIK": normalize_text(str(row.get("nik") or pick("NIK", "nik"))),
        "JUMLAH TEKNISI": str(row.get("technician_count") or "") or pick("JUMLAH TEKNISI", "jumlah_teknisi"),
        "PERIHAL PEKERJAAN": normalize_text(str(row.get("perihal_pekerjaan") or pick("PERIHAL PEKERJAAN", "perihal_pekerjaan"))),
        "DI LOKASI": normalize_text(str(row.get("lokasi") or pick("DI LOKASI", "di_lokasi"))),
        "KOTA ASAL": normalize_text(str(row.get("kota_asal") or pick("KOTA ASAL", "kota_asal"))),
        "KOTA TUJUAN": normalize_text(str(row.get("kota_tujuan") or pick("KOTA TUJUAN", "kota_tujuan"))),
        "TANGGAL MULAI": normalize_text(str(row.get("tanggal_mulai") or pick("TANGGAL MULAI", "tanggal_mulai"))),
        "TANGGAL SELESAI": normalize_text(str(row.get("tanggal_selesai") or pick("TANGGAL SELESAI", "tanggal_selesai"))),
        "RIFO /TA": normalize_text(str(row.get("rifo_ta") or pick("RIFO /TA", "rifo_ta"))),
        "PENGINAPAN": normalize_text(str(row.get("penginapan") or pick("PENGINAPAN", "penginapan"))),
        "TRANSPORTASI": normalize_text(str(row.get("transportasi") or pick("TRANSPORTASI", "transportasi"))),
        "CC": normalize_text(str(row.get("cc") or pick("CC", "cc"))),
        "REQUESTER USERNAME": normalize_text(str(row.get("requester_username") or pick("REQUESTER USERNAME", "requester_username"))),
        "REQUESTER CHAT ID": normalize_text(str(row.get("requester_chat_id") or pick("REQUESTER CHAT ID", "requester_chat_id"))),
        "REQUESTER FULL NAME": normalize_text(str(row.get("requester_full_name") or pick("REQUESTER FULL NAME", "requester_full_name"))),
        "FORMAT HASIL": normalize_text(str(row.get("formatted_message") or pick("FORMAT HASIL", "formatted_message"))),
    }


def get_next_sbb_request_id() -> str:
    today_code = datetime.now(LOCAL_TIMEZONE).strftime("%d%m%y")
    prefix = f"{OPS_REQUEST_PREFIX}-{today_code}-"
    if db_read_available():
        try:
            current_count = postgres_store.count_ops_requests_with_prefix(prefix)
            return f"{prefix}{current_count + 1:03d}"
        except Exception as exc:
            mark_db_read_error(exc, "Nomor request OPS PostgreSQL ArenHost")
            logger.warning("Gagal hitung nomor request OPS dari PostgreSQL ArenHost, fallback Sheets", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return f"{prefix}001"

    headers = ensure_sbb_sheet_headers()
    request_id_column = find_form_column_index(headers, "request id", "id request", "id")
    if request_id_column is None:
        return f"{prefix}001"

    existing_ids = sbb_sheet_call("col_values", request_id_column)[1:]
    current_count = sum(1 for value in existing_ids if str(value).strip().startswith(prefix))
    return f"{prefix}{current_count + 1:03d}"


def build_ops_capture_url(request_id: str, kind: str) -> str:
    normalized_request_id = normalize_text(request_id).upper()
    normalized_kind = normalize_text(kind).lower()
    if not WEB_PUBLIC_BASE_URL or not normalized_request_id or not normalized_kind:
        return ""
    return f"{WEB_PUBLIC_BASE_URL}/ops/capture/{quote(normalized_request_id, safe='')}?kind={quote(normalized_kind, safe='')}"


def build_ops_capture_inline_keyboard(request_id: str, kind: str) -> InlineKeyboardMarkup | None:
    capture_url = build_ops_capture_url(request_id, kind)
    if not capture_url:
        return None
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("📷 Buka Kamera OPS", url=capture_url)]]
    )


def is_sbb_web_upload_continue_choice(text: Any) -> bool:
    return normalize_text(str(text)).upper() == SBB_WEB_UPLOAD_CONTINUE_OPTION


async def send_ops_capture_prompt(
    message: Any,
    request_id: str,
    kind: str,
    *,
    file_prompt: str,
    web_prompt: str,
) -> None:
    await message.reply_text(
        file_prompt,
        reply_markup=ReplyKeyboardRemove(),
    )
    capture_keyboard = build_ops_capture_inline_keyboard(request_id, kind)
    if capture_keyboard is None:
        await message.reply_text(
            "ℹ️ Tombol Web Capture OPS belum aktif karena `WEB_PUBLIC_BASE_URL` belum diisi di server/.env.\n"
            "Untuk sementara, kirim eviden sebagai FILE langsung dari Telegram."
        )
        return
    await message.reply_text(
        web_prompt,
        reply_markup=capture_keyboard,
    )
    await message.reply_text(
        "Jika upload dari Web Capture OPS sudah selesai, tekan tombol di bawah ini untuk lanjut.",
        reply_markup=make_dynamic_keyboard(
            [SBB_WEB_UPLOAD_CONTINUE_OPTION],
            placeholder="Konfirmasi upload web",
        ),
    )


def build_sbb_draft_payload(
    sbb_data: dict[str, Any],
    request_id: str,
    *,
    requester_user: Any | None = None,
) -> dict[str, str]:
    selected_names = list(dict.fromkeys(sbb_data.get("selected_names", [])))
    profile_summary = build_sbb_profile_summary(selected_names)
    request_time = datetime.now(LOCAL_TIMEZONE)

    payload = {
        "request_id": request_id,
        "timestamp": request_time.strftime("%d/%m/%Y %H:%M:%S"),
        "tanggal": request_time.strftime("%d/%m/%Y"),
        "nama_teknisi": " | ".join(selected_names),
        "jumlah_teknisi": str(len(selected_names)) if selected_names else "",
        "nik": profile_summary.get("nik", "") or normalize_text(str(sbb_data.get("nik", ""))),
        "keperluan": ", ".join(sbb_data.get("selected_keperluan", [])),
        "detail_keperluan": str(sbb_data.get("keperluan_detail", "")),
        "nominal": str(get_total_nominal_from_amounts(sbb_data.get("keperluan_amounts", {}))),
        "detail_nominal": build_nominal_detail_text(
            sbb_data.get("keperluan_amounts", {}),
            str(sbb_data.get("keperluan_detail", "")),
        ),
        "tujuan": str(sbb_data.get("tujuan", "")),
        "plat": str(sbb_data.get("plat", "")),
        "plat_evident": str(sbb_data.get("plat_evident", "")),
        "plat_evident_analysis": str(sbb_data.get("plat_evident_analysis", "")),
        "jenis": str(sbb_data.get("jenis", "")),
        "odo_sebelum": str(sbb_data.get("odo_sebelum", "")),
        "odo_sebelum_evident": str(sbb_data.get("odo_sebelum_evident", "")),
        "odo_sebelum_analysis": str(sbb_data.get("odo_sebelum_analysis", "")),
        "metode": str(sbb_data.get("metode", "")),
        "no_rek": str(sbb_data.get("no_rek", "")),
        "requester_username": normalize_text(str(sbb_data.get("requester_username", ""))).lstrip("@"),
        "requester_chat_id": normalize_text(str(sbb_data.get("requester_chat_id", ""))),
        "requester_full_name": str(sbb_data.get("requester_full_name", "")),
        "sto": profile_summary.get("sto", "") or normalize_text(str(sbb_data.get("sto", ""))),
        "service_area": profile_summary.get("service_area", "") or normalize_text(str(sbb_data.get("service_area", ""))),
        "job_id_real": profile_summary.get("job_id_real", "") or normalize_text(str(sbb_data.get("job_id_real", ""))),
        "status": "DRAFT",
        "nominal_approved": "",
        "approved_by": "",
        "approved_at": "",
        "bukti_tf": "",
        "odo_sesudah": str(sbb_data.get("odo_sesudah", "")),
        "odo_sesudah_evident": str(sbb_data.get("odo_sesudah_evident", "")),
        "odo_sesudah_analysis": str(sbb_data.get("odo_sesudah_analysis", "")),
        "nota": str(sbb_data.get("nota", "")),
        "completed_at": "",
        "catatan_owner": "",
    }

    if requester_user is not None:
        payload["requester_username"] = (requester_user.username or "").lstrip("@")
        payload["requester_chat_id"] = str(requester_user.id)
        payload["requester_full_name"] = requester_user.full_name or ""

    existing_entry = get_sbb_request_entry(request_id)
    if existing_entry:
        for key in [
            "plat_evident",
            "plat_evident_analysis",
            "odo_sebelum_evident",
            "odo_sebelum_analysis",
            "odo_sesudah",
            "odo_sesudah_evident",
            "odo_sesudah_analysis",
            "nota",
        ]:
            if not payload.get(key):
                payload[key] = normalize_text(str(existing_entry.get(key.replace("_", " "), "")))
        if not payload.get("plat"):
            payload["plat"] = normalize_text(str(existing_entry.get("plat", "")))
        if not payload.get("jenis"):
            payload["jenis"] = normalize_text(str(existing_entry.get("jenis", "")))
    return payload


def upsert_sbb_request_payload(payload: dict[str, str]) -> None:
    saved_db = False
    if db_write_available():
        try:
            postgres_store.upsert_ops_request(payload)
            saved_db = True
        except Exception as exc:
            mark_db_write_error(exc, "OPS PostgreSQL ArenHost")
            logger.warning("Gagal menyimpan request OPS ke PostgreSQL ArenHost, fallback Sheets bila tersedia", exc_info=exc)

    if saved_db and not OPS_GSHEET_WRITE_BACKUP_ENABLED:
        return

    headers = ensure_sbb_sheet_headers()
    all_rows = sbb_sheet_call("get_all_values")
    row_index = find_sbb_row_index_by_request_id(payload.get("request_id", ""), headers, all_rows)
    row = build_sbb_row_from_headers(headers, payload)
    if row_index is None:
        sbb_sheet_call("append_row", row, value_input_option="USER_ENTERED")
        return

    last_column_letter = get_last_column_letter(len(headers))
    sbb_sheet_call(
        "batch_update",
        [
            {
                "range": f"A{row_index}:{last_column_letter}{row_index}",
                "values": [row],
            }
        ],
    )


def get_sbb_headers_and_rows_from_sheet() -> tuple[list[str], list[list[str]]]:
    headers = ensure_sbb_sheet_headers()
    all_rows = sbb_sheet_call("get_all_values")
    return headers, all_rows


def ensure_sbb_draft_request(
    context: ContextTypes.DEFAULT_TYPE,
    requester_user: Any | None = None,
) -> str:
    sbb_data = context.user_data.setdefault("sbb_data", {})
    request_id = normalize_text(str(sbb_data.get("preview_request_id", ""))).upper() or get_next_sbb_request_id()
    sbb_data["preview_request_id"] = request_id
    payload = build_sbb_draft_payload(sbb_data, request_id, requester_user=requester_user)
    upsert_sbb_request_payload(payload)
    return request_id


def ensure_sbb_draft_request_for_async(
    sbb_data: dict[str, Any],
    request_id: str,
    requester_user: Any | None = None,
) -> str:
    payload = build_sbb_draft_payload(sbb_data, request_id, requester_user=requester_user)
    upsert_sbb_request_payload(payload)
    return request_id


def get_sbb_file_dir() -> Path:
    target_dir = UPLOAD_DIR / "ops"
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


async def save_sbb_file(update: Update, request_id: str, label: str) -> tuple[str, str]:
    if update.message is None or (not update.message.photo and not update.message.document):
        raise ValueError("Pesan tidak mengandung file OPS yang didukung")

    base_name = f"{slugify_file_part(request_id, 60)}_{slugify_file_part(label, 30)}"
    if update.message.photo:
        telegram_file = await update.message.photo[-1].get_file()
        extension = ".jpg"
    else:
        telegram_file = await update.message.document.get_file()
        original_name = update.message.document.file_name or ""
        _, extension = os.path.splitext(original_name)
        extension = extension or ".bin"

    filename = f"{base_name}{extension}"
    target_path = get_sbb_file_dir() / filename
    await telegram_file.download_to_drive(str(target_path))
    return filename, str(target_path.resolve())


def get_sbb_headers_and_rows() -> tuple[list[str], list[list[str]]]:
    if db_read_available():
        try:
            db_rows = postgres_store.fetch_ops_requests(limit=2000)
            rows = [SBB_HEADERS]
            rows.extend(
                build_sbb_row_from_headers(SBB_HEADERS, build_ops_payload_from_db_row(row))
                for row in db_rows
            )
            return SBB_HEADERS, rows
        except Exception as exc:
            mark_db_read_error(exc, "OPS PostgreSQL ArenHost")
            logger.warning("Gagal membaca OPS dari PostgreSQL ArenHost, fallback Sheets", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return SBB_HEADERS, [SBB_HEADERS]

    return get_sbb_headers_and_rows_from_sheet()


def find_sbb_row_index_by_request_id(
    request_id: str,
    headers: list[str],
    all_rows: list[list[str]],
) -> int | None:
    request_id_column = find_form_column_index(headers, "request id", "id request", "id")
    if request_id_column is None:
        return None

    target_request_id = normalize_text(request_id).upper()
    for row_index, row in enumerate(all_rows[1:], start=2):
        existing_request_id = row[request_id_column - 1].strip() if len(row) >= request_id_column else ""
        if normalize_text(existing_request_id).upper() == target_request_id:
            return row_index
    return None


def get_sbb_request_entry(request_id: str) -> dict[str, Any] | None:
    if db_read_available():
        try:
            row = postgres_store.get_ops_request(request_id)
            if row:
                return build_ops_entry_from_db_row(row)
        except Exception as exc:
            mark_db_read_error(exc, "Detail OPS PostgreSQL ArenHost")
            logger.warning("Gagal membaca detail OPS dari PostgreSQL ArenHost, fallback Sheets", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return None

    headers, all_rows = get_sbb_headers_and_rows_from_sheet()
    row_index = find_sbb_row_index_by_request_id(request_id, headers, all_rows)
    if row_index is None:
        return None

    row = all_rows[row_index - 1]
    entry: dict[str, Any] = {"row_index": row_index}
    for index, header in enumerate(headers, start=1):
        entry[header.strip().lower()] = row[index - 1].strip() if len(row) >= index else ""
    return entry


def get_sbb_request_entry_resilient(request_id: str) -> dict[str, Any] | None:
    """Resolve an OPS request through direct lookup, then the same list source used by OPS menus."""
    normalized_request_id = normalize_text(request_id).upper()
    if not normalized_request_id:
        return None

    entry = get_sbb_request_entry(normalized_request_id)
    if entry is not None:
        return normalize_ops_entry(entry)

    for candidate in get_all_sbb_request_entries():
        candidate_id = normalize_text(str(candidate.get("request id", ""))).upper()
        if candidate_id == normalized_request_id:
            logger.warning("Detail OPS %s ditemukan melalui fallback daftar OPS", normalized_request_id)
            return normalize_ops_entry(candidate)
    return None


def get_all_sbb_request_entries() -> list[dict[str, Any]]:
    headers, all_rows = get_sbb_headers_and_rows()
    entries: list[dict[str, Any]] = []
    for row_index, row in enumerate(all_rows[1:], start=2):
        entry: dict[str, Any] = {"row_index": row_index}
        for index, header in enumerate(headers, start=1):
            entry[header.strip().lower()] = row[index - 1].strip() if len(row) >= index else ""
        entries.append(normalize_ops_entry(entry))
    return entries


OPS_OPEN_STATUSES = {"PENDING", "APPROVED"}
OPS_REJECTED_STATUSES = {"REJECTED", "CANCELLED", "CANCELED", "DITOLAK"}
OPS_COMPLETED_STATUSES = {"COMPLETED", "DONE", "SELESAI"}


def split_ops_pipe_values(value: Any) -> set[str]:
    raw_value = normalize_text(str(value or ""))
    if not raw_value:
        return set()
    return {
        normalize_text(part).upper()
        for part in re.split(r"\s*\|\s*|\s*,\s*", raw_value)
        if normalize_text(part)
    }


def is_ops_entry_open(entry: dict[str, Any]) -> bool:
    request_id = normalize_text(str(entry.get("request id", "")))
    if not request_id:
        return False

    status = normalize_text(str(entry.get("status", ""))).upper()
    if status in OPS_REJECTED_STATUSES:
        return False

    nota = normalize_text(str(entry.get("nota", "")))
    completed_at = normalize_text(str(entry.get("completed at", "") or entry.get("completed_at", "")))
    if status in OPS_COMPLETED_STATUSES and nota and completed_at:
        return False

    # Any request that is not rejected/cancelled and is not fully closed with nota
    # must block a new OPS request. This covers older rows with blank/legacy status.
    return True


def find_open_ops_for_request(
    *,
    requester_chat_id: str = "",
    selected_names: list[str] | None = None,
    selected_niks: str = "",
    exclude_request_id: str = "",
) -> dict[str, Any] | None:
    requester_chat_id = normalize_text(requester_chat_id)
    selected_name_set = {normalize_text(name).upper() for name in (selected_names or []) if normalize_text(name)}
    selected_nik_set = split_ops_pipe_values(selected_niks)
    excluded_id = normalize_text(exclude_request_id).upper()

    for raw_entry in get_all_sbb_request_entries():
        entry = normalize_ops_entry(raw_entry)
        request_id = normalize_text(str(entry.get("request id", ""))).upper()
        if not request_id or request_id == excluded_id or not is_ops_entry_open(entry):
            continue

        entry_requester_chat_id = normalize_text(str(entry.get("requester chat id", "")))
        if requester_chat_id and entry_requester_chat_id == requester_chat_id:
            return entry

        entry_name_set = split_ops_pipe_values(entry.get("nama teknisi", ""))
        if selected_name_set and entry_name_set and selected_name_set.intersection(entry_name_set):
            return entry

        entry_nik_set = split_ops_pipe_values(entry.get("nik", ""))
        if selected_nik_set and entry_nik_set and selected_nik_set.intersection(entry_nik_set):
            return entry
    return None


def build_open_ops_block_message(entry: dict[str, Any]) -> str:
    entry = normalize_ops_entry(entry)
    request_id = format_display_value(entry.get("request id"), "OPS aktif")
    status = format_display_value(entry.get("status"), "PENDING")
    return (
        "⚠️ Masih ada OPS aktif yang belum ditutup.\n\n"
        f"🆔 Request ID: {escape(request_id)}\n"
        f"📢 Status: {escape(status)}\n"
        f"👥 Nama teknisi: {escape(format_display_value(entry.get('nama teknisi'), 'Tidak diketahui'))}\n"
        f"🧾 Keperluan: {escape(format_display_value(entry.get('keperluan'), '-'))}\n"
        f"🚘 Plat: {escape(format_display_value(entry.get('plat'), '-'))}\n"
        f"💰 Nominal: {escape(format_rupiah(entry.get('nominal', '0')))}\n\n"
        "Selesaikan dulu dengan /opsselesai dan upload nota pembelian. "
        "Setelah status menjadi COMPLETED, request OPS baru bisa dibuat."
    )


def get_ops_selected_names_from_entry(entry: dict[str, Any]) -> list[str]:
    entry = normalize_ops_entry(entry)
    raw_names = normalize_text(str(entry.get("nama teknisi", "")))
    if not raw_names:
        return []
    return [
        normalize_text(item)
        for item in raw_names.split("|")
        if normalize_text(item)
    ]


def get_ops_participant_contacts(entry: dict[str, Any]) -> list[dict[str, str]]:
    entry = normalize_ops_entry(entry)
    participants: list[dict[str, str]] = []
    seen_chat_ids: set[str] = set()

    requester_chat_id = normalize_text(str(entry.get("requester chat id", "")))
    requester_username = normalize_text(str(entry.get("requester username", ""))).lstrip("@")
    requester_full_name = normalize_text(str(entry.get("requester full name", "")))
    if requester_chat_id:
        participants.append(
            {
                "chat_id": requester_chat_id,
                "username": requester_username,
                "label": requester_full_name or requester_username or requester_chat_id,
            }
        )
        seen_chat_ids.add(requester_chat_id)

    for nama in get_ops_selected_names_from_entry(entry):
        profile = get_teknisi_profile(nama)
        participant_chat_id = normalize_text(profile.get("telegram_chat_id", ""))
        if not participant_chat_id or participant_chat_id in seen_chat_ids:
            continue
        participants.append(
            {
                "chat_id": participant_chat_id,
                "username": normalize_text(profile.get("telegram_username", "")).lstrip("@"),
                "label": nama,
            }
        )
        seen_chat_ids.add(participant_chat_id)

    return participants


def get_ops_allowed_chat_ids(entry: dict[str, Any]) -> set[str]:
    entry = normalize_ops_entry(entry)
    return {
        normalize_text(str(participant.get("chat_id", "")))
        for participant in get_ops_participant_contacts(entry)
        if normalize_text(str(participant.get("chat_id", "")))
    }


def get_ops_analysis_lines(raw_value: Any) -> list[str]:
    normalized_value = str(raw_value or "").replace("\r\n", "\n").replace("\r", "\n")
    return [normalize_text(line) for line in normalized_value.split("\n") if normalize_text(line)]


def normalize_plate_for_compare(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", normalize_text(str(value or "")).upper())


def build_compact_ops_plate_analysis(typed_plate: Any, raw_analysis: Any) -> str:
    lines = get_ops_analysis_lines(raw_analysis)
    if not lines:
        return "Belum dianalisa"

    status = lines[0].split("|", 1)[0].strip().upper()
    detected_plate = ""
    clarity = ""
    edit_status = ""
    for line in lines[1:]:
        lowered = line.lower()
        if lowered.startswith("plat ai:"):
            detected_plate = normalize_text(line.split(":", 1)[1]).upper()
        elif "plat" in lowered and ("terlihat" in lowered or "dipastikan" in lowered):
            clarity = line
        elif "edit" in lowered or "generate ai" in lowered:
            edit_status = line

    details: list[str] = []
    if detected_plate:
        typed_key = normalize_plate_for_compare(typed_plate)
        detected_key = normalize_plate_for_compare(detected_plate)
        if typed_key and typed_key == detected_key:
            details.append(f"{detected_plate} sesuai input")
        elif typed_key:
            details.append(f"AI membaca {detected_plate}, berbeda dari input")
        else:
            details.append(f"AI membaca {detected_plate}")
    if clarity:
        details.append(clarity)
    if edit_status:
        details.append(edit_status)
    if not details:
        details.append("Validasi visual belum menghasilkan detail yang pasti")

    status_label = status if status in {"PASS", "WARN", "FAIL"} else "WARN"
    return f"{status_label} | " + " | ".join(details[:3])


def build_ops_repeat_request_metrics(current_entry: dict[str, Any]) -> list[str]:
    current_entry = normalize_ops_entry(current_entry)
    current_plate = normalize_text(str(current_entry.get("plat", ""))).upper()
    current_odo = parse_positive_integer(str(current_entry.get("odo sebelum", "")))
    if not current_plate or current_odo is None:
        return ["• Perbandingan request sebelumnya: Plat atau ODO sekarang belum lengkap."]

    previous_entry = get_previous_completed_ops_by_plate(current_plate)
    if previous_entry is None:
        return ["• Perbandingan request sebelumnya: Belum ada request COMPLETED dengan plat yang sama."]

    previous_entry = normalize_ops_entry(previous_entry)
    previous_request_id = normalize_text(str(previous_entry.get("request id", ""))) or "-"
    previous_odo_after = parse_positive_integer(str(previous_entry.get("odo sesudah", "")))
    if previous_odo_after is None:
        return [f"• Perbandingan request sebelumnya: {previous_request_id} belum memiliki ODO sesudah yang valid."]

    distance = current_odo - previous_odo_after
    lines = [
        f"• Request sebelumnya: {previous_request_id}",
        f"• ODO H- → ODO H: {previous_odo_after} → {current_odo} = {distance:,} km".replace(",", "."),
    ]
    if distance < 0:
        lines.append(f"• GAP: ODO turun {abs(distance):,} km (TIDAK LAYAK, perlu verifikasi)".replace(",", "."))
        return lines

    previous_amounts = parse_nominal_detail(str(previous_entry.get("detail nominal", "")))
    previous_bbm_amount = int(previous_amounts.get("BBM", 0))
    if previous_bbm_amount <= 0:
        lines.append("• REQ H-: Tidak memiliki komponen BBM.")
        lines.append("• GAP: Belum dapat dinilai.")
        return lines

    vehicle_type = normalize_text(
        str(previous_entry.get("jenis", "") or current_entry.get("jenis", ""))
    ).upper()
    rule = OPS_KM_PER_LITER_RULES.get(vehicle_type)
    lines.append(f"• REQ H-: {format_rupiah(previous_bbm_amount)}")
    if not rule:
        lines.append(f"• Estimasi KM: Jenis kendaraan {vehicle_type or '-'} belum memiliki aturan konsumsi.")
        lines.append("• GAP: Belum dapat dinilai.")
        return lines

    liters = previous_bbm_amount / OPS_BBM_MAX_PRICE_PER_LITER
    estimated_distance = max(0, round(liters * rule["min"]))
    gap = estimated_distance - distance
    status = "LAYAK" if gap <= 0 else "TIDAK LAYAK"
    lines.append(
        f"• Estimasi KM dari REQ H-: {estimated_distance:,} km "
        f"(asumsi boros {rule['min']} km/l)".replace(",", ".")
    )
    lines.append(f"• GAP: {max(0, gap):,} km ({status})".replace(",", "."))
    return lines


def build_ops_next_odo_simulation(entry: dict[str, Any]) -> str:
    entry = normalize_ops_entry(entry)
    current_odo = parse_positive_integer(str(entry.get("odo sebelum", "")))
    approved_amount = parse_positive_integer(str(entry.get("nominal approved", "")))
    vehicle_type = normalize_text(str(entry.get("jenis", ""))).upper()
    rule = OPS_KM_PER_LITER_RULES.get(vehicle_type)
    if current_odo is None:
        return "ODO awal belum valid."
    if approved_amount is None:
        return "Nominal approved belum valid."
    if not rule:
        return f"Jenis {vehicle_type or '-'} belum punya simulasi konsumsi."

    liters = approved_amount / OPS_BBM_MAX_PRICE_PER_LITER
    min_distance = max(0, round(liters * rule["min"]))
    max_distance = max(0, round(liters * rule["max"]))
    min_next_odo = current_odo + min_distance
    max_next_odo = current_odo + max_distance
    return (
        f"{min_distance:,}-{max_distance:,} km; ODO berikutnya wajar "
        f"{min_next_odo:,}-{max_next_odo:,}"
    ).replace(",", ".")


def build_ops_accumulated_request_text(entry: dict[str, Any]) -> str:
    entry = normalize_ops_entry(entry)
    plate_key = normalize_plate_for_compare(str(entry.get("plat", "")))
    if not plate_key:
        return "Plat belum terbaca."

    try:
        headers, rows = get_sbb_headers_and_rows()
    except Exception as exc:
        logger.warning("Gagal menghitung akumulasi OPS", exc_info=exc)
        return "Riwayat belum bisa dibaca."

    total_amount = 0
    total_count = 0
    for row in rows[1:]:
        row_entry = normalize_ops_entry(dict(zip(headers, row)))
        if normalize_plate_for_compare(str(row_entry.get("plat", ""))) != plate_key:
            continue
        status = normalize_text(str(row_entry.get("status", ""))).upper()
        if status not in {"APPROVED", "COMPLETED", "DONE", "SELESAI"}:
            continue
        amount = parse_positive_integer(str(row_entry.get("nominal approved", "")))
        if amount is None:
            amount = parse_positive_integer(str(row_entry.get("nominal", "")))
        if amount is None:
            continue
        total_amount += amount
        total_count += 1

    if total_count <= 0:
        return "Belum ada riwayat approved untuk plat ini."
    return f"{format_rupiah(total_amount)} dari {total_count} request plat ini."


def build_ops_approval_summary_message(
    entry: dict[str, Any],
    *,
    approved_by: str = "",
) -> str:
    entry = normalize_ops_entry(entry)
    request_id = normalize_text(str(entry.get("request id", "")))
    nominal_req = parse_positive_integer(str(entry.get("nominal", ""))) or 0
    nominal_approved = parse_positive_integer(str(entry.get("nominal approved", ""))) or 0

    lines = [
        f"🆔 Request ID: {escape(format_display_value(request_id, 'Belum terbaca'))}",
        f"NAMA: {escape(format_display_value(entry.get('nama teknisi'), 'Tidak diketahui'))}",
        f"NIK: {escape(format_display_value(entry.get('nik'), '-'))}",
        f"PLAT: {escape(format_display_value(entry.get('plat'), '-'))}",
        f"NOMINAL REQ: {escape(format_rupiah(nominal_req))}" if nominal_req else "NOMINAL REQ: -",
        f"NOMINAL APPV: {escape(format_rupiah(nominal_approved))}" if nominal_approved else "NOMINAL APPV: -",
        f"SIMULASI ODO UNTUK REQ SELANJUTNYA: {escape(build_ops_next_odo_simulation(entry))}",
        f"AKUMULASI TOTAL REQ: {escape(build_ops_accumulated_request_text(entry))}",
    ]
    if approved_by:
        lines.append(f"APPROVAL BY: {escape(format_display_value(approved_by, '-'))}")
    lines.extend(
        [
            "",
            "📢 Status: APPROVED",
            "Dana operasional sudah di-approve.",
            "Setelah selesai, kirim /opsselesai untuk input ODO sesudah dan nota.",
        ]
    )
    return (
        f"{report_title('✅ REQUEST OPS DI-APPROVE')}\n\n"
        f"{REPORT_SEPARATOR}\n"
        + "\n".join(lines)
    )


OPS_NOTIFICATION_MESSAGE_IDS: dict[str, dict[str, int]] = {}
OPS_NOTIFICATION_MESSAGE_IDS_LOADED = False
OPS_NOTIFICATION_MESSAGE_IDS_PATH = Path(os.getenv("OPS_MESSAGE_REFS_PATH", "run/ops_message_refs.json"))


def load_ops_notification_message_ids_once() -> None:
    global OPS_NOTIFICATION_MESSAGE_IDS_LOADED
    if OPS_NOTIFICATION_MESSAGE_IDS_LOADED:
        return
    OPS_NOTIFICATION_MESSAGE_IDS_LOADED = True
    try:
        if not OPS_NOTIFICATION_MESSAGE_IDS_PATH.exists():
            return
        raw_data = json.loads(OPS_NOTIFICATION_MESSAGE_IDS_PATH.read_text(encoding="utf-8"))
        if not isinstance(raw_data, dict):
            return
        for request_id, chat_map in raw_data.items():
            if not isinstance(chat_map, dict):
                continue
            normalized_request_id = normalize_text(str(request_id)).upper()
            OPS_NOTIFICATION_MESSAGE_IDS[normalized_request_id] = {}
            for chat_id, message_id in chat_map.items():
                try:
                    OPS_NOTIFICATION_MESSAGE_IDS[normalized_request_id][normalize_text(str(chat_id))] = int(message_id)
                except (TypeError, ValueError):
                    continue
    except Exception as exc:
        logger.warning("Gagal membaca cache message OPS", exc_info=exc)


def save_ops_notification_message_ids() -> None:
    try:
        OPS_NOTIFICATION_MESSAGE_IDS_PATH.parent.mkdir(parents=True, exist_ok=True)
        OPS_NOTIFICATION_MESSAGE_IDS_PATH.write_text(
            json.dumps(OPS_NOTIFICATION_MESSAGE_IDS, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.warning("Gagal menyimpan cache message OPS", exc_info=exc)


def remember_ops_notification_message(entry: dict[str, Any], chat_id: str, message: Any) -> None:
    load_ops_notification_message_ids_once()
    request_id = normalize_text(str(entry.get("request id", ""))).upper()
    if not request_id or message is None:
        return
    message_id = getattr(message, "message_id", None)
    if not message_id:
        return
    OPS_NOTIFICATION_MESSAGE_IDS.setdefault(request_id, {})[normalize_text(str(chat_id))] = int(message_id)
    save_ops_notification_message_ids()


def get_ops_reply_message_id(entry: dict[str, Any], chat_id: str) -> int | None:
    load_ops_notification_message_ids_once()
    request_id = normalize_text(str(entry.get("request id", ""))).upper()
    if not request_id:
        return None
    return OPS_NOTIFICATION_MESSAGE_IDS.get(request_id, {}).get(normalize_text(str(chat_id)))


def should_reply_to_ops_request(title: str) -> bool:
    normalized_title = normalize_text(title).upper()
    return any(
        marker in normalized_title
        for marker in (
            "DI-APPROVE",
            "DITOLAK",
            "PENUTUPAN OPS",
        )
    )


async def send_ops_message_with_reply_fallback(
    bot_instance: Any,
    *,
    chat_id: str,
    text: str,
    entry: dict[str, Any],
    title: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> Any:
    reply_message_id = get_ops_reply_message_id(entry, chat_id) if should_reply_to_ops_request(title) else None
    try:
        return await bot_instance.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
            reply_to_message_id=reply_message_id,
        )
    except Exception:
        if not reply_message_id:
            raise
        logger.warning(
            "Gagal reply OPS %s ke chat %s, kirim ulang tanpa reply",
            normalize_text(str(entry.get("request id", ""))),
            chat_id,
            exc_info=True,
        )
        return await bot_instance.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
        )


def build_compact_ops_odo_analysis(sbb_data: dict[str, Any]) -> list[str]:
    analysis_lines = get_ops_analysis_lines(sbb_data.get("odo_sebelum_analysis"))
    metadata = "Tidak ditemukan"
    device = "Tidak terbaca"
    validation = ""
    for line in analysis_lines[1:]:
        lowered = line.lower()
        if lowered.startswith("metadata foto:"):
            metadata = normalize_text(line.split(":", 1)[1])
        elif "tanggal metadata" in lowered and metadata == "Tidak ditemukan":
            metadata = line
        elif lowered.startswith("hp "):
            device = normalize_text(line.split(",", 1)[0].removeprefix("HP "))
        elif "odo terlihat" in lowered or "odo sama" in lowered or "odo tidak sama" in lowered:
            validation = line

    result = [
        f"• Metadata: {metadata}",
        f"• Jenis HP: {device}",
    ]
    if validation:
        result.append(f"• Validasi foto: {validation}")
    result.extend(build_ops_repeat_request_metrics(sbb_data))
    return result


def build_compact_ops_combined_analysis(sbb_data: dict[str, Any]) -> str:
    plate_lines = get_ops_analysis_lines(sbb_data.get("plat_evident_analysis"))
    odo_lines = get_ops_analysis_lines(sbb_data.get("odo_sebelum_analysis"))

    plate_status = plate_lines[0].split("|", 1)[0].strip().upper() if plate_lines else "WARN"
    odo_status = odo_lines[0].split("|", 1)[0].strip().upper() if odo_lines else "WARN"
    plate_detail = "belum dapat dipastikan"
    odo_detail = "belum dapat dipastikan"
    edit_findings: list[str] = []

    for label, lines in (("Plat", plate_lines), ("ODO", odo_lines)):
        for line in lines[1:]:
            lowered = line.lower()
            if label == "Plat" and "plat" in lowered and ("terlihat" in lowered or "dipastikan" in lowered):
                plate_detail = line.replace("no plat ", "", 1)
            if label == "ODO" and (
                "odo sama" in lowered
                or "odo tidak sama" in lowered
                or "odo belum bisa" in lowered
                or "odo terlihat" in lowered
            ):
                odo_detail = line
            if "indikasi edit" in lowered or "generate ai" in lowered or "editor terdeteksi" in lowered:
                edit_findings.append(f"{label}: {line}")

    edit_summary = "tidak terdeteksi editan"
    if edit_findings:
        edit_summary = " | ".join(edit_findings)
    return (
        f"Plat {plate_status}: {plate_detail}; "
        f"ODO {odo_status}: {odo_detail}; "
        f"Edit: {edit_summary}"
    )


def summarize_ops_device_text(entry: dict[str, Any]) -> str:
    entry = normalize_ops_entry(entry)
    devices: list[str] = []
    for key in ("plat evident analysis", "odo sebelum analysis", "odo sesudah analysis"):
        for line in get_ops_analysis_lines(entry.get(key))[1:]:
            if line.lower().startswith("hp "):
                device = normalize_text(line.split(",", 1)[0].removeprefix("HP "))
                if device and device.lower() not in {"tidak terbaca", "tidak ditemukan"}:
                    devices.append(device)
                break
    unique_devices = list(dict.fromkeys(devices))
    if unique_devices:
        return " | ".join(unique_devices[:2])
    return "tidak terbaca"


def summarize_ops_gps_text(entry: dict[str, Any]) -> str:
    entry = normalize_ops_entry(entry)
    values: list[str] = []
    for key in ("plat evident analysis", "odo sebelum analysis", "odo sesudah analysis"):
        for line in get_ops_analysis_lines(entry.get(key))[1:]:
            gps_match = re.search(r"\bGPS\s+(.+)$", line, re.IGNORECASE)
            if gps_match:
                values.append(normalize_text(gps_match.group(1)))
                break
    if any(value and "tidak ditemukan" not in value.lower() for value in values):
        return "ditemukan"
    return "tidak ditemukan; posisi HP harus hidup lokasi"


def summarize_ops_edit_text(entry: dict[str, Any]) -> str:
    entry = normalize_ops_entry(entry)
    findings: list[str] = []
    for label, key in (
        ("Plat", "plat evident analysis"),
        ("ODO", "odo sebelum analysis"),
        ("ODO sesudah", "odo sesudah analysis"),
    ):
        for line in get_ops_analysis_lines(entry.get(key))[1:]:
            lowered = line.lower()
            if "tidak terdeteksi" in lowered or "tidak ada area edit" in lowered:
                continue
            if lowered.startswith("edit detail:") and "tidak ada area edit" not in lowered:
                findings.append(f"{label}: {line}")
                break
            if "indikasi edit" in lowered or "generate ai" in lowered or "editor terdeteksi" in lowered:
                findings.append(f"{label}: {line}")
                break
    if findings:
        return " | ".join(findings[:2])
    return "tidak terdeteksi editan"


def summarize_ops_plate_match_text(entry: dict[str, Any]) -> str:
    entry = normalize_ops_entry(entry)
    typed_plate = normalize_text(str(entry.get("plat", ""))).upper()
    lines = get_ops_analysis_lines(entry.get("plat evident analysis"))
    if not lines:
        return "belum dianalisa"

    detected_plate = ""
    for line in lines[1:]:
        lowered = line.lower()
        if lowered.startswith("plat ai:"):
            detected_plate = normalize_text(line.split(":", 1)[1]).upper()
            continue
        if "belum bisa dipastikan" in lowered:
            return "belum bisa dipastikan dengan AI"
        if "tidak sama" in lowered or "berbeda" in lowered:
            return "tidak sesuai dengan input, perlu cek manual"
        if "sama dengan input" in lowered or "sesuai input" in lowered:
            return "sesuai dengan input plat"

    if detected_plate:
        if normalize_plate_for_compare(detected_plate) == normalize_plate_for_compare(typed_plate):
            return "sesuai dengan input plat"
        return f"AI membaca {detected_plate}, berbeda dari input"
    status = lines[0].split("|", 1)[0].strip().upper()
    if status == "PASS":
        return "sesuai dengan input plat"
    return "belum bisa dipastikan dengan AI"


def summarize_ops_odo_match_text(entry: dict[str, Any]) -> str:
    entry = normalize_ops_entry(entry)
    lines = get_ops_analysis_lines(entry.get("odo sebelum analysis"))
    if not lines:
        return "belum dianalisa"
    for line in lines[1:]:
        lowered = line.lower()
        if "odo sama" in lowered or "sesuai" in lowered:
            return "sesuai dengan input ODO"
        if "odo tidak sama" in lowered or "berbeda" in lowered:
            return "tidak sesuai dengan input, perlu cek manual"
        if "odo belum bisa" in lowered:
            return "belum bisa dibandingkan dengan input"
        if "odo tidak terlihat" in lowered or "odo belum terlihat" in lowered:
            return "ODO tidak terlihat jelas"
    status = lines[0].split("|", 1)[0].strip().upper()
    if status == "PASS":
        return "sesuai dengan input ODO"
    return "belum bisa dibandingkan dengan input"


def build_ops_short_evidence_lines(entry: dict[str, Any]) -> list[str]:
    entry = normalize_ops_entry(entry)
    return [
        "",
        f"Jenis HP: {escape(summarize_ops_device_text(entry))}",
        f"🚘 Plat: {escape(format_display_value(entry.get('plat'), 'Belum diisi'))}",
        f"Plat: {escape(summarize_ops_plate_match_text(entry))}",
        f"📟 ODO sebelum: {escape(format_display_value(entry.get('odo sebelum'), 'Belum diisi'))}",
        f"ODO: {escape(summarize_ops_odo_match_text(entry))}",
        f"GPS: {escape(summarize_ops_gps_text(entry))}",
        f"Edit foto: {escape(summarize_ops_edit_text(entry))}",
    ]


def build_ops_request_summary_message(
    entry: dict[str, Any],
    *,
    repeat_request_relevance_text: str = "",
    status_text: str = "PENDING",
) -> str:
    entry = normalize_ops_entry(entry)
    request_id = normalize_text(str(entry.get("request id", "")))
    validation_badge, _ = build_ops_validation_summary(entry)
    keperluan_amounts = parse_nominal_detail(str(entry.get("detail nominal", "")))
    if not keperluan_amounts and entry.get("nominal"):
        keperluan = normalize_text(str(entry.get("keperluan", ""))).upper() or "OPS"
        nominal = parse_positive_integer(str(entry.get("nominal", ""))) or 0
        if nominal:
            keperluan_amounts = {keperluan: nominal}
    nominal_detail_text = build_nominal_detail_rupiah_text(keperluan_amounts)
    total_nominal = get_total_nominal_from_amounts(keperluan_amounts) or (parse_positive_integer(str(entry.get("nominal", ""))) or 0)

    lines = [
        f"🆔 Request ID: {escape(format_display_value(request_id, 'Belum terbaca'))}",
        f"👤 Pengaju: {escape(build_ops_requester_identity(entry))}",
        f"👥 Nama teknisi: {escape(format_display_value(entry.get('nama teknisi'), 'Tidak diketahui'))}",
        f"🧾 Keperluan: {escape(format_display_value(entry.get('keperluan'), 'Belum diisi'))}",
        f"💰 Nominal total: {escape(format_rupiah(total_nominal))}" if total_nominal else "💰 Nominal total: Belum diisi",
        f"💸 Rincian nominal: {escape(nominal_detail_text)}" if nominal_detail_text else "💸 Rincian nominal: Belum diisi",
        f"🎯 Tujuan: {escape(format_display_value(entry.get('tujuan'), 'Belum diisi'))}",
        f"🏍️ Jenis: {escape(format_display_value(entry.get('jenis'), 'Belum dipilih'))}",
        f"🧪 Validasi eviden: {escape(validation_badge)}",
    ]
    lines.extend(build_ops_short_evidence_lines(entry))
    lines.extend(
        [
            f"🏦 Metode: {escape(format_display_value(entry.get('metode'), 'Belum dipilih'))}",
            f"💳 No Rek: {escape(format_display_value(entry.get('no rek'), 'Belum diisi'))}",
            "",
            f"📢 Status: {escape(format_display_value(status_text, 'PENDING'))}",
        ]
    )
    if repeat_request_relevance_text:
        lines.extend(
            [
                "",
                REPORT_SEPARATOR,
                "RELEVANSI OPS ULANG",
                escape(repeat_request_relevance_text),
            ]
        )
    return (
        f"{report_title('🧾 REQUEST OPS BARU')}\n\n"
        f"{REPORT_SEPARATOR}\n"
        + "\n".join(lines)
    )


def get_previous_completed_ops_by_plate(plate: str, exclude_request_id: str = "") -> dict[str, Any] | None:
    normalized_plate = normalize_text(plate).upper()
    if not normalized_plate:
        return None

    headers, all_rows = get_sbb_headers_and_rows()
    request_id_column = find_form_column_index(headers, "request id", "id request", "id")
    plate_column = find_form_column_index(headers, "plat", "plate", "nopol", "plat nomor")
    odo_after_column = find_form_column_index(headers, "odo sesudah", "odo after")
    status_column = find_form_column_index(headers, "status")
    if None in {request_id_column, plate_column, odo_after_column, status_column}:
        return None

    for row in reversed(all_rows[1:]):
        existing_request_id = row[request_id_column - 1].strip() if len(row) >= request_id_column else ""
        existing_plate = row[plate_column - 1].strip().upper() if len(row) >= plate_column else ""
        existing_status = row[status_column - 1].strip().upper() if len(row) >= status_column else ""
        existing_odo_after = row[odo_after_column - 1].strip() if len(row) >= odo_after_column else ""
        if exclude_request_id and normalize_text(existing_request_id).upper() == normalize_text(exclude_request_id).upper():
            continue
        if existing_plate != normalized_plate:
            continue
        if existing_status != "COMPLETED":
            continue
        if parse_positive_integer(existing_odo_after) is None:
            continue

        entry: dict[str, Any] = {}
        for index, header in enumerate(headers, start=1):
            entry[header.strip().lower()] = row[index - 1].strip() if len(row) >= index else ""
        return entry
    return None


def build_ops_odo_comparison_text(current_entry: dict[str, Any]) -> str:
    current_entry = normalize_ops_entry(current_entry)
    current_plate = current_entry.get("plat", "")
    current_request_id = current_entry.get("request id", "")
    current_odo_after = parse_positive_integer(current_entry.get("odo sesudah", ""))
    previous_entry = get_previous_completed_ops_by_plate(current_plate, exclude_request_id=current_request_id)
    if previous_entry is None or current_odo_after is None:
        return "Belum ada histori OPS selesai sebelumnya dengan plat yang sama."

    previous_odo_after = parse_positive_integer(previous_entry.get("odo sesudah", ""))
    if previous_odo_after is None:
        return "Histori ODO sebelumnya belum valid."

    delta = current_odo_after - previous_odo_after
    delta_text = f"{delta:,} km".replace(",", ".") if delta >= 0 else f"-{abs(delta):,} km".replace(",", ".")
    return (
        f"OPS sebelumnya: {escape(previous_entry.get('request id', '-'))}\n"
        f"ODO sesudah sebelumnya: {escape(str(previous_odo_after))}\n"
        f"ODO sesudah sekarang: {escape(str(current_odo_after))}\n"
        f"Selisih: {escape(delta_text)}"
    )


def build_ops_repeat_request_relevance_text(current_entry: dict[str, Any]) -> str:
    current_entry = normalize_ops_entry(current_entry)
    current_plate = normalize_text(str(current_entry.get("plat", ""))).upper()
    current_odo_before = parse_positive_integer(str(current_entry.get("odo sebelum", "")))
    if not current_plate:
        return "Plat belum tersedia untuk analisa histori OPS."
    if current_odo_before is None:
        return "ODO sebelum belum tersedia untuk analisa histori OPS."

    previous_entry = get_previous_completed_ops_by_plate(current_plate)
    if previous_entry is None:
        return "Belum ada histori OPS selesai sebelumnya dengan plat yang sama."

    previous_request_id = normalize_text(str(previous_entry.get("request id", "")))
    previous_odo_before = parse_positive_integer(str(previous_entry.get("odo sebelum", "")))
    previous_odo_after = parse_positive_integer(str(previous_entry.get("odo sesudah", "")))
    previous_detail_nominal = normalize_text(str(previous_entry.get("detail nominal", "")))
    previous_amounts = parse_nominal_detail(previous_detail_nominal)
    previous_bbm_amount = int(previous_amounts.get("BBM", 0))

    if previous_odo_after is None:
        return f"Histori OPS {previous_request_id or '-'} belum punya ODO sesudah yang valid."

    delta_since_last = current_odo_before - previous_odo_after
    delta_text = f"{delta_since_last:,} km".replace(",", ".")
    lines = [
        f"OPS sebelumnya: {previous_request_id or '-'}",
        f"ODO sesudah terakhir: {previous_odo_after}",
        f"ODO sebelum sekarang: {current_odo_before}",
        f"Selisih sejak OPS terakhir: {delta_text}",
    ]

    if delta_since_last < 0:
        lines.append("Status relevansi: FAIL - ODO sekarang lebih kecil dari ODO sesudah OPS sebelumnya.")
        return "\n".join(lines)

    if previous_odo_before is not None and previous_bbm_amount > 0:
        previous_status, previous_plausibility = build_ops_distance_plausibility_text(
            str(previous_entry.get("jenis", "")),
            previous_odo_before,
            previous_odo_after,
            previous_detail_nominal,
        )
        lines.append(
            "Histori BBM sebelumnya: "
            f"{format_rupiah(previous_bbm_amount)} untuk jarak {(previous_odo_after - previous_odo_before):,} km".replace(",", ".")
        )
        lines.append(f"Analisa histori: {previous_status} - {previous_plausibility}")

        if delta_since_last <= 10:
            lines.append("Status relevansi: FAIL - Jarak setelah OPS terakhir masih sangat kecil untuk mengajukan ulang.")
        elif delta_since_last <= 30:
            lines.append("Status relevansi: WARN - Jarak setelah OPS terakhir masih relatif dekat, perlu verifikasi tambahan.")
        else:
            lines.append("Status relevansi: PASS - Permintaan ulang lebih masuk akal dilihat dari pergerakan kilometer.")
        base_text = "\n".join(lines)
        ai_assessment = build_ops_repeat_request_ai_assessment(current_entry, previous_entry, base_text)
        if ai_assessment:
            base_text += f"\nAnalisa AI: {ai_assessment}"
        return base_text

    if delta_since_last <= 10:
        lines.append("Status relevansi: FAIL - Jarak setelah OPS terakhir masih sangat kecil.")
    elif delta_since_last <= 30:
        lines.append("Status relevansi: WARN - Jarak setelah OPS terakhir masih relatif dekat.")
    else:
        lines.append("Status relevansi: PASS - Ada pergerakan kilometer yang cukup sejak OPS terakhir.")
    base_text = "\n".join(lines)
    ai_assessment = build_ops_repeat_request_ai_assessment(current_entry, previous_entry, base_text)
    if ai_assessment:
        base_text += f"\nAnalisa AI: {ai_assessment}"
    return base_text


def build_ops_repeat_request_ai_assessment(
    current_entry: dict[str, Any],
    previous_entry: dict[str, Any],
    heuristic_text: str,
) -> str:
    current_entry = normalize_ops_entry(current_entry)
    previous_entry = normalize_ops_entry(previous_entry)
    provider = get_live_ai_provider()
    if not provider:
        return ""

    context_text = (
        f"OPS sekarang:\n"
        f"- plat: {current_entry.get('plat', '')}\n"
        f"- jenis: {current_entry.get('jenis', '')}\n"
        f"- odo sebelum sekarang: {current_entry.get('odo sebelum', '')}\n"
        f"- detail nominal sekarang: {current_entry.get('detail nominal', '')}\n"
        f"\nOPS sebelumnya:\n"
        f"- request id: {previous_entry.get('request id', '')}\n"
        f"- odo sebelum: {previous_entry.get('odo sebelum', '')}\n"
        f"- odo sesudah: {previous_entry.get('odo sesudah', '')}\n"
        f"- detail nominal: {previous_entry.get('detail nominal', '')}\n"
        f"\nAnalisa rule:\n{heuristic_text}"
    )
    question = (
        "Beri satu kesimpulan singkat dalam bahasa Indonesia apakah permintaan OPS ulang ini masih relevan. "
        "Fokus pada BBM, jarak, dan histori odometer. Jangan buat angka baru."
    )
    try:
        if provider == "ollama":
            answer = call_ollama_live_ai(question, context_text, conversation_key=None)
        else:
            answer = call_openai_live_ai(question, context_text, conversation_key=None)
        return normalize_text(answer).replace("\n", " ")[:280]
    except Exception:
        return ""


def update_sbb_row_fields(request_id: str, updates: dict[str, str]) -> bool:
    saved_db = False
    if db_write_available():
        try:
            saved_db = postgres_store.update_ops_request_fields(request_id, updates)
            if saved_db:
                try:
                    postgres_store.insert_ops_request_event(
                        request_id,
                        "UPDATE",
                        {"updates": updates, "detail": ", ".join(updates.keys())},
                    )
                except Exception:
                    logger.debug("Gagal mencatat event OPS PostgreSQL ArenHost", exc_info=True)
        except Exception as exc:
            mark_db_write_error(exc, "Update OPS PostgreSQL ArenHost")
            logger.warning("Gagal update OPS di PostgreSQL ArenHost, fallback Sheets bila tersedia", exc_info=exc)

    if saved_db and not OPS_GSHEET_WRITE_BACKUP_ENABLED:
        return True

    if not GSHEET_READ_FALLBACK_ENABLED and not OPS_GSHEET_WRITE_BACKUP_ENABLED:
        return saved_db

    headers, all_rows = get_sbb_headers_and_rows_from_sheet()
    row_index = find_sbb_row_index_by_request_id(request_id, headers, all_rows)
    if row_index is None:
        return False

    batch_updates: list[dict[str, Any]] = []
    for header_name, value in updates.items():
        column_index = find_form_column_index(headers, header_name)
        if column_index is None:
            continue
        batch_updates.append(
            {
                "range": rowcol_to_a1(row_index, column_index),
                "values": [[value]],
            }
        )

    if batch_updates:
        sbb_sheet_call("batch_update", batch_updates)
    return True


def get_sbb_pending_completion_entries(chat_id: str) -> list[dict[str, Any]]:
    headers, all_rows = get_sbb_headers_and_rows()
    status_column = find_form_column_index(headers, "status")
    if status_column is None:
        return []

    entries: list[dict[str, Any]] = []
    for row_index, row in enumerate(all_rows[1:], start=2):
        status = row[status_column - 1].strip().upper() if len(row) >= status_column else ""
        entry: dict[str, Any] = {"row_index": row_index}
        for index, header in enumerate(headers, start=1):
            entry[header.strip().lower()] = row[index - 1].strip() if len(row) >= index else ""
        if str(chat_id).strip() not in get_ops_allowed_chat_ids(entry) or status != "APPROVED":
            continue
        entries.append(entry)
    return entries


def build_sbb_pending_completion_message(entries: list[dict[str, Any]]) -> str:
    if not entries:
        return (
            f"{report_title('🧾 PENUTUPAN OPS')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "Belum ada request OPS berstatus APPROVED yang menunggu ODO sesudah dan nota."
        )

    sections: list[str] = []
    for index, entry in enumerate(entries[:10], start=1):
        body = "\n".join(
            [
                f"🆔 Request ID: {escape(format_display_value(entry.get('request id')))}",
                f"👥 Nama: {escape(format_display_value(entry.get('nama teknisi'), 'Nama belum terbaca'))}",
                f"🧾 Keperluan: {escape(format_display_value(entry.get('keperluan'), 'Belum tercatat'))}",
                f"💰 Approved: {escape(format_rupiah(entry.get('nominal approved', '0')))}" if entry.get("nominal approved") else "💰 Approved: -",
                f"📌 Status: {escape(format_display_value(entry.get('status'), 'Belum tercatat'))}",
            ]
        )
        sections.append(report_section(f"REQUEST {index}", body))
    return f"{report_title('🧾 PENUTUPAN OPS')}\n\n" + "\n\n".join(sections)


def build_sbb_profile_summary(selected_names: list[str]) -> dict[str, str]:
    niks: list[str] = []
    stos: list[str] = []
    service_areas: list[str] = []
    real_jobs: list[str] = []

    for nama in selected_names:
        profile = get_teknisi_profile(nama)
        if profile.get("nik"):
            niks.append(profile["nik"])
        if profile.get("sto"):
            stos.append(profile["sto"])
        if profile.get("service_area"):
            service_areas.append(profile["service_area"])
        if profile.get("real_job"):
            real_jobs.append(profile["real_job"])

    unique_join = lambda values: " | ".join(dict.fromkeys([normalize_text(value) for value in values if value]))
    return {
        "nik": unique_join(niks),
        "sto": unique_join(stos),
        "service_area": unique_join(service_areas),
        "job_id_real": unique_join(real_jobs),
    }


def initialize_sbb_request_data(
    context: ContextTypes.DEFAULT_TYPE,
    requester_chat_id: str,
    requester_username: str,
    requester_full_name: str,
    initial_names: list[str] | None = None,
) -> dict[str, Any]:
    sbb_data = context.user_data.setdefault("sbb_data", {})
    sbb_data.clear()
    sbb_data["selected_names"] = list(initial_names or [])
    sbb_data["selected_keperluan"] = []
    sbb_data["keperluan_amounts"] = {}
    sbb_data["keperluan_detail"] = ""
    sbb_data["requester_chat_id"] = requester_chat_id
    sbb_data["requester_username"] = requester_username.lstrip("@")
    sbb_data["requester_full_name"] = requester_full_name
    return sbb_data


def build_sbb_summary_text(sbb_data: dict[str, Any], *, compact_for_approval: bool = False) -> str:
    selected_names = list(sbb_data.get("selected_names", []))
    if not selected_names and sbb_data.get("nama_teknisi"):
        selected_names = [normalize_text(item) for item in str(sbb_data.get("nama_teknisi", "")).split("|") if normalize_text(item)]

    selected_keperluan = list(sbb_data.get("selected_keperluan", []))
    if not selected_keperluan and sbb_data.get("keperluan"):
        selected_keperluan = [normalize_text(item).upper() for item in str(sbb_data.get("keperluan", "")).split(",") if normalize_text(item)]

    profile_summary = build_sbb_profile_summary(selected_names)
    if not profile_summary.get("nik"):
        profile_summary["nik"] = normalize_text(str(sbb_data.get("nik", "")))
    if not profile_summary.get("sto"):
        profile_summary["sto"] = normalize_text(str(sbb_data.get("sto", "")))
    if not profile_summary.get("service_area"):
        profile_summary["service_area"] = normalize_text(str(sbb_data.get("service_area", "")))

    other_detail = sbb_data.get("keperluan_detail", "") or sbb_data.get("detail_keperluan", "")
    keperluan_amounts = sbb_data.get("keperluan_amounts", {})
    if not keperluan_amounts:
        keperluan_amounts = parse_nominal_detail(str(sbb_data.get("detail_nominal", "")))
    nominal_detail_text = (
        build_nominal_detail_rupiah_text(keperluan_amounts, other_detail)
        if compact_for_approval
        else build_nominal_detail_text(keperluan_amounts, other_detail)
    )
    total_nominal = get_total_nominal_from_amounts(keperluan_amounts) or (parse_positive_integer(str(sbb_data.get("nominal", ""))) or 0)
    keperluan_text = ", ".join(selected_keperluan)
    if "LAINNYA" in selected_keperluan and other_detail:
        keperluan_text = keperluan_text.replace("LAINNYA", f"LAINNYA ({other_detail})")

    combined_analysis = build_compact_ops_combined_analysis(sbb_data)
    lines = [
        f"👥 Nama: {escape(format_display_value(' | '.join(selected_names), sbb_data.get('requester_full_name', 'Belum terhubung')))}",
        f"🆔 NIK: {escape(format_display_value(profile_summary.get('nik'), 'Tidak ditemukan di DATA'))}",
        f"🧾 Keperluan: {escape(format_display_value(keperluan_text, 'Belum dipilih'))}",
        f"📝 Detail keperluan: {escape(format_display_value(other_detail, 'Tidak ada detail tambahan'))}" if "LAINNYA" in selected_keperluan else "",
        f"💰 Nominal total: {escape(format_rupiah(total_nominal))}" if total_nominal else "💰 Nominal total: Belum diisi",
        f"💸 Rincian nominal: {escape(nominal_detail_text)}" if nominal_detail_text else "💸 Rincian nominal: Belum diisi",
        f"🎯 Tujuan: {escape(format_display_value(sbb_data.get('tujuan'), 'Belum diisi'))}",
        f"🚘 Plat: {escape(format_display_value(sbb_data.get('plat'), 'Belum diisi'))}" if not compact_for_approval else "",
        f"🏍️ Jenis: {escape(format_display_value(sbb_data.get('jenis'), 'Belum dipilih'))}",
        f"📟 ODO sebelum: {escape(format_display_value(sbb_data.get('odo_sebelum'), 'Belum diisi'))}" if not compact_for_approval else "",
        "" if not compact_for_approval else "",
        f"🧪 Analisa plat & ODO: {escape(combined_analysis)}" if not compact_for_approval else "",
        OPS_DETAIL_SEPARATOR,
        f"🏦 Metode: {escape(format_display_value(sbb_data.get('metode'), 'Belum dipilih'))}",
        f"💳 No Rek: {escape(format_display_value(sbb_data.get('no_rek'), 'Belum diisi'))}",
        f"🏢 STO: {escape(format_display_value(profile_summary.get('sto'), 'Tidak ditemukan di DATA'))}",
        f"🗺️ Service Area: {escape(format_display_value(profile_summary.get('service_area'), 'Tidak ditemukan di DATA'))}",
        f"📎 Evident ODO sesudah: {escape(format_display_value(get_attachment_display_name(sbb_data.get('odo_sesudah_evident_name') or sbb_data.get('odo_sesudah_evident')), 'Belum diupload'))}" if sbb_data.get("odo_sesudah") or sbb_data.get("odo_sesudah_evident") else "",
        format_ops_analysis_block(
            "🧠 Analisa ODO sesudah",
            sbb_data.get("odo_sesudah_analysis"),
        ) if sbb_data.get("odo_sesudah") or sbb_data.get("odo_sesudah_analysis") else "",
    ]
    return "\n".join([line for line in lines if line])


def build_sbb_request_message(sbb_data: dict[str, Any], request_id: str = "") -> str:
    title = "🧾 FORM OPS OPERASIONAL"
    if request_id:
        title = f"✅ OPS BERHASIL DIKIRIM ({request_id})"
    return (
        f"{report_title(title)}\n\n"
        f"{report_section('RINGKASAN REQUEST OPS', build_sbb_summary_text(sbb_data))}"
    )


def get_ops_report_targets() -> list[dict[str, Any]]:
    targets: dict[str, dict[str, Any]] = {}
    for chat_id in OPS_FULL_REPORT_CHAT_IDS:
        targets[chat_id] = {"chat_id": chat_id, "include_bukti_tf": True}
    for chat_id in OPS_LIMITED_REPORT_CHAT_IDS:
        existing = targets.get(chat_id)
        if existing is not None:
            existing["include_bukti_tf"] = True
        else:
            targets[chat_id] = {"chat_id": chat_id, "include_bukti_tf": False}
    return list(targets.values())


def build_ops_requester_identity(entry: dict[str, Any]) -> str:
    entry = normalize_ops_entry(entry)
    requester_name = format_display_value(entry.get("requester full name"), "Tidak diketahui")
    requester_username = normalize_text(str(entry.get("requester username", "")).lstrip("@"))
    if requester_username:
        return f"{requester_name} @{requester_username}"
    return requester_name


def build_sbb_requester_label(sbb_data: dict[str, Any]) -> str:
    requester_name = format_display_value(sbb_data.get("requester_full_name"), "Tidak diketahui")
    requester_username = normalize_text(str(sbb_data.get("requester_username", "")).lstrip("@"))
    if requester_username:
        return f"{requester_name} @{requester_username}"
    return requester_name


def format_ops_analysis_block(
    label: str,
    raw_value: Any,
    *,
    default_text: str = "Belum dianalisa",
    add_separator: bool = False,
) -> str:
    normalized_value = str(raw_value or "").replace("\r\n", "\n").replace("\r", "\n")
    parts = [line.strip() for line in normalized_value.split("\n") if line.strip()]
    if not parts:
        parts = [default_text]

    formatted_lines = [f"{label}: {escape(parts[0])}"]
    formatted_lines.extend(escape(line) for line in parts[1:])
    if add_separator:
        formatted_lines.append(OPS_DETAIL_SEPARATOR)
    return "\n".join(formatted_lines)


def build_ops_distribution_message(
    title: str,
    entry: dict[str, Any],
    extra_lines: list[str] | None = None,
) -> str:
    entry = normalize_ops_entry(entry)
    request_id = normalize_text(str(entry.get("request id", "")))
    validation_badge, validation_highlights = build_ops_validation_summary(entry)
    keperluan_amounts = parse_nominal_detail(str(entry.get("detail nominal", "")))
    if not keperluan_amounts and entry.get("nominal"):
        keperluan = normalize_text(str(entry.get("keperluan", ""))).upper() or "OPS"
        nominal = parse_positive_integer(str(entry.get("nominal", ""))) or 0
        if nominal:
            keperluan_amounts = {keperluan: nominal}
    nominal_detail_text = build_nominal_detail_rupiah_text(keperluan_amounts)
    total_nominal = get_total_nominal_from_amounts(keperluan_amounts) or (parse_positive_integer(str(entry.get("nominal", ""))) or 0)

    status_line = "📢 Status: PENDING"
    relevance_section = ""
    if extra_lines:
        for raw_line in extra_lines:
            line = normalize_text(str(raw_line))
            if line.startswith("📢 Status:") or line.startswith("📌 Status:"):
                status_line = line.replace("📌", "📢", 1)
            elif "RELEVANSI OPS ULANG" in line:
                relevance_section = str(raw_line)

    lines = [
        f"🆔 Request ID: {escape(format_display_value(request_id, 'Belum terbaca'))}",
        f"👤 Pengaju: {escape(build_ops_requester_identity(entry))}",
        f"👥 Nama teknisi: {escape(format_display_value(entry.get('nama teknisi'), 'Tidak diketahui'))}",
        f"🧾 Keperluan: {escape(format_display_value(entry.get('keperluan'), 'Belum diisi'))}",
        f"💰 Nominal total: {escape(format_rupiah(total_nominal))}" if total_nominal else "💰 Nominal total: Belum diisi",
        f"💸 Rincian nominal: {escape(nominal_detail_text)}" if nominal_detail_text else "💸 Rincian nominal: Belum diisi",
        f"🎯 Tujuan: {escape(format_display_value(entry.get('tujuan'), 'Belum diisi'))}",
        f"🏍️ Jenis: {escape(format_display_value(entry.get('jenis'), 'Belum dipilih'))}",
        f"🧪 Validasi eviden: {escape(validation_badge)}",
    ]
    lines.extend(build_ops_short_evidence_lines(entry))
    lines.extend(
        [
            f"🏦 Metode: {escape(format_display_value(entry.get('metode'), 'Belum dipilih'))}",
            f"💳 No Rek: {escape(format_display_value(entry.get('no rek'), 'Belum diisi'))}",
            "",
            escape(status_line),
        ]
    )
    if relevance_section:
        lines.extend(["", relevance_section])
    return (
        f"{report_title(title)}\n\n"
        f"{REPORT_SEPARATOR}\n"
        + "\n".join(lines)
    )


async def send_ops_attachment_to_chat(
    bot_instance: Any,
    chat_id: str,
    file_path: str,
    caption: str,
) -> bool:
    normalized_path = normalize_text(file_path)
    if not normalized_path:
        return False

    target_path = Path(normalized_path)
    if not target_path.exists() or not target_path.is_file():
        logger.warning("Lampiran OPS tidak ditemukan untuk chat %s: %s", chat_id, normalized_path)
        return False

    suffix = target_path.suffix.lower()
    is_image = suffix in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
    try:
        with target_path.open("rb") as handle:
            if is_image:
                await bot_instance.send_photo(
                    chat_id=chat_id,
                    photo=handle,
                    caption=caption,
                    parse_mode="HTML",
                )
            else:
                await bot_instance.send_document(
                    chat_id=chat_id,
                    document=handle,
                    caption=caption,
                    parse_mode="HTML",
                )
        return True
    except Exception as exc:
        logger.warning("Gagal mengirim lampiran OPS ke %s", chat_id, exc_info=exc)
        return False


async def notify_owner_plate_reupload(
    bot_instance: Any,
    sbb_data: dict[str, Any],
) -> None:
    owner_chat_id = get_primary_owner_chat_id()
    requester_chat_id = normalize_text(str(sbb_data.get("requester_chat_id", "")))
    previous_file_path = normalize_text(str(sbb_data.get("plat_evident", "")))
    if not owner_chat_id or not previous_file_path or requester_chat_id == owner_chat_id:
        return

    request_id = normalize_text(str(sbb_data.get("preview_request_id", ""))) or "OPS-PREVIEW"
    caption = (
        f"{report_title('📎 FOTO PLAT DIGANTI OLEH TEKNISI')}\n\n"
        f"🆔 Request Preview: {escape(request_id)}\n"
        f"👤 Pengaju: {escape(build_sbb_requester_label(sbb_data))}\n"
        f"🚘 Plat: {escape(format_display_value(sbb_data.get('plat'), 'Belum diisi'))}\n"
        f"🧪 Analisa sebelumnya:\n{escape(format_display_value(sbb_data.get('plat_evident_analysis'), 'Belum dianalisa'))}"
    )
    await send_ops_attachment_to_chat(
        bot_instance,
        owner_chat_id,
        previous_file_path,
        caption,
    )


async def notify_owner_odo_before_reupload(
    bot_instance: Any,
    sbb_data: dict[str, Any],
) -> None:
    owner_chat_id = get_primary_owner_chat_id()
    requester_chat_id = normalize_text(str(sbb_data.get("requester_chat_id", "")))
    previous_file_path = normalize_text(str(sbb_data.get("odo_sebelum_evident", "")))
    if not owner_chat_id or not previous_file_path or requester_chat_id == owner_chat_id:
        return

    request_id = normalize_text(str(sbb_data.get("preview_request_id", ""))) or "OPS-PREVIEW"
    caption = (
        f"{report_title('📎 FOTO ODO SEBELUM DIGANTI OLEH TEKNISI')}\n\n"
        f"🆔 Request Preview: {escape(request_id)}\n"
        f"👤 Pengaju: {escape(build_sbb_requester_label(sbb_data))}\n"
        f"🚘 Plat: {escape(format_display_value(sbb_data.get('plat'), 'Belum diisi'))}\n"
        f"📟 ODO input: {escape(format_display_value(sbb_data.get('odo_sebelum'), 'Belum diisi'))}\n"
        f"🧠 Analisa sebelumnya:\n{escape(format_display_value(sbb_data.get('odo_sebelum_analysis'), 'Belum dianalisa'))}"
    )
    await send_ops_attachment_to_chat(
        bot_instance,
        owner_chat_id,
        previous_file_path,
        caption,
    )


async def send_ops_notifications_to_targets(
    bot_instance: Any,
    title: str,
    entry: dict[str, Any],
    *,
    extra_lines: list[str] | None = None,
    message_text_override: str | None = None,
    include_plat_evident: bool = True,
    include_odo_before_evident: bool = False,
    include_bukti_tf_for_full_targets: bool = False,
) -> None:
    entry = normalize_ops_entry(entry)
    message_text = message_text_override or build_ops_distribution_message(title, entry, extra_lines=extra_lines)
    request_id = normalize_text(str(entry.get("request id", "")))
    plat_evident_path = normalize_text(str(entry.get("plat evident", "")))
    odo_before_path = normalize_text(str(entry.get("odo sebelum evident", "")))
    bukti_tf_path = normalize_text(str(entry.get("bukti tf", "")))

    for target in get_ops_report_targets():
        chat_id = target["chat_id"]
        try:
            sent_message = await send_ops_message_with_reply_fallback(
                bot_instance,
                chat_id=chat_id,
                text=message_text,
                entry=entry,
                title=title,
            )
            if "REQUEST OPS BARU" in title:
                remember_ops_notification_message(entry, chat_id, sent_message)
        except Exception as exc:
            logger.warning("Gagal mengirim laporan OPS ke %s", chat_id, exc_info=exc)
            continue

        if include_plat_evident and plat_evident_path:
            await send_ops_attachment_to_chat(
                bot_instance,
                chat_id,
                plat_evident_path,
                f"📎 Evident plat • {escape(format_display_value(request_id, 'OPS'))}",
            )

        if include_odo_before_evident and odo_before_path:
            await send_ops_attachment_to_chat(
                bot_instance,
                chat_id,
                odo_before_path,
                f"📎 Evident ODO sebelum • {escape(format_display_value(request_id, 'OPS'))}",
            )

        if include_bukti_tf_for_full_targets and target.get("include_bukti_tf") and bukti_tf_path:
            await send_ops_attachment_to_chat(
                bot_instance,
                chat_id,
                bukti_tf_path,
                f"📎 Bukti TF • {escape(format_display_value(request_id, 'OPS'))}",
            )


async def send_ops_notifications_to_participants(
    bot_instance: Any,
    title: str,
    entry: dict[str, Any],
    *,
    extra_lines: list[str] | None = None,
    message_text_override: str | None = None,
    include_reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    entry = normalize_ops_entry(entry)
    message_text = message_text_override or build_ops_distribution_message(title, entry, extra_lines=extra_lines)
    for participant in get_ops_participant_contacts(entry):
        chat_id = normalize_text(participant.get("chat_id", ""))
        if not chat_id:
            continue
        try:
            sent_message = await send_ops_message_with_reply_fallback(
                bot_instance,
                chat_id=chat_id,
                text=message_text,
                entry=entry,
                title=title,
                reply_markup=include_reply_markup,
            )
            if "REQUEST OPS BARU" in title:
                remember_ops_notification_message(entry, chat_id, sent_message)
        except Exception as exc:
            logger.warning("Gagal mengirim notifikasi OPS ke peserta %s", chat_id, exc_info=exc)


async def send_ops_notification_to_owner(
    bot_instance: Any,
    title: str,
    entry: dict[str, Any],
    *,
    extra_lines: list[str] | None = None,
    message_text_override: str | None = None,
    include_reply_markup: InlineKeyboardMarkup | None = None,
    include_request_evidents: bool = False,
) -> None:
    entry = normalize_ops_entry(entry)
    owner_chat_id = get_primary_owner_chat_id()
    if not owner_chat_id:
        return
    message_text = message_text_override or build_ops_distribution_message(title, entry, extra_lines=extra_lines)
    request_id = normalize_text(str(entry.get("request id", "")))
    try:
        sent_message = await send_ops_message_with_reply_fallback(
            bot_instance,
            chat_id=owner_chat_id,
            text=message_text,
            entry=entry,
            title=title,
            reply_markup=include_reply_markup,
        )
        if "REQUEST OPS BARU" in title:
            remember_ops_notification_message(entry, owner_chat_id, sent_message)
    except Exception as exc:
        logger.warning("Gagal mengirim notifikasi OPS ke owner %s", owner_chat_id, exc_info=exc)
        return

    if include_request_evidents:
        plat_evident_path = normalize_text(str(entry.get("plat evident", "")))
        odo_before_path = normalize_text(str(entry.get("odo sebelum evident", "")))
        if plat_evident_path:
            await send_ops_attachment_to_chat(
                bot_instance,
                owner_chat_id,
                plat_evident_path,
                f"📎 Evident plat • {escape(format_display_value(request_id, 'OPS'))}",
            )
        if odo_before_path:
            await send_ops_attachment_to_chat(
                bot_instance,
                owner_chat_id,
                odo_before_path,
                f"📎 Evident ODO sebelum • {escape(format_display_value(request_id, 'OPS'))}",
            )


async def send_ops_notifications_to_approvers(
    bot_instance: Any,
    title: str,
    entry: dict[str, Any],
    *,
    extra_lines: list[str] | None = None,
    message_text_override: str | None = None,
    include_reply_markup: InlineKeyboardMarkup | None = None,
    include_request_evidents: bool = False,
) -> None:
    entry = normalize_ops_entry(entry)
    message_text = message_text_override or build_ops_distribution_message(title, entry, extra_lines=extra_lines)
    request_id = normalize_text(str(entry.get("request id", "")))
    plat_evident_path = normalize_text(str(entry.get("plat evident", "")))
    odo_before_path = normalize_text(str(entry.get("odo sebelum evident", "")))
    approvers = get_ops_approver_contacts()
    if not approvers:
        logger.warning("Tidak ada approver OPS aktif (HSA/OSA/KORLAP) yang punya chat ID di DATA.")
        return

    for approver in approvers:
        chat_id = normalize_text(approver.get("chat_id", ""))
        if not chat_id:
            continue
        try:
            sent_message = await send_ops_message_with_reply_fallback(
                bot_instance,
                chat_id=chat_id,
                text=message_text,
                entry=entry,
                title=title,
                reply_markup=include_reply_markup,
            )
            if "REQUEST OPS BARU" in title:
                remember_ops_notification_message(entry, chat_id, sent_message)
        except Exception as exc:
            logger.warning("Gagal mengirim notifikasi OPS ke approver %s", chat_id, exc_info=exc)
            continue
        if include_request_evidents:
            if plat_evident_path:
                await send_ops_attachment_to_chat(
                    bot_instance,
                    chat_id,
                    plat_evident_path,
                    f"📎 Evident plat • {escape(format_display_value(request_id, 'OPS'))}",
                )
            if odo_before_path:
                await send_ops_attachment_to_chat(
                    bot_instance,
                    chat_id,
                    odo_before_path,
                    f"📎 Evident ODO sebelum • {escape(format_display_value(request_id, 'OPS'))}",
                )


def get_sbb_keperluan_display_label(keperluan: str, other_detail: str = "") -> str:
    normalized = normalize_text(keperluan).upper()
    if normalized == "LAINNYA" and other_detail:
        return f"LAINNYA ({other_detail})"
    return normalized


def build_sbb_owner_inline_keyboard(request_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Approve", callback_data=f"sbb:approve:{request_id}"),
                InlineKeyboardButton("❌ Reject", callback_data=f"sbb:reject:{request_id}"),
            ]
        ]
    )


def build_sbb_requester_inline_keyboard(request_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🧾 Selesai", callback_data=f"sbb:complete:{request_id}"),
            ]
        ]
    )


def get_sbb_recent_entries_for_chat(chat_id: str, limit: int = 5) -> list[dict[str, str]]:
    headers = ensure_sbb_sheet_headers()
    all_rows = sbb_sheet_call("get_all_values")
    chat_id_column = find_form_column_index(headers, "requester chat id", "chat id requester")
    if chat_id_column is None:
        return []

    entries: list[dict[str, str]] = []
    for row in reversed(all_rows[1:]):
        existing_chat_id = row[chat_id_column - 1].strip() if len(row) >= chat_id_column else ""
        if existing_chat_id != str(chat_id).strip():
            continue
        entry = {
            "request_id": row[find_form_column_index(headers, "request id", "id request", "id") - 1].strip() if find_form_column_index(headers, "request id", "id request", "id") and len(row) >= find_form_column_index(headers, "request id", "id request", "id") else "",
            "timestamp": row[find_form_column_index(headers, "timestamp", "waktu", "datetime") - 1].strip() if find_form_column_index(headers, "timestamp", "waktu", "datetime") and len(row) >= find_form_column_index(headers, "timestamp", "waktu", "datetime") else "",
            "nama_teknisi": row[find_form_column_index(headers, "nama teknisi", "nama") - 1].strip() if find_form_column_index(headers, "nama teknisi", "nama") and len(row) >= find_form_column_index(headers, "nama teknisi", "nama") else "",
            "keperluan": row[find_form_column_index(headers, "keperluan", "purpose") - 1].strip() if find_form_column_index(headers, "keperluan", "purpose") and len(row) >= find_form_column_index(headers, "keperluan", "purpose") else "",
            "nominal": row[find_form_column_index(headers, "nominal", "amount") - 1].strip() if find_form_column_index(headers, "nominal", "amount") and len(row) >= find_form_column_index(headers, "nominal", "amount") else "",
            "nominal_approved": row[find_form_column_index(headers, "nominal approved", "approved nominal", "nominal acc") - 1].strip() if find_form_column_index(headers, "nominal approved", "approved nominal", "nominal acc") and len(row) >= find_form_column_index(headers, "nominal approved", "approved nominal", "nominal acc") else "",
            "status": row[find_form_column_index(headers, "status") - 1].strip() if find_form_column_index(headers, "status") and len(row) >= find_form_column_index(headers, "status") else "",
        }
        entries.append(entry)
        if len(entries) >= limit:
            break
    return entries


def build_sbb_saya_message(chat_id: str) -> str:
    entries = get_sbb_recent_entries_for_chat(chat_id)
    if not entries:
        return (
            f"{report_title('🧾 REQUEST OPS SAYA')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "Belum ada request OPS yang tercatat dari akun Telegram ini."
        )

    sections: list[str] = []
    for index, entry in enumerate(entries, start=1):
        body = "\n".join(
            [
                f"🆔 Request ID: {escape(format_display_value(entry.get('request_id')))}",
                f"👥 Nama: {escape(format_display_value(entry.get('nama_teknisi'), 'Nama belum terbaca'))}",
                f"🧾 Keperluan: {escape(format_display_value(entry.get('keperluan'), 'Belum tercatat'))}",
                f"💰 Nominal: {escape(format_rupiah(entry.get('nominal', '0')))}",
                f"💸 Approved: {escape(format_rupiah(entry.get('nominal_approved', '0')))}" if entry.get("nominal_approved") else "💸 Approved: -",
                f"📌 Status: {escape(format_display_value(entry.get('status'), 'Belum tercatat'))}",
                f"⏰ Waktu: {escape(format_display_value(entry.get('timestamp')))}",
            ]
        )
        sections.append(report_section(f"REQUEST {index}", body))
    return f"{report_title('🧾 REQUEST OPS SAYA')}\n\n" + "\n\n".join(sections)


def build_sbb_recap_message(target_date: str | None = None) -> str:
    headers = ensure_sbb_sheet_headers()
    all_rows = sbb_sheet_call("get_all_values")
    tanggal_column = find_form_column_index(headers, "tanggal", "date")
    nominal_column = find_form_column_index(headers, "nominal", "amount")
    nominal_approved_column = find_form_column_index(headers, "nominal approved", "approved nominal", "nominal acc")
    status_column = find_form_column_index(headers, "status")
    keperluan_column = find_form_column_index(headers, "keperluan", "purpose")
    jumlah_teknisi_column = find_form_column_index(headers, "jumlah teknisi", "jumlah")
    request_id_column = find_form_column_index(headers, "request id", "id request", "id")

    selected_date = target_date or datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y")
    filtered_rows: list[list[str]] = []
    for row in all_rows[1:]:
        tanggal_value = row[tanggal_column - 1].strip() if tanggal_column is not None and len(row) >= tanggal_column else ""
        if tanggal_value == selected_date:
            filtered_rows.append(row)

    if not filtered_rows:
        return (
            f"{report_title('📊 REKAP OPS HARI INI')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            f"📅 Tanggal: {escape(selected_date)}\n"
            "Belum ada request OPS pada tanggal ini."
        )

    total_nominal = 0
    total_nominal_approved = 0
    total_teknisi = 0
    status_counts: dict[str, int] = {}
    keperluan_counts: dict[str, int] = {}
    latest_ids: list[str] = []

    for row in filtered_rows:
        if nominal_column is not None and len(row) >= nominal_column:
            total_nominal += parse_positive_integer(row[nominal_column - 1]) or 0
        if nominal_approved_column is not None and len(row) >= nominal_approved_column:
            total_nominal_approved += parse_positive_integer(row[nominal_approved_column - 1]) or 0
        if jumlah_teknisi_column is not None and len(row) >= jumlah_teknisi_column:
            total_teknisi += parse_positive_integer(row[jumlah_teknisi_column - 1]) or 0
        status_value = row[status_column - 1].strip().upper() if status_column is not None and len(row) >= status_column else "PENDING"
        status_counts[status_value] = status_counts.get(status_value, 0) + 1
        if keperluan_column is not None and len(row) >= keperluan_column:
            for item in row[keperluan_column - 1].split(","):
                cleaned = normalize_text(item).upper()
                if cleaned:
                    keperluan_counts[cleaned] = keperluan_counts.get(cleaned, 0) + 1
        if request_id_column is not None and len(row) >= request_id_column:
            latest_ids.append(row[request_id_column - 1].strip())

    ringkasan = "\n".join(
        [
            f"📅 Tanggal: {escape(selected_date)}",
            f"🧾 Total request: {len(filtered_rows)}",
            f"👥 Total teknisi terlibat: {total_teknisi}",
            f"💰 Total nominal: {escape(format_rupiah(total_nominal))}",
            f"💸 Total approved: {escape(format_rupiah(total_nominal_approved))}",
        ]
        + [f"📌 {status.title()}: {count}" for status, count in sorted(status_counts.items())]
    )
    keperluan_body = "\n".join(
        [f"- {escape(name.title())}: {count} request" for name, count in sorted(keperluan_counts.items())]
    ) or "- Belum ada data"
    latest_body = "\n".join([f"- {escape(request_id)}" for request_id in latest_ids[-10:]]) or "- Tidak ada"

    return (
        f"{report_title('📊 REKAP OPS HARI INI')}\n\n"
        f"{report_section('RINGKASAN', ringkasan)}\n\n"
        f"{report_section('KEPERLUAN TERBANYAK', keperluan_body)}\n\n"
        f"{report_section('REQUEST ID', latest_body)}"
    )

async def log_bot_usage(
    update: Update | None,
    command_name: str,
    status: str = "HIT",
    detail: str = "",
    extra_payload: dict[str, str] | None = None,
    bot: Any | None = None,
) -> None:
    try:
        if (
            status == "HIT"
            and not detail
            and not extra_payload
            and not BOT_USAGE_LOG_HITS_ENABLED
        ):
            return

        message_text = (
            update.message.text
            if update is not None and update.message and update.message.text
            else ""
        )
        extra_payload = extra_payload or {}
        payload = {
            "timestamp": datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
            "command": command_name,
            "message": message_text,
            "status": status,
            "detail": detail[:250],
            "user_id": str(update.effective_user.id) if update is not None and update.effective_user else "",
            "username": update.effective_user.username if update is not None and update.effective_user and update.effective_user.username else "",
            "full_name": update.effective_user.full_name if update is not None and update.effective_user else "",
            "chat_id": str(update.effective_chat.id) if update is not None and update.effective_chat else "",
            "chat_type": update.effective_chat.type if update is not None and update.effective_chat else "",
            "chat_title": (
                update.effective_chat.title
                if update is not None and update.effective_chat and getattr(update.effective_chat, "title", None)
                else ""
            ),
            "thread_id": (
                str(update.effective_message.message_thread_id)
                if update is not None
                and update.effective_message is not None
                and getattr(update.effective_message, "message_thread_id", None) is not None
                else ""
            ),
        }
        payload.update(extra_payload)

        if db_write_available():
            try:
                await asyncio.to_thread(postgres_store.insert_bot_log, payload)
            except Exception as exc:
                mark_db_write_error(exc, "LOG bot PostgreSQL ArenHost")
                logger.warning("Gagal menulis LOG bot ke Postgres", exc_info=True)

        if not LOG_SHEET_WRITE_ENABLED:
            return

        try:
            headers = await asyncio.to_thread(ensure_log_sheet_headers)
        except Exception:
            logger.warning("Gagal cek header LOG. Pakai header cache/default untuk append.", exc_info=True)
            headers = list(LOG_HEADERS_CACHE or LOG_HEADERS)
        row = build_log_row_from_headers(headers, payload)
        await asyncio.to_thread(log_sheet_call, "append_row", row, value_input_option="USER_ENTERED")

        if payload["chat_id"] and payload.get("user_id") and payload.get("chat_type") == "private":
            try:
                await asyncio.to_thread(
                    update_data_telegram_contact_by_chat_id,
                    payload["chat_id"],
                    payload["username"],
                )
            except Exception:
                logger.warning("Log tersimpan, tetapi sinkron kontak Telegram DATA gagal.", exc_info=True)

    except Exception as exc:
        logger.warning("Gagal menulis log penggunaan bot", exc_info=exc)


def build_summary(form_data: dict[str, str]) -> str:
    summary = (
        f"🕒 WAKTU INPUT: {form_data['waktu_input']}\n"
        f"📅 TANGGAL ABSEN: {form_data['tanggal_absen']}\n"
        f"👤 NAMA TEKNISI: {form_data['nama_teknisi']}\n"
        f"📌 KETERANGAN: {form_data['keterangan']}\n"
        f"🧰 STREAM: {form_data['stream']}\n"
        f"⏰ STATUS WAKTU: {form_data['status_waktu']}\n"
        f"📝 STATUS ABSEN: {form_data['status_absen']}\n"
        f"📊 TOTAL TELAT: {form_data['jumlah_telat']}\n"
        f"🆔 NIK: {form_data.get('nik', '-') or '-'}\n"
        f"📎 EVIDENT: {form_data['evident_file_name']}"
    )
    if form_data.get("freetext", "").strip():
        summary += f"\n📝 FREETEXT: {form_data['freetext']}"
    return summary


def build_pending_approval_message(pending_data: dict[str, str]) -> str:
    return (
        f"{report_title('⏳ PENDING APPROVAL OWNER')}\n\n"
        f"{REPORT_SEPARATOR}\n"
        f"🆔 NIK: {escape(pending_data.get('nik', '-') or '-')}\n"
        f"🏢 STO: {escape(pending_data.get('sto', '-') or '-')}\n"
        f"🗺️ SERVICE AREA: {escape(pending_data.get('service_area', '-') or '-')}\n\n"
        "Akun Telegram ini belum terhubung ke data teknisi.\n"
        "Permintaan sudah dicatat dan menunggu approval dari owner. "
        "Setelah owner menghubungkan akun ini, silakan coba /isi lagi."
    )


def build_submit_success_message(
    form_data: dict[str, str],
    insert_index: int | str,
    quote: str,
    terlambat: bool,
    storage_note: str | None = None,
) -> str:
    late_prefix = (
        f"⚠️ Absen tercatat lewat dari jam {LATE_CUTOFF_HOUR:02d}:00.\n"
        if terlambat
        else ""
    )
    saved_line = storage_note or f"✅ Data berhasil disimpan di baris {insert_index}."
    return (
        late_prefix
        + saved_line
        + "\n\n"
        + build_summary(form_data)
        + "\n\n"
        + quote
    )


def header_matches(header: str, *aliases: str) -> bool:
    normalized = header.strip().lower()
    return normalized in aliases


def build_row_from_headers(headers: list[str], form_data: dict[str, str]) -> list[str]:
    row: list[str] = []
    timestamp = form_data["waktu_input"]

    for header in headers:
        normalized = header.strip().lower()
        if header_matches(normalized, "timestamp", "waktu input", "waktu"):
            row.append(timestamp)
        elif header_matches(normalized, "tanggal absen", "tanggal", "date"):
            row.append(form_data["tanggal_absen"])
        elif header_matches(normalized, "nama teknisi", "teknisi", "nama"):
            row.append(form_data["nama_teknisi"])
        elif header_matches(normalized, "nik"):
            row.append(form_data.get("nik", ""))
        elif header_matches(normalized, "keterangan", "status"):
            row.append(form_data["keterangan"])
        elif header_matches(normalized, "stream"):
            row.append(form_data["stream"])
        elif header_matches(normalized, "real job", "real_job"):
            row.append(form_data.get("real_job", ""))
        elif header_matches(normalized, "job id real"):
            row.append(form_data.get("real_job", ""))
        elif header_matches(normalized, "job tactical", "job_tactical"):
            row.append(form_data.get("job_tactical", ""))
        elif header_matches(normalized, "sto"):
            row.append(form_data.get("sto", ""))
        elif header_matches(
            normalized,
            "status waktu",
            "status keterlambatan",
            "keterangan waktu",
        ):
            row.append(form_data["status_waktu"])
        elif header_matches(
            normalized,
            "jumlah telat",
            "total telat",
            "akumulasi telat",
        ):
            row.append(str(form_data["jumlah_telat"]))
        elif header_matches(normalized, "status absen"):
            row.append(form_data["status_absen"])
        elif header_matches(
            normalized,
            "evident lensa",
            "eviden lensa",
            "evidence",
            "lampiran",
            "foto",
        ):
            row.append(form_data["evident_path"])
        elif header_matches(normalized, "telegram user", "username telegram"):
            row.append(form_data["telegram_user"])
        elif header_matches(normalized, "telegram id", "chat id", "user id"):
            row.append(form_data["telegram_id"])
        elif header_matches(normalized, "freetext"):
            row.append(form_data.get("freetext", ""))
        else:
            row.append("")

    return row


def get_evident_column_index(headers: list[str]) -> int | None:
    for index, header in enumerate(headers, start=1):
        normalized = header.strip().lower()
        if header_matches(
            normalized,
            "evident lensa",
            "eviden lensa",
            "evidence",
            "lampiran",
            "foto",
        ):
            return index
    return None


def get_nama_teknisi_column_index(headers: list[str]) -> int | None:
    for index, header in enumerate(headers, start=1):
        if header_matches(header, "nama teknisi", "teknisi", "nama"):
            return index
    return None


def get_tanggal_absen_column_index(headers: list[str]) -> int | None:
    for index, header in enumerate(headers, start=1):
        if header_matches(header, "tanggal absen", "tanggal", "date"):
            return index
    return None


def get_timestamp_column_index(headers: list[str]) -> int | None:
    for index, header in enumerate(headers, start=1):
        if header_matches(header, "timestamp", "waktu input", "waktu"):
            return index
    return None


def get_status_absen_column_index(headers: list[str]) -> int | None:
    for index, header in enumerate(headers, start=1):
        if header_matches(header, "status absen", "status", "status_absen"):
            return index
    return None


def get_keterangan_column_index(headers: list[str]) -> int | None:
    for index, header in enumerate(headers, start=1):
        if header_matches(header, "keterangan", "ket", "keterangan status"):
            return index
    return None


def get_stream_column_index(headers: list[str]) -> int | None:
    for index, header in enumerate(headers, start=1):
        if header_matches(header, "stream", "aliran", "stream default"):
            return index
    return None


def get_last_column_letter(column_count: int) -> str:
    result = ""
    while column_count > 0:
        column_count, remainder = divmod(column_count - 1, 26)
        result = chr(65 + remainder) + result
    return result


def find_first_empty_row(headers: list[str]) -> int:
    if not FORM_ABSEN_GSHEET_WRITE_ENABLED:
        cached_rows = load_form_absen_values_cache()
        return len(cached_rows) + 1 if cached_rows else 2

    last_column_letter = get_last_column_letter(len(headers))
    try:
        data_rows = sheet_call("get", f"A2:{last_column_letter}")
    except Exception:
        cached_rows = load_form_absen_values_cache()
        if cached_rows:
            return len(cached_rows) + 1
        raise

    for index, row in enumerate(data_rows, start=2):
        normalized = [str(cell).strip() for cell in row]
        if not any(normalized):
            return index

    return len(data_rows) + 2


def is_duplicate_evident(file_unique_id: str, headers: list[str]) -> bool:
    if UPLOAD_DIR.exists():
        for root, _, files in os.walk(UPLOAD_DIR):
            for existing_file in files:
                if existing_file.startswith(file_unique_id):
                    return True
                if existing_file.endswith(".uid"):
                    marker_path = Path(root) / existing_file
                    try:
                        if marker_path.read_text(encoding="utf-8").strip() == file_unique_id:
                            return True
                    except Exception:
                        continue

    if db_read_available() and not FORM_ABSEN_GSHEET_WRITE_ENABLED:
        return False

    evident_column = get_evident_column_index(headers)
    if evident_column is None:
        return False

    try:
        existing_values = sheet_call("col_values", evident_column)[1:]
    except Exception:
        logger.warning("Gagal cek duplicate evident dari Google Sheet; pakai cek file lokal saja", exc_info=True)
        return False
    return any(file_unique_id in str(value) for value in existing_values if value)


def is_duplicate_teknisi_on_same_date(
    nama_teknisi: str,
    tanggal_absen: str,
    headers: list[str],
) -> bool:
    if db_read_available():
        try:
            target_key = postgres_store.normalize_name(nama_teknisi)
            return any(
                postgres_store.normalize_name(row.get("full_name") or row.get("normalized_name") or "") == target_key
                for row in postgres_store.fetch_attendance_for_date(tanggal_absen)
            )
        except Exception as exc:
            mark_db_read_error(exc, "Duplicate teknisi PostgreSQL ArenHost")
            logger.warning("Gagal cek duplicate teknisi dari PostgreSQL ArenHost, fallback FORM/cache", exc_info=exc)

    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)

    if nama_column is None or tanggal_column is None:
        return False

    try:
        _, all_rows = get_form_absen_values_for_report()
    except Exception:
        logger.warning("Gagal cek duplicate teknisi dari FORM ABSEN; lanjut tanpa blokir duplicate", exc_info=True)
        return False
    for row in all_rows[1:]:
        existing_nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        existing_tanggal = (
            row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
        )
        if existing_nama == nama_teknisi and existing_tanggal == tanggal_absen:
            return True

    return False


def get_telegram_user_absen_for_date(
    telegram_id: str,
    tanggal_absen: str,
    headers: list[str],
) -> dict[str, str]:
    if db_read_available():
        try:
            for row in postgres_store.fetch_attendance_for_date(tanggal_absen):
                row_chat_id = str(row.get("chat_id") or row.get("telegram_user_id") or "").strip()
                if row_chat_id == str(telegram_id).strip():
                    return {
                        "nama_teknisi": str(row.get("full_name") or "").strip(),
                        "tanggal_absen": str(row.get("attendance_date_text") or tanggal_absen),
                    }
        except Exception as exc:
            mark_db_read_error(exc, "Duplicate Telegram PostgreSQL ArenHost")
            logger.warning("Gagal cek duplicate Telegram dari PostgreSQL ArenHost, fallback FORM/cache", exc_info=exc)

    _, chat_id_column = get_telegram_columns_from_form(headers)
    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)

    if chat_id_column is None or tanggal_column is None:
        return {}

    try:
        _, all_rows = get_form_absen_values_for_report()
    except Exception:
        logger.warning("Gagal cek duplicate Telegram dari FORM ABSEN; lanjut tanpa blokir duplicate", exc_info=True)
        return {}
    for row in all_rows[1:]:
        existing_chat_id = row[chat_id_column - 1].strip() if len(row) >= chat_id_column else ""
        existing_tanggal = row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
        if existing_chat_id == telegram_id and existing_tanggal == tanggal_absen:
            return {
                "nama_teknisi": row[nama_column - 1].strip() if nama_column and len(row) >= nama_column else "",
                "tanggal_absen": existing_tanggal,
            }
    return {}


def is_duplicate_telegram_user_on_same_date(
    telegram_id: str,
    tanggal_absen: str,
    headers: list[str],
) -> bool:
    return bool(get_telegram_user_absen_for_date(telegram_id, tanggal_absen, headers))


def is_late_submission(submit_time: datetime) -> bool:
    cutoff = submit_time.replace(
        hour=LATE_CUTOFF_HOUR,
        minute=0,
        second=0,
        microsecond=0,
    )
    return submit_time > cutoff


def parse_sheet_timestamp(value: str) -> datetime | None:
    for fmt in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    return None


def count_late_submissions_for_teknisi(
    nama_teknisi: str,
    headers: list[str],
) -> int:
    if db_read_available():
        try:
            target_key = postgres_store.normalize_name(nama_teknisi)
            rows = postgres_store.fetch_recent_attendance_for_name(nama_teknisi, 500)
            return sum(
                1
                for row in rows
                if postgres_store.normalize_name(row.get("full_name") or row.get("normalized_name") or "") == target_key
                and (
                    bool(row.get("is_late"))
                    or "TELAT" in str(row.get("status_waktu") or row.get("status_absen") or "").upper()
                    or "TERLAMBAT" in str(row.get("status_waktu") or "").upper()
                )
            )
        except Exception as exc:
            mark_db_read_error(exc, "Hitung telat PostgreSQL ArenHost")
            logger.warning("Gagal hitung telat dari PostgreSQL ArenHost, fallback FORM/cache", exc_info=exc)

    nama_column = get_nama_teknisi_column_index(headers)
    timestamp_column = get_timestamp_column_index(headers)
    if nama_column is None or timestamp_column is None:
        return 0

    total_late = 0
    try:
        _, all_rows = get_form_absen_values_for_report()
    except Exception:
        logger.warning("Gagal membaca FORM ABSEN untuk hitung telat; pakai 0", exc_info=True)
        return 0
    for row in all_rows[1:]:
        existing_nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        existing_timestamp = (
            row[timestamp_column - 1].strip() if len(row) >= timestamp_column else ""
        )
        parsed_timestamp = parse_sheet_timestamp(existing_timestamp)
        if existing_nama == nama_teknisi and parsed_timestamp and is_late_submission(parsed_timestamp):
            total_late += 1

    return total_late


def build_late_ranking(headers: list[str]) -> list[tuple[str, int]]:
    if db_read_available():
        try:
            rows = postgres_store.fetch_attendance_between_dates(
                get_target_absen_date() - timedelta(days=120),
                get_target_absen_date(),
            )
            late_counts: dict[str, int] = {}
            display_names: dict[str, str] = {}
            for row in rows:
                name = normalize_text(row.get("full_name", ""))
                key = postgres_store.normalize_name(name)
                if not key:
                    continue
                if bool(row.get("is_late")) or "TELAT" in str(row.get("status_waktu") or row.get("status_absen") or "").upper() or "TERLAMBAT" in str(row.get("status_waktu") or "").upper():
                    late_counts[key] = late_counts.get(key, 0) + 1
                    display_names[key] = name
            ranking = [(display_names[key], count) for key, count in late_counts.items() if count > 0]
            ranking.sort(key=lambda item: (-item[1], item[0]))
            return ranking
        except Exception as exc:
            mark_db_read_error(exc, "Ranking telat PostgreSQL ArenHost")
            logger.warning("Gagal build ranking telat dari PostgreSQL ArenHost, fallback FORM/cache", exc_info=exc)

    nama_column = get_nama_teknisi_column_index(headers)
    timestamp_column = get_timestamp_column_index(headers)
    if nama_column is None or timestamp_column is None:
        return []

    known_names = set(get_teknisi_options())
    late_counts: dict[str, int] = {}
    try:
        _, all_rows = get_form_absen_values_for_report()
    except Exception:
        logger.warning("Gagal membaca FORM ABSEN untuk peta absen hari ini; anggap belum ada", exc_info=True)
        return set()
    for row in all_rows[1:]:
        existing_nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        if not existing_nama or existing_nama not in known_names:
            continue
        existing_timestamp = (
            row[timestamp_column - 1].strip() if len(row) >= timestamp_column else ""
        )
        parsed_timestamp = parse_sheet_timestamp(existing_timestamp)
        if parsed_timestamp and is_late_submission(parsed_timestamp):
            late_counts[existing_nama] = late_counts.get(existing_nama, 0) + 1

    ranking = [(nama, count) for nama, count in late_counts.items() if count > 0]
    ranking.sort(key=lambda item: (-item[1], item[0]))
    return ranking


def get_absen_today_map(headers: list[str], tanggal_absen: str) -> set[str]:
    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)
    if nama_column is None or tanggal_column is None:
        return set()

    hadir_hari_ini: set[str] = set()
    all_rows = sheet_call("get_all_values")
    for row in all_rows[1:]:
        existing_nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        existing_tanggal = (
            row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
        )
        if existing_nama and existing_tanggal == tanggal_absen:
            hadir_hari_ini.add(existing_nama)

    return hadir_hari_ini


def get_available_teknisi_options_for_today() -> list[str]:
    return get_teknisi_options(available_only=True, target_date=get_target_absen_date())

async def get_teknisi_master_records_async() -> list[dict[str, Any]]:
    memory_records = await asyncio.to_thread(load_data_master_records_memory)
    if memory_records:
        return prepare_teknisi_records(memory_records)

    if db_read_available():
        try:
            technicians = await asyncio.to_thread(postgres_store.fetch_technicians)
            db_records = db_technicians_to_master_records(technicians)
            if db_records:
                await asyncio.to_thread(save_data_master_records_memory, db_records)
                await asyncio.to_thread(save_data_master_records_cache, db_records)
                return prepare_teknisi_records(db_records)
        except Exception as exc:
            mark_db_read_error(exc, "Master teknisi PostgreSQL ArenHost async")
            logger.warning("Gagal membaca master teknisi PostgreSQL ArenHost async, fallback ke cache/Sheets", exc_info=exc)

    cached_records = await asyncio.to_thread(load_data_master_records_cache, DATA_MASTER_CACHE_TTL_SECONDS)
    if cached_records:
        await asyncio.to_thread(save_data_master_records_memory, cached_records)
        return prepare_teknisi_records(cached_records)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return prepare_teknisi_records(build_static_teknisi_records())

    try:
        records = await async_data_sheet_call("get_all_records")
    except Exception as exc:
        logger.warning("Gagal membaca sheet DATA, pakai cache master lokal/static", exc_info=exc)
        cached_records = await asyncio.to_thread(load_data_master_records_cache)
        if cached_records:
            return prepare_teknisi_records(cached_records)
        return prepare_teknisi_records(build_static_teknisi_records())

    teknisi_records = prepare_teknisi_records(records)
    if not teknisi_records:
        cached_records = await asyncio.to_thread(load_data_master_records_cache)
        if cached_records:
            await asyncio.to_thread(save_data_master_records_memory, cached_records)
            return prepare_teknisi_records(cached_records)
        return prepare_teknisi_records(build_static_teknisi_records())

    await asyncio.to_thread(save_data_master_records_memory, records)
    await asyncio.to_thread(save_data_master_records_cache, records)
    return teknisi_records


async def get_absen_today_map_async(headers: list[str], tanggal_absen: str) -> set[str]:
    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)
    if nama_column is None or tanggal_column is None:
        return set()

    hadir_hari_ini: set[str] = set()
    try:
        all_rows = await async_sheet_call("get_all_values")
    except Exception as exc:
        logger.warning(
            "Gagal membaca nilai FORM ABSEN untuk map absen hari ini, skip filter absensi: %s",
            exc,
            exc_info=exc,
        )
        return set()

    for row in all_rows[1:]:
        existing_nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        existing_tanggal = (
            row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
        )
        if existing_nama and existing_tanggal == tanggal_absen:
            hadir_hari_ini.add(existing_nama)

    return hadir_hari_ini


async def get_teknisi_options_async(
    available_only: bool = False,
    target_date: datetime | None = None,
) -> list[str]:
    nama_list = [
        record.get("_display_nama") or find_record_value(record, "nama teknisi", "nama", "teknisi")
        for record in await get_teknisi_master_records_async()
    ]
    cleaned = list(dict.fromkeys([nama for nama in nama_list if nama]))
    if not available_only:
        return cleaned
    target = target_date or get_target_absen_date()
    if db_read_available():
        try:
            attendance_rows = await asyncio.to_thread(postgres_store.fetch_attendance_for_date, target)
            hadir_keys = {
                postgres_store.normalize_name(row.get("full_name") or row.get("normalized_name") or "")
                for row in attendance_rows
            }
            return [nama for nama in cleaned if postgres_store.normalize_name(nama) not in hadir_keys]
        except Exception as exc:
            mark_db_read_error(exc, "Filter teknisi tersedia PostgreSQL ArenHost async")
            logger.warning("Gagal filter teknisi tersedia dari PostgreSQL ArenHost async, fallback cache/Sheets", exc_info=exc)

    if not FORM_ABSEN_LIVE_READ_ENABLED:
        return cleaned

    if not GSHEET_READ_FALLBACK_ENABLED:
        return cleaned

    try:
        headers = await async_sheet_call("row_values", 1)
        hadir_hari_ini = await get_absen_today_map_async(headers, target.strftime("%d/%m/%Y"))
        return [nama for nama in cleaned if nama not in hadir_hari_ini]
    except Exception as exc:
        logger.warning(
            "Gagal membaca header FORM ABSEN untuk menentukan teknisi tersedia hari ini, kembalikan semua teknisi: %s",
            exc,
            exc_info=exc,
        )
        return cleaned


async def get_available_teknisi_options_for_today_async() -> list[str]:
    return await get_teknisi_options_async(available_only=True, target_date=get_target_absen_date())


async def get_telegram_user_absen_for_date_async(
    telegram_id: str,
    tanggal_absen: str,
    headers: list[str],
) -> dict[str, str]:
    if db_read_available():
        try:
            rows = await asyncio.to_thread(postgres_store.fetch_attendance_for_date, tanggal_absen)
            for row in rows:
                row_chat_id = str(row.get("chat_id") or row.get("telegram_user_id") or "").strip()
                if row_chat_id == str(telegram_id).strip():
                    return {
                        "nama_teknisi": str(row.get("full_name") or "").strip(),
                        "tanggal_absen": str(row.get("attendance_date_text") or tanggal_absen),
                    }
        except Exception as exc:
            mark_db_read_error(exc, "Duplicate Telegram PostgreSQL ArenHost async")
            logger.warning("Gagal cek duplicate Telegram dari PostgreSQL ArenHost async, fallback FORM/cache", exc_info=exc)

    _, chat_id_column = get_telegram_columns_from_form(headers)
    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)

    if chat_id_column is None or tanggal_column is None:
        return {}

    try:
        all_rows = await async_sheet_call("get_all_values")
    except Exception as exc:
        logger.warning(
            "Gagal membaca nilai FORM ABSEN untuk deteksi duplicate telegram user, skip duplicate check: %s",
            exc,
            exc_info=exc,
        )
        return {}

    for row in all_rows[1:]:
        existing_chat_id = row[chat_id_column - 1].strip() if len(row) >= chat_id_column else ""
        existing_tanggal = row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
        if existing_chat_id == telegram_id and existing_tanggal == tanggal_absen:
            return {
                "nama_teknisi": row[nama_column - 1].strip() if nama_column and len(row) >= nama_column else "",
                "tanggal_absen": existing_tanggal,
            }
    return {}


async def is_duplicate_teknisi_on_same_date_async(
    nama_teknisi: str,
    tanggal_absen: str,
    headers: list[str],
) -> bool:
    if db_read_available():
        try:
            target_key = postgres_store.normalize_name(nama_teknisi)
            rows = await asyncio.to_thread(postgres_store.fetch_attendance_for_date, tanggal_absen)
            return any(
                postgres_store.normalize_name(row.get("full_name") or row.get("normalized_name") or "") == target_key
                for row in rows
            )
        except Exception as exc:
            mark_db_read_error(exc, "Duplicate teknisi PostgreSQL ArenHost async")
            logger.warning("Gagal cek duplicate teknisi dari PostgreSQL ArenHost async, fallback FORM/cache", exc_info=exc)

    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)

    if nama_column is None or tanggal_column is None:
        return False

    try:
        all_rows = await async_sheet_call("get_all_values")
    except Exception as exc:
        logger.warning(
            "Gagal membaca nilai FORM ABSEN saat cek duplicate teknisi, skip duplicate tanggal: %s",
            exc,
            exc_info=exc,
        )
        return False

    for row in all_rows[1:]:
        existing_nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        existing_tanggal = (
            row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
        )
        if existing_nama == nama_teknisi and existing_tanggal == tanggal_absen:
            return True

    return False


async def is_duplicate_telegram_user_on_same_date_async(
    telegram_id: str,
    tanggal_absen: str,
    headers: list[str],
) -> bool:
    return bool(await get_telegram_user_absen_for_date_async(telegram_id, tanggal_absen, headers))


async def async_update_rekap_for_status(
    nama_teknisi: str,
    nik: str,
    tanggal_absen: str,
    status_code: str,
) -> None:
    await asyncio.to_thread(update_rekap_for_status, nama_teknisi, nik, tanggal_absen, status_code)


def get_target_absen_date(now: datetime | None = None) -> datetime:
    current = now or datetime.now(LOCAL_TIMEZONE)
    if current.hour >= 22:
        target = current + timedelta(days=1)
    else:
        target = current
    return target.replace(hour=0, minute=0, second=0, microsecond=0)


def build_absen_stats(
    target_date: datetime | None = None,
    *,
    technicians_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    target = target_date or get_target_absen_date()
    tanggal_absen = target.strftime("%d/%m/%Y")
    if db_read_available():
        try:
            technicians = (
                technicians_override
                if technicians_override is not None
                else fetch_valid_db_tacc_technicians(target)
            )
            tactical_rows = postgres_store.fetch_tactical_status_for_date(target)
            semua_teknisi = list(
                dict.fromkeys(
                    normalize_text(item.get("full_name", ""))
                    for item in technicians
                    if normalize_text(item.get("full_name", ""))
                )
            )
            technician_by_nik = {
                postgres_store.normalize_nik(item.get("nik")): normalize_text(item.get("full_name", ""))
                for item in technicians
                if postgres_store.normalize_nik(item.get("nik"))
            }
            status_by_name: dict[str, str] = {}
            tactical_by_name: dict[str, dict[str, Any]] = {}
            for row in tactical_rows:
                name = technician_by_nik.get(postgres_store.normalize_nik(row.get("nik")), "")
                if not name:
                    continue
                category = postgres_store.tactical_row_status_category(row, target)
                status_by_name[name] = category
                if category != "BELUM ADA STATUS":
                    tactical_by_name[name] = row

            status_terisi_set = {
                name for name, status in status_by_name.items() if status != "BELUM ADA STATUS"
            }
            masuk_set = {name for name, status in status_by_name.items() if status == "MASUK"}
            belum_absen_unik = [nama for nama in semua_teknisi if nama not in status_terisi_set]
            status_counts = {
                status: sum(1 for value in status_by_name.values() if value == status)
                for status in ("MASUK", "LIBUR", "CUTI", "IZIN", "SAKIT", "STATUS LAINNYA")
            }
            status_counts["BELUM ADA STATUS"] = len(belum_absen_unik)

            tepat_waktu_count = 0
            telat_count = 0
            waktu_tidak_tersedia_count = 0
            for name in status_terisi_set:
                presence_at = tactical_by_name.get(name, {}).get("presence_at")
                if not isinstance(presence_at, datetime):
                    waktu_tidak_tersedia_count += 1
                elif is_late_submission(presence_at):
                    telat_count += 1
                else:
                    tepat_waktu_count += 1

            hadir_count = len(status_terisi_set)
            total_count = len(semua_teknisi)
            belum_count = len(belum_absen_unik)
            return {
                "tanggal_absen": tanggal_absen,
                "semua_teknisi": semua_teknisi,
                # Legacy key retained for reminder compatibility: it means a
                # valid status was submitted, not physical presence.
                "hadir_set": status_terisi_set,
                "status_terisi_set": status_terisi_set,
                "masuk_set": masuk_set,
                "status_by_name": status_by_name,
                "status_counts": status_counts,
                "belum_absen_list": belum_absen_unik,
                "hadir_count": hadir_count,
                "status_terisi_count": hadir_count,
                "masuk_count": len(masuk_set),
                "libur_count": status_counts["LIBUR"],
                "cuti_count": status_counts["CUTI"],
                "izin_count": status_counts["IZIN"],
                "sakit_count": status_counts["SAKIT"],
                "status_lainnya_count": status_counts["STATUS LAINNYA"],
                "tacc_matched_count": len(tactical_by_name),
                "tacc_unmatched_count": max(total_count - len(tactical_by_name), 0),
                "belum_count": belum_count,
                "tepat_waktu_count": tepat_waktu_count,
                "telat_count": telat_count,
                "waktu_tidak_tersedia_count": waktu_tidak_tersedia_count,
                "total_count": total_count,
                "persen_hadir": round((hadir_count / total_count) * 100, 1) if total_count else 0.0,
                "persen_belum": round((belum_count / total_count) * 100, 1) if total_count else 0.0,
                "job_real_stats": build_job_real_attendance_stats(
                    status_terisi_set, technicians, status_by_name
                ),
                "valid_db_tacc": True,
            }
        except Exception as exc:
            mark_db_read_error(exc, "Statistik absen PostgreSQL ArenHost")
            logger.warning("Gagal build statistik absen dari PostgreSQL ArenHost, fallback FORM/cache", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        semua_teknisi = get_teknisi_options()
        return {
            "tanggal_absen": tanggal_absen,
            "semua_teknisi": semua_teknisi,
            "hadir_set": set(),
            "status_terisi_set": set(),
            "masuk_set": set(),
            "status_by_name": {},
            "status_counts": {},
            "belum_absen_list": semua_teknisi,
            "hadir_count": 0,
            "status_terisi_count": 0,
            "masuk_count": 0,
            "libur_count": 0,
            "cuti_count": 0,
            "izin_count": 0,
            "sakit_count": 0,
            "status_lainnya_count": 0,
            "tacc_matched_count": 0,
            "tacc_unmatched_count": len(semua_teknisi),
            "belum_count": len(semua_teknisi),
            "tepat_waktu_count": 0,
            "telat_count": 0,
            "waktu_tidak_tersedia_count": 0,
            "total_count": len(semua_teknisi),
            "persen_hadir": 0.0,
            "persen_belum": 100.0 if semua_teknisi else 0.0,
            "job_real_stats": build_job_real_attendance_stats(set()),
        }

    headers, all_rows = get_form_absen_values_for_report()
    semua_teknisi = get_teknisi_options()
    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)
    hadir_hari_ini: set[str] = set()
    if nama_column is not None and tanggal_column is not None:
        for row in all_rows[1:]:
            existing_nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
            existing_tanggal = (
                row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
            )
            if existing_nama and existing_tanggal == tanggal_absen:
                hadir_hari_ini.add(existing_nama)
    belum_absen_list = [nama for nama in semua_teknisi if nama not in hadir_hari_ini]
    belum_absen_unik = list(dict.fromkeys(belum_absen_list))

    telat_count = 0
    tepat_waktu_count = 0
    timestamp_column = get_timestamp_column_index(headers)
    if nama_column is not None and tanggal_column is not None and timestamp_column is not None:
        for row in all_rows[1:]:
            existing_nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
            existing_tanggal = (
                row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
            )
            existing_timestamp = (
                row[timestamp_column - 1].strip() if len(row) >= timestamp_column else ""
            )
            parsed_timestamp = parse_sheet_timestamp(existing_timestamp)
            if existing_nama and existing_tanggal == tanggal_absen and parsed_timestamp:
                if is_late_submission(parsed_timestamp):
                    telat_count += 1
                else:
                    tepat_waktu_count += 1

    total_count = len(semua_teknisi)
    hadir_count = len(hadir_hari_ini)
    belum_count = len(belum_absen_unik)
    persen_hadir = round((hadir_count / total_count) * 100, 1) if total_count else 0.0
    persen_belum = round((belum_count / total_count) * 100, 1) if total_count else 0.0

    return {
        "tanggal_absen": tanggal_absen,
        "semua_teknisi": semua_teknisi,
        "hadir_set": hadir_hari_ini,
        "status_terisi_set": hadir_hari_ini,
        "masuk_set": hadir_hari_ini,
        "status_by_name": {nama: "MASUK" for nama in hadir_hari_ini},
        "status_counts": {"MASUK": hadir_count, "BELUM ADA STATUS": belum_count},
        "belum_absen_list": belum_absen_unik,
        "hadir_count": hadir_count,
        "status_terisi_count": hadir_count,
        "masuk_count": hadir_count,
        "libur_count": 0,
        "cuti_count": 0,
        "izin_count": 0,
        "sakit_count": 0,
        "status_lainnya_count": 0,
        "tacc_matched_count": hadir_count,
        "tacc_unmatched_count": belum_count,
        "belum_count": belum_count,
        "tepat_waktu_count": tepat_waktu_count,
        "telat_count": telat_count,
        "waktu_tidak_tersedia_count": max(hadir_count - tepat_waktu_count - telat_count, 0),
        "total_count": total_count,
        "persen_hadir": persen_hadir,
        "persen_belum": persen_belum,
        "job_real_stats": build_job_real_attendance_stats(hadir_hari_ini),
    }


def format_remaining_time(target_date: datetime | None = None) -> str:
    target = target_date or get_target_absen_date()
    deadline = target.replace(hour=LATE_CUTOFF_HOUR, minute=0, second=0, microsecond=0)
    now = datetime.now(LOCAL_TIMEZONE)
    remaining = deadline - now
    if remaining.total_seconds() <= 0:
        return "Batas waktu absen sudah lewat."

    total_seconds = int(remaining.total_seconds())
    hours, remainder = divmod(total_seconds, 3600)
    minutes, _ = divmod(remainder, 60)
    return f"Sisa waktu absen: {hours} jam {minutes} menit lagi."


def build_job_real_report_lines(stats: list[dict[str, Any]], key: str) -> str:
    lines = [
        f"- {item['job_id_real']}: {item[key]}% ({item['hadir'] if key == 'persen_hadir' else item['belum']}/{item['total']})"
        for item in stats
    ]
    return "\n".join(lines) if lines else "- Tidak ada data"


def build_belum_absen_names_report(names: list[str], stats: list[dict[str, Any]] | None = None) -> str:
    if not names:
        return "- Semua teknisi sudah absen"

    contact_map = build_teknisi_telegram_contact_map()
    grouped: dict[str, list[str]] = {}
    for nama in names:
        profile = get_teknisi_profile(nama)
        job_id_real = profile.get("real_job") or "TIDAK DIKETAHUI"
        grouped.setdefault(job_id_real, []).append(nama)

    lines: list[str] = []
    stats_map = {item["job_id_real"]: item for item in (stats or [])}
    ordered_groups = sorted(
        grouped.keys(),
        key=lambda job_id_real: (
            -(stats_map.get(job_id_real, {}).get("persen_belum", 0.0)),
            -len(list(dict.fromkeys(grouped[job_id_real]))),
            job_id_real,
        ),
    )
    for job_id_real in ordered_groups:
        teknisi_list = list(dict.fromkeys(grouped[job_id_real]))
        stat = stats_map.get(job_id_real, {})
        persen_belum = stat.get("persen_belum")
        total_belum = len(teknisi_list)
        if persen_belum is not None:
            lines.append(f"{escape(job_id_real)} ({total_belum} orang | {persen_belum}%):")
        else:
            lines.append(f"{escape(job_id_real)} ({total_belum} orang):")
        for nama in teknisi_list:
            contact = get_teknisi_telegram_contact(nama, contact_map)
            username = contact.get("username", "").strip().lstrip("@")
            if username:
                lines.append(f"- {escape(nama)} @{escape(username)}")
            else:
                lines.append(f"- {escape(nama)}")
        lines.append(REPORT_SEPARATOR)

    while lines and lines[-1] == REPORT_SEPARATOR:
        lines.pop()

    return "\n".join(lines)


def build_semua_teknisi_today_report(target_date: datetime | None = None) -> str:
    stats = build_absen_stats(target_date)
    hadir_list = [nama for nama in stats["semua_teknisi"] if nama in stats["hadir_set"]]
    belum_list = list(stats["belum_absen_list"])
    contact_map = build_teknisi_telegram_contact_map()

    def format_name_line(nama: str) -> str:
        contact = get_teknisi_telegram_contact(nama, contact_map)
        username = contact.get("username", "").strip().lstrip("@")
        if username:
            return f"- {escape(nama)} @{escape(username)}"
        return f"- {escape(nama)}"

    hadir_lines = (
        "\n".join(format_name_line(nama) for nama in hadir_list)
        if hadir_list
        else "- Belum ada teknisi yang tercatat absen"
    )
    belum_lines = (
        "\n".join(format_name_line(nama) for nama in belum_list)
        if belum_list
        else "- Semua teknisi sudah absen"
    )
    ringkasan = (
        f"📅 Tanggal absen: {escape(stats['tanggal_absen'])}\n"
        f"✅ Sudah absen: {stats['hadir_count']} ({stats['persen_hadir']}%)\n"
        f"❌ Belum absen: {stats['belum_count']} ({stats['persen_belum']}%)\n"
        f"👥 Total teknisi: {stats['total_count']}"
    )
    return (
        f"{report_title('🤖 SEMUA TEKNISI HARI INI')}\n\n"
        f"{report_section('RINGKASAN', ringkasan)}\n\n"
        f"{report_section(f'SUDAH ABSEN ({len(hadir_list)} ORANG)', hadir_lines)}\n\n"
        f"{report_section(f'BELUM ABSEN ({len(belum_list)} ORANG)', belum_lines)}"
    )


def build_reminder_message(target_date: datetime | None = None) -> str:
    safe_sync_absent_to_rekap(target_date, "reminder grup")
    stats = build_absen_stats(target_date)
    target = target_date or get_target_absen_date()
    today_label = stats["tanggal_absen"]
    belum_preview = build_belum_absen_names_report(
        stats["belum_absen_list"],
        stats["job_real_stats"],
    )
    laporan_job_real_hadir = build_job_real_report_lines(
        stats["job_real_stats"],
        "persen_hadir",
    )

    return (
        f"🔔 Pengingat Absen Lensa\n"
        f"📅 Tanggal absen: {today_label}\n"
        f"⏳ {format_remaining_time(target)}\n\n"
        f"===============\n"
        f"✅ Sudah absen: {stats['hadir_count']} ({stats['persen_hadir']}%)\n"
        f"❌ Belum absen: {stats['belum_count']} ({stats['persen_belum']}%)\n"
        f"🟢 MASUK: {stats.get('masuk_count', 0)}\n"
        f"🏖 LIBUR: {stats.get('libur_count', 0)}\n"
        f"🟢 Di bawah jam 07:00: {stats['tepat_waktu_count']}\n"
        f"🟡 Telat absen: {stats['telat_count']}\n"
        f"⚪ Waktu tidak tersedia: {stats.get('waktu_tidak_tersedia_count', 0)}\n\n"
        f"===============\n"
        f"📊 Persentase status terisi per JOB ID REAL:\n"
        f"{laporan_job_real_hadir}\n\n"
        f"===============\n"
        f"📋 Laporan teknisi yang belum absen:\n"
        f"{belum_preview}\n\n"
        f"===============\n"
        f"Absen lensa sudah bisa dimulai dari jam 00:00."
    )


def build_pretty_reminder_message(target_date: datetime | None = None) -> str:
    safe_sync_absent_to_rekap(target_date, "reminder grup")
    stats = build_absen_stats(target_date)
    target = target_date or get_target_absen_date()
    ringkasan_utama = (
        f"👥 Wajib absen (DB aktif): {stats['total_count']}\n"
        f"🔗 NIK terbaca di TACC: {stats.get('tacc_matched_count', 0)}\n"
        f"✅ Sudah absen: {stats['hadir_count']} ({stats['persen_hadir']}%)\n"
        f"❌ Belum absen: {stats['belum_count']} ({stats['persen_belum']}%)\n"
        f"🟢 MASUK: {stats.get('masuk_count', 0)}\n"
        f"🏖 LIBUR: {stats.get('libur_count', 0)}\n"
        f"📝 CUTI/IZIN/SAKIT: "
        f"{stats.get('cuti_count', 0)}/{stats.get('izin_count', 0)}/{stats.get('sakit_count', 0)}\n"
        f"⏱ Tepat/Telat/Tanpa waktu: {stats['tepat_waktu_count']}/"
        f"{stats['telat_count']}/{stats.get('waktu_tidak_tersedia_count', 0)}"
    )
    belum_preview = build_belum_absen_names_report(
        stats["belum_absen_list"],
        stats["job_real_stats"],
    )
    return (
        f"{report_title('🔔 PENGINGAT KEHADIRAN · SA PALANGKARAYA')}\n"
        f"📅 Tanggal absen: {stats['tanggal_absen']}\n"
        f"⏳ {format_remaining_time(target)}\n\n"
        f"{report_section('RINGKASAN UTAMA', ringkasan_utama)}\n\n"
        f"{report_section('BELUM ABSEN PER REAL JOB', belum_preview)}"
    )


def build_pretty_belum_absen_message(target_date: datetime | None = None) -> str:
    stats = build_absen_stats(target_date)
    if not stats["belum_absen_list"]:
        return (
            f"{report_title('📋 BELUM ABSEN · SA PALANGKARAYA')}\n"
            f"📅 Tanggal: {stats['tanggal_absen']}\n\n"
            f"{REPORT_SEPARATOR}\n"
            f"✅ Semua teknisi sudah tercatat absen."
        )

    belum_preview = build_belum_absen_names_report(
        stats["belum_absen_list"],
        stats["job_real_stats"],
    )
    ringkasan = (
        f"🔴 Belum absen: {stats['belum_count']} ({stats['persen_belum']}%)\n"
        f"👥 Wajib absen (DB aktif): {stats['total_count']}\n"
        f"🔗 NIK terbaca di TACC: {stats.get('tacc_matched_count', 0)}\n"
        f"⏳ {format_remaining_time(target_date or get_target_absen_date())}"
    )
    return (
        f"{report_title('📋 BELUM ABSEN · SA PALANGKARAYA')}\n"
        f"📅 Tanggal: {stats['tanggal_absen']}\n\n"
        f"{report_section('RINGKASAN', ringkasan)}\n\n"
        f"{report_section('NAMA TEKNISI YANG BELUM ABSEN', belum_preview)}"
    )


def build_pretty_rekap_absen_message(target_date: datetime | None = None) -> str:
    safe_sync_absent_to_rekap(target_date, "rekap absen")
    stats = build_absen_stats(target_date)
    title = f"📋 REKAP KEHADIRAN SA PALANGKARAYA · {stats['tanggal_absen']}"
    laporan_grup = build_group_status_report(target_date)
    ringkasan = (
        f"👥 Wajib absen (DB aktif): {stats['total_count']}\n"
        f"🔗 NIK terbaca di TACC: {stats.get('tacc_matched_count', 0)}\n"
        f"✅ Sudah absen: {stats['hadir_count']} ({stats['persen_hadir']}%)\n"
        f"🔴 Belum absen: {stats['belum_count']} ({stats['persen_belum']}%)\n"
        f"🟢 MASUK: {stats.get('masuk_count', 0)}\n"
        f"🏖 LIBUR: {stats.get('libur_count', 0)}\n"
        f"📝 CUTI: {stats.get('cuti_count', 0)} · IZIN: {stats.get('izin_count', 0)} · SAKIT: {stats.get('sakit_count', 0)}\n"
        f"📌 Status lainnya: {stats.get('status_lainnya_count', 0)}\n"
        f"⏱ Tepat waktu: {stats['tepat_waktu_count']} · Telat: {stats['telat_count']} · "
        f"Tanpa waktu input: {stats.get('waktu_tidak_tersedia_count', 0)}"
    )
    return (
        f"{report_title(title)}\n\n"
        f"{report_section('RINGKASAN UTAMA', ringkasan)}\n\n"
        f"{report_section('RINGKASAN STATUS PER GRUP', laporan_grup)}"
    )


def build_pretty_rekap_telat_message(headers: list[str]) -> str:
    ranking = build_late_ranking(headers)
    if not ranking:
        return (
            f"{report_title('📊 REKAP TEKNISI PALING SERING TELAT')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            f"✅ Belum ada teknisi yang tercatat telat."
        )

    lines = [
        f"{index}. {escape(nama)} - {jumlah} kali"
        for index, (nama, jumlah) in enumerate(ranking[:20], start=1)
    ]
    ranking_text = "\n".join(lines)
    sisa = len(ranking) - min(len(ranking), 20)
    extra = f"\n... dan {sisa} teknisi lainnya." if sisa > 0 else ""
    return (
        f"{report_title('📊 REKAP TEKNISI PALING SERING TELAT')}\n\n"
        f"{report_section('PERINGKAT KETERLAMBATAN', ranking_text + extra)}"
    )


def build_pretty_final_report_intro(target_date: datetime | None = None) -> str:
    stats = build_absen_stats(target_date)
    quote = random.choice(KATA_BIJAK_AKHIR)
    ringkasan = (
        f"📅 Tanggal laporan: {stats['tanggal_absen']}\n"
        f"✅ Sudah absen: {stats['hadir_count']} ({stats['persen_hadir']}%)\n"
        f"❌ Belum absen: {stats['belum_count']} ({stats['persen_belum']}%)\n"
        f"🟢 Tepat waktu: {stats['tepat_waktu_count']}\n"
        f"🟡 Telat: {stats['telat_count']}"
    )
    return (
        f"{report_title('📣 LAPORAN AKHIR ABSEN LENSA JAM 14.00')}\n\n"
        f"{report_section('RINGKASAN PENUTUP', ringkasan)}\n\n"
        f"{report_section('MOTIVASI HARI INI', quote)}"
    )


def get_drive_access_token() -> str:
    creds = get_google_credentials()
    creds.refresh(Request())
    return str(creds.token)


def search_google_drive_items(query: str, page_size: int = 8) -> list[dict[str, Any]]:
    cleaned_query = normalize_text(query).strip()
    if not cleaned_query:
        return []

    token = get_drive_access_token()
    escaped_query = cleaned_query.replace("\\", "\\\\").replace("'", "\\'")
    q = (
        "trashed = false and "
        f"(name contains '{escaped_query}' or fullText contains '{escaped_query}')"
    )
    response = requests.get(
        "https://www.googleapis.com/drive/v3/files",
        headers={"Authorization": f"Bearer {token}"},
        params={
            "q": q,
            "pageSize": page_size,
            "includeItemsFromAllDrives": "true",
            "supportsAllDrives": "true",
            "fields": "files(id,name,mimeType,modifiedTime,webViewLink,parents)",
            "orderBy": "modifiedTime desc",
        },
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    return payload.get("files", [])


def build_drive_item_web_link(item: dict[str, Any]) -> str:
    web_link = str(item.get("webViewLink", "")).strip()
    item_id = str(item.get("id", "")).strip()
    mime_type = str(item.get("mimeType", "")).strip()
    if web_link:
        return web_link
    if not item_id:
        return ""
    if mime_type == "application/vnd.google-apps.folder":
        return f"https://drive.google.com/drive/folders/{item_id}"
    return f"https://drive.google.com/open?id={item_id}"


def download_drive_item_bytes(item_id: str, mime_type: str) -> bytes:
    token = get_drive_access_token()
    headers = {"Authorization": f"Bearer {token}"}

    if mime_type == "application/vnd.google-apps.document":
        response = requests.get(
            f"https://www.googleapis.com/drive/v3/files/{item_id}/export",
            headers=headers,
            params={"mimeType": "text/plain"},
            timeout=30,
        )
    elif mime_type == "application/vnd.google-apps.spreadsheet":
        response = requests.get(
            f"https://www.googleapis.com/drive/v3/files/{item_id}/export",
            headers=headers,
            params={"mimeType": "text/csv"},
            timeout=30,
        )
    else:
        response = requests.get(
            f"https://www.googleapis.com/drive/v3/files/{item_id}",
            headers=headers,
            params={"alt": "media"},
            timeout=30,
        )
    response.raise_for_status()
    return response.content


def extract_drive_item_text(item: dict[str, Any], max_chars: int = 12000) -> str:
    item_id = str(item.get("id", "")).strip()
    mime_type = str(item.get("mimeType", "")).strip()
    if not item_id or mime_type == "application/vnd.google-apps.folder":
        return ""

    raw_bytes = download_drive_item_bytes(item_id, mime_type)
    if not raw_bytes:
        return ""

    text_mime_prefixes = (
        "text/",
        "application/json",
        "application/xml",
    )
    if mime_type.startswith(text_mime_prefixes) or mime_type in {
        "application/vnd.google-apps.document",
        "application/vnd.google-apps.spreadsheet",
        "application/csv",
        "text/csv",
    }:
        return raw_bytes.decode("utf-8", errors="ignore")[:max_chars].strip()

    if mime_type == "application/pdf" and PdfReader is not None:
        try:
            reader = PdfReader(io.BytesIO(raw_bytes))
            chunks: list[str] = []
            for page in reader.pages[:10]:
                page_text = (page.extract_text() or "").strip()
                if page_text:
                    chunks.append(page_text)
                if sum(len(chunk) for chunk in chunks) >= max_chars:
                    break
            return "\n".join(chunks)[:max_chars].strip()
        except Exception:
            logger.exception("Gagal membaca isi PDF Drive")
            return ""

    return ""


def find_drive_document_items(query: str, limit: int = 3) -> list[dict[str, Any]]:
    items = search_google_drive_items(query, page_size=max(limit * 2, limit))
    document_items: list[dict[str, Any]] = []
    for item in items:
        mime_type = str(item.get("mimeType", "")).strip()
        if mime_type == "application/vnd.google-apps.folder":
            continue
        document_items.append(item)
        if len(document_items) >= limit:
            break
    return document_items


def question_requests_drive_reading(question: str) -> bool:
    normalized = normalize_text(question).lower()
    return any(
        keyword in normalized
        for keyword in (
            "ringkas drive",
            "ringkas file",
            "ringkas dokumen",
            "baca drive",
            "baca file",
            "baca dokumen",
            "isi dokumen",
            "isi file",
            "jelaskan dokumen",
            "jelaskan file",
            "summary dokumen",
            "resume dokumen",
        )
    )


def build_drive_document_context(query: str, limit: int = 3) -> str:
    items = find_drive_document_items(query, limit=limit)
    if not items:
        return ""

    parts: list[str] = []
    for index, item in enumerate(items, start=1):
        item_name = str(item.get("name", "")).strip() or "-"
        mime_type = str(item.get("mimeType", "")).strip()
        item_link = build_drive_item_web_link(item)
        item_text = extract_drive_item_text(item)
        parts.append(f"Dokumen {index}: {item_name}")
        parts.append(f"Mime type: {mime_type}")
        parts.append(f"Link: {item_link or '-'}")
        if item_text:
            parts.append("Cuplikan isi dokumen:")
            parts.append(item_text)
        else:
            parts.append("Catatan: isi dokumen belum bisa diekstrak otomatis dari file ini.")
        parts.append(REPORT_SEPARATOR)

    while parts and parts[-1] == REPORT_SEPARATOR:
        parts.pop()
    return "\n".join(parts)


def build_ai_drive_document_message(query: str, limit: int = 3) -> str:
    items = find_drive_document_items(query, limit=limit)
    if not items:
        return (
            f"{report_title('🤖 HASIL AI DOKUMEN DRIVE')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            f"❌ Dokumen Drive untuk kata kunci {escape(query)} tidak ditemukan."
        )

    sections: list[str] = []
    for item in items:
        item_name = escape(str(item.get("name", "-")))
        item_link = build_drive_item_web_link(item)
        item_text = extract_drive_item_text(item, max_chars=2500)
        body_lines = [
            f"📄 Dokumen: {item_name}",
            f"🔗 Link: <a href=\"{escape(item_link)}\">Buka Drive</a>" if item_link else "🔗 Link: -",
        ]
        if item_text:
            preview = escape(item_text[:1200])
            if len(item_text) > 1200:
                preview += "\n..."
            body_lines.append(f"🧠 Cuplikan isi:\n{preview}")
        else:
            body_lines.append("⚠️ Isi dokumen belum bisa diekstrak otomatis untuk tipe file ini.")
        sections.append("\n".join(body_lines))
    body = f"\n\n{REPORT_SEPARATOR}\n".join(sections)
    return (
        f"{report_title('🤖 HASIL AI DOKUMEN DRIVE')}\n\n"
        f"{report_section('RINGKASAN DOKUMEN', body)}"
    )


def build_ai_drive_search_message(query: str) -> str:
    items = search_google_drive_items(query)
    if not items:
        return (
            f"{report_title('🤖 HASIL AI GOOGLE DRIVE')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            f"❌ Tidak ada file atau folder Drive yang cocok untuk kata kunci: {escape(query)}"
        )

    lines: list[str] = []
    for item in items:
        name = escape(str(item.get("name", "-")))
        mime_type = str(item.get("mimeType", ""))
        modified_time = escape(str(item.get("modifiedTime", "-")))
        web_link = str(item.get("webViewLink", "")).strip()
        jenis = "Folder" if mime_type == "application/vnd.google-apps.folder" else "File"
        if not web_link and item.get("id"):
            if mime_type == "application/vnd.google-apps.folder":
                web_link = f"https://drive.google.com/drive/folders/{item['id']}"
            else:
                web_link = f"https://drive.google.com/open?id={item['id']}"

        lines.append(f"• <b>{name}</b>")
        lines.append(f"  Jenis: {jenis}")
        lines.append(f"  Update: {modified_time}")
        if web_link:
            lines.append(f"  Link: <a href=\"{escape(web_link)}\">Buka Drive</a>")
        lines.append(REPORT_SEPARATOR)

    while lines and lines[-1] == REPORT_SEPARATOR:
        lines.pop()

    body = "\n".join(lines)
    return (
        f"{report_title('🤖 HASIL AI GOOGLE DRIVE')}\n\n"
        f"{report_section(f'HASIL PENCARIAN: {escape(query)}', body)}"
    )


def is_real_ai_enabled() -> bool:
    return bool(get_live_ai_provider())


def get_live_ai_provider() -> str:
    provider = AI_PROVIDER
    if provider == "local":
        return ""
    if provider == "ollama":
        return "ollama" if OLLAMA_MODEL else ""
    if provider == "openai":
        return "openai" if OPENAI_API_KEY else ""
    if OLLAMA_MODEL:
        return "ollama"
    if OPENAI_API_KEY:
        return "openai"
    return ""


def get_live_ai_model() -> str:
    provider = get_live_ai_provider()
    if provider == "ollama":
        return OLLAMA_MODEL or "-"
    if provider == "openai":
        return OPENAI_MODEL or "-"
    return "-"


def get_live_ai_base_url() -> str:
    provider = get_live_ai_provider()
    if provider == "ollama":
        return OLLAMA_BASE_URL
    if provider == "openai":
        return OPENAI_API_BASE_URL
    return "-"


def get_live_ai_provider_label() -> str:
    provider = get_live_ai_provider()
    if provider == "ollama":
        return "Ollama"
    if provider == "openai":
        return "OpenAI"
    return "AI Lokal"


def set_last_ai_error(message: str = "") -> None:
    global LAST_AI_ERROR
    LAST_AI_ERROR = normalize_text(message).strip()


def get_last_ai_error() -> str:
    return LAST_AI_ERROR


def build_ai_diagnostic_message() -> str:
    provider = get_live_ai_provider()
    active_status = "YA" if provider else "TIDAK"
    key_preview = "-"
    if OPENAI_API_KEY:
        key_preview = f"{OPENAI_API_KEY[:7]}...{OPENAI_API_KEY[-4:]}" if len(OPENAI_API_KEY) >= 12 else "***"
    last_error = escape(get_last_ai_error() or "- belum ada error yang terekam")
    lines = [
        f"🔌 AI live aktif: {active_status}",
        f"⚙️ Konfigurasi provider: {escape(AI_PROVIDER)}",
        f"🧭 Provider aktif: {escape(get_live_ai_provider_label())}",
        f"🤖 Model aktif: {escape(get_live_ai_model())}",
        f"🌐 Base URL: {escape(get_live_ai_base_url())}",
        f"🧾 Error terakhir: {last_error}",
    ]
    if OPENAI_API_KEY:
        lines.append(f"🔑 OpenAI key terdeteksi: {escape(key_preview)}")
    if OLLAMA_MODEL:
        lines.append(f"🦙 Ollama model terdeteksi: {escape(OLLAMA_MODEL)}")
    body = "\n".join(lines)
    hint = (
        "Kalau AI live masih gagal, penyebab paling sering adalah Ollama belum jalan, model Ollama belum di-pull, "
        "API key OpenAI tidak valid, atau quota OpenAI habis."
    )
    return (
        f"{report_title('🧪 DIAGNOSA AI LIVE')}\n\n"
        f"{report_section('STATUS', body)}\n\n"
        f"{report_section('CATATAN', hint)}"
    )


def sanitize_ai_question(question: str) -> str:
    cleaned = normalize_text(question)
    cleaned = re.sub(r"(?i)^/ai\s*", "", cleaned).strip()
    return cleaned


def strip_html_report(text: str) -> str:
    without_breaks = text.replace("<br>", "\n").replace("<br/>", "\n").replace("<br />", "\n")
    without_tags = re.sub(r"<[^>]+>", "", without_breaks)
    return unescape(without_tags).strip()


def format_live_ai_message(text: str) -> str:
    safe = escape(text).replace("\n", "<br>")
    provider_label = get_live_ai_provider_label()
    return f"{report_title(f'🤖 AI LIVE - {provider_label.upper()}')}\n\n{safe}"


def clear_ai_conversation(conversation_key: str | None) -> None:
    if not conversation_key:
        return
    AI_PREVIOUS_RESPONSE_IDS.pop(conversation_key, None)
    AI_MESSAGE_HISTORY.pop(conversation_key, None)


def build_ai_conversation_key(
    chat_id: int | str | None,
    user_id: int | str | None = None,
    thread_id: int | str | None = None,
) -> str:
    return f"chat:{chat_id or 'unknown'}:user:{user_id or 'unknown'}:thread:{thread_id or 0}"


def extract_openai_text(payload: dict[str, Any]) -> str:
    output_text = str(payload.get("output_text", "")).strip()
    if output_text:
        return output_text

    chunks: list[str] = []
    for item in payload.get("output", []):
        if item.get("type") != "message":
            continue
        for content in item.get("content", []):
            content_type = str(content.get("type", "")).lower()
            if content_type in {"output_text", "text"}:
                text = str(content.get("text", "")).strip()
                if text:
                    chunks.append(text)
    return "\n".join(chunks).strip()


def get_ai_system_instructions() -> str:
    return (
        "Anda adalah AI operasional untuk sistem Absen Lensa. "
        "Gunakan Bahasa Indonesia yang natural, singkat, jelas, dan terasa seperti asisten yang benar-benar bisa diajak ngobrol. "
        "Gunakan hanya fakta dari bagian KONTEKS LOKAL untuk menjawab pertanyaan yang terkait absensi, teknisi, Google Drive, rekap, username, atau data internal. "
        "Jika konteks lokal tidak cukup untuk menjawab dengan pasti, katakan keterbatasannya secara jujur dan beri saran pertanyaan lanjutan yang lebih spesifik. "
        "Jangan mengarang jumlah, nama, tanggal, username, status, link Drive, atau data teknisi. "
        "Untuk sapaan ringan atau pertanyaan umum, tetap jawab hangat dan to the point."
    )


def build_live_ai_context_prompt(question: str, context_text: str) -> str:
    return (
        f"Waktu lokal: {datetime.now(LOCAL_TIMEZONE).strftime('%d/%m/%Y %H:%M:%S')} WIB\n\n"
        f"KONTEKS LOKAL:\n{context_text}\n\n"
        f"PERTANYAAN USER:\n{question}"
    )


def append_ai_message_history(conversation_key: str | None, role: str, content: str) -> None:
    if not conversation_key:
        return
    history = AI_MESSAGE_HISTORY.get(conversation_key, [])
    history.append({"role": role, "content": content})
    AI_MESSAGE_HISTORY[conversation_key] = history[-12:]


def call_ollama_live_ai(question: str, context_text: str, conversation_key: str | None = None) -> str:
    system_prompt = (
        f"{get_ai_system_instructions()}\n\n"
        f"KONTEKS LOKAL TERBARU:\n{context_text}"
    )
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    messages.extend(AI_MESSAGE_HISTORY.get(conversation_key or "", []))
    messages.append({"role": "user", "content": question})

    payload: dict[str, Any] = {
        "model": OLLAMA_MODEL,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": 0.2,
        },
    }
    try:
        response = requests.post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json=payload,
            timeout=OLLAMA_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        response_payload = response.json()
        message = response_payload.get("message") or {}
        text = str(message.get("content", "")).strip()
        if not text:
            raise ValueError("Ollama tidak mengembalikan teks jawaban.")
        append_ai_message_history(conversation_key, "user", question)
        append_ai_message_history(conversation_key, "assistant", text)
        set_last_ai_error("")
        return text
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else "?"
        response_text = ""
        if exc.response is not None:
            try:
                response_text = exc.response.text[:500]
            except Exception:
                response_text = ""
        detail = f"HTTP {status_code}"
        if response_text:
            detail = f"{detail} - {response_text}"
        set_last_ai_error(detail)
        raise
    except requests.RequestException as exc:
        set_last_ai_error(str(exc))
        raise
    except Exception as exc:
        set_last_ai_error(str(exc))
        raise


def call_openai_live_ai(question: str, context_text: str, conversation_key: str | None = None) -> str:
    headers = {
        "Authorization": f"Bearer {OPENAI_API_KEY}",
        "Content-Type": "application/json",
    }
    instructions = get_ai_system_instructions()
    prompt = build_live_ai_context_prompt(question, context_text)

    payload: dict[str, Any] = {
        "model": OPENAI_MODEL,
        "instructions": instructions,
        "input": prompt,
    }
    previous_response_id = AI_PREVIOUS_RESPONSE_IDS.get(conversation_key or "")
    if previous_response_id:
        payload["previous_response_id"] = previous_response_id

    try:
        response = requests.post(
            f"{OPENAI_API_BASE_URL}/responses",
            headers=headers,
            json=payload,
            timeout=OPENAI_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        response_payload = response.json()
        text = extract_openai_text(response_payload)
        if not text:
            raise ValueError("AI live tidak mengembalikan teks jawaban.")

        response_id = str(response_payload.get("id", "")).strip()
        if conversation_key and response_id:
            AI_PREVIOUS_RESPONSE_IDS[conversation_key] = response_id
        set_last_ai_error("")
        return text
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else "?"
        response_text = ""
        if exc.response is not None:
            try:
                response_text = exc.response.text[:500]
            except Exception:
                response_text = ""
        detail = f"HTTP {status_code}"
        if response_text:
            detail = f"{detail} - {response_text}"
        set_last_ai_error(detail)
        raise
    except requests.RequestException as exc:
        set_last_ai_error(str(exc))
        raise
    except Exception as exc:
        set_last_ai_error(str(exc))
        raise


def build_ai_help_message() -> str:
    contoh = "\n".join(
        [
            "- /ai siapa yang belum absen hari ini",
            "- /ai tampilkan rekap absen hari ini",
            "- /ai siapa yang paling sering telat",
            "- /ai cari NIK 25030220",
            "- /ai data NUGROHO ATMOJO",
            "- /ai evident NUGROHO ATMOJO",
            "- /ai anggota B2C",
            "- /ai sto PLK, PYM",
            "- /ai drive SOP LENSA",
            "- /ai ringkas dokumen drive SOP LENSA",
            "- /aireset untuk reset sesi obrolan AI",
            "- /aidiag untuk cek status AI live",
        ]
    )
    provider = get_live_ai_provider()
    if provider == "ollama":
        mode_label = f"AI Live (Ollama - {OLLAMA_MODEL})"
    elif provider == "openai":
        mode_label = f"AI Live (OpenAI - {OPENAI_MODEL})"
    else:
        mode_label = "AI Lokal (rule-based)"
    return (
        f"{report_title('🤖 AI ABSEN LENSA')}\n\n"
        f"{REPORT_SEPARATOR}\n"
        f"Mode aktif: {escape(mode_label)}\n"
        "Saya bisa bantu jawab dari database PostgreSQL ArenHost (teknisi, absensi, rekap, OPS, log), Google Drive, dan fallback Sheet bila diperlukan.\n\n"
        "Contoh pertanyaan:\n"
        f"{contoh}"
    )


def build_menu_message() -> str:
    from bot_menu import page
    return page('all')[0]

def build_status_saya_message(chat_id: str, username: str) -> str:
    matched_names = find_teknisi_by_telegram_identity(chat_id=chat_id, username=username)
    if not matched_names:
        return (
            f"{report_title('🙋 STATUS SAYA')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "Akun Telegram ini belum terhubung ke data teknisi.\n"
            "Silakan lakukan /isi sekali atau isi USERNAME/CHAT ID di master teknisi."
        )

    target_date = get_target_absen_date()
    tanggal_absen = target_date.strftime("%d/%m/%Y")
    sections: list[str] = []
    for nama in matched_names:
        latest_absen = get_latest_absen_for_teknisi(nama)
        if latest_absen.get("tanggal_absen") == tanggal_absen:
            body_lines = [
                f"📅 Tanggal absen: {escape(tanggal_absen)}",
                f"📌 Keterangan: {escape(latest_absen.get('keterangan', '-') or '-')}",
                f"📝 Status absen: {escape(latest_absen.get('status_absen', '-') or '-')}",
                f"🕒 Waktu input: {escape(latest_absen.get('timestamp', '-') or '-')}",
            ]
            if latest_absen.get("stream"):
                body_lines.append(f"🧭 Stream: {escape(latest_absen['stream'])}")
            sections.append(report_section(f"✅ {nama}", "\n".join(body_lines)))
        else:
            sections.append(
                report_section(
                    f"⏳ {nama}",
                    f"📅 Tanggal absen: {escape(tanggal_absen)}\n❌ Absensi Anda belum tercatat hari ini.",
                )
            )

    return f"{report_title('🙋 STATUS SAYA')}\n\n" + "\n\n".join(sections)


def build_leaderboard_message(limit: int = 10) -> str:
    if db_read_available():
        try:
            end_date = datetime.now(LOCAL_TIMEZONE)
            start_date = end_date - timedelta(days=365)
            db_rows = postgres_store.fetch_attendance_between_dates(start_date, end_date)
            if db_rows:
                stats_by_name: dict[str, dict[str, int]] = {}
                seen_daily: set[tuple[str, str]] = set()
                for row in db_rows:
                    nama = str(row.get("full_name") or "").strip()
                    tanggal = str(row.get("attendance_date_text") or row.get("attendance_date") or "").strip()
                    if not nama or not tanggal or (nama, tanggal) in seen_daily:
                        continue

                    seen_daily.add((nama, tanggal))
                    bucket = stats_by_name.setdefault(nama, {"tepat_waktu": 0, "telat": 0, "total": 0})
                    bucket["total"] += 1
                    status_waktu = str(row.get("status_waktu") or "").upper()
                    if bool(row.get("is_late")) or "TELAT" in status_waktu or "TERLAMBAT" in status_waktu:
                        bucket["telat"] += 1
                    else:
                        bucket["tepat_waktu"] += 1

                if stats_by_name:
                    ranking = sorted(
                        stats_by_name.items(),
                        key=lambda item: (-item[1]["tepat_waktu"], item[1]["telat"], -item[1]["total"], item[0]),
                    )
                    lines: list[str] = []
                    for index, (nama, data) in enumerate(ranking[:limit], start=1):
                        ratio = round((data["tepat_waktu"] / data["total"]) * 100, 1) if data["total"] else 0.0
                        lines.append(
                            f"{index}. {escape(nama)} - Tepat waktu {data['tepat_waktu']}x | Telat {data['telat']}x | Skor {ratio}%"
                        )
                    ranking_text = "\n".join(lines)
                    return (
                        f"{report_title('🏆 LEADERBOARD DISIPLIN')}\n\n"
                        f"{report_section('PERINGKAT TEKNISI PALING DISIPLIN', ranking_text)}"
                    )
        except Exception as exc:
            mark_db_read_error(exc, "Leaderboard PostgreSQL ArenHost")
            logger.warning("Gagal membaca leaderboard dari PostgreSQL ArenHost, fallback FORM/cache", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return (
            f"{report_title('🏆 LEADERBOARD DISIPLIN')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "❌ Belum ada histori absensi di database utama."
        )

    headers = sheet_call("row_values", 1)
    all_rows = sheet_call("get_all_values")
    nama_column = get_nama_teknisi_column_index(headers)
    timestamp_column = get_timestamp_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)
    if nama_column is None or timestamp_column is None or tanggal_column is None:
        return (
            f"{report_title('🏆 LEADERBOARD DISIPLIN')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "❌ Data absensi belum cukup untuk membuat leaderboard."
        )

    stats_by_name: dict[str, dict[str, int]] = {}
    seen_daily: set[tuple[str, str]] = set()
    for row in all_rows[1:]:
        nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        tanggal = row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
        timestamp_value = row[timestamp_column - 1].strip() if len(row) >= timestamp_column else ""
        if not nama or not tanggal or (nama, tanggal) in seen_daily:
            continue

        parsed = parse_sheet_timestamp(timestamp_value)
        if parsed is None:
            continue

        seen_daily.add((nama, tanggal))
        bucket = stats_by_name.setdefault(nama, {"tepat_waktu": 0, "telat": 0, "total": 0})
        bucket["total"] += 1
        if is_late_submission(parsed):
            bucket["telat"] += 1
        else:
            bucket["tepat_waktu"] += 1

    if not stats_by_name:
        return (
            f"{report_title('🏆 LEADERBOARD DISIPLIN')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "❌ Belum ada histori absensi yang bisa dirangking."
        )

    ranking = sorted(
        stats_by_name.items(),
        key=lambda item: (-item[1]["tepat_waktu"], item[1]["telat"], -item[1]["total"], item[0]),
    )
    lines: list[str] = []
    for index, (nama, data) in enumerate(ranking[:limit], start=1):
        ratio = round((data["tepat_waktu"] / data["total"]) * 100, 1) if data["total"] else 0.0
        lines.append(
            f"{index}. {escape(nama)} - Tepat waktu {data['tepat_waktu']}x | Telat {data['telat']}x | Skor {ratio}%"
        )

    ranking_text = "\n".join(lines)
    return (
        f"{report_title('🏆 LEADERBOARD DISIPLIN')}\n\n"
        f"{report_section('PERINGKAT TEKNISI PALING DISIPLIN', ranking_text)}"
    )


def build_riwayat_saya_message(chat_id: str, username: str, limit: int = 7) -> str:
    matched_names = find_teknisi_by_telegram_identity(chat_id=chat_id, username=username)
    if not matched_names:
        return (
            f"{report_title('🗂️ RIWAYAT ABSEN SAYA')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "Akun Telegram ini belum terhubung ke data teknisi."
        )

    if db_read_available():
        try:
            rows: list[tuple[float, str]] = []
            for nama in matched_names:
                for row in postgres_store.fetch_recent_attendance_for_name(nama, limit):
                    input_time = row.get("input_time") or row.get("input_timestamp")
                    sort_value = input_time.timestamp() if isinstance(input_time, datetime) else 0.0
                    lines = [
                        f"👤 {escape(str(row.get('full_name') or nama))}",
                        f"📅 {escape(str(row.get('attendance_date_text') or '-'))}",
                        f"🕒 {escape(str(row.get('input_time_text') or '-'))}",
                        f"📌 {escape(str(row.get('keterangan') or '-'))}",
                        f"📝 {escape(str(row.get('status_absen') or '-'))}",
                        f"🧭 {escape(str(row.get('stream') or '-'))}",
                    ]
                    rows.append((sort_value, "\n".join(lines)))

            rows.sort(key=lambda item: item[0], reverse=True)
            if rows:
                sections = [
                    report_section(f"ENTRI {index}", body)
                    for index, (_, body) in enumerate(rows[:limit], start=1)
                ]
                return f"{report_title('🗂️ RIWAYAT ABSEN SAYA')}\n\n" + "\n\n".join(sections)
        except Exception as exc:
            mark_db_read_error(exc, "Riwayat saya PostgreSQL ArenHost")
            logger.warning("Gagal membaca riwayat saya dari PostgreSQL ArenHost, fallback FORM/cache", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return (
            f"{report_title('🗂️ RIWAYAT ABSEN SAYA')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "❌ Belum ada histori absensi untuk akun ini di database utama."
        )

    headers = sheet_call("row_values", 1)
    all_rows = sheet_call("get_all_values")
    nama_column = get_nama_teknisi_column_index(headers)
    timestamp_column = get_timestamp_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)
    keterangan_column = find_form_column_index(headers, "keterangan", "status")
    status_absen_column = find_form_column_index(headers, "status absen")
    stream_column = find_form_column_index(headers, "stream")
    if nama_column is None:
        return (
            f"{report_title('🗂️ RIWAYAT ABSEN SAYA')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "❌ Kolom nama teknisi tidak ditemukan."
        )

    rows: list[tuple[datetime | None, str]] = []
    matched_set = set(matched_names)
    for row in all_rows[1:]:
        nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        if nama not in matched_set:
            continue
        timestamp_value = row[timestamp_column - 1].strip() if timestamp_column and len(row) >= timestamp_column else ""
        tanggal_value = row[tanggal_column - 1].strip() if tanggal_column and len(row) >= tanggal_column else ""
        keterangan = row[keterangan_column - 1].strip() if keterangan_column and len(row) >= keterangan_column else "-"
        status_absen = row[status_absen_column - 1].strip() if status_absen_column and len(row) >= status_absen_column else "-"
        stream = row[stream_column - 1].strip() if stream_column and len(row) >= stream_column else "-"
        parsed = parse_sheet_timestamp(timestamp_value)
        lines = [
            f"👤 {escape(nama)}",
            f"📅 {escape(tanggal_value or '-')}",
            f"🕒 {escape(timestamp_value or '-')}",
            f"📌 {escape(keterangan or '-')}",
            f"📝 {escape(status_absen or '-')}",
            f"🧭 {escape(stream or '-')}",
        ]
        rows.append((parsed, "\n".join(lines)))

    rows.sort(key=lambda item: item[0] or datetime.min, reverse=True)
    if not rows:
        return (
            f"{report_title('🗂️ RIWAYAT ABSEN SAYA')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "❌ Belum ada histori absensi untuk akun ini."
        )

    sections = [
        report_section(f"ENTRI {index}", body)
        for index, (_, body) in enumerate(rows[:limit], start=1)
    ]
    return f"{report_title('🗂️ RIWAYAT ABSEN SAYA')}\n\n" + "\n\n".join(sections)


def get_group_member_contacts(group_name: str) -> list[dict[str, str]]:
    contacts: list[dict[str, str]] = []
    for record in get_teknisi_master_records():
        nama = str(record.get("_display_nama") or find_record_value(record, "nama teknisi", "nama", "teknisi")).strip()
        real_job = find_record_value(record, "job id real", "real job", "real_job")
        if map_real_job_to_report_group(real_job) != group_name:
            continue
        contact = get_teknisi_telegram_contact(nama)
        chat_id = str(contact.get("chat_id", "")).strip()
        username = str(contact.get("username", "")).strip().lstrip("@")
        if chat_id:
            contacts.append({"nama": nama, "chat_id": chat_id, "username": username})
    unique: dict[str, dict[str, str]] = {}
    for item in contacts:
        unique[item["chat_id"]] = item
    return list(unique.values())


def find_form_column_index(headers: list[str], *aliases: str) -> int | None:
    for index, header in enumerate(headers, start=1):
        if header_matches(header, *aliases):
            return index
    return None


def get_latest_absen_for_teknisi(nama_teknisi: str) -> dict[str, str]:
    if db_read_available():
        try:
            rows = postgres_store.fetch_recent_attendance_for_name(nama_teknisi, 1)
            if rows:
                row = rows[0]
                return {
                    "timestamp": str(row.get("input_time_text") or ""),
                    "tanggal_absen": str(row.get("attendance_date_text") or ""),
                    "keterangan": str(row.get("keterangan") or ""),
                    "stream": str(row.get("stream") or ""),
                    "status_absen": str(row.get("status_absen") or ""),
                    "freetext": "",
                    "evident": str(row.get("evident_file_name") or row.get("evident_filename") or row.get("evident_path") or ""),
                }
        except Exception as exc:
            mark_db_read_error(exc, "Absen terakhir PostgreSQL ArenHost")
            logger.warning("Gagal membaca absen terakhir dari PostgreSQL ArenHost, fallback FORM/cache", exc_info=exc)

    if not GSHEET_READ_FALLBACK_ENABLED:
        return {}

    headers = sheet_call("row_values", 1)
    all_rows = sheet_call("get_all_values")
    nama_column = get_nama_teknisi_column_index(headers)
    if nama_column is None:
        return {}

    timestamp_column = get_timestamp_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)
    keterangan_column = find_form_column_index(headers, "keterangan", "status")
    stream_column = find_form_column_index(headers, "stream")
    status_absen_column = find_form_column_index(headers, "status absen")
    freetext_column = find_form_column_index(headers, "freetext")
    evident_column = get_evident_column_index(headers)

    latest_payload: dict[str, str] = {}
    latest_dt: datetime | None = None

    for row in all_rows[1:]:
        existing_nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        if existing_nama != nama_teknisi:
            continue

        timestamp_value = row[timestamp_column - 1].strip() if timestamp_column and len(row) >= timestamp_column else ""
        parsed_dt = parse_sheet_timestamp(timestamp_value)
        if parsed_dt is None:
            tanggal_value = row[tanggal_column - 1].strip() if tanggal_column and len(row) >= tanggal_column else ""
            parsed_dt = parse_sheet_timestamp(tanggal_value)

        if latest_dt is not None and parsed_dt is not None and parsed_dt <= latest_dt:
            continue
        if latest_dt is not None and parsed_dt is None:
            continue

        latest_dt = parsed_dt or datetime.min.replace(tzinfo=None)
        latest_payload = {
            "timestamp": timestamp_value,
            "tanggal_absen": row[tanggal_column - 1].strip() if tanggal_column and len(row) >= tanggal_column else "",
            "keterangan": row[keterangan_column - 1].strip() if keterangan_column and len(row) >= keterangan_column else "",
            "stream": row[stream_column - 1].strip() if stream_column and len(row) >= stream_column else "",
            "status_absen": row[status_absen_column - 1].strip() if status_absen_column and len(row) >= status_absen_column else "",
            "freetext": row[freetext_column - 1].strip() if freetext_column and len(row) >= freetext_column else "",
            "evident": row[evident_column - 1].strip() if evident_column and len(row) >= evident_column else "",
        }

    return latest_payload


def find_teknisi_candidates(query: str) -> list[str]:
    query_key = normalize_name_key(query)
    if not query_key:
        return []

    candidates: list[str] = []
    query_tokens = [token for token in query_key.split() if token]
    for record in get_teknisi_master_records():
        nama = find_record_value(record, "nama teknisi", "nama", "teknisi")
        display_name = str(record.get("_display_nama", "")).strip()
        searchable_values = [normalize_name_key(nama), normalize_name_key(display_name)]
        if query_key in searchable_values:
            candidates.append(display_name or nama)
            continue
        if any(query_key in value for value in searchable_values if value):
            candidates.append(display_name or nama)
            continue
        if query_tokens and any(all(token in value for token in query_tokens) for value in searchable_values if value):
            candidates.append(display_name or nama)

    return list(dict.fromkeys([candidate for candidate in candidates if candidate]))


def find_teknisi_by_nik(nik: str) -> str | None:
    clean_nik = nik.strip()
    for record in get_teknisi_master_records():
        if find_record_value(record, "nik").strip() == clean_nik:
            return str(record.get("_display_nama") or find_record_value(record, "nama teknisi", "nama", "teknisi")).strip()
    return None


def build_ai_teknisi_profile_message(nama_teknisi: str) -> str:
    profile = get_teknisi_profile(nama_teknisi)
    latest_absen = get_latest_absen_for_teknisi(nama_teknisi)
    identitas_lines = [
        f"👤 Nama: {escape(nama_teknisi)}",
        f"🆔 NIK: {escape(profile.get('nik', '-') or '-')}",
        f"🧰 JOB ID REAL: {escape(profile.get('real_job', '-') or '-')}",
        f"🏢 STO: {escape(profile.get('sto', '-') or '-')}",
        f"👨‍💻 Username: @{escape(profile.get('telegram_username', '-'))}" if profile.get("telegram_username") else "👨‍💻 Username: -",
        f"💬 Chat ID: {escape(profile.get('telegram_chat_id', '-') or '-')}",
    ]

    if latest_absen:
        absen_lines = [
            f"🕒 Waktu input: {escape(latest_absen.get('timestamp', '-') or '-')}",
            f"📅 Tanggal absen: {escape(latest_absen.get('tanggal_absen', '-') or '-')}",
            f"📌 Keterangan: {escape(latest_absen.get('keterangan', '-') or '-')}",
            f"📝 Status absen: {escape(latest_absen.get('status_absen', '-') or '-')}",
            f"🧭 Stream: {escape(latest_absen.get('stream', '-') or '-')}",
        ]
        if latest_absen.get("freetext"):
            absen_lines.append(f"🗒️ Freetext: {escape(latest_absen['freetext'])}")
    else:
        absen_lines = ["- Belum ada histori absen yang ditemukan."]

    profil_text = "\n".join(identitas_lines)
    absen_text = "\n".join(absen_lines)

    return (
        f"{report_title('🤖 HASIL AI TEKNISI')}\n\n"
        f"{report_section('PROFIL TEKNISI', profil_text)}\n\n"
        f"{report_section('ABSENSI TERAKHIR', absen_text)}"
    )


def build_ai_evident_message(nama_teknisi: str) -> str:
    latest_absen = get_latest_absen_for_teknisi(nama_teknisi)
    if not latest_absen:
        return (
            f"{report_title('🤖 HASIL AI EVIDENT')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            f"❌ Belum ditemukan histori evident untuk {escape(nama_teknisi)}."
        )

    evident_value = latest_absen.get("evident", "").strip()
    if not evident_value:
        evident_value = "-"

    body = "\n".join(
        [
            f"👤 Nama: {escape(nama_teknisi)}",
            f"🕒 Waktu input: {escape(latest_absen.get('timestamp', '-') or '-')}",
            f"📅 Tanggal absen: {escape(latest_absen.get('tanggal_absen', '-') or '-')}",
            f"📎 Evident: {escape(evident_value)}",
        ]
    )
    return (
        f"{report_title('🤖 HASIL AI EVIDENT')}\n\n"
        f"{report_section('EVIDENT TERAKHIR', body)}"
    )


def build_ai_group_members_message(group_name: str) -> str:
    members: list[str] = []
    for record in get_teknisi_master_records():
        nama = str(record.get("_display_nama") or find_record_value(record, "nama teknisi", "nama", "teknisi")).strip()
        real_job = find_record_value(record, "job id real", "real job", "real_job")
        if map_real_job_to_report_group(real_job) == group_name:
            profile = get_teknisi_profile(nama)
            username = profile.get("telegram_username", "").strip().lstrip("@")
            if username:
                members.append(f"- {escape(nama)} @{escape(username)}")
            else:
                members.append(f"- {escape(nama)}")

    if not members:
        return (
            f"{report_title('🤖 HASIL AI GRUP')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            f"❌ Tidak ada data teknisi untuk grup {escape(group_name)}."
        )

    body = f"👥 Total teknisi: {len(members)}\n\n" + "\n".join(members)
    return (
        f"{report_title(f'🤖 ANGGOTA {group_name}')}\n\n"
        f"{report_section('DAFTAR TEKNISI', body)}"
    )


def build_ai_sto_members_message(sto_query: str) -> str:
    sto_key = normalize_text(sto_query).upper()
    members: list[str] = []
    for record in get_teknisi_master_records():
        nama = str(record.get("_display_nama") or find_record_value(record, "nama teknisi", "nama", "teknisi")).strip()
        sto_value = find_record_value(record, "sto")
        if sto_key and sto_key == normalize_text(sto_value).upper():
            profile = get_teknisi_profile(nama)
            real_job = profile.get("real_job", "") or "-"
            members.append(f"- {escape(nama)} | {escape(real_job)}")

    if not members:
        return (
            f"{report_title('🤖 HASIL AI STO')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            f"❌ Tidak ada teknisi yang cocok untuk STO {escape(sto_query)}."
        )

    body = f"🏢 STO: {escape(sto_query)}\n👥 Total teknisi: {len(members)}\n\n" + "\n".join(members)
    return (
        f"{report_title('🤖 HASIL AI STO')}\n\n"
        f"{report_section('DAFTAR TEKNISI', body)}"
    )


def build_local_ai_response(question: str) -> str:
    normalized = normalize_text(question).lower()
    if not normalized:
        return build_ai_help_message()

    if any(
        keyword in normalized
        for keyword in (
            "semua nama teknisi",
            "semua teknisi",
            "kirim semua nama teknisi",
            "daftar semua teknisi",
        )
    ) and ("sudah absen" in normalized or "belum absen" in normalized or "hari ini" in normalized):
        return build_semua_teknisi_today_report()

    drive_match = re.search(
        r"(?i)\b(?:drive|gdrive|google drive|file|folder|dokumen)\b\s*(.*)$",
        question,
    )
    if drive_match and drive_match.group(1).strip():
        return build_ai_drive_search_message(drive_match.group(1).strip())

    if any(keyword in normalized for keyword in ("belum absen", "belum hadir", "siapa belum", "teknisi belum")):
        return build_pretty_belum_absen_message()

    if any(keyword in normalized for keyword in ("rekap", "ringkasan", "summary")) and "telat" not in normalized:
        return build_pretty_rekap_absen_message()

    if "telat" in normalized or "terlambat" in normalized:
        headers = list(FORM_ABSEN_DEFAULT_HEADERS)
        if not db_read_available() and GSHEET_READ_FALLBACK_ENABLED and FORM_ABSEN_LIVE_READ_ENABLED:
            headers = sheet_call("row_values", 1)
        return build_pretty_rekap_telat_message(headers)

    if any(keyword in normalized for keyword in ("anggota b2c", "daftar b2c", "teknisi b2c")):
        return build_ai_group_members_message("B2C")
    if any(keyword in normalized for keyword in ("anggota b2b", "daftar b2b", "teknisi b2b")):
        return build_ai_group_members_message("B2B")
    if any(keyword in normalized for keyword in ("anggota provisioning", "daftar provisioning", "teknisi provisioning")):
        return build_ai_group_members_message("PROVISIONING")
    if any(keyword in normalized for keyword in ("anggota myrep", "daftar myrep", "teknisi myrep")):
        return build_ai_group_members_message("MYREP")
    if any(keyword in normalized for keyword in ("anggota maintenance", "daftar maintenance", "teknisi maintenance")):
        return build_ai_group_members_message("MAINTENANCE")
    if any(keyword in normalized for keyword in ("anggota wilsus", "daftar wilsus", "teknisi wilsus")):
        return build_ai_group_members_message("WILSUS")

    sto_match = re.search(r"(?i)\bsto\s+(.+)$", question)
    if sto_match:
        return build_ai_sto_members_message(sto_match.group(1).strip())

    nik_match = re.search(r"\b\d{5,}\b", question)
    if nik_match:
        matched_name = find_teknisi_by_nik(nik_match.group(0))
        if matched_name:
            return build_ai_teknisi_profile_message(matched_name)
        return (
            f"{report_title('🤖 HASIL AI')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            f"❌ NIK {escape(nik_match.group(0))} tidak ditemukan di master teknisi."
        )

    cleaned_question = re.sub(
        r"(?i)\b(ai|data|teknisi|cari|nik|siapa|profil|info|tentang|atas nama)\b",
        " ",
        question,
    )
    candidates = find_teknisi_candidates(cleaned_question)
    if len(candidates) == 1:
        if "evident" in normalized or "bukti" in normalized or "lampiran" in normalized:
            return build_ai_evident_message(candidates[0])
        return build_ai_teknisi_profile_message(candidates[0])
    if len(candidates) > 1:
        preview = "\n".join(f"- {escape(name)}" for name in candidates[:10])
        extra = ""
        if len(candidates) > 10:
            extra = f"\n- dan {len(candidates) - 10} kandidat lainnya"
        return (
            f"{report_title('🤖 HASIL AI')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "Saya menemukan beberapa nama yang mirip. Coba lebih spesifik:\n"
            f"{preview}{extra}"
        )

    return (
        f"{report_title('🤖 HASIL AI')}\n\n"
        f"{REPORT_SEPARATOR}\n"
        "Saya belum menemukan jawaban yang cocok dari data operasional saat ini.\n\n"
        "Coba pertanyaan seperti:\n"
        "- siapa yang belum absen hari ini\n"
        "- tampilkan rekap absen hari ini\n"
        "- siapa yang paling sering telat\n"
        "- cari NIK 25030220\n"
        "- data NUGROHO ATMOJO\n"
        "- evident NUGROHO ATMOJO\n"
        "- anggota B2C\n"
        "- sto PLK, PYM\n"
        "- drive SOP LENSA"
    )


def build_ai_response(
    question: str,
    conversation_key: str | None = None,
    extra_context: str = "",
) -> str:
    cleaned_question = sanitize_ai_question(question)
    if not cleaned_question:
        return build_ai_help_message()

    if not is_real_ai_enabled():
        if question_requests_drive_reading(cleaned_question):
            drive_match = re.search(
                r"(?i)\b(?:drive|gdrive|google drive|file|folder|dokumen)\b\s*(.*)$",
                cleaned_question,
            )
            if drive_match and drive_match.group(1).strip():
                return build_ai_drive_document_message(drive_match.group(1).strip())
        return build_local_ai_response(cleaned_question)

    local_context = strip_html_report(build_local_ai_response(cleaned_question))
    if question_requests_drive_reading(cleaned_question):
        drive_match = re.search(
            r"(?i)\b(?:drive|gdrive|google drive|file|folder|dokumen)\b\s*(.*)$",
            cleaned_question,
        )
        if drive_match and drive_match.group(1).strip():
            drive_context = build_drive_document_context(drive_match.group(1).strip())
            if drive_context:
                local_context = f"{local_context}\n\nKONTEKS DOKUMEN DRIVE:\n{drive_context}"
    if extra_context.strip():
        local_context = f"{local_context}\n\nKONTEKS TAMBAHAN USER:\n{extra_context.strip()}"
    provider = get_live_ai_provider()
    try:
        if provider == "ollama":
            live_text = call_ollama_live_ai(
                cleaned_question,
                local_context,
                conversation_key=conversation_key,
            )
        else:
            live_text = call_openai_live_ai(
                cleaned_question,
                local_context,
                conversation_key=conversation_key,
            )
        return format_live_ai_message(live_text)
    except Exception as exc:
        logger.exception("AI live gagal, fallback ke AI lokal", exc_info=exc)
        reason = get_last_ai_error()
        reason_line = f"Alasan terakhir: {escape(reason)}\n\n" if reason else ""
        fallback = build_local_ai_response(cleaned_question)
        warning = (
            f"{report_title('⚠️ AI LIVE SEMENTARA TIDAK TERSEDIA')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            f"{reason_line}"
            "Saya balikan dulu ke mode AI lokal berbasis data sheet.\n\n"
        )
        return warning + fallback


def build_personal_belum_absen_message(
    nama_teknisi: str,
    target_date: datetime | None = None,
) -> str:
    target = target_date or get_target_absen_date()
    tanggal_absen = target.strftime("%d/%m/%Y")
    profile = get_teknisi_profile(nama_teknisi)
    return (
        f"{report_title('🔔 PENGINGAT KEHADIRAN PERSONAL')}\n"
        f"👤 {escape(nama_teknisi)}\n"
        f"📅 Tanggal absen: {tanggal_absen}\n"
        f"🧰 JOB ID REAL: {escape(profile.get('real_job', '-') or '-')}\n"
        f"🏢 STO: {escape(profile.get('sto', '-') or '-')}\n"
        f"⏳ {escape(format_remaining_time(target))}\n\n"
        f"{REPORT_SEPARATOR}\n"
        f"NIK Anda belum memiliki status absen di Tactical hari ini. "
        f"Mohon segera melakukan absen sebelum jam {LATE_CUTOFF_HOUR:02d}:00 WIB. "
        "Reminder berhenti otomatis setelah status MASUK/LIBUR/CUTI/IZIN/SAKIT terbaca."
    )


async def send_personal_belum_absen_reminders(
    bot: Any,
    target_date: datetime | None = None,
) -> None:
    # Personal reminders are fail-closed: never fall back to stale/static contacts
    # when the active SA Palangkaraya + latest TACC roster cannot be verified.
    target = target_date or get_target_absen_date()
    eligible = await asyncio.to_thread(fetch_valid_db_tacc_technicians, target)
    if not eligible:
        logger.warning("Reminder personal dilewati: master DB aktif SA Palangkaraya kosong/tidak tersedia")
        return
    eligible_names = {
        normalize_name_key(str(row.get("full_name") or ""))
        for row in eligible
        if normalize_name_key(str(row.get("full_name") or ""))
    }
    stats = await asyncio.to_thread(build_absen_stats, target_date)
    contact_map = await build_teknisi_telegram_contact_map_async()
    for nama in stats["belum_absen_list"]:
        if normalize_name_key(nama) not in eligible_names:
            continue
        contact = contact_map.get(nama, {"username": "", "chat_id": ""})
        chat_id = str(contact.get("chat_id", "")).strip()
        username = str(contact.get("username", "")).strip().lstrip("@")
        if not chat_id:
            continue

        personal_message = await asyncio.to_thread(build_personal_belum_absen_message, nama, target_date)
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=personal_message,
                parse_mode="HTML",
            )
            await log_bot_usage(
                None,
                "PERSONAL_REMINDER",
                status="SENT",
                detail=f"{nama} | {chat_id}",
                extra_payload={
                    "chat_id": chat_id,
                    "chat_type": "private",
                    "username": username,
                    "full_name": nama,
                },
                bot=None,
            )
        except Exception as exc:
            logger.warning("Gagal mengirim reminder personal ke %s", nama, exc_info=exc)
            await log_bot_usage(
                None,
                "PERSONAL_REMINDER",
                status="ERROR",
                detail=f"{nama} | {exc}",
                extra_payload={
                    "chat_id": chat_id,
                    "chat_type": "private",
                    "username": username,
                    "full_name": nama,
                },
                bot=None,
            )


def _split_briefing_detail_messages(
    target: datetime,
    grouped_actions: dict[str, list[str]],
    total_actions: int,
) -> list[str]:
    title = (
        f"{report_title('⏳ MASUK TETAPI BELUM BRIEFING')}\n"
        f"SA PALANGKARAYA · {target:%d/%m/%Y}\n"
        f"Total: {total_actions} teknisi"
    )
    if not grouped_actions:
        return [f"{title}\n\n✅ Tidak ada teknisi MASUK yang belum memiliki briefing valid."]

    sections: list[str] = []
    for real_job, entries in sorted(grouped_actions.items()):
        sections.append(
            f"<b>{escape(real_job)} — {len(entries)}</b>\n" + "\n".join(entries)
        )

    chunks: list[str] = []
    current = ""
    for section in sections:
        candidate = f"{current}\n\n{section}".strip()
        if current and len(candidate) > 3300:
            chunks.append(current)
            current = section
        else:
            current = candidate
    if current:
        chunks.append(current)

    count = len(chunks)
    return [
        f"{title}{f' · Bagian {index}/{count}' if count > 1 else ''}\n\n{chunk}"
        for index, chunk in enumerate(chunks, start=1)
    ]


def build_briefing_group_report(target_date: datetime | None = None) -> dict[str, Any]:
    target = target_date or datetime.now(LOCAL_TIMEZONE)
    technicians = fetch_valid_db_tacc_technicians(target)
    briefing_rows = (
        postgres_store.fetch_briefing_attendance_for_date(target)
        if postgres_store is not None
        else []
    )
    attendance_stats = build_absen_stats(target, technicians_override=technicians)
    status_by_name = attendance_stats.get("status_by_name") or {}
    status_counts = attendance_stats.get("status_counts") or {}
    briefing_by_technician = {
        int(row.get("technician_id") or 0): row for row in briefing_rows
    }
    tactical_by_nik: dict[str, dict[str, Any]] = {}
    if postgres_store is not None:
        for row in postgres_store.fetch_tactical_status_for_date(target):
            nik = postgres_store.normalize_nik(row.get("nik"))
            if nik:
                tactical_by_nik[nik] = row

    grouped: dict[str, dict[str, int]] = {}
    grouped_actions: dict[str, list[str]] = {}
    masuk_count = valid_count = missing_count = rejected_count = late_missing_count = 0
    from briefing_rules import evidence_time
    deadline = target.replace(
        hour=evidence_time(target).hour,
        minute=BRIEFING_DEADLINE_MINUTE,
        second=0,
        microsecond=0,
    )

    for technician in technicians:
        full_name = normalize_text(str(technician.get("full_name") or ""))
        if status_by_name.get(full_name) != "MASUK":
            continue
        masuk_count += 1
        real_job = (
            normalize_real_job_label(str(technician.get("job_id_real") or ""))
            or "TIDAK DIKETAHUI"
        )
        bucket = grouped.setdefault(
            real_job,
            {"masuk": 0, "valid": 0, "missing": 0, "rejected": 0},
        )
        bucket["masuk"] += 1
        briefing = briefing_by_technician.get(int(technician.get("id") or 0), {})
        validation_status = str(
            briefing.get("validation_status") or "NOT_SUBMITTED"
        ).upper()
        if validation_status == "VALID":
            bucket["valid"] += 1
            valid_count += 1
            continue

        action_state = "missing"
        marker = "•"
        suffix = ""
        if validation_status == "REJECTED":
            action_state = "rejected"
            marker = "❌"
            reason = normalize_text(str(briefing.get("validation_reason") or ""))
            suffix = f" — ditolak: {escape(reason)}" if reason else " — evidence ditolak"
            rejected_count += 1
        else:
            absence_reason = normalize_text(str(briefing.get("absence_reason") or ""))
            if absence_reason:
                marker = "⚠️"
                suffix = f" — alasan {escape(absence_reason)} tidak sesuai status MASUK"
            missing_count += 1
        bucket[action_state] += 1

        nik = postgres_store.normalize_nik(technician.get("nik")) if postgres_store else ""
        presence_at = tactical_by_nik.get(nik, {}).get("presence_at")
        if isinstance(presence_at, datetime):
            localized_presence = (
                presence_at.replace(tzinfo=LOCAL_TIMEZONE)
                if presence_at.tzinfo is None
                else presence_at.astimezone(LOCAL_TIMEZONE)
            )
            if localized_presence > deadline:
                late_missing_count += 1
                if validation_status != "REJECTED" and not briefing.get("absence_reason"):
                    marker = "🕙"
                    suffix = f" — MASUK terlambat {localized_presence:%H:%M} WIB"

        username = normalize_text(str(technician.get("telegram_username") or "")).lstrip("@")
        contact = f" @{escape(username)}" if username else " — Telegram belum terdaftar"
        grouped_actions.setdefault(real_job, []).append(
            f"{marker} {escape(full_name or '-')}" + contact + suffix
        )

    non_masuk_count = sum(
        int(status_counts.get(status) or 0)
        for status in ("LIBUR", "CUTI", "IZIN", "SAKIT", "STATUS LAINNYA")
    )
    belum_status_count = int(status_counts.get("BELUM ADA STATUS") or 0)
    compliance = round((valid_count / masuk_count) * 100, 1) if masuk_count else 0.0
    summary_lines = [
        report_title("📋 REKAP KEHADIRAN & BRIEFING · SA PALANGKARAYA"),
        f"📅 {target:%d/%m/%Y} · Batas 08:30 WIB",
        f"🕘 Diperbarui {datetime.now(LOCAL_TIMEZONE):%H:%M} WIB",
        "",
        "<b>RINGKASAN PERSONEL</b>",
        f"👥 Total teknisi aktif DB: {len(technicians)}",
        f"🟢 Lensa MASUK (Tactical): {masuk_count}",
        f"🟠 Lensa Non-MASUK: {non_masuk_count}",
        f"⚪ Belum terbaca di Tactical: {belum_status_count}",
        "",
        "<b>KEPATUHAN BRIEFING</b>",
        f"🎯 Wajib briefing: {masuk_count}",
        f"✅ Briefing valid: {valid_count}",
        f"⏳ Belum mengirim: {missing_count}",
        f"❌ Evidence ditolak: {rejected_count}",
        f"🕙 MASUK terlambat & belum valid: {late_missing_count}",
        f"📈 Kehadiran briefing: {compliance:.1f}%",
        "",
        "<b>RINGKASAN PER REAL JOB</b>",
        "<pre>REAL JOB              M   V   B   X",
    ]
    for real_job, values in sorted(grouped.items()):
        label = real_job.removeprefix("TEKNISI_")[:20]
        summary_lines.append(
            f"{label:<20} {values['masuk']:>2}  {values['valid']:>2}  "
            f"{values['missing']:>2}  {values['rejected']:>2}"
        )
    summary_lines.extend([
        "</pre>",
        "<i>M=MASUK · V=Valid · B=Belum · X=Ditolak</i>",
        "",
        "Catatan: hanya teknisi berstatus Tactical MASUK yang dihitung wajib briefing.",
    ])
    action_total = missing_count + rejected_count
    return {
        "summary": "\n".join(summary_lines),
        "details": _split_briefing_detail_messages(
            target, grouped_actions, action_total
        ),
        "counts": {
            "technicians": len(technicians),
            "masuk": masuk_count,
            "non_masuk": non_masuk_count,
            "belum_status": belum_status_count,
            "valid": valid_count,
            "missing": missing_count,
            "rejected": rejected_count,
            "late_missing": late_missing_count,
        },
    }


def build_briefing_recap_message(target_date: datetime | None = None) -> str:
    return str(build_briefing_group_report(target_date)["summary"])


async def send_briefing_personal_reminders(
    context: ContextTypes.DEFAULT_TYPE,
    pending_only: bool = False,
    present_only: bool = False,
) -> None:
    if postgres_store is None:
        return
    target = datetime.now(LOCAL_TIMEZONE)
    briefing_rows = await asyncio.to_thread(postgres_store.fetch_briefing_attendance_for_date, target)
    status_by_id = {int(row["technician_id"]): str(row.get("validation_status") or "").upper() for row in briefing_rows}
    technicians = await asyncio.to_thread(fetch_valid_db_tacc_technicians, target)
    attendance_stats = await asyncio.to_thread(build_absen_stats, target)
    present_names = {
        normalize_name_key(name)
        for name in attendance_stats.get("masuk_set", set())
        if normalize_name_key(name)
    }
    for technician in technicians:
        technician_id = int(technician.get("id") or 0)
        if pending_only and status_by_id.get(technician_id) == "VALID":
            continue
        if present_only and normalize_name_key(str(technician.get("full_name") or "")) not in present_names:
            continue
        chat_id = str(technician.get("telegram_chat_id") or technician.get("chat_id") or technician.get("telegram_user_id") or "").strip()
        if not chat_id:
            continue
        reminder_label = "REMINDER AWAL" if present_only else ("REMINDER TERAKHIR" if pending_only else "REMINDER AWAL")
        message = (
            f"{report_title('📸 ABSEN BRIEFING · ' + reminder_label)}\n"
            f"👤 {escape(str(technician.get('full_name') or '-'))}\n"
            f"🏢 {escape(str(technician.get('service_area') or '-'))} · STO {escape(str(technician.get('sto') or '-'))}\n"
            f"🧰 Real Job: {escape(normalize_real_job_label(str(technician.get('job_id_real') or '')) or '-')}\n\n"
            "Catat hadir kegiatan sebelum 10:00 melalui /hadirkegiatan. "
            "Upload evidence melalui /briefing sebagai FILE asli. Batas upload 10:00 WIB; sesudahnya ditandai terlambat."
        )
        try:
            await context.bot.send_message(chat_id=chat_id, text=message, parse_mode="HTML")
            await asyncio.sleep(0.05)
        except Exception as exc:
            logger.warning("Reminder briefing gagal dikirim ke %s: %s", technician.get("full_name"), exc)


async def send_briefing_initial_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    # At 06:00 attendance reminders go to absent technicians; briefing reminders
    # only go to technicians already present, preventing two simultaneous messages.
    await send_briefing_personal_reminders(context, pending_only=True, present_only=True)


async def send_briefing_final_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    await send_briefing_personal_reminders(
        context,
        pending_only=True,
        present_only=True,
    )


def load_briefing_group_message_refs() -> dict[str, Any]:
    try:
        if not BRIEFING_GROUP_MESSAGE_REFS_PATH.exists():
            return {}
        payload = json.loads(
            BRIEFING_GROUP_MESSAGE_REFS_PATH.read_text(encoding="utf-8")
        )
        return payload if isinstance(payload, dict) else {}
    except Exception:
        logger.warning("Gagal membaca referensi pesan briefing grup", exc_info=True)
        return {}


def save_briefing_group_message_refs(refs: dict[str, Any]) -> None:
    try:
        BRIEFING_GROUP_MESSAGE_REFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        retained_keys = sorted(refs)[-14:]
        retained = {key: refs[key] for key in retained_keys}
        temporary = BRIEFING_GROUP_MESSAGE_REFS_PATH.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(retained, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(BRIEFING_GROUP_MESSAGE_REFS_PATH)
    except Exception:
        logger.warning("Gagal menyimpan referensi pesan briefing grup", exc_info=True)


async def upsert_briefing_group_message(
    bot_instance: Any,
    *,
    chat_id: str,
    message_id: int | None,
    text: str,
) -> int:
    if message_id:
        try:
            await bot_instance.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                parse_mode="HTML",
            )
            return int(message_id)
        except TelegramError as exc:
            if "message is not modified" in str(exc).lower():
                return int(message_id)
            logger.warning(
                "Pesan briefing %s tidak dapat diedit; kirim pengganti",
                message_id,
                exc_info=exc,
            )
    sent = await bot_instance.send_message(
        chat_id=chat_id,
        text=text,
        parse_mode="HTML",
    )
    return int(sent.message_id)


async def send_briefing_group_recap(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not GROUP_CHAT_ID:
        return
    target = datetime.now(LOCAL_TIMEZONE)
    report = await asyncio.to_thread(build_briefing_group_report, target)
    refs = load_briefing_group_message_refs()
    date_key = target.strftime("%Y-%m-%d")
    existing = refs.get(date_key) if isinstance(refs.get(date_key), dict) else {}
    summary_id = await upsert_briefing_group_message(
        context.bot,
        chat_id=GROUP_CHAT_ID,
        message_id=int(existing.get("summary_id") or 0) or None,
        text=str(report["summary"]),
    )
    existing_detail_ids = [
        int(value)
        for value in (existing.get("detail_ids") or [])
        if str(value).isdigit()
    ]
    detail_ids: list[int] = []
    for index, detail in enumerate(report["details"]):
        detail_ids.append(
            await upsert_briefing_group_message(
                context.bot,
                chat_id=GROUP_CHAT_ID,
                message_id=(
                    existing_detail_ids[index]
                    if index < len(existing_detail_ids)
                    else None
                ),
                text=str(detail),
            )
        )
    for stale_message_id in existing_detail_ids[len(detail_ids) :]:
        try:
            await context.bot.delete_message(
                chat_id=GROUP_CHAT_ID,
                message_id=stale_message_id,
            )
        except TelegramError:
            logger.warning(
                "Pesan detail briefing lama %s tidak dapat dihapus",
                stale_message_id,
                exc_info=True,
            )
    refs[date_key] = {
        "chat_id": str(GROUP_CHAT_ID),
        "summary_id": summary_id,
        "detail_ids": detail_ids,
        "updated_at": target.isoformat(),
    }
    save_briefing_group_message_refs(refs)


async def send_final_report_to_group(
    bot: Any,
    chat_id: str,
    target_date: datetime | None = None,
) -> None:
    rekap_absen_message = await asyncio.to_thread(build_pretty_rekap_absen_message, target_date)
    belum_absen_message = await asyncio.to_thread(build_pretty_belum_absen_message, target_date)
    # Two concise messages: validated summary, then only actionable names/tags.
    messages = [rekap_absen_message, belum_absen_message]
    for message in messages:
        await bot.send_message(
            chat_id=chat_id,
            text=message,
            parse_mode="HTML",
        )


async def save_telegram_file(update: Update, form_data: dict[str, str]) -> tuple[str, str, str]:
    UPLOAD_DIR.mkdir(exist_ok=True)

    if update.message is None:
        raise ValueError("Pesan Telegram tidak tersedia")

    if update.message.photo:
        telegram_file = await update.message.photo[-1].get_file()
        extension = ".jpg"
        file_unique_id = telegram_file.file_unique_id
    elif update.message.document:
        telegram_file = await update.message.document.get_file()
        original_name = update.message.document.file_name or telegram_file.file_unique_id
        _, extension = os.path.splitext(original_name)
        file_unique_id = telegram_file.file_unique_id
        extension = extension or ".bin"
    else:
        raise ValueError("Pesan tidak mengandung file yang didukung")

    nama_label = slugify_file_part(form_data.get("nama_teknisi", "TEKNISI"))
    keterangan_label = slugify_file_part(form_data.get("keterangan", "EVIDENT").title())
    tanggal_label = datetime.now(LOCAL_TIMEZONE).strftime("%d%m%y")
    file_name = f"{nama_label}_{keterangan_label}_{tanggal_label}{extension}"
    date_dir = UPLOAD_DIR / datetime.now(LOCAL_TIMEZONE).strftime("%Y%m%d")
    date_dir.mkdir(parents=True, exist_ok=True)
    target_path = date_dir / file_name

    await telegram_file.download_to_drive(str(target_path))
    target_path.with_suffix(target_path.suffix + ".uid").write_text(file_unique_id, encoding="utf-8")
    return file_name, str(target_path.resolve()), file_unique_id


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    context.user_data["monthly_ps_started"] = True
    await log_bot_usage(update, "/start", bot=context.bot)
    await update.message.reply_text(
        "🤖 Absen Lensa sebelum jam 07:00 pagi.\n"
        "Gunakan /isi untuk input absen.\n"
        "Gunakan /kegiatan untuk Hadir/Tidak Hadir, foto kamera langsung, dan keterangan.\n"
        "Hadir sebelum 10:00 WIB; evidence setelah 10:00 WIB tetap tersimpan sebagai terlambat.\n"
        "Gunakan /menu untuk melihat fitur lengkap bot.\n"
        "Unduh PS bulanan: /ps_bulan 10 2026 (pengguna baru juga dapat menggunakan).",
        reply_markup=ReplyKeyboardRemove(),
    )


async def activity_attendance_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from kegiatan_app import kegiatan_command
    await kegiatan_command(update, context)

async def deliver_attendance_notifications(context: ContextTypes.DEFAULT_TYPE) -> None:
    lock = context.bot_data.setdefault("attendance_notification_lock", asyncio.Lock())
    async with lock:
        await _deliver_attendance_notifications(context)


async def _deliver_attendance_notifications(context: ContextTypes.DEFAULT_TYPE) -> None:
    import attendance_control
    try:
        notifications = await asyncio.to_thread(attendance_control.pending_notifications)
        for notification in notifications:
            try:
                message = escape(notification['message'])
                message = re.sub(r'tg://user\?id=(\d+)', r'<a href="tg://user?id=\1">Profil Telegram</a>', message)
                from kegiatan_notifications import send_notification
                await send_notification(context.bot, notification, message)
                await asyncio.to_thread(attendance_control.mark_sent, notification['id'])
            except Exception:
                logger.exception("Notifikasi jadwal %s belum terkirim", notification['id'])
    except Exception:
        logger.exception("Gagal membaca antrean notifikasi jadwal")


async def scheduled_attendance_control(context: ContextTypes.DEFAULT_TYPE) -> None:
    import attendance_control
    try:
        await asyncio.to_thread(attendance_control.queue_report)
        await deliver_attendance_notifications(context)
    except Exception:
        logger.exception("Gagal menyusun reminder jadwal terpadu")


async def briefing_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    from kegiatan_app import kegiatan_command
    await kegiatan_command(update, context)
    return ConversationHandler.END

async def briefing_evidence_submit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    from kegiatan_app import kegiatan_command
    await kegiatan_command(update, context)
    return ConversationHandler.END

async def isi(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return ConversationHandler.END
    await update.message.reply_text(
        "⏳ Saya cek data absen dan akun Telegram dulu...",
        reply_markup=ReplyKeyboardRemove(),
    )
    await log_bot_usage(update, "/isi", bot=context.bot)
    context.user_data.clear()

    target_date = get_target_absen_date()
    tanggal_absen = target_date.strftime("%d/%m/%Y")
    headers: list[str] | None = None
    if FORM_ABSEN_LIVE_READ_ENABLED and not db_read_available():
        try:
            headers = await async_sheet_call("row_values", 1)
        except Exception as exc:
            logger.warning("Gagal membaca header FORM ABSEN awal untuk /isi, lanjutkan dengan fallback: %s", exc, exc_info=exc)
    if not headers:
        cached_rows = load_form_absen_values_cache()
        headers = cached_rows[0] if cached_rows else list(FORM_ABSEN_DEFAULT_HEADERS)

    try:
        teknisi_options = await get_available_teknisi_options_for_today_async()
    except Exception as exc:
        logger.exception("Gagal membuka data awal /isi", exc_info=exc)
        await update.message.reply_text(
            "❌ Data absen sedang lambat/gagal dibaca dari database maupun fallback data.\n"
            "Coba ulang /isi beberapa saat lagi. Bot tetap aktif, hanya sumber data sedang bermasalah.",
            reply_markup=ReplyKeyboardRemove(),
        )
        return ConversationHandler.END

    if not teknisi_options:
        await update.message.reply_text(
            "✅ Semua teknisi untuk tanggal target ini sudah tercatat absen.",
            reply_markup=ReplyKeyboardRemove(),
        )
        return ConversationHandler.END

    if update.effective_user is not None:
        telegram_id = str(update.effective_user.id)
        duplicate_user_absen: dict[str, str] = {}
        if headers is not None:
            duplicate_user_absen = await get_telegram_user_absen_for_date_async(
                telegram_id,
                tanggal_absen,
                headers,
            )
        if duplicate_user_absen:
            nama_info = duplicate_user_absen.get("nama_teknisi", "").strip()
            suffix = f" atas nama {nama_info}" if nama_info else ""
            await update.message.reply_text(
                f"⚠️ User Telegram ini sudah melakukan absen{suffix} pada tanggal {tanggal_absen}.\n"
                "Silakan absen lagi esok hari.",
                reply_markup=ReplyKeyboardRemove(),
            )
            return ConversationHandler.END

        resolution = await resolve_teknisi_for_absen_async(
            chat_id=telegram_id,
            username=update.effective_user.username or "",
            available_today=teknisi_options,
        )
        status = resolution["status"]
        if status == "resolved":
            nama_teknisi = resolution["nama_teknisi"]
            form_data = await initialize_form_data_for_teknisi_async(context, nama_teknisi)
            stream_info = form_data.get("stream", "").strip() or "-"
            await update.message.reply_text(
                f"👤 Teknisi terdeteksi: {nama_teknisi}\n"
                f"🧰 Stream otomatis: {stream_info}\n\n"
                "📌 Pilih KETERANGAN:",
                reply_markup=make_keyboard(KETERANGAN_OPTIONS),
            )
            return STATE_KETERANGAN
        if status == "already_absen":
            await update.message.reply_text(
                f"✅ Absensi atas nama {resolution['nama_teknisi']} sudah tercatat untuk tanggal target ini.",
                reply_markup=ReplyKeyboardRemove(),
            )
            return ConversationHandler.END
        if status == "ambiguous":
            candidate_options = resolution["options"]
            context.user_data["isi_candidate_options"] = candidate_options
            await update.message.reply_text(
                "👤 Akun Telegram ini cocok ke lebih dari satu teknisi.\n"
                "Silakan pilih nama teknisi Anda:",
                reply_markup=make_keyboard(candidate_options),
            )
            return STATE_TEKNISI
        if status == "ambiguous_absent":
            await update.message.reply_text(
                "✅ Semua nama teknisi yang terhubung ke akun Telegram ini sudah tercatat absen untuk tanggal target.",
                reply_markup=ReplyKeyboardRemove(),
            )
            return ConversationHandler.END
        if status == "unlinked":
            if ALLOW_UNLINKED_ISI_MANUAL_SELECTION:
                context.user_data["isi_candidate_options"] = teknisi_options
                await update.message.reply_text(
                    "⚠️ Akun Telegram ini belum terhubung otomatis.\n"
                    "Untuk sementara, silakan pilih nama teknisi Anda:",
                    reply_markup=make_keyboard(teknisi_options),
                )
                return STATE_TEKNISI

            context.user_data["pending_registration"] = {
                "nik": "",
                "sto": "",
                "service_area": "",
            }
            await update.message.reply_text(
                "⚠️ Akun Telegram ini belum terhubung ke data teknisi.\n"
                "Masukkan NIK Anda untuk diajukan ke owner.",
                reply_markup=ReplyKeyboardRemove(),
            )
            return STATE_PENDING_NIK

    await update.message.reply_text(
        "👤 Pilih NAMA TEKNISI:",
        reply_markup=make_keyboard(teknisi_options),
    )
    return STATE_TEKNISI


async def pilih_teknisi(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_TEKNISI

    teknisi_options = await get_current_isi_teknisi_options_async(context)
    nama_teknisi = normalize_text(update.message.text)
    if nama_teknisi not in teknisi_options:
        await update.message.reply_text(
            "⚠️ Nama teknisi tidak ada di daftar. Silakan pilih dari tombol yang tersedia.",
            reply_markup=make_keyboard(teknisi_options),
        )
        return STATE_TEKNISI

    form_data = await initialize_form_data_for_teknisi_async(context, nama_teknisi)
    stream_info = form_data.get("stream", "").strip() or "-"
    context.user_data.pop("isi_candidate_options", None)
    await update.message.reply_text(
        f"👤 Nama teknisi: {nama_teknisi}\n"
        f"🧰 Stream otomatis: {stream_info}\n\n"
        "📌 Pilih KETERANGAN:",
        reply_markup=make_keyboard(KETERANGAN_OPTIONS),
    )
    return STATE_KETERANGAN


async def pilih_keterangan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_KETERANGAN

    keterangan = normalize_text(update.message.text).upper()
    if keterangan not in KETERANGAN_OPTIONS:
        await update.message.reply_text(
            "⚠️ Keterangan tidak valid. Pilih dari tombol yang tersedia.",
            reply_markup=make_keyboard(KETERANGAN_OPTIONS),
        )
        return STATE_KETERANGAN

    context.user_data["form_data"]["keterangan"] = keterangan
    if keterangan in KENDALA_FREETEXT_OPTIONS:
        await update.message.reply_text(
            "📝 Tulis penjelasan kendalanya dengan bebas.",
            reply_markup=ReplyKeyboardRemove(),
        )
        return STATE_KENDALA

    await update.message.reply_text(
        "📎 Kirim EVIDENT LENSA dalam bentuk foto atau file.",
        reply_markup=ReplyKeyboardRemove(),
    )
    return STATE_EVIDENT


async def isi_kendala_freetext(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_KENDALA

    freetext = normalize_text(update.message.text)
    if not freetext:
        await update.message.reply_text("⚠️ Penjelasan kendala tidak boleh kosong.")
        return STATE_KENDALA

    context.user_data["form_data"]["freetext"] = freetext
    await update.message.reply_text(
        "📎 Kirim EVIDENT LENSA dalam bentuk foto atau file.",
        reply_markup=ReplyKeyboardRemove(),
    )
    return STATE_EVIDENT


async def isi_pending_nik(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_PENDING_NIK

    nik = re.sub(r"\D+", "", update.message.text)
    if len(nik) < 5:
        await update.message.reply_text("⚠️ NIK tidak valid. Masukkan NIK Anda dengan benar.")
        return STATE_PENDING_NIK

    pending_data = context.user_data.setdefault("pending_registration", {})
    pending_data["nik"] = nik
    sto_options = await get_pending_sto_options_async()
    if sto_options:
        await update.message.reply_text(
            "🏢 Pilih STO Anda:",
            reply_markup=make_dynamic_keyboard(sto_options, placeholder="Pilih STO"),
        )
    else:
        await update.message.reply_text(
            "🏢 Tulis STO Anda:",
            reply_markup=ReplyKeyboardRemove(),
        )
    return STATE_PENDING_STO


async def isi_pending_sto(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_PENDING_STO

    sto = normalize_text(update.message.text).upper()
    if not sto:
        await update.message.reply_text("⚠️ STO tidak boleh kosong.")
        return STATE_PENDING_STO

    pending_data = context.user_data.setdefault("pending_registration", {})
    pending_data["sto"] = sto
    service_area_options = await get_pending_service_area_options_async()
    if service_area_options:
        await update.message.reply_text(
            "🗺️ Pilih Service Area Anda:",
            reply_markup=make_dynamic_keyboard(
                service_area_options,
                placeholder="Pilih Service Area",
            ),
        )
    else:
        await update.message.reply_text(
            "🗺️ Tulis Service Area Anda:",
            reply_markup=ReplyKeyboardRemove(),
        )
    return STATE_PENDING_SERVICE_AREA


async def isi_pending_service_area(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_PENDING_SERVICE_AREA

    service_area = normalize_text(update.message.text).upper()
    if not service_area:
        await update.message.reply_text("⚠️ Service Area tidak boleh kosong.")
        return STATE_PENDING_SERVICE_AREA

    pending_data = context.user_data.setdefault("pending_registration", {})
    pending_data["service_area"] = service_area
    return await submit_pending_approval_request(update, context)


async def pilih_stream(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_STREAM

    stream = normalize_text(update.message.text).upper()
    valid_streams = {item.upper(): item for item in STREAM_OPTIONS}
    if stream not in valid_streams:
        await update.message.reply_text(
            "⚠️ Stream tidak valid. Pilih dari tombol yang tersedia.",
            reply_markup=make_keyboard(STREAM_OPTIONS),
        )
        return STATE_STREAM

    context.user_data["form_data"]["stream"] = valid_streams[stream]
    await update.message.reply_text(
        "📎 Kirim EVIDENT LENSA dalam bentuk foto atau file.",
        reply_markup=ReplyKeyboardRemove(),
    )
    return STATE_EVIDENT


async def simpan_evident(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return STATE_EVIDENT

    if not update.message.photo and not update.message.document:
        await update.message.reply_text("⚠️ Kirim foto atau file untuk EVIDENT LENSA.")
        return STATE_EVIDENT

    headers: list[str] | None = None
    if FORM_ABSEN_LIVE_READ_ENABLED and not db_read_available():
        try:
            headers = await async_sheet_call("row_values", 1)
        except Exception as exc:
            logger.warning(
                "Gagal membaca header FORM ABSEN saat simpan evident /isi, lanjutkan dengan fallback: %s",
                exc,
                exc_info=exc,
            )
    if not headers:
        cached_rows = load_form_absen_values_cache()
        headers = cached_rows[0] if cached_rows else list(FORM_ABSEN_DEFAULT_HEADERS)

    try:
        if update.message.photo:
            file_unique_id = update.message.photo[-1].file_unique_id
        else:
            file_unique_id = update.message.document.file_unique_id

        if await asyncio.to_thread(is_duplicate_evident, file_unique_id, headers):
            context.user_data.clear()
            await log_bot_usage(
                update,
                "/isi",
                status="REJECTED_DUPLICATE_EVIDENT",
                detail="Foto/file evident sudah pernah diinput",
                bot=context.bot,
            )
            await update.message.reply_text(
                "⚠️ Foto/file ini sudah pernah diinput.\nData tidak disimpan. Gunakan /isi untuk mulai lagi.",
                reply_markup=ReplyKeyboardRemove(),
            )
            return ConversationHandler.END

        form_data = context.user_data["form_data"]
        if not form_data.get("stream", "").strip():
            form_data["stream"] = await get_auto_stream_for_teknisi_async(form_data.get("nama_teknisi", ""))
        submit_time = datetime.now()
        form_data["waktu_input"] = submit_time.strftime("%d/%m/%Y %H:%M:%S")
        form_data["tanggal_absen"] = submit_time.strftime("%d/%m/%Y")
        form_data["telegram_id"] = str(update.effective_user.id) if update.effective_user else ""
        terlambat = is_late_submission(submit_time)
        form_data["status_waktu"] = (
            f"TERLAMBAT (>{LATE_CUTOFF_HOUR:02d}:00)"
            if terlambat
            else "TEPAT WAKTU"
        )
        if form_data["keterangan"] in KENDALA_FREETEXT_OPTIONS:
            form_data["status_absen"] = form_data["keterangan"]
        elif form_data["keterangan"] == "LIBUR":
            form_data["status_absen"] = "LIBUR"
        else:
            form_data["status_absen"] = (
                "TELAT ABSEN"
                if terlambat
                else "ABSEN DI BAWAH JAM 7 PAGI"
            )
        jumlah_telat = await asyncio.to_thread(
            count_late_submissions_for_teknisi,
            form_data["nama_teknisi"],
            headers,
        )
        form_data["jumlah_telat"] = str(jumlah_telat + (1 if terlambat else 0))

        if await is_duplicate_teknisi_on_same_date_async(
            form_data["nama_teknisi"],
            form_data["tanggal_absen"],
            headers,
        ):
            context.user_data.clear()
            await log_bot_usage(
                update,
                "/isi",
                status="REJECTED_DUPLICATE_TANGGAL",
                detail=f"{form_data['nama_teknisi']} sudah absen pada {form_data['tanggal_absen']}",
                bot=context.bot,
            )
            await update.message.reply_text(
                "⚠️ Teknisi ini sudah tercatat pada tanggal yang sama.\nData tidak disimpan. Gunakan /isi untuk mulai lagi.",
                reply_markup=ReplyKeyboardRemove(),
            )
            return ConversationHandler.END

        if form_data["telegram_id"] and await is_duplicate_telegram_user_on_same_date_async(
            form_data["telegram_id"],
            form_data["tanggal_absen"],
            headers,
        ):
            existing_absen = await get_telegram_user_absen_for_date_async(
                form_data["telegram_id"],
                form_data["tanggal_absen"],
                headers,
            )
            context.user_data.clear()
            await log_bot_usage(
                update,
                "/isi",
                status="REJECTED_DUPLICATE_TELEGRAM_ID",
                detail=(
                    f"Telegram ID {form_data['telegram_id']} sudah absen "
                    f"pada {form_data['tanggal_absen']} "
                    f"({existing_absen.get('nama_teknisi', '-')})"
                ),
                bot=context.bot,
            )
            await update.message.reply_text(
                "⚠️ User Telegram ini sudah melakukan absen hari ini.\n"
                "Silakan absen lagi esok hari.",
                reply_markup=ReplyKeyboardRemove(),
            )
            return ConversationHandler.END

        file_name, file_path, file_unique_id = await save_telegram_file(update, form_data)
        form_data["evident_file_name"] = file_name
        form_data["evident_path"] = file_path
        form_data["evident_unique_id"] = file_unique_id
        teknisi_profile = await asyncio.to_thread(get_teknisi_profile, form_data["nama_teknisi"])
        form_data["nik"] = teknisi_profile["nik"]
        form_data["real_job"] = teknisi_profile["real_job"]
        form_data["job_tactical"] = teknisi_profile["job_tactical"]
        form_data["sto"] = teknisi_profile["sto"]
        form_data["telegram_user"] = (
            update.effective_user.username or update.effective_user.full_name
        )
        await asyncio.to_thread(
            sync_teknisi_contact_after_isi,
            form_data["nama_teknisi"],
            update.effective_user.username or "",
            form_data["telegram_id"],
        )

        row = build_row_from_headers(headers, form_data)
        raw_row = dict(zip(headers, row)) if headers and row else {"form_data": form_data}
        db_saved = False
        if db_write_available():
            try:
                db_saved = bool(await asyncio.to_thread(
                    postgres_store.insert_attendance,
                    form_data,
                    raw_row=raw_row,
                ))
            except Exception as exc:
                mark_db_write_error(exc, "Absen /isi PostgreSQL ArenHost")
                logger.warning("Gagal menulis absen /isi ke Postgres", exc_info=True)

        insert_index: int | str = "-"
        gsheet_saved = False
        if FORM_ABSEN_GSHEET_WRITE_ENABLED:
            try:
                insert_index = await asyncio.to_thread(find_first_empty_row, headers)
                await async_sheet_call(
                    "insert_row",
                    row,
                    index=insert_index,
                    value_input_option="USER_ENTERED",
                )
                gsheet_saved = True
            except Exception:
                logger.warning("Gagal menulis FORM ABSEN Google Sheet; lanjut jika Postgres sudah menyimpan", exc_info=True)
                if not db_saved:
                    raise

        await asyncio.to_thread(append_form_absen_values_cache, headers, row)
        if FORM_ABSEN_GSHEET_WRITE_ENABLED:
            try:
                await async_update_rekap_for_status(
                    nama_teknisi=form_data["nama_teknisi"],
                    nik=form_data.get("nik", ""),
                    tanggal_absen=form_data["tanggal_absen"],
                    status_code=get_rekap_status_code(form_data["keterangan"]),
                )
            except Exception:
                logger.warning("Gagal update REKAP Google Sheet setelah /isi; data utama tetap tersimpan", exc_info=True)

        quote = random.choice(KATA_BIJAK)
        success_message = build_submit_success_message(
            form_data,
            insert_index,
            quote,
            terlambat,
            storage_note=(
                f"✅ Data berhasil disimpan di baris {insert_index}."
                if gsheet_saved
                else "✅ Data berhasil disimpan di database PostgreSQL ArenHost. Google Sheet sedang lambat."
            ),
        )

        await update.message.reply_text(
            success_message,
            reply_markup=ReplyKeyboardRemove(),
        )
        await log_bot_usage(
            update,
            "/isi",
            status="SUCCESS",
            detail=(
                f"{form_data['nama_teknisi']} | {form_data['keterangan']} | "
                f"{form_data['tanggal_absen']} | row {insert_index} | "
                f"db={'yes' if db_saved else 'no'} | gsheet={'yes' if gsheet_saved else 'no'}"
            ),
            bot=context.bot,
        )
        await send_group_submission_result(update, context, success_message)
        context.user_data.clear()
        return ConversationHandler.END
    except Exception as exc:
        logger.exception("Gagal menyimpan evident", exc_info=exc)
        await log_bot_usage(
            update,
            "/isi",
            status="ERROR",
            detail=str(exc),
            bot=context.bot,
        )
        await update.message.reply_text(
            "❌ Terjadi kendala saat menyimpan data. Silakan coba lagi sebentar lagi."
        )
        return STATE_EVIDENT


async def batal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    if update.message is not None:
        await log_bot_usage(update, "/batal", bot=context.bot)
        await update.message.reply_text(
            "❌ Input dibatalkan.",
            reply_markup=ReplyKeyboardRemove(),
        )
    return ConversationHandler.END


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is not None:
        await log_bot_usage(update, "/ping", bot=context.bot)
        await update.message.reply_text("✅ Bot aktif.")


async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is not None:
        from bot_menu import page, role_for
        await log_bot_usage(update, "/menu", bot=context.bot)
        role = role_for(update) if update.effective_chat and update.effective_chat.type == 'private' else 'all'
        text, keyboard = page(role)
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=keyboard)

async def status_saya(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None or update.effective_user is None:
        return

    try:
        await log_bot_usage(update, "/statussaya", bot=context.bot)
        status_text = await asyncio.to_thread(
            build_status_saya_message,
            str(update.effective_user.id),
            update.effective_user.username or "",
        )
        await update.message.reply_text(status_text, parse_mode="HTML")
    except Exception as exc:
        logger.exception("Gagal mengambil status pribadi", exc_info=exc)
        await update.message.reply_text(
            "❌ Gagal mengambil status pribadi. Silakan coba lagi."
        )


async def cari_teknisi(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    query = " ".join(context.args).strip()
    if not query:
        await update.message.reply_text(
            "Format: /cari NAMA atau /cari NIK"
        )
        return

    try:
        await log_bot_usage(update, "/cari", detail=query[:250], bot=context.bot)
        response_text = await asyncio.to_thread(build_local_ai_response, query)
        await update.message.reply_text(response_text, parse_mode="HTML")
    except Exception as exc:
        logger.exception("Gagal mencari teknisi", exc_info=exc)
        await update.message.reply_text(
            "❌ Gagal mencari data teknisi. Silakan coba lagi."
        )


async def leaderboard_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    try:
        await log_bot_usage(update, "/leaderboard", bot=context.bot)
        leaderboard_text = await asyncio.to_thread(build_leaderboard_message)
        await update.message.reply_text(leaderboard_text, parse_mode="HTML")
    except Exception as exc:
        logger.exception("Gagal mengambil leaderboard", exc_info=exc)
        await update.message.reply_text(
            "❌ Gagal mengambil leaderboard disiplin."
        )


async def riwayat_saya(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None or update.effective_user is None:
        return

    try:
        await log_bot_usage(update, "/laporansaya", bot=context.bot)
        riwayat_text = await asyncio.to_thread(
            build_riwayat_saya_message,
            str(update.effective_user.id),
            update.effective_user.username or "",
        )
        await update.message.reply_text(riwayat_text, parse_mode="HTML")
    except Exception as exc:
        logger.exception("Gagal mengambil riwayat pribadi", exc_info=exc)
        await update.message.reply_text(
            "❌ Gagal mengambil riwayat absensi pribadi."
        )


def build_kpro_operator_chat_ids() -> tuple[str, ...]:
    ids = list(build_owner_chat_ids())
    ids.extend(chat_id for chat_id, label in build_work_order_admin_destinations() if label.strip().lower() == "fachry")
    ids.append(WORK_ORDER_DECKY_CHAT_ID)
    return tuple(dict.fromkeys(str(value).strip() for value in ids if str(value).strip().isdigit()))


def is_kpro_operator_user(update: Update) -> bool:
    return bool(update.effective_user and str(update.effective_user.id) in build_kpro_operator_chat_ids())


def is_owner_user(update: Update) -> bool:
    if update.effective_user is None:
        return False
    return normalize_text(str(update.effective_user.id)) in set(build_owner_chat_ids())


async def pending_approval_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    try:
        await log_bot_usage(update, "/pendingapproval", bot=context.bot)
        pending_entries = await asyncio.to_thread(get_pending_approval_entries)
        pending_text = await asyncio.to_thread(
            build_pending_approval_list_message,
            pending_entries,
        )
        await update.message.reply_text(pending_text, parse_mode="HTML")
    except Exception as exc:
        logger.exception("Gagal mengambil daftar pending approval", exc_info=exc)
        await update.message.reply_text(
            "❌ Gagal mengambil daftar pending approval."
        )


async def download_wfm_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    from bima_hybrid import enabled as hybrid_enabled
    from bima_update_pause import download_paused

    if download_paused():
        await update.message.reply_text("Unduhan BIMA dijeda. Aktifkan dengan /bimadownload on.")
        return

    if WFM_SYNC_LOCK.locked() or BROWSER_AUTOMATION_LOCK.locked() or BIMA_LOGIN_SESSIONS:
        await update.message.reply_text(
            "⏳ Browser sedang dipakai proses lain. Tunggu proses sebelumnya selesai lalu jalankan /downloadwfm lagi."
        )
        return

    date_start, date_end, region_site = parse_wfm_command_args(context.args or [])
    async with WFM_SYNC_LOCK:
        await _download_wfm_for_owner(update, context, date_start, date_end, region_site,
                                      export_only=hybrid_enabled() and bool(date_start or date_end or region_site))


async def _download_wfm_for_owner(
    update, context, date_start: str, date_end: str, region_site: str, *, export_only: bool
) -> None:
    command_detail = " | ".join(value for value in [date_start, date_end, region_site] if value)
    await log_bot_usage(update, "/downloadwfm", detail=command_detail, bot=context.bot)
    await update.message.reply_text("⏳ Unduhan WFM berjalan. Bot akan memakai sesi tersimpan jika masih berlaku.")

    try:
        dynamic_start, dynamic_end = reporting_wfm_sync_date_range(date_start or WFM_DATE_START)
        effective_start = date_start or dynamic_start
        effective_end = wfm_exclusive_end_date(date_end) if date_end else dynamic_end
        effective_region = region_site or WFM_REGION_SITE
        file_path, _ = await run_wfm_download_exclusive(
            date_start=effective_start,
            date_end=effective_end,
            region_site=effective_region,
            headless=WFM_HEADLESS,
            fail_if_login_required=True,
        )
        caption = build_wfm_download_caption(
            "BOT /downloadwfm",
            date_start=effective_start,
            date_end=effective_end,
            region_site=effective_region,
        )
        sync_error = None
        if export_only:
            caption += "\nEkspor dengan filter khusus. Snapshot laporan tidak berubah."
        else:
            caption, sync_error = await append_wfm_gsheet_status_to_caption(
                file_path,
                caption,
                date_start=effective_start,
                date_end=effective_end,
                region_site=effective_region,
            )
        await send_wfm_document(context.bot, str(update.effective_chat.id), file_path, caption)
        if sync_error:
            await update.message.reply_text(
                "⚠️ File WFM sudah terkirim, tetapi pembaruan data belum tuntas.\n"
                f"Detail: {sync_error[:500]}"
            )
        await log_bot_usage(
            update,
            "/downloadwfm",
            status="PARTIAL" if sync_error else "SUCCESS",
            detail=file_path.name,
            bot=context.bot,
        )
    except Exception as exc:
        logger.exception("Gagal memproses download WFM via bot", exc_info=exc)
        error_text = str(exc).strip()
        if "Sesi login WFM belum aktif" in error_text or "Pemulihan otomatis BIMA gagal" in error_text:
            message = (
                "❌ Sesi login WFM belum aktif atau sudah kedaluwarsa.\n"
                "Jalankan /bimalogin lewat chat private owner, masukkan OTP dari HCM BOT, "
                "lalu coba /downloadwfm lagi."
            )
        else:
            message = f"❌ Download WFM gagal.\n{error_text[:700]}"
        await update.message.reply_text(message)
        await log_bot_usage(
            update,
            "/downloadwfm",
            status="ERROR",
            detail=error_text[:250],
            bot=context.bot,
        )


async def kirim_file_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    kind = (context.args[0] if context.args else "semua").strip().lower()
    aliases = {
        "all": "semua",
        "semua": "semua",
        "bima": "wfm",
        "wfm": "wfm",
        "kpro": "kpro",
    }
    kind = aliases.get(kind, "")
    if not kind:
        await update.message.reply_text(
            "Format:\n"
            "/kirimfile wfm\n"
            "/kirimfile kpro\n"
            "/kirimfile semua\n\n"
            "Opsional: tambah jumlah file, contoh /kirimfile kpro 3"
        )
        return

    limit = 1
    if len(context.args) >= 2:
        try:
            limit = min(5, max(1, int(context.args[1])))
        except ValueError:
            limit = 1

    await log_bot_usage(update, "/kirimfile", detail=f"{kind} limit={limit}", bot=context.bot)
    kpro_export_error = ""
    if kind in {"kpro", "semua"}:
        try:
            await asyncio.to_thread(export_latest_kpro_snapshot_file)
        except Exception as exc:
            kpro_export_error = str(exc).strip()
            logger.warning("Gagal menyiapkan snapshot file KPRO", exc_info=exc)
    files = find_latest_download_files(kind, limit=limit)
    if not files:
        await update.message.reply_text(
            f"❌ File {kind.upper()} belum ditemukan.\n"
            "Pastikan proses download sudah pernah berhasil."
        )
        return

    available_sources = {download_file_source(path) for path in files}
    if kind == "semua" and "KPRO" not in available_sources:
        await update.message.reply_text(
            "⚠️ Snapshot KPRO belum dapat dibuat dari PostgreSQL. "
            f"File BIMA tetap dikirim. Detail: {(kpro_export_error or 'data KPRO terbaru belum tersedia')[:350]}"
        )

    await update.message.reply_text(f"📎 Mengirim {len(files)} file terbaru untuk {kind.upper()}...")
    sent = 0
    for file_path in files:
        try:
            source_label = download_file_source(file_path)
            caption = (
                f"📎 File {source_label} terbaru\n"
                f"Nama: {file_path.name}\n"
                f"Update file: {datetime.fromtimestamp(file_path.stat().st_mtime, LOCAL_TIMEZONE).strftime('%d/%m/%Y %H:%M:%S WIB')}"
            )
            with file_path.open("rb") as document:
                await update.message.reply_document(
                    document=document,
                    filename=file_path.name,
                    caption=caption,
                    connect_timeout=30,
                    read_timeout=180,
                    write_timeout=300,
                    pool_timeout=60,
                )
            sent += 1
        except Exception as exc:
            logger.warning("Gagal kirim file %s", file_path, exc_info=exc)
            await update.message.reply_text(f"⚠️ Gagal kirim {file_path.name}: {str(exc)[:300]}")

    await log_bot_usage(
        update,
        "/kirimfile",
        status="SUCCESS" if sent else "ERROR",
        detail=f"sent={sent}/{len(files)} kind={kind}",
        bot=context.bot,
    )


TACTICAL_LOGIN_SESSIONS: dict[str, TacticalLoginSession] = {}
BIMA_LOGIN_SESSIONS: dict[str, BimaLoginSession] = {}
KPRO_LOGIN_SESSIONS: dict[str, KproLoginSession] = {}


def is_primary_owner_user(update: Update) -> bool:
    """KPRO relay is deliberately restricted to the one primary owner."""
    return bool(
        update.effective_user is not None
        and str(update.effective_user.id).strip() == get_primary_owner_chat_id()
    )


async def kpro_otp_relay_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Arm one short-lived n8n OTP callback session; this never starts KPRO login."""
    message = update.effective_message
    if message is None:
        return
    if not is_primary_owner_user(update) or not update.effective_chat or update.effective_chat.type != "private":
        await message.reply_text("⛔ Relay OTP KPRO hanya tersedia di chat pribadi owner utama.")
        return

    config = load_kpro_otp_relay_config()
    if not config.enabled or not config.n8n_base_url:
        await message.reply_text(
            "⚠️ Relay OTP KPRO belum aktif. Lengkapi konfigurasi relay dan webhook n8n terlebih dahulu."
        )
        return

    action = str(context.args[0] if context.args else "status").strip().lower()
    if action in {"batal", "cancel", "stop"}:
        context.user_data.pop("kpro_otp_relay_session", None)
        await message.reply_text("✅ Sesi relay OTP KPRO dibatalkan.")
        return
    if action in {"status", "cek"}:
        session = context.user_data.get("kpro_otp_relay_session")
        active = bool(session and kpro_otp_relay_session_is_active(session, now=kpro_otp_relay_utc_now()))
        await message.reply_text(
            "📡 Relay OTP KPRO: " + ("menunggu forward OTP." if active else "tidak ada sesi aktif.")
        )
        return
    if action not in {"mulai", "start", "arm"} or len(context.args) != 3:
        await message.reply_text(
            "Format: /kprootp mulai <session_id_n8n> <resume_url_n8n>\n"
            "Setelah aktif, forward satu pesan OTP dari @kproverification_newbot ke chat ini.\n"
            "Batalkan dengan: /kprootp batal"
        )
        return

    session_id = validate_kpro_otp_relay_session_id(context.args[1])
    if session_id is None:
        await message.reply_text("❌ session_id n8n tidak valid.")
        return
    callback_url = validate_kpro_otp_relay_callback_url(
        context.args[2], n8n_base_url=config.n8n_base_url
    )
    if callback_url is None:
        await message.reply_text("❌ resume_url harus berupa URL Wait n8n HTTPS pada host yang dikonfigurasi.")
        return
    context.user_data["kpro_otp_relay_session"] = make_kpro_otp_relay_session(
        session_id,
        callback_url,
        now=kpro_otp_relay_utc_now(),
        ttl_seconds=config.ttl_seconds,
    )
    await message.reply_text(
        f"✅ Relay OTP KPRO siap selama {config.ttl_seconds // 60} menit.\n"
        "Forward satu pesan OTP asli dari @kproverification_newbot ke chat ini."
    )


async def kpro_otp_relay_forwarded_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Accept a forwarded KPRO OTP only for an armed, primary-owner session."""
    message = update.effective_message
    if message is None or not is_primary_owner_user(update):
        return
    if not update.effective_chat or update.effective_chat.type != "private":
        return

    config = load_kpro_otp_relay_config()
    session = context.user_data.get("kpro_otp_relay_session")
    if not config.enabled or not kpro_otp_relay_session_is_active(session, now=kpro_otp_relay_utc_now()):
        context.user_data.pop("kpro_otp_relay_session", None)
        return
    if forwarded_source_username(message) != config.source_username:
        return

    otp = extract_kpro_relay_otp(message.text or message.caption or "")
    if otp is None:
        await message.reply_text("⚠️ Pesan sumber tidak memuat format OTP KPRO yang dikenali.")
        raise ApplicationHandlerStop

    try:
        await asyncio.to_thread(deliver_kpro_relay_otp, config, session, otp)
    except Exception as exc:
        logger.warning("Callback relay OTP KPRO gagal: %s", exc)
        await message.reply_text("⚠️ Callback OTP ke n8n gagal. Sesi tetap aktif; forward ulang OTP yang masih berlaku.")
        raise ApplicationHandlerStop

    context.user_data.pop("kpro_otp_relay_session", None)
    await message.reply_text("✅ OTP KPRO diteruskan ke sesi n8n. Kode tidak disimpan di Bot SA.")
    raise ApplicationHandlerStop


def load_session_watchdog_statuses() -> dict[str, str]:
    try:
        if SESSION_WATCHDOG_STATE_FILE.exists():
            payload = json.loads(SESSION_WATCHDOG_STATE_FILE.read_text(encoding="utf-8"))
            statuses = payload.get("statuses") if isinstance(payload, dict) else None
            if isinstance(statuses, dict):
                return {str(key): str(value) for key, value in statuses.items()}
    except Exception as exc:
        logger.warning("Gagal membaca state session watchdog", exc_info=exc)
    return {}


def save_session_watchdog_statuses(statuses: dict[str, str]) -> None:
    try:
        SESSION_WATCHDOG_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        SESSION_WATCHDOG_STATE_FILE.write_text(
            json.dumps(
                {"statuses": statuses, "updated_at": datetime.now(LOCAL_TIMEZONE).isoformat()},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.warning("Gagal menyimpan state session watchdog", exc_info=exc)


SESSION_WATCHDOG_LAST_STATUSES: dict[str, str] = load_session_watchdog_statuses()
SESSION_WATCHDOG_LOCK = asyncio.Lock()


def get_tactical_session_key(update: Update) -> str:
    chat_id = update.effective_chat.id if update.effective_chat is not None else ""
    user_id = update.effective_user.id if update.effective_user is not None else ""
    return f"{chat_id}:{user_id}"


async def cleanup_tactical_session(session_key: str | None) -> None:
    if not session_key:
        return
    session = TACTICAL_LOGIN_SESSIONS.pop(session_key, None)
    if session is not None:
        try:
            await asyncio.wait_for(session.close(), timeout=15)
        except asyncio.TimeoutError:
            logger.warning("Timeout saat menutup browser Tactical session=%s", session_key)


async def send_tactical_captcha_photo(message, captcha_path: Path, caption: str) -> bool:
    """Send a Tactical captcha with one bounded retry on Telegram network errors."""
    for attempt in range(2):
        try:
            with captcha_path.open("rb") as photo:
                await message.reply_photo(photo=photo, caption=caption)
            return True
        except TelegramError as exc:
            logger.warning(
                "Gagal mengirim captcha Tactical ke Telegram attempt=%s/2: %s",
                attempt + 1,
                exc,
            )
            if attempt == 0:
                await asyncio.sleep(2)
    return False


async def abort_tactical_session_after_delivery_failure(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    session_key: str,
) -> int:
    await cleanup_tactical_session(session_key)
    context.user_data.pop("tactical_session_id", None)
    if update.message is not None:
        try:
            await update.message.reply_text(
                "❌ Captcha Tactical gagal dikirim karena koneksi Telegram. "
                "Browser sudah ditutup; silakan ulangi /tacticallogin."
            )
        except TelegramError:
            logger.warning("Pesan kegagalan captcha Tactical juga tidak dapat dikirim")
    return ConversationHandler.END


def is_tactical_env_ready() -> bool:
    return bool(TACTICAL_USERNAME and TACTICAL_PASSWORD)


async def tactical_login_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return ConversationHandler.END

    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return ConversationHandler.END

    if update.effective_chat is None or update.effective_chat.type != "private":
        await update.message.reply_text(
            "🔒 Login Tactical hanya boleh dijalankan lewat chat private owner, bukan grup."
        )
        return ConversationHandler.END

    if not is_tactical_env_ready():
        await update.message.reply_text(
            "❌ TACTICAL_USERNAME dan TACTICAL_PASSWORD belum diisi di .env."
        )
        return ConversationHandler.END

    session_key = get_tactical_session_key(update)
    await cleanup_tactical_session(session_key)
    context.user_data["tactical_session_id"] = session_key

    await log_bot_usage(update, "/tacticallogin", bot=context.bot)
    await update.message.reply_text(
        "⏳ Membuka Tactical dan menyiapkan captcha.\n"
        "Nanti balas pesan ini dengan kode captcha yang terlihat."
    )

    session = TacticalLoginSession(
        login_url=TACTICAL_LOGIN_URL,
        otp_url=TACTICAL_OTP_URL,
        username=TACTICAL_USERNAME,
        password=TACTICAL_PASSWORD,
        storage_state_path=TACTICAL_STORAGE_STATE_PATH,
        screenshot_dir=TACTICAL_SCREENSHOT_DIR,
        browser_name=TACTICAL_BROWSER,
        headless=TACTICAL_HEADLESS,
        timeout_ms=TACTICAL_PAGE_TIMEOUT_SECONDS * 1000,
    )
    TACTICAL_LOGIN_SESSIONS[session_key] = session

    try:
        result = await asyncio.wait_for(
            session.start(),
            timeout=max(TACTICAL_STEP_TIMEOUT_SECONDS, TACTICAL_PAGE_TIMEOUT_SECONDS + 15),
        )
    except asyncio.TimeoutError:
        await cleanup_tactical_session(session_key)
        await update.message.reply_text(
            "❌ Browser Tactical melewati batas waktu dan sudah ditutup. "
            "Bot tetap aktif; silakan ulangi /tacticallogin."
        )
        return ConversationHandler.END
    except Exception as exc:
        await cleanup_tactical_session(session_key)
        logger.exception("Gagal memulai login Tactical", exc_info=exc)
        await update.message.reply_text(f"❌ Gagal membuka Tactical.\n{str(exc)[:700]}")
        return ConversationHandler.END

    if result.status == "success":
        await cleanup_tactical_session(session_key)
        await update.message.reply_text(
            "✅ Session Tactical masih aktif dan sudah siap dipakai bot."
        )
        return ConversationHandler.END

    if result.captcha_path and result.captcha_path.exists():
        delivered = await send_tactical_captcha_photo(
            update.message,
            result.captcha_path,
            "🔐 Captcha Tactical\nBalas dengan kode captcha saja.\n\nContoh: ABC",
        )
        if not delivered:
            return await abort_tactical_session_after_delivery_failure(
                update, context, session_key
            )
    else:
        await update.message.reply_text("🔐 Balas dengan kode captcha Tactical.")
    return STATE_TACTICAL_CAPTCHA


async def tactical_captcha_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return STATE_TACTICAL_CAPTCHA

    session_key = context.user_data.get("tactical_session_id") or get_tactical_session_key(update)
    session = TACTICAL_LOGIN_SESSIONS.get(str(session_key))
    if session is None:
        await update.message.reply_text(
            "❌ Session login Tactical tidak ditemukan. Jalankan /tacticallogin ulang."
        )
        return ConversationHandler.END

    captcha_text = (update.message.text or "").strip()
    await update.message.reply_text("⏳ Mengirim captcha ke Tactical...")
    try:
        result = await asyncio.wait_for(
            session.submit_captcha(captcha_text),
            timeout=TACTICAL_STEP_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        await cleanup_tactical_session(str(session_key))
        context.user_data.pop("tactical_session_id", None)
        await update.message.reply_text(
            "❌ Proses captcha Tactical timeout dan browser sudah ditutup. "
            "Bot tetap aktif; ulangi /tacticallogin."
        )
        return ConversationHandler.END
    except Exception as exc:
        logger.exception("Gagal submit captcha Tactical", exc_info=exc)
        await update.message.reply_text(f"❌ Gagal submit captcha Tactical.\n{str(exc)[:700]}")
        return STATE_TACTICAL_CAPTCHA

    if result.status == "otp_required":
        await update.message.reply_text(
            "✅ Captcha diterima.\n"
            "Kirim OTP 6 digit dari HCM BOT."
        )
        return STATE_TACTICAL_OTP

    if result.status == "success":
        await cleanup_tactical_session(str(session_key))
        await update.message.reply_text(
            "✅ Login Tactical berhasil dan session sudah disimpan."
        )
        return ConversationHandler.END

    if result.status == "captcha_required":
        if result.captcha_path and result.captcha_path.exists():
            delivered = await send_tactical_captcha_photo(
                update.message,
                result.captcha_path,
                "⚠️ Captcha belum berhasil. Balas dengan captcha baru.",
            )
            if not delivered:
                return await abort_tactical_session_after_delivery_failure(
                    update, context, str(session_key)
                )
        else:
            await update.message.reply_text("⚠️ Captcha belum berhasil. Kirim captcha baru.")
        return STATE_TACTICAL_CAPTCHA

    await update.message.reply_text(f"❌ Login Tactical belum berhasil.\n{result.message[:700]}")
    return STATE_TACTICAL_CAPTCHA


async def tactical_otp_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return STATE_TACTICAL_OTP

    session_key = context.user_data.get("tactical_session_id") or get_tactical_session_key(update)
    session = TACTICAL_LOGIN_SESSIONS.get(str(session_key))
    if session is None:
        await update.message.reply_text(
            "❌ Session OTP Tactical tidak ditemukan. Jalankan /tacticallogin ulang."
        )
        return ConversationHandler.END

    otp_text = (update.message.text or "").strip()
    await update.message.reply_text("⏳ Mengirim OTP ke Tactical...")
    try:
        result = await asyncio.wait_for(
            session.submit_otp(otp_text),
            timeout=TACTICAL_STEP_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        await cleanup_tactical_session(str(session_key))
        context.user_data.pop("tactical_session_id", None)
        await update.message.reply_text(
            "❌ Proses OTP Tactical timeout dan browser sudah ditutup. "
            "Bot tetap aktif; ulangi /tacticallogin."
        )
        return ConversationHandler.END
    except Exception as exc:
        logger.exception("Gagal submit OTP Tactical", exc_info=exc)
        await update.message.reply_text(f"❌ Gagal submit OTP Tactical.\n{str(exc)[:700]}")
        return STATE_TACTICAL_OTP

    if result.status == "success":
        await cleanup_tactical_session(str(session_key))
        context.user_data.pop("tactical_session_id", None)
        await update.message.reply_text(
            "✅ Login Tactical berhasil.\n"
            "Session sudah disimpan, jadi nanti bot bisa akses data Tactical tanpa laptop selama session belum expired."
        )
        await log_bot_usage(update, "/tacticallogin", status="SUCCESS", detail="Session Tactical tersimpan", bot=context.bot)
        return ConversationHandler.END

    if result.status == "otp_required":
        await update.message.reply_text("⚠️ OTP belum valid. Kirim OTP terbaru.")
        return STATE_TACTICAL_OTP

    if result.status == "captcha_required":
        if result.captcha_path and result.captcha_path.exists():
            delivered = await send_tactical_captcha_photo(
                update.message,
                result.captcha_path,
                "⚠️ Tactical kembali ke login. Balas captcha baru.",
            )
            if not delivered:
                return await abort_tactical_session_after_delivery_failure(
                    update, context, str(session_key)
                )
        else:
            await update.message.reply_text("⚠️ Tactical kembali ke login. Kirim captcha baru.")
        return STATE_TACTICAL_CAPTCHA

    await update.message.reply_text(f"❌ Login Tactical gagal.\n{result.message[:700]}")
    return STATE_TACTICAL_OTP


async def tactical_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    session_key = context.user_data.get("tactical_session_id")
    await cleanup_tactical_session(str(session_key) if session_key else None)
    context.user_data.pop("tactical_session_id", None)
    if update.message is not None:
        await update.message.reply_text(
            "❌ Login Tactical dibatalkan.",
            reply_markup=ReplyKeyboardRemove(),
        )
    return ConversationHandler.END


async def tactical_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    active_session = bool(TACTICAL_LOGIN_SESSIONS)
    saved_state = TACTICAL_STORAGE_STATE_PATH.exists()
    await update.message.reply_text(
        "📡 STATUS TACTICAL\n\n"
        f"Session login berjalan: {'YA' if active_session else 'TIDAK'}\n"
        f"Session tersimpan: {'YA' if saved_state else 'TIDAK'}\n"
        f"Login URL: {TACTICAL_LOGIN_URL}\n"
        f"OTP URL: {TACTICAL_OTP_URL}"
    )


async def tactical_absen_sync_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    target_date = datetime.now(LOCAL_TIMEZONE).date()
    if context.args:
        raw_date = context.args[0].strip()
        parsed_date = None
        for date_format in ("%Y-%m-%d", "%d/%m/%Y"):
            try:
                parsed_date = datetime.strptime(raw_date, date_format).date()
                break
            except ValueError:
                continue
        if parsed_date is None:
            await update.message.reply_text(
                "Format tanggal tidak dikenali.\n"
                "Gunakan /tacticalabsensync atau /tacticalabsensync YYYY-MM-DD."
            )
            return
        target_date = parsed_date

    await log_bot_usage(
        update,
        "/tacticalabsensync",
        detail=target_date.isoformat(),
        bot=context.bot,
    )
    await update.message.reply_text(
        "⏳ Mengambil data absen Tactical, menyimpan ke database, dan "
        f"memperbarui Google Sheets untuk {target_date:%d/%m/%Y}..."
    )
    if BROWSER_AUTOMATION_LOCK.locked():
        await update.message.reply_text("⏳ Browser sedang dipakai proses lain. Coba lagi setelah proses selesai.")
        return
    try:
        async with BROWSER_AUTOMATION_LOCK:
            imported, message = await sync_tactical_attendance_rows(target_date)
    except Exception as exc:
        logger.exception("Gagal sync absen Tactical manual", exc_info=exc)
        await log_bot_usage(
            update,
            "/tacticalabsensync",
            status="ERROR",
            detail=str(exc)[:250],
            bot=context.bot,
        )
        await update.message.reply_text(f"❌ Sync absen Tactical gagal.\n{str(exc)[:700]}")
        return

    status = "SUCCESS" if imported > 0 else "WARNING"
    await log_bot_usage(
        update,
        "/tacticalabsensync",
        status=status,
        detail=message[:250],
        bot=context.bot,
    )
    if imported <= 0:
        await update.message.reply_text(
            "WARNING: Sync absen Tactical belum menghasilkan data.\n"
            f"Data tersimpan/terupdate: {imported}\n"
            f"Detail: {message}"
        )
        return
    await update.message.reply_text(
        "✅ Sync absen Tactical selesai.\n"
        f"Data tersimpan/terupdate: {imported}\n"
        f"Detail: {message}"
    )


async def tactical_month_sync_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return
    if len(context.args) != 1:
        await update.message.reply_text(
            "Gunakan /tacticalmonthsync YYYY-MM.\n"
            "Contoh: /tacticalmonthsync 2026-08"
        )
        return
    try:
        period_start = datetime.strptime(context.args[0].strip(), "%Y-%m").date().replace(day=1)
    except ValueError:
        await update.message.reply_text("Periode tidak valid. Gunakan format YYYY-MM.")
        return

    await log_bot_usage(
        update,
        "/tacticalmonthsync",
        detail=period_start.strftime("%Y-%m"),
        bot=context.bot,
    )
    await update.message.reply_text(
        f"⏳ Mengunduh dan memvalidasi rekap bulanan Tactical {period_start:%Y-%m}..."
    )
    if BROWSER_AUTOMATION_LOCK.locked():
        await update.message.reply_text("⏳ Browser sedang dipakai proses lain. Coba lagi setelah proses selesai.")
        return
    try:
        async with BROWSER_AUTOMATION_LOCK:
            imported, message = await sync_tactical_monthly_presence(period_start, imported_by="TELEGRAM_OWNER")
    except Exception as exc:
        logger.exception("Gagal sync rekap bulanan Tactical", exc_info=exc)
        await log_bot_usage(
            update,
            "/tacticalmonthsync",
            status="ERROR",
            detail=str(exc)[:250],
            bot=context.bot,
        )
        await update.message.reply_text(f"❌ Sync bulanan Tactical gagal.\n{str(exc)[:700]}")
        return

    await log_bot_usage(
        update,
        "/tacticalmonthsync",
        status="SUCCESS" if imported > 0 else "WARNING",
        detail=message[:250],
        bot=context.bot,
    )
    icon = "✅" if imported > 0 else "⚠️"
    await update.message.reply_text(f"{icon} {message}")


def parse_tactical_master_table(values: list[list[Any]] | None) -> list[dict[str, Any]]:
    def text(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        return normalize_text(str(value))

    rows = values or []
    header_index = -1
    headers: list[str] = []
    for index, row in enumerate(rows):
        normalized = [text(cell).upper() for cell in row]
        if "NIK" in normalized and ("NAMA" in normalized or "NAMA TEKNISI" in normalized):
            header_index = index
            headers = normalized
            break
    if header_index < 0:
        return []

    def value(raw: dict[str, str], *keys: str) -> str:
        for key in keys:
            if raw.get(key):
                return raw[key]
        return ""

    parsed: list[dict[str, Any]] = []
    snapshot_date = datetime.now(LOCAL_TIMEZONE).date()
    for row in rows[header_index + 1:]:
        raw = {
            header: text(row[position]) if position < len(row) else ""
            for position, header in enumerate(headers)
            if header
        }
        nik = postgres_store.normalize_nik(value(raw, "NIK"))
        if not nik:
            continue
        craft = value(raw, "CRAFT", "JOB ID", "JOB_ID")
        parsed.append(
            {
                "snapshot_date": snapshot_date,
                "nik": nik,
                "full_name": value(raw, "NAMA", "NAMA TEKNISI"),
                "sto_bd": value(raw, "STO BD", "STO_BD"),
                "craft": craft,
                "service_area": value(raw, "SERVICE AREA"),
                "unit": value(raw, "UNIT"),
                "mitra": value(raw, "MITRA"),
                "source": "TACTICAL_MASTER_EXCEL",
                "raw": raw,
            }
        )
    return parsed


async def sync_tactical_master_rows() -> tuple[int, str]:
    client = TacticalSummaryClient(
        login_url=TACTICAL_LOGIN_URL,
        otp_url=TACTICAL_OTP_URL,
        summary_url=TACTICAL_SUMMARY_URL,
        storage_state_path=TACTICAL_STORAGE_STATE_PATH,
        screenshot_dir=TACTICAL_SCREENSHOT_DIR,
        browser_name=TACTICAL_BROWSER,
        headless=TACTICAL_HEADLESS,
        timeout_ms=TACTICAL_PAGE_TIMEOUT_SECONDS * 1000,
    )
    result = await client.fetch_technician_master()
    if result.status != "success":
        return 0, result.message
    if not result.download_path or not result.download_path.exists():
        return 0, "File master Tactical tidak ditemukan setelah download"
    values = await asyncio.to_thread(load_wfm_xlsx_values, result.download_path)
    rows = parse_tactical_master_table(values)
    if not rows:
        return 0, "Header NIK/NAMA pada file master Tactical tidak ditemukan"
    imported = await asyncio.to_thread(postgres_store.upsert_tactical_master_rows, rows)
    return imported, (
        f"{imported} master teknisi tersimpan dari TACTICAL_MASTER_EXCEL; "
        "STO operasional tetap menggunakan STO DB dan Job ID menggunakan CRAFT"
    )


async def tactical_master_sync_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return
    if BROWSER_AUTOMATION_LOCK.locked():
        await update.message.reply_text("⏳ Browser sedang dipakai proses lain. Coba lagi setelah proses selesai.")
        return
    await update.message.reply_text("⏳ Mengunduh master New Tactical → Manajemen Teknisi...")
    try:
        async with BROWSER_AUTOMATION_LOCK:
            imported, message = await sync_tactical_master_rows()
    except Exception as exc:
        logger.exception("Gagal sync master Tactical", exc_info=exc)
        await update.message.reply_text(f"❌ Sync master Tactical gagal.\n{str(exc)[:700]}")
        return
    icon = "✅" if imported else "⚠️"
    await update.message.reply_text(f"{icon} Sync master Tactical selesai.\n{message}")


async def tactical_sync_all_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return
    if BROWSER_AUTOMATION_LOCK.locked():
        await update.message.reply_text("⏳ Browser sedang dipakai proses lain. Coba lagi setelah proses selesai.")
        return
    await update.message.reply_text("⏳ Sync penuh Tactical: master kemudian absensi...")
    try:
        async with BROWSER_AUTOMATION_LOCK:
            master_count, master_message = await sync_tactical_master_rows()
            attendance_count, attendance_message = await sync_tactical_attendance_rows(
                datetime.now(LOCAL_TIMEZONE).date()
            )
    except Exception as exc:
        logger.exception("Gagal sync penuh Tactical", exc_info=exc)
        await update.message.reply_text(f"❌ Sync penuh Tactical gagal.\n{str(exc)[:700]}")
        return
    await update.message.reply_text(
        "✅ Sync penuh Tactical selesai.\n"
        f"Master: {master_count} — {master_message}\n"
        f"Absensi: {attendance_count} — {attendance_message}"
    )


async def cleanup_kpro_session(session_key: str | None) -> None:
    if not session_key:
        return
    session = KPRO_LOGIN_SESSIONS.pop(session_key, None)
    if session is not None:
        await session.close()


def is_kpro_env_ready() -> bool:
    return bool(KPRO_USERNAME and KPRO_PASSWORD)


async def send_kpro_endstate_capture(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    command_name: str = "/kproendstate",
) -> bool:
    if update.message is None:
        return False
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return False

    await log_bot_usage(update, command_name, bot=context.bot)
    if KPRO_REMOTE_WORKER_ENABLED:
        if postgres_store is None or not postgres_store.is_write_enabled():
            await update.message.reply_text(
                "❌ Worker KPRO lokal aktif, tetapi antrean PostgreSQL ArenHost belum tersedia."
            )
            return False
        chat_id = str(update.effective_chat.id) if update.effective_chat else ""
        message_id = str(update.message.message_id)
        thread_id = getattr(update.message, "message_thread_id", None)
        user = update.effective_user
        requested_by = (
            f"@{user.username}" if user and user.username else str(user.id if user else "")
        )
        try:
            queued = await asyncio.to_thread(
                postgres_store.enqueue_integration_job,
                {
                    "job_type": KPRO_REMOTE_WORKER_JOB_TYPE,
                    "priority": 20,
                    "dedupe_key": "KPRO_ENDSTATE_MANUAL",
                    "requested_by": requested_by,
                    "requested_chat_id": chat_id,
                    "requested_message_id": message_id,
                    "requested_thread_id": thread_id,
                    "max_attempts": 3,
                    "payload": {
                        "source": command_name,
                        "target_chat_ids": [chat_id] if chat_id else [],
                        "send_file_to_telegram": KPRO_AUTO_SEND_FILE_TO_TELEGRAM,
                        "territory": KPRO_DEFAULT_TERRITORY,
                        "area": KPRO_DEFAULT_AREA,
                        "regional": KPRO_DEFAULT_REGIONAL,
                        "branch": KPRO_DEFAULT_BRANCH,
                        "mode": KPRO_DEFAULT_MODE,
                        "date_start": KPRO_DEFAULT_DATE_START,
                        "date_end": KPRO_DEFAULT_DATE_END,
                        "transaksi": KPRO_DEFAULT_TRANSAKSI,
                        "product": KPRO_DEFAULT_PRODUCT,
                        "reseller": KPRO_DEFAULT_RESELLER,
                        "tbg": KPRO_DEFAULT_TBG,
                        "homepassid": KPRO_DEFAULT_HOMEPASSID,
                    },
                },
            )
        except Exception as exc:
            logger.exception("Gagal memasukkan tugas KPRO ke antrean worker", exc_info=exc)
            await update.message.reply_text(f"❌ Gagal membuat antrean KPRO.\n{str(exc)[:500]}")
            return False
        if not queued:
            await update.message.reply_text("❌ Antrean KPRO tidak berhasil dibuat.")
            return False
        queue_text = "sudah ada" if queued.get("existing") else "dibuat"
        await update.message.reply_text(
            "🖥️ KPRO dialihkan ke worker laptop VPN.\n"
            f"Antrean #{queued['id']} {queue_text}.\n"
            "Tugas akan berjalan otomatis saat laptop dan VPN aktif. "
            "Hasil capture, file, PostgreSQL ArenHost, dan Google Sheet akan dikirim dari worker."
        )
        return True

    await update.message.reply_text(
        "⏳ Membuka KPRO Fulfillment Endstate.\n"
        f"Territory: {KPRO_DEFAULT_TERRITORY}\n"
        f"Area: {KPRO_DEFAULT_AREA}\n"
        f"Regional: {KPRO_DEFAULT_REGIONAL}\n"
        f"Branch: {KPRO_DEFAULT_BRANCH}\n"
        f"Mode: {KPRO_DEFAULT_MODE}\n"
        f"Periode: {KPRO_DEFAULT_DATE_START} s/d {KPRO_DEFAULT_DATE_END}\n"
        "Saya akan submit filter, klik total kanan bawah, lalu kirim capture hasilnya."
    )

    client = KproEndstateClient(
        login_url=KPRO_LOGIN_URL,
        endstate_url=KPRO_ENDSTATE_URL,
        storage_state_path=KPRO_STORAGE_STATE_PATH,
        screenshot_dir=KPRO_SCREENSHOT_DIR,
        browser_name=KPRO_BROWSER,
        headless=KPRO_HEADLESS,
        timeout_ms=KPRO_PAGE_TIMEOUT_SECONDS * 1000,
    )

    try:
        result = await client.capture_endstate(
            territory=KPRO_DEFAULT_TERRITORY,
            area=KPRO_DEFAULT_AREA,
            regional=KPRO_DEFAULT_REGIONAL,
            branch=KPRO_DEFAULT_BRANCH,
            mode=KPRO_DEFAULT_MODE,
            date_start=KPRO_DEFAULT_DATE_START,
            date_end=KPRO_DEFAULT_DATE_END,
            transaksi=KPRO_DEFAULT_TRANSAKSI,
            product=KPRO_DEFAULT_PRODUCT,
            reseller=KPRO_DEFAULT_RESELLER,
            tbg=KPRO_DEFAULT_TBG,
            homepassid=KPRO_DEFAULT_HOMEPASSID,
        )
    except Exception as exc:
        logger.exception("Gagal capture KPRO Endstate", exc_info=exc)
        await update.message.reply_text(f"❌ Capture KPRO gagal.\n{str(exc)[:700]}")
        await log_bot_usage(update, command_name, status="ERROR", detail=str(exc)[:250], bot=context.bot)
        return False

    if result.status == "needs_login":
        await update.message.reply_text(
            "❌ Session KPRO belum aktif atau sudah expired.\n"
            "Jalankan /kprologin dulu, isi captcha dan OTP, lalu ulangi /kproendstate."
        )
        await log_bot_usage(update, command_name, status="ERROR", detail=result.message[:250], bot=context.bot)
        return False

    if result.status != "success" or not result.screenshot_path or not result.screenshot_path.exists():
        await update.message.reply_text(f"❌ Capture KPRO belum berhasil.\n{result.message[:700]}")
        await log_bot_usage(update, command_name, status="ERROR", detail=result.message[:250], bot=context.bot)
        return False

    sync_result: dict[str, Any] | None = None
    sync_error: str | None = None
    if result.download_path and result.download_path.exists():
        try:
            kpro_sync_values = await asyncio.to_thread(load_wfm_xlsx_values, result.download_path)
            sync_result, sync_error = await sync_kpro_values_to_gsheet_async(
                kpro_sync_values,
                file_path=result.download_path,
                screenshot_path=result.screenshot_path,
            )
        except Exception as exc:
            logger.warning("Gagal membaca atau sync file download KPRO", exc_info=exc)
            sync_error = str(exc)
    else:
        sync_error = "file detail KPRO belum berhasil diunduh, sync Google Sheet dilewati agar tidak mengisi tabel ringkasan."
        await record_kpro_no_download_async(
            screenshot_path=result.screenshot_path,
            source=command_name,
            detail=sync_error,
            table_values=result.table_values,
        )
    sync_line = build_kpro_gsheet_caption_line(sync_result, sync_error)
    caption = (
        "📊 KPRO Fulfillment Endstate\n"
        f"Territory: {KPRO_DEFAULT_TERRITORY}\n"
        f"Area: {KPRO_DEFAULT_AREA}\n"
        f"Regional: {KPRO_DEFAULT_REGIONAL}\n"
        f"Branch: {KPRO_DEFAULT_BRANCH}\n"
        f"Mode: {KPRO_DEFAULT_MODE}\n"
        f"Periode: {KPRO_DEFAULT_DATE_START} s/d {KPRO_DEFAULT_DATE_END}\n"
        f"Transaksi: {KPRO_DEFAULT_TRANSAKSI}\n"
        f"Product: {KPRO_DEFAULT_PRODUCT}"
    )
    if sync_line:
        caption = f"{caption}\n{sync_line}"
    try:
        with result.screenshot_path.open("rb") as photo:
            await update.message.reply_photo(photo=photo, caption=caption)
    except TelegramError:
        with result.screenshot_path.open("rb") as document:
            await update.message.reply_document(document=document, caption=caption)

    if result.download_path and result.download_path.exists():
        with result.download_path.open("rb") as document:
            await update.message.reply_document(
                document=document,
                filename=result.download_path.name,
                caption="📥 File detail KPRO dari klik Total Nasional.",
            )

    if sync_error:
        await update.message.reply_text(
            "⚠️ Capture KPRO sudah terkirim, tapi sync ke Google Sheet belum berhasil.\n"
            f"Detail: {sync_error[:500]}"
        )
    elif sync_result and sync_result.get("enabled") is not False:
        try:
            await send_kpro_report_capture_to_targets(
                context.bot,
                source=command_name,
            )
        except Exception as exc:
            logger.warning("Gagal trigger report capture setelah %s", command_name, exc_info=exc)

    await log_bot_usage(
        update,
        command_name,
        status="SUCCESS",
        detail=result.screenshot_path.name,
        bot=context.bot,
    )
    return True


async def kpro_login_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return ConversationHandler.END

    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return ConversationHandler.END

    if update.effective_chat is None or update.effective_chat.type != "private":
        await update.message.reply_text(
            "🔒 Login KPRO hanya boleh dijalankan lewat chat private owner, bukan grup."
        )
        return ConversationHandler.END

    if KPRO_REMOTE_WORKER_ENABLED:
        await log_bot_usage(
            update,
            "/kprologin",
            status="INFO",
            detail="Login dialihkan ke worker VPN lokal",
            bot=context.bot,
        )
        await update.message.reply_text(
            "🔐 LOGIN KPRO MENGGUNAKAN WORKER VPN LOKAL\n\n"
            "Domain KPRO hanya dapat dibuka dari jaringan Telkom/VPN laptop, "
            "sehingga login tidak dijalankan dari server ArenHost.\n\n"
            "Di laptop jalankan:\n"
            "D:\\PROJECT BOT\\SA 1\\login_kpro_local.bat\n\n"
            "Isi captcha dan OTP sampai muncul:\n"
            "LOGIN KPRO BERHASIL\n\n"
            "Setelah itu gunakan /kproendstate dari Telegram. "
            "Perintah tersebut akan diteruskan otomatis ke worker laptop."
        )
        return ConversationHandler.END

    if not is_kpro_env_ready():
        await update.message.reply_text("❌ KPRO_USERNAME dan KPRO_PASSWORD belum diisi di .env.")
        return ConversationHandler.END

    session_key = get_tactical_session_key(update)
    await cleanup_kpro_session(session_key)
    context.user_data["kpro_session_id"] = session_key

    await log_bot_usage(update, "/kprologin", bot=context.bot)
    await update.message.reply_text(
        "⏳ Membuka KPRO dan menyiapkan captcha.\n"
        "Nanti balas pesan ini dengan kode captcha yang terlihat."
    )

    session = KproLoginSession(
        login_url=KPRO_LOGIN_URL,
        otp_url=KPRO_OTP_URL,
        endstate_url=KPRO_ENDSTATE_URL,
        username=KPRO_USERNAME,
        password=KPRO_PASSWORD,
        storage_state_path=KPRO_STORAGE_STATE_PATH,
        screenshot_dir=KPRO_SCREENSHOT_DIR,
        browser_name=KPRO_BROWSER,
        headless=KPRO_HEADLESS,
        timeout_ms=KPRO_PAGE_TIMEOUT_SECONDS * 1000,
    )
    KPRO_LOGIN_SESSIONS[session_key] = session

    try:
        result = await session.start()
    except Exception as exc:
        await cleanup_kpro_session(session_key)
        logger.exception("Gagal memulai login KPRO", exc_info=exc)
        await update.message.reply_text(f"❌ Gagal membuka KPRO.\n{str(exc)[:700]}")
        return ConversationHandler.END

    if result.status == "success":
        await cleanup_kpro_session(session_key)
        context.user_data.pop("kpro_session_id", None)
        await update.message.reply_text(
            "✅ Session KPRO masih aktif.\n"
            "Saya lanjut capture Fulfillment Endstate."
        )
        await send_kpro_endstate_capture(update, context, command_name="/kprologin")
        return ConversationHandler.END

    if result.captcha_path and result.captcha_path.exists():
        with result.captcha_path.open("rb") as photo:
            await update.message.reply_photo(
                photo=photo,
                caption=(
                    "🔐 Captcha KPRO\n"
                    "Balas dengan kode captcha saja, tanpa spasi/tambahan.\n"
                    "Biasanya 4 karakter.\n\n"
                    "Contoh: 6060"
                ),
            )
    else:
        await update.message.reply_text("🔐 Balas dengan kode captcha KPRO saja, tanpa spasi/tambahan.")
    return STATE_KPRO_CAPTCHA


async def kpro_captcha_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return STATE_KPRO_CAPTCHA

    session_key = context.user_data.get("kpro_session_id") or get_tactical_session_key(update)
    session = KPRO_LOGIN_SESSIONS.get(str(session_key))
    if session is None:
        await update.message.reply_text("❌ Session login KPRO tidak ditemukan. Jalankan /kprologin ulang.")
        return ConversationHandler.END

    captcha_text = (update.message.text or "").strip()
    await update.message.reply_text("⏳ Mengirim captcha ke KPRO...")
    try:
        result = await session.submit_captcha(captcha_text)
    except Exception as exc:
        logger.exception("Gagal submit captcha KPRO", exc_info=exc)
        await update.message.reply_text(f"❌ Gagal submit captcha KPRO.\n{str(exc)[:700]}")
        return STATE_KPRO_CAPTCHA

    if result.status == "otp_required":
        await update.message.reply_text(
            "✅ Captcha diterima.\n"
            "Kirim OTP KPRO dari bot/portal terkait."
        )
        return STATE_KPRO_OTP

    if result.status == "success":
        await cleanup_kpro_session(str(session_key))
        context.user_data.pop("kpro_session_id", None)
        await update.message.reply_text(
            "✅ Login KPRO berhasil.\n"
            "Saya lanjut capture Fulfillment Endstate."
        )
        await send_kpro_endstate_capture(update, context, command_name="/kprologin")
        return ConversationHandler.END

    if result.status == "captcha_required":
        if result.captcha_path and result.captcha_path.exists():
            with result.captcha_path.open("rb") as photo:
                await update.message.reply_photo(
                    photo=photo,
                    caption=(
                        "⚠️ Captcha KPRO belum berhasil.\n"
                        "Saya sudah isi ulang username/password dan checklist.\n"
                        "Balas dengan captcha baru saja, biasanya 4 karakter."
                    ),
                )
        else:
            await update.message.reply_text(
                "⚠️ Captcha KPRO belum berhasil. Kirim captcha baru saja, tanpa spasi/tambahan."
            )
        return STATE_KPRO_CAPTCHA

    await update.message.reply_text(f"❌ Login KPRO belum berhasil.\n{result.message[:700]}")
    return STATE_KPRO_CAPTCHA


async def kpro_otp_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return STATE_KPRO_OTP

    session_key = context.user_data.get("kpro_session_id") or get_tactical_session_key(update)
    session = KPRO_LOGIN_SESSIONS.get(str(session_key))
    if session is None:
        await update.message.reply_text("❌ Session OTP KPRO tidak ditemukan. Jalankan /kprologin ulang.")
        return ConversationHandler.END

    otp_text = (update.message.text or "").strip()
    await update.message.reply_text("⏳ Mengirim OTP ke KPRO...")
    try:
        result = await session.submit_otp(otp_text)
    except Exception as exc:
        logger.exception("Gagal submit OTP KPRO", exc_info=exc)
        await update.message.reply_text(f"❌ Gagal submit OTP KPRO.\n{str(exc)[:700]}")
        return STATE_KPRO_OTP

    if result.status == "success":
        await cleanup_kpro_session(str(session_key))
        context.user_data.pop("kpro_session_id", None)
        await update.message.reply_text(
            "✅ Login KPRO berhasil.\n"
            "Session sudah disimpan. Saya lanjut capture Fulfillment Endstate."
        )
        await log_bot_usage(update, "/kprologin", status="SUCCESS", detail="Session KPRO tersimpan", bot=context.bot)
        await send_kpro_endstate_capture(update, context, command_name="/kprologin")
        return ConversationHandler.END

    if result.status == "otp_required":
        await update.message.reply_text("⚠️ OTP KPRO belum valid. Kirim OTP terbaru.")
        return STATE_KPRO_OTP

    if result.status == "captcha_required":
        if result.captcha_path and result.captcha_path.exists():
            with result.captcha_path.open("rb") as photo:
                await update.message.reply_photo(
                    photo=photo,
                    caption="⚠️ KPRO kembali ke login. Balas captcha baru.",
                )
        else:
            await update.message.reply_text("⚠️ KPRO kembali ke login. Kirim captcha baru.")
        return STATE_KPRO_CAPTCHA

    await update.message.reply_text(f"❌ Login KPRO gagal.\n{result.message[:700]}")
    return STATE_KPRO_OTP


async def kpro_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    session_key = context.user_data.get("kpro_session_id")
    await cleanup_kpro_session(str(session_key) if session_key else None)
    context.user_data.pop("kpro_session_id", None)
    if update.message is not None:
        await update.message.reply_text("❌ Login KPRO dibatalkan.", reply_markup=ReplyKeyboardRemove())
    return ConversationHandler.END


async def kpro_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    await update.message.reply_text(
        "📡 STATUS KPRO\n\n"
        f"Session login berjalan: {'YA' if KPRO_LOGIN_SESSIONS else 'TIDAK'}\n"
        f"Session tersimpan: {'YA' if KPRO_STORAGE_STATE_PATH.exists() else 'TIDAK'}\n"
        f"Browser: {KPRO_BROWSER}\n"
        f"Visible: {'YA' if not KPRO_HEADLESS else 'TIDAK'}\n"
        f"Login URL: {KPRO_LOGIN_URL}\n"
        f"Endstate URL: {KPRO_ENDSTATE_URL}"
    )


async def sync_kpro_snapshot_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    await log_bot_usage(update, "/synckprosnapshot", bot=context.bot)
    await update.message.reply_text("⏳ Sync snapshot ENDSTATED_BRANCH ke PostgreSQL ArenHost sedang dijalankan...")
    try:
        result = await sync_kpro_endstated_branch_snapshot_to_db_async()
    except Exception as exc:
        logger.warning("Gagal menjalankan /synckprosnapshot", exc_info=True)
        await update.message.reply_text(f"❌ Sync snapshot KPRO gagal.\nDetail: {str(exc)[:700]}")
        return

    if result.get("enabled") is False:
        await update.message.reply_text(f"⚠️ Sync snapshot KPRO tidak aktif.\nDetail: {result}")
        return

    await update.message.reply_text(
        "✅ Sync snapshot KPRO selesai.\n"
        f"Worksheet: {result.get('worksheet', KPRO_ENDSTATED_BRANCH_WORKSHEET)}\n"
        f"Baris tersimpan: {result.get('imported', 0)}"
    )


async def kpro_endstate_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await send_kpro_endstate_capture(update, context, command_name="/kproendstate")


async def session_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    await update.message.reply_text("⏳ Mengecek session Tactical, B.I.M.A/WFM, dan KPRO...")
    results = await run_session_watchdog_checks()
    lines = ["🛰️ STATUS SESSION AUTO UPDATE", ""]
    for result in results:
        status_label = "✅ AKTIF" if result["status"] == "success" else "⚠️ PERLU LOGIN"
        lines.append(f"{status_label} - {result['name']}")
        lines.append(f"Detail: {result.get('message') or '-'}")
        if result.get("current_url"):
            lines.append(f"URL: {result['current_url']}")
        lines.append("")
    await update.message.reply_text("\n".join(lines).strip()[:4000])


async def cleanup_bima_session(session_key: str | None) -> None:
    if not session_key:
        return
    session = BIMA_LOGIN_SESSIONS.pop(session_key, None)
    if session is not None:
        await session.close()


def is_bima_env_ready() -> bool:
    return bool(WFM_USERNAME and WFM_PASSWORD)


async def bima_login_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return ConversationHandler.END

    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return ConversationHandler.END

    if BROWSER_AUTOMATION_LOCK.locked() or WFM_SYNC_LOCK.locked():
        await update.message.reply_text(
            "⏳ Browser sedang dipakai proses lain. Tunggu proses selesai lalu jalankan /bimalogin lagi."
        )
        return ConversationHandler.END

    if update.effective_chat is None or update.effective_chat.type != "private":
        await update.message.reply_text(
            "🔒 Login B.I.M.A/WFM hanya boleh dijalankan lewat chat private owner, bukan grup."
        )
        return ConversationHandler.END

    if not is_bima_env_ready():
        await update.message.reply_text("❌ WFM_USERNAME dan WFM_PASSWORD belum diisi di .env.")
        return ConversationHandler.END

    session_key = get_tactical_session_key(update)
    await cleanup_bima_session(session_key)
    context.user_data["bima_session_id"] = session_key

    await log_bot_usage(update, "/bimalogin", bot=context.bot)
    await update.message.reply_text(
        "⏳ Membuka login B.I.M.A/WFM.\n"
        "Jika OTP muncul, nanti balas pesan ini dengan kode OTP dari HCM BOT."
    )

    session = BimaLoginSession(
        login_url=WFM_LOGIN_URL,
        workorder_url=WFM_WORKORDER_URL,
        oss_welcome_url=WFM_OSS_WELCOME_URL,
        wfm_welcome_url=WFM_WELCOME_URL,
        username=WFM_USERNAME,
        password=WFM_PASSWORD,
        user_data_dir=WFM_USER_DATA_DIR,
        screenshot_dir=WFM_LOGIN_SCREENSHOT_DIR,
        browser_name=WFM_BROWSER,
        headless=WFM_LOGIN_HEADLESS,
        timeout_ms=WFM_PAGE_TIMEOUT_SECONDS * 1000,
    )
    BIMA_LOGIN_SESSIONS[session_key] = session

    try:
        result = await session.start()
    except Exception as exc:
        await cleanup_bima_session(session_key)
        logger.exception("Gagal memulai login B.I.M.A/WFM", exc_info=exc)
        await update.message.reply_text(f"❌ Gagal membuka B.I.M.A/WFM.\n{str(exc)[:700]}")
        return ConversationHandler.END

    if result.status == "success":
        context.user_data.pop("bima_session_id", None)
        await cleanup_bima_session(session_key)
        await update.message.reply_text(
            "✅ Session B.I.M.A/WFM sudah aktif.\n"
            "Session sudah disimpan ke profil browser dan browser ditutup normal.\n"
            "Sekarang /downloadwfm dapat memakai session tersimpan tanpa login ulang."
        )
        await log_bot_usage(update, "/bimalogin", status="SUCCESS", detail="Session WFM tersimpan dan browser ditutup normal", bot=context.bot)
        return ConversationHandler.END

    if result.status == "otp_required":
        await update.message.reply_text("✅ Login awal diterima.\nKirim OTP B.I.M.A/HCM BOT.")
        return STATE_BIMA_OTP

    if result.screenshot_path and result.screenshot_path.exists():
        with result.screenshot_path.open("rb") as photo:
            await update.message.reply_photo(
                photo=photo,
                caption=f"❌ Login B.I.M.A belum berhasil.\n{result.message[:500]}",
            )
    else:
        await update.message.reply_text(f"❌ Login B.I.M.A belum berhasil.\n{result.message[:700]}")
    await cleanup_bima_session(session_key)
    context.user_data.pop("bima_session_id", None)
    return ConversationHandler.END


async def bima_otp_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return STATE_BIMA_OTP

    session_key = context.user_data.get("bima_session_id") or get_tactical_session_key(update)
    session = BIMA_LOGIN_SESSIONS.get(str(session_key))
    if session is None:
        await update.message.reply_text("❌ Session OTP B.I.M.A tidak ditemukan. Jalankan /bimalogin ulang.")
        return ConversationHandler.END

    otp_text = (update.message.text or "").strip()
    await update.message.reply_text("⏳ Mengirim OTP ke B.I.M.A/WFM...")
    try:
        result = await session.submit_otp(otp_text)
    except Exception as exc:
        logger.exception("Gagal submit OTP B.I.M.A/WFM", exc_info=exc)
        await update.message.reply_text(f"❌ Gagal submit OTP B.I.M.A.\n{str(exc)[:700]}")
        return STATE_BIMA_OTP

    if result.status == "success":
        await cleanup_bima_session(str(session_key))
        context.user_data.pop("bima_session_id", None)
        await update.message.reply_text("✅ Sesi BIMA tersimpan.")
        await log_bot_usage(update, "/bimalogin", status="SUCCESS", detail="Sesi tersimpan", bot=context.bot)
        # Use the same pause, quota, locks and publication as a manual export.
        await download_wfm_command(update, context)
        return ConversationHandler.END

    if result.status == "otp_required":
        if result.screenshot_path and result.screenshot_path.exists():
            with result.screenshot_path.open("rb") as photo:
                await update.message.reply_photo(
                    photo=photo,
                    caption=(
                        "⚠️ OTP belum dapat diproses B.I.M.A.\n"
                        f"{result.message[:500]}"
                    ),
                )
        else:
            await update.message.reply_text(f"⚠️ OTP belum valid.\n{result.message[:700]}")
        return STATE_BIMA_OTP

    if result.screenshot_path and result.screenshot_path.exists():
        with result.screenshot_path.open("rb") as photo:
            await update.message.reply_photo(
                photo=photo,
                caption=f"❌ Login B.I.M.A gagal.\n{result.message[:500]}",
            )
    else:
        await update.message.reply_text(f"❌ Login B.I.M.A gagal.\n{result.message[:700]}")
    await cleanup_bima_session(str(session_key))
    context.user_data.pop("bima_session_id", None)
    return ConversationHandler.END


async def bima_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    session_key = context.user_data.get("bima_session_id")
    await cleanup_bima_session(str(session_key) if session_key else None)
    context.user_data.pop("bima_session_id", None)
    if update.message is not None:
        await update.message.reply_text(
            "❌ Login B.I.M.A/WFM dibatalkan.",
            reply_markup=ReplyKeyboardRemove(),
        )
    return ConversationHandler.END


async def bima_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    download = await asyncio.to_thread(bima_download_health)
    session_state = "Login interaktif sedang berjalan" if BIMA_LOGIN_SESSIONS else (
        "Profil tersimpan; masa berlaku diverifikasi saat unduh" if (WFM_USER_DATA_DIR / "storage_state.json").is_file()
        else "File sesi belum tersedia; periksa /bimalogin jika diminta"
    )
    await update.message.reply_text(
        "📡 STATUS B.I.M.A/WFM\n\n"
        f"Jadwal unduhan: {download['schedule']}\n"
        f"Unduhan terakhir: {download['download_at']}\n"
        f"Snapshot laporan: {download['published_at']}\n"
        f"Data terakhir dipublikasikan: {download['projected_at']}\n"
        f"Proses: {'Sedang berjalan' if WFM_SYNC_LOCK.locked() else download['status']}\n"
        f"Sesi: {session_state}"
    )


def bima_download_health() -> dict[str, str]:
    from bima_update_pause import download_paused
    from bima_hybrid_store import health

    def stamp(value):
        return value.astimezone(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M WIB") if value else "Belum tersedia"

    schedule = "Tidak tersedia"
    if WFM_AUTO_DOWNLOAD_ENABLED and build_wfm_target_chat_ids():
        schedule = "OFF · dijeda" if download_paused() else "ON"
    info = {"schedule": schedule, "download_at": "Belum tersedia", "published_at": "Belum tersedia",
            "projected_at": "Belum tersedia", "status": "Belum tersedia"}
    if postgres_store is None or not postgres_store.is_read_enabled():
        return info
    try:
        latest = postgres_store.get_latest_success_integration_run("WFM") or {}
        cycles = postgres_store.fetch_integration_runs(integration="BIMA_AUTO_CYCLE", limit=1)
        cycle = cycles[0] if cycles else {}
        state = health(postgres_store)
        stats = state.get("stats") or {}
        info.update(download_at=stamp(latest.get("run_time")),
                    published_at=("Menunggu publikasi" if state.get("projection_pending") else stamp(
                        state.get("download_at") if state.get("enabled") else latest.get("run_time")
                    )),
                    projected_at=stamp(state.get("last_projection_at")),
                    status={"RUNNING": "Sedang berjalan", "ERROR": "Gagal", "LOGIN_REQUIRED": "Login diperlukan",
                            "SUCCESS": "Berhasil", "SKIPPED": "Dilewati"}.get(cycle.get("status"), "Belum tersedia"))
        if stats.get("rejected_download_run_id") == latest.get("id") and latest:
            info["status"] = f"Snapshot unduhan dikarantina ({stats.get('download_identity_conflicts', 0)} konflik identitas)"
        elif state.get("projection_pending"):
            info["status"] = "Validasi/publikasi sedang berjalan"
    except Exception:
        logger.warning("Status unduhan BIMA tidak dapat dibaca", exc_info=True)
    return info


async def bima_close_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    session_key, session = get_active_bima_session_for_update(update)
    if session is None:
        await update.message.reply_text("ℹ️ Tidak ada session B.I.M.A/WFM aktif.")
        return

    await cleanup_bima_session(session_key)
    context.user_data.pop("bima_session_id", None)
    await update.message.reply_text("✅ Session/browser B.I.M.A/WFM sudah ditutup.")


def parse_tactical_summary_args(args: list[str]) -> tuple[str, str]:
    unit = TACTICAL_DEFAULT_UNIT
    craft = TACTICAL_DEFAULT_CRAFT
    if args:
        unit = normalize_text(args[0]) or unit
    if len(args) > 1:
        craft = normalize_text(" ".join(args[1:])) or craft
    return unit, craft


def format_tactical_filter_value(value: str) -> str:
    parts = [part.strip() for part in re.split(r"[,|;]+", str(value or "")) if part.strip()]
    return ", ".join(parts) if parts else str(value or "-")


def parse_tactical_technician_table(values: list[list[Any]] | None) -> list[dict[str, Any]]:
    def cell_text(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        return normalize_text(str(value))

    rows = values or []
    header_index = -1
    headers: list[str] = []
    for index, row in enumerate(rows):
        normalized = [cell_text(cell).upper() for cell in row]
        if "NIK" in normalized and any("NAMA TEKNISI" == cell or cell == "NAMA" for cell in normalized):
            header_index = index
            headers = normalized
            break
    if header_index < 0:
        return []

    aliases = {
        "reg": ("REG",),
        "witel": ("WITEL",),
        "service_area": ("SERVICE AREA",),
        "sektor": ("SEKTOR", "SECTOR"),
        "sto": ("STO",),
        "nik": ("NIK",),
        "full_name": ("NAMA TEKNISI", "NAMA"),
        "new_tactical": ("NEW TACTICAL",),
        "unit": ("UNIT",),
        "craft": ("CRAFT",),
        "attendance_code": ("ABSEN", "ATTENDANCE"),
        "presence_at": ("PRESENCE AT",),
        "last_sync_at": ("LAST SYNC AT", "LAST SYNC"),
    }
    positions: dict[str, int] = {}
    for key, candidates in aliases.items():
        for candidate in candidates:
            if candidate in headers:
                positions[key] = headers.index(candidate)
                break

    parsed: list[dict[str, Any]] = []
    for row in rows[header_index + 1 :]:
        if not isinstance(row, list):
            continue
        record = {
            key: cell_text(row[position]) if position < len(row) else ""
            for key, position in positions.items()
        }
        clean_nik = postgres_store.normalize_nik(record.get("nik"))
        if not clean_nik:
            continue
        presence_at = parse_sheet_timestamp(record.get("presence_at"))
        last_sync_at = parse_sheet_timestamp(record.get("last_sync_at"))
        record.update(
            {
                "nik": clean_nik,
                "presence_at": presence_at,
                "last_sync_at": last_sync_at,
                "status_date": (presence_at or last_sync_at).date() if (presence_at or last_sync_at) else None,
                "source": "TACTICAL_WEB",
                "raw": dict(zip(headers, row)),
            }
        )
        parsed.append(record)
    return parsed


def _sync_tactical_attendance_gsheet(
    *,
    target_date: date,
    synced_at: datetime,
) -> dict[str, Any]:
    tactical_rows = [
        row
        for row in postgres_store.fetch_tactical_status_for_date(target_date)
        if postgres_store.tactical_row_is_submitted(row, target_date)
    ]
    return sync_tactical_attendance_workbook(
        google_client=get_google_client(),
        spreadsheet_id=TACTICAL_ATTENDANCE_GSHEET_ID,
        technicians=postgres_store.fetch_technicians(active_only=False),
        tactical_rows=tactical_rows,
        target_date=target_date,
        synced_at=synced_at,
    )


async def sync_tactical_attendance_rows(target_date: date | None = None) -> tuple[int, str]:
    requested_date = target_date or datetime.now(LOCAL_TIMEZONE).date()
    client = TacticalSummaryClient(
        login_url=TACTICAL_LOGIN_URL,
        otp_url=TACTICAL_OTP_URL,
        summary_url=TACTICAL_SUMMARY_URL,
        storage_state_path=TACTICAL_STORAGE_STATE_PATH,
        screenshot_dir=TACTICAL_SCREENSHOT_DIR,
        browser_name=TACTICAL_BROWSER,
        headless=TACTICAL_HEADLESS,
        timeout_ms=TACTICAL_PAGE_TIMEOUT_SECONDS * 1000,
    )
    result = await client.fetch_technician_attendance(
        TACTICAL_TECHNICIAN_URL,
        requested_date,
    )
    if result.status != "success":
        return 0, result.message
    values = result.table_values
    source = "TACTICAL_WEB"
    if result.download_path and result.download_path.exists():
        try:
            values = await asyncio.to_thread(load_wfm_xlsx_values, result.download_path)
            source = "TACTICAL_EXCEL"
        except Exception as exc:
            logger.warning(
                "Gagal membaca Excel Tactical %s; fallback tabel halaman",
                result.download_path,
                exc_info=exc,
            )
    rows = parse_tactical_technician_table(values)
    if not rows:
        return 0, "Header/detail teknisi Tactical tidak ditemukan"

    valid_rows: list[dict[str, Any]] = []
    for row in rows:
        row["source"] = source
        row["status_date"] = requested_date
        if postgres_store.tactical_row_is_submitted(row, requested_date):
            valid_rows.append(row)
    skipped = len(rows) - len(valid_rows)
    imported = await asyncio.to_thread(postgres_store.upsert_tactical_daily_status_rows, valid_rows)
    message = (
        f"{imported} status teknisi Tactical valid tanggal {requested_date:%d/%m/%Y} "
        f"tersimpan dari {source}"
    )
    if skipped:
        message += f"; {skipped} baris tanpa sinkron per baris/tanggal diabaikan"
    if (
        imported > 0
        and TACTICAL_ATTENDANCE_GSHEET_SYNC_ENABLED
        and TACTICAL_ATTENDANCE_GSHEET_ID
    ):
        try:
            synced_at = max(
                (
                    timestamp
                    for row in valid_rows
                    for timestamp in (row.get("last_sync_at"), row.get("presence_at"))
                    if isinstance(timestamp, datetime)
                ),
                default=datetime.now(LOCAL_TIMEZONE),
            )
            sheet_result = await asyncio.to_thread(
                _sync_tactical_attendance_gsheet,
                target_date=requested_date,
                synced_at=synced_at,
            )
            message += (
                f"; Google Sheets diperbarui: {sheet_result['tactical_rows']} Tactical, "
                f"{sheet_result['database_rows']} database, "
                f"{sheet_result['reconciliation_rows']} rekonsiliasi"
            )
        except Exception as exc:
            logger.exception(
                "Data Tactical tersimpan, tetapi sinkron Google Sheets gagal",
                exc_info=exc,
            )
            message += f"; WARNING Google Sheets gagal diperbarui: {str(exc)[:250]}"
    return imported, message


async def sync_tactical_monthly_presence(
    period_start: date,
    *,
    imported_by: str = "BOT",
) -> tuple[int, str]:
    period = period_start.replace(day=1)
    client = TacticalSummaryClient(
        login_url=TACTICAL_LOGIN_URL,
        otp_url=TACTICAL_OTP_URL,
        summary_url=TACTICAL_SUMMARY_URL,
        storage_state_path=TACTICAL_STORAGE_STATE_PATH,
        screenshot_dir=TACTICAL_SCREENSHOT_DIR,
        browser_name=TACTICAL_BROWSER,
        headless=TACTICAL_HEADLESS,
        timeout_ms=TACTICAL_PAGE_TIMEOUT_SECONDS * 1000,
    )
    result = await client.fetch_monthly_presence(
        TACTICAL_MONTHLY_URL,
        period.strftime("%Y-%m"),
        area=TACTICAL_MONTHLY_AREA,
        regional=TACTICAL_MONTHLY_REGIONAL,
        witel=TACTICAL_MONTHLY_WITEL,
    )
    if result.status != "success" or not result.download_path:
        return 0, result.message or "File rekap bulanan Tactical tidak tersedia"

    values = await asyncio.to_thread(load_wfm_xlsx_values, result.download_path)
    parsed = parse_tactical_monthly_presence(values, period)
    source_sha256 = await asyncio.to_thread(
        lambda: hashlib.sha256(result.download_path.read_bytes()).hexdigest()
    )
    import_status = "VALID_WITH_UNKNOWN_CODES" if parsed.unknown_codes else "VALID"
    store_result = await asyncio.to_thread(
        postgres_store.upsert_tactical_monthly_presence_rows,
        parsed.rows,
        batch={
            "period_start": period,
            "source_file": result.download_path.name,
            "source_sha256": source_sha256,
            "source_url": TACTICAL_MONTHLY_URL,
            "filters": {
                "area": TACTICAL_MONTHLY_AREA,
                "regional": TACTICAL_MONTHLY_REGIONAL,
                "witel": TACTICAL_MONTHLY_WITEL,
                "unit": "ALL",
                "craft": "ALL",
            },
            "technician_count": parsed.technician_count,
            "status_cell_count": parsed.status_cell_count,
            "known_status_count": parsed.known_status_count,
            "unknown_status_count": parsed.unknown_status_count,
            "unknown_codes": parsed.unknown_codes,
            "import_status": import_status,
            "message": result.message,
            "imported_by": imported_by,
        },
    )
    imported = int(store_result.get("imported") or 0)
    day_count = len(parsed.available_dates)
    message = (
        f"{imported} sel status dari {parsed.technician_count} teknisi periode {period:%Y-%m} "
        f"tersimpan; {day_count} tanggal memiliki status terverifikasi"
    )
    if parsed.unknown_codes:
        message += (
            "; kode belum dipetakan "
            + ", ".join(parsed.unknown_codes)
            + " disimpan sebagai data mentah, bukan dianggap hadir/tidak hadir"
        )
    return imported, message


async def send_tactical_summary_capture(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    command_name: str,
    title: str,
    unit: str,
    craft: str,
) -> bool:
    if update.message is None:
        return False

    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return False

    craft_label = format_tactical_filter_value(craft)
    await log_bot_usage(update, command_name, detail=f"{unit} | {craft_label}", bot=context.bot)
    await update.message.reply_text(
        f"⏳ Membuka Tactical Summary {title}.\n"
        f"Filter: Unit {unit}, Craft {craft}\n"
        "Saya akan kirim capture hasilnya setelah data selesai tampil."
    )

    client = TacticalSummaryClient(
        login_url=TACTICAL_LOGIN_URL,
        otp_url=TACTICAL_OTP_URL,
        summary_url=TACTICAL_SUMMARY_URL,
        storage_state_path=TACTICAL_STORAGE_STATE_PATH,
        screenshot_dir=TACTICAL_SCREENSHOT_DIR,
        browser_name=TACTICAL_BROWSER,
        headless=TACTICAL_HEADLESS,
        timeout_ms=TACTICAL_PAGE_TIMEOUT_SECONDS * 1000,
    )

    capture_timeout_seconds = max(
        TACTICAL_STEP_TIMEOUT_SECONDS,
        TACTICAL_PAGE_TIMEOUT_SECONDS + 30,
    )
    try:
        # PTB memproses update secara berurutan pada konfigurasi bot ini. Tanpa
        # batas waktu keras, satu page/screenshot Playwright yang menggantung
        # akan menahan /ping, /menu, dan semua perintah berikutnya berjam-jam.
        async with BROWSER_AUTOMATION_LOCK:
            result = await asyncio.wait_for(
                client.capture_summary_teknisi(unit=unit, craft=craft),
                timeout=capture_timeout_seconds,
            )
    except asyncio.TimeoutError:
        try:
            await asyncio.wait_for(client.close(), timeout=10)
        except Exception:
            pass
        detail = f"Capture Tactical timeout setelah {capture_timeout_seconds} detik"
        logger.error(detail)
        await update.message.reply_text(
            "❌ Capture Tactical melewati batas waktu dan browser sudah dihentikan.\n"
            "Bot tetap aktif; silakan ulangi perintah setelah memastikan Tactical dapat diakses."
        )
        await log_bot_usage(
            update,
            command_name,
            status="ERROR",
            detail=detail,
            bot=context.bot,
        )
        return False
    except Exception as exc:
        logger.exception("Gagal capture Tactical Summary Teknisi", exc_info=exc)
        await update.message.reply_text(f"❌ Capture Tactical gagal.\n{str(exc)[:700]}")
        await log_bot_usage(update, command_name, status="ERROR", detail=str(exc)[:250], bot=context.bot)
        return False

    if result.status == "needs_login":
        await update.message.reply_text(
            "❌ Session Tactical belum aktif atau sudah expired.\n"
            f"Jalankan /tacticallogin dulu, isi captcha dan OTP, lalu ulangi {command_name}."
        )
        await log_bot_usage(update, command_name, status="ERROR", detail=result.message[:250], bot=context.bot)
        return False

    if result.status != "success" or not result.screenshot_path or not result.screenshot_path.exists():
        await update.message.reply_text(f"❌ Capture Tactical belum berhasil.\n{result.message[:700]}")
        await log_bot_usage(update, command_name, status="ERROR", detail=result.message[:250], bot=context.bot)
        return False

    await persist_integration_values_to_db_async(
        integration="TACTICAL",
        command=command_name,
        values=result.table_values,
        screenshot_path=result.screenshot_path,
        filters={"title": title, "unit": unit, "craft": craft_label},
        source="tactical_capture",
        detail=result.message,
    )

    caption = (
        f"📊 Tactical Summary {title}\n"
        f"Unit: {unit}\n"
        f"Craft: {craft_label}"
    )
    try:
        with result.screenshot_path.open("rb") as photo:
            await update.message.reply_photo(photo=photo, caption=caption)
    except TelegramError:
        with result.screenshot_path.open("rb") as document:
            await update.message.reply_document(document=document, caption=caption)

    await log_bot_usage(
        update,
        command_name,
        status="SUCCESS",
        detail=result.screenshot_path.name,
        bot=context.bot,
    )
    return True


async def tactical_summary_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    unit, craft = parse_tactical_summary_args(context.args)
    await send_tactical_summary_capture(
        update,
        context,
        command_name="/tacticalsummary",
        title="Provisioning",
        unit=unit,
        craft=craft,
    )


async def tactical_assurance_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    unit = TACTICAL_ASSURANCE_UNIT
    craft = TACTICAL_ASSURANCE_CRAFT
    if context.args:
        unit = normalize_text(context.args[0]) or unit
    if len(context.args) > 1:
        craft = normalize_text(" ".join(context.args[1:])) or craft
    await send_tactical_summary_capture(
        update,
        context,
        command_name="/tacticalassurance",
        title="Assurance",
        unit=unit,
        craft=craft,
    )


async def tactical_summary_all_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    ok = await send_tactical_summary_capture(
        update,
        context,
        command_name="/tacticalsummaryall",
        title="Provisioning",
        unit=TACTICAL_DEFAULT_UNIT,
        craft=TACTICAL_DEFAULT_CRAFT,
    )
    if ok:
        await send_tactical_summary_capture(
            update,
            context,
            command_name="/tacticalsummaryall",
            title="Assurance",
            unit=TACTICAL_ASSURANCE_UNIT,
            craft=TACTICAL_ASSURANCE_CRAFT,
        )


async def send_tactical_summary_to_chat(
    bot: Any,
    chat_id: str,
    *,
    command_name: str,
    title: str,
    unit: str,
    craft: str,
) -> bool:
    craft_label = format_tactical_filter_value(craft)
    client = TacticalSummaryClient(
        login_url=TACTICAL_LOGIN_URL,
        otp_url=TACTICAL_OTP_URL,
        summary_url=TACTICAL_SUMMARY_URL,
        storage_state_path=TACTICAL_STORAGE_STATE_PATH,
        screenshot_dir=TACTICAL_SCREENSHOT_DIR,
        browser_name=TACTICAL_BROWSER,
        headless=TACTICAL_HEADLESS,
        timeout_ms=TACTICAL_PAGE_TIMEOUT_SECONDS * 1000,
    )

    try:
        result = await client.capture_summary_teknisi(unit=unit, craft=craft)
    except Exception as exc:
        logger.exception("Gagal auto capture Tactical Summary %s", title, exc_info=exc)
        await bot.send_message(
            chat_id=chat_id,
            text=f"❌ Auto Tactical Summary {title} gagal.\n{str(exc)[:700]}",
        )
        await log_bot_usage(
            None,
            command_name,
            status="ERROR",
            detail=str(exc)[:250],
            extra_payload={"chat_id": str(chat_id), "title": title, "craft": craft_label},
            bot=bot,
        )
        return False

    if result.status != "success" or not result.screenshot_path or not result.screenshot_path.exists():
        await bot.send_message(
            chat_id=chat_id,
            text=(
                f"❌ Auto Tactical Summary {title} belum berhasil.\n"
                f"{result.message[:700]}\n"
                "Jika session expired, owner perlu jalankan /tacticallogin ulang."
            ),
        )
        await log_bot_usage(
            None,
            command_name,
            status="ERROR",
            detail=result.message[:250],
            extra_payload={"chat_id": str(chat_id), "title": title, "craft": craft_label},
            bot=bot,
        )
        return False

    await persist_integration_values_to_db_async(
        integration="TACTICAL",
        command=command_name,
        values=result.table_values,
        screenshot_path=result.screenshot_path,
        filters={"title": title, "unit": unit, "craft": craft_label, "chat_id": str(chat_id)},
        source="tactical_auto_capture",
        detail=result.message,
    )

    caption = (
        f"📊 AUTO TACTICAL SUMMARY {title.upper()}\n"
        f"Jam: {datetime.now(LOCAL_TIMEZONE).strftime('%d/%m/%Y %H:%M')} WIB\n"
        f"Unit: {unit}\n"
        f"Craft: {craft_label}"
    )
    try:
        with result.screenshot_path.open("rb") as photo:
            await bot.send_photo(chat_id=chat_id, photo=photo, caption=caption)
    except TelegramError:
        with result.screenshot_path.open("rb") as document:
            await bot.send_document(chat_id=chat_id, document=document, caption=caption)

    await log_bot_usage(
        None,
        command_name,
        status="SUCCESS",
        detail=result.screenshot_path.name,
        extra_payload={"chat_id": str(chat_id), "title": title, "craft": craft_label},
        bot=bot,
    )
    return True


async def approve_pending_account(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    identifier = " ".join(context.args).strip()
    if not identifier:
        await update.message.reply_text(
            "Format: /approveakun NIK atau /approveakun CHAT_ID"
        )
        return

    try:
        pending_entry = find_pending_approval_entry(identifier)
        if pending_entry is None:
            await update.message.reply_text(
                "❌ Request pending tidak ditemukan. Gunakan /pendingapproval untuk melihat antrean."
            )
            return

        matched_name = ""
        if db_write_available():
            technician = await asyncio.to_thread(postgres_store.get_technician_by_nik, pending_entry["nik"])
            if technician is None:
                await update.message.reply_text(
                    f"❌ NIK {pending_entry['nik']} tidak ditemukan di PostgreSQL ArenHost technicians."
                )
                return

            existing_chat = await asyncio.to_thread(
                postgres_store.get_technician_by_chat_id,
                pending_entry.get("chat_id", ""),
            )
            if (
                existing_chat
                and normalize_nik_key(str(existing_chat.get("nik") or "")) != normalize_nik_key(pending_entry["nik"])
            ):
                await update.message.reply_text(
                    "⚠️ Chat ID pending ini sudah terhubung ke teknisi lain.\n"
                    f"Chat ID: {pending_entry['chat_id']}\n"
                    f"Teknisi saat ini: {existing_chat.get('full_name', '-') or '-'}\n"
                    "Silakan periksa data terlebih dahulu."
                )
                return

            updated = await asyncio.to_thread(
                postgres_store.update_technician_contact_by_nik,
                pending_entry["nik"],
                pending_entry.get("username", ""),
                pending_entry.get("chat_id", ""),
            )
            if not updated:
                await update.message.reply_text("❌ Kontak teknisi belum berhasil diupdate di PostgreSQL ArenHost.")
                return
            matched_name = str(technician.get("full_name") or "").strip() or pending_entry["nik"]
            await asyncio.to_thread(
                postgres_store.resolve_pending_account_approval,
                pending_entry.get("key") or pending_entry["nik"],
                "APPROVED",
                actor_user_id=str(update.effective_user.id) if update.effective_user else "",
                actor_username=update.effective_user.username if update.effective_user and update.effective_user.username else "",
                actor_full_name=update.effective_user.full_name if update.effective_user else "",
            )

            if DATA_CONTACT_SYNC_ENABLED:
                try:
                    await asyncio.to_thread(
                        update_data_telegram_contact_for_teknisi,
                        matched_name,
                        pending_entry.get("username", ""),
                        pending_entry.get("chat_id", ""),
                    )
                except Exception:
                    logger.warning("Approval DB sukses, tetapi sync kontak ke DATA Sheet gagal", exc_info=True)
        else:
            headers = await async_data_sheet_call("row_values", 1)
            all_rows = await async_data_sheet_call("get_all_values")
            target_row_index = find_data_row_index_by_nik(pending_entry["nik"], headers, all_rows)
            if target_row_index is None:
                await update.message.reply_text(
                    f"❌ NIK {pending_entry['nik']} tidak ditemukan di master teknisi."
                )
                return

            existing_chat_row = find_data_row_index_by_chat_id(pending_entry["chat_id"], headers, all_rows)
            if existing_chat_row is not None and existing_chat_row != target_row_index:
                nama_column, _, _ = get_data_contact_columns(headers)
                existing_name = (
                    all_rows[existing_chat_row - 1][nama_column - 1].strip()
                    if nama_column is not None and len(all_rows[existing_chat_row - 1]) >= nama_column
                    else "-"
                )
                await update.message.reply_text(
                    "⚠️ Chat ID pending ini sudah terhubung ke teknisi lain.\n"
                    f"Chat ID: {pending_entry['chat_id']}\n"
                    f"Teknisi saat ini: {existing_name}\n"
                    "Silakan periksa data terlebih dahulu."
                )
                return

            await asyncio.to_thread(
                update_data_contact_row,
                target_row_index,
                headers,
                pending_entry.get("username", ""),
                pending_entry.get("chat_id", ""),
            )
            matched_name = find_teknisi_by_nik(pending_entry["nik"]) or pending_entry["nik"]

        approval_detail = (
            f"NIK: {pending_entry['nik']} | CHAT ID: {pending_entry.get('chat_id', '')} | "
            f"USERNAME: {pending_entry.get('username', '')} | ACTION: APPROVE"
        )
        await log_bot_usage(
            update,
            "/approveakun",
            status="SUCCESS",
            detail=approval_detail,
            bot=context.bot,
        )

        if pending_entry.get("chat_id"):
            try:
                await context.bot.send_message(
                    chat_id=pending_entry["chat_id"],
                    text=(
                        f"{report_title('✅ AKUN TELEGRAM DI-APPROVE')}\n\n"
                        f"{REPORT_SEPARATOR}\n"
                        f"👤 Nama teknisi: {escape(matched_name)}\n"
                        f"🆔 NIK: {escape(pending_entry['nik'])}\n\n"
                        "Akun Telegram Anda sudah dihubungkan ke data teknisi.\n"
                        "Silakan gunakan /isi untuk melakukan absen."
                    ),
                    parse_mode="HTML",
                )
            except Exception as exc:
                logger.warning("Gagal mengirim notifikasi approval ke user", exc_info=exc)

        await update.message.reply_text(
            f"✅ Approval berhasil.\n"
            f"👤 Teknisi: {matched_name}\n"
            f"🆔 NIK: {pending_entry['nik']}\n"
            f"💬 Chat ID: {pending_entry.get('chat_id', '-') or '-'}"
        )
    except Exception as exc:
        logger.exception("Gagal approve akun pending", exc_info=exc)
        await update.message.reply_text(
            "❌ Gagal memproses approval akun pending."
        )


async def reject_pending_account(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    raw_args = " ".join(context.args).strip()
    if not raw_args:
        await update.message.reply_text(
            "Format: /rejectakun NIK alasan"
        )
        return

    parts = raw_args.split(maxsplit=1)
    identifier = parts[0].strip()
    reason = parts[1].strip() if len(parts) > 1 else "Data belum valid."

    try:
        pending_entry = find_pending_approval_entry(identifier)
        if pending_entry is None:
            await update.message.reply_text(
                "❌ Request pending tidak ditemukan. Gunakan /pendingapproval untuk melihat antrean."
            )
            return

        if db_write_available():
            try:
                await asyncio.to_thread(
                    postgres_store.resolve_pending_account_approval,
                    pending_entry.get("key") or pending_entry["nik"],
                    "REJECTED",
                    reason=reason,
                    actor_user_id=str(update.effective_user.id) if update.effective_user else "",
                    actor_username=update.effective_user.username if update.effective_user and update.effective_user.username else "",
                    actor_full_name=update.effective_user.full_name if update.effective_user else "",
                )
            except Exception as exc:
                mark_db_write_error(exc, "Reject pending approval akun PostgreSQL ArenHost")
                logger.warning("Gagal update status pending approval akun di PostgreSQL ArenHost", exc_info=exc)

        rejection_detail = (
            f"NIK: {pending_entry['nik']} | CHAT ID: {pending_entry.get('chat_id', '')} | "
            f"ACTION: REJECT | REASON: {reason[:120]}"
        )
        await log_bot_usage(
            update,
            "/rejectakun",
            status="SUCCESS",
            detail=rejection_detail,
            bot=context.bot,
        )

        if pending_entry.get("chat_id"):
            try:
                await context.bot.send_message(
                    chat_id=pending_entry["chat_id"],
                    text=(
                        f"{report_title('❌ PENGAJUAN AKUN BELUM DISETUJUI')}\n\n"
                        f"{REPORT_SEPARATOR}\n"
                        f"🆔 NIK: {escape(pending_entry['nik'])}\n"
                        f"📋 Alasan: {escape(reason)}\n\n"
                        "Silakan hubungi owner/admin lalu coba lagi bila data sudah benar."
                    ),
                    parse_mode="HTML",
                )
            except Exception as exc:
                logger.warning("Gagal mengirim notifikasi penolakan ke user", exc_info=exc)

        await update.message.reply_text(
            f"✅ Request NIK {pending_entry['nik']} ditolak.\nAlasan: {reason}"
        )
    except Exception as exc:
        logger.exception("Gagal reject akun pending", exc_info=exc)
        await update.message.reply_text(
            "❌ Gagal memproses penolakan akun pending."
        )


async def prompt_sbb_name_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    sbb_data = context.user_data.get("sbb_data", {})
    selected_names = sbb_data.get("selected_names", [])
    await update.message.reply_text(
        "🧾 Request OPS akan dibuat untuk:\n"
        f"{', '.join(selected_names)}\n\n"
        "Apakah request ini hanya untuk nama di atas, atau mau tambah teknisi lain?",
        reply_markup=make_dynamic_keyboard(
            ["HANYA SAYA", "TAMBAH TEKNISI LAIN"],
            placeholder="Pilih mode nama",
        ),
    )
    return STATE_SBB_NAME_MODE


async def prompt_sbb_extra_names(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    sbb_data = context.user_data.get("sbb_data", {})
    selected_names = set(sbb_data.get("selected_names", []))
    available_names = [
        name
        for name in await get_teknisi_options_async(available_only=False)
        if name not in selected_names
    ]
    options = available_names + ["SELESAI PILIH NAMA"]
    await update.message.reply_text(
        "👥 Pilih teknisi lain yang ikut terlibat.\n"
        f"Saat ini: {', '.join(sorted(selected_names))}\n\n"
        "Tekan `SELESAI PILIH NAMA` kalau sudah.",
        reply_markup=make_dynamic_keyboard(options, placeholder="Pilih nama teknisi"),
        parse_mode="Markdown",
    )
    return STATE_SBB_EXTRA_NAME


async def prompt_sbb_keperluan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    sbb_data = context.user_data.get("sbb_data", {})
    selected_keperluan = sbb_data.get("selected_keperluan", [])
    current_text = ", ".join(selected_keperluan) if selected_keperluan else "-"
    await update.message.reply_text(
        "🧾 Pilih keperluan operasional.\n"
        f"Terpilih: {current_text}\n\n"
        "Boleh pilih lebih dari satu, lalu tekan `SELESAI PILIH KEPERLUAN`.",
        reply_markup=make_dynamic_keyboard(
            SBB_KEPERLUAN_OPTIONS + ["SELESAI PILIH KEPERLUAN"],
            placeholder="Pilih keperluan",
        ),
        parse_mode="Markdown",
    )
    return STATE_SBB_KEPERLUAN


async def prompt_sbb_keperluan_detail(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text(
        "📝 Tulis detail keperluan lain tersebut.\nContoh: biaya porter, parkir khusus, atau keperluan lain yang lebih jelas.",
        reply_markup=ReplyKeyboardRemove(),
    )
    return STATE_SBB_KEPERLUAN_DETAIL


async def prompt_sbb_next_nominal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    sbb_data = context.user_data.get("sbb_data", {})
    nominal_queue = sbb_data.get("nominal_queue", [])
    nominal_index = int(sbb_data.get("nominal_index", 0))
    if nominal_index >= len(nominal_queue):
        sbb_data["nominal"] = get_total_nominal_from_amounts(sbb_data.get("keperluan_amounts", {}))
        await update.message.reply_text("🎯 Tulis tujuan penggunaan operasional ini.")
        return STATE_SBB_TUJUAN

    current_keperluan = nominal_queue[nominal_index]
    label = get_sbb_keperluan_display_label(current_keperluan, sbb_data.get("keperluan_detail", ""))
    current_amounts = sbb_data.get("keperluan_amounts", {})
    already_text = ""
    if current_amounts:
        detail_preview = build_nominal_detail_text(current_amounts, sbb_data.get("keperluan_detail", ""))
        already_text = f"\n\nSaat ini terisi:\n{detail_preview}"
    await update.message.reply_text(
        f"💰 Masukkan nominal untuk {label}.{already_text}\nContoh: 150000",
        reply_markup=ReplyKeyboardRemove(),
    )
    return STATE_SBB_NOMINAL


async def start_sbb_nominal_flow(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    sbb_data = context.user_data.get("sbb_data", {})
    sbb_data["nominal_queue"] = list(sbb_data.get("selected_keperluan", []))
    sbb_data["nominal_index"] = 0
    sbb_data["keperluan_amounts"] = {}
    return await prompt_sbb_next_nominal(update, context)


async def prompt_surat_tugas_name_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    selected_names = context.user_data.get("surat_tugas_data", {}).get("selected_names", [])
    nama_text = ", ".join(selected_names) if selected_names else "-"
    await update.message.reply_text(
        "👥 Nama teknisi terpilih:\n"
        f"{nama_text}\n\n"
        "Pilih apakah surat tugas ini hanya untuk nama di atas atau mau tambah teknisi lain.",
        reply_markup=make_dynamic_keyboard(
            SURAT_TUGAS_NAME_MODE_OPTIONS,
            placeholder="Pilih mode nama",
        ),
    )
    return STATE_ST_NAME_MODE


async def prompt_surat_tugas_extra_names(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    surat_data = context.user_data.get("surat_tugas_data", {})
    selected_names = surat_data.setdefault("selected_names", [])
    available_names = [
        name
        for name in await get_teknisi_options_async(available_only=False)
        if name not in selected_names
    ]
    keyboard_options = available_names + ["SELESAI PILIH NAMA"]
    await update.message.reply_text(
        "➕ Pilih teknisi tambahan yang ikut di surat tugas.\n"
        "Kalau sudah selesai, tekan `SELESAI PILIH NAMA`.",
        reply_markup=make_dynamic_keyboard(keyboard_options, placeholder="Pilih teknisi tambahan"),
        parse_mode="Markdown",
    )
    return STATE_ST_EXTRA_NAME


async def surat_tugas_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.effective_user is None:
        return ConversationHandler.END

    await log_bot_usage(update, "/surattugas", bot=context.bot)
    context.user_data.pop("surat_tugas_data", None)

    linked_names = await find_teknisi_by_telegram_identity_async(
        chat_id=str(update.effective_user.id),
        username=update.effective_user.username or "",
    )
    if not linked_names:
        await update.message.reply_text(
            "⚠️ Akun Telegram ini belum terhubung ke data teknisi.\n"
            "Silakan hubungkan akun dulu lewat flow approval yang sudah ada, lalu coba lagi.",
            reply_markup=ReplyKeyboardRemove(),
        )
        return ConversationHandler.END

    initialize_surat_tugas_request_data(
        context,
        requester_chat_id=str(update.effective_user.id),
        requester_username=update.effective_user.username or "",
        requester_full_name=update.effective_user.full_name or "",
    )

    if len(linked_names) == 1:
        context.user_data["surat_tugas_data"]["selected_names"] = [linked_names[0]]
        return await prompt_surat_tugas_name_mode(update, context)

    context.user_data["surat_tugas_linked_options"] = linked_names
    await update.message.reply_text(
        "👤 Akun Telegram ini terhubung ke lebih dari satu nama.\n"
        "Pilih nama utama untuk surat tugas ini:",
        reply_markup=make_dynamic_keyboard(linked_names, placeholder="Pilih nama utama"),
    )
    return STATE_ST_PRIMARY_NAME


async def surat_tugas_primary_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_PRIMARY_NAME

    options = context.user_data.get("surat_tugas_linked_options", [])
    selected_name = normalize_text(update.message.text)
    if selected_name not in options:
        await update.message.reply_text(
            "⚠️ Nama utama tidak valid. Pilih dari tombol yang tersedia.",
            reply_markup=make_dynamic_keyboard(options, placeholder="Pilih nama utama"),
        )
        return STATE_ST_PRIMARY_NAME

    context.user_data["surat_tugas_data"]["selected_names"] = [selected_name]
    return await prompt_surat_tugas_name_mode(update, context)


async def surat_tugas_name_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_NAME_MODE

    choice = normalize_text(update.message.text).upper()
    if choice == "HANYA SAYA":
        await update.message.reply_text("📝 Masukkan perihal pekerjaan.")
        return STATE_ST_PERIHAL
    if choice == "TAMBAH TEKNISI LAIN":
        return await prompt_surat_tugas_extra_names(update, context)

    await update.message.reply_text(
        "⚠️ Pilihan tidak valid. Gunakan tombol yang tersedia.",
        reply_markup=make_dynamic_keyboard(
            SURAT_TUGAS_NAME_MODE_OPTIONS,
            placeholder="Pilih mode nama",
        ),
    )
    return STATE_ST_NAME_MODE


async def surat_tugas_extra_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_EXTRA_NAME

    selected_value = normalize_text(update.message.text)
    surat_data = context.user_data.get("surat_tugas_data", {})
    selected_names = surat_data.setdefault("selected_names", [])
    available_names = [
        name
        for name in await get_teknisi_options_async(available_only=False)
        if name not in selected_names
    ]

    if selected_value == "SELESAI PILIH NAMA":
        if not selected_names:
            await update.message.reply_text("⚠️ Minimal pilih satu teknisi.")
            return await prompt_surat_tugas_extra_names(update, context)
        await update.message.reply_text("📝 Masukkan perihal pekerjaan.")
        return STATE_ST_PERIHAL

    if selected_value not in available_names:
        await update.message.reply_text("⚠️ Nama teknisi tidak valid. Pilih dari tombol yang tersedia.")
        return await prompt_surat_tugas_extra_names(update, context)

    selected_names.append(selected_value)
    await update.message.reply_text(
        f"✅ {selected_value} ditambahkan.\n"
        f"Total teknisi: {len(selected_names)}"
    )
    return await prompt_surat_tugas_extra_names(update, context)


async def surat_tugas_perihal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_PERIHAL

    perihal = normalize_text(update.message.text)
    if not perihal:
        await update.message.reply_text("⚠️ Perihal pekerjaan tidak boleh kosong.")
        return STATE_ST_PERIHAL

    context.user_data["surat_tugas_data"]["perihal_pekerjaan"] = perihal
    await update.message.reply_text("📍 Masukkan lokasi pekerjaan. Contoh: KURUN, SEI HANYO, TEWAH")
    return STATE_ST_LOKASI


async def surat_tugas_lokasi(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_LOKASI

    lokasi = normalize_text(update.message.text)
    if not lokasi:
        await update.message.reply_text("⚠️ Lokasi pekerjaan tidak boleh kosong.")
        return STATE_ST_LOKASI

    context.user_data["surat_tugas_data"]["di_lokasi"] = lokasi
    await update.message.reply_text("🏙️ Masukkan kota asal. Contoh: PALANGKARAYA")
    return STATE_ST_KOTA_ASAL


async def surat_tugas_kota_asal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_KOTA_ASAL

    kota_asal = normalize_text(update.message.text)
    if not kota_asal:
        await update.message.reply_text("⚠️ Kota asal tidak boleh kosong.")
        return STATE_ST_KOTA_ASAL

    context.user_data["surat_tugas_data"]["kota_asal"] = kota_asal
    await update.message.reply_text("🧭 Masukkan kota tujuan. Contoh: KUALA KURUN")
    return STATE_ST_KOTA_TUJUAN


async def surat_tugas_kota_tujuan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_KOTA_TUJUAN

    kota_tujuan = normalize_text(update.message.text)
    if not kota_tujuan:
        await update.message.reply_text("⚠️ Kota tujuan tidak boleh kosong.")
        return STATE_ST_KOTA_TUJUAN

    context.user_data["surat_tugas_data"]["kota_tujuan"] = kota_tujuan
    await update.message.reply_text(
        "📅 Masukkan tanggal mulai.\n"
        "Contoh: 15-04-2026 atau 15 April 2026"
    )
    return STATE_ST_TANGGAL_MULAI


async def surat_tugas_tanggal_mulai(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_TANGGAL_MULAI

    parsed = parse_surat_tugas_date(update.message.text)
    if parsed is None:
        await update.message.reply_text("⚠️ Format tanggal mulai belum terbaca. Contoh: 15-04-2026")
        return STATE_ST_TANGGAL_MULAI

    context.user_data["surat_tugas_data"]["tanggal_mulai"] = format_surat_tugas_date(parsed)
    context.user_data["surat_tugas_data"]["tanggal_mulai_raw"] = parsed.strftime("%Y-%m-%d")
    await update.message.reply_text(
        "📅 Masukkan tanggal selesai.\n"
        "Contoh: 19-04-2026 atau 19 April 2026"
    )
    return STATE_ST_TANGGAL_SELESAI


async def surat_tugas_tanggal_selesai(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_TANGGAL_SELESAI

    parsed = parse_surat_tugas_date(update.message.text)
    if parsed is None:
        await update.message.reply_text("⚠️ Format tanggal selesai belum terbaca. Contoh: 19-04-2026")
        return STATE_ST_TANGGAL_SELESAI

    surat_data = context.user_data.get("surat_tugas_data", {})
    start_raw = surat_data.get("tanggal_mulai_raw", "")
    start_dt = datetime.strptime(start_raw, "%Y-%m-%d") if start_raw else None
    if start_dt is not None and parsed < start_dt:
        await update.message.reply_text("⚠️ Tanggal selesai tidak boleh lebih awal dari tanggal mulai.")
        return STATE_ST_TANGGAL_SELESAI

    surat_data["tanggal_selesai"] = format_surat_tugas_date(parsed)
    surat_data["tanggal_selesai_raw"] = parsed.strftime("%Y-%m-%d")
    await update.message.reply_text(
        "🗂️ Masukkan jenis penugasan RIFO / TA.",
        reply_markup=make_dynamic_keyboard(SURAT_TUGAS_RIFO_OPTIONS, placeholder="Pilih RIFO / TA"),
    )
    return STATE_ST_RIFO_TA


async def surat_tugas_rifo_ta(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_RIFO_TA

    rifo_ta = normalize_text(update.message.text).upper()
    if rifo_ta not in SURAT_TUGAS_RIFO_OPTIONS:
        await update.message.reply_text(
            "⚠️ Pilihan RIFO / TA tidak valid.",
            reply_markup=make_dynamic_keyboard(SURAT_TUGAS_RIFO_OPTIONS, placeholder="Pilih RIFO / TA"),
        )
        return STATE_ST_RIFO_TA

    context.user_data["surat_tugas_data"]["rifo_ta"] = rifo_ta
    await update.message.reply_text(
        "🏨 Masukkan penginapan.\n"
        "Contoh: HOTEL / TIDAK / BASECAMP / -"
    )
    return STATE_ST_PENGINAPAN


async def surat_tugas_penginapan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_PENGINAPAN

    penginapan = normalize_text(update.message.text)
    if not penginapan:
        await update.message.reply_text("⚠️ Penginapan tidak boleh kosong. Isi `-` jika tidak ada.")
        return STATE_ST_PENGINAPAN

    context.user_data["surat_tugas_data"]["penginapan"] = penginapan
    await update.message.reply_text(
        "🚗 Masukkan transportasi.\n"
        "Contoh: Motor / Mobil dinas / Travel / Bis / Pesawat"
    )
    return STATE_ST_TRANSPORTASI


async def surat_tugas_transportasi(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_TRANSPORTASI

    transportasi = normalize_text(update.message.text)
    if not transportasi:
        await update.message.reply_text("⚠️ Transportasi tidak boleh kosong.")
        return STATE_ST_TRANSPORTASI

    context.user_data["surat_tugas_data"]["transportasi"] = transportasi
    await update.message.reply_text(
        "👥 Masukkan CC.\n"
        "Contoh: @Putte29 @nraliahifji\n"
        "Kalau tidak ada, isi `-`.",
        reply_markup=ReplyKeyboardRemove(),
    )
    return STATE_ST_CC


async def surat_tugas_cc(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_CC

    cc_value = normalize_text(update.message.text) or "-"
    context.user_data["surat_tugas_data"]["cc"] = cc_value
    preview = build_surat_tugas_message(context.user_data["surat_tugas_data"])
    await update.message.reply_text(
        "📄 Preview surat tugas:\n\n"
        f"{preview}\n\n"
        "Kalau sudah sesuai, tekan `KIRIM SURAT TUGAS`.",
        reply_markup=make_dynamic_keyboard(
            ["KIRIM SURAT TUGAS"],
            placeholder="Kirim surat tugas",
        ),
    )
    return STATE_ST_CONFIRM


async def surat_tugas_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_ST_CONFIRM

    choice = normalize_text(update.message.text).upper()
    if choice != "KIRIM SURAT TUGAS":
        await update.message.reply_text(
            "⚠️ Pilihan tidak valid. Gunakan tombol `KIRIM SURAT TUGAS` atau /batal."
        )
        return STATE_ST_CONFIRM

    surat_data = context.user_data.get("surat_tugas_data", {})
    request_id = await asyncio.to_thread(get_next_surat_tugas_request_id)
    formatted_message = build_surat_tugas_message(surat_data)
    payload = build_surat_tugas_payload(surat_data, request_id, formatted_message)
    saved_db = False
    if db_write_available():
        try:
            await asyncio.to_thread(postgres_store.upsert_surat_tugas_request, payload)
            saved_db = True
        except Exception as exc:
            mark_db_write_error(exc, "Surat tugas PostgreSQL ArenHost")
            logger.warning("Gagal menyimpan surat tugas ke PostgreSQL ArenHost, fallback Sheets bila tersedia", exc_info=exc)

    if not saved_db or SURAT_TUGAS_GSHEET_WRITE_BACKUP_ENABLED:
        await asyncio.to_thread(ensure_surat_tugas_sheet_headers)
        row = [payload.get(header, "") for header in SURAT_TUGAS_HEADERS]
        await asyncio.to_thread(
            surat_tugas_sheet_call,
            "append_row",
            row,
            value_input_option="USER_ENTERED",
        )
    await send_surat_tugas_notifications(
        context.bot,
        request_id,
        formatted_message,
        surat_data.get("requester_full_name") or surat_data.get("requester_username", ""),
    )

    await log_bot_usage(update, "/surattugas", detail=request_id, bot=context.bot)
    await update.message.reply_text(
        f"✅ SURAT TUGAS BERHASIL DIBUAT ({request_id})\n\n{formatted_message}",
        reply_markup=ReplyKeyboardRemove(),
    )
    context.user_data.pop("surat_tugas_data", None)
    context.user_data.pop("surat_tugas_linked_options", None)
    return ConversationHandler.END


async def sbb_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.effective_user is None:
        return ConversationHandler.END

    await log_bot_usage(update, "/ops", bot=context.bot)
    open_entry = await asyncio.to_thread(
        find_open_ops_for_request,
        requester_chat_id=str(update.effective_user.id),
    )
    if open_entry:
        await update.message.reply_text(
            build_open_ops_block_message(open_entry),
            parse_mode="HTML",
            reply_markup=ReplyKeyboardRemove(),
        )
        return ConversationHandler.END

    context.user_data.pop("sbb_data", None)
    linked_names = await find_teknisi_by_telegram_identity_async(
        chat_id=str(update.effective_user.id),
        username=update.effective_user.username or "",
    )
    if not linked_names:
        await update.message.reply_text(
            "⚠️ Akun Telegram ini belum terhubung ke data teknisi.\n"
            "Silakan ajukan approval akun lebih dulu lewat /isi atau hubungi owner.",
            reply_markup=ReplyKeyboardRemove(),
        )
        return ConversationHandler.END

    initialize_sbb_request_data(
        context,
        requester_chat_id=str(update.effective_user.id),
        requester_username=update.effective_user.username or "",
        requester_full_name=update.effective_user.full_name or "",
    )

    if len(linked_names) == 1:
        context.user_data["sbb_data"]["selected_names"] = [linked_names[0]]
        return await prompt_sbb_name_mode(update, context)

    context.user_data["sbb_linked_options"] = linked_names
    await update.message.reply_text(
        "👤 Akun Telegram ini terhubung ke lebih dari satu nama.\n"
        "Pilih nama utama untuk request OPS ini:",
        reply_markup=make_dynamic_keyboard(linked_names, placeholder="Pilih nama utama"),
    )
    return STATE_SBB_PRIMARY_NAME


async def sbb_primary_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_PRIMARY_NAME

    options = context.user_data.get("sbb_linked_options", [])
    selected_name = normalize_text(update.message.text)
    if selected_name not in options:
        await update.message.reply_text(
            "⚠️ Nama utama tidak valid. Pilih dari tombol yang tersedia.",
            reply_markup=make_dynamic_keyboard(options, placeholder="Pilih nama utama"),
        )
        return STATE_SBB_PRIMARY_NAME

    context.user_data["sbb_data"]["selected_names"] = [selected_name]
    return await prompt_sbb_name_mode(update, context)


async def sbb_name_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_NAME_MODE

    choice = normalize_text(update.message.text).upper()
    if choice == "HANYA SAYA":
        return await prompt_sbb_keperluan(update, context)
    if choice == "TAMBAH TEKNISI LAIN":
        return await prompt_sbb_extra_names(update, context)

    await update.message.reply_text(
        "⚠️ Pilihan tidak valid. Gunakan tombol yang tersedia.",
        reply_markup=make_dynamic_keyboard(
            ["HANYA SAYA", "TAMBAH TEKNISI LAIN"],
            placeholder="Pilih mode nama",
        ),
    )
    return STATE_SBB_NAME_MODE


async def sbb_extra_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_EXTRA_NAME

    selected_value = normalize_text(update.message.text)
    sbb_data = context.user_data.get("sbb_data", {})
    selected_names = sbb_data.setdefault("selected_names", [])
    available_names = [
        name
        for name in await get_teknisi_options_async(available_only=False)
        if name not in selected_names
    ]

    if selected_value == "SELESAI PILIH NAMA":
        if not selected_names:
            await update.message.reply_text("⚠️ Minimal pilih satu nama teknisi.")
            return await prompt_sbb_extra_names(update, context)
        return await prompt_sbb_keperluan(update, context)

    if selected_value not in available_names:
        await update.message.reply_text(
            "⚠️ Nama teknisi tidak valid. Pilih dari tombol yang tersedia."
        )
        return await prompt_sbb_extra_names(update, context)

    selected_names.append(selected_value)
    await update.message.reply_text(
        f"✅ {selected_value} ditambahkan.\n"
        f"Total teknisi: {len(selected_names)}"
    )
    return await prompt_sbb_extra_names(update, context)


async def sbb_keperluan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_KEPERLUAN

    choice = normalize_text(update.message.text).upper()
    sbb_data = context.user_data.get("sbb_data", {})
    selected_keperluan = sbb_data.setdefault("selected_keperluan", [])

    if choice == "SELESAI PILIH KEPERLUAN":
        if not selected_keperluan:
            await update.message.reply_text("⚠️ Minimal pilih satu keperluan.")
            return await prompt_sbb_keperluan(update, context)

        if "LAINNYA" in selected_keperluan and not normalize_text(sbb_data.get("keperluan_detail", "")):
            return await prompt_sbb_keperluan_detail(update, context)
        return await start_sbb_nominal_flow(update, context)

    if choice not in SBB_KEPERLUAN_OPTIONS:
        await update.message.reply_text("⚠️ Keperluan tidak valid.")
        return await prompt_sbb_keperluan(update, context)

    if choice not in selected_keperluan:
        selected_keperluan.append(choice)
    await update.message.reply_text(
        f"✅ Keperluan terpilih: {', '.join(selected_keperluan)}"
    )
    return await prompt_sbb_keperluan(update, context)


async def sbb_keperluan_detail(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_KEPERLUAN_DETAIL

    detail = normalize_text(update.message.text)
    if not detail:
        await update.message.reply_text("⚠️ Detail keperluan lain tidak boleh kosong.")
        return STATE_SBB_KEPERLUAN_DETAIL

    context.user_data["sbb_data"]["keperluan_detail"] = detail
    return await start_sbb_nominal_flow(update, context)


async def sbb_nominal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_NOMINAL

    nominal = parse_positive_integer(update.message.text)
    if nominal is None:
        await update.message.reply_text(
            "⚠️ Nominal tidak valid. Masukkan angka saja, misalnya 150000."
        )
        return STATE_SBB_NOMINAL

    sbb_data = context.user_data.get("sbb_data", {})
    nominal_queue = sbb_data.get("nominal_queue", [])
    nominal_index = int(sbb_data.get("nominal_index", 0))
    if nominal_index >= len(nominal_queue):
        return await prompt_sbb_next_nominal(update, context)

    current_keperluan = nominal_queue[nominal_index]
    sbb_data.setdefault("keperluan_amounts", {})[current_keperluan] = nominal
    sbb_data["nominal_index"] = nominal_index + 1
    return await prompt_sbb_next_nominal(update, context)


async def sbb_tujuan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_TUJUAN

    tujuan = normalize_text(update.message.text)
    if not tujuan:
        await update.message.reply_text("⚠️ Tujuan tidak boleh kosong.")
        return STATE_SBB_TUJUAN

    context.user_data["sbb_data"]["tujuan"] = tujuan
    await update.message.reply_text("🚘 Masukkan plat kendaraan. Contoh: KH1234AB")
    return STATE_SBB_PLAT


async def sbb_plat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_PLAT

    plat = normalize_text(update.message.text).upper()
    if len(plat) < 4:
        await update.message.reply_text("⚠️ Plat kendaraan tidak valid.")
        return STATE_SBB_PLAT

    context.user_data["sbb_data"]["plat"] = plat
    request_id = context.user_data.get("sbb_data", {}).get("preview_request_id", "") or await asyncio.to_thread(get_next_sbb_request_id)
    context.user_data["sbb_data"]["preview_request_id"] = request_id
    await asyncio.to_thread(
        ensure_sbb_draft_request_for_async,
        context.user_data["sbb_data"],
        request_id,
        update.effective_user,
    )
    await send_ops_capture_prompt(
        update.message,
        request_id,
        "plat",
        file_prompt="📎 Kirim evident plat kendaraan dalam bentuk FILE, bukan foto biasa.",
        web_prompt="📷 Kalau mau ambil foto plat real-time dengan kamera dan lokasi aktif, buka Web Capture OPS ini:",
    )
    return STATE_SBB_PLAT_EVIDENT


async def sbb_plat_evident(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or (not update.message.photo and not update.message.document):
        await update.message.reply_text("⚠️ Kirim evident plat kendaraan sebagai FILE.")
        return STATE_SBB_PLAT_EVIDENT
    if update.message.photo and not update.message.document:
        await update.message.reply_text(
            "❌ Evident plat harus dikirim sebagai FILE, bukan foto biasa, agar kualitas dan metadata lebih terjaga."
        )
        return STATE_SBB_PLAT_EVIDENT

    request_id = context.user_data.get("sbb_data", {}).get("preview_request_id", "") or await asyncio.to_thread(get_next_sbb_request_id)
    context.user_data["sbb_data"]["preview_request_id"] = request_id
    file_name, file_path = await save_sbb_file(update, request_id, "plat")
    context.user_data["sbb_data"]["plat_evident"] = file_path
    context.user_data["sbb_data"]["plat_evident_name"] = file_name
    plat_analysis = analyze_ops_evidence(
        file_path=file_path,
        image_kind="PLAT",
        request_date_text=datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y"),
        is_document=bool(update.message.document),
    )
    context.user_data["sbb_data"]["plat_evident_analysis"] = plat_analysis
    await update.message.reply_text(
        "🧪 Analisa plat\n"
        f"{plat_analysis}\n\n"
        "Pilih tindak lanjut foto ini:",
        reply_markup=make_dynamic_keyboard(SBB_EVIDENT_REVIEW_OPTIONS, placeholder="Pilih tindak lanjut"),
    )
    return STATE_SBB_PLAT_REVIEW


async def sbb_plat_evident_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_PLAT_EVIDENT
    if not is_sbb_web_upload_continue_choice(update.message.text):
        await update.message.reply_text(
            "⚠️ Kirim evident plat sebagai FILE di Telegram, atau tekan tombol setelah upload dari Web Capture OPS selesai.",
            reply_markup=make_dynamic_keyboard(
                [SBB_WEB_UPLOAD_CONTINUE_OPTION],
                placeholder="Konfirmasi upload web",
            ),
        )
        return STATE_SBB_PLAT_EVIDENT

    request_id = context.user_data.get("sbb_data", {}).get("preview_request_id", "") or await asyncio.to_thread(get_next_sbb_request_id)
    context.user_data.setdefault("sbb_data", {})["preview_request_id"] = request_id
    await asyncio.to_thread(
        ensure_sbb_draft_request_for_async,
        context.user_data["sbb_data"],
        request_id,
        update.effective_user,
    )
    entry = await asyncio.to_thread(get_sbb_request_entry, request_id) or {}
    file_path = normalize_text(str(entry.get("plat evident", "")))
    plat_analysis = normalize_text(str(entry.get("plat evident analysis", "")))
    if not file_path:
        await send_ops_capture_prompt(
            update.message,
            request_id,
            "plat",
            file_prompt="⚠️ Evident plat dari Web Capture belum terdeteksi. Silakan upload dulu atau kirim sebagai FILE di Telegram.",
            web_prompt="📷 Buka kembali Web Capture OPS untuk ambil foto plat:",
        )
        return STATE_SBB_PLAT_EVIDENT

    sbb_data = context.user_data.setdefault("sbb_data", {})
    sbb_data["preview_request_id"] = request_id
    sbb_data["plat_evident"] = file_path
    sbb_data["plat_evident_name"] = get_attachment_display_name(file_path)
    sbb_data["plat_evident_analysis"] = plat_analysis
    await update.message.reply_text(
        "✅ Evident plat dari Web Capture OPS sudah terbaca."
    )
    await update.message.reply_text(
        "🧪 Analisa plat\n"
        f"{plat_analysis}\n\n"
        "Pilih tindak lanjut foto ini:",
        reply_markup=make_dynamic_keyboard(SBB_EVIDENT_REVIEW_OPTIONS, placeholder="Pilih tindak lanjut"),
    )
    return STATE_SBB_PLAT_REVIEW


async def sbb_plat_review(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_PLAT_REVIEW

    choice = normalize_text(update.message.text).upper()
    sbb_data = context.user_data.get("sbb_data", {})

    if choice == "INPUT ULANG FOTO":
        await notify_owner_plate_reupload(context.bot, sbb_data)
        sbb_data["plat_evident"] = ""
        sbb_data["plat_evident_name"] = ""
        sbb_data["plat_evident_analysis"] = ""
        await update.message.reply_text(
            "📎 Silakan kirim ulang evident plat kendaraan dalam bentuk FILE.",
            reply_markup=ReplyKeyboardRemove(),
        )
        return STATE_SBB_PLAT_EVIDENT

    if choice == "YAKIN FOTO INI REAL":
        await update.message.reply_text(
            "🏍️ Pilih jenis kendaraan:",
            reply_markup=make_dynamic_keyboard(SBB_JENIS_OPTIONS, placeholder="Pilih jenis"),
        )
        return STATE_SBB_JENIS

    await update.message.reply_text(
        "⚠️ Pilihan tidak valid. Gunakan tombol yang tersedia.",
        reply_markup=make_dynamic_keyboard(SBB_EVIDENT_REVIEW_OPTIONS, placeholder="Pilih tindak lanjut"),
    )
    return STATE_SBB_PLAT_REVIEW


async def sbb_jenis(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_JENIS

    jenis = normalize_text(update.message.text).upper()
    if jenis not in SBB_JENIS_OPTIONS:
        await update.message.reply_text(
            "⚠️ Jenis kendaraan tidak valid.",
            reply_markup=make_dynamic_keyboard(SBB_JENIS_OPTIONS, placeholder="Pilih jenis"),
        )
        return STATE_SBB_JENIS

    context.user_data["sbb_data"]["jenis"] = jenis
    await update.message.reply_text("📟 Masukkan ODO sebelum isi.")
    return STATE_SBB_ODO


async def sbb_odo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_ODO

    odo = parse_positive_integer(update.message.text)
    if odo is None:
        await update.message.reply_text("⚠️ ODO tidak valid. Masukkan angka saja.")
        return STATE_SBB_ODO

    context.user_data["sbb_data"]["odo_sebelum"] = odo
    request_id = context.user_data.get("sbb_data", {}).get("preview_request_id", "") or await asyncio.to_thread(get_next_sbb_request_id)
    context.user_data["sbb_data"]["preview_request_id"] = request_id
    await asyncio.to_thread(
        ensure_sbb_draft_request_for_async,
        context.user_data["sbb_data"],
        request_id,
        update.effective_user,
    )
    await send_ops_capture_prompt(
        update.message,
        request_id,
        "odo_sebelum",
        file_prompt="📎 Kirim evident ODO sebelum dalam bentuk FILE, bukan foto biasa.",
        web_prompt="📷 Kalau mau ambil foto ODO sebelum real-time dengan kamera dan lokasi aktif, buka Web Capture OPS ini:",
    )
    return STATE_SBB_ODO_EVIDENT


async def sbb_odo_evident(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or (not update.message.photo and not update.message.document):
        await update.message.reply_text("⚠️ Kirim evident ODO sebelum sebagai FILE.")
        return STATE_SBB_ODO_EVIDENT
    if update.message.photo and not update.message.document:
        await update.message.reply_text(
            "❌ Evident ODO sebelum harus dikirim sebagai FILE, bukan foto biasa, agar validasi anti-fraud lebih akurat."
        )
        return STATE_SBB_ODO_EVIDENT

    request_id = context.user_data.get("sbb_data", {}).get("preview_request_id", "") or await asyncio.to_thread(get_next_sbb_request_id)
    context.user_data["sbb_data"]["preview_request_id"] = request_id
    file_name, file_path = await save_sbb_file(update, request_id, "odo_sebelum")
    context.user_data["sbb_data"]["odo_sebelum_evident"] = file_path
    context.user_data["sbb_data"]["odo_sebelum_evident_name"] = file_name
    sbb_data = context.user_data.get("sbb_data", {})
    odo_before_analysis = analyze_ops_evidence(
        file_path=file_path,
        image_kind="ODO_SEBELUM",
        request_date_text=datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y"),
        is_document=bool(update.message.document),
        typed_odo=parse_positive_integer(str(sbb_data.get("odo_sebelum", ""))),
        vehicle_type=str(sbb_data.get("jenis", "")),
        detail_nominal=build_nominal_detail_text(
            sbb_data.get("keperluan_amounts", {}),
            str(sbb_data.get("keperluan_detail", "")),
        ),
    )
    context.user_data["sbb_data"]["odo_sebelum_analysis"] = odo_before_analysis

    await update.message.reply_text(
        "🧠 Analisa ODO sebelum:\n"
        f"{odo_before_analysis}\n\n"
        "Pilih tindak lanjut foto ini:",
        reply_markup=make_dynamic_keyboard(SBB_EVIDENT_REVIEW_OPTIONS, placeholder="Pilih tindak lanjut"),
    )
    return STATE_SBB_ODO_REVIEW


async def sbb_odo_evident_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_ODO_EVIDENT
    if not is_sbb_web_upload_continue_choice(update.message.text):
        await update.message.reply_text(
            "⚠️ Kirim evident ODO sebelum sebagai FILE di Telegram, atau tekan tombol setelah upload dari Web Capture OPS selesai.",
            reply_markup=make_dynamic_keyboard(
                [SBB_WEB_UPLOAD_CONTINUE_OPTION],
                placeholder="Konfirmasi upload web",
            ),
        )
        return STATE_SBB_ODO_EVIDENT

    request_id = context.user_data.get("sbb_data", {}).get("preview_request_id", "") or await asyncio.to_thread(get_next_sbb_request_id)
    context.user_data.setdefault("sbb_data", {})["preview_request_id"] = request_id
    await asyncio.to_thread(
        ensure_sbb_draft_request_for_async,
        context.user_data["sbb_data"],
        request_id,
        update.effective_user,
    )
    entry = await asyncio.to_thread(get_sbb_request_entry, request_id) or {}
    file_path = normalize_text(str(entry.get("odo sebelum evident", "")))
    analysis_text = normalize_text(str(entry.get("odo sebelum analysis", "")))
    if not file_path:
        await send_ops_capture_prompt(
            update.message,
            request_id,
            "odo_sebelum",
            file_prompt="⚠️ Evident ODO sebelum dari Web Capture belum terdeteksi. Silakan upload dulu atau kirim sebagai FILE di Telegram.",
            web_prompt="📷 Buka kembali Web Capture OPS untuk ambil foto ODO sebelum:",
        )
        return STATE_SBB_ODO_EVIDENT

    sbb_data = context.user_data.setdefault("sbb_data", {})
    sbb_data["preview_request_id"] = request_id
    sbb_data["odo_sebelum_evident"] = file_path
    sbb_data["odo_sebelum_evident_name"] = get_attachment_display_name(file_path)
    sbb_data["odo_sebelum_analysis"] = analysis_text
    await update.message.reply_text(
        "✅ Evident ODO sebelum dari Web Capture OPS sudah terbaca."
    )
    await update.message.reply_text(
        "🧠 Analisa ODO sebelum:\n"
        f"{analysis_text}\n\n"
        "Pilih tindak lanjut foto ini:",
        reply_markup=make_dynamic_keyboard(SBB_EVIDENT_REVIEW_OPTIONS, placeholder="Pilih tindak lanjut"),
    )
    return STATE_SBB_ODO_REVIEW


async def sbb_odo_review(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_ODO_REVIEW

    choice = normalize_text(update.message.text).upper()
    sbb_data = context.user_data.get("sbb_data", {})

    if choice == "INPUT ULANG FOTO":
        await notify_owner_odo_before_reupload(context.bot, sbb_data)
        sbb_data["odo_sebelum_evident"] = ""
        sbb_data["odo_sebelum_evident_name"] = ""
        sbb_data["odo_sebelum_analysis"] = ""
        await update.message.reply_text(
            "📎 Silakan kirim ulang evident ODO sebelum dalam bentuk FILE.",
            reply_markup=ReplyKeyboardRemove(),
        )
        return STATE_SBB_ODO_EVIDENT

    if choice == "YAKIN FOTO INI REAL":
        await update.message.reply_text(
            "🏦 Pilih metode pembayaran yang diinginkan:",
            reply_markup=make_dynamic_keyboard(SBB_METODE_OPTIONS, placeholder="Pilih metode"),
        )
        return STATE_SBB_METODE

    await update.message.reply_text(
        "⚠️ Pilihan tidak valid. Gunakan tombol yang tersedia.",
        reply_markup=make_dynamic_keyboard(SBB_EVIDENT_REVIEW_OPTIONS, placeholder="Pilih tindak lanjut"),
    )
    return STATE_SBB_ODO_REVIEW


async def sbb_metode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_METODE

    metode = normalize_text(update.message.text).upper()
    if metode not in SBB_METODE_OPTIONS:
        await update.message.reply_text(
            "⚠️ Metode tidak valid.",
            reply_markup=make_dynamic_keyboard(SBB_METODE_OPTIONS, placeholder="Pilih metode"),
        )
        return STATE_SBB_METODE

    context.user_data["sbb_data"]["metode"] = metode
    await update.message.reply_text(
        "💳 Masukkan No Rek / No HP tujuan.\n"
        "Disarankan Mandiri, DANA, GoPay, ShopeePay, atau LinkAja agar pencairan lebih cepat.",
        reply_markup=ReplyKeyboardRemove(),
    )
    return STATE_SBB_REKENING


async def sbb_rekening(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_REKENING

    rekening = normalize_text(update.message.text)
    if not rekening:
        await update.message.reply_text("⚠️ No Rek / No HP tujuan tidak boleh kosong.")
        return STATE_SBB_REKENING

    metode = context.user_data.get("sbb_data", {}).get("metode", "")
    digits = re.sub(r"\D+", "", rekening)
    if metode in {"LINKAJA", "DANA", "GOPAY", "SHOPEEPAY"} and len(digits) < 10:
        await update.message.reply_text(f"⚠️ Nomor {metode.title()} tidak valid.")
        return STATE_SBB_REKENING
    if metode not in {"LINKAJA", "DANA", "GOPAY", "SHOPEEPAY"} and len(digits) < 8:
        await update.message.reply_text("⚠️ Nomor rekening tidak valid.")
        return STATE_SBB_REKENING

    context.user_data["sbb_data"]["no_rek"] = rekening
    await update.message.reply_text(
        build_sbb_request_message(context.user_data["sbb_data"]),
        parse_mode="HTML",
        reply_markup=make_dynamic_keyboard(["KIRIM OPS"], placeholder="Konfirmasi"),
    )
    return STATE_SBB_CONFIRM


async def finalize_sbb_submission(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    broadcast_notifications: bool,
) -> int:
    if update.message is None or update.effective_user is None:
        return ConversationHandler.END

    sbb_data = context.user_data.get("sbb_data", {})
    selected_names = list(dict.fromkeys(sbb_data.get("selected_names", [])))
    profile_summary = build_sbb_profile_summary(selected_names)
    request_time = datetime.now(LOCAL_TIMEZONE)
    request_id = sbb_data.get("preview_request_id", "") or await asyncio.to_thread(get_next_sbb_request_id)
    existing_entry = await asyncio.to_thread(get_sbb_request_entry, request_id) or {}
    open_entry = await asyncio.to_thread(
        find_open_ops_for_request,
        requester_chat_id=str(update.effective_user.id),
        selected_names=selected_names,
        selected_niks=profile_summary.get("nik", ""),
        exclude_request_id=request_id,
    )
    if open_entry:
        await update.message.reply_text(
            build_open_ops_block_message(open_entry),
            parse_mode="HTML",
            reply_markup=ReplyKeyboardRemove(),
        )
        context.user_data.pop("sbb_data", None)
        context.user_data.pop("sbb_linked_options", None)
        return ConversationHandler.END

    payload = {
        "request_id": request_id,
        "timestamp": request_time.strftime("%d/%m/%Y %H:%M:%S"),
        "tanggal": request_time.strftime("%d/%m/%Y"),
        "nama_teknisi": " | ".join(selected_names),
        "jumlah_teknisi": str(len(selected_names)),
        "nik": profile_summary.get("nik", ""),
        "keperluan": ", ".join(sbb_data.get("selected_keperluan", [])),
        "detail_keperluan": sbb_data.get("keperluan_detail", ""),
        "nominal": str(get_total_nominal_from_amounts(sbb_data.get("keperluan_amounts", {}))),
        "detail_nominal": build_nominal_detail_text(
            sbb_data.get("keperluan_amounts", {}),
            sbb_data.get("keperluan_detail", ""),
        ),
        "tujuan": sbb_data.get("tujuan", ""),
        "plat": sbb_data.get("plat", ""),
        "plat_evident": sbb_data.get("plat_evident", ""),
        "plat_evident_analysis": sbb_data.get("plat_evident_analysis", ""),
        "jenis": sbb_data.get("jenis", ""),
        "odo_sebelum": str(sbb_data.get("odo_sebelum", "")),
        "odo_sebelum_evident": sbb_data.get("odo_sebelum_evident", "") or existing_entry.get("odo sebelum evident", ""),
        "odo_sebelum_analysis": sbb_data.get("odo_sebelum_analysis", "") or existing_entry.get("odo sebelum analysis", ""),
        "metode": sbb_data.get("metode", ""),
        "no_rek": sbb_data.get("no_rek", ""),
        "requester_username": (update.effective_user.username or "").lstrip("@"),
        "requester_chat_id": str(update.effective_user.id),
        "requester_full_name": update.effective_user.full_name or "",
        "sto": profile_summary.get("sto", ""),
        "service_area": profile_summary.get("service_area", ""),
        "job_id_real": profile_summary.get("job_id_real", ""),
        "status": "PENDING",
        "nominal_approved": "",
        "approved_by": "",
        "approved_at": "",
        "bukti_tf": "",
        "odo_sesudah": "",
        "odo_sesudah_evident": "",
        "odo_sesudah_analysis": "",
        "nota": "",
        "completed_at": "",
        "catatan_owner": "",
    }
    payload["plat_evident"] = sbb_data.get("plat_evident", "") or existing_entry.get("plat evident", "")
    payload["plat_evident_analysis"] = sbb_data.get("plat_evident_analysis", "") or existing_entry.get("plat evident analysis", "")
    repeat_request_relevance_text = build_ops_repeat_request_relevance_text(payload)

    await asyncio.to_thread(upsert_sbb_request_payload, payload)

    await log_bot_usage(
        update,
        "/ops",
        status="SUCCESS",
        detail=f"{request_id} | {payload['nama_teknisi']} | {payload['keperluan']} | {format_rupiah(payload['nominal'])}",
        bot=context.bot,
    )

    success_message = build_sbb_request_message(payload, request_id=request_id)
    await update.message.reply_text(
        success_message + "\n\n📌 Status awal: PENDING",
        parse_mode="HTML",
        reply_markup=ReplyKeyboardRemove(),
    )
    compact_request_message = build_ops_request_summary_message(
        payload,
        repeat_request_relevance_text=repeat_request_relevance_text,
        status_text="PENDING",
    )

    if broadcast_notifications:
        await send_ops_notifications_to_approvers(
            context.bot,
            "🧾 REQUEST OPS BARU",
            payload,
            message_text_override=compact_request_message,
            include_reply_markup=build_sbb_owner_inline_keyboard(request_id),
            include_request_evidents=True,
        )

    await send_ops_notifications_to_participants(
            context.bot,
            "🧾 REQUEST OPS BARU",
            payload,
            message_text_override=compact_request_message,
        )

    if not broadcast_notifications and is_owner_user(update):
        await send_ops_notification_to_owner(
            context.bot,
            "🧾 REQUEST OPS BARU",
            payload,
            message_text_override=compact_request_message,
            include_reply_markup=build_sbb_owner_inline_keyboard(request_id),
            include_request_evidents=True,
        )

    if broadcast_notifications:
        await send_ops_notifications_to_targets(
            context.bot,
            "🧾 REQUEST OPS BARU",
            payload,
            message_text_override=compact_request_message,
            include_odo_before_evident=True,
        )

    context.user_data.pop("sbb_data", None)
    context.user_data.pop("sbb_linked_options", None)
    return ConversationHandler.END


async def sbb_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None or update.effective_user is None:
        return STATE_SBB_CONFIRM

    choice = normalize_text(update.message.text).upper()
    if choice != "KIRIM OPS":
        await update.message.reply_text(
            "⚠️ Tekan `KIRIM OPS` untuk mengirim request, atau gunakan /batal kalau ingin membatalkan.",
            parse_mode="Markdown",
            reply_markup=make_dynamic_keyboard(["KIRIM OPS"], placeholder="Konfirmasi"),
        )
        return STATE_SBB_CONFIRM

    if is_owner_user(update):
        context.user_data.setdefault("sbb_data", {})["owner_broadcast_choice_pending"] = True
        await update.message.reply_text(
            "📣 Anda login sebagai owner.\nPilih apakah request OPS ini ingin dibroadcast ke approver/grup laporan atau tidak:",
            reply_markup=make_dynamic_keyboard(
                ["YA, BROADCAST", "TIDAK, PRIVATE SAJA"],
                placeholder="Pilih mode broadcast",
            ),
        )
        return STATE_SBB_OWNER_BROADCAST

    return await finalize_sbb_submission(update, context, broadcast_notifications=True)


async def sbb_owner_broadcast_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_OWNER_BROADCAST

    choice = normalize_text(update.message.text).upper()
    if choice not in {"YA, BROADCAST", "TIDAK, PRIVATE SAJA"}:
        await update.message.reply_text(
            "⚠️ Pilihan tidak valid. Gunakan tombol yang tersedia.",
            reply_markup=make_dynamic_keyboard(
                ["YA, BROADCAST", "TIDAK, PRIVATE SAJA"],
                placeholder="Pilih mode broadcast",
            ),
        )
        return STATE_SBB_OWNER_BROADCAST

    context.user_data.setdefault("sbb_data", {})["owner_broadcast_choice_pending"] = False
    if choice == "TIDAK, PRIVATE SAJA":
        await update.message.reply_text(
            "ℹ️ Mode PRIVATE SAJA dipilih.\n"
            "Request tetap dibuat, tidak dikirim ke grup/approver lain.\n"
            "Tombol approve/reject tetap akan dikirim ke owner saja.\n"
            "Jika ingin approver lain ikut menerima, pilih `YA, BROADCAST`.",
            parse_mode="Markdown",
        )
    return await finalize_sbb_submission(
        update,
        context,
        broadcast_notifications=(choice == "YA, BROADCAST"),
    )


async def approve_sbb_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not is_ops_approver_user(update):
        if update.message is not None:
            await update.message.reply_text("⛔ Menu ini khusus approver OPS berstatus HSA, OSA, atau KORLAP.")
        return ConversationHandler.END

    request_id = " ".join(context.args).strip().upper()
    if not request_id:
        if update.message is not None:
            await update.message.reply_text("Format: /approveops REQUEST_ID")
        return ConversationHandler.END

    return await begin_sbb_approval_flow(update, context, request_id)


async def begin_sbb_approval_flow(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    request_id: str,
) -> int:
    request_id = normalize_text(request_id).upper()
    entry = await asyncio.to_thread(get_sbb_request_entry, request_id)
    target_message = update.effective_message
    if target_message is None:
        return ConversationHandler.END

    active_approval = context.user_data.get("sbb_approval", {})
    active_request_id = normalize_text(str(active_approval.get("request_id", ""))).upper()
    if active_request_id and active_request_id != request_id:
        await target_message.reply_text(
            "⚠️ Masih ada proses approval OPS yang belum selesai.\n"
            f"🆔 Request aktif: {active_request_id}\n\n"
            "Selesaikan dulu dengan mengirim nominal dan bukti transfer, "
            "atau kirim /batal sebelum approve request lain."
        )
        return ConversationHandler.END

    if entry is None:
        await target_message.reply_text("❌ Request OPS tidak ditemukan.")
        return ConversationHandler.END
    if entry.get("status", "").upper() not in {"PENDING", ""}:
        await target_message.reply_text(
            f"⚠️ Request {request_id} tidak bisa di-approve karena status saat ini: {entry.get('status', '-')}"
        )
        return ConversationHandler.END

    context.user_data["sbb_approval"] = {
        "request_id": request_id,
        "requester_chat_id": entry.get("requester chat id", ""),
        "requester_username": entry.get("requester username", ""),
        "nama_teknisi": entry.get("nama teknisi", ""),
    }
    await log_bot_usage(update, "/approveops", detail=request_id, bot=context.bot)
    await target_message.reply_text(
        f"🧾 Approve request OPS {request_id}\n"
        f"👥 {format_display_value(entry.get('nama teknisi'), 'Nama belum terbaca')}\n"
        f"💰 Nominal diajukan: {format_rupiah(entry.get('nominal', '0'))}\n\n"
        "Masukkan nominal yang di-approve:",
        reply_markup=ReplyKeyboardRemove(),
    )
    return STATE_SBB_APPROVE_NOMINAL


async def approve_sbb_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query is None:
        return ConversationHandler.END

    await query.answer()
    if not is_ops_approver_user(update):
        await query.answer("Khusus approver OPS berstatus HSA, OSA, atau KORLAP.", show_alert=True)
        return ConversationHandler.END

    _, _, request_id = (query.data or "").split(":", 2)
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass
    return await begin_sbb_approval_flow(update, context, request_id)


async def approve_sbb_nominal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_APPROVE_NOMINAL

    approval_data = context.user_data.get("sbb_approval", {})
    request_id = normalize_text(str(approval_data.get("request_id", ""))).upper()
    if not request_id:
        await update.message.reply_text("❌ Session approval OPS tidak ditemukan. Ulangi /approveops REQUEST_ID.")
        return ConversationHandler.END

    entry = await asyncio.to_thread(get_sbb_request_entry, request_id)
    if entry is None:
        context.user_data.pop("sbb_approval", None)
        await update.message.reply_text("❌ Request OPS tidak ditemukan. Approval dibatalkan.")
        return ConversationHandler.END
    if normalize_text(str(entry.get("status", ""))).upper() not in {"PENDING", ""}:
        context.user_data.pop("sbb_approval", None)
        await update.message.reply_text(
            f"⚠️ Request {request_id} sudah tidak PENDING. Status saat ini: {entry.get('status', '-')}"
        )
        return ConversationHandler.END

    nominal = parse_positive_integer(update.message.text)
    if nominal is None:
        await update.message.reply_text("⚠️ Nominal approved tidak valid.")
        return STATE_SBB_APPROVE_NOMINAL

    context.user_data.setdefault("sbb_approval", {})["nominal_approved"] = nominal
    await update.message.reply_text(
        "📎 Kirim bukti transfer untuk request ini dalam bentuk foto atau file.",
        reply_markup=ReplyKeyboardRemove(),
    )
    return STATE_SBB_APPROVE_EVIDENT


async def approve_sbb_evident(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or (not update.message.photo and not update.message.document):
        await update.message.reply_text("⚠️ Kirim foto atau file bukti transfer.")
        return STATE_SBB_APPROVE_EVIDENT

    approval_data = context.user_data.get("sbb_approval", {})
    request_id = approval_data.get("request_id", "")
    if not request_id:
        await update.message.reply_text("❌ Session approval OPS tidak ditemukan. Ulangi /approveops REQUEST_ID.")
        return ConversationHandler.END
    request_id = normalize_text(str(request_id)).upper()

    entry = await asyncio.to_thread(get_sbb_request_entry, request_id)
    if entry is None:
        context.user_data.pop("sbb_approval", None)
        await update.message.reply_text("❌ Request OPS tidak ditemukan. Approval dibatalkan.")
        return ConversationHandler.END
    if normalize_text(str(entry.get("status", ""))).upper() not in {"PENDING", ""}:
        context.user_data.pop("sbb_approval", None)
        await update.message.reply_text(
            f"⚠️ Request {request_id} sudah tidak PENDING. Status saat ini: {entry.get('status', '-')}"
        )
        return ConversationHandler.END

    file_name, file_path = await save_sbb_file(update, request_id, "bukti_tf")
    now_text = datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S")
    approved_by = (
        f"{update.effective_user.full_name} (@{update.effective_user.username})"
        if update.effective_user and update.effective_user.username
        else (update.effective_user.full_name if update.effective_user else "")
    )
    await asyncio.to_thread(
        update_sbb_row_fields,
        request_id,
        {
            "status": "APPROVED",
            "nominal approved": str(approval_data.get("nominal_approved", "")),
            "approved by": approved_by,
            "approved at": now_text,
            "bukti tf": file_path,
            "catatan owner": f"Bukti TF: {file_name}",
        },
    )
    updated_entry = await asyncio.to_thread(get_sbb_request_entry, request_id) or {}
    updated_entry = normalize_ops_entry(updated_entry)
    updated_entry.setdefault("request id", request_id)
    updated_entry["status"] = "APPROVED"
    updated_entry["nominal approved"] = str(approval_data.get("nominal_approved", ""))
    updated_entry["approved by"] = approved_by
    approval_message = build_ops_approval_summary_message(updated_entry, approved_by=approved_by)

    await log_bot_usage(
        update,
        "/approveops",
        status="SUCCESS",
        detail=f"{request_id} | approved {format_rupiah(approval_data.get('nominal_approved', '0'))}",
        bot=context.bot,
    )

    await send_ops_notifications_to_participants(
        context.bot,
        "✅ REQUEST OPS DI-APPROVE",
        updated_entry,
        message_text_override=approval_message,
        include_reply_markup=build_sbb_requester_inline_keyboard(request_id),
    )

    await send_ops_notifications_to_targets(
        context.bot,
        "✅ REQUEST OPS DI-APPROVE",
        updated_entry,
        message_text_override=approval_message,
        include_plat_evident=False,
        include_odo_before_evident=False,
        include_bukti_tf_for_full_targets=False,
    )

    await update.message.reply_text(
        f"✅ Request {request_id} berhasil di-approve.\n"
        f"💰 Nominal approved: {format_rupiah(approval_data.get('nominal_approved', '0'))}\n"
        f"📎 Bukti TF: {file_name}"
    )
    context.user_data.pop("sbb_approval", None)
    return ConversationHandler.END


async def reject_sbb_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    if not is_ops_approver_user(update):
        await update.message.reply_text("⛔ Menu ini khusus approver OPS berstatus HSA, OSA, atau KORLAP.")
        return

    raw_args = " ".join(context.args).strip()
    if not raw_args:
        await update.message.reply_text("Format: /rejectops REQUEST_ID alasan")
        return

    parts = raw_args.split(maxsplit=1)
    request_id = parts[0].strip().upper()
    reason = parts[1].strip() if len(parts) > 1 else "Belum disetujui owner."
    entry = await asyncio.to_thread(get_sbb_request_entry, request_id)
    if entry is None:
        await update.message.reply_text("❌ Request OPS tidak ditemukan.")
        return
    if normalize_text(str(entry.get("status", ""))).upper() not in {"PENDING", ""}:
        await update.message.reply_text(
            f"⚠️ Request {request_id} tidak bisa ditolak karena status saat ini: {entry.get('status', '-')}"
        )
        return

    await asyncio.to_thread(
        update_sbb_row_fields,
        request_id,
        {
            "status": "REJECTED",
            "catatan owner": reason,
            "approved by": (
                f"{update.effective_user.full_name} (@{update.effective_user.username})"
                if update.effective_user and update.effective_user.username
                else (update.effective_user.full_name if update.effective_user else "")
            ),
            "approved at": datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
        },
    )
    updated_entry = await asyncio.to_thread(get_sbb_request_entry, request_id) or entry
    await log_bot_usage(update, "/rejectops", status="SUCCESS", detail=f"{request_id} | {reason[:120]}", bot=context.bot)

    await send_ops_notifications_to_participants(
        context.bot,
        "❌ REQUEST OPS DITOLAK",
        updated_entry,
        extra_lines=[
            f"📋 Alasan: {escape(reason)}",
            "📢 Status: REJECTED",
        ],
    )

    await send_ops_notifications_to_targets(
        context.bot,
        "❌ REQUEST OPS DITOLAK",
        updated_entry,
        extra_lines=[
            f"📋 Alasan: {escape(reason)}",
            "📢 Status: REJECTED",
        ],
        include_odo_before_evident=True,
    )

    await update.message.reply_text(f"✅ Request {request_id} ditolak.\nAlasan: {reason}")


async def reject_sbb_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None:
        return

    await query.answer()
    if not is_ops_approver_user(update):
        await query.answer("Khusus approver OPS berstatus HSA, OSA, atau KORLAP.", show_alert=True)
        return

    _, _, request_id = (query.data or "").split(":", 2)
    entry = await asyncio.to_thread(get_sbb_request_entry, request_id)
    if entry is None:
        await query.message.reply_text("❌ Request OPS tidak ditemukan.")
        return
    if normalize_text(str(entry.get("status", ""))).upper() not in {"PENDING", ""}:
        await query.message.reply_text(
            f"⚠️ Request OPS {request_id} tidak bisa ditolak karena status saat ini: {entry.get('status', '-')}"
        )
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    reason = "Ditolak owner via tombol Telegram."
    await asyncio.to_thread(
        update_sbb_row_fields,
        request_id,
        {
            "status": "REJECTED",
            "catatan owner": reason,
            "approved by": (
                f"{update.effective_user.full_name} (@{update.effective_user.username})"
                if update.effective_user and update.effective_user.username
                else (update.effective_user.full_name if update.effective_user else "")
            ),
            "approved at": datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
        },
    )
    updated_entry = await asyncio.to_thread(get_sbb_request_entry, request_id) or entry
    await log_bot_usage(update, "/rejectops", status="SUCCESS", detail=f"{request_id} | {reason}", bot=context.bot)
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass

    await send_ops_notifications_to_participants(
        context.bot,
        "❌ REQUEST OPS DITOLAK",
        updated_entry,
        extra_lines=[
            f"📋 Alasan: {escape(reason)}",
            "📢 Status: REJECTED",
        ],
    )

    await send_ops_notifications_to_targets(
        context.bot,
        "❌ REQUEST OPS DITOLAK",
        updated_entry,
        extra_lines=[
            f"📋 Alasan: {escape(reason)}",
            "📢 Status: REJECTED",
        ],
        include_odo_before_evident=True,
    )

    await query.message.reply_text(f"✅ Request OPS {request_id} ditolak via tombol.")


async def sbb_complete_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.effective_user is None:
        return ConversationHandler.END

    await log_bot_usage(update, "/opsselesai", bot=context.bot)
    request_id_arg = " ".join(context.args).strip().upper()
    pending_entries = await asyncio.to_thread(get_sbb_pending_completion_entries, str(update.effective_user.id))
    if not pending_entries:
        await update.message.reply_text(
            "✅ Tidak ada request OPS berstatus APPROVED yang menunggu penutupan dari akun ini."
        )
        return ConversationHandler.END

    completion_entries = {
        normalize_text(str(entry.get("request id", ""))).upper(): normalize_ops_entry(entry)
        for entry in pending_entries
        if normalize_text(str(entry.get("request id", "")))
    }
    context.user_data["sbb_completion_entries"] = completion_entries

    if request_id_arg:
        matched_entry = next(
            (entry for entry in pending_entries if normalize_text(entry.get("request id", "")).upper() == request_id_arg),
            None,
        )
        if matched_entry is None:
            await update.message.reply_text("❌ Request ID tidak ditemukan atau belum berstatus APPROVED.")
            return ConversationHandler.END
        context.user_data["sbb_completion"] = {
            "request_id": request_id_arg,
            "entry": normalize_ops_entry(matched_entry),
        }
        await update.message.reply_text(
            f"🧾 Penutupan request OPS {request_id_arg}\n"
            "Masukkan ODO sesudah:",
            reply_markup=ReplyKeyboardRemove(),
        )
        return STATE_SBB_COMPLETE_ODO

    request_ids = [
        normalize_text(str(entry.get("request id", ""))).upper()
        for entry in pending_entries
        if normalize_text(str(entry.get("request id", "")))
    ]
    context.user_data["sbb_completion_options"] = request_ids
    await update.message.reply_text(
        build_sbb_pending_completion_message(pending_entries)
        + "\n\nKlik REQUEST ID yang ingin ditutup:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(request_id, callback_data=f"sbb:complete:{request_id}")]
                for request_id in request_ids
            ]
        ),
    )
    return STATE_SBB_COMPLETE_PICK


async def begin_sbb_completion_flow(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    request_id: str,
) -> int:
    target_message = update.effective_message
    if target_message is None:
        return ConversationHandler.END

    request_id = normalize_text(request_id).upper()
    cached_entries = context.user_data.get("sbb_completion_entries", {})
    cached_entry = cached_entries.get(request_id) if isinstance(cached_entries, dict) else None
    entry = await asyncio.to_thread(get_sbb_request_entry_resilient, request_id)
    if entry is None and isinstance(cached_entry, dict):
        entry = normalize_ops_entry(cached_entry)
    if entry is None:
        await target_message.reply_text("❌ Request OPS tidak ditemukan.")
        return ConversationHandler.END
    if entry.get("status", "").upper() != "APPROVED":
        await target_message.reply_text(
            f"⚠️ Request {request_id} belum siap ditutup karena status saat ini: {entry.get('status', '-')}"
        )
        return ConversationHandler.END

    context.user_data["sbb_completion"] = {
        "request_id": request_id,
        "entry": normalize_ops_entry(entry),
    }
    await target_message.reply_text(
        f"🧾 Penutupan request OPS {request_id}\nMasukkan ODO sesudah:",
        reply_markup=ReplyKeyboardRemove(),
    )
    return STATE_SBB_COMPLETE_ODO


async def get_sbb_completion_entry(
    context: ContextTypes.DEFAULT_TYPE,
    request_id: str,
) -> dict[str, Any] | None:
    """Read the latest OPS row, with the row shown to the user as a safe fallback."""
    normalized_request_id = normalize_text(request_id).upper()
    entry = await asyncio.to_thread(get_sbb_request_entry_resilient, normalized_request_id)
    if entry is not None:
        normalized_entry = normalize_ops_entry(entry)
        context.user_data.setdefault("sbb_completion", {})["entry"] = normalized_entry
        return normalized_entry

    completion_data = context.user_data.get("sbb_completion", {})
    cached_entry = completion_data.get("entry") if isinstance(completion_data, dict) else None
    if isinstance(cached_entry, dict):
        cached_request_id = normalize_text(str(cached_entry.get("request id", ""))).upper()
        if cached_request_id == normalized_request_id:
            logger.warning("Detail OPS %s memakai cache session karena lookup database gagal", normalized_request_id)
            return normalize_ops_entry(cached_entry)
    return None


async def sbb_complete_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query is None:
        return ConversationHandler.END

    await query.answer()
    _, _, request_id = (query.data or "").split(":", 2)
    entry = await get_sbb_completion_entry(context, request_id)
    if entry is None:
        await query.message.reply_text("❌ Request OPS tidak ditemukan.")
        return ConversationHandler.END

    current_chat_id = str(update.effective_user.id) if update.effective_user else ""
    allowed_chat_ids = get_ops_allowed_chat_ids(entry)
    if allowed_chat_ids and current_chat_id not in allowed_chat_ids:
        await query.answer("Hanya pengaju dan anggota OPS yang bisa melanjutkan request ini.", show_alert=True)
        return ConversationHandler.END

    await log_bot_usage(update, "/opsselesai", detail=f"callback {request_id}", bot=context.bot)
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass
    return await begin_sbb_completion_flow(update, context, request_id)


async def sbb_complete_pick(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_COMPLETE_PICK

    selected_request_id = normalize_text(update.message.text).upper()
    options = [normalize_text(value).upper() for value in context.user_data.get("sbb_completion_options", [])]
    if selected_request_id not in options:
        await update.message.reply_text("⚠️ Request ID tidak valid. Pilih dari tombol yang tersedia.")
        return STATE_SBB_COMPLETE_PICK

    return await begin_sbb_completion_flow(update, context, selected_request_id)


async def sbb_complete_odo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_COMPLETE_ODO

    odo_after = parse_positive_integer(update.message.text)
    if odo_after is None:
        await update.message.reply_text("⚠️ ODO sesudah tidak valid.")
        return STATE_SBB_COMPLETE_ODO

    completion_data = context.user_data.get("sbb_completion", {})
    request_id = completion_data.get("request_id", "")
    entry = await get_sbb_completion_entry(context, request_id)
    if entry is None:
        await update.message.reply_text("❌ Request OPS tidak ditemukan.")
        return ConversationHandler.END

    odo_before = parse_positive_integer(entry.get("odo sebelum", "0")) or 0
    if odo_after < odo_before:
        await update.message.reply_text(
            f"⚠️ ODO sesudah tidak boleh lebih kecil dari ODO sebelum ({odo_before})."
        )
        return STATE_SBB_COMPLETE_ODO

    context.user_data.setdefault("sbb_completion", {})["odo_sesudah"] = odo_after
    await send_ops_capture_prompt(
        update.message,
        request_id,
        "odo_sesudah",
        file_prompt="📎 Kirim evident ODO sesudah dalam bentuk FILE, bukan foto biasa.",
        web_prompt="📷 Kalau mau ambil foto ODO sesudah real-time dengan kamera dan lokasi aktif, buka Web Capture OPS ini:",
    )
    return STATE_SBB_COMPLETE_ODO_EVIDENT


async def sbb_complete_odo_evident(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or (not update.message.photo and not update.message.document):
        await update.message.reply_text("⚠️ Kirim evident ODO sesudah sebagai FILE.")
        return STATE_SBB_COMPLETE_ODO_EVIDENT
    if update.message.photo and not update.message.document:
        await update.message.reply_text(
            "❌ Evident ODO sesudah harus dikirim sebagai FILE, bukan foto biasa, agar validasi anti-fraud lebih akurat."
        )
        return STATE_SBB_COMPLETE_ODO_EVIDENT

    completion_data = context.user_data.get("sbb_completion", {})
    request_id = completion_data.get("request_id", "")
    if not request_id:
        await update.message.reply_text("❌ Session penutupan OPS tidak ditemukan. Gunakan /opsselesai lagi.")
        return ConversationHandler.END

    entry = await get_sbb_completion_entry(context, request_id)
    if entry is None:
        await update.message.reply_text("❌ Request OPS tidak ditemukan.")
        return ConversationHandler.END

    file_name, file_path = await save_sbb_file(update, request_id, "odo_sesudah")
    odo_after_analysis = analyze_ops_evidence(
        file_path=file_path,
        image_kind="ODO_SESUDAH",
        request_date_text=datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y"),
        is_document=bool(update.message.document),
        typed_odo=parse_positive_integer(str(completion_data.get("odo_sesudah", ""))),
        vehicle_type=str(entry.get("jenis", "")),
        detail_nominal=str(entry.get("detail nominal", "")),
        odo_before_reference=parse_positive_integer(str(entry.get("odo sebelum", ""))),
    )
    completion_data["odo_sesudah_evident"] = file_path
    completion_data["odo_sesudah_evident_name"] = file_name
    completion_data["odo_sesudah_analysis"] = odo_after_analysis

    await update.message.reply_text(
        f"🧠 Analisa ODO sesudah: {odo_after_analysis}",
    )
    await send_ops_capture_prompt(
        update.message,
        request_id,
        "nota",
        file_prompt="📎 Kirim nota / bukti pembelian operasional dalam bentuk foto atau file.",
        web_prompt="📷 Kalau mau ambil foto nota langsung dari kamera dan lokasi aktif, buka Web Capture OPS ini:",
    )
    return STATE_SBB_COMPLETE_NOTA


async def finalize_sbb_completion_submission(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    request_id: str,
    completion_data: dict[str, Any],
    nota_file_name: str,
    nota_file_path: str,
) -> int:
    completed_at = datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S")
    await asyncio.to_thread(
        update_sbb_row_fields,
        request_id,
        {
            "status": "COMPLETED",
            "odo sesudah": str(completion_data.get("odo_sesudah", "")),
            "odo sesudah evident": completion_data.get("odo_sesudah_evident", ""),
            "odo sesudah analysis": completion_data.get("odo_sesudah_analysis", ""),
            "nota": nota_file_path,
            "completed at": completed_at,
        },
    )
    updated_entry = await asyncio.to_thread(get_sbb_request_entry, request_id) or {}
    comparison_text = build_ops_odo_comparison_text(updated_entry)
    completed_by = (
        f"{update.effective_user.full_name} (@{update.effective_user.username})"
        if update.effective_user and update.effective_user.username
        else (update.effective_user.full_name if update.effective_user else "")
    )

    await log_bot_usage(
        update,
        "/opsselesai",
        status="SUCCESS",
        detail=f"{request_id} | ODO sesudah {completion_data.get('odo_sesudah', '')} | nota {nota_file_name}",
        bot=context.bot,
    )

    await update.message.reply_text(
        f"✅ Request {request_id} berhasil ditutup.\n"
        f"📟 ODO sesudah: {completion_data.get('odo_sesudah', '')}\n"
        f"📎 Nota: {nota_file_name}",
        reply_markup=ReplyKeyboardRemove(),
    )

    await send_ops_notifications_to_approvers(
        context.bot,
        "✅ PENUTUPAN OPS MASUK",
        updated_entry,
        extra_lines=[
            f"👤 Nama pengaju: {escape(format_display_value(updated_entry.get('requester full name'), 'Tidak diketahui'))}",
            f"👥 Nama teknisi: {escape(format_display_value(updated_entry.get('nama teknisi'), 'Tidak diketahui'))}",
            f"✅ Nama approval: {escape(format_display_value(updated_entry.get('approved by'), 'Belum tercatat'))}",
            f"🧑‍🔧 Ditutup oleh: {escape(format_display_value(completed_by, 'Belum tercatat'))}",
            f"🚘 Plat: {escape(format_display_value(updated_entry.get('plat'), 'Belum tercatat'))}",
            f"📟 ODO sesudah: {escape(str(completion_data.get('odo_sesudah', '')))}",
            f"📎 Nota: {escape(nota_file_name)}",
            f"{report_section('PEMBANDING ODO', comparison_text)}",
            "📢 Status: COMPLETED",
        ],
    )

    await send_ops_notifications_to_participants(
        context.bot,
        "✅ PENUTUPAN OPS MASUK",
        updated_entry,
        extra_lines=[
            f"🧑‍🔧 Ditutup oleh: {escape(format_display_value(completed_by, 'Belum tercatat'))}",
            f"✅ Nama approval: {escape(format_display_value(updated_entry.get('approved by'), 'Belum tercatat'))}",
            f"🚘 Plat: {escape(format_display_value(updated_entry.get('plat'), 'Belum tercatat'))}",
            f"📟 ODO sesudah: {escape(str(completion_data.get('odo_sesudah', '')))}",
            f"📎 Nota: {escape(nota_file_name)}",
            f"{report_section('PEMBANDING ODO', comparison_text)}",
            "📢 Status: COMPLETED",
        ],
    )

    await send_ops_notifications_to_targets(
        context.bot,
        "✅ PENUTUPAN OPS MASUK",
        updated_entry,
        extra_lines=[
            f"🧑‍🔧 Ditutup oleh: {escape(format_display_value(completed_by, 'Belum tercatat'))}",
            f"✅ Nama approval: {escape(format_display_value(updated_entry.get('approved by'), 'Belum tercatat'))}",
            f"🚘 Plat: {escape(format_display_value(updated_entry.get('plat'), 'Belum tercatat'))}",
            f"📟 ODO sesudah: {escape(str(completion_data.get('odo_sesudah', '')))}",
            f"{report_section('PEMBANDING ODO', comparison_text)}",
            "📢 Status: COMPLETED",
        ],
        include_odo_before_evident=True,
    )

    context.user_data.pop("sbb_completion", None)
    context.user_data.pop("sbb_completion_options", None)
    context.user_data.pop("sbb_completion_entries", None)
    return ConversationHandler.END


async def sbb_complete_odo_evident_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_COMPLETE_ODO_EVIDENT
    if not is_sbb_web_upload_continue_choice(update.message.text):
        await update.message.reply_text(
            "⚠️ Kirim evident ODO sesudah sebagai FILE di Telegram, atau tekan tombol setelah upload dari Web Capture OPS selesai.",
            reply_markup=make_dynamic_keyboard(
                [SBB_WEB_UPLOAD_CONTINUE_OPTION],
                placeholder="Konfirmasi upload web",
            ),
        )
        return STATE_SBB_COMPLETE_ODO_EVIDENT

    completion_data = context.user_data.get("sbb_completion", {})
    request_id = normalize_text(str(completion_data.get("request_id", ""))).upper()
    if not request_id:
        await update.message.reply_text("❌ Session penutupan OPS tidak ditemukan. Gunakan /opsselesai lagi.")
        return ConversationHandler.END

    entry = await asyncio.to_thread(get_sbb_request_entry, request_id) or {}
    file_path = normalize_text(str(entry.get("odo sesudah evident", "")))
    analysis_text = normalize_text(str(entry.get("odo sesudah analysis", "")))
    odo_after = parse_positive_integer(str(entry.get("odo sesudah", "")))
    if not file_path or odo_after is None:
        await send_ops_capture_prompt(
            update.message,
            request_id,
            "odo_sesudah",
            file_prompt="⚠️ Evident ODO sesudah dari Web Capture belum terdeteksi lengkap. Silakan upload dulu atau kirim sebagai FILE di Telegram.",
            web_prompt="📷 Buka kembali Web Capture OPS untuk ambil foto ODO sesudah:",
        )
        return STATE_SBB_COMPLETE_ODO_EVIDENT

    completion_data["odo_sesudah"] = odo_after
    completion_data["odo_sesudah_evident"] = file_path
    completion_data["odo_sesudah_evident_name"] = get_attachment_display_name(file_path)
    completion_data["odo_sesudah_analysis"] = analysis_text
    await update.message.reply_text(
        "✅ Evident ODO sesudah dari Web Capture OPS sudah terbaca."
    )
    await update.message.reply_text(
        f"🧠 Analisa ODO sesudah: {analysis_text}"
    )
    await send_ops_capture_prompt(
        update.message,
        request_id,
        "nota",
        file_prompt="📎 Kirim nota / bukti pembelian operasional dalam bentuk foto atau file.",
        web_prompt="📷 Kalau mau ambil foto nota langsung dari kamera dan lokasi aktif, buka Web Capture OPS ini:",
    )
    return STATE_SBB_COMPLETE_NOTA


async def sbb_complete_nota(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or (not update.message.photo and not update.message.document):
        await update.message.reply_text("⚠️ Kirim foto atau file nota.")
        return STATE_SBB_COMPLETE_NOTA

    completion_data = context.user_data.get("sbb_completion", {})
    request_id = completion_data.get("request_id", "")
    if not request_id:
        await update.message.reply_text("❌ Session penutupan OPS tidak ditemukan. Gunakan /opsselesai lagi.")
        return ConversationHandler.END

    file_name, file_path = await save_sbb_file(update, request_id, "nota")
    return await finalize_sbb_completion_submission(
        update,
        context,
        request_id=request_id,
        completion_data=completion_data,
        nota_file_name=file_name,
        nota_file_path=file_path,
    )


async def sbb_complete_nota_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_COMPLETE_NOTA
    if not is_sbb_web_upload_continue_choice(update.message.text):
        await update.message.reply_text(
            "⚠️ Kirim nota sebagai foto/file di Telegram, atau tekan tombol setelah upload dari Web Capture OPS selesai.",
            reply_markup=make_dynamic_keyboard(
                [SBB_WEB_UPLOAD_CONTINUE_OPTION],
                placeholder="Konfirmasi upload web",
            ),
        )
        return STATE_SBB_COMPLETE_NOTA

    completion_data = context.user_data.get("sbb_completion", {})
    request_id = normalize_text(str(completion_data.get("request_id", ""))).upper()
    if not request_id:
        await update.message.reply_text("❌ Session penutupan OPS tidak ditemukan. Gunakan /opsselesai lagi.")
        return ConversationHandler.END

    entry = await asyncio.to_thread(get_sbb_request_entry, request_id) or {}
    nota_file_path = normalize_text(str(entry.get("nota", "")))
    odo_after = parse_positive_integer(str(entry.get("odo sesudah", "")))
    odo_after_evident = normalize_text(str(entry.get("odo sesudah evident", "")))
    if not nota_file_path or odo_after is None or not odo_after_evident:
        await send_ops_capture_prompt(
            update.message,
            request_id,
            "nota",
            file_prompt="⚠️ Nota dari Web Capture belum terdeteksi lengkap. Silakan upload dulu atau kirim sebagai foto/file di Telegram.",
            web_prompt="📷 Buka kembali Web Capture OPS untuk ambil foto nota:",
        )
        return STATE_SBB_COMPLETE_NOTA

    completion_data["odo_sesudah"] = odo_after
    completion_data["odo_sesudah_evident"] = odo_after_evident
    completion_data["odo_sesudah_evident_name"] = get_attachment_display_name(odo_after_evident)
    completion_data["odo_sesudah_analysis"] = normalize_text(str(entry.get("odo sesudah analysis", "")))
    return await finalize_sbb_completion_submission(
        update,
        context,
        request_id=request_id,
        completion_data=completion_data,
        nota_file_name=get_attachment_display_name(nota_file_path),
        nota_file_path=nota_file_path,
    )


async def sbb_saya_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None or update.effective_user is None:
        return

    try:
        await log_bot_usage(update, "/opssaya", bot=context.bot)
        sbb_saya_text = await asyncio.to_thread(build_sbb_saya_message, str(update.effective_user.id))
        await update.message.reply_text(sbb_saya_text, parse_mode="HTML")
    except Exception as exc:
        logger.exception("Gagal mengambil riwayat OPS pribadi", exc_info=exc)
        await update.message.reply_text("❌ Gagal mengambil riwayat request OPS.")


async def rekap_sbb_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    try:
        await log_bot_usage(update, "/rekapops", bot=context.bot)
        sbb_recap_text = await asyncio.to_thread(build_sbb_recap_message)
        await update.message.reply_text(sbb_recap_text, parse_mode="HTML")
    except Exception as exc:
        logger.exception("Gagal mengambil rekap OPS", exc_info=exc)
        await update.message.reply_text("❌ Gagal mengambil rekap OPS.")


async def broadcast_job(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None or update.effective_user is None:
        return

    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    raw_args = " ".join(context.args).strip()
    if not raw_args:
        await update.message.reply_text(
            "Format: /broadcastjob B2C isi pesan"
        )
        return

    parts = raw_args.split(maxsplit=1)
    if len(parts) < 2:
        await update.message.reply_text(
            "Format: /broadcastjob B2C isi pesan"
        )
        return

    requested_group = parts[0].upper().strip()
    message_body = parts[1].strip()
    normalized_group = requested_group
    if normalized_group not in REPORT_GROUP_ORDER:
        await update.message.reply_text(
            "Grup tidak valid. Gunakan: PROVISIONING, B2C, B2B, MYREP, MAINTENANCE, WILSUS."
        )
        return

    try:
        await log_bot_usage(
            update,
            "/broadcastjob",
            detail=f"{normalized_group} | {message_body[:200]}",
            bot=context.bot,
        )
        contacts = get_group_member_contacts(normalized_group)
        if not contacts:
            await update.message.reply_text(
                f"❌ Tidak ada kontak Telegram aktif untuk grup {normalized_group}."
            )
            return

        sent_count = 0
        failed_count = 0
        for item in contacts:
            username_suffix = f" (@{item['username']})" if item.get("username") else ""
            outgoing = (
                f"{report_title(f'📣 BROADCAST {normalized_group}')}\n\n"
                f"👤 {escape(item['nama'])}{escape(username_suffix)}\n"
                f"{REPORT_SEPARATOR}\n"
                f"{escape(message_body)}"
            )
            try:
                await context.bot.send_message(
                    chat_id=item["chat_id"],
                    text=outgoing,
                    parse_mode="HTML",
                )
                sent_count += 1
            except Exception:
                failed_count += 1

        await update.message.reply_text(
            f"✅ Broadcast {normalized_group} selesai.\nBerhasil: {sent_count}\nGagal: {failed_count}"
        )
    except Exception as exc:
        logger.exception("Gagal broadcast per grup", exc_info=exc)
        await update.message.reply_text(
            "❌ Broadcast gagal dijalankan."
        )


async def ai_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    try:
        question = " ".join(context.args).strip()
        conversation_key = build_ai_conversation_key(
            update.effective_chat.id if update.effective_chat else None,
            update.effective_user.id if update.effective_user else None,
            update.effective_message.message_thread_id if update.effective_message else None,
        )
        await log_bot_usage(
            update,
            "/ai",
            detail=question[:250] if question else "help",
            bot=context.bot,
        )
        await update.message.reply_text(
            build_ai_response(question, conversation_key=conversation_key),
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.exception("Gagal menjalankan AI bot", exc_info=exc)
        await update.message.reply_text(
            "❌ Fitur AI belum bisa menjawab sekarang. Silakan coba lagi."
        )


async def ai_reset_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    conversation_key = build_ai_conversation_key(
        update.effective_chat.id if update.effective_chat else None,
        update.effective_user.id if update.effective_user else None,
        update.effective_message.message_thread_id if update.effective_message else None,
    )
    clear_ai_conversation(conversation_key)
    await log_bot_usage(update, "/aireset", bot=context.bot)
    await update.message.reply_text(
        (
            f"{report_title('♻️ SESI AI DIRESET')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "Percakapan AI live untuk chat ini sudah dibersihkan. "
            "Sekarang kamu bisa mulai obrolan baru dengan /ai."
        ),
        parse_mode="HTML",
    )


async def ai_diag_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    await log_bot_usage(update, "/aidiag", bot=context.bot)
    await update.message.reply_text(
        build_ai_diagnostic_message(),
        parse_mode="HTML",
    )


async def idgroup(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is not None:
        await log_bot_usage(update, "/idgroup", bot=context.bot)
        await update.message.reply_text(
            f"🆔 Chat ID grup ini: {update.effective_chat.id}"
        )


async def belum_absen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    try:
        await log_bot_usage(update, "/belumabsen", bot=context.bot)
        message = await asyncio.to_thread(build_pretty_belum_absen_message)
        await update.message.reply_text(
            message,
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.exception("Gagal mengambil daftar belum absen", exc_info=exc)
        await update.message.reply_text(
            "❌ Gagal mengambil daftar belum absen. Silakan coba lagi."
        )


async def rekap_absen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    try:
        await log_bot_usage(update, "/rekapabsen", bot=context.bot)
        message = await asyncio.to_thread(build_pretty_rekap_absen_message)
        await update.message.reply_text(
            message,
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.exception("Gagal mengambil rekap absen", exc_info=exc)
        await update.message.reply_text(
            "❌ Gagal mengambil rekap absen. Silakan coba lagi."
        )


async def rekap_telat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    try:
        await log_bot_usage(update, "/rekaptelat", bot=context.bot)
        headers = list(FORM_ABSEN_DEFAULT_HEADERS)
        if not db_read_available() and GSHEET_READ_FALLBACK_ENABLED and FORM_ABSEN_LIVE_READ_ENABLED:
            try:
                headers = await async_sheet_call("row_values", 1)
            except Exception as header_exc:
                logger.warning("Gagal membaca header FORM untuk /rekaptelat; pakai PostgreSQL ArenHost/default", exc_info=header_exc)
        message = await asyncio.to_thread(build_pretty_rekap_telat_message, headers)
        await update.message.reply_text(
            message,
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.exception("Gagal mengambil rekap telat", exc_info=exc)
        await update.message.reply_text(
            "❌ Gagal mengambil rekap telat. Silakan coba lagi."
        )


async def sync_rekap_manual(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    try:
        await log_bot_usage(update, "/syncrekap", bot=context.bot)
        await asyncio.to_thread(sync_absent_to_rekap)
        await update.message.reply_text(
            "✅ Snapshot REKAP PostgreSQL ArenHost berhasil diperbarui. Export Google Sheets berjalan hanya jika backup Sheet diaktifkan."
        )
    except Exception as exc:
        logger.exception("Gagal sinkron REKAP manual", exc_info=exc)
        await update.message.reply_text(
            "❌ Sinkronisasi REKAP gagal. Silakan coba lagi."
        )


async def send_group_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not GROUP_CHAT_ID:
        return

    try:
        try:
            message = await asyncio.to_thread(build_pretty_reminder_message)
            status = "SENT"
            detail = "Reminder grup otomatis berhasil dikirim"
        except Exception as build_exc:
            logger.exception("Gagal membentuk reminder lengkap, kirim fallback reminder", exc_info=build_exc)
            target = get_target_absen_date()
            message = (
                f"{report_title('🔔 PENGINGAT ABSEN LENSA')}\n"
                f"📅 Tanggal absen: {target.strftime('%d/%m/%Y')}\n"
                f"⏳ {format_remaining_time(target)}\n\n"
                f"{REPORT_SEPARATOR}\n"
                "Google Sheets sedang lambat, jadi ringkasan lengkap belum bisa dibaca.\n"
                "Silakan tetap lakukan absen dengan /isi."
            )
            status = "SENT_FALLBACK"
            detail = f"Reminder fallback karena sheet lambat: {build_exc}"
        await context.bot.send_message(
            chat_id=GROUP_CHAT_ID,
            text=message,
            parse_mode="HTML",
        )
        await asyncio.to_thread(persist_rekap_snapshot_to_db, None, "auto_group_reminder")
        await log_bot_usage(
            None,
            "AUTO_REMINDER",
            status=status,
            detail=detail[:250],
            extra_payload={"chat_id": GROUP_CHAT_ID, "chat_type": "group"},
            bot=context.bot,
        )
    except Exception as exc:
        logger.exception("Gagal mengirim reminder grup", exc_info=exc)
        await log_bot_usage(
            None,
            "AUTO_REMINDER",
            status="ERROR",
            detail=str(exc),
            extra_payload={"chat_id": GROUP_CHAT_ID, "chat_type": "group"},
            bot=context.bot,
        )


async def send_personal_reminder_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        await send_personal_belum_absen_reminders(context.bot)
    except Exception as exc:
        logger.exception("Gagal mengirim reminder personal", exc_info=exc)
        await log_bot_usage(
            None,
            "AUTO_PERSONAL_REMINDER",
            status="ERROR",
            detail=str(exc),
            bot=context.bot,
        )


async def send_owner_approval_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    owner_chat_id = get_primary_owner_chat_id()
    if not owner_chat_id:
        return

    try:
        message = await asyncio.to_thread(build_owner_pending_approval_reminder_message)
        if not message:
            return
        await context.bot.send_message(
            chat_id=owner_chat_id,
            text=message,
            parse_mode="HTML",
        )
        await log_bot_usage(
            None,
            "OWNER_APPROVAL_REMINDER",
            status="SENT",
            detail="Reminder approval owner berhasil dikirim",
            extra_payload={"chat_id": owner_chat_id, "chat_type": "private"},
            bot=context.bot,
        )
    except Exception as exc:
        logger.exception("Gagal mengirim reminder approval owner", exc_info=exc)
        await log_bot_usage(
            None,
            "OWNER_APPROVAL_REMINDER",
            status="ERROR",
            detail=str(exc),
            extra_payload={"chat_id": owner_chat_id, "chat_type": "private"},
            bot=context.bot,
        )


def build_session_watchdog_caption(service_name: str, status: str, message: str, current_url: str = "") -> str:
    status_label = "AKTIF" if status == "success" else "HABIS / PERLU LOGIN ULANG"
    text = (
        f"🛰️ SESSION {service_name}\n\n"
        f"Status: {status_label}\n"
        f"Detail: {message or '-'}"
    )
    if current_url:
        text += f"\nURL: {current_url}"
    if status != "success":
        command_hint = {
            "TACTICAL": "/tacticallogin",
            "BIMA/WFM": "/bimalogin",
            "KPRO/KRO": "/kprologin",
        }.get(service_name, "")
        if command_hint:
            text += f"\n\nJalankan {command_hint} dari chat private owner agar auto update tetap berjalan."
    return text[:3500]


async def check_tactical_session_state() -> dict[str, str]:
    client = TacticalSummaryClient(
        login_url=TACTICAL_LOGIN_URL,
        otp_url=TACTICAL_OTP_URL,
        summary_url=TACTICAL_SUMMARY_URL,
        storage_state_path=TACTICAL_STORAGE_STATE_PATH,
        screenshot_dir=TACTICAL_SCREENSHOT_DIR,
        browser_name=TACTICAL_BROWSER,
        headless=True,
        timeout_ms=min(TACTICAL_PAGE_TIMEOUT_SECONDS, 60) * 1000,
    )
    result = await client.check_session_ready()
    return {
        "key": "tactical",
        "name": "TACTICAL",
        "status": result.status,
        "message": result.message,
        "current_url": result.current_url,
    }


async def check_bima_session_state() -> dict[str, str]:
    if BIMA_LOGIN_SESSIONS:
        active_count = sum(1 for session in BIMA_LOGIN_SESSIONS.values() if session.page is not None)
        if active_count:
            return {
                "key": "bima",
                "name": "BIMA/WFM",
                "status": "success",
                "message": f"Session browser aktif di memory bot ({active_count} session).",
                "current_url": WFM_WORKORDER_URL,
            }

    if not WFM_USER_DATA_DIR.exists():
        return {
            "key": "bima",
            "name": "BIMA/WFM",
            "status": "needs_login",
            "message": "Profil browser WFM belum ada. Jalankan /bimalogin dulu.",
            "current_url": WFM_LOGIN_URL,
        }

    session = BimaLoginSession(
        login_url=WFM_LOGIN_URL,
        workorder_url=WFM_WORKORDER_URL,
        oss_welcome_url=WFM_OSS_WELCOME_URL,
        wfm_welcome_url=WFM_WELCOME_URL,
        username=WFM_USERNAME,
        password=WFM_PASSWORD,
        user_data_dir=WFM_USER_DATA_DIR,
        screenshot_dir=WFM_LOGIN_SCREENSHOT_DIR,
        browser_name=WFM_BROWSER,
        headless=True,
        timeout_ms=min(WFM_PAGE_TIMEOUT_SECONDS, 60) * 1000,
    )
    result = await session.check_session_ready()
    return {
        "key": "bima",
        "name": "BIMA/WFM",
        "status": result.status,
        "message": result.message,
        "current_url": result.current_url,
    }


async def check_kpro_session_state() -> dict[str, str]:
    client = KproEndstateClient(
        login_url=KPRO_LOGIN_URL,
        endstate_url=KPRO_ENDSTATE_URL,
        storage_state_path=KPRO_STORAGE_STATE_PATH,
        screenshot_dir=KPRO_SCREENSHOT_DIR,
        browser_name=KPRO_BROWSER,
        headless=True,
        timeout_ms=min(KPRO_PAGE_TIMEOUT_SECONDS, 60) * 1000,
    )
    result = await client.check_session_ready()
    return {
        "key": "kpro",
        "name": "KPRO/KRO",
        "status": result.status,
        "message": result.message,
        "current_url": result.current_url,
    }


async def run_session_watchdog_checks() -> list[dict[str, str]]:
    checks: list[dict[str, str]] = []
    for checker in (check_tactical_session_state, check_bima_session_state, check_kpro_session_state):
        try:
            checks.append(await checker())
        except Exception as exc:
            logger.exception("Session watchdog gagal menjalankan checker", exc_info=exc)
            checks.append(
                {
                    "key": getattr(checker, "__name__", "unknown"),
                    "name": getattr(checker, "__name__", "UNKNOWN"),
                    "status": "error",
                    "message": str(exc),
                    "current_url": "",
                }
            )
    return checks


async def send_session_watchdog_alerts(context: ContextTypes.DEFAULT_TYPE) -> None:
    target_chat_ids = build_session_watchdog_target_chat_ids()
    if not target_chat_ids:
        return

    if SESSION_WATCHDOG_LOCK.locked() or BROWSER_AUTOMATION_LOCK.locked() or BIMA_LOGIN_SESSIONS:
        return

    async with SESSION_WATCHDOG_LOCK, BROWSER_AUTOMATION_LOCK:
        results = await run_session_watchdog_checks()
        for result in results:
            key = result["key"]
            status = result["status"]
            status_class = "success" if status == "success" else "unhealthy"
            previous_status = SESSION_WATCHDOG_LAST_STATUSES.get(key)
            SESSION_WATCHDOG_LAST_STATUSES[key] = status_class

            should_alert_expired = status_class == "unhealthy" and previous_status != "unhealthy"
            should_alert_recovery = (
                status == "success"
                and SESSION_WATCHDOG_NOTIFY_RECOVERY
                and previous_status not in (None, "success")
            )
            if not should_alert_expired and not should_alert_recovery:
                continue

            text = build_session_watchdog_caption(
                result["name"],
                status,
                result.get("message", ""),
                result.get("current_url", ""),
            )
            if should_alert_recovery:
                text = (
                    f"✅ SESSION {result['name']} PULIH\n\n"
                    f"Status: AKTIF\n"
                    f"Detail: {result.get('message', '-')}"
                )
            for chat_id in target_chat_ids:
                try:
                    await context.bot.send_message(chat_id=chat_id, text=text)
                except Exception as exc:
                    logger.warning("Gagal mengirim session watchdog ke %s", chat_id, exc_info=exc)

        save_session_watchdog_statuses(SESSION_WATCHDOG_LAST_STATUSES)

        await log_bot_usage(
            None,
            "SESSION_WATCHDOG",
            status="SUCCESS",
            detail=", ".join(f"{item['name']}={item['status']}" for item in results),
            extra_payload={"chat_id": ",".join(target_chat_ids), "chat_type": "private"},
            bot=context.bot,
        )


WFM_SYNC_LOCK = asyncio.Lock()
BROWSER_AUTOMATION_LOCK = asyncio.Lock()


def build_bima_kpro_sync_cycle_id(now: datetime | None = None) -> str:
    target = now or datetime.now(LOCAL_TIMEZONE)
    if target.tzinfo is None:
        target = target.replace(tzinfo=LOCAL_TIMEZONE)
    return target.astimezone(LOCAL_TIMEZONE).strftime("%Y%m%d-%H%M")


async def record_bima_auto_cycle(
    cycle_id: str,
    *,
    status: str,
    detail: str,
    file_name: str = "",
) -> None:
    if postgres_store is None or not postgres_store.is_write_enabled():
        return
    try:
        await asyncio.to_thread(
            postgres_store.insert_integration_run,
            {
                "run_key": f"BIMA_AUTO_CYCLE:{cycle_id}",
                "integration": "BIMA_AUTO_CYCLE",
                "command": "AUTO_CHAIN",
                "status": status,
                "detail": detail,
                "file_name": file_name,
                "source": "AUTO_WFM_SCHEDULER",
                "sync_cycle_id": cycle_id,
            },
        )
    except Exception:
        logger.warning("Gagal mencatat status siklus BIMA %s", cycle_id, exc_info=True)


async def _send_wfm_auto_download_unlocked(context: ContextTypes.DEFAULT_TYPE) -> None:
    target_chat_ids = build_wfm_target_chat_ids()
    if not target_chat_ids:
        return

    # Scheduled sync only refreshes data. Telegram capture has one dedicated
    # two-hour scheduler to prevent duplicate reports from WFM, KPRO and watcher.
    capture_report = context.job is None
    cycle_id = build_bima_kpro_sync_cycle_id()
    bima_status = "ERROR"
    cycle_detail = "Sinkronisasi BIMA belum dijalankan"
    cycle_file_name = ""
    await record_bima_auto_cycle(
        cycle_id,
        status="RUNNING",
        detail="Sinkronisasi BIMA dimulai",
    )
    try:
        dynamic_start, dynamic_end = reporting_wfm_sync_date_range(WFM_DATE_START)
        if BIMA_LOGIN_SESSIONS:
            logger.info("Auto WFM dilewati karena login BIMA interaktif sedang aktif")
            bima_status = "SKIPPED"
            cycle_detail = "Login BIMA interaktif sedang aktif"
            return
        file_path, _ = await run_wfm_download_exclusive(
            date_start=dynamic_start,
            date_end=dynamic_end,
            region_site=WFM_REGION_SITE,
            headless=WFM_HEADLESS,
            fail_if_login_required=True,
            browser_wait_seconds=300,
        )
        source_label = "AUTO WFM SCHEDULER"

        caption = build_wfm_download_caption(
            source_label,
            date_start=dynamic_start,
            date_end=dynamic_end,
            region_site=WFM_REGION_SITE,
        )
        caption, sync_error = await append_wfm_gsheet_status_to_caption(
            file_path,
            caption,
            date_start=dynamic_start,
            date_end=dynamic_end,
            region_site=WFM_REGION_SITE,
        )
        if sync_error and "PostgreSQL ArenHost:" in sync_error:
            raise RuntimeError(sync_error)
        bima_status = "SUCCESS"
        cycle_file_name = file_path.name
        cycle_detail = f"Snapshot BIMA tersimpan: {file_path.name}"
        for chat_id in target_chat_ids if capture_report else ():
            try:
                if WFM_AUTO_SEND_FILE_TO_TELEGRAM:
                    await send_wfm_document(context.bot, chat_id, file_path, caption)
                else:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=(
                            f"{caption}\n"
                            "Telegram file: tidak dikirim otomatis.\n"
                            "Gunakan /kirimfile wfm jika perlu mengambil file terbaru."
                        ),
                    )
                if sync_error:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=(
                            "⚠️ Auto WFM selesai, tapi sync ke Google Sheet belum berhasil.\n"
                            f"Detail: {sync_error[:500]}"
                        ),
                    )
            except Exception as exc:
                logger.warning("Gagal mengirim file WFM otomatis ke %s", chat_id, exc_info=exc)
        if not sync_error and capture_report:
            try:
                report_delay_seconds = max(
                    0,
                    parse_env_int("KPRO_REPORT_AFTER_SYNC_DELAY_SECONDS", 20),
                )
                if report_delay_seconds:
                    await asyncio.sleep(report_delay_seconds)
                await send_kpro_report_capture_to_targets(
                    context.bot,
                    source="AUTO_WFM_DOWNLOAD",
                )
            except Exception as exc:
                logger.warning(
                    "Sync WFM berhasil, tetapi trigger laporan GDoc gagal",
                    exc_info=exc,
                )
        await log_bot_usage(
            None,
            "AUTO_WFM_DOWNLOAD",
            status="SUCCESS",
            detail=file_path.name,
            extra_payload={"chat_id": ",".join(target_chat_ids), "chat_type": "private"},
            bot=context.bot,
        )
    except Exception as exc:
        from bima_auto_login import SESSION_EXPIRED

        cycle_detail = str(exc)[:500]
        if SESSION_EXPIRED in cycle_detail or "Pemulihan otomatis BIMA gagal" in cycle_detail:
            bima_status = "LOGIN_REQUIRED"
        logger.exception("Gagal menjalankan auto download WFM", exc_info=exc)
        await log_bot_usage(
            None,
            "AUTO_WFM_DOWNLOAD",
            status="ERROR",
            detail=str(exc)[:250],
            extra_payload={"chat_id": ",".join(target_chat_ids), "chat_type": "private"},
            bot=context.bot,
        )
    finally:
        await record_bima_auto_cycle(
            cycle_id,
            status=bima_status,
            detail=cycle_detail,
            file_name=cycle_file_name,
        )
        if BIMA_KPRO_AUTO_CHAIN_ENABLED and KPRO_AUTO_UPDATE_ENABLED:
            try:
                await send_kpro_auto_update(
                    context,
                    sync_cycle_id=cycle_id,
                    upstream_bima_status=bima_status,
                )
            except Exception:
                logger.exception("Gagal meneruskan siklus %s dari BIMA ke KPRO", cycle_id)


def bima_auto_download_slots() -> tuple[tuple[int, int], ...]:
    """Explicit hourly BIMA schedule, Jakarta time."""
    return tuple((hour, 0) for hour in range(9, 24))


def bima_scheduled_account(hour: int) -> str:
    if 9 <= hour <= 13:
        return "1"
    if 14 <= hour <= 18:
        return "2"
    if 19 <= hour <= 23:
        return "1" if hour % 2 else "2"
    raise ValueError("Tidak ada slot BIMA untuk jam ini")


def original_kpro_chain_slots() -> tuple[tuple[int, int], ...]:
    """Preserve KPRO's original cadence independently of BIMA exports."""
    return tuple((hour, 0) for hour in (0, 2, 4, 6)) + tuple(
        (hour, minute) for hour in range(7, 24) for minute in (0, 15, 30, 45)
    )


async def send_kpro_without_bima_export(context: ContextTypes.DEFAULT_TYPE) -> None:
    if WFM_SYNC_LOCK.locked() or KPRO_N8N_JOB_LOCK.locked():
        logger.info("Siklus KPRO sebelumnya masih berjalan; slot dilewati")
        return
    await send_kpro_auto_update(context, sync_cycle_id=build_bima_kpro_sync_cycle_id(), upstream_bima_status="NOT_SCHEDULED")


async def send_wfm_auto_download(context: ContextTypes.DEFAULT_TYPE) -> None:
    from bima_update_pause import skip_automatic_bima
    if await skip_automatic_bima(context, __import__('sys').modules[__name__]):
        return
    if WFM_SYNC_LOCK.locked() or KPRO_N8N_JOB_LOCK.locked():
        logger.warning("Auto BIMA dilewati karena siklus BIMA/KPRO sebelumnya masih berjalan")
        return
    slot = getattr(getattr(context, "job", None), "data", None)
    if slot and slot.get("bima_account"):
        from bima_accounts import profile, require_export_available
        chosen = profile(slot["bima_account"], BIMA_ACCOUNT_BASE)
        try:
            require_export_available(chosen["WFM_USERNAME"])
        except RuntimeError as exc:
            if not str(exc).startswith("BIMA_EXPORT_QUOTA:"):
                raise
            logger.info("Slot BIMA dilewati: kuota akun %s habis", slot["bima_account"])
            if BIMA_KPRO_AUTO_CHAIN_ENABLED and KPRO_AUTO_UPDATE_ENABLED:
                await send_kpro_without_bima_export(context)
            return
    async with WFM_SYNC_LOCK:
        # Account follows the registered slot, not a delayed execution timestamp.
        slot = getattr(getattr(context, "job", None), "data", None)
        if slot and slot.get("bima_account"):
            try:
                await asyncio.wait_for(BROWSER_AUTOMATION_LOCK.acquire(), timeout=300)
            except asyncio.TimeoutError:
                logger.warning("Slot BIMA dilewati: browser masih sibuk")
                return
            try:
                if BIMA_LOGIN_SESSIONS:
                    logger.info("Slot BIMA dilewati: login interaktif masih aktif")
                    return
                from bima_accounts import profile, apply, atomic_json, STATE
                chosen = profile(slot["bima_account"], BIMA_ACCOUNT_BASE)
                if not chosen["WFM_USERNAME"] or not chosen["WFM_PASSWORD"]:
                    logger.error("Akun BIMA slot %s belum dikonfigurasi", slot["bima_account"])
                    return
                atomic_json(STATE, {"account": chosen["number"], "actor": "BIMA_SCHEDULER",
                                    "at": datetime.now(LOCAL_TIMEZONE).isoformat()})
                apply(globals(), chosen)
                logger.info("Slot BIMA memakai akun %s", chosen["number"])
            finally:
                BROWSER_AUTOMATION_LOCK.release()
        await _send_wfm_auto_download_unlocked(context)


async def keep_wfm_session_alive(context: ContextTypes.DEFAULT_TYPE) -> None:
    from bima_hybrid import enabled as hybrid_enabled, inject_primary
    if hybrid_enabled() and inject_primary():
        return
    if WFM_SYNC_LOCK.locked() or BIMA_LOGIN_SESSIONS:
        return
    async with WFM_SYNC_LOCK:
        try:
            output = await run_wfm_session_keepalive_exclusive()
            logger.info("Keepalive session WFM berhasil: %s", output.splitlines()[-1:] or "ok")
        except Exception as exc:
            logger.warning("Keepalive session WFM gagal: %s", str(exc)[:500])


async def process_manual_wfm_sync_jobs(context: ContextTypes.DEFAULT_TYPE) -> None:
    from bima_hybrid import enabled as hybrid_enabled, inject_primary

    use_inject = hybrid_enabled() and inject_primary()
    if (
        WFM_SYNC_LOCK.locked()
        or (not use_inject and (BROWSER_AUTOMATION_LOCK.locked() or BIMA_LOGIN_SESSIONS))
        or postgres_store is None
        or not postgres_store.is_write_enabled()
    ):
        return
    job = await asyncio.to_thread(
        postgres_store.claim_integration_job,
        "bot-wfm-manual",
        job_types=["WFM_DOWNLOAD_MANUAL"],
    )
    if not job:
        return
    async with WFM_SYNC_LOCK:
        try:
            payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
            dynamic_start, dynamic_end = reporting_wfm_sync_date_range(str(payload.get("date_start") or WFM_DATE_START))
            if use_inject:
                from bima_hybrid_store import run_sync
                result = await asyncio.to_thread(run_sync, postgres_store, force=True)
                if not result.get('enabled') or result.get('skipped'):
                    raise RuntimeError('Sinkronisasi inject masih berjalan; coba kembali setelah selesai.')
                if result.get("inject_error") not in (None, "INJECT_ROWS_QUARANTINED"):
                    raise RuntimeError("Inject belum siap. Snapshot valid terakhir dipertahankan.")
                file_path = Path('BIMA-INJECT')
            else:
                file_path, _ = await run_wfm_download_exclusive(
                    date_start=dynamic_start,
                    date_end=dynamic_end,
                    region_site=WFM_REGION_SITE,
                    headless=WFM_HEADLESS,
                    fail_if_login_required=True,
                )
                caption = build_wfm_download_caption(
                    "MANUAL WEB WFM",
                    date_start=dynamic_start,
                    date_end=dynamic_end,
                    region_site=WFM_REGION_SITE,
                )
                _, sync_error = await append_wfm_gsheet_status_to_caption(
                    file_path,
                    caption,
                    date_start=dynamic_start,
                    date_end=dynamic_end,
                    region_site=WFM_REGION_SITE,
                )
                if sync_error:
                    raise RuntimeError(sync_error)
            if payload.get("followup_kpro"):
                await asyncio.to_thread(
                    postgres_store.enqueue_integration_job,
                    {
                        "job_type": KPRO_REMOTE_WORKER_JOB_TYPE,
                        "priority": 20,
                        "dedupe_key": "KPRO_ENDSTATE_MANUAL",
                        "requested_by": str(job.get("requested_by") or "MANUAL_WEB"),
                        "max_attempts": 2,
                        "payload": {
                            "source": "MANUAL_WEB", "date_start": dynamic_start, "date_end": dynamic_end,
                            "target_chat_ids": [], "send_file_to_telegram": False, "capture_report": False,
                            "territory": KPRO_DEFAULT_TERRITORY, "area": KPRO_DEFAULT_AREA,
                            "regional": KPRO_DEFAULT_REGIONAL, "branch": KPRO_DEFAULT_BRANCH,
                            "mode": KPRO_DEFAULT_MODE, "transaksi": KPRO_DEFAULT_TRANSAKSI,
                            "product": KPRO_DEFAULT_PRODUCT, "reseller": KPRO_DEFAULT_RESELLER,
                            "tbg": KPRO_DEFAULT_TBG, "homepassid": KPRO_DEFAULT_HOMEPASSID,
                        },
                    },
                )
            await asyncio.to_thread(
                postgres_store.complete_integration_job,
                int(job["id"]),
                "bot-wfm-manual",
                {"status": "SUCCESS", "file": file_path.name, "date_start": dynamic_start, "date_end": dynamic_end},
            )
        except Exception as exc:
            logger.exception("Sinkronisasi manual BIMA gagal")
            await asyncio.to_thread(
                postgres_store.fail_integration_job,
                int(job["id"]),
                "bot-wfm-manual",
                str(exc),
                retry_delay_seconds=120,
                retryable=use_inject,  # Never repeat an export after an ambiguous failure.
            )


async def process_ffg_cycle_report_jobs(context: ContextTypes.DEFAULT_TYPE) -> None:
    if (
        not FFG_COMPLETION_REPORT_ENABLED
        or postgres_store is None
        or not postgres_store.is_write_enabled()
    ):
        return
    owner_chat_id = get_primary_owner_chat_id()
    if not owner_chat_id:
        return
    worker_id = "bot-ffg-cycle-report"
    job = await asyncio.to_thread(
        postgres_store.claim_integration_job,
        worker_id,
        job_types=["FFG_CYCLE_REPORT"],
    )
    if not job:
        return
    try:
        payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
        allowed = await asyncio.to_thread(postgres_store.ffg_daily_report_delivery_allowed, int(job["id"]))
        if not allowed:
            await asyncio.to_thread(postgres_store.complete_integration_job, int(job["id"]), worker_id,
                {"status": "SKIPPED_DAILY_POLICY", "cycle_id": str(payload.get("cycle_id") or "")})
            return
        report = await asyncio.to_thread(
            postgres_store.fetch_ffg_cycle_report,
            str(payload.get("cycle_id") or ""),
        )
        if int(report.get("remaining") or 0) != 0 or float(report.get("progress") or 0) < 100:
            raise RuntimeError("Laporan FFG ditahan karena hasil siklus belum lengkap 100%")

        capture = await capture_ffg_dashboard_image(report)
        output = io.BytesIO()
        capture.save(output, format="PNG", optimize=True)
        capture_bytes = output.getvalue()
        capture_name = f"FFG-SELESAI-{str(report.get('as_of') or 'cycle')}.png"
        workbook = build_ffg_completion_workbook(report)
        excel_output = io.BytesIO()
        workbook.save(excel_output)
        excel_bytes = excel_output.getvalue()
        excel_name = f"FFG-SELESAI-{str(report.get('as_of') or 'cycle')}.xlsx"
        keyboard = None
        if WEB_PUBLIC_BASE_URL:
            report_date = quote(str(report.get("as_of") or ""), safe="")
            keyboard = InlineKeyboardMarkup([[InlineKeyboardButton(
                "🌐 Buka Dashboard FFG",
                url=f"{WEB_PUBLIC_BASE_URL}/ffg-warranty?date={report_date}",
            )]])
        group_only = bool(payload.get("group_only"))
        targets: list[tuple[str, int | None]] = [] if group_only else [(str(owner_chat_id), None)]
        if FFG_LOS_ALERT_GROUP_CHAT_ID:
            group_target = (
                FFG_LOS_ALERT_GROUP_CHAT_ID,
                FFG_LOS_ALERT_GROUP_THREAD_ID or None,
            )
            if group_target not in targets:
                targets.append(group_target)
        saved_result = job.get("result") if isinstance(job.get("result"), dict) else {}
        delivery = dict(saved_result.get("delivery") or {})
        for chat_id, thread_id in targets:
            target_key = f"{chat_id}:{thread_id or 0}"
            delivered = dict(delivery.get(target_key) or {})
            if delivered.get("document_sent"):
                continue
            photo = io.BytesIO(capture_bytes)
            photo.name = capture_name
            document = io.BytesIO(excel_bytes)
            document.name = excel_name
            if not delivered.get("photo_message_id"):
                photo_message = await context.bot.send_photo(
                    chat_id=chat_id,
                    message_thread_id=thread_id,
                    photo=photo,
                    caption=build_ffg_completion_caption(report),
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )
                delivered["photo_message_id"] = getattr(photo_message, "message_id", None)
                delivery[target_key] = delivered
                await asyncio.to_thread(postgres_store.checkpoint_ffg_report_delivery, int(job["id"]), worker_id, delivery)
            await context.bot.send_document(
                chat_id=chat_id,
                message_thread_id=thread_id,
                document=document,
                filename=excel_name,
                caption=(
                    "📥 File Excel hasil pengukuran FFG\n"
                    "• Dashboard ringkasan\n"
                    "• Detail per nomor internet\n"
                    "• Status signal berdasarkan ONU RX"
                ),
                reply_to_message_id=delivered.get("photo_message_id"),
                connect_timeout=30,
                read_timeout=180,
                write_timeout=300,
                pool_timeout=60,
            )
            delivered["document_sent"] = True
            delivery[target_key] = delivered
            await asyncio.to_thread(postgres_store.checkpoint_ffg_report_delivery, int(job["id"]), worker_id, delivery)
        await asyncio.to_thread(
            postgres_store.complete_integration_job,
            int(job["id"]),
            worker_id,
            {
                "status": "SENT",
                "cycle_id": str(report.get("cycle_id") or ""),
                "chat_ids": [target[0] for target in targets],
                "excel_filename": excel_name,
                "sent_at": datetime.now(LOCAL_TIMEZONE).isoformat(),
                "report_date": payload.get("report_date"),
                "delivery": delivery,
            },
        )
    except Exception as exc:
        logger.exception("Laporan selesai FFG gagal dikirim")
        await asyncio.to_thread(
            postgres_store.fail_integration_job,
            int(job["id"]),
            worker_id,
            str(exc),
            retry_delay_seconds=120,
            retryable=True,
        )


def build_ffg_los_alert_caption(detail: dict[str, Any], event_type: str) -> str:
    """Build a compact owner alert; values are escaped inside one monotype block."""
    event = str(event_type or "CONFIRMED").upper()
    status = str(detail.get("measurement_status") or "-").upper()
    if event == "RECOVERED":
        title = "✅ LINK FFG PULIH"
        explanation = "Link sudah kembali terbaca. Alarm LOS dinyatakan pulih."
    elif event == "REMINDER":
        title = "⏰ PENGINGAT LOS FFG"
        explanation = "LOS masih terdeteksi. Mohon tindak lanjut preventive dan pengecekan lapangan."
    else:
        title = "🚨 ALERT LOS FFG"
        explanation = "LOS terdeteksi pada pengukuran terbaru. Mohon segera lakukan verifikasi dan tindak lanjut lapangan."

    measured_at = detail.get("measured_at")
    if isinstance(measured_at, datetime):
        if measured_at.tzinfo is None:
            measured_at = measured_at.replace(tzinfo=LOCAL_TIMEZONE)
        measured_label = measured_at.astimezone(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S WIB")
    else:
        measured_label = str(measured_at or "-")
    ps_at = detail.get("ps_at")
    if isinstance(ps_at, datetime):
        ps_date = ps_at.date()
    elif isinstance(ps_at, date):
        ps_date = ps_at
    else:
        ps_date = None
    today = measured_at.astimezone(LOCAL_TIMEZONE).date() if isinstance(measured_at, datetime) else datetime.now(LOCAL_TIMEZONE).date()
    warranty_end = ps_date + timedelta(days=60) if ps_date else None
    age_days = (today - ps_date).days if ps_date else None
    remaining_days = (warranty_end - today).days if warranty_end else None

    def value(name: str) -> str:
        raw = detail.get(name)
        return str(raw if raw not in (None, "") else "-")

    lines = [
        title,
        "",
        "IDENTITAS ORDER",
        f"No. Internet : {value('service_number')}",
        f"AO / Order ID: {value('canonical_order_id')}",
        f"Service Area : {value('service_area')}",
        f"STO / Area   : {value('sto')} / {value('area')}",
        "",
        "HASIL PENGUKURAN",
        f"Waktu Ukur   : {measured_label}",
        f"Status Ukur  : {status}",
        f"Status Link  : {value('onu_link_status')}",
        f"OLT RX       : {value('olt_rx_power')} dBm",
        f"ONU RX       : {value('onu_rx_power')} dBm",
        f"ODP          : {value('odp_name')}",
        f"ONT Serial   : {value('serial_number')}",
        "",
        "KARANTINA 60 HARI",
        f"Tanggal PS   : {ps_date.strftime('%d/%m/%Y') if ps_date else '-'}",
        f"Umur PS      : {age_days if age_days is not None else '-'} hari",
        f"Akhir Garansi: {warranty_end.strftime('%d/%m/%Y') if warranty_end else '-'}",
        f"Sisa Garansi : {remaining_days if remaining_days is not None else '-'} hari",
        "",
        "TEKNISI",
        f"NIK          : {value('technician_nik')}",
        f"Nama         : {value('technician_name')}",
    ]
    cc = str(FFG_COMPLETION_REPORT_CC or "").strip()
    caption = f"<pre>{escape(chr(10).join(lines))}</pre>\n{escape(explanation)}"
    if cc:
        caption += f"\n\ncc {escape(cc)}"
    return caption


async def schedule_ffg_continuous_measurements(context: ContextTypes.DEFAULT_TYPE) -> None:
    if postgres_store is None or not postgres_store.is_write_enabled():
        return
    try:
        result = await asyncio.to_thread(postgres_store.schedule_ffg_continuous_cycle)
        if result and int(result.get("candidate_count") or 0):
            logger.info(
                "Monitoring FFG membuat siklus %s: %s nomor (%s)",
                result.get("cycle_id"), result.get("candidate_count"),
                "refresh penuh" if result.get("full_refresh") else "status berisiko",
            )
    except Exception:
        logger.exception("Scheduler monitoring kontinu FFG gagal")


async def process_ffg_los_alert_jobs(context: ContextTypes.DEFAULT_TYPE) -> None:
    if postgres_store is None or not postgres_store.is_write_enabled():
        return
    owner_chat_id = get_primary_owner_chat_id()
    if not owner_chat_id:
        return
    worker_id = "bot-ffg-los-alert"
    job = await asyncio.to_thread(
        postgres_store.claim_integration_job, worker_id, job_types=["FFG_LOS_ALERT"]
    )
    if not job:
        return
    try:
        payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
        service_number = str(payload.get("service_number") or "")
        detail = await asyncio.to_thread(
            postgres_store.fetch_ffg_los_alert_detail, service_number,
            int(payload.get("measurement_id") or 0) or None,
        )
        if not detail:
            raise RuntimeError(f"Detail FFG {service_number} tidak ditemukan")
        keyboard = None
        if WEB_PUBLIC_BASE_URL:
            keyboard = InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    "🌐 Buka Detail FFG",
                    url=f"{WEB_PUBLIC_BASE_URL}/ffg-warranty?q={quote(service_number, safe='')}",
                )
            ]])
        targets: list[tuple[str, int | None]] = [(str(owner_chat_id), None)]
        if FFG_LOS_ALERT_GROUP_CHAT_ID:
            group_target = (
                FFG_LOS_ALERT_GROUP_CHAT_ID,
                FFG_LOS_ALERT_GROUP_THREAD_ID or None,
            )
            if group_target not in targets:
                targets.append(group_target)
        for chat_id, thread_id in targets:
            await context.bot.send_message(
                chat_id=chat_id,
                message_thread_id=thread_id,
                text=build_ffg_los_alert_caption(
                    detail, str(payload.get("event_type") or "CONFIRMED")
                ),
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        await asyncio.to_thread(
            postgres_store.complete_integration_job, int(job["id"]), worker_id,
            {"status": "SENT", "service_number": service_number,
             "chat_ids": [target[0] for target in targets],
             "event_type": str(payload.get("event_type") or "CONFIRMED")},
        )
    except Exception as exc:
        logger.exception("Alert LOS FFG gagal dikirim")
        await asyncio.to_thread(
            postgres_store.fail_integration_job, int(job["id"]), worker_id, str(exc),
            retry_delay_seconds=120, retryable=True,
        )


BIMA_HYBRID_JOB_LOCK = asyncio.Lock()


async def process_bima_hybrid_job(context):
    from bima_hybrid import enabled
    if not enabled() or BIMA_HYBRID_JOB_LOCK.locked() or postgres_store is None:
        return
    async with BIMA_HYBRID_JOB_LOCK:
        try:
            from bima_hybrid_store import run_sync
            result = await asyncio.wait_for(asyncio.to_thread(run_sync, postgres_store), timeout=480)
            logger.info("BIMA hybrid sync enabled=%s changed=%s",result.get('enabled'),result.get('changed',0))
        except Exception as exc:
            logger.warning("BIMA hybrid sync failed (%s); snapshot terakhir dipertahankan",type(exc).__name__)


KPRO_N8N_JOB_LOCK = asyncio.Lock()


async def check_kpro_n8n_session_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    from kpro_n8n_sync import (check_session, session_needs_login,
                               notify_session_expired, clear_session_alert)
    if KPRO_N8N_JOB_LOCK.locked():
        return
    async with KPRO_N8N_JOB_LOCK:
        try:
            status = await check_session()
            if session_needs_login(status):
                await notify_session_expired(context.bot, build_kpro_operator_chat_ids())
            elif status.get("live_verified") is True:
                await clear_session_alert()
        except Exception:
            logger.warning("Pemeriksaan sesi KPRO n8n gagal; tidak dianggap sesi expired", exc_info=True)


async def process_kpro_n8n_jobs(context: ContextTypes.DEFAULT_TYPE) -> None:
    from kpro_n8n_sync import (enabled as n8n_enabled, sync_snapshot, KproSessionExpired,
                               notify_session_expired, clear_session_alert)

    if (not n8n_enabled() or KPRO_N8N_JOB_LOCK.locked()
            or postgres_store is None or not postgres_store.is_write_enabled()):
        return
    async with KPRO_N8N_JOB_LOCK:
        from kpro_queue_guard import expire_abandoned_jobs
        expired = await asyncio.to_thread(expire_abandoned_jobs, postgres_store, KPRO_REMOTE_WORKER_JOB_TYPE)
        if expired:
            logger.warning("KPRO n8n: %s antrean lama ditutup tanpa retry", expired)
        worker = "bot-kpro-n8n"
        job = await asyncio.to_thread(postgres_store.claim_integration_job, worker,
                                     job_types=[KPRO_REMOTE_WORKER_JOB_TYPE])
        if not job:
            return
        payload = job.get("payload") or {}
        cycle_id = str(payload.get("sync_cycle_id") or "")
        upstream = str(payload.get("upstream_bima_status") or "")
        start, end = reporting_sync_date_range(str(payload.get("date_start") or KPRO_DEFAULT_DATE_START))
        try:
            result = await asyncio.wait_for(
                sync_snapshot(start, end, load_values=load_wfm_xlsx_values,
                    persist=persist_integration_values_to_db, cycle_id=cycle_id, upstream_status=upstream),
                timeout=25 * 60)
            await asyncio.to_thread(postgres_store.complete_integration_job, int(job["id"]), worker,
                                    {**result, "status": "SUCCESS"})
            await clear_session_alert()
            logger.info("KPRO n8n snapshot tersimpan cycle=%s run_id=%s rows=%s upstream=%s",
                        cycle_id, result.get("run_id"), result.get("rows_written"), upstream)
        except Exception as exc:
            logger.exception("KPRO n8n gagal cycle=%s; tidak ada login atau retry otomatis", cycle_id)
            await asyncio.to_thread(postgres_store.fail_integration_job, int(job["id"]), worker,
                                    str(exc)[:500], retryable=False)
            await asyncio.to_thread(persist_integration_values_to_db, integration="KPRO",
                command="KPRO_ENDSTATE", status="ERROR", source="kpro_download",
                filters={"sync_cycle_id": cycle_id, "upstream_bima_status": upstream},
                detail=("KPRO n8n gagal; snapshot lama dipertahankan: " + str(exc)[:400]))
            if isinstance(exc, KproSessionExpired):
                try:
                    await notify_session_expired(context.bot, build_kpro_operator_chat_ids())
                except Exception:
                    logger.warning("Notifikasi sesi KPRO ke owner gagal", exc_info=True)
        finally:
            try:
                from report_snapshot_cache import queue_report_prewarm
                await asyncio.to_thread(queue_report_prewarm)
            except Exception:
                logger.warning("Persiapan cache laporan setelah siklus gagal", exc_info=True)


async def send_kpro_auto_update(
    context: ContextTypes.DEFAULT_TYPE,
    *,
    sync_cycle_id: str = "",
    upstream_bima_status: str = "",
) -> None:
    from kpro_n8n_sync import enabled as n8n_enabled

    if n8n_enabled():
        dynamic_start, dynamic_end = reporting_sync_date_range(KPRO_DEFAULT_DATE_START)
        if postgres_store is None or not postgres_store.is_write_enabled():
            logger.error("KPRO n8n tidak dijalankan: PostgreSQL tidak aktif")
            return
        await asyncio.to_thread(postgres_store.enqueue_integration_job, {
            "job_type": KPRO_REMOTE_WORKER_JOB_TYPE, "priority": 10,
            "dedupe_key": "KPRO_ENDSTATE_AUTO", "requested_by": "AUTO_KPRO_N8N",
            "max_attempts": 1, "payload": {"source": "AUTO_KPRO_N8N",
                "sync_cycle_id": sync_cycle_id, "upstream_bima_status": upstream_bima_status,
                "date_start": dynamic_start, "date_end": dynamic_end}})
        await process_kpro_n8n_jobs(context)
        return

    target_chat_ids = build_kpro_target_chat_ids()
    if KPRO_REMOTE_WORKER_ENABLED:
        if postgres_store is None or not postgres_store.is_write_enabled():
            logger.error("Auto KPRO remote tidak dapat enqueue karena database tidak aktif")
            return
        try:
            dynamic_start, dynamic_end = reporting_sync_date_range(KPRO_DEFAULT_DATE_START)
            capture_report = context.job is None
            queued = await asyncio.to_thread(
                postgres_store.enqueue_integration_job,
                {
                    "job_type": KPRO_REMOTE_WORKER_JOB_TYPE,
                    "priority": 50,
                    "dedupe_key": "KPRO_ENDSTATE_AUTO",
                    "requested_by": "AUTO_KPRO_UPDATE",
                    "max_attempts": 3,
                    "payload": {
                        "source": "AUTO_KPRO_UPDATE",
                        "sync_cycle_id": sync_cycle_id,
                        "upstream_bima_status": upstream_bima_status,
                        "target_chat_ids": target_chat_ids if capture_report else [],
                        "send_file_to_telegram": KPRO_AUTO_SEND_FILE_TO_TELEGRAM,
                        "territory": KPRO_DEFAULT_TERRITORY,
                        "area": KPRO_DEFAULT_AREA,
                        "regional": KPRO_DEFAULT_REGIONAL,
                        "branch": KPRO_DEFAULT_BRANCH,
                        "mode": KPRO_DEFAULT_MODE,
                        "date_start": dynamic_start,
                        "date_end": dynamic_end,
                        "transaksi": KPRO_DEFAULT_TRANSAKSI,
                        "product": KPRO_DEFAULT_PRODUCT,
                        "reseller": KPRO_DEFAULT_RESELLER,
                        "tbg": KPRO_DEFAULT_TBG,
                        "homepassid": KPRO_DEFAULT_HOMEPASSID,
                        "capture_report": capture_report,
                    },
                },
            )
            logger.info("Auto KPRO masuk antrean worker: %s", queued)
        except Exception as exc:
            logger.exception("Gagal enqueue auto KPRO worker", exc_info=exc)
        return

    client = KproEndstateClient(
        login_url=KPRO_LOGIN_URL,
        endstate_url=KPRO_ENDSTATE_URL,
        storage_state_path=KPRO_STORAGE_STATE_PATH,
        screenshot_dir=KPRO_SCREENSHOT_DIR,
        browser_name=KPRO_BROWSER,
        headless=KPRO_HEADLESS,
        timeout_ms=KPRO_PAGE_TIMEOUT_SECONDS * 1000,
    )

    try:
        result = await client.capture_endstate(
            territory=KPRO_DEFAULT_TERRITORY,
            area=KPRO_DEFAULT_AREA,
            regional=KPRO_DEFAULT_REGIONAL,
            branch=KPRO_DEFAULT_BRANCH,
            mode=KPRO_DEFAULT_MODE,
            date_start=KPRO_DEFAULT_DATE_START,
            date_end=KPRO_DEFAULT_DATE_END,
            transaksi=KPRO_DEFAULT_TRANSAKSI,
            product=KPRO_DEFAULT_PRODUCT,
            reseller=KPRO_DEFAULT_RESELLER,
            tbg=KPRO_DEFAULT_TBG,
            homepassid=KPRO_DEFAULT_HOMEPASSID,
        )

        if result.status == "needs_login":
            message = (
                "❌ Auto KPRO/KRO gagal karena session login belum aktif atau expired.\n"
                "Jalankan /kprologin dari chat private owner."
            )
            for chat_id in target_chat_ids:
                await context.bot.send_message(chat_id=chat_id, text=message)
            await log_bot_usage(
                None,
                "AUTO_KPRO_UPDATE",
                status="ERROR",
                detail=result.message[:250],
                extra_payload={"chat_id": ",".join(target_chat_ids), "chat_type": "private"},
                bot=context.bot,
            )
            return

        if result.status != "success" or not result.screenshot_path or not result.screenshot_path.exists():
            raise RuntimeError(result.message or "Capture KPRO belum berhasil.")

        sync_result: dict[str, Any] | None = None
        sync_error: str | None = None
        if result.download_path and result.download_path.exists():
            try:
                kpro_sync_values = await asyncio.to_thread(load_wfm_xlsx_values, result.download_path)
                sync_result, sync_error = await sync_kpro_values_to_gsheet_async(
                    kpro_sync_values,
                    file_path=result.download_path,
                    screenshot_path=result.screenshot_path,
                )
            except Exception as exc:
                logger.warning("Gagal membaca atau sync file download KPRO untuk auto update", exc_info=exc)
                sync_error = str(exc)
        else:
            sync_error = "file detail KPRO belum berhasil diunduh, sync Google Sheet dilewati agar tidak mengisi tabel ringkasan."
            await record_kpro_no_download_async(
                screenshot_path=result.screenshot_path,
                source="AUTO_KPRO_UPDATE",
                detail=sync_error,
                table_values=result.table_values,
            )
        sync_line = build_kpro_gsheet_caption_line(sync_result, sync_error)
        caption = (
            "📊 AUTO KPRO/KRO FULFILLMENT ENDSTATE\n"
            f"Territory: {KPRO_DEFAULT_TERRITORY}\n"
            f"Area: {KPRO_DEFAULT_AREA}\n"
            f"Regional: {KPRO_DEFAULT_REGIONAL}\n"
            f"Branch: {KPRO_DEFAULT_BRANCH}\n"
            f"Mode: {KPRO_DEFAULT_MODE}\n"
            f"Periode: {KPRO_DEFAULT_DATE_START} s/d {KPRO_DEFAULT_DATE_END}\n"
            f"Transaksi: {KPRO_DEFAULT_TRANSAKSI}\n"
            f"Product: {KPRO_DEFAULT_PRODUCT}"
        )
        if sync_line:
            caption = f"{caption}\n{sync_line}"

        for chat_id in target_chat_ids:
            try:
                with result.screenshot_path.open("rb") as photo:
                    await context.bot.send_photo(chat_id=chat_id, photo=photo, caption=caption)
                if (
                    KPRO_AUTO_SEND_FILE_TO_TELEGRAM
                    and result.download_path
                    and result.download_path.exists()
                ):
                    with result.download_path.open("rb") as document:
                        await context.bot.send_document(
                            chat_id=chat_id,
                            document=document,
                            filename=result.download_path.name,
                            caption="📥 File detail KPRO dari klik Total Nasional.",
                        )
                elif result.download_path and result.download_path.exists():
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=(
                            "📥 File detail KPRO tersimpan, tetapi tidak dikirim otomatis.\n"
                            "Gunakan /kirimfile kpro jika perlu mengambil file terbaru."
                        ),
                    )
                if sync_error:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=(
                            "⚠️ Auto KPRO/KRO sudah capture, tapi sync ke Google Sheet belum berhasil.\n"
                            f"Detail: {sync_error[:500]}"
                        ),
                    )
            except Exception as exc:
                logger.warning("Gagal mengirim auto KPRO ke %s", chat_id, exc_info=exc)

        if context.job is None and not sync_error and sync_result and sync_result.get("enabled") is not False:
            try:
                await send_kpro_report_capture_to_targets(
                    context.bot,
                    source="AUTO_KPRO_UPDATE",
                )
            except Exception as exc:
                logger.warning("Gagal trigger report capture setelah AUTO_KPRO_UPDATE", exc_info=exc)

        await log_bot_usage(
            None,
            "AUTO_KPRO_UPDATE",
            status="SUCCESS",
            detail=result.screenshot_path.name,
            extra_payload={"chat_id": ",".join(target_chat_ids), "chat_type": "private"},
            bot=context.bot,
        )
    except Exception as exc:
        logger.exception("Gagal menjalankan auto update KPRO", exc_info=exc)
        for chat_id in target_chat_ids:
            try:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=f"❌ Auto KPRO/KRO gagal.\n{str(exc)[:700]}",
                )
            except Exception:
                pass
        await log_bot_usage(
            None,
            "AUTO_KPRO_UPDATE",
            status="ERROR",
            detail=str(exc)[:250],
            extra_payload={"chat_id": ",".join(target_chat_ids), "chat_type": "private"},
            bot=context.bot,
        )


async def send_tactical_auto_summary_all(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not TACTICAL_AUTO_SUMMARY_TARGET_CHAT_IDS:
        return

    for chat_id in TACTICAL_AUTO_SUMMARY_TARGET_CHAT_IDS:
        await send_tactical_summary_to_chat(
            context.bot,
            chat_id,
            command_name="AUTO_TACTICAL_SUMMARY_ALL",
            title="Provisioning",
            unit=TACTICAL_DEFAULT_UNIT,
            craft=TACTICAL_DEFAULT_CRAFT,
        )
        await send_tactical_summary_to_chat(
            context.bot,
            chat_id,
            command_name="AUTO_TACTICAL_SUMMARY_ALL",
            title="Assurance",
            unit=TACTICAL_ASSURANCE_UNIT,
            craft=TACTICAL_ASSURANCE_CRAFT,
        )


async def tactical_attendance_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    now = datetime.now(LOCAL_TIMEZONE)
    if not (dt_time(4, 0) <= now.time().replace(tzinfo=None) <= dt_time(14, 0)):
        return
    if BROWSER_AUTOMATION_LOCK.locked() or BIMA_LOGIN_SESSIONS:
        if context.job_queue and not context.bot_data.get('tactical_sync_deferred'):
            context.bot_data['tactical_sync_deferred'] = True
            context.job_queue.run_once(tactical_attendance_deferred_job, when=60, name='tactical_attendance_deferred')
        logger.info("Tactical attendance sync ditunda karena browser sedang dipakai")
        return
    try:
        async with BROWSER_AUTOMATION_LOCK:
            if parse_env_bool('TACTICAL_AUTO_LOGIN_ENABLED', False):
                if not TACTICAL_USERNAME or not TACTICAL_PASSWORD or not parse_env_bool('OTP_RELAY_ENABLED', False):
                    logger.warning('Prasyarat akun/relay Tactical belum lengkap; login otomatis tidak dijalankan.')
                    return
                ready = await check_tactical_session_state()
                if ready['status'] not in ('success', 'needs_login'):
                    logger.warning('Status sesi Tactical belum pasti; tidak mencoba login.')
                    return
                if ready['status'] == 'needs_login':
                    login = TacticalLoginSession(
                        login_url=TACTICAL_LOGIN_URL, otp_url=TACTICAL_OTP_URL,
                        username=TACTICAL_USERNAME, password=TACTICAL_PASSWORD,
                        storage_state_path=TACTICAL_STORAGE_STATE_PATH,
                        screenshot_dir=TACTICAL_SCREENSHOT_DIR,
                        browser_name=TACTICAL_BROWSER, headless=True,
                        timeout_ms=TACTICAL_PAGE_TIMEOUT_SECONDS * 1000,
                    )
                    ok, detail = await recover_tactical_login(login, datetime.now(LOCAL_TIMEZONE).date())
                    if not ok:
                        if OWNER_CHAT_ID and not context.bot_data.get('tactical_failure_notified'):
                            await context.bot.send_message(chat_id=OWNER_CHAT_ID, text=f'⚠️ Tactical: {detail}')
                            context.bot_data['tactical_failure_notified'] = True
                        return
                    context.bot_data.pop('tactical_failure_notified', None)
            imported, message = await sync_tactical_attendance_rows(
                datetime.now(LOCAL_TIMEZONE).date()
            )
        if imported:
            logger.info("Tactical attendance sync: %s", message)
        else:
            logger.warning("Tactical attendance sync dilewati/gagal: %s", message)
    except Exception:
        logger.exception("Tactical attendance sync gagal")
        if OWNER_CHAT_ID and not context.bot_data.get('tactical_failure_notified'):
            await context.bot.send_message(chat_id=OWNER_CHAT_ID, text='⚠️ Sinkronisasi Tactical gagal. Periksa runtime browser/OCR dan relay; data kehadiran belum dapat dipastikan.')
            context.bot_data['tactical_failure_notified'] = True


async def tactical_attendance_deferred_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    context.bot_data.pop('tactical_sync_deferred', None)
    await tactical_attendance_sync_job(context)


async def tactical_master_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    if BROWSER_AUTOMATION_LOCK.locked() or BIMA_LOGIN_SESSIONS:
        logger.info("Tactical master sync dilewati karena browser sedang dipakai")
        return
    try:
        async with BROWSER_AUTOMATION_LOCK:
            imported, message = await sync_tactical_master_rows()
        if imported:
            logger.info("Tactical master sync: %s", message)
        else:
            logger.warning("Tactical master sync dilewati/gagal: %s", message)
    except Exception:
        logger.exception("Tactical master sync gagal")


async def tactical_monthly_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    if BROWSER_AUTOMATION_LOCK.locked() or BIMA_LOGIN_SESSIONS:
        logger.info("Tactical monthly sync dilewati karena browser sedang dipakai")
        return
    now = datetime.now(LOCAL_TIMEZONE)
    periods = [now.date().replace(day=1)]
    if now.day == 1:
        previous_day = now.date().replace(day=1) - timedelta(days=1)
        periods.append(previous_day.replace(day=1))
    try:
        async with BROWSER_AUTOMATION_LOCK:
            for period in periods:
                imported, message = await sync_tactical_monthly_presence(
                    period,
                    imported_by="SCHEDULER",
                )
                if imported:
                    logger.info("Tactical monthly sync: %s", message)
                else:
                    logger.warning("Tactical monthly sync dilewati/gagal: %s", message)
    except Exception:
        logger.exception("Tactical monthly sync gagal")


async def sync_rekap_periodic(context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        await asyncio.to_thread(sync_absent_to_rekap)
        await log_bot_usage(
            None,
            "AUTO_SYNC_REKAP",
            status="SUCCESS",
            detail="Sinkronisasi REKAP periodik berhasil",
            bot=context.bot,
        )
    except Exception as exc:
        logger.exception("Gagal sinkron REKAP periodik", exc_info=exc)
        await log_bot_usage(
            None,
            "AUTO_SYNC_REKAP",
            status="ERROR",
            detail=str(exc),
            bot=context.bot,
        )


async def send_group_final_report(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not GROUP_CHAT_ID:
        return

    try:
        await send_final_report_to_group(context.bot, GROUP_CHAT_ID)
        await asyncio.to_thread(persist_rekap_snapshot_to_db, None, "auto_final_report")
        await log_bot_usage(
            None,
            "AUTO_FINAL_REPORT",
            status="SENT",
            detail="Laporan akhir jam 14 berhasil dikirim",
            extra_payload={"chat_id": GROUP_CHAT_ID, "chat_type": "group"},
            bot=context.bot,
        )
    except Exception as exc:
        logger.exception("Gagal mengirim laporan akhir grup", exc_info=exc)
        await log_bot_usage(
            None,
            "AUTO_FINAL_REPORT",
            status="ERROR",
            detail=str(exc),
            extra_payload={"chat_id": GROUP_CHAT_ID, "chat_type": "group"},
            bot=context.bot,
        )


async def send_group_submission_result(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    message_text: str,
) -> None:
    if not GROUP_CHAT_ID or update.message is None:
        return

    try:
        if update.message.photo:
            await context.bot.send_photo(
                chat_id=GROUP_CHAT_ID,
                photo=update.message.photo[-1].file_id,
            )
        elif update.message.document:
            await context.bot.send_document(
                chat_id=GROUP_CHAT_ID,
                document=update.message.document.file_id,
            )

        await context.bot.send_message(
            chat_id=GROUP_CHAT_ID,
            text=message_text,
        )
        await log_bot_usage(
            update,
            "GROUP_SUBMISSION_RESULT",
            status="SENT",
            detail="Hasil absen dan evident berhasil dikirim ke grup",
            extra_payload={"chat_id": GROUP_CHAT_ID, "chat_type": "group"},
            bot=context.bot,
        )
    except Exception as exc:
        logger.exception("Gagal mengirim hasil absen ke grup", exc_info=exc)
        await log_bot_usage(
            update,
            "GROUP_SUBMISSION_RESULT",
            status="ERROR",
            detail=str(exc),
            extra_payload={"chat_id": GROUP_CHAT_ID, "chat_type": "group"},
            bot=context.bot,
        )


async def test_reminder(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    if not GROUP_CHAT_ID:
        await update.message.reply_text(
            "❌ GROUP_CHAT_ID belum diatur."
        )
        return

    try:
        await log_bot_usage(update, "/testreminder", bot=context.bot)
        message = await asyncio.to_thread(build_pretty_reminder_message)
        await context.bot.send_message(
            chat_id=GROUP_CHAT_ID,
            text=message,
            parse_mode="HTML",
        )
        await update.message.reply_text(
            f"✅ Test reminder berhasil dikirim ke grup {GROUP_CHAT_ID}."
        )
    except Exception as exc:
        logger.exception("Gagal mengirim test reminder", exc_info=exc)
        await update.message.reply_text(
            "❌ Test reminder gagal dikirim. Cek apakah bot sudah ada di grup dan punya izin kirim pesan."
        )


async def test_laporan_akhir(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    if not GROUP_CHAT_ID:
        await update.message.reply_text(
            "❌ GROUP_CHAT_ID belum diatur."
        )
        return

    try:
        await log_bot_usage(update, "/testlaporanakhir", bot=context.bot)
        await send_final_report_to_group(context.bot, GROUP_CHAT_ID)
        await update.message.reply_text(
            f"✅ Test laporan akhir berhasil dikirim ke grup {GROUP_CHAT_ID}."
        )
    except Exception as exc:
        logger.exception("Gagal mengirim test laporan akhir", exc_info=exc)
        await update.message.reply_text(
            "❌ Test laporan akhir gagal dikirim. Cek izin bot dan panjang pesan laporan."
        )


def dedicated_work_order_group(order: dict[str, Any]) -> str:
    sto = normalize_text(str(order.get("sto2") or order.get("workzone") or order.get("sto") or "")).upper()
    return "-1003910570674" if sto in {"KKP", "PPS"} else ""


def route_work_order_topic(order: dict[str, Any]) -> tuple[int | None, str]:
    sto = normalize_text(str(order.get("sto2") or order.get("workzone") or "")).upper()
    area = normalize_text(str(order.get("area") or "")).upper()
    if sto == "KRI" and ("SAMBA" in area or "MANGGU" in area):
        return WORK_ORDER_TOPIC_SAMBA_MANGGU, "WO SAMBA MANGGU"
    if sto == "KRI":
        return WORK_ORDER_TOPIC_KERENG_PANGI, "WO KRI / KERENG PANGI"
    if sto == "KKN":
        return WORK_ORDER_TOPIC_KKN, "WO KURUN"
    if sto in {"KRI", "KSO"}:
        return WORK_ORDER_TOPIC_KRI_KSO, "WO KRI & KSO"
    if sto in {"PLK", "PYM"}:
        return WORK_ORDER_TOPIC_PLK_PYM, "WO PLK & PYM"
    return None, "BELUM ADA ROUTING TOPIK"


MUARA_TEWEH_STO_CODES = {"AMP", "BNT", "MTW", "KKP", "PPS", "TML", "PRC"}
WORK_ORDER_TECHNICIAN_PAGE_SIZE = 8


def is_muara_teweh_order(order: dict[str, Any]) -> bool:
    service_area = normalize_text(str(order.get("service_area") or "")).upper().replace(" ", "")
    sto_values = {
        value
        for value in re.split(
            r"[,;/|\s]+",
            normalize_text(str(order.get("sto2") or order.get("workzone") or order.get("sto") or "")).upper(),
        )
        if value
    }
    return service_area in {"SAMUARATEWEH", "SAMUARATAWEH", "MUARATEWEH"} or bool(
        sto_values & MUARA_TEWEH_STO_CODES
    )


def build_work_order_personal_destinations(order: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    destinations = build_work_order_admin_destinations()
    if is_muara_teweh_order(order):
        owner_chat_id = normalize_text(str(OWNER_CHAT_ID or ""))
        destinations = tuple((chat_id, label) for chat_id, label in destinations if chat_id == owner_chat_id)

    sto_codes = {
        value
        for value in re.split(
            r"[,;/|\s]+",
            normalize_text(str(order.get("sto2") or order.get("workzone") or order.get("sto") or "")).upper(),
        )
        if value
    }
    decky_chat_id = normalize_text(WORK_ORDER_DECKY_CHAT_ID)
    if decky_chat_id and sto_codes & WORK_ORDER_DECKY_STO_CODES:
        destinations = (*destinations, (decky_chat_id, "Decky"))

    seen: set[str] = set()
    return tuple(
        (chat_id, label)
        for chat_id, label in destinations
        if chat_id and not (chat_id in seen or seen.add(chat_id))
    )


def build_new_order_admin_keyboard(notification_id: int, work_order_id: int) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton("👷 Assign Teknisi", callback_data=f"wo:newassign:{notification_id}")]]
    base_url = os.getenv("WEB_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if base_url:
        rows[0].append(InlineKeyboardButton("🌐 Buka Detail", url=f"{base_url}/work-orders/{work_order_id}"))
    return InlineKeyboardMarkup(rows)


def build_incomplete_order_keyboard(notification_id: int, work_order_id: int) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton("🔄 Cek Ulang", callback_data=f"wo:newrecheck:{notification_id}")]]
    base_url = os.getenv("WEB_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if base_url:
        rows[0].append(InlineKeyboardButton("🌐 Buka Detail", url=f"{base_url}/work-orders/{work_order_id}"))
    return InlineKeyboardMarkup(rows)


def _work_order_value(order: dict[str, Any], key: str, fallback: str = "-") -> str:
    value = str(order.get(key) or "").strip()
    return value if value else fallback


def _work_order_monotype_block(rows: list[tuple[str, str]], width: int = 14) -> str:
    text = "\n".join(f"{label:<{width}}: {value}" for label, value in rows)
    return f"<pre>{escape(text)}</pre>"


def is_ao_indihome_create_order(notification: dict[str, Any], order: dict[str, Any]) -> bool:
    canonical = normalize_text(
        str(notification.get("canonical_order_id") or order.get("order_code") or order.get("sc_order") or "")
    ).upper()
    product = normalize_text(str(order.get("product") or "")).upper()
    crm_type = normalize_text(str(order.get("crm_type") or "")).upper()
    return canonical.startswith("AO") and product == "INDIHOME" and crm_type == "CREATE"


def evaluate_ao_indihome_create_completeness(order: dict[str, Any]) -> dict[str, Any]:
    """Validate fields required before an AO INDIHOME CREATE is distributed."""
    placeholder_values = {"", "-", "NONE", "NULL", "NAN", "N/A", "TIDAK ADA"}

    def clean(key: str) -> str:
        return normalize_text(str(order.get(key) or "")).strip()

    def usable_text(key: str, minimum: int = 1) -> bool:
        value = clean(key)
        return (
            len(value) >= minimum
            and value.upper() not in placeholder_values
            and not any(marker in value for marker in ("*", "＊", "✱", "•", "●"))
        )

    odp = clean("odp")
    package_name = clean("package_name")
    phone_digits = re.sub(r"\D", "", clean("contact_phone"))
    latitude = clean("latitude")
    longitude = clean("longitude")
    coordinates_valid = False
    try:
        lat_value = float(latitude)
        lon_value = float(longitude)
        coordinates_valid = (
            -90 <= lat_value <= 90
            and -180 <= lon_value <= 180
            and not (lat_value == 0 and lon_value == 0)
        )
    except (TypeError, ValueError):
        pass

    checks = {
        "ODP": bool(odp.upper().startswith("ODP-") and usable_text("odp")),
        "Koordinat": coordinates_valid,
        "Paket": bool(
            package_name.upper() not in placeholder_values
            and not package_name.upper().startswith("FAILED")
            and usable_text("package_name")
        ),
        "Nama pelanggan": usable_text("customer_name", 3),
        "Nomor kontak": bool(9 <= len(phone_digits) <= 15 and usable_text("contact_phone")
                             and re.fullmatch(r"\+?[0-9 ()-]+", clean("contact_phone"))),
        "Alamat": usable_text("customer_address", 10),
    }
    missing_fields = [label for label, valid in checks.items() if not valid]
    return {"complete": not missing_fields, "checks": checks, "missing_fields": missing_fields}


def evaluate_work_order_dispatch_completeness(notification: dict[str, Any], order: dict[str, Any]) -> dict[str, Any]:
    """Require readable customer data for every category, including missing CRM type."""
    checks = evaluate_ao_indihome_create_completeness(order)["checks"]
    canonical = str(notification.get("canonical_order_id") or order.get("order_code") or order.get("sc_order") or "").strip().upper()
    product = str(order.get("product") or "").strip().upper()
    crm = str(order.get("crm_type") or "").strip().upper()
    # Missing classification must not bypass the stricter AO requirements.
    full_checks = canonical.startswith("AO") and product in {"", "-", "INDIHOME"} and crm in {"", "-", "CREATE"}
    if not full_checks:
        checks = {label: valid for label, valid in checks.items() if label in {"Nama pelanggan", "Nomor kontak", "Alamat"}}
        for key, label in (("odp", "ODP"), ("package_name", "Paket"), ("latitude", "Koordinat"), ("longitude", "Koordinat")):
            if any(marker in str(order.get(key) or "") for marker in ("*", "＊", "✱", "•", "●")):
                checks[label] = False
    missing = [label for label, valid in checks.items() if not valid]
    return {"complete": not missing, "checks": checks, "missing_fields": missing}


def build_incomplete_order_message(
    notification: dict[str, Any], order: dict[str, Any], missing_fields: list[str]
) -> str:
    canonical_ao = str(notification.get("canonical_order_id") or order.get("order_code") or "-").strip()
    lines = [
        "⚠️ <b>ORDER BARU · DATA BELUM LENGKAP</b>",
        f"<b>Produk / CRM</b> : {escape(_work_order_value(order, 'product'))} · {escape(_work_order_value(order, 'crm_type'))}",
        "",
        f"<b>AO</b>       : <code>{escape(canonical_ao)}</code>",
        f"<b>WONUM</b>    : <code>{escape(_work_order_value(order, 'wonum'))}</code>",
        f"<b>Date Created</b> : {escape(_work_order_value(order, 'order_date_display'))}",
        f"<b>Status</b>   : {escape(_work_order_value(order, 'kpro_status', 'STARTWORK'))}",
        f"<b>Service Area</b> : {escape(_work_order_value(order, 'service_area'))}",
        f"<b>STO</b>          : {escape(_work_order_value(order, 'sto2', _work_order_value(order, 'workzone')))}",
        "",
        "<b>MENUNGGU DATA</b>",
        *[f"❌ {escape(field)}" for field in missing_fields],
        "",
        "Order belum diteruskan ke Fachry, Alrasyid, atau grup.",
        "Sistem mengecek ulang otomatis setelah sinkronisasi data berikutnya.",
    ]
    return "\n".join(lines)


def build_full_work_order_lines(order: dict[str, Any], canonical_ao: str = "") -> list[str]:
    """Render all order facts in one compact Telegram monotype block."""
    ao = canonical_ao or _work_order_value(order, "order_code", _work_order_value(order, "sc_order"))
    rows = [
        ("📋 IDENTITAS ORDER", ""),
        ("WONUM", _work_order_value(order, "wonum")),
        ("SC Order", ao),
        ("OSS Order ID", _work_order_value(order, "oss_order_id")),
        ("Service No", _work_order_value(order, "service_no_display")),
        ("Homepass ID", _work_order_value(order, "homepass_id")),
        ("", ""),
        ("📍 LOKASI PEKERJAAN", ""),
        ("Service Area", _work_order_value(order, "service_area")),
        ("Workzone / STO", _work_order_value(order, "workzone", _work_order_value(order, "sto2"))),
        ("Area", _work_order_value(order, "area")),
        ("Sector", _work_order_value(order, "sector")),
        ("ODP", _work_order_value(order, "odp")),
        ("Koordinat", _work_order_value(order, "coordinates")),
        ("", ""),
        ("👤 DATA PELANGGAN", ""),
        ("Nama", _work_order_value(order, "customer_name")),
        ("Kontak", _work_order_value(order, "contact_phone")),
        ("Alamat", _work_order_value(order, "customer_address")),
        ("", ""),
        ("📦 DETAIL PEKERJAAN", ""),
        ("Order Date", _work_order_value(order, "order_date_display")),
        ("Booking Date", _work_order_value(order, "booking_date_display")),
        ("Status", _work_order_value(order, "kpro_status", "STARTWORK")),
        ("CRM Type", _work_order_value(order, "crm_type")),
        ("Product", _work_order_value(order, "product")),
        ("Paket", _work_order_value(order, "package_name")),
        ("Description", _work_order_value(order, "description")),
        ("Aktivitas", _work_order_value(order, "activity")),
    ]
    lines = ["📋 <b>DETAIL ORDER</b>", _work_order_monotype_block(rows, width=16)]
    if order.get("maps_url"):
        lines.append(f'🗺️ <a href="{escape(str(order["maps_url"]))}">Buka lokasi di Google Maps</a>')
    return lines


def build_new_order_admin_message(
    notification: dict[str, Any], order: dict[str, Any]
) -> str:
    canonical_ao = str(notification.get("canonical_order_id") or order.get("order_code") or "-").strip()
    lines = ["🆕 <b>ORDER BARU · STARTWORK</b>", "", *build_full_work_order_lines(order, canonical_ao)]
    if notification.get("assignment_id"):
        username = str(notification.get("main_technician_username") or "").strip().lstrip("@")
        partner_username = str(notification.get("partner_technician_username") or "").strip().lstrip("@")
        assignment_rows = [
            ("Teknisi", str(notification.get("main_technician_name") or "-")),
            ("NIK", str(notification.get("main_technician_nik") or "-")),
        ]
        if notification.get("partner_technician_name"):
            assignment_rows.extend(
                [
                    ("Partner", str(notification.get("partner_technician_name") or "-")),
                    ("NIK Partner", str(notification.get("partner_technician_nik") or "-")),
                ]
            )
        assignment_rows.append(
            ("Oleh", str(notification.get("assigned_by_name") or notification.get("assigned_by") or "-"))
        )
        lines.extend(
            [
                "",
                "✅ <b>SUDAH DI-ASSIGN</b>",
                _work_order_monotype_block(assignment_rows, width=11),
            ]
        )
        lines.append(f"Telegram : @{escape(username)}" if username else "Telegram : -")
        if notification.get("partner_technician_name"):
            lines.append(
                f"Partner  : @{escape(partner_username)}" if partner_username else "Partner  : -"
            )
        from assignment_message import assignment_instruction_lines
        lines.extend(assignment_instruction_lines(notification))
    else:
        lines.extend(["", "Klik <b>Assign Teknisi</b> untuk meneruskan order."])
    return "\n".join(lines)


def build_bot_assignment_message(assignment: dict[str, Any]) -> str:
    username = str(assignment.get("main_technician_username") or "").strip().lstrip("@")
    partner_username = str(assignment.get("partner_technician_username") or "").strip().lstrip("@")
    lines = [
        "🆕 <b>WO BARU DITUGASKAN</b>",
        "",
        "👷 <b>TEKNISI</b>",
        f"Nama: {escape(str(assignment.get('main_technician_name') or '-'))}",
        f"NIK: {escape(str(assignment.get('main_technician_nik') or '-'))}",
        f"Telegram: @{escape(username)}" if username else "Telegram: -",
    ]
    if assignment.get("partner_technician_name"):
        lines.extend([
            f"Partner: {escape(str(assignment.get('partner_technician_name') or '-'))}",
            f"Telegram partner: @{escape(partner_username)}" if partner_username else "Telegram partner: -",
        ])
    from assignment_message import assignment_instruction_lines
    lines.extend(assignment_instruction_lines(assignment))
    lines.extend(["", *build_full_work_order_lines(assignment), "", "WO otomatis diterima saat ditugaskan. Perbarui kondisi melalui tombol di bawah."])
    return "\n".join(lines)


def build_bot_assignment_keyboard(assignment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🔄 Reassign", callback_data=f"wo:reassign:{assignment_id}")],
            [InlineKeyboardButton("📝 Progress", callback_data=f"wo:update:{assignment_id}:PROGRESS")],
            [InlineKeyboardButton("⚠️ Kendala", callback_data=f"wo:update:{assignment_id}:BLOCKED"),
             InlineKeyboardButton("✅ DONE AHR", callback_data=f"wo:update:{assignment_id}:AHR_DONE")],
        ]
    )


async def update_new_order_admin_messages(bot: Any, notification_id: int) -> None:
    notification = await asyncio.to_thread(postgres_store.get_work_order_new_notification, notification_id)
    if not notification:
        return
    order = await asyncio.to_thread(postgres_store.get_work_order_detail, int(notification["work_order_id"]))
    if not order:
        return
    message = build_new_order_admin_message(notification, order)
    keyboard = (
        build_bot_assignment_keyboard(int(notification["assignment_id"]))
        if notification.get("assignment_id")
        else build_new_order_admin_keyboard(notification_id, int(notification["work_order_id"]))
    )
    deliveries = await asyncio.to_thread(postgres_store.fetch_work_order_notification_deliveries, notification_id)
    for delivery in deliveries:
        if delivery.get("delivery_status") != "SENT" or not delivery.get("telegram_message_id"):
            continue
        try:
            await bot.edit_message_text(
                chat_id=delivery["chat_id"], message_id=int(delivery["telegram_message_id"]),
                text=message, parse_mode="HTML", reply_markup=keyboard, disable_web_page_preview=True,
            )
        except TelegramError:
            logger.warning("Gagal memperbarui pesan admin WO %s", notification_id, exc_info=True)


async def send_or_update_incomplete_order_warning(
    context: ContextTypes.DEFAULT_TYPE,
    notification: dict[str, Any],
    order: dict[str, Any],
    missing_fields: list[str],
) -> tuple[int, str]:
    """Keep one Owner message current while KPRO/BIMA fields are incomplete."""
    notification_id = int(notification["id"])
    owner_chat_id = normalize_text(str(OWNER_CHAT_ID or ""))
    if not owner_chat_id:
        return 0, "OWNER_CHAT_ID belum diatur"
    message = build_incomplete_order_message(notification, order, missing_fields)
    keyboard = build_incomplete_order_keyboard(notification_id, int(notification["work_order_id"]))
    deliveries = await asyncio.to_thread(postgres_store.fetch_work_order_notification_deliveries, notification_id)
    existing = next(
        (
            item for item in deliveries
            if item.get("destination_type") == "PERSONAL"
            and str(item.get("chat_id")) == owner_chat_id
            and item.get("delivery_status") == "SENT"
            and item.get("telegram_message_id")
        ),
        None,
    )
    if existing:
        try:
            await context.bot.edit_message_text(
                chat_id=owner_chat_id,
                message_id=int(existing["telegram_message_id"]),
                text=message,
                parse_mode="HTML",
                reply_markup=keyboard,
                disable_web_page_preview=True,
            )
            return 1, ""
        except TelegramError as exc:
            if "message is not modified" in str(exc).casefold():
                return 1, ""
            logger.warning("Gagal mengedit peringatan data WO %s; kirim pengganti", notification_id)
    try:
        sent = await context.bot.send_message(
            chat_id=owner_chat_id,
            text=message,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_web_page_preview=True,
        )
        await asyncio.to_thread(
            postgres_store.record_work_order_notification_delivery,
            notification_id,
            destination_type="PERSONAL",
            destination_label="Owner · menunggu data",
            chat_id=owner_chat_id,
            telegram_message_id=int(sent.message_id),
            delivery_status="SENT",
        )
        return 1, ""
    except TelegramError as exc:
        error_text = f"Owner: {str(exc)[:180]}"
        await asyncio.to_thread(
            postgres_store.record_work_order_notification_delivery,
            notification_id,
            destination_type="PERSONAL",
            destination_label="Owner · menunggu data",
            chat_id=owner_chat_id,
            delivery_status="ERROR",
            error_detail=error_text,
        )
        return 0, error_text


async def promote_owner_warning_to_complete_order(
    context: ContextTypes.DEFAULT_TYPE,
    notification: dict[str, Any],
    order: dict[str, Any],
) -> None:
    """Replace the Owner warning in place so completion never causes a duplicate Owner message."""
    owner_chat_id = normalize_text(str(OWNER_CHAT_ID or ""))
    if not owner_chat_id:
        return
    notification_id = int(notification["id"])
    deliveries = await asyncio.to_thread(postgres_store.fetch_work_order_notification_deliveries, notification_id)
    existing = next(
        (
            item for item in deliveries
            if item.get("destination_type") == "PERSONAL"
            and str(item.get("chat_id")) == owner_chat_id
            and item.get("delivery_status") == "SENT"
            and item.get("telegram_message_id")
            and "menunggu data" in str(item.get("destination_label") or "").casefold()
        ),
        None,
    )
    if not existing:
        return
    message = build_new_order_admin_message(notification, order)
    keyboard = (build_bot_assignment_keyboard(int(notification["assignment_id"]))
        if notification.get("assignment_id") else build_new_order_admin_keyboard(notification_id, int(notification["work_order_id"])))
    try:
        await context.bot.edit_message_text(
            chat_id=owner_chat_id,
            message_id=int(existing["telegram_message_id"]),
            text=message,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_web_page_preview=True,
        )
    except TelegramError:
        # Pesan lama mungkin sudah dihapus. Kirim pengganti dan perbarui delivery yang sama.
        sent = await context.bot.send_message(
            chat_id=owner_chat_id,
            text=message,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_web_page_preview=True,
        )
        message_id = int(sent.message_id)
    else:
        message_id = int(existing["telegram_message_id"])
    await asyncio.to_thread(
        postgres_store.record_work_order_notification_delivery,
        notification_id,
        destination_type="PERSONAL",
        destination_label="Owner",
        chat_id=owner_chat_id,
        telegram_message_id=message_id,
        delivery_status="SENT",
    )


async def send_assigned_order_to_group(
    context: ContextTypes.DEFAULT_TYPE, notification_id: int
) -> tuple[bool, str]:
    """Publish an order to its STO topic only after the admin assignment is stored."""
    settings = await asyncio.to_thread(postgres_store.get_work_order_notification_settings)
    if not bool(settings.get("group_enabled")):
        return False, "Pengiriman grup dinonaktifkan"
    notification = await asyncio.to_thread(
        postgres_store.get_work_order_new_notification, int(notification_id)
    )
    if not notification or not notification.get("assignment_id"):
        return False, "Assignment belum tersimpan"
    order = await asyncio.to_thread(
        postgres_store.get_work_order_detail, int(notification["work_order_id"])
    )
    if not order:
        return False, "Detail work order tidak ditemukan"
    thread_id, topic_label = route_work_order_topic(order)
    group_chat_id = dedicated_work_order_group(order) or WORK_ORDER_NEW_GROUP_CHAT_ID
    if dedicated_work_order_group(order):
        thread_id, topic_label = None, "WO KKP & PPS"
    if not group_chat_id or (thread_id is None and not dedicated_work_order_group(order)):
        return False, "Routing topik STO/Area belum tersedia"

    message = build_new_order_admin_message(notification, order)
    reassign_markup = build_bot_assignment_keyboard(int(notification["assignment_id"])) if notification.get("assignment_id") else None
    deliveries = await asyncio.to_thread(
        postgres_store.fetch_work_order_notification_deliveries, int(notification_id)
    )
    existing = next(
        (
            item for item in deliveries
            if item.get("destination_type") == "GROUP_TOPIC"
            and str(item.get("chat_id")) == str(group_chat_id)
            and int(item.get("message_thread_id") or 0) == int(thread_id or 0)
            and item.get("delivery_status") == "SENT"
            and item.get("telegram_message_id")
        ),
        None,
    )
    try:
        if existing:
            try:
                await context.bot.edit_message_text(
                    chat_id=group_chat_id,
                    message_id=int(existing["telegram_message_id"]),
                    text=message,
                    parse_mode="HTML",
                    reply_markup=reassign_markup,
                    disable_web_page_preview=True,
                )
                message_id = int(existing["telegram_message_id"])
            except TelegramError as exc:
                if "message is not modified" in str(exc).casefold():
                    message_id = int(existing["telegram_message_id"])
                else:
                    sent = await context.bot.send_message(
                        chat_id=group_chat_id,
                        message_thread_id=thread_id,
                        text=message,
                        parse_mode="HTML",
                        reply_markup=reassign_markup,
                        disable_web_page_preview=True,
                    )
                    message_id = int(sent.message_id)
        else:
            sent = await context.bot.send_message(
                chat_id=group_chat_id,
                message_thread_id=thread_id,
                text=message,
                parse_mode="HTML",
                reply_markup=reassign_markup,
                disable_web_page_preview=True,
            )
            message_id = int(sent.message_id)
        await asyncio.to_thread(
            postgres_store.record_work_order_notification_delivery,
            int(notification_id),
            destination_type="GROUP_TOPIC",
            destination_label=topic_label,
            chat_id=str(group_chat_id),
            message_thread_id=thread_id,
            telegram_message_id=message_id,
            delivery_status="SENT",
        )
        return True, topic_label
    except Exception as exc:
        error_text = f"{topic_label}: {str(exc)[:180]}"
        await asyncio.to_thread(
            postgres_store.record_work_order_notification_delivery,
            int(notification_id),
            destination_type="GROUP_TOPIC",
            destination_label=topic_label,
            chat_id=str(group_chat_id),
            message_thread_id=thread_id,
            delivery_status="ERROR",
            error_detail=error_text,
        )
        return False, error_text


async def send_new_work_order_notifications(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not WORK_ORDER_NEW_NOTIFICATION_ENABLED or postgres_store is None or not db_write_available():
        return
    try:
        await asyncio.to_thread(postgres_store.discover_new_startwork_notifications)
        notifications = await asyncio.to_thread(postgres_store.claim_pending_new_order_notifications, 10)
        settings = await asyncio.to_thread(postgres_store.get_work_order_notification_settings)
    except Exception as exc:
        mark_db_write_error(exc, "discovery notifikasi order baru")
        return

    for notification in notifications:
        try:
            await _deliver_new_work_order_notifications(context, [notification], settings)
        except Exception as exc:
            logger.exception("Notifikasi order %s gagal; lanjut ke order berikutnya", notification["id"])
            try:
                await asyncio.to_thread(postgres_store.finish_work_order_new_notification,
                    int(notification["id"]), error_detail=f"Proses notifikasi gagal: {str(exc)[:500]}")
            except Exception:
                logger.exception("Gagal mencatat kegagalan notifikasi %s", notification["id"])


async def _deliver_new_work_order_notifications(
    context: ContextTypes.DEFAULT_TYPE, notifications: list[dict[str, Any]], settings: dict[str, Any],
) -> None:
    for notification in notifications:
        notification_id = int(notification["id"])
        if not await asyncio.to_thread(postgres_store.new_order_notification_delivery_eligible, notification_id):
            await asyncio.to_thread(postgres_store.finish_work_order_new_notification,
                notification_id, suppressed=True, error_detail="Order bukan STARTWORK atau termasuk antrean sebelum reset")
            continue
        personal_enabled = bool(settings.get("personal_enabled"))
        group_enabled = bool(settings.get("group_enabled"))
        if not personal_enabled and not group_enabled:
            await asyncio.to_thread(
                postgres_store.finish_work_order_new_notification,
                notification_id, suppressed=True,
            )
            continue
        order = await asyncio.to_thread(postgres_store.get_work_order_detail, int(notification["work_order_id"]))
        if not order:
            await asyncio.to_thread(
                postgres_store.finish_work_order_new_notification,
                notification_id, error_detail="Detail work order tidak ditemukan",
            )
            continue
        await promote_owner_warning_to_complete_order(context, notification, order)
        message = build_new_order_admin_message(notification, order)
        keyboard = (build_bot_assignment_keyboard(int(notification["assignment_id"]))
        if notification.get("assignment_id") else build_new_order_admin_keyboard(notification_id, int(notification["work_order_id"])))
        deliveries = await asyncio.to_thread(postgres_store.fetch_work_order_notification_deliveries, notification_id)
        sent_keys = {
            (str(item.get("destination_type")), str(item.get("chat_id")), int(item.get("message_thread_id") or 0))
            for item in deliveries if item.get("delivery_status") == "SENT"
        }
        destinations: list[tuple[str, str, str, int | None]] = []
        if personal_enabled:
            destinations.extend(("PERSONAL", label, chat_id, None) for chat_id, label in build_work_order_personal_destinations(order))
        dedicated_group = dedicated_work_order_group(order)
        if group_enabled and dedicated_group:
            destinations.append(("GROUP_TOPIC", "WO KKP & PPS", dedicated_group, None))
        if not destinations:
            await asyncio.to_thread(
                postgres_store.finish_work_order_new_notification,
                notification_id, suppressed=True,
            )
            continue

        errors: list[str] = []
        for destination_type, label, chat_id, thread_id in destinations:
            key = (destination_type, str(chat_id), int(thread_id or 0))
            if key in sent_keys:
                continue
            try:
                kwargs: dict[str, Any] = {
                    "chat_id": chat_id, "text": message, "parse_mode": "HTML",
                    "reply_markup": keyboard, "disable_web_page_preview": True,
                }
                if thread_id is not None:
                    kwargs["message_thread_id"] = int(thread_id)
                sent = await context.bot.send_message(**kwargs)
                await asyncio.to_thread(
                    postgres_store.record_work_order_notification_delivery,
                    notification_id, destination_type=destination_type, destination_label=label,
                    chat_id=str(chat_id), message_thread_id=thread_id,
                    telegram_message_id=int(sent.message_id), delivery_status="SENT",
                )
                sent_keys.add(key)
            except Exception as exc:
                error_text = f"{label}: {str(exc)[:180]}"
                errors.append(error_text)
                await asyncio.to_thread(
                    postgres_store.record_work_order_notification_delivery,
                    notification_id, destination_type=destination_type, destination_label=label,
                    chat_id=str(chat_id), message_thread_id=thread_id,
                    delivery_status="ERROR", error_detail=error_text,
                )
        await asyncio.to_thread(
            postgres_store.finish_work_order_new_notification,
            notification_id, sent_count=len(sent_keys), error_detail=" | ".join(errors),
        )


def build_work_order_notification_settings_message(settings: dict[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    personal = bool(settings.get("personal_enabled"))
    group = bool(settings.get("group_enabled"))
    text = (
        "⚙️ <b>NOTIFIKASI ORDER BARU</b>\n\n"
        f"Personal Palangkaraya (Owner/Fachry/Alrasyid) : {'✅ AKTIF' if personal else '⛔ NONAKTIF'}\n"
        "Personal Muara Teweh: Owner saja\n"
        f"Grup setelah admin assign : {'✅ AKTIF' if group else '⛔ NONAKTIF'}\n\n"
        "AO yang masuk ketika kedua tujuan nonaktif tetap ditandai sudah diproses dan tidak dikirim ulang."
    )
    keyboard = InlineKeyboardMarkup(
        [[InlineKeyboardButton(f"Personal {'ON' if personal else 'OFF'}", callback_data="wo:notif:toggle:personal"),
          InlineKeyboardButton(f"Grup {'ON' if group else 'OFF'}", callback_data="wo:notif:toggle:group")]]
    )
    return text, keyboard


async def work_order_notification_settings_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return
    settings = await asyncio.to_thread(postgres_store.get_work_order_notification_settings)
    text, keyboard = build_work_order_notification_settings_message(settings)
    await update.message.reply_text(text, parse_mode="HTML", reply_markup=keyboard)


async def work_order_notification_settings_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None:
        return
    if not is_owner_user(update):
        await query.answer("Khusus owner", show_alert=True)
        return
    await query.answer()
    field = str(query.data or "").rsplit(":", 1)[-1]
    settings = await asyncio.to_thread(postgres_store.get_work_order_notification_settings)
    kwargs: dict[str, Any] = {"updated_by": update.effective_user.full_name if update.effective_user else "OWNER"}
    if field == "personal":
        kwargs["personal_enabled"] = not bool(settings.get("personal_enabled"))
    elif field == "group":
        kwargs["group_enabled"] = not bool(settings.get("group_enabled"))
    else:
        return
    settings = await asyncio.to_thread(postgres_store.update_work_order_notification_settings, **kwargs)
    text, keyboard = build_work_order_notification_settings_message(settings)
    await query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard)


async def work_order_incomplete_recheck_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if query is None:
        return
    if not is_owner_user(update):
        await query.answer("Khusus owner", show_alert=True)
        return
    notification_id_text = str(query.data or "").rsplit(":", 1)[-1]
    if not notification_id_text.isdigit():
        await query.answer("Notifikasi tidak valid", show_alert=True)
        return
    requeued = await asyncio.to_thread(
        postgres_store.requeue_work_order_notification, int(notification_id_text)
    )
    if not requeued:
        await query.answer("Order sudah diproses atau sedang diperiksa", show_alert=True)
        return
    await query.answer("Data diperiksa ulang")
    await send_new_work_order_notifications(context)


async def work_order_admin_assign_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query is None:
        return ConversationHandler.END
    if not is_work_order_admin_user(update):
        await query.answer("Anda bukan admin assignment order", show_alert=True)
        return ConversationHandler.END
    await query.answer()
    notification_id_text = str(query.data or "").rsplit(":", 1)[-1]
    if not notification_id_text.isdigit():
        return ConversationHandler.END
    notification = await asyncio.to_thread(postgres_store.get_work_order_new_notification, int(notification_id_text))
    if not notification:
        await query.message.reply_text("❌ Notifikasi order tidak ditemukan.")
        return ConversationHandler.END
    if notification.get("assignment_id"):
        await query.message.reply_text(
            f"✅ Order sudah di-assign ke {escape(str(notification.get('main_technician_name') or '-'))}."
        )
        return ConversationHandler.END
    order = await asyncio.to_thread(postgres_store.get_work_order_detail, int(notification["work_order_id"]))
    if not order:
        await query.message.reply_text("❌ Detail work order tidak ditemukan.")
        return ConversationHandler.END
    technicians = await asyncio.to_thread(postgres_store.fetch_active_technicians)
    candidates = filter_work_order_assignment_technicians(order, technicians)
    if not candidates:
        candidates = [item for item in technicians if item.get("active") is True and not item.get("archived_at")]
    if not candidates:
        await query.message.reply_text("❌ Master Data tidak memiliki teknisi aktif yang dapat dipilih.")
        return ConversationHandler.END
    exact_sto_count = sum(
        1
        for item in candidates
        if normalize_text(str(order.get("sto2") or order.get("workzone") or "")).upper()
        in _technician_sto_values(item)
    )
    scope_note = (
        f"{len(candidates)} teknisi sesuai cakupan"
        if exact_sto_count
        else f"{len(candidates)} teknisi aktif · belum ada kecocokan STO"
    )
    context.user_data["pending_new_order_assignment"] = {
        "notification_id": int(notification_id_text),
        "work_order_id": int(notification["work_order_id"]),
        "candidate_ids": [
            int(item["id"])
            for item in technicians
            if item.get("active") is True and not item.get("archived_at")
        ],
        "picker_candidate_ids": [int(item["id"]) for item in candidates],
    }
    await query.message.reply_text(
        f"👷 <b>PILIH TEKNISI</b>\n"
        f"WO: <code>{escape(str(order.get('wonum') or '-'))}</code>\n"
        f"STO: <b>{escape(str(order.get('sto2') or '-'))}</b> · {scope_note}",
        parse_mode="HTML",
        reply_markup=build_work_order_technician_picker(int(notification_id_text), candidates, 0),
    )
    return STATE_WO_ADMIN_ASSIGN_SEARCH


def _technician_sto_values(technician: dict[str, Any]) -> set[str]:
    return {
        value
        for value in re.split(r"[,;/|\s]+", normalize_text(str(technician.get("sto") or "")).upper())
        if value
    }


def filter_work_order_assignment_technicians(
    order: dict[str, Any], technicians: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    active = [item for item in technicians if item.get("active") is True and not item.get("archived_at")]
    order_sto = normalize_text(str(order.get("sto2") or order.get("workzone") or "")).upper()
    sto_matches = [item for item in active if order_sto and order_sto in _technician_sto_values(item)]
    if sto_matches:
        candidates = sto_matches
    else:
        order_is_mtw = is_muara_teweh_order(order)
        candidates = [
            item for item in active
            if is_muara_teweh_order(item) == order_is_mtw
        ]
    return sorted(
        candidates,
        key=lambda item: (normalize_text(str(item.get("full_name") or "")).upper(), str(item.get("nik") or "")),
    )


def build_work_order_technician_picker(
    notification_id: int,
    technicians: list[dict[str, Any]],
    page: int,
    *,
    selection_mode: str = "main",
) -> InlineKeyboardMarkup:
    partner_mode = selection_mode == "partner"
    select_callback = "wo:newpartner" if partner_mode else "wo:newtech"
    page_count = max(1, (len(technicians) + WORK_ORDER_TECHNICIAN_PAGE_SIZE - 1) // WORK_ORDER_TECHNICIAN_PAGE_SIZE)
    safe_page = max(0, min(int(page), page_count - 1))
    start = safe_page * WORK_ORDER_TECHNICIAN_PAGE_SIZE
    current = technicians[start:start + WORK_ORDER_TECHNICIAN_PAGE_SIZE]
    rows = [
        [InlineKeyboardButton(
            f"{str(item.get('full_name') or '-')[:30]} · {item.get('nik') or '-'}",
            callback_data=f"{select_callback}:{int(notification_id)}:{int(item['id'])}",
        )]
        for item in current
    ]
    if partner_mode and safe_page == 0:
        rows.insert(
            0,
            [InlineKeyboardButton("👤 Solo · tanpa partner", callback_data=f"wo:newpartner:{notification_id}:0")],
        )
    navigation: list[InlineKeyboardButton] = []
    if safe_page > 0:
        navigation.append(InlineKeyboardButton("◀️", callback_data=f"wo:newpage:{notification_id}:{safe_page - 1}"))
    navigation.append(InlineKeyboardButton(f"{safe_page + 1}/{page_count}", callback_data="wo:newnoop"))
    if safe_page + 1 < page_count:
        navigation.append(InlineKeyboardButton("▶️", callback_data=f"wo:newpage:{notification_id}:{safe_page + 1}"))
    rows.append(navigation)
    rows.append([InlineKeyboardButton("🔎 Cari nama / NIK", callback_data=f"wo:newsearch:{notification_id}")])
    return InlineKeyboardMarkup(rows)


async def work_order_admin_assign_page(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query is None or not is_work_order_admin_user(update):
        return ConversationHandler.END
    parts = str(query.data or "").split(":")
    if len(parts) != 4 or not parts[2].isdigit() or not parts[3].isdigit():
        await query.answer()
        return STATE_WO_ADMIN_ASSIGN_SEARCH
    pending = context.user_data.get("pending_new_order_assignment") or {}
    if int(parts[2]) != int(pending.get("notification_id") or 0):
        await query.answer("Sesi pemilihan sudah berakhir", show_alert=True)
        return ConversationHandler.END
    technicians = await asyncio.to_thread(postgres_store.fetch_active_technicians)
    candidate_ids = {int(value) for value in pending.get("picker_candidate_ids") or []}
    candidates = [item for item in technicians if int(item.get("id") or 0) in candidate_ids]
    selection_mode = str(pending.get("selection_mode") or "main")
    await query.answer()
    await query.edit_message_reply_markup(
        reply_markup=build_work_order_technician_picker(
            int(parts[2]), candidates, int(parts[3]), selection_mode=selection_mode
        )
    )
    return STATE_WO_ADMIN_ASSIGN_SEARCH


async def work_order_admin_assign_search_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query is None or not is_work_order_admin_user(update):
        return ConversationHandler.END
    await query.answer()
    await query.message.reply_text(
        "🔎 Ketik NIK, nama, atau username Telegram teknisi.\n"
        "Pencarian mencakup <b>seluruh teknisi aktif Branch</b>, termasuk teknisi dari STO/SA lain.",
        parse_mode="HTML",
    )
    return STATE_WO_ADMIN_ASSIGN_SEARCH


async def work_order_admin_assign_noop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.callback_query:
        await update.callback_query.answer()
    return STATE_WO_ADMIN_ASSIGN_SEARCH


async def work_order_admin_assign_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return ConversationHandler.END
    if not is_work_order_admin_user(update):
        await update.message.reply_text("⛔ Anda bukan admin assignment order.")
        return ConversationHandler.END
    pending = context.user_data.get("pending_new_order_assignment") or {}
    notification_id = pending.get("notification_id")
    if not notification_id:
        await update.message.reply_text("❌ Sesi assignment sudah berakhir. Klik kembali tombol Assign Teknisi.")
        return ConversationHandler.END
    search = normalize_text(str(update.message.text or "")).upper()
    technicians = await asyncio.to_thread(postgres_store.fetch_active_technicians)
    candidate_ids = {int(value) for value in pending.get("candidate_ids") or []}
    selected_main_id = int(pending.get("selected_main_technician_id") or 0)
    matches = [
        item for item in technicians
        if int(item.get("id") or 0) in candidate_ids
        and int(item.get("id") or 0) != selected_main_id
        and (
            search in normalize_text(str(item.get("full_name") or "")).upper()
            or search in normalize_text(str(item.get("nik") or "")).upper()
            or search in normalize_text(str(item.get("telegram_username") or "")).upper()
        )
    ][:10]
    if not matches:
        await update.message.reply_text("Tidak ditemukan di seluruh master teknisi aktif. Ketik nama/NIK lain atau /batal.")
        return STATE_WO_ADMIN_ASSIGN_SEARCH
    keyboard = InlineKeyboardMarkup(
        [[InlineKeyboardButton(
            f"{str(item.get('full_name') or '-')[:32]} · {item.get('nik') or '-'}",
            callback_data=(
                f"wo:newpartner:{int(notification_id)}:{int(item['id'])}"
                if pending.get("selection_mode") == "partner"
                else f"wo:newtech:{int(notification_id)}:{int(item['id'])}"
            ),
        )] for item in matches]
    )
    await update.message.reply_text(
        "Pilih partner / pendamping:" if pending.get("selection_mode") == "partner" else "Pilih teknisi:",
        reply_markup=keyboard,
    )
    return STATE_WO_ADMIN_ASSIGN_SEARCH


async def work_order_admin_assign_select(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query is None:
        return ConversationHandler.END
    if not is_work_order_admin_user(update):
        await query.answer("Anda bukan admin assignment order", show_alert=True)
        return ConversationHandler.END
    await query.answer("Teknisi utama dipilih")
    parts = str(query.data or "").split(":")
    if len(parts) != 4 or not parts[2].isdigit() or not parts[3].isdigit():
        return ConversationHandler.END
    notification_id, technician_id = int(parts[2]), int(parts[3])
    pending = context.user_data.get("pending_new_order_assignment") or {}
    candidate_ids = {int(value) for value in pending.get("candidate_ids") or []}
    if notification_id != int(pending.get("notification_id") or 0) or technician_id not in candidate_ids:
        await query.message.reply_text("❌ Pilihan teknisi tidak sesuai sesi assignment aktif.")
        return ConversationHandler.END
    notification = await asyncio.to_thread(
        postgres_store.get_work_order_new_notification, notification_id
    )
    order = (
        await asyncio.to_thread(
            postgres_store.get_work_order_detail, int(notification["work_order_id"])
        )
        if notification
        else None
    )
    if not notification or not order:
        await query.message.reply_text("❌ Detail notifikasi order tidak ditemukan.")
        return ConversationHandler.END
    technicians = await asyncio.to_thread(postgres_store.fetch_active_technicians)
    main_technician = next(
        (item for item in technicians if int(item.get("id") or 0) == technician_id), None
    )
    if not main_technician:
        await query.message.reply_text("❌ Teknisi utama tidak lagi tersedia atau sudah nonaktif.")
        return ConversationHandler.END
    picker_ids = {int(value) for value in pending.get("picker_candidate_ids") or []}
    partner_candidates = [
        item for item in technicians
        if int(item.get("id") or 0) in picker_ids and int(item.get("id") or 0) != technician_id
    ]
    if not partner_candidates:
        partner_candidates = [
            item for item in technicians
            if int(item.get("id") or 0) in candidate_ids and int(item.get("id") or 0) != technician_id
        ]
    pending["selected_main_technician_id"] = technician_id
    pending["selection_mode"] = "partner"
    pending["picker_candidate_ids"] = [int(item["id"]) for item in partner_candidates]
    context.user_data["pending_new_order_assignment"] = pending
    await query.message.reply_text(
        "👥 <b>PILIH PARTNER / PENDAMPING</b>\n"
        f"Teknisi utama: <b>{escape(str(main_technician.get('full_name') or '-'))}</b> "
        f"· {escape(str(main_technician.get('nik') or '-'))}\n"
        "Pilih partner, cari seluruh teknisi aktif Branch, atau gunakan <b>Solo</b>.",
        parse_mode="HTML",
        reply_markup=build_work_order_technician_picker(
            notification_id, partner_candidates, 0, selection_mode="partner"
        ),
    )
    return STATE_WO_ADMIN_ASSIGN_SEARCH


async def work_order_admin_assign_partner_select(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    if query is None:
        return ConversationHandler.END
    if not is_work_order_admin_user(update):
        await query.answer("Anda bukan admin assignment order", show_alert=True)
        return ConversationHandler.END
    parts = str(query.data or "").split(":")
    if len(parts) != 4 or not parts[2].isdigit() or not parts[3].isdigit():
        await query.answer("Pilihan partner tidak valid", show_alert=True)
        return ConversationHandler.END
    notification_id, partner_technician_id = int(parts[2]), int(parts[3])
    pending = context.user_data.get("pending_new_order_assignment") or {}
    technician_id = int(pending.get("selected_main_technician_id") or 0)
    candidate_ids = {int(value) for value in pending.get("candidate_ids") or []}
    if (
        notification_id != int(pending.get("notification_id") or 0)
        or not technician_id
        or technician_id not in candidate_ids
        or (partner_technician_id and partner_technician_id not in candidate_ids)
        or partner_technician_id == technician_id
    ):
        await query.answer("Sesi atau pilihan partner tidak valid", show_alert=True)
        return ConversationHandler.END
    await query.answer("Memproses assignment...")
    notification = await asyncio.to_thread(
        postgres_store.get_work_order_new_notification, notification_id
    )
    order = (
        await asyncio.to_thread(
            postgres_store.get_work_order_detail, int(notification["work_order_id"])
        )
        if notification
        else None
    )
    if not notification or not order:
        await query.message.reply_text("❌ Detail notifikasi order tidak ditemukan.")
        return ConversationHandler.END
    actor_name = update.effective_user.full_name if update.effective_user else "BOT ADMIN"
    try:
        result = await asyncio.to_thread(
            postgres_store.assign_work_order_notification,
            notification_id, technician_id=technician_id,
            partner_technician_id=partner_technician_id or None,
            assigned_by_chat_id=str(update.effective_user.id if update.effective_user else ""),
            assigned_by_name=actor_name,
        )
        assignment = result.get("assignment") or {}
        sent_names: list[str] = []
        tech_errors: list[str] = []
        if not result.get("already_assigned"):
            recipients = [
                (
                    str(assignment.get("main_technician_name") or "Teknisi utama"),
                    str(assignment.get("main_technician_chat_id") or "").strip(),
                )
            ]
            if assignment.get("partner_technician_name"):
                recipients.append(
                    (
                        str(assignment.get("partner_technician_name") or "Partner"),
                        str(assignment.get("partner_technician_chat_id") or "").strip(),
                    )
                )
            seen_chat_ids: set[str] = set()
            for recipient_name, tech_chat_id in recipients:
                if not tech_chat_id:
                    tech_errors.append(f"{recipient_name}: Chat ID belum tersedia")
                    continue
                if tech_chat_id in seen_chat_ids:
                    continue
                seen_chat_ids.add(tech_chat_id)
                try:
                    sent_message = await context.bot.send_message(
                        chat_id=tech_chat_id, text=build_bot_assignment_message(assignment),
                        parse_mode="HTML", reply_markup=build_bot_assignment_keyboard(int(assignment["id"])),
                        disable_web_page_preview=True,
                    )
                    from wo_live_messages import track_assignment_message
                    await asyncio.to_thread(track_assignment_message, assignment, tech_chat_id, sent_message.message_id)
                    from technician_location import send_prompt as send_location_prompt
                    await send_location_prompt(context.bot, postgres_store, assignment, tech_chat_id)
                    sent_names.append(recipient_name)
                except Exception as exc:
                    tech_errors.append(f"{recipient_name}: {str(exc)[:120]}")
            if sent_names:
                await asyncio.to_thread(
                    postgres_store.mark_work_order_assignment_sent, int(assignment["id"])
                )
        await update_new_order_admin_messages(context.bot, notification_id)
        group_sent, group_detail = await send_assigned_order_to_group(context, notification_id)
        context.user_data.pop("pending_new_order_assignment", None)
        group_note = ""
        if group_sent:
            group_note = f"\n📣 Dikirim ke grup topik {group_detail}."
        elif group_detail not in {
            "Pengiriman grup dinonaktifkan",
            "Routing topik STO/Area belum tersedia",
        }:
            group_note = f"\n⚠️ Pengiriman grup gagal: {group_detail}."
        if result.get("already_assigned"):
            await query.message.reply_text(
                f"ℹ️ Order sudah lebih dahulu di-assign ke {assignment.get('main_technician_name') or '-'}; tidak ditimpa."
                f"{group_note}"
            )
        elif sent_names and not tech_errors:
            partner_note = (
                f" + partner {assignment.get('partner_technician_name')} ({assignment.get('partner_technician_nik') or '-'})"
                if assignment.get("partner_technician_name")
                else " · Solo"
            )
            await query.message.reply_text(
                f"✅ Order di-assign dan dikirim ke {assignment.get('main_technician_name') or '-'} ({assignment.get('main_technician_nik') or '-'})"
                f"{partner_note}."
                f"{group_note}"
            )
        else:
            await query.message.reply_text(
                f"⚠️ Assignment tersimpan ke {assignment.get('main_technician_name') or '-'}, "
                f"tetapi pengiriman Telegram belum lengkap: {'; '.join(tech_errors) or 'tidak ada penerima yang berhasil'} ."
                f"{group_note}"
            )
    except Exception as exc:
        logger.exception("Assignment order baru via bot gagal", exc_info=exc)
        await query.message.reply_text(f"❌ Assignment gagal: {str(exc)[:200]}")
    return ConversationHandler.END


async def work_order_admin_assign_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("pending_new_order_assignment", None)
    if update.effective_message:
        await update.effective_message.reply_text("Assignment order dibatalkan.")
    return ConversationHandler.END


def build_work_order_update_status_label(status: str) -> str:
    mapping = {
        "ACCEPTED": "Diterima",
        "REJECTED": "Ditolak",
        "OTW": "OTW",
        "ON_SITE": "Tiba di Lokasi",
        "PROGRESS": "Progress",
        "AHR_DONE": "Done AHR",
        "QUEUE": "Antrian",
        "BLOCKED": "Kendala",
        "CONFIG": "Konfig",
        "PS": "PS",
    }
    return mapping.get(str(status or "").upper(), str(status or "").strip() or "-")


WORK_ORDER_UPDATE_NOTE = (
    "Mohon setiap teknisi memperbarui progres WO yang menjadi tanggung jawabnya "
    "melalui chat pribadi dengan bot atau tombol Update Progres pada masing-masing order. "
    "Pembaruan hanya dapat dilakukan oleh teknisi utama atau partner yang tercatat pada assignment aktif."
)


def build_work_order_report_keyboard(assignment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(
        "📝 Update Progres", callback_data=f"wo:menu:{int(assignment_id)}")]])


async def send_work_order_progress_report(
    bot, chat_id, rows, *, report_time, events_by_order=None, message_kwargs=None
):
    """Group all active orders by technician with one button per assignment."""
    from technician_progress_report import send_grouped_report
    return await send_grouped_report(
        bot, chat_id, rows, report_time=report_time, store=postgres_store,
        message_kwargs=message_kwargs,
    )


def partition_work_order_progress_topics(rows: list[dict[str, Any]]) -> tuple[dict[int, list[dict[str, Any]]], list[dict[str, Any]]]:
    topics: dict[int, list[dict[str, Any]]] = {}
    unrouted = []
    for row in rows:
        thread_id, _ = route_work_order_topic(row)
        if not thread_id or thread_id <= 0:
            unrouted.append(row)
            continue
        topics.setdefault(thread_id, []).append(row)
    return topics, unrouted


async def send_scheduled_work_order_progress_report(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send the current Palangkaraya WO position to the configured Telegram group."""
    if not WORK_ORDER_PROGRESS_REPORT_TARGET_CHAT_IDS:
        return
    try:
        result = await asyncio.to_thread(
            postgres_store.fetch_work_orders,
            service_area="SA PALANGKARAYA",
            limit=None,
        )
        rows = [
            row for row in result.get("rows", [])
            if str(row.get("sto2") or "").upper() in {"PLK", "PYM", "KRI", "KSO", "KKN"}
        ]
        report_time = datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M WIB")
        message_kwargs = {}
        if WORK_ORDER_PROGRESS_REPORT_MESSAGE_THREAD_ID > 1:
            message_kwargs["message_thread_id"] = WORK_ORDER_PROGRESS_REPORT_MESSAGE_THREAD_ID
        for chat_id in WORK_ORDER_PROGRESS_REPORT_TARGET_CHAT_IDS:
            await send_work_order_progress_report(
                context.bot, chat_id, rows, report_time=report_time,
                message_kwargs=message_kwargs,
            )
        await log_bot_usage(
            None,
            "WORK_ORDER_PROGRESS_REPORT",
            status="SUCCESS",
            detail=f"scheduled: {len(rows)} orders; configured group/topic",
            extra_payload={"chat_id": ",".join(WORK_ORDER_PROGRESS_REPORT_TARGET_CHAT_IDS)},
            bot=context.bot,
        )
    except Exception:
        logger.exception("Gagal mengirim laporan progres WO terjadwal")
        await log_bot_usage(
            None,
            "WORK_ORDER_PROGRESS_REPORT",
            status="ERROR",
            detail="scheduled delivery failed; see bot log",
            bot=context.bot,
        )


async def work_order_progress_report_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if (not update.effective_user or not update.effective_chat
            or update.effective_chat.type != 'private'
            or str(update.effective_user.id) != str(get_primary_owner_chat_id())):
        if update.effective_message:
            await update.effective_message.reply_text('Laporan ini hanya dapat diminta melalui chat pribadi owner.')
        return
    result = await asyncio.to_thread(postgres_store.fetch_work_orders, service_area='SA PALANGKARAYA', limit=None)
    rows = [r for r in result.get('rows', []) if str(r.get('sto2') or '').upper() in {'PLK', 'PYM', 'KRI', 'KSO', 'KKN'}]
    await update.effective_message.reply_text(f'Laporan progres SA Palangkaraya: {len(rows)} order belum PS. Seluruh order akan ditampilkan.')
    await send_work_order_progress_report(context.bot, update.effective_chat.id, rows,
        report_time=datetime.now(LOCAL_TIMEZONE).strftime('%d/%m/%Y %H:%M WIB'))


async def work_order_update_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query is None or update.effective_user is None:
        return ConversationHandler.END
    try:
        assignment = await asyncio.to_thread(
            postgres_store.authorize_work_order_update,
            int(str(query.data).split(":")[-1]), str(update.effective_user.id))
    except ValueError as exc:
        await query.answer(str(exc), show_alert=True)
        return ConversationHandler.END
    try:
        await context.bot.send_message(
            chat_id=update.effective_user.id,
            text=f"📝 Update WO {assignment.get('wonum') or '-'}\n{WORK_ORDER_UPDATE_NOTE}",
            reply_markup=build_bot_assignment_keyboard(int(assignment['id'])))
        await query.answer("Menu update dikirim ke chat pribadi bot.", show_alert=True)
    except TelegramError:
        await query.answer("Buka chat pribadi bot dan tekan Start, lalu klik Update Progres kembali.", show_alert=True)
    return ConversationHandler.END


async def work_order_update_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query is None:
        return ConversationHandler.END
    await query.answer()
    data = str(query.data or "")
    parts = data.split(":")
    if len(parts) != 4:
        if query.message:
            await query.message.reply_text("❌ Data update WO tidak valid.")
        return ConversationHandler.END
    _, _, assignment_id_text, status_code = parts
    if not assignment_id_text.isdigit():
        if query.message:
            await query.message.reply_text("❌ Assignment WO tidak valid.")
        return ConversationHandler.END
    if postgres_store is None or not postgres_store.is_write_enabled():
        if query.message:
            await query.message.reply_text("❌ Database belum siap untuk menyimpan update WO.")
        return ConversationHandler.END

    try:
        assignment = await asyncio.to_thread(
            postgres_store.authorize_work_order_update,
            int(assignment_id_text), str(update.effective_user.id if update.effective_user else ""))
    except ValueError as exc:
        if query.message:
            await query.message.reply_text(f"⚠️ {exc}")
        return ConversationHandler.END
    if status_code not in {"PROGRESS", "AHR_DONE", "BLOCKED"}:
        return ConversationHandler.END
    if not update.effective_chat or update.effective_chat.type != "private":
        try:
            await context.bot.send_message(
                chat_id=update.effective_user.id,
                text=f"📝 Update WO {assignment.get('wonum') or '-'}\nPilih update berikut, lalu tulis keterangannya di chat pribadi ini.",
                reply_markup=build_bot_assignment_keyboard(int(assignment_id_text)),
            )
            if query.message:
                await query.message.reply_text("Menu update WO sudah dikirim ke chat pribadi teknisi.")
        except TelegramError:
            if query.message:
                await query.message.reply_text("Buka chat pribadi bot dan tekan Start, lalu klik tombol update WO kembali.")
        return ConversationHandler.END
    if not assignment:
        if query.message:
            await query.message.reply_text("❌ Assignment WO tidak ditemukan.")
        return ConversationHandler.END

    if not assignment.get("active"):
        if query.message:
            await query.message.reply_text("🔓 Assignment sudah dilepas/diganti. Gunakan pesan assignment terbaru.")
        return ConversationHandler.END

    context.user_data["pending_work_order_update"] = {
        "assignment_id": int(assignment_id_text),
        "status_code": status_code.upper(),
        "wonum": assignment.get("wonum") or assignment.get("order_key") or "",
    }
    label = build_work_order_update_status_label(status_code)
    if query.message:
        await query.message.reply_text(
            f"📝 Update WO {assignment.get('wonum') or '-'}: {label}\n"
            "Balas dengan keterangan singkat. Contoh: proses penarikan kabel, akses lokasi terkendala, atau AHR selesai."
        )
    return STATE_WO_UPDATE_NOTE


async def work_order_update_note(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return ConversationHandler.END
    pending = context.user_data.get("pending_work_order_update") or {}
    assignment_id = pending.get("assignment_id")
    status_code = str(pending.get("status_code") or "").upper()
    note = str(update.message.text or "").strip()
    if not assignment_id or not status_code:
        await update.message.reply_text("❌ Tidak ada update WO yang sedang menunggu. Klik tombol update dari pesan WO.")
        return ConversationHandler.END
    if not note:
        await update.message.reply_text("⚠️ Keterangan tidak boleh kosong.")
        return STATE_WO_UPDATE_NOTE
    try:
        row = postgres_store.insert_work_order_update(
            int(assignment_id),
            status_code=status_code,
            note=note,
            telegram_chat_id=str(update.effective_chat.id if update.effective_chat else ""),
            telegram_message_id=str(update.message.message_id),
            telegram_user_id=str(update.effective_user.id if update.effective_user else ""),
            raw_payload={
                "telegram_user_id": str(update.effective_user.id if update.effective_user else ""),
                "telegram_username": str(update.effective_user.username if update.effective_user else ""),
            },
        )
        context.user_data.pop("pending_work_order_update", None)
        await update.message.reply_text(
            f"✅ Update WO tersimpan.\n"
            f"Status: {escape(str(row.get('status_label') or '-'))}\n"
            f"Catatan: {escape(note)}",
            parse_mode="HTML",
        )
    except ValueError as exc:
        context.user_data.pop("pending_work_order_update", None)
        await update.message.reply_text(f"⚠️ {exc}")
    except Exception as exc:
        logger.exception("Gagal menyimpan update WO", exc_info=exc)
        await update.message.reply_text("❌ Update WO gagal disimpan. Coba lagi sebentar.")
    return ConversationHandler.END


async def handle_error(
    update: object,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    logger.exception("Unhandled bot error", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message is not None:
        try:
            await update.effective_message.reply_text(
                "❌ Perintah gagal diproses karena ada error internal.\n"
                "Saya sudah catat errornya di log. Silakan coba lagi sebentar lagi atau gunakan /batal lalu ulangi perintah."
            )
        except Exception:
            logger.warning("Gagal mengirim pesan error ke user", exc_info=True)


def build_application() -> Application:
    from bot_menu import post_init as menu_post_init
    return (
        ApplicationBuilder()
        .token(TOKEN)
        .concurrent_updates(False)
        .post_init(menu_post_init)
        .build()
    )

def register_reminder_jobs(app: Application) -> None:
    if app.job_queue is None:
        logger.warning("Job queue tidak tersedia, reminder otomatis tidak aktif")
        return

    if WORK_ORDER_NEW_NOTIFICATION_ENABLED:
        app.job_queue.run_repeating(
            send_new_work_order_notifications,
            interval=WORK_ORDER_NEW_POLL_SECONDS,
            first=45,
            name="new_startwork_order_notifications",
        )

    from low_order_alerts import tick as low_order_alert_tick
    app.job_queue.run_repeating(low_order_alert_tick, interval=60, first=40, name="low_order_alert_0700_1800")

    from wo_live_messages import refresh_live_messages
    app.job_queue.run_repeating(
        refresh_live_messages, interval=60, first=25, name="refresh_live_wo_messages",
    )

    for hour in REKAP_SYNC_HOURS:
        app.job_queue.run_daily(
            sync_rekap_periodic,
            time=dt_time(hour=hour, minute=0, second=0, tzinfo=LOCAL_TIMEZONE),
            name=f"sync_rekap_{hour:02d}00",
        )

    if LOCAL_DOWNLOAD_CLEANUP_ENABLED or INTEGRATION_DATA_CLEANUP_ENABLED:
        cleanup_hour = min(LOCAL_DOWNLOAD_CLEANUP_HOUR, INTEGRATION_DATA_CLEANUP_HOUR)
        app.job_queue.run_daily(
            storage_cleanup_job,
            time=dt_time(hour=cleanup_hour, minute=20, second=0, tzinfo=LOCAL_TIMEZONE),
            name="storage_cleanup_daily",
        )

    if build_owner_chat_ids():
        for hour in APPROVAL_REMINDER_HOURS:
            app.job_queue.run_daily(
                send_owner_approval_reminder,
                time=dt_time(hour=hour, minute=0, second=0, tzinfo=LOCAL_TIMEZONE),
                name=f"owner_approval_reminder_{hour:02d}00",
            )

    if SESSION_WATCHDOG_ENABLED and build_session_watchdog_target_chat_ids():
        interval_seconds = max(SESSION_WATCHDOG_INTERVAL_MINUTES, 5) * 60
        app.job_queue.run_repeating(
            send_session_watchdog_alerts,
            interval=interval_seconds,
            first=120,
            name="session_watchdog",
        )

    if WFM_AUTO_DOWNLOAD_ENABLED and build_wfm_target_chat_ids():
        for hour, minute in bima_auto_download_slots():
            app.job_queue.run_daily(
                send_wfm_auto_download,
                time=dt_time(hour=hour, minute=minute, second=0, tzinfo=LOCAL_TIMEZONE),
                name=f"wfm_auto_download_{hour:02d}{minute:02d}",
                data={"bima_account": bima_scheduled_account(hour)},
                job_kwargs={"max_instances": 1, "coalesce": True, "misfire_grace_time": 60},
            )
        logger.info("Jadwal BIMA WIB: tiap jam 09:00-23:00; maksimal 5 unduhan berhasil per akun")
        if BIMA_KPRO_AUTO_CHAIN_ENABLED and KPRO_AUTO_UPDATE_ENABLED:
            for hour, minute in original_kpro_chain_slots():
                if (hour, minute) in bima_auto_download_slots():
                    continue  # Existing finally chain runs KPRO after scheduled BIMA.
                app.job_queue.run_daily(
                    send_kpro_without_bima_export,
                    time=dt_time(hour=hour, minute=minute, second=0, tzinfo=LOCAL_TIMEZONE),
                    name=f"kpro_preserved_cycle_{hour:02d}{minute:02d}",
                    job_kwargs={"max_instances": 1, "coalesce": True, "misfire_grace_time": 60},
                )
        if WFM_SESSION_KEEPALIVE_ENABLED:
            app.job_queue.run_repeating(
                keep_wfm_session_alive,
                interval=WFM_SESSION_KEEPALIVE_MINUTES * 60,
                first=180,
                name="wfm_session_keepalive",
            )

    if postgres_store is not None and postgres_store.is_write_enabled():
        from bima_hybrid import enabled as hybrid_enabled
        if hybrid_enabled():
            app.job_queue.run_repeating(process_bima_hybrid_job, interval=max(60,int(os.getenv("BIMA_INJECT_POLL_SECONDS","60"))), first=5,
                name="bima_hybrid_sync", job_kwargs={"max_instances":1,"coalesce":True,"misfire_grace_time":60})
        from kpro_n8n_sync import enabled as n8n_enabled
        if n8n_enabled():
            app.job_queue.run_repeating(process_kpro_n8n_jobs, interval=20, first=40,
                                        name="kpro_n8n_sync_queue")
            app.job_queue.run_repeating(check_kpro_n8n_session_job, interval=300, first=60,
                                        name="kpro_n8n_session_watchdog")
        app.job_queue.run_repeating(
            process_manual_wfm_sync_jobs,
            interval=20,
            first=20,
            name="wfm_manual_sync_queue",
        )
        if FFG_COMPLETION_REPORT_ENABLED and get_primary_owner_chat_id():
            app.job_queue.run_repeating(
                process_ffg_cycle_report_jobs,
                interval=20,
                first=30,
                name="ffg_cycle_report_queue",
            )
        app.job_queue.run_repeating(
            schedule_ffg_continuous_measurements,
            interval=60,
            first=20,
            name="ffg_continuous_scheduler",
        )
        if get_primary_owner_chat_id():
            app.job_queue.run_repeating(
                process_ffg_los_alert_jobs,
                interval=3,
                first=25,
                name="ffg_los_alert_queue",
            )

    if (
        KPRO_AUTO_UPDATE_ENABLED
        and not BIMA_KPRO_AUTO_CHAIN_ENABLED
        and (build_kpro_target_chat_ids() or KPRO_SYNC_TO_GSHEET)
    ):
        for hour in KPRO_AUTO_UPDATE_HOURS:
            for minute in (15, 45):
                app.job_queue.run_daily(
                    send_kpro_auto_update,
                    time=dt_time(hour=hour, minute=minute, second=0, tzinfo=LOCAL_TIMEZONE),
                    name=f"kpro_auto_update_{hour:02d}{minute:02d}",
                )

    if KPRO_ENDSTATED_BRANCH_DB_SYNC_ENABLED and KPRO_ENDSTATED_BRANCH_DB_PERIODIC_SYNC_ENABLED:
        app.job_queue.run_repeating(
            sync_kpro_endstated_branch_snapshot_job,
            interval=KPRO_ENDSTATED_BRANCH_DB_SYNC_INTERVAL_MINUTES * 60,
            first=KPRO_ENDSTATED_BRANCH_DB_SYNC_FIRST_SECONDS,
            name="kpro_endstated_branch_db_snapshot_sync",
        )

    if TACTICAL_AUTO_SUMMARY_ENABLED and TACTICAL_AUTO_SUMMARY_TARGET_CHAT_IDS:
        for hour in TACTICAL_AUTO_SUMMARY_HOURS:
            if hour < 0 or hour > 23:
                logger.warning("Jam auto Tactical dilewati karena tidak valid: %s", hour)
                continue
            app.job_queue.run_daily(
                send_tactical_auto_summary_all,
                time=dt_time(hour=hour, minute=0, second=0, tzinfo=LOCAL_TIMEZONE),
                name=f"tactical_auto_summary_all_{hour:02d}00",
            )

    if TACTICAL_MASTER_SYNC_ENABLED:
        app.job_queue.run_daily(
            tactical_master_sync_job,
            time=dt_time(hour=4, minute=0, second=0, tzinfo=LOCAL_TIMEZONE),
            name="tactical_master_sync_0400",
        )

    if TACTICAL_ATTENDANCE_SYNC_ENABLED and TACTICAL_TECHNICIAN_URL:
        # 04:00 through 14:00 WIB, including the final snapshot.
        for hour, minute in [(h, m) for h in range(4, 14) for m in (0, 15, 30, 45)] + [(14, 0)]:
            app.job_queue.run_daily(
                tactical_attendance_sync_job,
                time=dt_time(hour=hour, minute=minute, second=0, tzinfo=LOCAL_TIMEZONE),
                name=f"tactical_attendance_sync_{hour:02d}{minute:02d}",
            )

    if TACTICAL_MONTHLY_SYNC_ENABLED and TACTICAL_MONTHLY_URL:
        app.job_queue.run_daily(
            tactical_monthly_sync_job,
            time=dt_time(hour=23, minute=30, second=0, tzinfo=LOCAL_TIMEZONE),
            name="tactical_monthly_sync_2330",
        )

    if KPRO_REPORT_CAPTURE_ENABLED and KPRO_REPORT_CAPTURE_SCHEDULED_ENABLED:
        for hour in KPRO_REPORT_CAPTURE_HOURS:
            app.job_queue.run_daily(
                scheduled_kpro_report_capture_job,
                time=dt_time(hour=hour, minute=0, second=0, tzinfo=LOCAL_TIMEZONE),
                name=f"kpro_report_capture_{hour:02d}00",
            )

    if (
        KPRO_REPORT_CAPTURE_ENABLED
        and not KPRO_REPORT_CAPTURE_SCHEDULED_ENABLED
        and KPRO_REPORT_CAPTURE_WATCH_ENABLED
        and KPRO_REPORT_CAPTURE_TARGET_CHAT_IDS
    ):
        app.job_queue.run_repeating(
            kpro_report_capture_watch_job,
            interval=KPRO_REPORT_CAPTURE_INTERVAL_SECONDS,
            first=KPRO_REPORT_CAPTURE_FIRST_SECONDS,
            name="kpro_report_capture_watch",
        )

    if WORK_ORDER_PROGRESS_REPORT_TARGET_CHAT_IDS:
        for hour in WORK_ORDER_PROGRESS_REPORT_HOURS:
            app.job_queue.run_daily(
                send_scheduled_work_order_progress_report,
                time=dt_time(hour=hour, minute=0, second=0, tzinfo=LOCAL_TIMEZONE),
                name=f"work_order_progress_report_{hour:02d}00",
            )

    # Additional compact AO/non-AO report; existing schedules remain unchanged.
    from hourly_order_report import register_jobs as register_hourly_order_reports
    register_hourly_order_reports(app, tz=LOCAL_TIMEZONE)

    if WORK_ORDER_PROGRESS_REPORT_TARGET_CHAT_IDS:
        from daily_ps_report import HOURS as DAILY_PS_HOURS, send_scheduled_daily_ps_report
        for hour in DAILY_PS_HOURS:
            app.job_queue.run_daily(
                send_scheduled_daily_ps_report,
                time=dt_time(hour=hour, minute=0, second=0, tzinfo=LOCAL_TIMEZONE),
                name=f"daily_ps_best_{hour:02d}00",
            )

    for hour, minute in ((5, 0), (6, 0), (7, 0), (8, 0), (14, 0)):
        app.job_queue.run_daily(
            scheduled_attendance_control,
            time=dt_time(hour=hour, minute=minute, tzinfo=LOCAL_TIMEZONE),
            name=f"attendance_control_{hour:02d}{minute:02d}",
        )
    app.job_queue.run_repeating(deliver_attendance_notifications, interval=30, first=15, name="schedule_notification_delivery")

    if not GROUP_CHAT_ID:
        logger.warning("TELEGRAM_GROUP_CHAT_ID belum diisi, reminder grup tidak aktif")
        return

    for hour, minute in ((6, 0), (6, 45)):
        app.job_queue.run_daily(
            send_personal_reminder_job,
            time=dt_time(hour=hour, minute=minute, second=0, tzinfo=LOCAL_TIMEZONE),
            name=f"personal_reminder_{hour:02d}{minute:02d}",
        )

    app.job_queue.run_daily(
        send_group_final_report,
        time=dt_time(hour=14, minute=0, second=0, tzinfo=LOCAL_TIMEZONE),
        name="final_report_1400",
    )


from bima_accounts import initialize as initialize_bima_accounts
initialize_bima_accounts(globals())


async def bima_account_command(update, context):
    from bima_accounts import account_command
    await account_command(update, context, globals())


def main() -> None:
    if not TOKEN:
        raise ValueError("TOKEN bot belum diisi")

    if not Path(CREDENTIALS_FILE).exists():
        raise FileNotFoundError(f"File {CREDENTIALS_FILE} tidak ditemukan")

    sync_data_contacts_from_log()
    app = build_application()

    form_handler = ConversationHandler(
        entry_points=[CommandHandler("isi", isi)],
        states={
            STATE_TEKNISI: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, pilih_teknisi)
            ],
            STATE_KETERANGAN: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, pilih_keterangan)
            ],
            STATE_KENDALA: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, isi_kendala_freetext)
            ],
            STATE_PENDING_NIK: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, isi_pending_nik)
            ],
            STATE_PENDING_STO: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, isi_pending_sto)
            ],
            STATE_PENDING_SERVICE_AREA: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, isi_pending_service_area)
            ],
            STATE_STREAM: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, pilih_stream)
            ],
            STATE_EVIDENT: [
                MessageHandler(
                    (filters.PHOTO | filters.Document.ALL) & ~filters.COMMAND,
                    simpan_evident,
                ),
                MessageHandler(filters.TEXT & ~filters.COMMAND, simpan_evident),
            ],
        },
        fallbacks=[CommandHandler("batal", batal)],
        allow_reentry=True,
        name="absen_form",
        persistent=False,
    )

    briefing_handler = ConversationHandler(
        entry_points=[CommandHandler("briefing", briefing_start)],
        states={
            STATE_BRIEFING_EVIDENCE: [
                MessageHandler(filters.Document.ALL & ~filters.COMMAND, briefing_evidence_submit),
                MessageHandler((filters.PHOTO | filters.TEXT) & ~filters.COMMAND, briefing_evidence_submit),
            ],
        },
        fallbacks=[CommandHandler("batal", batal)],
        allow_reentry=True,
        name="briefing_form",
        persistent=False,
    )

    surat_tugas_handler = ConversationHandler(
        entry_points=[CommandHandler("surattugas", surat_tugas_command), CommandHandler("st", surat_tugas_command)],
        states={
            STATE_ST_PRIMARY_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_primary_name)
            ],
            STATE_ST_NAME_MODE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_name_mode)
            ],
            STATE_ST_EXTRA_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_extra_name)
            ],
            STATE_ST_PERIHAL: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_perihal)
            ],
            STATE_ST_LOKASI: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_lokasi)
            ],
            STATE_ST_KOTA_ASAL: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_kota_asal)
            ],
            STATE_ST_KOTA_TUJUAN: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_kota_tujuan)
            ],
            STATE_ST_TANGGAL_MULAI: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_tanggal_mulai)
            ],
            STATE_ST_TANGGAL_SELESAI: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_tanggal_selesai)
            ],
            STATE_ST_RIFO_TA: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_rifo_ta)
            ],
            STATE_ST_PENGINAPAN: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_penginapan)
            ],
            STATE_ST_TRANSPORTASI: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_transportasi)
            ],
            STATE_ST_CC: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_cc)
            ],
            STATE_ST_CONFIRM: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, surat_tugas_confirm)
            ],
        },
        fallbacks=[CommandHandler("batal", batal)],
        allow_reentry=True,
        name="surat_tugas_form",
        persistent=False,
    )

    sbb_handler = ConversationHandler(
        entry_points=[CommandHandler("sbb", sbb_command), CommandHandler("ops", sbb_command)],
        states={
            STATE_SBB_PRIMARY_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_primary_name)
            ],
            STATE_SBB_NAME_MODE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_name_mode)
            ],
            STATE_SBB_EXTRA_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_extra_name)
            ],
            STATE_SBB_KEPERLUAN: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_keperluan)
            ],
            STATE_SBB_KEPERLUAN_DETAIL: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_keperluan_detail)
            ],
            STATE_SBB_NOMINAL: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_nominal)
            ],
            STATE_SBB_TUJUAN: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_tujuan)
            ],
            STATE_SBB_PLAT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_plat)
            ],
            STATE_SBB_PLAT_EVIDENT: [
                MessageHandler((filters.PHOTO | filters.Document.ALL) & ~filters.COMMAND, sbb_plat_evident),
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_plat_evident_text),
            ],
            STATE_SBB_PLAT_REVIEW: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_plat_review)
            ],
            STATE_SBB_JENIS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_jenis)
            ],
            STATE_SBB_ODO: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_odo)
            ],
            STATE_SBB_ODO_EVIDENT: [
                MessageHandler((filters.PHOTO | filters.Document.ALL) & ~filters.COMMAND, sbb_odo_evident),
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_odo_evident_text),
            ],
            STATE_SBB_ODO_REVIEW: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_odo_review)
            ],
            STATE_SBB_METODE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_metode)
            ],
            STATE_SBB_REKENING: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_rekening)
            ],
            STATE_SBB_CONFIRM: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_confirm)
            ],
            STATE_SBB_OWNER_BROADCAST: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_owner_broadcast_choice)
            ],
        },
        fallbacks=[CommandHandler("batal", batal)],
        allow_reentry=True,
        name="sbb_form",
        persistent=False,
    )

    sbb_approval_handler = ConversationHandler(
        entry_points=[
            CommandHandler("approvesbb", approve_sbb_command),
            CommandHandler("approveops", approve_sbb_command),
            CallbackQueryHandler(approve_sbb_callback, pattern=r"^sbb:approve:"),
        ],
        states={
            STATE_SBB_APPROVE_NOMINAL: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, approve_sbb_nominal)
            ],
            STATE_SBB_APPROVE_EVIDENT: [
                MessageHandler((filters.PHOTO | filters.Document.ALL) & ~filters.COMMAND, approve_sbb_evident)
            ],
        },
        fallbacks=[CommandHandler("batal", batal)],
        allow_reentry=True,
        name="sbb_approval_form",
        persistent=False,
    )

    sbb_completion_handler = ConversationHandler(
        entry_points=[
            CommandHandler("sbbselesai", sbb_complete_command),
            CommandHandler("opsselesai", sbb_complete_command),
            CallbackQueryHandler(sbb_complete_callback, pattern=r"^sbb:complete:"),
        ],
        states={
            STATE_SBB_COMPLETE_PICK: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_complete_pick)
            ],
            STATE_SBB_COMPLETE_ODO: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_complete_odo)
            ],
            STATE_SBB_COMPLETE_ODO_EVIDENT: [
                MessageHandler((filters.PHOTO | filters.Document.ALL) & ~filters.COMMAND, sbb_complete_odo_evident),
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_complete_odo_evident_text),
            ],
            STATE_SBB_COMPLETE_NOTA: [
                MessageHandler((filters.PHOTO | filters.Document.ALL) & ~filters.COMMAND, sbb_complete_nota),
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_complete_nota_text),
            ],
        },
        fallbacks=[CommandHandler("batal", batal)],
        allow_reentry=True,
        name="sbb_completion_form",
        persistent=False,
    )

    tactical_login_handler = ConversationHandler(
        entry_points=[
            CommandHandler("tacticallogin", tactical_login_command),
            CommandHandler("tactical_login", tactical_login_command),
        ],
        states={
            STATE_TACTICAL_CAPTCHA: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, tactical_captcha_input)
            ],
            STATE_TACTICAL_OTP: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, tactical_otp_input)
            ],
        },
        fallbacks=[CommandHandler("batal", tactical_cancel)],
        allow_reentry=True,
        name="tactical_login_form",
        persistent=False,
    )

    kpro_login_handler = ConversationHandler(
        entry_points=[
            CommandHandler("kprologin", kpro_login_command),
            CommandHandler("kpro_login", kpro_login_command),
        ],
        states={
            STATE_KPRO_CAPTCHA: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, kpro_captcha_input)
            ],
            STATE_KPRO_OTP: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, kpro_otp_input)
            ],
        },
        fallbacks=[CommandHandler("batal", kpro_cancel)],
        allow_reentry=True,
        name="kpro_login_form",
        persistent=False,
    )

    bima_login_handler = ConversationHandler(
        entry_points=[
            CommandHandler("bimalogin", bima_login_command),
            CommandHandler("wfmlogin", bima_login_command),
            CommandHandler("bima_login", bima_login_command),
        ],
        states={
            STATE_BIMA_OTP: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, bima_otp_input)
            ],
        },
        fallbacks=[CommandHandler("batal", bima_cancel)],
        allow_reentry=True,
        name="bima_login_form",
        persistent=False,
    )

    work_order_update_handler = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(work_order_update_menu, pattern=r"^wo:menu:\d+$"),
            CallbackQueryHandler(work_order_update_callback, pattern=r"^wo:update:\d+:[A-Z_]+$"),
        ],
        states={
            STATE_WO_UPDATE_NOTE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, work_order_update_note)
            ],
        },
        fallbacks=[CommandHandler("batal", batal)],
        allow_reentry=True,
        name="work_order_update_form",
        persistent=False,
    )

    work_order_admin_assign_handler = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(work_order_admin_assign_start, pattern=r"^wo:newassign:\d+$")
        ],
        states={
            STATE_WO_ADMIN_ASSIGN_SEARCH: [
                CallbackQueryHandler(work_order_admin_assign_select, pattern=r"^wo:newtech:\d+:\d+$"),
                CallbackQueryHandler(work_order_admin_assign_partner_select, pattern=r"^wo:newpartner:\d+:\d+$"),
                CallbackQueryHandler(work_order_admin_assign_page, pattern=r"^wo:newpage:\d+:\d+$"),
                CallbackQueryHandler(work_order_admin_assign_search_prompt, pattern=r"^wo:newsearch:\d+$"),
                CallbackQueryHandler(work_order_admin_assign_noop, pattern=r"^wo:newnoop$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, work_order_admin_assign_search),
            ],
        },
        fallbacks=[CommandHandler("batal", work_order_admin_assign_cancel)],
        allow_reentry=True,
        name="work_order_admin_assign",
        persistent=False,
    )

    from technician_location import register_handlers as register_location_handlers
    register_location_handlers(app)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("menu", menu_command))
    from bot_menu import menu_callback
    app.add_handler(CallbackQueryHandler(menu_callback, pattern=r"^menuv2:"))
    app.add_handler(CommandHandler("ping", ping))
    app.add_handler(CommandHandler("statussaya", status_saya))
    app.add_handler(CommandHandler("laporansaya", riwayat_saya))
    app.add_handler(CommandHandler("sbbsaya", sbb_saya_command))
    app.add_handler(CommandHandler("opssaya", sbb_saya_command))
    app.add_handler(CommandHandler("cari", cari_teknisi))
    app.add_handler(CommandHandler("leaderboard", leaderboard_command))
    app.add_handler(CommandHandler("rekapsbb", rekap_sbb_command))
    app.add_handler(CommandHandler("rekapops", rekap_sbb_command))
    app.add_handler(CommandHandler("pendingapproval", pending_approval_command))
    app.add_handler(CommandHandler("approveakun", approve_pending_account))
    app.add_handler(CommandHandler("rejectakun", reject_pending_account))
    app.add_handler(CommandHandler("rejectsbb", reject_sbb_command))
    app.add_handler(CommandHandler("rejectops", reject_sbb_command))
    app.add_handler(CallbackQueryHandler(reject_sbb_callback, pattern=r"^sbb:reject:"))
    app.add_handler(CommandHandler("bimastatus", bima_status_command))
    app.add_handler(CommandHandler("bimaakun", bima_account_command))
    from technician_evaluation_web import evaluation_command
    app.add_handler(CommandHandler("penilaian", evaluation_command))
    from manual_productivity_web import command as manual_productivity_command
    app.add_handler(CommandHandler("pekerjaanmanual",manual_productivity_command))
    from mapping_review_web import mapping_review_command
    app.add_handler(CommandHandler("validasimapping", mapping_review_command))
    app.add_handler(CommandHandler("bimaclose", bima_close_command))
    app.add_handler(CommandHandler("downloadwfm", download_wfm_command))
    app.add_handler(CommandHandler("kirimfile", kirim_file_command))
    from monthly_ps_export import command as monthly_ps_command
    app.add_handler(CommandHandler("ps_bulan", monthly_ps_command))
    app.add_handler(CommandHandler("tacticalstatus", tactical_status_command))
    app.add_handler(CommandHandler("tacticalabsensync", tactical_absen_sync_command))
    app.add_handler(CommandHandler("synctacticalabsen", tactical_absen_sync_command))
    app.add_handler(CommandHandler("tacticalmonthsync", tactical_month_sync_command))
    app.add_handler(CommandHandler("tacticalmastersync", tactical_master_sync_command))
    app.add_handler(CommandHandler("tacticalsyncall", tactical_sync_all_command))
    app.add_handler(CommandHandler("tacticalsummary", tactical_summary_command))
    app.add_handler(CommandHandler("lensasummary", tactical_summary_command))
    app.add_handler(CommandHandler("tacticalassurance", tactical_assurance_command))
    app.add_handler(CommandHandler("lensaassurance", tactical_assurance_command))
    app.add_handler(CommandHandler("tacticalsummaryall", tactical_summary_all_command))
    app.add_handler(CommandHandler("sessionstatus", session_status_command))
    app.add_handler(CommandHandler("kprostatus", kpro_status_command))
    app.add_handler(CommandHandler("kprootp", kpro_otp_relay_command))
    app.add_handler(CommandHandler("synckprosnapshot", sync_kpro_snapshot_command))
    app.add_handler(CommandHandler("kproendstate", kpro_endstate_command))
    app.add_handler(CommandHandler("testkproreport", test_kpro_report_capture))
    app.add_handler(CommandHandler("cleanupstorage", cleanup_storage_command))
    app.add_handler(CommandHandler("ordernotif", work_order_notification_settings_command))
    app.add_handler(CommandHandler("laporanprogres", work_order_progress_report_command))
    app.add_handler(CallbackQueryHandler(work_order_notification_settings_callback, pattern=r"^wo:notif:toggle:(personal|group)$"))
    app.add_handler(CallbackQueryHandler(work_order_incomplete_recheck_callback, pattern=r"^wo:newrecheck:\d+$"))
    app.add_handler(CommandHandler("restartbot", restart_service_command))
    app.add_handler(CommandHandler("restartweb", restart_service_command))
    app.add_handler(CommandHandler("restartotp", restart_service_command))
    app.add_handler(CommandHandler("restartall", restart_service_command))
    app.add_handler(CommandHandler("broadcastjob", broadcast_job))
    app.add_handler(CommandHandler("ai", ai_command))
    app.add_handler(CommandHandler("aireset", ai_reset_command))
    app.add_handler(CommandHandler("aidiag", ai_diag_command))
    app.add_handler(CommandHandler("idgroup", idgroup))
    app.add_handler(CommandHandler("testreminder", test_reminder))
    app.add_handler(CommandHandler("testlaporanakhir", test_laporan_akhir))
    app.add_handler(CommandHandler("syncrekap", sync_rekap_manual))
    app.add_handler(CommandHandler("belumabsen", belum_absen))
    app.add_handler(CommandHandler("rekapabsen", rekap_absen))
    app.add_handler(CommandHandler("rekaptelat", rekap_telat))
    app.add_handler(
        MessageHandler(filters.FORWARDED & filters.TEXT & ~filters.COMMAND, kpro_otp_relay_forwarded_message),
        group=-1,
    )
    from kegiatan_app import kegiatan_command
    app.add_handler(CommandHandler("kegiatan", kegiatan_command))
    app.add_handler(CommandHandler("hadirkegiatan", activity_attendance_command))
    app.add_handler(CommandHandler("alasankegiatan", activity_attendance_command))
    app.add_handler(briefing_handler)
    app.add_handler(form_handler)
    app.add_handler(surat_tugas_handler)
    app.add_handler(sbb_handler)
    app.add_handler(sbb_approval_handler)
    app.add_handler(sbb_completion_handler)
    from telegram_reassign import create_handler as create_reassign_handler
    app.add_handler(create_reassign_handler(__import__("sys").modules[__name__]))
    app.add_handler(work_order_admin_assign_handler)
    app.add_handler(work_order_update_handler)
    app.add_handler(bima_login_handler)
    app.add_handler(tactical_login_handler)
    app.add_handler(create_kpro_n8n_login_handler(is_kpro_operator_user))
    app.add_handler(kpro_login_handler)
    # ONT Admin CC upload on the existing owner-only Telegram poller.
    try:
        from dotenv import dotenv_values as ont_dotenv_values
        from ont_mission.tsel_admin_bot import register_admin_cc
        from pathlib import Path as OntPath
        ont_app_root = OntPath(__file__).resolve().parent
        ont_config = ont_dotenv_values(ont_app_root / '.env')
        register_admin_cc(app, int(ont_config['TELEGRAM_OWNER_CHAT_ID']),
                          OntPath('/home/telkomak/ont_private/admin_cc_upload'),
                          ont_app_root / (ont_config.get('CREDENTIALS_FILE') or 'credentials.json'))
        logger.info('ONT Admin CC upload registered')
    except Exception:
        logger.warning('ONT Admin CC upload registration failed')
    try:
        from ont_mission.technician_bot import register_technician_ont

        if ont_config.get('ONT_TECHNICIAN_LIST_ENABLED', 'true').strip().lower() == 'true':
            def can_read_ont(user_id):
                if str(user_id) == str(ont_config.get('TELEGRAM_OWNER_CHAT_ID') or '').strip():
                    return True
                return any(
                    find_record_value(record, *TELEGRAM_CHAT_ID_ALIASES) == str(user_id)
                    for record in get_teknisi_master_records()
                )

            register_technician_ont(
                app, ont_app_root / (ont_config.get('CREDENTIALS_FILE') or 'credentials.json'), can_read_ont
            )
            logger.info('ONT technician commands registered')
    except Exception:
        logger.warning('ONT technician commands registration failed')
    try:
        from ont_mission.tactical_menu import register_tactical_menu
        register_tactical_menu(app, int(ont_config['TELEGRAM_OWNER_CHAT_ID']),
                               '/home/telkomak/ont_priority70k_20261120/run_scheduled.sh')
        logger.info('ONT Tactical owner menu registered')
    except Exception:
        logger.warning('ONT Tactical owner menu registration failed')
    from bima_update_pause import register_download_switch
    register_download_switch(app, __import__('sys').modules[__name__])
    logger.info('BIMA download switch registered')
    app.add_error_handler(handle_error)
    register_reminder_jobs(app)

    logger.info("Bot starting")
    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=False,
    )


if __name__ == "__main__":
    main()
