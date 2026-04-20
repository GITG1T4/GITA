import logging
import os
import random
import time
import re
import io
import json
import base64
import mimetypes
from datetime import datetime, time as dt_time, timedelta
from html import escape, unescape
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import gspread
import requests
from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.service_account import Credentials
from gspread.exceptions import WorksheetNotFound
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
    from PIL import Image, ExifTags, ImageOps, UnidentifiedImageError
except Exception:
    Image = None
    ExifTags = None
    ImageOps = None
    UnidentifiedImageError = Exception

try:
    import pytesseract
except Exception:
    pytesseract = None


logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

load_dotenv()


TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
SPREADSHEET_NAME = "SA PALANGKA"
WORKSHEET_NAME = "FORM ABSEN"
DATA_WORKSHEET_NAME = "DATA"
REKAP_WORKSHEET_NAME = "REKAP"
LOG_WORKSHEET_NAME = "LOG"
SBB_WORKSHEET_NAME = "OPS"
LEGACY_SBB_WORKSHEET_NAME = "SBB"
OPS_REQUEST_PREFIX = "OPS"
UPLOAD_DIR = Path("uploads")
CREDENTIALS_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "credentials.json")
SHEET_RETRY_COUNT = 3
SHEET_RETRY_DELAY_SECONDS = 2
CACHE_TTL_SECONDS = 45
LATE_CUTOFF_HOUR = 7
GROUP_CHAT_ID = os.getenv("TELEGRAM_GROUP_CHAT_ID")
OWNER_CHAT_ID = os.getenv("TELEGRAM_OWNER_CHAT_ID")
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
REMINDER_HOURS = (23, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11)
PERSONAL_REMINDER_HOURS = REMINDER_HOURS
REKAP_SYNC_HOURS = REMINDER_HOURS + (14,)
REPORT_SEPARATOR = "=" * 28
REPORT_GROUP_ORDER = ["PROVISIONING", "B2C", "B2B", "MYREP", "MAINTENANCE", "WILSUS"]
STATUS_REPORT_ORDER = ["HADIR", "SAKIT", "IZIN", "CUTI", "LIBUR"]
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
AI_PREVIOUS_RESPONSE_IDS: dict[str, str] = {}
AI_MESSAGE_HISTORY: dict[str, list[dict[str, str]]] = {}
LAST_AI_ERROR = ""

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


def get_google_client(force_refresh: bool = False) -> gspread.Client:
    global google_client
    if force_refresh:
        google_client = None
    if google_client is None:
        google_client = gspread.authorize(get_google_credentials())
    return google_client


def get_google_spreadsheet(force_refresh: bool = False) -> gspread.Spreadsheet:
    global google_spreadsheet, worksheet_cache_map
    if force_refresh:
        google_spreadsheet = None
        worksheet_cache_map = {}
    if google_spreadsheet is None:
        google_spreadsheet = get_google_client(force_refresh=force_refresh).open(SPREADSHEET_NAME)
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


sheet = get_sheet()
data_sheet = get_data_sheet()
rekap_sheet = get_rekap_sheet()
log_sheet = get_log_sheet()
sbb_sheet = get_sbb_sheet()
sheet_cache: dict[tuple[str, str], tuple[float, Any]] = {}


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


