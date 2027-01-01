from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from psycopg import sql

import attendance_control as attendance
import postgres_store as store
from briefing_rules import presence_time
from gita.config import LATE_CUTOFF_HOUR, LMB_ZOOM_URL
from gita.schedule.publishing import MAX_MESSAGE_LENGTH, MONTH_NAMES, WEEKDAY_NAMES

TOMORROW, TODAY, EVIDENCE = "besok", "pagi", "evidence"
REMINDER_HOURS = {22: TOMORROW, 23: TOMORROW, 5: TODAY, 6: TODAY, 7: TODAY}
DAYS_AHEAD = 14
SATURDAY, SUNDAY = 5, 6
LMB_MEETING_STOS = ("PLK", "PYM")
LMB_MEETING_POINT = "Cempaka"
LMB_MEETING_TIME = time(7, 20)
ENTRIES_QUERY = "select nik,schedule_date,status,note from {s}.jadwal_kehadiran_entries where schedule_date between %s and %s order by updated_at desc,id desc"
TRIPS_QUERY = "select * from {s}.surat_tugas_requests where status not in ('REJECTED','CANCELLED')"


def date_label(target: date) -> str:
    return f"{WEEKDAY_NAMES[target.weekday()]}, {target.day} {MONTH_NAMES[target.month - 1]} {target.year}"


def clock_label(value: time) -> str:
    return f"{value:%H.%M} WIB"


def latest_statuses(entries: list[dict[str, Any]]) -> dict[tuple[str, date], str]:
    statuses: dict[tuple[str, date], str] = {}
    for entry in entries:
        key = store.normalize_nik(entry.get("nik")), attendance.day(entry.get("schedule_date"))
        statuses.setdefault(key, attendance.code(entry.get("status")))
    return statuses


def next_days_off(entries: list[dict[str, Any]], target: date) -> dict[str, date]:
    upcoming: dict[str, date] = {}
    for (nik, scheduled), status in sorted(latest_statuses(entries).items()):
        if scheduled > target and status == "L":
            upcoming.setdefault(nik, scheduled)
    return upcoming


def load_schedule(target: date, now: datetime) -> list[dict[str, Any]]:
    technicians = store.fetch_active_technicians()
    if not technicians:
        raise RuntimeError("Master teknisi tidak terbaca; pengingat jadwal tidak dikirim.")
    entries = attendance._rows(ENTRIES_QUERY, (target, target + timedelta(days=DAYS_AHEAD)))
    rows = attendance.assemble(
        target,
        technicians,
        entries,
        store.fetch_tactical_status_for_date(target),
        store.fetch_briefing_attendance_for_date(target),
        attendance.activity_rows(target),
        attendance._rows(TRIPS_QUERY),
        now,
    )
    places = {int(technician["id"]): attendance.master_label(technician.get("sto")) for technician in technicians}
    days_off = next_days_off(entries, target)
    return [{**row, "sto": places[row["id"]], "next_off": days_off.get(row["nik"])} for row in rows if row["schedule"] in {"M", "L"}]


def evidence_deadline(target: date) -> str:
    return clock_label(presence_time(target))


def evidence_is_missing(row: dict[str, Any]) -> bool:
    return not row["evidence_time"] and not row["reason"] and row["actual_code"] in {"", "M"}


def personal_message(row: dict[str, Any], target: date, slot: str, now: datetime) -> str:
    activity = attendance.activity_name(target)
    if slot == EVIDENCE:
        return "\n".join([
            "📸 EVIDENCE ANDA BELUM MASUK", str(row["name"]), "",
            f"👥 {activity}, {date_label(target)}", f"⏰ Ditutup {evidence_deadline(target)}", "",
            "Buka /kegiatan di chat ini, ambil foto dari kamera, lalu kirim.",
            "Jika tidak bisa hadir, isi alasannya di menu yang sama.",
        ])
    tomorrow = slot == TOMORROW
    lines = ["🌙 JADWAL ANDA BESOK: MASUK" if tomorrow else "☀️ ANDA MASUK HARI INI", str(row["name"]), "", f"📅 {date_label(target)}", f"📍 STO {row['sto']}"]
    if tomorrow and row["next_off"]:
        lines.append(f"🏖 Libur berikutnya: {date_label(row['next_off'])}")
    lines.extend(["", *lmb_personal_lines(row, target), *duty_lines(target, now, bool(row["evidence_time"]))])
    lines.append("Jika jadwal ini keliru, hubungi korlap malam ini." if tomorrow else "Abaikan pesan ini jika Anda sudah absen dan unggah evidence.")
    return "\n".join(lines)


