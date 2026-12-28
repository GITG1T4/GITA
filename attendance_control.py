from __future__ import annotations

import calendar
import math
import re
from collections import Counter
from datetime import date, datetime, time
from zoneinfo import ZoneInfo
from briefing_rules import presence_time,evidence_time,presence_label,evidence_label

import postgres_store as store
from psycopg import sql

TZ = ZoneInfo("Asia/Jakarta")
CODES = {"M", "L", "I", "S", "C", "A"}
CODE_ALIASES = {"HADIR": "M", "MASUK": "M", "LIBUR": "L", "IZIN": "I", "SAKIT": "S", "CUTI": "C", "TIDAK ABSEN/MANGKIR": "A"}
BEST_CHAT = "-1003936924358"
BEST_THREAD = 193


def day(value):
    if isinstance(value, datetime):
        return value.astimezone(TZ).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%Y %H:%M:%S"):
        try:
            return datetime.strptime(str(value).strip(), fmt).date()
        except ValueError:
            pass
    return None


def code(value):
    value = str(value or "").strip().upper()
    return CODE_ALIASES.get(value, value)


def activity_name(target):
    weekday = day(target).weekday()
    return "Apel DOW" if weekday == 2 else "Zoom LMB" if weekday == 5 else "Briefing" if weekday < 5 else "Tidak ada kegiatan terjadwal"


def real_job(technician):
    return str(technician.get("job_id_real") or "Belum mapping").strip().upper()


def _rows(query, params=()):
    with store._connect() as conn, conn.cursor() as cur:
        cur.execute(sql.SQL(query).format(s=sql.Identifier(store._schema_name())), params)
        return [dict(zip([d.name for d in cur.description], r)) for r in cur.fetchall()] if cur.description else []


def activity_rows(target):
    return _rows("select * from {s}.activity_checkins where activity_date=%s", (day(target),))


def record_activity(technician_id, now=None, reason=""):
    now = now or datetime.now(TZ)
    if now.weekday() == 6:
        raise ValueError("Hari ini tidak ada kegiatan terjadwal.")
    if not reason and now.time().replace(tzinfo=None) >= presence_time(now):
        raise ValueError(f"Pencatatan hadir kegiatan sudah ditutup pukul {presence_label(now)}. Anda masih dapat mengisi alasan tidak hadir.")
    required = _rows("select j.status from {s}.jadwal_kehadiran_entries j join {s}.technicians t on t.nik=j.nik where t.id=%s and j.schedule_date=%s order by j.updated_at desc,j.id desc limit 1", (technician_id, now.date()))
    if not required or code(required[0]["status"]) != "M":
        raise ValueError("Anda belum terjadwal M/masuk hari ini. Hubungi korlap untuk memeriksa jadwal.")
    _rows("""insert into {s}.activity_checkins(activity_date,technician_id,checked_in_at,absence_reason)
        values(%s,%s,%s,%s) on conflict(activity_date,technician_id) do update set
        checked_in_at=coalesce(activity_checkins.checked_in_at,excluded.checked_in_at),
        absence_reason=excluded.absence_reason""", (now.date(), technician_id, None if reason else now, reason or None))


def group_by_day(rows, field):
    grouped = {}
    for row in rows:
        grouped.setdefault(day(row.get(field)), []).append(row)
    return grouped


def trips_on(target, trips):
    labels = {}
    for trip in trips:
        start, end = day(trip.get("tanggal_mulai")), day(trip.get("tanggal_selesai"))
        if not (start and end and start <= target <= end) or str(trip.get("status") or "").upper() in {"REJECTED", "CANCELLED", "DITOLAK"}:
            continue
        label = f"{trip.get('lokasi') or trip.get('kota_tujuan') or '-'} | {start:%d/%m}–{end:%d/%m/%Y}"
        for nik in {store.normalize_nik(v) for v in re.split(r"[,;\s]+", str(trip.get("nik") or ""))}:
            labels.setdefault(nik, []).append(label)
    return labels