def build_cache_key(namespace: str, method_name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[str, str]:
    return (
        namespace,
        f"{method_name}|{repr(args)}|{repr(sorted(kwargs.items()))}",
    )


def get_cached_value(namespace: str, method_name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any | None:
    cache_key = build_cache_key(namespace, method_name, args, kwargs)
    cached = sheet_cache.get(cache_key)
    if not cached:
        return None

    cached_at, value = cached
    if time.time() - cached_at > CACHE_TTL_SECONDS:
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
) -> tuple[bool, Any]:
    if kwargs:
        return False, None

    all_values = get_cached_value(namespace, "get_all_values", (), {})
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


def sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    last_error: Exception | None = None
    cacheable_methods = {"get_all_values", "row_values", "col_values", "get"}
    if method_name in cacheable_methods:
        has_derived, derived_value = get_derived_cached_value("form", method_name, args, kwargs)
        if has_derived:
            return derived_value
        cached_value = get_cached_value("form", method_name, args, kwargs)
        if cached_value is not None:
            return cached_value

    for attempt in range(1, SHEET_RETRY_COUNT + 1):
        try:
            worksheet = refresh_sheet() if attempt > 1 else sheet
            method = getattr(worksheet, method_name)
            result = method(*args, **kwargs)
            if method_name in cacheable_methods:
                set_cached_value("form", method_name, args, kwargs, result)
            if method_name in {"insert_row", "update_cell", "append_row", "append_rows", "batch_update"}:
                invalidate_cache("form")
            return result
        except Exception as exc:
            last_error = exc
            logger.warning(
                "Sheet call failed: %s attempt %s/%s",
                method_name,
                attempt,
                SHEET_RETRY_COUNT,
                exc_info=exc,
            )
            if attempt < SHEET_RETRY_COUNT:
                time.sleep(SHEET_RETRY_DELAY_SECONDS)
    raise last_error if last_error else RuntimeError("Unknown sheet error")


def data_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    last_error: Exception | None = None
    cacheable_methods = {"get_all_records", "get_all_values", "row_values", "col_values", "get"}
    if method_name in cacheable_methods:
        has_derived, derived_value = get_derived_cached_value("data", method_name, args, kwargs)
        if has_derived:
            return derived_value
        cached_value = get_cached_value("data", method_name, args, kwargs)
        if cached_value is not None:
            return cached_value

    for attempt in range(1, SHEET_RETRY_COUNT + 1):
        try:
            worksheet = refresh_data_sheet() if attempt > 1 else data_sheet
            method = getattr(worksheet, method_name)
            result = method(*args, **kwargs)
            if method_name in cacheable_methods:
                set_cached_value("data", method_name, args, kwargs, result)
            if method_name in {"insert_row", "update_cell", "append_row", "append_rows", "batch_update"}:
                invalidate_cache("data")
            return result
        except Exception as exc:
            last_error = exc
            logger.warning(
                "Data sheet call failed: %s attempt %s/%s",
                method_name,
                attempt,
                SHEET_RETRY_COUNT,
                exc_info=exc,
            )
            if attempt < SHEET_RETRY_COUNT:
                time.sleep(SHEET_RETRY_DELAY_SECONDS)
    raise last_error if last_error else RuntimeError("Unknown data sheet error")


def rekap_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    last_error: Exception | None = None
    cacheable_methods = {"get_all_values", "row_values", "col_values", "get"}
    if method_name in cacheable_methods:
        has_derived, derived_value = get_derived_cached_value("rekap", method_name, args, kwargs)
        if has_derived:
            return derived_value
        cached_value = get_cached_value("rekap", method_name, args, kwargs)
        if cached_value is not None:
            return cached_value

    for attempt in range(1, SHEET_RETRY_COUNT + 1):
        try:
            worksheet = refresh_rekap_sheet() if attempt > 1 else rekap_sheet
            method = getattr(worksheet, method_name)
            result = method(*args, **kwargs)
            if method_name in cacheable_methods:
                set_cached_value("rekap", method_name, args, kwargs, result)
            if method_name in {"insert_row", "update_cell", "append_row", "append_rows", "batch_update"}:
                invalidate_cache("rekap")
            return result
        except Exception as exc:
            last_error = exc
            logger.warning(
                "Rekap sheet call failed: %s attempt %s/%s",
                method_name,
                attempt,
                SHEET_RETRY_COUNT,
                exc_info=exc,
            )
            if attempt < SHEET_RETRY_COUNT:
                time.sleep(SHEET_RETRY_DELAY_SECONDS)
    raise last_error if last_error else RuntimeError("Unknown rekap sheet error")


def log_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    last_error: Exception | None = None
    cacheable_methods = {"get_all_values", "row_values", "col_values", "get"}
    if method_name in cacheable_methods:
        has_derived, derived_value = get_derived_cached_value("log", method_name, args, kwargs)
        if has_derived:
            return derived_value
        cached_value = get_cached_value("log", method_name, args, kwargs)
        if cached_value is not None:
            return cached_value
    for attempt in range(1, SHEET_RETRY_COUNT + 1):
        try:
            worksheet = refresh_log_sheet() if attempt > 1 else log_sheet
            method = getattr(worksheet, method_name)
            result = method(*args, **kwargs)
            if method_name in cacheable_methods:
                set_cached_value("log", method_name, args, kwargs, result)
            if method_name in {"insert_row", "update_cell", "append_row", "append_rows", "batch_update"}:
                invalidate_cache("log")
            return result
        except Exception as exc:
            last_error = exc
            logger.warning(
                "Log sheet call failed: %s attempt %s/%s",
                method_name,
                attempt,
                SHEET_RETRY_COUNT,
                exc_info=exc,
            )
            if attempt < SHEET_RETRY_COUNT:
                time.sleep(SHEET_RETRY_DELAY_SECONDS)
    raise last_error if last_error else RuntimeError("Unknown log sheet error")


def sbb_sheet_call(method_name: str, *args: Any, **kwargs: Any) -> Any:
    last_error: Exception | None = None
    cacheable_methods = {"get_all_values", "row_values", "col_values", "get"}
    if method_name in cacheable_methods:
        has_derived, derived_value = get_derived_cached_value("sbb", method_name, args, kwargs)
        if has_derived:
            return derived_value
        cached_value = get_cached_value("sbb", method_name, args, kwargs)
        if cached_value is not None:
            return cached_value

    for attempt in range(1, SHEET_RETRY_COUNT + 1):
        try:
            worksheet = refresh_sbb_sheet() if attempt > 1 else sbb_sheet
            method = getattr(worksheet, method_name)
            result = method(*args, **kwargs)
            if method_name in cacheable_methods:
                set_cached_value("sbb", method_name, args, kwargs, result)
            if method_name in {"insert_row", "update_cell", "append_row", "append_rows", "batch_update"}:
                invalidate_cache("sbb")
            return result
        except Exception as exc:
            last_error = exc
            logger.warning(
                "SBB sheet call failed: %s attempt %s/%s",
                method_name,
                attempt,
                SHEET_RETRY_COUNT,
                exc_info=exc,
            )
            if attempt < SHEET_RETRY_COUNT:
                time.sleep(SHEET_RETRY_DELAY_SECONDS)
    raise last_error if last_error else RuntimeError("Unknown SBB sheet error")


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
    try:
        records = data_sheet_call("get_all_records")
    except Exception as exc:
        logger.warning("Gagal membaca sheet DATA, pakai daftar lokal", exc_info=exc)
        fallback_records = [{"nama teknisi": nama} for nama in list(dict.fromkeys(TEKNISI_OPTIONS))]
        return prepare_teknisi_records(fallback_records)

    teknisi_records = prepare_teknisi_records(records)
    if not teknisi_records:
        fallback_records = [{"nama teknisi": nama} for nama in list(dict.fromkeys(TEKNISI_OPTIONS))]
        return prepare_teknisi_records(fallback_records)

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

    headers = sheet_call("row_values", 1)
    target = target_date or get_target_absen_date()
    hadir_hari_ini = get_absen_today_map(headers, target.strftime("%d/%m/%Y"))
    return [nama for nama in cleaned if nama not in hadir_hari_ini]


def get_teknisi_profile(nama_teknisi: str) -> dict[str, str]:
    for record in get_teknisi_master_records():
        nama = find_record_value(record, "nama teknisi", "nama", "teknisi")
        display_name = str(record.get("_display_nama", "")).strip()
        if nama == nama_teknisi or display_name == nama_teknisi:
            return {
                "nik": find_record_value(record, "nik"),
                "real_job": find_record_value(
                    record,
                    "real job",
                    "real_job",
                    "job id real",
                ),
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
                    "telegram chat id",
                    "chat id telegram",
                    "telegram id",
                    "chat id",
                    "user id",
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
                "telegram chat id",
                "chat id telegram",
                "telegram id",
                "chat id",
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
        elif header_matches(header, "telegram chat id", "chat id telegram", "telegram id", "chat id", "user id"):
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
    if not normalized_chat_id:
        return

    headers = data_sheet_call("row_values", 1)
    _, username_column, chat_id_column = get_data_contact_columns(headers)
    if chat_id_column is None:
        return

    all_rows = data_sheet_call("get_all_values")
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


def get_pending_approval_entries() -> list[dict[str, str]]:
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


def find_pending_approval_entry(identifier: str) -> dict[str, str] | None:
    lookup = normalize_text(identifier)
    lookup_nik = normalize_nik_key(identifier)
    for entry in get_pending_approval_entries():
        if lookup_nik and normalize_nik_key(entry.get("nik", "")) == lookup_nik:
            return entry
        if lookup and entry.get("chat_id", "").strip() == lookup:
            return entry
    return None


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

    for record in get_teknisi_master_records():
        display_name = str(record.get("_display_nama", "")).strip()
        raw_name = find_record_value(record, "nama teknisi", "nama", "teknisi")
        username = find_record_value(
            record,
            "telegram username",
            "username telegram",
            "telegram user",
            "username",
        ).lstrip("@")
        chat_id = find_record_value(
            record,
            "telegram chat id",
            "chat id telegram",
            "telegram id",
            "chat id",
            "user id",
        )
        if username or chat_id:
            contact = {"username": username, "chat_id": chat_id}
            if raw_name:
                contacts[raw_name] = contact
            if display_name:
                contacts[display_name] = contact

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

                teknisi_name = detail.split("|", 1)[0].strip()
                if not teknisi_name or teknisi_name in contacts:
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
                    contacts[teknisi_name] = {"username": username, "chat_id": chat_id}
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


def find_teknisi_by_telegram_identity(chat_id: str = "", username: str = "") -> list[str]:
    normalized_chat_id = str(chat_id).strip()
    normalized_username = str(username).strip().lstrip("@").lower()
    matches: list[str] = []

    for record in get_teknisi_master_records():
        nama = str(record.get("_display_nama") or find_record_value(record, "nama teknisi", "nama", "teknisi")).strip()
        if not nama:
            continue

        profile = get_teknisi_profile(nama)
        profile_chat_id = str(profile.get("telegram_chat_id", "")).strip()
        profile_username = str(profile.get("telegram_username", "")).strip().lstrip("@").lower()

        if normalized_chat_id and profile_chat_id == normalized_chat_id:
            matches.append(nama)
            continue
        if normalized_username and profile_username and profile_username == normalized_username:
            matches.append(nama)

    return list(dict.fromkeys(matches))


def infer_stream_from_real_job(real_job: str) -> str:
    normalized = normalize_text(real_job).upper()
    if normalized in {"PROVISIONING", "MO", "RESIGN"}:
        return "PROVISIONING"
    if normalized in {"ASSURANCE [SEKTOR]", "WILSUS"}:
        return "ASSURANCE B2C"
    if normalized in {"BGES CCAN", "BGES SPBU", "NODE B", "WIFI ID"}:
        return "ASSURANCE B2B"
    if normalized in {"MTEL", "MT MYREP"}:
        return "EXSTERNAL (MTEL,LA,MYREP)"
    if normalized == "MAINTENANCE":
        return "MAINTENANCE"
    return ""


def get_auto_stream_for_teknisi(nama_teknisi: str) -> str:
    profile = get_teknisi_profile(nama_teknisi)
    profile_stream = normalize_text(profile.get("stream_default", ""))
    if profile_stream:
        return profile_stream

    latest_absen = get_latest_absen_for_teknisi(nama_teknisi)
    latest_stream = normalize_text(latest_absen.get("stream", ""))
    if latest_stream:
        return latest_stream

    inferred = infer_stream_from_real_job(profile.get("real_job", ""))
    if inferred:
        return inferred

    return profile.get("real_job", "").strip()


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


def get_unique_master_field_options(*aliases: str) -> list[str]:
    values: list[str] = []
    for record in get_teknisi_master_records():
        value = find_record_value(record, *aliases)
        if value:
            values.append(normalize_text(value))
    return list(dict.fromkeys([value for value in values if value]))


def get_pending_sto_options() -> list[str]:
    return get_unique_master_field_options("sto")


def get_pending_service_area_options() -> list[str]:
    options = get_unique_master_field_options("service area", "sub area", "area")
    return options


def resolve_teknisi_for_absen(chat_id: str = "", username: str = "") -> dict[str, Any]:
    matched_names = find_teknisi_by_telegram_identity(chat_id=chat_id, username=username)
    if not matched_names:
        return {"status": "unlinked", "nama_teknisi": "", "options": []}

    available_today = set(get_available_teknisi_options_for_today())
    available_matches = [nama for nama in matched_names if nama in available_today]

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
        current_value = get_layout_cell_value(layout, row_index, col_index)
        new_value = str(value)
        force_day_write = col_index in day_col_set
        if current_value != new_value or force_day_write:
            set_layout_cell_value(layout, row_index, col_index, new_value)
            a1 = rowcol_to_a1(row_index, col_index)
            filtered_updates.append({"range": a1, "values": [[new_value]]})

        if sheet_id is not None and col_index in day_col_set and new_value.upper() == "A":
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


def sync_absent_to_rekap(target_date: datetime | None = None) -> None:
    target = target_date or get_target_absen_date()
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


def build_job_real_groups() -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for record in get_teknisi_master_records():
        nama = find_record_value(record, "nama teknisi", "nama", "teknisi")
        job_id_real = find_record_value(
            record,
            "job id real",
            "real job",
            "real_job",
        ) or "TIDAK DIKETAHUI"
        if nama:
            groups.setdefault(job_id_real, []).append(nama)
    return groups


def build_job_real_attendance_stats(
    hadir_set: set[str],
) -> list[dict[str, Any]]:
    stats: list[dict[str, Any]] = []
    groups = build_job_real_groups()

    for job_id_real, teknisi_list in groups.items():
        unique_teknisi = list(dict.fromkeys(teknisi_list))
        total = len(unique_teknisi)
        hadir = sum(1 for nama in unique_teknisi if nama in hadir_set)
        belum = total - hadir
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
            }
        )

    stats.sort(key=lambda item: item["job_id_real"])
    return stats


