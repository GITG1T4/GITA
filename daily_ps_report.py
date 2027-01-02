import asyncio
import base64
import html
import logging
import re
import time
from datetime import datetime
from pathlib import Path

import bima_hybrid_store
import manual_productivity
import postgres_store

ROOT = Path(__file__).resolve().parent
HOURS = (12, 15, 18, 21)
ASSESSMENT_HOUR = 18
TARGET = 3
LABELS = ("Perlu konseling", "Peringatan keras", "Kurang produktif", "Sesuai target", "Mantap jiwa")
WITHOUT_ORDER = "Tanpa order"
TONES = {
    "Perlu konseling": ("🔴", "danger"),
    "Peringatan keras": ("🟠", "alert"),
    "Kurang produktif": ("🟡", "warn"),
    "Sesuai target": ("🟢", "good"),
    "Mantap jiwa": ("🔵", "great"),
    WITHOUT_ORDER: ("⚪", "neutral"),
}
PRESENT = {"M", "MASUK", "H", "HADIR", "PRESENT"}
OFF = {"L", "LIBUR", "OFF"}
BLOCKED = {"BLOCKED", "QUEUE", "REJECTED"}
SERVICE_AREAS = ["SA PALANGKARAYA", "SA MUARA TEWEH"]
SOURCE_CHECKS = 18
SOURCE_CHECK_SECONDS = 10
CAPTION_LIMIT = 1000
MESSAGE_LIMIT = 3500
MESSAGE_THREAD_ID = 193

logger = logging.getLogger(__name__)


def category(total):
    return LABELS[min(max(int(total or 0), 0), 4)]


def load_day_rows(day, **filters):
    metrics = postgres_store.fetch_performance_dashboard(start_date=day, end_date=day, grain="two_hour", **filters)
    profiles = {postgres_store.normalize_nik(t.get("nik")): t for t in postgres_store.fetch_technicians(active_only=False, include_archived=True)}
    latest = {}
    for entry in postgres_store.fetch_jadwal_kehadiran_for_month(day.year, day.month):
        if str(entry.get("schedule_date"))[:10] != day.isoformat():
            continue
        nik = postgres_store.normalize_nik(entry.get("nik"))
        if nik not in profiles or not profiles[nik].get("active", True) or profiles[nik].get("archived_at"):
            continue
        version = (str(entry.get("input_timestamp") or entry.get("updated_at") or ""), int(entry.get("id") or 0))
        if nik not in latest or version > latest[nik][0]:
            latest[nik] = (version, entry)
    statuses = {nik: str(entry.get("status") or "").strip().upper() for nik, (_, entry) in latest.items()}
    rows = {postgres_store.normalize_nik(row.get("technician_nik")): dict(row) for row in metrics.get("technician_rows", [])}
    for nik, status in statuses.items():
        if nik not in rows and status in PRESENT | OFF:
            rows[nik] = {"technician_nik": nik, "technician_name": profiles[nik].get("full_name") or latest[nik][1].get("full_name") or nik, "sto": profiles[nik].get("sto") or ""}
    for nik, row in rows.items():
        profile = profiles.get(nik, {})
        row.update(
            scheduled_on_h=statuses.get(nik) in PRESENT,
            scheduled_off_h=statuses.get(nik) in OFF,
            telegram_username=str(profile.get("telegram_username") or "").lstrip("@"),
            telegram_chat_id=str(profile.get("telegram_user_id") or profile.get("telegram_chat_id") or ""),
        )
        if row["scheduled_on_h"]:
            row["sto"] = profile.get("sto") or row.get("sto") or "BELUM MAPPING"
    return list(rows.values())


def count_manual_jobs(day):
    counts = {}
    for job in manual_productivity.load(day, day):
        if not job.get("voided_at") and not job.get("already_ps"):
            nik = postgres_store.normalize_nik(job["technician_nik"])
            counts[nik] = counts.get(nik, 0) + 1
    return counts


