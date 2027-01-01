from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from uuid import uuid4

from psycopg import sql

import attendance_control as attendance
import postgres_store as store

EMPTY_LABEL = "—"
LEAVE_CODES = frozenset({"I", "S"})
STATUS_NAMES = {"": "Belum diisi", "M": "Masuk", "L": "Libur", "I": "Izin", "S": "Sakit", "C": "Cuti", "A": "Mangkir"}
MONTH_NAMES = ("Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember")
WEEKDAY_NAMES = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
MAX_REASON_LENGTH = 1000
MAX_MESSAGE_LENGTH = 3500


@dataclass(frozen=True)
class ScheduleChange:
    technician_id: int
    date: date
    status: str
    expected: str | None = None
    replacement: date | None = None


@dataclass(frozen=True)
class ScheduleWrite:
    technician_id: int
    date: date
    old: str
    new: str
    replacement: date | None


class ScheduleConflict(ValueError):
    def __init__(self, cells: list[tuple[int, date]]):
        super().__init__(f"{len(cells)} tanggal sudah diubah pengguna lain. Belum ada yang disimpan; periksa lalu terbitkan lagi.")
        self.cells = cells


def validate_changes(changes: list[ScheduleChange], reason: str) -> None:
    if not changes:
        raise ValueError("Belum ada perubahan jadwal.")
    if not reason or len(reason) > MAX_REASON_LENGTH:
        raise ValueError(f"Alasan wajib diisi, paling panjang {MAX_REASON_LENGTH} huruf.")
    if len({(change.technician_id, change.date) for change in changes}) != len(changes):
        raise ValueError("Satu tanggal dikirim dua kali untuk teknisi yang sama.")
    for change in changes:
        if change.status not in STATUS_NAMES:
            raise ValueError("Status jadwal harus M, L, I, S, C, A, atau kosong.")
        if change.status in LEAVE_CODES and (change.replacement is None or change.replacement <= change.date):
            raise ValueError("Izin dan sakit memerlukan tanggal masuk pengganti setelah tanggal izin atau sakit.")


def resolve_writes(changes: list[ScheduleChange], saved: dict[tuple[int, date], str]) -> list[ScheduleWrite]:
    planned = {(change.technician_id, change.date): (change.status, change.replacement) for change in changes}
    conflicts = [
        (change.technician_id, change.date)
        for change in changes
        if change.expected is not None and saved.get((change.technician_id, change.date), "") not in {change.expected, change.status}
    ]
    if conflicts:
        raise ScheduleConflict(conflicts)
    for change in changes:
        if change.status not in LEAVE_CODES or saved.get((change.technician_id, change.date)) == change.status:
            continue
        spare = (change.technician_id, change.replacement)
        spare_status = planned[spare][0] if spare in planned else saved.get(spare, "")
        if spare_status != "L":
            raise ValueError(f"Tanggal pengganti {change.replacement:%d/%m/%Y} harus berstatus L/libur.")
        planned[spare] = ("M", change.replacement)
    return [
        ScheduleWrite(technician_id, target, saved.get((technician_id, target), ""), status, replacement)
        for (technician_id, target), (status, replacement) in sorted(planned.items(), key=lambda item: item[0])
        if status != saved.get((technician_id, target), "")
    ]


def describe_days(days: list[int]) -> str:
    ranges: list[list[int]] = []
    for number in sorted(days):
        if ranges and number == ranges[-1][1] + 1:
            ranges[-1][1] = number
        else:
            ranges.append([number, number])
    return ", ".join(str(first) if first == last else f"{first}–{last}" for first, last in ranges)


def describe_writes(writes: list[ScheduleWrite]) -> list[str]:
    grouped: dict[tuple[int, int], dict[str, list[int]]] = {}
    for write in writes:
        label = STATUS_NAMES[write.new] if not write.old else f"{STATUS_NAMES[write.old]} → {STATUS_NAMES[write.new]}"
        grouped.setdefault((write.date.year, write.date.month), {}).setdefault(label, []).append(write.date.day)
    lines = []
    for (year, month), labels in sorted(grouped.items()):
        lines.append(f"{MONTH_NAMES[month - 1]} {year}")
        lines.extend(f"• {label}: {describe_days(days)}" for label, days in labels.items())
    return lines


def message_footer(reason: str, actor: str, now: datetime) -> list[str]:
    return [f"Alasan: {reason}", f"Diubah oleh: {actor}", f"Waktu: {now:%d/%m/%Y %H:%M} WIB"]


def technician_message(technician: dict, writes: list[ScheduleWrite], footer: list[str]) -> str:
    return "\n".join(["📅 JADWAL DITERBITKAN", f"Teknisi: {technician['full_name']}", f"NIK: {store.normalize_nik(technician['nik'])}", *describe_writes(writes), *footer])


def owner_message(technicians: dict[int, dict], grouped: dict[int, list[ScheduleWrite]], footer: list[str]) -> str:
    total = sum(len(writes) for writes in grouped.values())
    header = ["📅 JADWAL DITERBITKAN", f"{total} tanggal untuk {len(grouped)} teknisi"]
    details = [line for ident, writes in grouped.items() for line in [str(technicians[ident]["full_name"]), *describe_writes(writes)]]
    message = "\n".join([*header, *details, *footer])
    if len(message) <= MAX_MESSAGE_LENGTH:
        return message
    counts = [f"• {technicians[ident]['full_name']}: {len(writes)} tanggal" for ident, writes in grouped.items()]
    while counts and len("\n".join([*header, *counts, *footer])) > MAX_MESSAGE_LENGTH:
        counts.pop()
    return "\n".join([*header, *counts, *footer])


