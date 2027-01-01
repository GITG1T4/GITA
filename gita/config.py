import logging
import os
import re
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).resolve().parent.parent / ".env", encoding="utf-8-sig")
logger = logging.getLogger("bot")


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
UPLOAD_DIR = Path("uploads")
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
INTEGRATION_DATA_CLEANUP_ENABLED = parse_env_bool("INTEGRATION_DATA_CLEANUP_ENABLED", True)
INTEGRATION_DATA_RETENTION_DAYS = max(0, parse_env_int("INTEGRATION_DATA_RETENTION_DAYS", 2))
INTEGRATION_DATA_KEEP_LATEST_RUNS = max(0, parse_env_int("INTEGRATION_DATA_KEEP_LATEST_RUNS", 2))
INTEGRATION_DATA_CLEANUP_HOUR = min(23, max(0, parse_env_int("INTEGRATION_DATA_CLEANUP_HOUR", 3)))
LOCAL_DOWNLOAD_CLEANUP_ENABLED = parse_env_bool("LOCAL_DOWNLOAD_CLEANUP_ENABLED", True)
LOCAL_DOWNLOAD_RETENTION_DAYS = max(0, parse_env_int("LOCAL_DOWNLOAD_RETENTION_DAYS", 1))
LOCAL_DOWNLOAD_CLEANUP_HOUR = min(23, max(0, parse_env_int("LOCAL_DOWNLOAD_CLEANUP_HOUR", 3)))
DB_READ_CIRCUIT_BREAK_SECONDS = max(15, parse_env_int("DB_READ_CIRCUIT_BREAK_SECONDS", 60))
DB_WRITE_CIRCUIT_BREAK_SECONDS = max(15, parse_env_int("DB_WRITE_CIRCUIT_BREAK_SECONDS", 60))
DATA_MASTER_MEMORY_TTL_SECONDS = max(30, parse_env_int("DATA_MASTER_MEMORY_TTL_SECONDS", 300))
LATE_CUTOFF_HOUR = 7
LMB_ZOOM_URL = os.getenv("LMB_ZOOM_URL", "").strip()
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
WORK_ORDER_DECKY_CHAT_ID = os.getenv("WORK_ORDER_DECKY_CHAT_ID", "178398311").strip()
WORK_ORDER_DECKY_STO_CODES = {"PLK", "PYM", "KKN", "KSO", "KRI", "KKP", "PPS"}
WORK_ORDER_NEW_GROUP_CHAT_ID = os.getenv("WORK_ORDER_NEW_GROUP_CHAT_ID", "").strip()
WORK_ORDER_TOPIC_PLK_PYM = parse_env_int("WORK_ORDER_TOPIC_PLK_PYM", 2)
WORK_ORDER_TOPIC_KKN = parse_env_int("WORK_ORDER_TOPIC_KKN", 3)
WORK_ORDER_TOPIC_KRI_KSO = parse_env_int("WORK_ORDER_TOPIC_KRI_KSO", 4)
WORK_ORDER_TOPIC_SAMBA_MANGGU = parse_env_int("WORK_ORDER_TOPIC_SAMBA_MANGGU", 5)
WORK_ORDER_TOPIC_KERENG_PANGI = parse_env_int("WORK_ORDER_TOPIC_KERENG_PANGI", 38552)
WORK_ORDER_NEW_POLL_SECONDS = max(30, parse_env_int("WORK_ORDER_NEW_POLL_SECONDS", 60))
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
WFM_REGION_SITE = os.getenv(
    "WFM_REGION_SITE",
    "PLK,PYM,KKN,KRI,KSO,AMP,BNT,MTW,KKP,PPS,TML,PRC",
)
WFM_USER_DATA_DIR = Path(os.getenv("WFM_USER_DATA_DIR", ".wfm-browser"))
WFM_BROWSER = os.getenv("WFM_BROWSER", "edge")
WFM_HEADLESS = parse_env_bool("WFM_HEADLESS", False)
WFM_PAGE_TIMEOUT_SECONDS = parse_env_int("WFM_PAGE_TIMEOUT_SECONDS", 120)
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
KPRO_ENDSTATE_URL = os.getenv("KPRO_ENDSTATE_URL", "https://kpro.telkom.co.id/kpro/newteknisi/fulendstate")
KPRO_USERNAME = os.getenv("KPRO_USERNAME", "")
KPRO_PASSWORD = os.getenv("KPRO_PASSWORD", "")
KPRO_BROWSER = os.getenv("KPRO_BROWSER", "edge")
KPRO_HEADLESS = parse_env_bool("KPRO_HEADLESS", False)
KPRO_PAGE_TIMEOUT_SECONDS = parse_env_int("KPRO_PAGE_TIMEOUT_SECONDS", 120)
KPRO_STORAGE_STATE_PATH = Path(os.getenv("KPRO_STORAGE_STATE", "sessions/kpro_storage_state.json"))
KPRO_SCREENSHOT_DIR = Path(os.getenv("KPRO_SCREENSHOT_DIR", "downloads/kpro"))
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
OLLAMA_TIMEOUT_SECONDS = int(os.getenv("OLLAMA_TIMEOUT_SECONDS", "180") or "180")
OLLAMA_FALLBACK_MODEL = os.getenv("OLLAMA_FALLBACK_MODEL", "").strip()
AI_TOOL_CALLING_ENABLED = parse_env_bool("AI_TOOL_CALLING_ENABLED", True)
SPEACHES_BASE_URL = os.getenv("SPEACHES_BASE_URL", "").strip().rstrip("/")
SPEACHES_STT_MODEL = os.getenv("SPEACHES_STT_MODEL", "deepdml/faster-whisper-large-v3-turbo-ct2").strip()
OPS_VISION_PROVIDER = os.getenv("OPS_VISION_PROVIDER", "auto").strip().lower() or "auto"
OPS_VISION_OPENAI_MODEL = (
    os.getenv("OPS_VISION_OPENAI_MODEL", OPENAI_MODEL).strip() or OPENAI_MODEL
)
OPS_VISION_OLLAMA_MODEL = os.getenv("OPS_VISION_OLLAMA_MODEL", "").strip()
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


