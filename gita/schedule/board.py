from __future__ import annotations

import calendar
from datetime import date, datetime
from typing import Any

import attendance_control as attendance
import postgres_store as store

PAGE_LENGTH = 100
SCOPES = frozenset({"TERJADWAL", "SEMUA"})
ENTRIES_QUERY = "select nik,schedule_date,status,note from {s}.jadwal_kehadiran_entries where schedule_date between %s and %s order by updated_at desc,id desc"
DAILY_QUERY = (
    "select nik,status_date,is_present,attendance_code,presence_at,last_sync_at,updated_at from {s}.tactical_daily_status"
    " where status_date between %s and %s order by status_date,full_name,nik"
)
MONTHLY_QUERY = (
    "select nik,status_date,raw_code,normalized_status,source_synced_at from {s}.tactical_monthly_presence where period_start=%s"
    " and (coalesce(normalized_status,'')<>'' or (upper(btrim(raw_code))='A' and status_date<=%s)) order by status_date,full_name,nik"
)
ACTIVITY_LABELS = {"PRESENT": "Hadir", "ABSENT": "Tidak hadir", "PENDING": "Belum tercatat", "NOT_REQUIRED": "Tidak wajib"}


def shift_month(month: date, offset: int) -> date:
    years, index = divmod(month.year * 12 + month.month - 1 + offset, 12)
    return date(years, index + 1, 1)


def month_end(month: date) -> date:
    return month.replace(day=calendar.monthrange(month.year, month.month)[1])


def read_entries(month: date) -> dict[date, list[dict[str, Any]]]:
    previous, following = shift_month(month, -1), shift_month(month, 1)
    latest: dict[tuple[str, date], dict[str, Any]] = {}
    for entry in attendance._rows(ENTRIES_QUERY, (previous, month_end(following))):
        latest.setdefault((store.normalize_nik(entry["nik"]), entry["schedule_date"]), entry)
    entries: dict[date, list[dict[str, Any]]] = {previous: [], month: [], following: []}
    for entry in latest.values():
        entries[entry["schedule_date"].replace(day=1)].append(entry)
    return entries


def days_off(entries: list[dict[str, Any]]) -> dict[str, list[date]]:
    result: dict[str, list[date]] = {}
    for entry in entries:
        if attendance.code(entry.get("status")) == "L":
            result.setdefault(store.normalize_nik(entry.get("nik")), []).append(attendance.day(entry["schedule_date"]))
    return result


def latest_download(daily: list[dict[str, Any]], monthly: list[dict[str, Any]]) -> datetime | None:
    stamps = [row.get("updated_at") for row in daily] + [row.get("source_synced_at") for row in monthly]
    return max((stamp for stamp in stamps if isinstance(stamp, datetime)), default=None)


def load_board(month: date, selection: dict[str, Any], scope: str = "TERJADWAL") -> dict[str, Any]:
    end = month_end(month)
    previous, current, following = read_entries(month).values()
    previous_niks = {store.normalize_nik(entry.get("nik")) for entry in previous}
    scheduled_niks = previous_niks | {store.normalize_nik(entry.get("nik")) for entry in current}
    technicians = store.fetch_active_technicians()
    daily = attendance._rows(DAILY_QUERY, (month, end))
    monthly = attendance._rows(MONTHLY_QUERY, (month, datetime.now(attendance.TZ).date()))
    board = attendance.build_month_matrix(
        month,
        technicians,
        current,
        attendance.merge_tactical(daily, monthly),
        attendance._rows("select * from {s}.briefing_attendance where briefing_date between %s and %s", (month, end)),
        attendance._rows("select * from {s}.activity_checkins where activity_date between %s and %s", (month, end)),
        attendance._rows("select * from {s}.surat_tugas_requests where status not in ('REJECTED','CANCELLED')"),
        niks=scheduled_niks if scope == "TERJADWAL" and scheduled_niks else None,
        **selection,
    )
    before, after = days_off(previous), days_off(following)
    for row in board["rows"]:
        row["last_day_off"] = max(before.get(row["nik"], []), default=None)
        row["next_days_off"] = sorted(after.get(row["nik"], []))
        row["scheduled_before"] = row["nik"] in previous_niks
    board["active_count"] = len(technicians)
    board["downloaded_at"] = latest_download(daily, monthly)
    return board