def map_real_job_to_report_group(real_job: str) -> str:
    normalized = normalize_text(real_job).upper()
    if normalized == "RESIGN":
        return ""
    if normalized == "ASSURANCE [SEKTOR]":
        return "B2C"
    if normalized in {"BGES CCAN", "BGES SPBU", "MTEL", "NODE B", "WIFI ID"}:
        return "B2B"
    if normalized == "MT MYREP":
        return "MYREP"
    if normalized == "MAINTENANCE":
        return "MAINTENANCE"
    if normalized == "WILSUS":
        return "WILSUS"
    if normalized in {"PROVISIONING", "MO"}:
        return "PROVISIONING"
    return ""


def split_sto_labels(sto_value: str) -> list[str]:
    cleaned = normalize_text(sto_value).upper()
    return [cleaned] if cleaned else []


def build_group_status_report(target_date: datetime | None = None) -> str:
    target = target_date or get_target_absen_date()
    tanggal_absen = target.strftime("%d/%m/%Y")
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
    headers = log_sheet_call("row_values", 1)
    normalized_headers = [normalize_text(header).upper() for header in headers]
    if normalized_headers == LOG_HEADERS:
        format_log_sheet_headers()
        return headers

    last_column_letter = get_last_column_letter(len(LOG_HEADERS))
    first_rows = log_sheet_call("get", f"A1:{last_column_letter}3")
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
    return LOG_HEADERS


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


def get_total_nominal_from_amounts(amounts: dict[str, int]) -> int:
    return sum(int(value) for value in amounts.values())