__all__ = [
    "AI_PROVIDER",
    "ALLOW_UNLINKED_ISI_MANUAL_SELECTION",
    "APPROVAL_REMINDER_HOURS",
    "BIMA_KPRO_AUTO_CHAIN_ENABLED",
    "BOT_USAGE_LOG_HITS_ENABLED",
    "BRIEFING_DEADLINE_HOUR",
    "BRIEFING_DEADLINE_MINUTE",
    "BRIEFING_GROUP_MESSAGE_REFS_PATH",
    "CACHE_TTL_SECONDS",
    "CREDENTIALS_FILE",
    "DATA_CONTACT_SYNC_CACHE",
    "DATA_CONTACT_SYNC_ENABLED",
    "DATA_CONTACT_SYNC_TTL_SECONDS",
    "DATA_MASTER_CACHE_FILE",
    "DATA_MASTER_CACHE_TTL_SECONDS",
    "DATA_MASTER_MEMORY_TTL_SECONDS",
    "DATA_WORKSHEET_NAME",
    "DB_READ_CIRCUIT_BREAK_SECONDS",
    "DB_WRITE_CIRCUIT_BREAK_SECONDS",
    "EXCLUDED_TEKNISI_NAMES",
    "FFG_COMPLETION_REPORT_CC",
    "FFG_COMPLETION_REPORT_ENABLED",
    "FFG_LOS_ALERT_GROUP_CHAT_ID",
    "FFG_LOS_ALERT_GROUP_THREAD_ID",
    "FORM_ABSEN_CACHE_FILE",
    "FORM_ABSEN_CACHE_MAX_ROWS",
    "FORM_ABSEN_DEFAULT_HEADERS",
    "FORM_ABSEN_GSHEET_WRITE_ENABLED",
    "FORM_ABSEN_LIVE_READ_ENABLED",
    "GOOGLE_API_CONNECT_TIMEOUT_SECONDS",
    "GOOGLE_API_READ_TIMEOUT_SECONDS",
    "GROUP_CHAT_ID",
    "GSHEET_READ_FALLBACK_ENABLED",
    "GSHEET_SYNC_NON_BLOCKING",
    "GSHEET_SYNC_RETRY_COUNT",
    "GSHEET_SYNC_RETRY_DELAY_SECONDS",
    "GSHEET_WRITE_BACKUP_ENABLED",
    "GSHEET_WRITE_MIN_INTERVAL_SECONDS",
    "GSHEET_WRITE_RETRY_BASE_DELAY_SECONDS",
    "GSHEET_WRITE_RETRY_COUNT",
    "INTEGRATION_DATA_CLEANUP_ENABLED",
    "INTEGRATION_DATA_CLEANUP_HOUR",
    "INTEGRATION_DATA_KEEP_LATEST_RUNS",
    "INTEGRATION_DATA_RETENTION_DAYS",
    "INTEGRATION_DB_REPLACE_LATEST_ENABLED",
    "INTEGRATION_DB_ROW_LIMIT",
    "INTEGRATION_DB_WRITE_ENABLED",
    "JADWAL_GROUP_ORDER",
    "JADWAL_KEHADIRAN_HEADERS",
    "JADWAL_KEHADIRAN_WORKSHEET_NAME",
    "KATA_BIJAK",
    "KATA_BIJAK_AKHIR",
    "KENDALA_FREETEXT_OPTIONS",
    "KETERANGAN_OPTIONS",
    "KPRO_AUTO_SEND_FILE_TO_TELEGRAM",
    "KPRO_AUTO_UPDATE_ENABLED",
    "KPRO_AUTO_UPDATE_HOURS",
    "KPRO_AUTO_UPDATE_MINUTE",
    "KPRO_BROWSER",
    "KPRO_COPY_ENDSTATED2_WORKSHEET",
    "KPRO_COPY_ENDSTATED_GSHEET_ID",
    "KPRO_COPY_ENDSTATED_SYNC_ENABLED",
    "KPRO_COPY_ENDSTATED_WORKSHEET",
    "KPRO_DEFAULT_AREA",
    "KPRO_DEFAULT_BRANCH",
    "KPRO_DEFAULT_DATE_END",
    "KPRO_DEFAULT_DATE_START",
    "KPRO_DEFAULT_HOMEPASSID",
    "KPRO_DEFAULT_MODE",
    "KPRO_DEFAULT_PRODUCT",
    "KPRO_DEFAULT_REGIONAL",
    "KPRO_DEFAULT_RESELLER",
    "KPRO_DEFAULT_TBG",
    "KPRO_DEFAULT_TERRITORY",
    "KPRO_DEFAULT_TRANSAKSI",
    "KPRO_DEFAULT_WITEL",
    "KPRO_ENDSTATED_BRANCH_DB_PERIODIC_SYNC_ENABLED",
    "KPRO_ENDSTATED_BRANCH_DB_SYNC_DELAY_SECONDS",
    "KPRO_ENDSTATED_BRANCH_DB_SYNC_ENABLED",
    "KPRO_ENDSTATED_BRANCH_DB_SYNC_FIRST_SECONDS",
    "KPRO_ENDSTATED_BRANCH_DB_SYNC_INTERVAL_MINUTES",
    "KPRO_ENDSTATED_BRANCH_WORKSHEET",
    "KPRO_ENDSTATE_URL",
    "KPRO_GSHEET_CHUNK_SIZE",
    "KPRO_GSHEET_ID",
    "KPRO_GSHEET_WORKSHEET",
    "KPRO_HEADLESS",
    "KPRO_LOGIN_URL",
    "KPRO_PAGE_TIMEOUT_SECONDS",
    "KPRO_PASSWORD",
    "KPRO_REMOTE_WORKER_ENABLED",
    "KPRO_REMOTE_WORKER_JOB_TYPE",
    "KPRO_REPORT_CAPTURE_AUTO_CROP_ENABLED",
    "KPRO_REPORT_CAPTURE_CROP_MARGIN_PX",
    "KPRO_REPORT_CAPTURE_CROP_WHITE_THRESHOLD",
    "KPRO_REPORT_CAPTURE_DAILY_RANGE_1",
    "KPRO_REPORT_CAPTURE_DAILY_RANGE_2",
    "KPRO_REPORT_CAPTURE_DAILY_SHEET",
    "KPRO_REPORT_CAPTURE_DASHBOARD_RANGE",
    "KPRO_REPORT_CAPTURE_DASHBOARD_SHEET",
    "KPRO_REPORT_CAPTURE_ENABLED",
    "KPRO_REPORT_CAPTURE_FIRST_SECONDS",
    "KPRO_REPORT_CAPTURE_GSHEET_ID",
    "KPRO_REPORT_CAPTURE_HOURS",
    "KPRO_REPORT_CAPTURE_INTERVAL_SECONDS",
    "KPRO_REPORT_CAPTURE_MESSAGE_THREAD_ID",
    "KPRO_REPORT_CAPTURE_OUTPUT_DIR",
    "KPRO_REPORT_CAPTURE_SCHEDULED_ENABLED",
    "KPRO_REPORT_CAPTURE_STATE_FILE",
    "KPRO_REPORT_CAPTURE_TEXT_RANGE",
    "KPRO_REPORT_CAPTURE_TEXT_SHEET",
    "KPRO_REPORT_CAPTURE_USE_PDF_EXPORT",
    "KPRO_REPORT_CAPTURE_WATCH_ENABLED",
    "KPRO_SCREENSHOT_DIR",
    "KPRO_STORAGE_STATE_PATH",
    "KPRO_SYNC_TO_GSHEET",
    "KPRO_USERNAME",
    "LATE_CUTOFF_HOUR",
    "LEGACY_SBB_WORKSHEET_NAME",
    "LOCAL_DOWNLOAD_CLEANUP_ENABLED",
    "LOCAL_DOWNLOAD_CLEANUP_HOUR",
    "LOCAL_DOWNLOAD_RETENTION_DAYS",
    "LOG_HEADERS",
    "LOG_HEADER_CHECK_TTL_SECONDS",
    "LOG_SHEET_CIRCUIT_BREAK_SECONDS",
    "LOG_SHEET_RETRY_COUNT",
    "LOG_SHEET_WRITE_ENABLED",
    "LOG_WORKSHEET_NAME",
    "OLLAMA_BASE_URL",
    "OLLAMA_MODEL",
    "OLLAMA_TIMEOUT_SECONDS",
    "OPENAI_API_BASE_URL",
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "OPENAI_TIMEOUT_SECONDS",
    "OPS_AI_METADATA_MARKERS",
    "OPS_APPROVER_ROLES",
    "OPS_BBM_MAX_PRICE_PER_LITER",
    "OPS_DETAIL_SEPARATOR",
    "OPS_EDIT_SOFTWARE_MARKERS",
    "OPS_GSHEET_WRITE_BACKUP_ENABLED",
    "OPS_KM_PER_LITER_RULES",
    "OPS_OCR_EXACT_TOLERANCE",
    "OPS_OCR_REVIEW_TOLERANCE",
    "OPS_REQUEST_PREFIX",
    "OPS_VISION_OLLAMA_MODEL",
    "OPS_VISION_OPENAI_MODEL",
    "OPS_VISION_PROVIDER",
    "OWNER_CHAT_ID",
    "PERSONAL_REMINDER_HOURS",
    "REKAP_SYNC_HOURS",
    "REKAP_WORKSHEET_NAME",
    "REMINDER_HOURS",
    "REPORT_GROUP_ORDER",
    "REPORT_SEPARATOR",
    "RESTART_BACKEND",
    "SBB_EVIDENT_REVIEW_OPTIONS",
    "SBB_HEADERS",
    "SBB_JENIS_OPTIONS",
    "SBB_KEPERLUAN_OPTIONS",
    "SBB_METODE_OPTIONS",
    "SBB_WEB_UPLOAD_CONTINUE_OPTION",
    "SBB_WORKSHEET_NAME",
    "SESSION_WATCHDOG_ENABLED",
    "SESSION_WATCHDOG_INTERVAL_MINUTES",
    "SESSION_WATCHDOG_NOTIFY_RECOVERY",
    "SESSION_WATCHDOG_STATE_FILE",
    "SHEET_CIRCUIT_BREAK_SECONDS",
    "SHEET_DISABLED_UNTIL",
    "SHEET_RETRY_COUNT",
    "SHEET_RETRY_DELAY_SECONDS",
    "SHEET_STALE_CACHE_TTL_SECONDS",
    "SPREADSHEET_ID",
    "SPREADSHEET_NAME",
    "STATE_BRIEFING_EVIDENCE",
    "STATE_EVIDENT",
    "STATE_KENDALA",
    "STATE_KETERANGAN",
    "STATE_PENDING_NIK",
    "STATE_PENDING_SERVICE_AREA",
    "STATE_PENDING_STO",
    "STATE_SBB_APPROVE_EVIDENT",
    "STATE_SBB_APPROVE_NOMINAL",
    "STATE_SBB_COMPLETE_NOTA",
    "STATE_SBB_COMPLETE_ODO",
    "STATE_SBB_COMPLETE_ODO_EVIDENT",
    "STATE_SBB_COMPLETE_PICK",
    "STATE_SBB_CONFIRM",
    "STATE_SBB_EXTRA_NAME",
    "STATE_SBB_JENIS",
    "STATE_SBB_KEPERLUAN",
    "STATE_SBB_KEPERLUAN_DETAIL",
    "STATE_SBB_METODE",
    "STATE_SBB_NAME_MODE",
    "STATE_SBB_NOMINAL",
    "STATE_SBB_ODO",
    "STATE_SBB_ODO_EVIDENT",
    "STATE_SBB_ODO_REVIEW",
    "STATE_SBB_OWNER_BROADCAST",
    "STATE_SBB_PLAT",
    "STATE_SBB_PLAT_EVIDENT",
    "STATE_SBB_PLAT_REVIEW",
    "STATE_SBB_PRIMARY_NAME",
    "STATE_SBB_REKENING",
    "STATE_SBB_TUJUAN",
    "STATE_STREAM",
    "STATE_ST_CC",
    "STATE_ST_CONFIRM",
    "STATE_ST_EXTRA_NAME",
    "STATE_ST_KOTA_ASAL",
    "STATE_ST_KOTA_TUJUAN",
    "STATE_ST_LOKASI",
    "STATE_ST_NAME_MODE",
    "STATE_ST_PENGINAPAN",
    "STATE_ST_PERIHAL",
    "STATE_ST_PRIMARY_NAME",
    "STATE_ST_RIFO_TA",
    "STATE_ST_TANGGAL_MULAI",
    "STATE_ST_TANGGAL_SELESAI",
    "STATE_ST_TRANSPORTASI",
    "STATE_TACTICAL_CAPTCHA",
    "STATE_TACTICAL_OTP",
    "STATE_TEKNISI",
    "STATE_WO_ADMIN_ASSIGN_SEARCH",
    "STATE_WO_UPDATE_NOTE",
    "STATUS_REPORT_ORDER",
    "STREAM_OPTIONS",
    "SURAT_TUGAS_GSHEET_WRITE_BACKUP_ENABLED",
    "SURAT_TUGAS_HEADERS",
    "SURAT_TUGAS_NAME_MODE_OPTIONS",
    "SURAT_TUGAS_REQUEST_PREFIX",
    "SURAT_TUGAS_RIFO_OPTIONS",
    "SURAT_TUGAS_WORKSHEET_NAME",
    "TACTICAL_ASSURANCE_CRAFT",
    "TACTICAL_ASSURANCE_UNIT",
    "TACTICAL_ATTENDANCE_GSHEET_ID",
    "TACTICAL_ATTENDANCE_GSHEET_SYNC_ENABLED",
    "TACTICAL_ATTENDANCE_SYNC_ENABLED",
    "TACTICAL_ATTENDANCE_SYNC_INTERVAL_MINUTES",
    "TACTICAL_AUTO_SUMMARY_ENABLED",
    "TACTICAL_AUTO_SUMMARY_HOURS",
    "TACTICAL_BROWSER",
    "TACTICAL_DEFAULT_CRAFT",
    "TACTICAL_DEFAULT_UNIT",
    "TACTICAL_HEADLESS",
    "TACTICAL_LOGIN_URL",
    "TACTICAL_MASTER_SYNC_ENABLED",
    "TACTICAL_MONTHLY_AREA",
    "TACTICAL_MONTHLY_REGIONAL",
    "TACTICAL_MONTHLY_SYNC_ENABLED",
    "TACTICAL_MONTHLY_URL",
    "TACTICAL_MONTHLY_WITEL",
    "TACTICAL_OTP_URL",
    "TACTICAL_PAGE_TIMEOUT_SECONDS",
    "TACTICAL_PASSWORD",
    "TACTICAL_SCREENSHOT_DIR",
    "TACTICAL_STEP_TIMEOUT_SECONDS",
    "TACTICAL_STORAGE_STATE_PATH",
    "TACTICAL_SUMMARY_URL",
    "TACTICAL_TECHNICIAN_URL",
    "TACTICAL_USERNAME",
    "TEKNISI_OPTIONS",
    "TOKEN",
    "UPLOAD_DIR",
    "WEB_PUBLIC_BASE_URL",
    "WFM_AUTO_DOWNLOAD_ENABLED",
    "WFM_AUTO_DOWNLOAD_HOURS",
    "WFM_AUTO_DOWNLOAD_MINUTE",
    "WFM_AUTO_SEND_FILE_TO_TELEGRAM",
    "WFM_BROWSER",
    "WFM_DATE_END",
    "WFM_DATE_START",
    "WFM_GSHEET_CHUNK_SIZE",
    "WFM_GSHEET_ID",
    "WFM_GSHEET_WORKSHEET",
    "WFM_HEADLESS",
    "WFM_LOGIN_URL",
    "WFM_OSS_WELCOME_URL",
    "WFM_PAGE_TIMEOUT_SECONDS",
    "WFM_PASSWORD",
    "WFM_REGION_SITE",
    "WFM_SESSION_KEEPALIVE_ENABLED",
    "WFM_SESSION_KEEPALIVE_MINUTES",
    "WFM_SYNC_TIMEOUT_SECONDS",
    "WFM_SYNC_TO_GSHEET",
    "WFM_USERNAME",
    "WFM_USER_DATA_DIR",
    "WFM_WELCOME_URL",
    "WFM_WORKORDER_URL",
    "WORKSHEET_NAME",
    "WORK_ORDER_DECKY_CHAT_ID",
    "WORK_ORDER_DECKY_STO_CODES",
    "WORK_ORDER_NEW_GROUP_CHAT_ID",
    "WORK_ORDER_NEW_NOTIFICATION_ENABLED",
    "WORK_ORDER_NEW_POLL_SECONDS",
    "WORK_ORDER_PROGRESS_REPORT_HOURS",
    "WORK_ORDER_PROGRESS_REPORT_MESSAGE_THREAD_ID",
    "WORK_ORDER_TOPIC_KERENG_PANGI",
    "WORK_ORDER_TOPIC_KKN",
    "WORK_ORDER_TOPIC_KRI_KSO",
    "WORK_ORDER_TOPIC_PLK_PYM",
    "WORK_ORDER_TOPIC_SAMBA_MANGGU",
    "parse_env_bool",
    "parse_env_hour_tuple",
    "parse_env_int",
    "parse_env_int_tuple",
]