def count_open_orders():
    if bima_hybrid_store.health(postgres_store)["status"] in {"PROCESSING", "UNAVAILABLE"}:
        raise RuntimeError("Data order sedang diperbarui")
    counts = {}
    for order in postgres_store.fetch_work_orders(service_area=SERVICE_AREAS, limit=None).get("rows") or []:
        blocked = str(order.get("assignment_status") or "").upper() in BLOCKED
        for role, field in (("open", "main_technician_nik"), ("partner", "partner_technician_nik")):
            nik = postgres_store.normalize_nik(order.get(field))
            if nik:
                workload = counts.setdefault(nik, {"open": 0, "blocked": 0, "partner": 0})
                workload[role] += 1
                workload["blocked"] += int(blocked and role == "open")
    return counts


def wait_for_source():
    for _ in range(SOURCE_CHECKS):
        if bima_hybrid_store.health(postgres_store)["status"] != "PROCESSING":
            return
        time.sleep(SOURCE_CHECK_SECONDS)


def describe_result(row, assessed):
    total = row["total"]
    if assessed:
        label = WITHOUT_ORDER if not total and not row["open"] and not row["partner"] else category(total)
        return (label, *TONES[label])
    if total >= TARGET:
        return "Mantap, lanjutkan", "🟢", "good"
    if total:
        return "Ayo tambah lagi", "🟡", "warn"
    return "Belum PS", "⚪", "neutral"


def describe_workload(row):
    if row["open"] is None:
        return ""
    if not row["open"]:
        return f"mendampingi {row['partner']} order" if row["partner"] else "tidak ada order"
    return f"sisa {row['open']}" + (f", kendala {row['blocked']}" if row["blocked"] else "")


def build_report(now):
    rows = load_day_rows(now.date())
    missing = []
    try:
        manual = count_manual_jobs(now.date())
    except Exception:
        logger.warning("Pekerjaan manual belum terbaca untuk laporan harian", exc_info=True)
        manual, missing = {}, ["pekerjaan manual"]
    try:
        workloads = count_open_orders()
    except Exception:
        logger.warning("Sisa order belum terbaca untuk laporan harian", exc_info=True)
        workloads = None
        missing.append("sisa order")
    assessed = now.hour >= ASSESSMENT_HOUR and not missing
    members = [row for row in rows if row["scheduled_on_h"]]
    for row in members:
        nik = postgres_store.normalize_nik(row["technician_nik"])
        row["manual"] = manual.get(nik, 0)
        row["total"] = int(row.get("ps_count") or 0) + row["manual"]
        empty = dict.fromkeys(("open", "blocked", "partner"), None if workloads is None else 0)
        row.update((workloads or {}).get(nik, empty))
        row["label"], row["icon"], row["tone"] = describe_result(row, assessed)
        row["workload"] = describe_workload(row)
    members.sort(key=lambda row: (-row["total"], str(row.get("technician_name") or ""), str(row["technician_nik"])))
    for position, row in enumerate(members):
        tied = position and members[position - 1]["total"] == row["total"]
        row["rank"] = members[position - 1]["rank"] if tied else position + 1
    total, target = sum(row["total"] for row in members), TARGET * len(members)
    return {
        "time": now.strftime("%d/%m/%Y %H.%M WIB"),
        "stage": "Penilaian hari ini" if assessed else "Progres sementara",
        "assessed": assessed,
        "members": members,
        "off": sorted(str(row.get("technician_name") or row["technician_nik"]) for row in rows if row["scheduled_off_h"]),
        "total": total,
        "target": target,
        "percent": round(100 * total / target) if target else None,
        "started": sum(1 for row in members if row["total"]),
        "open": None if workloads is None else sum(row["open"] for row in members),
        "blocked": None if workloads is None else sum(row["blocked"] for row in members),
        "missing": f"Data {' dan '.join(missing)} belum terbaca." if missing else "",
    }