def assemble(target, technicians, schedules, tactical, briefings, checkins, trips, now=None):
    target = day(target)
    now = now or datetime.now(TZ)
    planned = {}
    for row in schedules:
        if day(row.get("schedule_date")) != target:
            continue
        nik = store.normalize_nik(row.get("nik"))
        if nik and nik not in planned:
            planned[nik] = row
    actual = {store.normalize_nik(r.get("nik")): r for r in tactical if day(r.get("status_date")) == target}
    evidence = {int(r["technician_id"]): r for r in briefings}
    activities = {int(r["technician_id"]): r for r in checkins}
    travelling = trips_on(target, trips)
    result = []
    for tech in technicians:
        nik = store.normalize_nik(tech.get("nik"))
        ident = int(tech["id"])
        schedule = planned.get(nik, {})
        scheduled = code(schedule.get("status"))
        status = actual.get(nik, {})
        present = status.get("is_present") is True
        presence = status.get("presence_at")
        if presence and presence.tzinfo:
            presence = presence.astimezone(TZ)
        attendance = "Hadir" if present else "Belum absen" if status else "Belum terverifikasi"
        if not present and code(status.get("attendance_code")) in {"L", "I", "S", "C"}:
            attendance = {"L": "Libur", "I": "Izin", "S": "Sakit", "C": "Cuti"}[code(status.get("attendance_code"))]
        synced = status.get("last_sync_at")
        if synced and synced.tzinfo:
            synced = synced.astimezone(TZ)
        confirmed_afternoon = bool(synced and day(synced) == target and synced.time().replace(tzinfo=None) >= time(13, 45) and now >= datetime.combine(target, time(13, 45), TZ))
        if (scheduled == "M" or code(status.get("attendance_code")) == "A") and not present and confirmed_afternoon and code(status.get("attendance_code")) not in {"L", "I", "S", "C"}:
            attendance = "A — tanpa keterangan"
        actual_code = "M" if present else code(status.get("attendance_code")) if code(status.get("attendance_code")) in {"L", "I", "S", "C"} else "A" if attendance.startswith("A —") else ""
        comparison = "FUTURE" if target > now.date() else "UNSCHEDULED" if scheduled not in CODES else "UNVERIFIED" if not actual_code else "MATCH" if scheduled == actual_code else "MISMATCH"
        check = activities.get(ident, {})
        activity_status = "PRESENT" if check.get("checked_in_at") else "NOT_REQUIRED" if scheduled != "M" or target.weekday() == 6 else "ABSENT" if check.get("absence_reason") else "PENDING" if now < datetime.combine(target,presence_time(target),TZ) else "ABSENT"
        proof = evidence.get(ident, {})
        submitted = proof.get("submitted_at")
        if submitted and submitted.tzinfo:
            submitted = submitted.astimezone(TZ)
        late_minutes = max(0, math.ceil((submitted - datetime.combine(target, evidence_time(target), TZ)).total_seconds() / 60)) if submitted else None
        trip_labels = travelling.get(nik, []) if nik else []
        result.append({"id": ident, "nik": nik, "name": tech.get("full_name"), "real_job": real_job(tech),
            "username": tech.get("telegram_username"), "telegram_id": tech.get("telegram_user_id") or tech.get("telegram_chat_id") or tech.get("chat_id"),
            "schedule": scheduled or "—", "note": schedule.get("note") or "", "present": present,
            "attendance": attendance, "presence_time": presence.strftime("%H:%M") if presence else "—",
            "actual_code": actual_code, "comparison": comparison, "activity_status": activity_status,
            "attendance_late": bool(present and presence and presence.time().replace(tzinfo=None) > time(7)),
            "activity_present": bool(check.get("checked_in_at")), "activity_time": check.get("checked_in_at"),
            "reason": check.get("absence_reason") or proof.get("absence_reason") or "",
            "evidence_status": proof.get("validation_status") or "Belum upload", "evidence_time": submitted,
            "evidence_late": late_minutes, "sppd": "; ".join(trip_labels) or "—"})
    return result