def lmb_meeting() -> str:
    return f"ditunggu di {LMB_MEETING_POINT} jam {clock_label(LMB_MEETING_TIME)}"


def lmb_zoom(place: str) -> list[str]:
    instruction = f"baris rapi di {place} dengan APD lengkap, lalu join Zoom"
    return [f"{instruction}:", LMB_ZOOM_URL] if LMB_ZOOM_URL else [instruction]


def lmb_group_lines(target: date) -> list[str]:
    if target.weekday() != SATURDAY:
        return []
    first, *link = lmb_zoom("STO masing-masing")
    return ["", f"📣 {attendance.activity_name(target).upper()}", f"• {' dan '.join(LMB_MEETING_STOS)}: {lmb_meeting()}", f"• STO lain: {first}", *link]


def lmb_personal_lines(row: dict[str, Any], target: date) -> list[str]:
    if target.weekday() != SATURDAY:
        return []
    activity = attendance.activity_name(target)
    if set(attendance.sto_labels(row["sto"])) & set(LMB_MEETING_STOS):
        return [f"📣 {activity}: Anda {lmb_meeting()}"]
    first, *link = lmb_zoom(f"STO {row['sto']}")
    return [f"📣 {activity}: {first}", *link]


def duty_lines(target: date, now: datetime, evidence_done: bool = False) -> list[str]:
    cutoff = time(LATE_CUTOFF_HOUR)
    late = now >= datetime.combine(target, cutoff, attendance.TZ)
    lines = [f"⏰ Batas absen Tactical {clock_label(cutoff)} sudah lewat. Yang belum absen, segera absen sekarang" if late else f"⏰ Absen di Tactical sebelum {clock_label(cutoff)}"]
    if target.weekday() != SUNDAY and not evidence_done:
        lines.append(f"📸 WAJIB unggah evidence {attendance.activity_name(target)} lewat /kegiatan sebelum {evidence_deadline(target)}")
    return lines


def describe_progress(row: dict[str, Any]) -> str:
    notes = []
    if row["actual_code"]:
        notes.append("sudah absen" if row["present"] else row["attendance"].lower())
    if row["evidence_time"]:
        notes.append("evidence sudah masuk")
    if row["sppd"] != "—":
        notes.append("SPPD")
    return f" ({', '.join(notes)})" if notes else ""


def name_with_account(row: dict[str, Any]) -> str:
    username = str(row["username"] or "").strip().lstrip("@")
    return f"{row['name']} @{username}" if username else str(row["name"])


def place_lines(rows: list[dict[str, Any]]) -> list[str]:
    places: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        places.setdefault(row["sto"], []).append(row)
    lines, number = [], 0
    for place, members in sorted(places.items(), key=lambda item: (-len(item[1]), item[0])):
        lines.extend(["", f"📍 {place}: {len(members)} orang"])
        for row in sorted(members, key=lambda member: str(member["name"])):
            number += 1
            lines.append(f"{number}. {name_with_account(row)}{describe_progress(row)}")
    return lines


def day_off_lines(rows: list[dict[str, Any]], tomorrow: bool) -> list[str]:
    if not rows:
        return []
    names = [f"• {row['name']} ({row['sto']})" for row in sorted(rows, key=lambda row: str(row["name"]))]
    return ["", f"🏖 LIBUR {'BESOK' if tomorrow else 'HARI INI'}: {len(rows)} orang", *names]