def mention(row):
    if row.get("telegram_username"):
        return "@" + html.escape(row["telegram_username"])
    name = html.escape(str(row.get("technician_name") or row["technician_nik"]))
    if row.get("telegram_chat_id", "").isdigit():
        return f'<a href="tg://user?id={row["telegram_chat_id"]}">{name}</a>'
    return name


def build_message(report):
    lines = ["<b>Pencapaian Produktivitas</b>", f"{report['time']} · {report['stage']}"]
    if not report["members"]:
        return "\n".join([*lines, "Belum ada teknisi terjadwal MASUK."])
    waiting = len(report["members"]) - report["started"]
    lines += [f"<b>{report['total']} dari {report['target']}</b> ({report['percent']}%) · {report['started']} teknisi sudah PS, {waiting} belum"]
    if report["missing"]:
        lines.append(report["missing"])
    lines.append("")
    groups = {}
    for row in report["members"]:
        workload = f" · {row['workload']}" if row["workload"] else ""
        if row["total"]:
            manual = f" ({row['manual']} manual)" if row["manual"] else ""
            lines.append(f"{row['rank']}. {row['icon']} {mention(row)} — <b>{row['total']}</b>{manual}{workload}")
        else:
            title = f"{row['icon']} {row['label']}" if report["assessed"] else row["label"]
            groups.setdefault(title, []).append(f"• {mention(row)}" + ("" if row["label"] == WITHOUT_ORDER else workload))
    for title, entries in groups.items():
        lines += ["", f"<b>{title}</b>", *entries]
    lines += ["", "🔵 lebih dari 3 · 🟢 3 · 🟡 2 · 🟠 1 · 🔴 0" if report["assessed"] else "🟢 3 atau lebih, lanjutkan · 🟡 sudah jalan, ayo tambah lagi"]
    if report["off"]:
        lines.append(f"Libur: {len(report['off'])} teknisi")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines))


def build_document(report):
    from jinja2 import Environment, FileSystemLoader
    templates = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=True)
    font = base64.b64encode((ROOT / "report_font.ttf").read_bytes()).decode("ascii")
    return templates.get_template("daily_productivity_report.html").render(report=report, font=font)


def capture_report(report):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 1080, "height": 100}, java_script_enabled=False)
            page.route("**/*", lambda route: route.abort())
            page.set_content(build_document(report), wait_until="load")
            return page.screenshot(full_page=True)
        finally:
            browser.close()


def visible_length(message):
    text = html.unescape(re.sub(r"<[^>]+>", "", message))
    return len(text.encode("utf-16-le")) // 2


def split_message(message):
    chunks = [""]
    for line in message.splitlines():
        if len(chunks[-1]) + len(line) + 1 > MESSAGE_LIMIT:
            chunks.append("")
        chunks[-1] += line + "\n"
    return chunks


async def send_scheduled_daily_ps_report(context):
    import bot
    from gita.shared.locks import BROWSER_AUTOMATION_LOCK
    try:
        await asyncio.to_thread(wait_for_source)
        report = await asyncio.to_thread(build_report, datetime.now(bot.LOCAL_TIMEZONE))
        async with BROWSER_AUTOMATION_LOCK:
            image = await asyncio.to_thread(capture_report, report)
        message = build_message(report)
        fits = visible_length(message) <= CAPTION_LIMIT
        caption = message if fits else f"Pencapaian Produktivitas · {report['time']}"
        delivery = {"parse_mode": "HTML", "message_thread_id": MESSAGE_THREAD_ID}
        for chat_id in bot.WORK_ORDER_PROGRESS_REPORT_TARGET_CHAT_IDS:
            await context.bot.send_photo(chat_id=chat_id, photo=image, caption=caption, **delivery)
            for chunk in [] if fits else split_message(message):
                await context.bot.send_message(chat_id=chat_id, text=chunk, **delivery)
        bot.logger.info("DAILY_PS_BEST_SENT time=%s scheduled=%s assessed=%s", report["time"], len(report["members"]), report["assessed"])
    except Exception:
        bot.logger.exception("DAILY_PS_BEST_FAILED")
        raise