def fetch_dicts(cursor) -> list[dict]:
    names = [column.name for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def lock_technicians(cursor, schema, idents: list[int]) -> dict[int, dict]:
    cursor.execute(sql.SQL("select * from {}.technicians where id=any(%s) and active is true order by id for update").format(schema), (idents,))
    technicians = {int(row["id"]): row for row in fetch_dicts(cursor)}
    if set(technicians) != set(idents):
        raise ValueError("Teknisi aktif tidak ditemukan. Muat ulang halaman.")
    niks = [store.normalize_nik(row.get("nik")) for row in technicians.values()]
    if not all(niks) or len(set(niks)) != len(niks):
        raise ValueError("NIK teknisi di master wajib diisi dan tidak boleh ganda.")
    return technicians


def read_saved(cursor, schema, technicians: dict[int, dict], dates: list[date]) -> dict[tuple[int, date], str]:
    ident_by_nik = {store.normalize_nik(row["nik"]): ident for ident, row in technicians.items()}
    cursor.execute(
        sql.SQL("select nik,schedule_date,status from {}.jadwal_kehadiran_entries where nik=any(%s) and schedule_date=any(%s) order by updated_at desc,id desc").format(schema),
        (list(ident_by_nik), dates),
    )
    saved: dict[tuple[int, date], str] = {}
    for row in fetch_dicts(cursor):
        saved.setdefault((ident_by_nik[row["nik"]], row["schedule_date"]), attendance.code(row["status"]))
    return saved


def store_writes(cursor, schema, technicians: dict[int, dict], writes: list[ScheduleWrite], reason: str, actor: str) -> None:
    entries = []
    for write in writes:
        if not write.new:
            continue
        technician = technicians[write.technician_id]
        nik, job = store.normalize_nik(technician["nik"]), attendance.real_job(technician)
        entries.append((f"{write.date}|{job}|{nik}", write.date, job, technician["full_name"], nik, write.new, reason, actor))
    cursor.executemany(
        sql.SQL("delete from {}.jadwal_kehadiran_entries where schedule_date=%s and nik=%s").format(schema),
        [(write.date, store.normalize_nik(technicians[write.technician_id]["nik"])) for write in writes],
    )
    if entries:
        cursor.executemany(
            sql.SQL("insert into {}.jadwal_kehadiran_entries(entry_key,schedule_date,group_name,full_name,nik,status,note,input_by,input_timestamp) values(%s,%s,%s,%s,%s,%s,%s,%s,now())").format(schema),
            entries,
        )
    cursor.executemany(
        sql.SQL("insert into {}.schedule_changes(technician_id,schedule_date,old_status,new_status,replacement_date,reason,actor) values(%s,%s,%s,%s,%s,%s,%s)").format(schema),
        [(write.technician_id, write.date, write.old or EMPTY_LABEL, write.new or EMPTY_LABEL, write.replacement, reason, actor) for write in writes],
    )


def queue_messages(cursor, schema, technicians: dict[int, dict], writes: list[ScheduleWrite], reason: str, actor: str, owner: str) -> int:
    grouped: dict[int, list[ScheduleWrite]] = {}
    for write in writes:
        grouped.setdefault(write.technician_id, []).append(write)
    footer = message_footer(reason, actor, datetime.now(attendance.TZ))
    publish_id = uuid4().hex
    messages = []
    for ident, own in grouped.items():
        technician = technicians[ident]
        chat = technician.get("telegram_user_id") or technician.get("telegram_chat_id") or technician.get("chat_id")
        if chat and str(chat) != str(owner):
            messages.append((f"schedule:{publish_id}:{ident}", str(chat), technician_message(technician, own, footer)))
    notified = len(messages)
    if owner:
        messages.append((f"schedule:{publish_id}:owner", str(owner), owner_message(technicians, grouped, footer)))
    if messages:
        cursor.executemany(sql.SQL("insert into {}.attendance_notifications(event_key,chat_id,message) values(%s,%s,%s)").format(schema), messages)
    return notified


def publish_schedule(changes: list[ScheduleChange], reason: str, actor: str, owner: str = "") -> dict[str, int]:
    reason = str(reason or "").strip()
    validate_changes(changes, reason)
    if not store.is_write_enabled():
        raise ValueError("Penyimpanan jadwal sedang tidak aktif.")
    dates = sorted({change.date for change in changes} | {change.replacement for change in changes if change.replacement})
    with store.get_connection() as connection, connection.cursor() as cursor:
        schema = sql.Identifier(store._schema_name())
        technicians = lock_technicians(cursor, schema, sorted({change.technician_id for change in changes}))
        writes = resolve_writes(changes, read_saved(cursor, schema, technicians, dates))
        if not writes:
            return {"tanggal": 0, "teknisi": 0, "pesan": 0}
        store_writes(cursor, schema, technicians, writes, reason, actor)
        notified = queue_messages(cursor, schema, technicians, writes, reason, actor, owner)
    return {"tanggal": len(writes), "teknisi": len({write.technician_id for write in writes}), "pesan": notified}