def compact_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "nama": row["name"],
        "nik": row["nik"],
        "sa": row["sa"],
        "sto": row["sto"],
        "job": row["job"],
        "jadwal": "".join(cell["code"] or "-" for cell in row["cells"]),
        "aktual": "".join(cell["actual_code"] or "-" for cell in row["cells"]),
        "rutin": row["scheduled_before"],
        "libur_terakhir": row["last_day_off"].isoformat() if row["last_day_off"] else "",
        "libur_berikut": [day_off.isoformat() for day_off in row["next_days_off"]],
    }


def compact_board(board: dict[str, Any], page: int, today: date) -> dict[str, Any]:
    start = (page - 1) * PAGE_LENGTH
    return {
        "hari_ini": today.isoformat(),
        "jumlah_hari": len(board["days"]),
        "tersaring": board["technician_count"],
        "aktif": board["active_count"],
        "halaman": page,
        "halaman_total": max(1, -(-board["technician_count"] // PAGE_LENGTH)),
        "diunduh": board["downloaded_at"].isoformat() if board["downloaded_at"] else "",
        "teknisi": [compact_row(row) for row in board["rows"][start:start + PAGE_LENGTH]],
        "harian": [
            {
                "hadir": None if item["future"] or not item["known"] else item["stats"]["present"],
                "persen_teknisi": None if item["future"] else item["stats"]["percent_total"],
                "persen_jadwal": None if item["future"] else item["stats"]["percent_schedule"],
                "persen_kegiatan": item["activity_percent"],
            }
            for item in board["daily"]
        ],
        "pilihan": {"sa": board["sa_options"], "sto": board["sto_options"], "real_job": board["job_options"]},
    }


def recent_changes(month: date) -> list[dict[str, Any]]:
    rows = attendance._rows(
        "select t.full_name,c.schedule_date,c.old_status,c.new_status,c.replacement_date,c.reason,c.actor,c.created_at from {s}.schedule_changes c"
        " join {s}.technicians t on t.id=c.technician_id where c.schedule_date between %s and %s order by c.id desc limit 30",
        (month, month_end(month)),
    )
    return [
        {
            "nama": row["full_name"],
            "tanggal": row["schedule_date"].isoformat(),
            "lama": row["old_status"],
            "baru": row["new_status"],
            "pengganti": row["replacement_date"].isoformat() if row["replacement_date"] else "",
            "alasan": row["reason"],
            "oleh": row["actor"],
            "waktu": row["created_at"].isoformat(),
        }
        for row in rows
    ]


def day_details(board: dict[str, Any], target: date, page: int, technician_id: int = 0) -> list[dict[str, Any]]:
    start = (page - 1) * PAGE_LENGTH
    details = []
    for row in board["rows"][start:start + PAGE_LENGTH]:
        if technician_id and row["id"] != technician_id:
            continue
        cell = row["cells"][target.day - 1]
        rests_without_attendance = cell["code"] == "L" and cell["actual_code"] == "A"
        evidence_time = cell["evidence_time"]
        details.append({
            "id": row["id"],
            "nama": row["name"],
            "sto": row["sto"],
            "jadwal": cell["code"],
            "aktual": "" if rests_without_attendance else cell["actual_code"],
            "banding": cell["comparison"],
            "absen": cell["attendance"],
            "jam": cell["presence_time"],
            "terlambat": cell["attendance_late"],
            "kegiatan": ACTIVITY_LABELS[cell["activity_status"]],
            "evidence": cell["evidence_status"],
            "evidence_jam": f"{evidence_time:%H.%M}" if evidence_time else "",
            "evidence_telat": cell["evidence_late"] or 0,
            "sppd": cell["sppd"],
            "alasan": cell["reason"],
            "catatan": cell["note"],
        })
    return details