def group_lines(rows: list[dict[str, Any]], resting: list[dict[str, Any]], target: date, slot: str, now: datetime) -> list[str]:
    tomorrow = slot == TOMORROW
    lines = ["🌙 TEKNISI MASUK BESOK" if tomorrow else "☀️ TEKNISI MASUK HARI INI", f"📅 {date_label(target)}"]
    if not rows:
        return [*lines, "", "⚠ Belum ada teknisi yang terjadwal masuk. Lengkapi jadwal di web.", *day_off_lines(resting, tomorrow)]
    lines.extend([f"👷 {len(rows)} teknisi terjadwal masuk", *place_lines(rows), *day_off_lines(resting, tomorrow), *lmb_group_lines(target), "", *duty_lines(target, now), "Teknisi SPPD tetap wajib absen."])
    if tomorrow:
        lines.append("Jadwal keliru? Hubungi korlap malam ini.")
    return lines


def evidence_lines(rows: list[dict[str, Any]], target: date) -> list[str]:
    missing = [row for row in rows if evidence_is_missing(row)]
    uploaded = sum(bool(row["evidence_time"]) for row in rows)
    lines = [f"📸 EVIDENCE {attendance.activity_name(target).upper()}", f"📅 {date_label(target)}", f"✅ Sudah unggah: {uploaded} dari {len(rows)} teknisi"]
    if missing:
        lines.extend([f"❌ Belum unggah: {len(missing)} teknisi", *place_lines(missing), "", f"⏰ Ditutup {evidence_deadline(target)}", "Buka /kegiatan di chat pribadi bot, ambil foto dari kamera, lalu kirim."])
    excused = [row for row in rows if not row["evidence_time"] and not evidence_is_missing(row)]
    if excused:
        lines.extend(["", "Tidak hadir:", *(f"• {name_with_account(row)}: {row['reason'] or row['attendance'].lower()}" for row in excused)])
    return lines


def split_lines(lines: list[str]) -> list[str]:
    parts = [""]
    for line in lines:
        if parts[-1] and len(parts[-1]) + len(line) > MAX_MESSAGE_LENGTH:
            parts.append("")
        parts[-1] += f"{line}\n"
    return [part.strip() for part in parts]


def compose_reminders(rows: list[dict[str, Any]], target: date, slot: str, now: datetime) -> tuple[list[str], list[dict[str, Any]]]:
    resting = [row for row in rows if row["schedule"] == "L"]
    rows = [row for row in rows if row["schedule"] == "M"]
    if slot == EVIDENCE:
        if not rows or target.weekday() == SUNDAY:
            return [], []
        return evidence_lines(rows, target), [row for row in rows if evidence_is_missing(row)]
    return group_lines(rows, resting, target, slot, now), [row for row in rows if not row["actual_code"]]


def queue_reminders(slot: str, now: datetime | None = None) -> int:
    now = now or datetime.now(attendance.TZ)
    target = now.date() + timedelta(days=int(slot == TOMORROW))
    lines, recipients = compose_reminders(load_schedule(target, now), target, slot, now)
    if not lines:
        return 0
    prefix = f"{attendance.REMINDER_PREFIX}{target}:{slot}:{now:%H}"
    messages = [
        (f"{prefix}:grup:{index}", attendance.BEST_CHAT, attendance.BEST_THREAD, part)
        for index, part in enumerate(split_lines(lines))
    ]
    messages.extend(
        (f"{prefix}:{row['id']}", str(row["telegram_id"]), None, personal_message(row, target, slot, now))
        for row in recipients
        if row["telegram_id"]
    )
    with store.get_connection() as connection, connection.cursor() as cursor:
        cursor.executemany(
            sql.SQL("insert into {}.attendance_notifications(event_key,chat_id,thread_id,message) values(%s,%s,%s,%s) on conflict(event_key) do nothing").format(sql.Identifier(store._schema_name())),
            messages,
        )
    return len(messages)


def niks_with_schedule(target: date) -> set[str]:
    return {nik for (nik, _), status in latest_statuses(attendance._rows(ENTRIES_QUERY, (target, target))).items() if status}