def is_supported_ops_image(file_path: str) -> bool:
    suffix = Path(normalize_text(file_path)).suffix.lower()
    return suffix in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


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
            except Exception:
                exif_map = {}

            default_result["software"] = (
                exif_map.get("Software")
                or str(image.info.get("Software", "") or "")
                or str(image.info.get("Comment", "") or "")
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
            if default_result["editor_detected"]:
                warnings.append(f"Metadata software mengarah ke editor: {default_result['software']}.")
            if default_result["ai_marker_detected"]:
                warnings.append("Metadata memiliki penanda aplikasi/generator AI.")
            default_result["warnings"] = warnings
            return default_result
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        default_result["warnings"] = [f"Gagal membaca file gambar: {exc}"]
        return default_result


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


def analyze_ops_image_with_live_ai(file_path: str, prompt: str) -> dict[str, Any]:
    provider = get_live_ai_provider()
    if not provider:
        return {}
    normalized_path = normalize_text(file_path)
    if not normalized_path or not Path(normalized_path).exists() or not is_supported_ops_image(normalized_path):
        return {}

    mime_type = mimetypes.guess_type(normalized_path)[0] or "image/jpeg"
    image_b64 = image_file_to_base64(normalized_path)

    try:
        if provider == "ollama":
            response = requests.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json={
                    "model": OLLAMA_MODEL,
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
                "model": OPENAI_MODEL,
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
    expected_text = f"angka ODO input user adalah {typed_odo}" if typed_odo is not None else "tidak ada angka ODO input user"
    return (
        "Anda adalah validator eviden operasional kendaraan. "
        f"Gambar ini adalah eviden {image_kind}. "
        f"Tanggal pengajuan OPS: {request_date_text}. "
        f"Data pembanding: {expected_text}. "
        "Baca angka odometer jika terlihat, identifikasi apakah ini foto panel odometer yang wajar, "
        "dan beri indikator jika gambar tampak hasil edit/generate AI dari visualnya. "
        "Jawab STRICT JSON tanpa markdown dengan format: "
        '{"odo_reading":"","confidence":"LOW|MEDIUM|HIGH","looks_like_odometer_panel":true,'
        '"edited_or_generated_suspicion":"LOW|MEDIUM|HIGH","summary":"","visible_text":""}'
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
    local_ocr = analyze_ops_image_with_local_ocr(file_path)

    ai_result = analyze_ops_image_with_live_ai(file_path, build_ops_vision_prompt(image_kind, request_date_text, typed_odo))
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
    local_status = "WARN"
    local_extracted_odo = None
    if local_ocr:
        local_extracted_odo = parse_positive_integer(str(local_ocr.get("odo_reading", "")))
        if local_extracted_odo is not None:
            local_notes.append(f"OCR lokal membaca ODO {local_extracted_odo}")
            local_status = "PASS"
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
    if suspicion == "HIGH":
        score -= 20
    elif suspicion == "MEDIUM":
        score -= 10

    if score >= 50:
        final_status = "PASS"
    elif score >= 20:
        final_status = "WARN"
    else:
        final_status = "FAIL"

    notes = [f"skor validasi {score}"] + score_notes + [metadata_summary] + local_notes + ai_notes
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
        return normalize_text(status).upper(), normalize_text(detail)
    return normalize_text(cleaned).upper(), ""


def get_ops_validation_badge(status: str) -> str:
    normalized = normalize_text(status).upper()
    if normalized == "PASS":
        return "🟢 PASS"
    if normalized == "FAIL":
        return "🔴 FAIL"
    return "🟡 WARN"


def build_ops_validation_summary(entry: dict[str, Any]) -> tuple[str, list[str]]:
    checks = [
        ("Plat", split_ops_analysis_value(entry.get("plat evident analysis", ""))),
        ("ODO sebelum", split_ops_analysis_value(entry.get("odo sebelum analysis", ""))),
        ("ODO sesudah", split_ops_analysis_value(entry.get("odo sesudah analysis", ""))),
    ]
    severities = {"": 0, "PASS": 1, "WARN": 2, "FAIL": 3}
    worst_status = "PASS"
    highlights: list[str] = []

    for label, (status, detail) in checks:
        normalized_status = status if status in {"PASS", "WARN", "FAIL"} else ""
        if severities.get(normalized_status, 0) > severities.get(worst_status, 0):
            worst_status = normalized_status or worst_status
        if normalized_status and detail:
            highlights.append(f"{label}: {detail}")

    if not any(status for _, (status, _) in checks):
        worst_status = "WARN"
        highlights.append("Belum ada hasil validasi eviden yang tersedia.")

    return get_ops_validation_badge(worst_status), highlights[:3]


def get_attachment_display_name(value: Any) -> str:
    cleaned = normalize_text(str(value)) if value is not None else ""
    if not cleaned:
        return ""
    return Path(cleaned).name if any(sep in cleaned for sep in ("\\", "/")) else cleaned


def get_next_sbb_request_id() -> str:
    headers = ensure_sbb_sheet_headers()
    request_id_column = find_form_column_index(headers, "request id", "id request", "id")
    if request_id_column is None:
        return f"{OPS_REQUEST_PREFIX}-{datetime.now(LOCAL_TIMEZONE).strftime('%d%m%y')}-001"

    today_code = datetime.now(LOCAL_TIMEZONE).strftime("%d%m%y")
    prefix = f"{OPS_REQUEST_PREFIX}-{today_code}-"
    existing_ids = sbb_sheet_call("col_values", request_id_column)[1:]
    current_count = sum(1 for value in existing_ids if str(value).strip().startswith(prefix))
    return f"{prefix}{current_count + 1:03d}"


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
    headers = ensure_sbb_sheet_headers()
    all_rows = sbb_sheet_call("get_all_values")
    return headers, all_rows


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
    headers, all_rows = get_sbb_headers_and_rows()
    row_index = find_sbb_row_index_by_request_id(request_id, headers, all_rows)
    if row_index is None:
        return None

    row = all_rows[row_index - 1]
    entry: dict[str, Any] = {"row_index": row_index}
    for index, header in enumerate(headers, start=1):
        entry[header.strip().lower()] = row[index - 1].strip() if len(row) >= index else ""
    return entry


def get_ops_selected_names_from_entry(entry: dict[str, Any]) -> list[str]:
    raw_names = normalize_text(str(entry.get("nama teknisi", "")))
    if not raw_names:
        return []
    return [
        normalize_text(item)
        for item in raw_names.split("|")
        if normalize_text(item)
    ]


def get_ops_participant_contacts(entry: dict[str, Any]) -> list[dict[str, str]]:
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
    return {
        normalize_text(str(participant.get("chat_id", "")))
        for participant in get_ops_participant_contacts(entry)
        if normalize_text(str(participant.get("chat_id", "")))
    }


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
    headers, all_rows = get_sbb_headers_and_rows()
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


def build_sbb_summary_text(sbb_data: dict[str, Any]) -> str:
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
    nominal_detail_text = build_nominal_detail_text(
        keperluan_amounts,
        other_detail,
    )
    total_nominal = get_total_nominal_from_amounts(keperluan_amounts) or (parse_positive_integer(str(sbb_data.get("nominal", ""))) or 0)
    keperluan_text = ", ".join(selected_keperluan)
    if "LAINNYA" in selected_keperluan and other_detail:
        keperluan_text = keperluan_text.replace("LAINNYA", f"LAINNYA ({other_detail})")
    lines = [
        f"👥 Nama: {escape(format_display_value(' | '.join(selected_names), sbb_data.get('requester_full_name', 'Belum terhubung')))}",
        f"🆔 NIK: {escape(format_display_value(profile_summary.get('nik'), 'Tidak ditemukan di DATA'))}",
        f"🧾 Keperluan: {escape(format_display_value(keperluan_text, 'Belum dipilih'))}",
        f"📝 Detail keperluan: {escape(format_display_value(other_detail, 'Tidak ada detail tambahan'))}" if "LAINNYA" in selected_keperluan else "",
        f"💰 Nominal total: {escape(format_rupiah(total_nominal))}" if total_nominal else "💰 Nominal total: Belum diisi",
        f"💸 Rincian nominal: {escape(nominal_detail_text)}" if nominal_detail_text else "💸 Rincian nominal: Belum diisi",
        f"🎯 Tujuan: {escape(format_display_value(sbb_data.get('tujuan'), 'Belum diisi'))}",
        f"🚘 Plat: {escape(format_display_value(sbb_data.get('plat'), 'Belum diisi'))}",
        f"📎 Evident plat: {escape(format_display_value(get_attachment_display_name(sbb_data.get('plat_evident_name') or sbb_data.get('plat_evident')), 'Belum diupload'))}",
        f"🧪 Analisa plat: {escape(format_display_value(sbb_data.get('plat_evident_analysis'), 'Belum dianalisa'))}",
        f"🏍️ Jenis: {escape(format_display_value(sbb_data.get('jenis'), 'Belum dipilih'))}",
        f"📟 ODO sebelum: {escape(format_display_value(sbb_data.get('odo_sebelum'), 'Belum diisi'))}",
        f"📎 Evident ODO sebelum: {escape(format_display_value(get_attachment_display_name(sbb_data.get('odo_sebelum_evident_name') or sbb_data.get('odo_sebelum_evident')), 'Belum diupload'))}",
        f"🧠 Analisa ODO sebelum: {escape(format_display_value(sbb_data.get('odo_sebelum_analysis'), 'Belum dianalisa'))}",
        f"🏦 Metode: {escape(format_display_value(sbb_data.get('metode'), 'Belum dipilih'))}",
        f"💳 No Rek: {escape(format_display_value(sbb_data.get('no_rek'), 'Belum diisi'))}",
        f"🏢 STO: {escape(format_display_value(profile_summary.get('sto'), 'Tidak ditemukan di DATA'))}",
        f"🗺️ Service Area: {escape(format_display_value(profile_summary.get('service_area'), 'Tidak ditemukan di DATA'))}",
        f"📎 Evident ODO sesudah: {escape(format_display_value(get_attachment_display_name(sbb_data.get('odo_sesudah_evident_name') or sbb_data.get('odo_sesudah_evident')), 'Belum diupload'))}" if sbb_data.get("odo_sesudah") or sbb_data.get("odo_sesudah_evident") else "",
        f"🧠 Analisa ODO sesudah: {escape(format_display_value(sbb_data.get('odo_sesudah_analysis'), 'Belum dianalisa'))}" if sbb_data.get("odo_sesudah") or sbb_data.get("odo_sesudah_analysis") else "",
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
    requester_name = format_display_value(entry.get("requester full name"), "Tidak diketahui")
    requester_username = normalize_text(str(entry.get("requester username", "")).lstrip("@"))
    if requester_username:
        return f"{requester_name} @{requester_username}"
    return requester_name


def build_ops_distribution_message(
    title: str,
    entry: dict[str, Any],
    extra_lines: list[str] | None = None,
) -> str:
    request_id = normalize_text(str(entry.get("request id", "")))
    validation_badge, validation_highlights = build_ops_validation_summary(entry)
    lines = [
        f"🆔 Request ID: {escape(format_display_value(request_id, 'Belum terbaca'))}",
        f"👤 Pengaju: {escape(build_ops_requester_identity(entry))}",
        f"👥 Nama teknisi: {escape(format_display_value(entry.get('nama teknisi'), 'Tidak diketahui'))}",
        f"🧪 Validasi eviden: {escape(validation_badge)}",
    ]
    if validation_highlights:
        lines.append(f"📋 Sorotan validasi: {escape(' | '.join(validation_highlights))}")
    if extra_lines:
        lines.extend([line for line in extra_lines if line])
    return (
        f"{report_title(title)}\n\n"
        f"{REPORT_SEPARATOR}\n"
        + "\n".join(lines)
        + "\n\n"
        + report_section("FORM REQUEST OPS", build_sbb_summary_text(entry))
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


async def send_ops_notifications_to_targets(
    bot_instance: Any,
    title: str,
    entry: dict[str, Any],
    *,
    extra_lines: list[str] | None = None,
    include_odo_before_evident: bool = False,
    include_bukti_tf_for_full_targets: bool = False,
) -> None:
    message_text = build_ops_distribution_message(title, entry, extra_lines=extra_lines)
    request_id = normalize_text(str(entry.get("request id", "")))
    odo_before_path = normalize_text(str(entry.get("odo sebelum evident", "")))
    bukti_tf_path = normalize_text(str(entry.get("bukti tf", "")))

    for target in get_ops_report_targets():
        chat_id = target["chat_id"]
        try:
            await bot_instance.send_message(
                chat_id=chat_id,
                text=message_text,
                parse_mode="HTML",
            )
        except Exception as exc:
            logger.warning("Gagal mengirim laporan OPS ke %s", chat_id, exc_info=exc)
            continue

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
    include_reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    message_text = build_ops_distribution_message(title, entry, extra_lines=extra_lines)
    for participant in get_ops_participant_contacts(entry):
        chat_id = normalize_text(participant.get("chat_id", ""))
        if not chat_id:
            continue
        try:
            await bot_instance.send_message(
                chat_id=chat_id,
                text=message_text,
                parse_mode="HTML",
                reply_markup=include_reply_markup,
            )
        except Exception as exc:
            logger.warning("Gagal mengirim notifikasi OPS ke peserta %s", chat_id, exc_info=exc)


async def send_ops_notifications_to_approvers(
    bot_instance: Any,
    title: str,
    entry: dict[str, Any],
    *,
    extra_lines: list[str] | None = None,
    include_reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    message_text = build_ops_distribution_message(title, entry, extra_lines=extra_lines)
    approvers = get_ops_approver_contacts()
    if not approvers:
        logger.warning("Tidak ada approver OPS aktif (HSA/OSA/KORLAP) yang punya chat ID di DATA.")
        return

    for approver in approvers:
        chat_id = normalize_text(approver.get("chat_id", ""))
        if not chat_id:
            continue
        try:
            await bot_instance.send_message(
                chat_id=chat_id,
                text=message_text,
                parse_mode="HTML",
                reply_markup=include_reply_markup,
            )
        except Exception as exc:
            logger.warning("Gagal mengirim notifikasi OPS ke approver %s", chat_id, exc_info=exc)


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

        headers = ensure_log_sheet_headers()
        row = build_log_row_from_headers(headers, payload)
        log_sheet_call("append_row", row, value_input_option="USER_ENTERED")

        if payload["chat_id"]:
            update_data_telegram_contact_by_chat_id(payload["chat_id"], payload["username"])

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
    insert_index: int,
    quote: str,
    terlambat: bool,
) -> str:
    late_prefix = (
        f"⚠️ Absen tercatat lewat dari jam {LATE_CUTOFF_HOUR:02d}:00.\n"
        if terlambat
        else ""
    )
    return (
        late_prefix
        + f"✅ Data berhasil disimpan di baris {insert_index}.\n\n"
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


def get_last_column_letter(column_count: int) -> str:
    result = ""
    while column_count > 0:
        column_count, remainder = divmod(column_count - 1, 26)
        result = chr(65 + remainder) + result
    return result


def find_first_empty_row(headers: list[str]) -> int:
    last_column_letter = get_last_column_letter(len(headers))
    data_rows = sheet_call("get", f"A2:{last_column_letter}")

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

    evident_column = get_evident_column_index(headers)
    if evident_column is None:
        return False

    existing_values = sheet_call("col_values", evident_column)[1:]
    return any(file_unique_id in str(value) for value in existing_values if value)


def is_duplicate_teknisi_on_same_date(
    nama_teknisi: str,
    tanggal_absen: str,
    headers: list[str],
) -> bool:
    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)

    if nama_column is None or tanggal_column is None:
        return False

    all_rows = sheet_call("get_all_values")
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
    _, chat_id_column = get_telegram_columns_from_form(headers)
    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)

    if chat_id_column is None or tanggal_column is None:
        return {}

    all_rows = sheet_call("get_all_values")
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
    nama_column = get_nama_teknisi_column_index(headers)
    timestamp_column = get_timestamp_column_index(headers)
    if nama_column is None or timestamp_column is None:
        return 0

    total_late = 0
    all_rows = sheet_call("get_all_values")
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
    ranking: list[tuple[str, int]] = []
    nama_unik = get_teknisi_options()

    for nama_teknisi in nama_unik:
        total_late = count_late_submissions_for_teknisi(nama_teknisi, headers)
        if total_late > 0:
            ranking.append((nama_teknisi, total_late))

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


def get_target_absen_date(now: datetime | None = None) -> datetime:
    current = now or datetime.now(LOCAL_TIMEZONE)
    if current.hour >= 22:
        target = current + timedelta(days=1)
    else:
        target = current
    return target.replace(hour=0, minute=0, second=0, microsecond=0)


def build_absen_stats(target_date: datetime | None = None) -> dict[str, Any]:
    target = target_date or get_target_absen_date()
    tanggal_absen = target.strftime("%d/%m/%Y")
    headers = sheet_call("row_values", 1)
    semua_teknisi = get_teknisi_options()
    hadir_hari_ini = get_absen_today_map(headers, tanggal_absen)
    belum_absen_list = [nama for nama in semua_teknisi if nama not in hadir_hari_ini]
    belum_absen_unik = list(dict.fromkeys(belum_absen_list))

    telat_count = 0
    tepat_waktu_count = 0
    nama_column = get_nama_teknisi_column_index(headers)
    tanggal_column = get_tanggal_absen_column_index(headers)
    timestamp_column = get_timestamp_column_index(headers)
    if nama_column is not None and tanggal_column is not None and timestamp_column is not None:
        all_rows = sheet_call("get_all_values")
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
        "belum_absen_list": belum_absen_unik,
        "hadir_count": hadir_count,
        "belum_count": belum_count,
        "tepat_waktu_count": tepat_waktu_count,
        "telat_count": telat_count,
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
    sync_absent_to_rekap(target_date)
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
        f"🟢 Di bawah jam 07:00: {stats['tepat_waktu_count']}\n"
        f"🟡 Telat absen: {stats['telat_count']}\n\n"
        f"===============\n"
        f"📊 Persentase hadir per JOB ID REAL:\n"
        f"{laporan_job_real_hadir}\n\n"
        f"===============\n"
        f"📋 Laporan teknisi yang belum absen:\n"
        f"{belum_preview}\n\n"
        f"===============\n"
        f"Absen lensa sudah bisa dimulai dari jam 00:00."
    )


def build_pretty_reminder_message(target_date: datetime | None = None) -> str:
    sync_absent_to_rekap(target_date)
    stats = build_absen_stats(target_date)
    target = target_date or get_target_absen_date()
    laporan_job_real_hadir = build_job_real_report_lines(
        stats["job_real_stats"],
        "persen_hadir",
    )
    ringkasan_utama = (
        f"✅ Sudah absen: {stats['hadir_count']} ({stats['persen_hadir']}%)\n"
        f"❌ Belum absen: {stats['belum_count']} ({stats['persen_belum']}%)\n"
        f"🟢 Di bawah jam 07:00: {stats['tepat_waktu_count']}\n"
        f"🟡 Telat absen: {stats['telat_count']}"
    )
    belum_preview = build_belum_absen_names_report(
        stats["belum_absen_list"],
        stats["job_real_stats"],
    )
    return (
        f"{report_title('🔔 PENGINGAT ABSEN LENSA')}\n"
        f"📅 Tanggal absen: {stats['tanggal_absen']}\n"
        f"⏳ {format_remaining_time(target)}\n\n"
        f"{report_section('RINGKASAN UTAMA', ringkasan_utama)}\n\n"
        f"{report_section('PERSENTASE HADIR PER JOB ID REAL', laporan_job_real_hadir)}\n\n"
        f"{report_section('LAPORAN TEKNISI YANG BELUM ABSEN', belum_preview)}\n\n"
        f"{REPORT_SEPARATOR}\n"
        f"Absen lensa sudah bisa dimulai dari jam 00:00."
    )


def build_pretty_belum_absen_message(target_date: datetime | None = None) -> str:
    stats = build_absen_stats(target_date)
    if not stats["belum_absen_list"]:
        return (
            f"{report_title('📋 LAPORAN BELUM ABSEN')}\n"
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
        f"👥 Total teknisi: {stats['total_count']}\n"
        f"⏳ {format_remaining_time(target_date or get_target_absen_date())}"
    )
    return (
        f"{report_title('📋 LAPORAN BELUM ABSEN')}\n"
        f"📅 Tanggal: {stats['tanggal_absen']}\n\n"
        f"{report_section('RINGKASAN', ringkasan)}\n\n"
        f"{report_section('NAMA TEKNISI YANG BELUM ABSEN', belum_preview)}"
    )


def build_pretty_rekap_absen_message(target_date: datetime | None = None) -> str:
    sync_absent_to_rekap(target_date)
    stats = build_absen_stats(target_date)
    title = f"📋 REKAP ABSEN TANGGAL {stats['tanggal_absen']}"
    laporan_grup = build_group_status_report(target_date)
    ringkasan = (
        f"🟢 Absen di bawah jam 7 pagi: {stats['tepat_waktu_count']}\n"
        f"🟡 Telat absen: {stats['telat_count']}\n"
        f"🔴 Belum absen: {stats['belum_count']} ({stats['persen_belum']}%)\n"
        f"✅ Sudah absen: {stats['hadir_count']} ({stats['persen_hadir']}%)\n"
        f"👥 Total teknisi: {stats['total_count']}"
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
        "Saya bisa bantu jawab dari sheet DATA, FORM ABSEN, REKAP, LOG, dan Google Drive.\n\n"
        "Contoh pertanyaan:\n"
        f"{contoh}"
    )


def build_menu_message() -> str:
    umum = "\n".join(
        [
            "/start - info awal bot",
            "/menu - tampilkan menu bantuan",
            "/ping - cek bot aktif",
            "/isi - input absen teknisi",
            "/ops - request uang operasional",
            "/opsselesai - tutup OPS approved dengan ODO sesudah + nota",
            "/batal - batalkan input berjalan",
        ]
    )
    monitoring = "\n".join(
        [
            "/statussaya - cek status absen akun Telegram ini",
            "/laporansaya - lihat riwayat absen pribadi",
            "/opssaya - lihat riwayat request operasional saya",
            "/cari &lt;nama/nik&gt; - cari teknisi cepat",
            "/leaderboard - ranking teknisi paling disiplin",
            "/belumabsen - daftar teknisi yang belum absen",
            "/rekapabsen - rekap absen harian",
            "/rekaptelat - ranking teknisi paling sering telat",
        ]
    )
    pintar = "\n".join(
        [
            "/ai siapa yang belum absen hari ini",
            "/aireset - reset sesi AI live",
            "/ai data NUGROHO ATMOJO",
            "/ai drive SOP LENSA",
            "/approveops REQUEST_ID - approve OPS + bukti TF (owner)",
            "/rejectops REQUEST_ID alasan - tolak OPS (owner)",
            "/broadcastjob B2C isi pesan (owner)",
            "/rekapops - rekap request operasional (owner)",
            "/pendingapproval - daftar akun pending owner",
            "/approveakun NIK - approve akun pending",
            "/rejectakun NIK alasan - tolak akun pending",
        ]
    )
    return (
        f"{report_title('📚 MENU BOT ABSEN LENSA')}\n\n"
        f"{report_section('MENU UTAMA', umum)}\n\n"
        f"{report_section('MONITORING CEPAT', monitoring)}\n\n"
        f"{report_section('FITUR PINTAR', pintar)}"
    )


def build_status_saya_message(chat_id: str, username: str) -> str:
    matched_names = find_teknisi_by_telegram_identity(chat_id=chat_id, username=username)
    if not matched_names:
        return (
            f"{report_title('🙋 STATUS SAYA')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "Akun Telegram ini belum terhubung ke nama teknisi di sheet DATA.\n"
            "Silakan lakukan /isi sekali atau isi USERNAME/CHAT ID di sheet DATA."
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

    return (
        f"{report_title('🏆 LEADERBOARD DISIPLIN')}\n\n"
        f"{report_section('PERINGKAT TEKNISI PALING DISIPLIN', '\n'.join(lines))}"
    )


def build_riwayat_saya_message(chat_id: str, username: str, limit: int = 7) -> str:
    matched_names = find_teknisi_by_telegram_identity(chat_id=chat_id, username=username)
    if not matched_names:
        return (
            f"{report_title('🗂️ RIWAYAT ABSEN SAYA')}\n\n"
            f"{REPORT_SEPARATOR}\n"
            "Akun Telegram ini belum terhubung ke nama teknisi di sheet DATA."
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
            f"❌ NIK {escape(nik_match.group(0))} tidak ditemukan di sheet DATA."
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
        "Saya belum menemukan jawaban yang cocok dari sheet saat ini.\n\n"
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
        f"{report_title('🔔 PENGINGAT ABSEN LENSA PERSONAL')}\n"
        f"👤 {escape(nama_teknisi)}\n"
        f"📅 Tanggal absen: {tanggal_absen}\n"
        f"🧰 JOB ID REAL: {escape(profile.get('real_job', '-') or '-')}\n"
        f"🏢 STO: {escape(profile.get('sto', '-') or '-')}\n"
        f"⏳ {escape(format_remaining_time(target))}\n\n"
        f"{REPORT_SEPARATOR}\n"
        f"Absensi lensa Anda belum tercatat. Mohon segera lakukan absen sebelum jam {LATE_CUTOFF_HOUR:02d}:00 WIB."
    )


async def send_personal_belum_absen_reminders(
    bot: Any,
    target_date: datetime | None = None,
) -> None:
    stats = build_absen_stats(target_date)
    for nama in stats["belum_absen_list"]:
        contact = get_teknisi_telegram_contact(nama)
        chat_id = str(contact.get("chat_id", "")).strip()
        username = str(contact.get("username", "")).strip().lstrip("@")
        if not chat_id:
            continue

        personal_message = build_personal_belum_absen_message(nama, target_date)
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


async def send_final_report_to_group(
    bot: Any,
    chat_id: str,
    target_date: datetime | None = None,
) -> None:
    headers = sheet_call("row_values", 1)
    messages = [
        build_pretty_final_report_intro(target_date),
        build_pretty_belum_absen_message(target_date),
        build_pretty_rekap_absen_message(target_date),
        build_pretty_rekap_telat_message(headers),
    ]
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
    await log_bot_usage(update, "/start", bot=context.bot)
    await update.message.reply_text(
        "🤖 Absen Lensa sebelum jam 07:00 pagi.\n"
        "Gunakan /isi untuk input absen.\n"
        "Gunakan /menu untuk melihat fitur lengkap bot.",
        reply_markup=ReplyKeyboardRemove(),
    )


async def isi(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return ConversationHandler.END
    await log_bot_usage(update, "/isi", bot=context.bot)
    context.user_data.clear()
    teknisi_options = get_available_teknisi_options_for_today()
    headers = sheet_call("row_values", 1)
    target_date = get_target_absen_date()
    tanggal_absen = target_date.strftime("%d/%m/%Y")
    if not teknisi_options:
        await update.message.reply_text(
            "✅ Semua teknisi untuk tanggal target ini sudah tercatat absen.",
            reply_markup=ReplyKeyboardRemove(),
        )
        return ConversationHandler.END

    if update.effective_user is not None:
        telegram_id = str(update.effective_user.id)
        duplicate_user_absen = get_telegram_user_absen_for_date(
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

        resolution = resolve_teknisi_for_absen(
            chat_id=telegram_id,
            username=update.effective_user.username or "",
        )
        status = resolution["status"]
        if status == "resolved":
            nama_teknisi = resolution["nama_teknisi"]
            form_data = initialize_form_data_for_teknisi(context, nama_teknisi)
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

    teknisi_options = get_current_isi_teknisi_options(context)
    nama_teknisi = normalize_text(update.message.text)
    if nama_teknisi not in teknisi_options:
        await update.message.reply_text(
            "⚠️ Nama teknisi tidak ada di daftar. Silakan pilih dari tombol yang tersedia.",
            reply_markup=make_keyboard(teknisi_options),
        )
        return STATE_TEKNISI

    form_data = initialize_form_data_for_teknisi(context, nama_teknisi)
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
    sto_options = get_pending_sto_options()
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
    service_area_options = get_pending_service_area_options()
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

    try:
        headers = sheet_call("row_values", 1)

        if update.message.photo:
            file_unique_id = update.message.photo[-1].file_unique_id
        else:
            file_unique_id = update.message.document.file_unique_id

        if is_duplicate_evident(file_unique_id, headers):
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
            form_data["stream"] = get_auto_stream_for_teknisi(form_data.get("nama_teknisi", ""))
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
        form_data["jumlah_telat"] = str(
            count_late_submissions_for_teknisi(
                form_data["nama_teknisi"],
                headers,
            )
            + (1 if terlambat else 0)
        )

        if is_duplicate_teknisi_on_same_date(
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

        if form_data["telegram_id"] and is_duplicate_telegram_user_on_same_date(
            form_data["telegram_id"],
            form_data["tanggal_absen"],
            headers,
        ):
            existing_absen = get_telegram_user_absen_for_date(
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
        teknisi_profile = get_teknisi_profile(form_data["nama_teknisi"])
        form_data["nik"] = teknisi_profile["nik"]
        form_data["real_job"] = teknisi_profile["real_job"]
        form_data["job_tactical"] = teknisi_profile["job_tactical"]
        form_data["sto"] = teknisi_profile["sto"]
        form_data["telegram_user"] = (
            update.effective_user.username or update.effective_user.full_name
        )
        update_data_telegram_contact_for_teknisi(
            form_data["nama_teknisi"],
            update.effective_user.username or "",
            form_data["telegram_id"],
        )

        row = build_row_from_headers(headers, form_data)
        insert_index = find_first_empty_row(headers)
        sheet_call(
            "insert_row",
            row,
            index=insert_index,
            value_input_option="USER_ENTERED",
        )
        update_rekap_for_status(
            nama_teknisi=form_data["nama_teknisi"],
            nik=form_data.get("nik", ""),
            tanggal_absen=form_data["tanggal_absen"],
            status_code=get_rekap_status_code(form_data["keterangan"]),
        )

        quote = random.choice(KATA_BIJAK)
        success_message = build_submit_success_message(
            form_data,
            insert_index,
            quote,
            terlambat,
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
                f"{form_data['tanggal_absen']} | row {insert_index}"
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
        await log_bot_usage(update, "/menu", bot=context.bot)
        await update.message.reply_text(
            build_menu_message(),
            parse_mode="HTML",
        )


async def status_saya(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None or update.effective_user is None:
        return

    try:
        await log_bot_usage(update, "/statussaya", bot=context.bot)
        await update.message.reply_text(
            build_status_saya_message(
                str(update.effective_user.id),
                update.effective_user.username or "",
            ),
            parse_mode="HTML",
        )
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
        await update.message.reply_text(
            build_local_ai_response(query),
            parse_mode="HTML",
        )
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
        await update.message.reply_text(
            build_leaderboard_message(),
            parse_mode="HTML",
        )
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
        await update.message.reply_text(
            build_riwayat_saya_message(
                str(update.effective_user.id),
                update.effective_user.username or "",
            ),
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.exception("Gagal mengambil riwayat pribadi", exc_info=exc)
        await update.message.reply_text(
            "❌ Gagal mengambil riwayat absensi pribadi."
        )


def is_owner_user(update: Update) -> bool:
    return update.effective_user is not None and str(update.effective_user.id) == str(OWNER_CHAT_ID)


async def pending_approval_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return

    if not is_owner_user(update):
        await update.message.reply_text("⛔ Menu ini khusus owner.")
        return

    try:
        await log_bot_usage(update, "/pendingapproval", bot=context.bot)
        await update.message.reply_text(
            build_pending_approval_list_message(get_pending_approval_entries()),
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.exception("Gagal mengambil daftar pending approval", exc_info=exc)
        await update.message.reply_text(
            "❌ Gagal mengambil daftar pending approval."
        )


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

        headers = data_sheet_call("row_values", 1)
        all_rows = data_sheet_call("get_all_values")
        target_row_index = find_data_row_index_by_nik(pending_entry["nik"], headers, all_rows)
        if target_row_index is None:
            await update.message.reply_text(
                f"❌ NIK {pending_entry['nik']} tidak ditemukan di sheet DATA."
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

        update_data_contact_row(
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
    available_names = [name for name in get_teknisi_options(available_only=False) if name not in selected_names]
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


async def sbb_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.effective_user is None:
        return ConversationHandler.END

    await log_bot_usage(update, "/ops", bot=context.bot)
    context.user_data.pop("sbb_data", None)
    linked_names = find_teknisi_by_telegram_identity(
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
    available_names = [name for name in get_teknisi_options(available_only=False) if name not in selected_names]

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
    await update.message.reply_text(
        "📎 Kirim evident plat kendaraan dalam bentuk FILE, bukan foto biasa.",
        reply_markup=ReplyKeyboardRemove(),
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

    request_id = context.user_data.get("sbb_data", {}).get("preview_request_id", "") or get_next_sbb_request_id()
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
        "🏍️ Pilih jenis kendaraan:\n"
        f"🧪 Analisa plat: {plat_analysis}",
        reply_markup=make_dynamic_keyboard(SBB_JENIS_OPTIONS, placeholder="Pilih jenis"),
    )
    return STATE_SBB_JENIS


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
    await update.message.reply_text(
        "📎 Kirim evident ODO sebelum dalam bentuk FILE, bukan foto biasa.",
        reply_markup=ReplyKeyboardRemove(),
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

    request_id = context.user_data.get("sbb_data", {}).get("preview_request_id", "") or get_next_sbb_request_id()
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
        "🏦 Pilih metode pembayaran yang diinginkan:\n"
        f"🧠 Analisa ODO sebelum: {odo_before_analysis}",
        reply_markup=make_dynamic_keyboard(SBB_METODE_OPTIONS, placeholder="Pilih metode"),
    )
    return STATE_SBB_METODE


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
    request_id = sbb_data.get("preview_request_id", "") or get_next_sbb_request_id()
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
        "odo_sebelum_evident": sbb_data.get("odo_sebelum_evident", ""),
        "odo_sebelum_analysis": sbb_data.get("odo_sebelum_analysis", ""),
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
    repeat_request_relevance_text = build_ops_repeat_request_relevance_text(payload)

    headers = ensure_sbb_sheet_headers()
    row = build_sbb_row_from_headers(headers, payload)
    sbb_sheet_call("append_row", row, value_input_option="USER_ENTERED")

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

    if broadcast_notifications:
        await send_ops_notifications_to_approvers(
            context.bot,
            "🧾 REQUEST OPS BARU",
            payload,
            extra_lines=[
                f"👤 Pengaju: {escape(format_display_value(update.effective_user.full_name, 'Tidak diketahui'))}"
                + (f" @{escape(update.effective_user.username)}" if update.effective_user.username else ""),
                f"💬 Chat ID: {escape(str(update.effective_user.id))}",
                "📢 Status: PENDING",
                "Hanya approver berstatus HSA, OSA, atau KORLAP yang bisa memproses request ini.",
                f"{report_section('RELEVANSI OPS ULANG', repeat_request_relevance_text)}",
            ],
            include_reply_markup=build_sbb_owner_inline_keyboard(request_id),
        )

    await send_ops_notifications_to_participants(
        context.bot,
        "🧾 REQUEST OPS BARU",
        payload,
        extra_lines=[
            f"📌 Status: {escape(format_display_value(payload.get('status'), 'PENDING'))}",
            f"💰 Nilai request: {escape(format_rupiah(payload.get('nominal', '0')))}",
            f"{report_section('RELEVANSI OPS ULANG', repeat_request_relevance_text)}",
        ],
    )

    if broadcast_notifications:
        await send_ops_notifications_to_targets(
            context.bot,
            "🧾 REQUEST OPS BARU",
            payload,
            extra_lines=[
                f"📌 Status: {escape(format_display_value(payload.get('status'), 'PENDING'))}",
                f"💰 Nilai request: {escape(format_rupiah(payload.get('nominal', '0')))}",
                f"{report_section('RELEVANSI OPS ULANG', repeat_request_relevance_text)}",
            ],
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
    entry = get_sbb_request_entry(request_id)
    target_message = update.effective_message
    if target_message is None:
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

    file_name, file_path = await save_sbb_file(update, request_id, "bukti_tf")
    now_text = datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S")
    approved_by = (
        f"{update.effective_user.full_name} (@{update.effective_user.username})"
        if update.effective_user and update.effective_user.username
        else (update.effective_user.full_name if update.effective_user else "")
    )
    update_sbb_row_fields(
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
    updated_entry = get_sbb_request_entry(request_id) or {}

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
        extra_lines=[
            f"💰 Nominal approved: {escape(format_rupiah(approval_data.get('nominal_approved', '0')))}",
            f"✅ Approval by: {escape(format_display_value(approved_by, 'Belum tercatat'))}",
            "Dana operasional sudah di-approve.",
            "Setelah selesai, silakan kirim /opsselesai untuk input ODO sesudah dan nota.",
        ],
        include_reply_markup=build_sbb_requester_inline_keyboard(request_id),
    )

    await send_ops_notifications_to_targets(
        context.bot,
        "✅ REQUEST OPS DI-APPROVE",
        updated_entry,
        extra_lines=[
            f"💰 Nominal approved: {escape(format_rupiah(approval_data.get('nominal_approved', '0')))}",
            f"✅ Approval by: {escape(format_display_value(approved_by, 'Belum tercatat'))}",
            "📢 Status: APPROVED",
        ],
        include_odo_before_evident=True,
        include_bukti_tf_for_full_targets=True,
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
    entry = get_sbb_request_entry(request_id)
    if entry is None:
        await update.message.reply_text("❌ Request OPS tidak ditemukan.")
        return

    update_sbb_row_fields(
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
    updated_entry = get_sbb_request_entry(request_id) or entry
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
    entry = get_sbb_request_entry(request_id)
    if entry is None:
        await query.message.reply_text("❌ Request OPS tidak ditemukan.")
        return

    reason = "Ditolak owner via tombol Telegram."
    update_sbb_row_fields(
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
    updated_entry = get_sbb_request_entry(request_id) or entry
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
    pending_entries = get_sbb_pending_completion_entries(str(update.effective_user.id))
    if not pending_entries:
        await update.message.reply_text(
            "✅ Tidak ada request OPS berstatus APPROVED yang menunggu penutupan dari akun ini."
        )
        return ConversationHandler.END

    if request_id_arg:
        matched_entry = next(
            (entry for entry in pending_entries if normalize_text(entry.get("request id", "")).upper() == request_id_arg),
            None,
        )
        if matched_entry is None:
            await update.message.reply_text("❌ Request ID tidak ditemukan atau belum berstatus APPROVED.")
            return ConversationHandler.END
        context.user_data["sbb_completion"] = {"request_id": request_id_arg}
        await update.message.reply_text(
            f"🧾 Penutupan request OPS {request_id_arg}\n"
            "Masukkan ODO sesudah:",
            reply_markup=ReplyKeyboardRemove(),
        )
        return STATE_SBB_COMPLETE_ODO

    context.user_data["sbb_completion_options"] = [entry.get("request id", "") for entry in pending_entries]
    await update.message.reply_text(
        build_sbb_pending_completion_message(pending_entries)
        + "\n\nPilih REQUEST ID yang ingin ditutup:",
        parse_mode="HTML",
        reply_markup=make_dynamic_keyboard(
            [entry.get("request id", "") for entry in pending_entries],
            placeholder="Pilih REQUEST ID",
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

    entry = get_sbb_request_entry(request_id)
    if entry is None:
        await target_message.reply_text("❌ Request OPS tidak ditemukan.")
        return ConversationHandler.END
    if entry.get("status", "").upper() != "APPROVED":
        await target_message.reply_text(
            f"⚠️ Request {request_id} belum siap ditutup karena status saat ini: {entry.get('status', '-')}"
        )
        return ConversationHandler.END

    context.user_data["sbb_completion"] = {"request_id": request_id}
    await target_message.reply_text(
        f"🧾 Penutupan request OPS {request_id}\nMasukkan ODO sesudah:",
        reply_markup=ReplyKeyboardRemove(),
    )
    return STATE_SBB_COMPLETE_ODO


async def sbb_complete_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query is None:
        return ConversationHandler.END

    await query.answer()
    _, _, request_id = (query.data or "").split(":", 2)
    entry = get_sbb_request_entry(request_id)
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

    context.user_data["sbb_completion"] = {"request_id": selected_request_id}
    return await begin_sbb_completion_flow(update, context, selected_request_id)


async def sbb_complete_odo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or update.message.text is None:
        return STATE_SBB_COMPLETE_ODO

    odo_after = parse_positive_integer(update.message.text)
    if odo_after is None:
        await update.message.reply_text("⚠️ ODO sesudah tidak valid.")
        return STATE_SBB_COMPLETE_ODO

    request_id = context.user_data.get("sbb_completion", {}).get("request_id", "")
    entry = get_sbb_request_entry(request_id)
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
    await update.message.reply_text(
        "📎 Kirim evident ODO sesudah dalam bentuk FILE, bukan foto biasa.",
        reply_markup=ReplyKeyboardRemove(),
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

    entry = get_sbb_request_entry(request_id)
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
        "📎 Kirim nota / bukti pembelian operasional dalam bentuk foto atau file.\n"
        f"🧠 Analisa ODO sesudah: {odo_after_analysis}",
        reply_markup=ReplyKeyboardRemove(),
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
    completed_at = datetime.now(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S")
    update_sbb_row_fields(
        request_id,
        {
            "status": "COMPLETED",
            "odo sesudah": str(completion_data.get("odo_sesudah", "")),
            "odo sesudah evident": completion_data.get("odo_sesudah_evident", ""),
            "odo sesudah analysis": completion_data.get("odo_sesudah_analysis", ""),
            "nota": file_path,
            "completed at": completed_at,
        },
    )
    updated_entry = get_sbb_request_entry(request_id) or {}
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
        detail=f"{request_id} | ODO sesudah {completion_data.get('odo_sesudah', '')} | nota {file_name}",
        bot=context.bot,
    )

    await update.message.reply_text(
        f"✅ Request {request_id} berhasil ditutup.\n"
        f"📟 ODO sesudah: {completion_data.get('odo_sesudah', '')}\n"
        f"📎 Nota: {file_name}",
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
            f"📎 Nota: {escape(file_name)}",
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
            f"📎 Nota: {escape(file_name)}",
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
    return ConversationHandler.END


async def sbb_saya_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None or update.effective_user is None:
        return

    try:
        await log_bot_usage(update, "/opssaya", bot=context.bot)
        await update.message.reply_text(
            build_sbb_saya_message(str(update.effective_user.id)),
            parse_mode="HTML",
        )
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
        await update.message.reply_text(
            build_sbb_recap_message(),
            parse_mode="HTML",
        )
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
        await update.message.reply_text(
            build_pretty_belum_absen_message(),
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
        await update.message.reply_text(
            build_pretty_rekap_absen_message(),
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
        headers = sheet_call("row_values", 1)
        await update.message.reply_text(
            build_pretty_rekap_telat_message(headers),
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
        sync_absent_to_rekap()
        await update.message.reply_text(
            "✅ Sheet REKAP berhasil disinkronkan."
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
        message = build_pretty_reminder_message()
        await context.bot.send_message(
            chat_id=GROUP_CHAT_ID,
            text=message,
            parse_mode="HTML",
        )
        await log_bot_usage(
            None,
            "AUTO_REMINDER",
            status="SENT",
            detail="Reminder grup otomatis berhasil dikirim",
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


async def sync_rekap_periodic(context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        sync_absent_to_rekap()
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
        message = build_pretty_reminder_message()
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


async def handle_error(
    update: object,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    logger.exception("Unhandled bot error", exc_info=context.error)


def build_application() -> Application:
    return (
        ApplicationBuilder()
        .token(TOKEN)
        .concurrent_updates(False)
        .build()
    )


def register_reminder_jobs(app: Application) -> None:
    if app.job_queue is None:
        logger.warning("Job queue tidak tersedia, reminder otomatis tidak aktif")
        return

    for hour in REKAP_SYNC_HOURS:
        app.job_queue.run_daily(
            sync_rekap_periodic,
            time=dt_time(hour=hour, minute=0, second=0, tzinfo=LOCAL_TIMEZONE),
            name=f"sync_rekap_{hour:02d}00",
        )

    if not GROUP_CHAT_ID:
        logger.warning("TELEGRAM_GROUP_CHAT_ID belum diisi, reminder grup tidak aktif")
        return

    for hour in REMINDER_HOURS:
        app.job_queue.run_daily(
            send_group_reminder,
            time=dt_time(hour=hour, minute=0, second=0, tzinfo=LOCAL_TIMEZONE),
            name=f"reminder_{hour:02d}00",
        )

    for hour in PERSONAL_REMINDER_HOURS:
        app.job_queue.run_daily(
            send_personal_reminder_job,
            time=dt_time(hour=hour, minute=30, second=0, tzinfo=LOCAL_TIMEZONE),
            name=f"personal_reminder_{hour:02d}30",
        )

    app.job_queue.run_daily(
        send_group_final_report,
        time=dt_time(hour=14, minute=0, second=0, tzinfo=LOCAL_TIMEZONE),
        name="final_report_1400",
    )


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
                MessageHandler((filters.PHOTO | filters.Document.ALL) & ~filters.COMMAND, sbb_plat_evident)
            ],
            STATE_SBB_JENIS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_jenis)
            ],
            STATE_SBB_ODO: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, sbb_odo)
            ],
            STATE_SBB_ODO_EVIDENT: [
                MessageHandler((filters.PHOTO | filters.Document.ALL) & ~filters.COMMAND, sbb_odo_evident)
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
                MessageHandler((filters.PHOTO | filters.Document.ALL) & ~filters.COMMAND, sbb_complete_odo_evident)
            ],
            STATE_SBB_COMPLETE_NOTA: [
                MessageHandler((filters.PHOTO | filters.Document.ALL) & ~filters.COMMAND, sbb_complete_nota)
            ],
        },
        fallbacks=[CommandHandler("batal", batal)],
        allow_reentry=True,
        name="sbb_completion_form",
        persistent=False,
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("menu", menu_command))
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
    app.add_handler(form_handler)
    app.add_handler(sbb_handler)
    app.add_handler(sbb_approval_handler)
    app.add_handler(sbb_completion_handler)
    app.add_error_handler(handle_error)
    register_reminder_jobs(app)

    logger.info("Bot starting")
    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=False,
    )


if __name__ == "__main__":
    main()