def totals(rows):
    active = len(rows)
    required = [r for r in rows if r["schedule"] == "M"]
    present = sum(r["present"] for r in rows)
    fulfilled = sum(r["present"] for r in required)
    verified = any(r["present"] or r["attendance"] != "Belum terverifikasi" for r in rows)
    return {"active": active, "required": len(required), "present": present,
        "verified": verified,
        "activity": sum(r["activity_present"] for r in required),
        "percent_total": round(present / active * 100, 1) if active and verified else None,
        "percent_schedule": round(fulfilled / len(required) * 100, 1) if required and verified else None}


def merge_tactical(daily, monthly):
    result = {}
    for row in monthly:
        status = str(row.get("normalized_status") or "").upper()
        if not status:
            continue
        result[(day(row.get("status_date")), store.normalize_nik(row.get("nik")))] = {
            **row, "is_present": status == "MASUK", "attendance_code": status,
            "last_sync_at": row.get("source_synced_at"), "presence_at": None}
    for row in daily:
        result[(day(row.get("status_date")), store.normalize_nik(row.get("nik")))] = row
    return list(result.values())


def overview(target, job="ALL"):
    target = day(target)
    techs = store.fetch_active_technicians()
    schedules = store.fetch_jadwal_kehadiran_for_month(target.year, target.month)
    monthly_source = store.fetch_tactical_monthly_presence(target.replace(day=1))
    rows = assemble(target, techs, schedules, merge_tactical(store.fetch_tactical_status_for_date(target), monthly_source),
        store.fetch_briefing_attendance_for_date(target), activity_rows(target),
        _rows("select * from {s}.surat_tugas_requests where status not in ('REJECTED','CANCELLED')"))
    jobs = sorted({r["real_job"] for r in rows})
    if job != "ALL":
        rows = [r for r in rows if r["real_job"] == job]
    groups = [{"name": j, "totals": totals([r for r in rows if r["real_job"] == j])} for j in sorted({r["real_job"] for r in rows})]
    start = target.replace(day=1)
    end = target.replace(day=calendar.monthrange(target.year, target.month)[1])
    monthly_tactical = merge_tactical(store.fetch_tactical_status_between_dates(start, end), monthly_source)
    daily = []
    today = datetime.now(TZ).date()
    for number in range(1, end.day+1):
        current = target.replace(day=number)
        people = [t for t in techs if job == "ALL" or real_job(t) == job]
        projected = assemble(current, people, schedules, monthly_tactical, [], [], [])
        for group in sorted({r["real_job"] for r in projected}):
            stats = totals([r for r in projected if r["real_job"] == group])
            daily.append({"date": current, "group": group, "stats": stats, "future": current > today,
                "verified": any(day(r.get("status_date")) == current for r in monthly_tactical)})
    return {"rows": rows, "totals": totals(rows), "groups": groups, "jobs": jobs,
        "daily": daily,
        "activity": activity_name(target), "changes": _rows("select c.*,t.full_name from {s}.schedule_changes c join {s}.technicians t on t.id=c.technician_id order by c.id desc limit 30"),
        "unmapped": [r for r in schedules if not store.normalize_nik(r.get("nik"))]}


def update_schedule(technician_id, target, new_code, reason, actor, replacement=None, expected=None, owner=""):
    target, replacement = day(target), day(replacement) if replacement else None
    new_code = code(new_code)
    if not target or new_code not in CODES | {""} or not reason.strip():
        raise ValueError("Tanggal, status M/L/I/S/C/A dan alasan perubahan wajib diisi.")
    if new_code in {"I", "S"} and (not replacement or replacement <= target):
        raise ValueError("Izin/sakit memerlukan tanggal masuk pengganti setelah tanggal izin/sakit.")
    with store._connect() as conn, conn.cursor() as cur:
        schema = sql.Identifier(store._schema_name())
        cur.execute(sql.SQL("select * from {}.technicians where id=%s and active is true for update").format(schema), (technician_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError("Teknisi aktif tidak ditemukan.")
        tech = dict(zip([d.name for d in cur.description], row))
        nik = store.normalize_nik(tech.get("nik"))
        if not nik:
            raise ValueError("NIK master teknisi wajib diisi.")
        dates = [(target, new_code)] + ([(replacement, "M")] if new_code in {"I", "S"} else [])
        changes = []
        for current, status in dates:
            cur.execute(sql.SQL("select status from {}.jadwal_kehadiran_entries where schedule_date=%s and nik=%s order by updated_at desc,id desc limit 1 for update").format(schema), (current, nik))
            old_row = cur.fetchone()
            old = code(old_row[0]) if old_row else "—"
            if current == target and expected is not None and old != expected:
                raise ValueError("Jadwal telah diubah pengguna lain. Muat ulang sebelum menyimpan.")
            if current == replacement and old != "L":
                raise ValueError("Tanggal pengganti harus memiliki jadwal L/libur.")
            cur.execute(sql.SQL("delete from {}.jadwal_kehadiran_entries where schedule_date=%s and nik=%s").format(schema), (current, nik))
            if status:
                cur.execute(sql.SQL("""insert into {}.jadwal_kehadiran_entries(entry_key,schedule_date,group_name,full_name,nik,status,note,input_by,input_timestamp)
                    values(%s,%s,%s,%s,%s,%s,%s,%s,now())""").format(schema), (f"{current}|{real_job(tech)}|{nik}", current, real_job(tech), tech["full_name"], nik, status, reason, actor))
            cur.execute(sql.SQL("insert into {}.schedule_changes(technician_id,schedule_date,old_status,new_status,replacement_date,reason,actor) values(%s,%s,%s,%s,%s,%s,%s) returning id").format(schema), (technician_id,current,old,status or '—',replacement,reason,actor))
            change_id = cur.fetchone()[0]
            changes.append(f"{current:%d/%m/%Y}: {old} → {status or '—'}")
        message = f"📝 PERUBAHAN JADWAL\nTeknisi: {tech['full_name']}\nNIK: {nik}\n" + "\n".join(changes) + f"\nAlasan: {reason}\nDiubah oleh: {actor}\nWaktu: {datetime.now(TZ):%d/%m/%Y %H:%M} WIB"
        destinations = {str(v) for v in (owner, tech.get("telegram_user_id") or tech.get("telegram_chat_id") or tech.get("chat_id")) if v}
        for dest in destinations:
            cur.execute(sql.SQL("insert into {}.attendance_notifications(event_key,chat_id,message) values(%s,%s,%s)").format(schema), (f"schedule:{change_id}:{dest}", dest, message))
    return message


def queue_report(now=None):
    now = now or datetime.now(TZ)
    data = overview(now)
    rows = data["rows"]
    required = [r for r in rows if r["schedule"] == "M"]
    summary = totals(rows)
    recap = now.hour >= 8
    header = "📊 REKAP" if recap else "🔔 REMINDER"
    lines = [f"{header} {str(data['activity']).upper()} — SEMUA TEKNISI TERJADWAL MASUK",
             f"{now:%d/%m/%Y %H:%M} WIB", "",
             f"Terjadwal masuk: {len(required)} teknisi",
             f"Absen terkonfirmasi: {sum(r['present'] for r in required)} / {len(required)}",
             f"Hadir kegiatan: {summary['activity']} / {len(required)}",
             f"Evidence sudah diunggah: {sum(bool(r['evidence_time']) for r in required)} / {len(required)}"]
    if summary['percent_schedule'] is not None:
        lines.append(f"Pemenuhan jadwal: {summary['percent_schedule']}%")
    if not required:
        lines.append("⚠ Jadwal masuk belum tersedia. Lengkapi jadwal di web.")
    if not summary['verified']:
        lines.extend(["", "⚠ Kehadiran Tactical belum terverifikasi. Status mangkir belum dapat ditentukan."])
    lines.extend(['', '\U0001f4cb Perlu tindak lanjut'])
    for r in required:
        mention='@'+str(r['username']).lstrip('@') if r['username'] else str(r['name'])
        symbols=(' \U0001f4f7' if r['evidence_time'] else '')+(' \u2705' if r['activity_present'] else ' \u274c' if r.get('reason') else '')
        details=[]
        if summary['verified'] and not r['present']:details.append(r['attendance'])
        if r['sppd'] != '\u2014':details.append('SPPD: '+r['sppd'])
        if r.get('reason'):details.append('alasan: '+r['reason'])
        lines.append('\u2022 '+mention+symbols+(' \u2014 '+'; '.join(details) if details else ''))
    if required:
        lines.append('Nama di atas masih perlu melengkapi kehadiran kegiatan dan/atau evidence; rincian khusus dicantumkan jika ada.')
    lines.extend(['', '\u23f0 Batas waktu',
                  f'\u2022 Hadir kegiatan ditutup pukul {presence_label(now)}.',
                  f'\u2022 Peserta tercatat hadir: /kegiatan sampai {evidence_label(now)}; setelah itu evidence ditandai terlambat.',
                  '', 'Teknisi SPPD tetap wajib absen.', 'Silakan update melalui /kegiatan.'])
    if now.hour == 14:
        from monthly_discipline import section
        lines.extend(section(now, {int(r['id']) for r in rows if r.get('id')}))
    chunks, chunk = [], ""
    for line in lines:
        if len(chunk) + len(line) > 3500:
            chunks.append(chunk)
            chunk = ""
        chunk += line + "\n"
    if chunk:
        chunks.append(chunk)
    for index, message in enumerate(chunks):
        _rows("insert into {s}.attendance_notifications(event_key,chat_id,thread_id,message) values(%s,%s,%s,%s) on conflict(event_key) do nothing", (f"attendance:{now:%Y-%m-%d}:{now.hour}:{index}", BEST_CHAT, BEST_THREAD, message))


def pending_notifications():
    return _rows("select * from {s}.attendance_notifications where sent_at is null and created_at > now() - interval '3 days' order by id limit 50")


def mark_sent(ident):
    _rows("update {s}.attendance_notifications set sent_at=now() where id=%s", (ident,))


def master_label(value):
    return str(value or "BELUM MAPPING").strip().upper()


def sto_labels(value):
    return [v.strip() for v in re.split(r"[/,;]+", master_label(value)) if v.strip()]


def build_month_matrix(target, technicians, schedules, tactical, briefings, checkins, trips, sa="ALL", job="ALL", sto="ALL", now=None,
        search="", schedule_status="ALL", comparison="ALL", activity="ALL", compare_day=None):
    target = day(target).replace(day=1)
    now = now or datetime.now(TZ)
    query = str(search or "").strip().casefold()
    reference_day = min(max(int(compare_day or (now.day if (target.year,target.month)==(now.year,now.month) else 1)),1),calendar.monthrange(target.year,target.month)[1])
    people = [t for t in technicians if (sa == "ALL" or master_label(t.get("service_area")) == sa)
        and (job == "ALL" or real_job(t) == job) and (sto == "ALL" or sto in sto_labels(t.get("sto")))
        and (not query or query in str(t.get("full_name") or "").casefold() or query in store.normalize_nik(t.get("nik")))]
    reference = target.replace(day=reference_day)
    reference_rows = assemble(reference,people,schedules,tactical,[r for r in briefings if day(r.get('briefing_date'))==reference],
        [r for r in checkins if day(r.get('activity_date'))==reference],trips,now)
    selected_ids = {r['id'] for r in reference_rows if (schedule_status=='ALL' or (r['schedule']=='—' if schedule_status=='EMPTY' else r['schedule']==schedule_status))
        and (comparison=='ALL' or r['comparison']==comparison) and (activity=='ALL' or r['activity_status']==activity)}
    people = [t for t in people if int(t['id']) in selected_ids]
    days = [{"date":date(target.year,target.month,d),"number":d,"weekday":["Sen","Sel","Rab","Kam","Jum","Sab","Min"][date(target.year,target.month,d).weekday()],
        "weekend": date(target.year,target.month,d).weekday() >= 5} for d in range(1,calendar.monthrange(target.year,target.month)[1]+1)]
    matrix = {int(t["id"]):{"id":int(t["id"]),"nik":store.normalize_nik(t.get("nik")),"name":t.get("full_name"),
        "sa":master_label(t.get("service_area")),"sto":master_label(t.get("sto")),"job":real_job(t),"cells":[],
        "counts":{c:0 for c in sorted(CODES)},"empty":0} for t in people}
    daily = []
    schedules_by_day = group_by_day(schedules, "schedule_date")
    tactical_by_day = group_by_day(tactical, "status_date")
    proofs_by_day = group_by_day(briefings, "briefing_date")
    activities_by_day = group_by_day(checkins, "activity_date")
    for calendar_day in days:
        current = calendar_day["date"]
        projected = assemble(current,people,schedules_by_day.get(current,[]),tactical_by_day.get(current,[]),
            proofs_by_day.get(current,[]),activities_by_day.get(current,[]),trips,now)
        counts = {c:sum(r["schedule"]==c for r in projected) for c in sorted(CODES)}
        stats = totals(projected)
        required = [r for r in projected if r["schedule"] == "M"]
        known = sum(r["present"] or r["attendance"] != "Belum terverifikasi" for r in projected)
        daily.append({"counts":counts,"empty":sum(r["schedule"]=="—" for r in projected),"stats":stats,
            "future":current>now.date(),"known":known,"activity_percent":round(stats["activity"]/len(required)*100,1) if required and current<=now.date() and current.weekday()!=6 else None})
        for row in projected:
            entry = matrix[row["id"]]
            status = row["schedule"] if row["schedule"] in CODES else ""
            entry["cells"].append({**row,"date":current.isoformat(),"code":status})
            if status:
                entry["counts"][status]+=1
            else:
                entry["empty"]+=1
    counts = {c:sum(r["counts"][c] for r in matrix.values()) for c in sorted(CODES)}
    cells = [cell for row in matrix.values() for cell in row["cells"]]
    usual = {field:Counter(cell[field] for cell in cells).most_common(1)[0][0] if cells else "" for field in ("attendance","presence_time")}
    return {"rows":list(matrix.values()),"days":days,"daily":daily,"counts":counts,"usual":usual,
        "empty":sum(r["empty"] for r in matrix.values()),"technician_count":len(people),"codes":["M","L","I","S","C","A"],
        "compare_day":reference_day,"reference_date":reference,"activity_name":activity_name(reference),
        "sa_options":sorted({master_label(t.get("service_area")) for t in technicians}),
        "job_options":sorted({real_job(t) for t in technicians}),
        "sto_options":sorted({v for t in technicians for v in sto_labels(t.get("sto"))})}


def month_matrix(target, sa="ALL", job="ALL", sto="ALL", **filters):
    target = day(target).replace(day=1)
    end = target.replace(day=calendar.monthrange(target.year,target.month)[1])
    result = build_month_matrix(target,store.fetch_active_technicians(),store.fetch_jadwal_kehadiran_for_month(target.year,target.month),
        merge_tactical(store.fetch_tactical_status_between_dates(target,end),store.fetch_tactical_monthly_presence(target)),
        _rows("select * from {s}.briefing_attendance where briefing_date between %s and %s",(target,end)),
        _rows("select * from {s}.activity_checkins where activity_date between %s and %s",(target,end)),
        _rows("select * from {s}.surat_tugas_requests where status not in ('REJECTED','CANCELLED')"),sa,job,sto,**filters)
    result["changes"] = _rows("select c.*,t.full_name from {s}.schedule_changes c join {s}.technicians t on t.id=c.technician_id where c.schedule_date between %s and %s order by c.id desc limit 30",(target,end))
    return result

