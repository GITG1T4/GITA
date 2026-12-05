"""Monthly technician evaluation and auditable HSA/Korlap adjustments."""
import calendar
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from briefing_rules import presence_time,evidence_time
from psycopg import sql
import postgres_store as store
import attendance_control as attendance

TZ = ZoneInfo('Asia/Jakarta')
ACTIVITY_START = date(2026, 10, 20)
WEIGHTS = {'ps_score': 60, 'attendance_score': 20, 'punctuality_score': 10, 'activity_score': 10}


def month_bounds(value, now=None):
    now = now or datetime.now(TZ)
    try:
        start = date.fromisoformat(value + '-01')
    except (ValueError, TypeError):
        raise ValueError('Bulan wajib berformat YYYY-MM.')
    if start > now.date():
        raise ValueError('Bulan evaluasi belum berlangsung.')
    return start, min(date(start.year, start.month, calendar.monthrange(start.year, start.month)[1]), now.date())


def band(score):
    return 'Sangat baik' if score >= 90 else 'Baik' if score >= 80 else 'Perlu peningkatan' if score >= 70 else 'Perlu pembinaan' if score >= 60 else 'Prioritas evaluasi'


def calculate(tech, start, end, ps, schedules, actual, lens, activities, evidence, adjustments, now, reviews=None):
    target = 66 * end.day / calendar.monthrange(start.year, start.month)[1]
    planned = verified = present = timed = ontime = required_activity = attended = proof_due = 0
    proof_value = 0.0
    for current, schedule in schedules.items():
        if not start <= current <= end or attendance.code(schedule.get('status')) != 'M':
            continue
        source = actual.get(current)
        code = attendance.code(source.get('attendance_code')) if source else ''
        if code in {'I', 'S', 'C'}:  # Recorded official exemptions.
            continue
        planned += 1
        is_present = bool(source and source.get('is_present') is True)
        synced = source.get('last_sync_at') if source else None
        definitive_absence = bool(source and not is_present and code in {'A', ''} and synced and
                                  synced.astimezone(TZ) >= datetime.combine(current, time(13, 45), TZ))
        if is_present or definitive_absence:
            verified += 1
        if is_present:
            present += 1
            stamp = source.get('presence_at')
            if not stamp:
                local = lens.get(current, {})
                if attendance.code(local.get('keterangan')) == 'M':
                    stamp = local.get('input_timestamp')
            if isinstance(stamp, datetime) and attendance.day(stamp) == current:
                timed += 1
                stamp = stamp.astimezone(TZ) if stamp.tzinfo else stamp.replace(tzinfo=TZ)
                ontime += stamp.time().replace(tzinfo=None) <= time(7)
    from activity_evaluation import summarize
    activity_summary=summarize(tech['id'],start,end,schedules,actual,activities,evidence,reviews or {},now)
    required_activity=activity_summary['score_required'];attended=activity_summary['score_present']
    proof_due=activity_summary['proof_due'];proof_value=activity_summary['proof_value']
    components = {'ps_score': min(ps / target, 1) * 100,
                  'attendance_score': present / planned * 100 if planned and verified == planned else None,
                  'punctuality_score': ontime / present * 100 if present and timed == present else None,
                  'activity_score': None}
    incomplete = (not schedules or planned != verified or timed != present or activity_summary['pending']>0)
    if required_activity:
        # Before the evidence deadline its 40% is not scored yet.
        if proof_due == required_activity:
            components['activity_score'] = 60 * attended / required_activity + 40 * proof_value / proof_due
        else:
            incomplete = True
    applicable = dict(WEIGHTS)
    if not planned:
        applicable.pop('attendance_score'); applicable.pop('punctuality_score')
    elif verified == planned and not present:
        applicable.pop('punctuality_score')  # Absence is already scored under attendance.
    if not required_activity:
        applicable.pop('activity_score')
    available = {key: weight for key, weight in applicable.items() if components[key] is not None}
    base = sum(components[key] * weight for key, weight in available.items()) / sum(available.values())
    korlap = sum(float(row['points']) for row in adjustments if row['role'] == 'KORLAP' and not row['voided'])
    hsa = sum(float(row['points']) for row in adjustments if row['role'] == 'HSA' and not row['voided'])
    final = max(0, min(100, base + korlap + hsa))
    return dict(id=tech['id'], nik=tech['nik'], name=tech['full_name'],
                sa=tech.get('service_area') or tech.get('sub_area') or 'Belum mapping',
                sto=tech.get('sto_valid_db') or tech.get('sto') or '-', job=tech.get('job_id_real'),
                ps=ps, target=round(target, 2), attainment=round(ps / target * 100, 2),
                **{key: round(value, 2) if value is not None else None for key, value in components.items()},
                scheduled=planned, verified=verified, present=present, late=timed-ontime,
                absent_confirmed=max(0,verified-present), attendance_unverified=max(0,planned-verified), activity_summary=activity_summary,
                timestamps=timed, activities=attended, activity_required=required_activity,
                evidence_value=proof_value, evidence_required=proof_due,
                base=round(base, 2), korlap=korlap, hsa=hsa, final=round(final, 2),
                incomplete=incomplete, provisional=incomplete or end >= now.date(),
                category=band(final), adjustments=adjustments)


def install():
    schema = sql.Identifier(store._schema_name())
    with store.get_connection() as conn:
        conn.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.technician_evaluations (
            id bigserial PRIMARY KEY, technician_id bigint NOT NULL REFERENCES {}.technicians(id),
            period date NOT NULL, event_date date NOT NULL, indicator text NOT NULL,
            event_key text NOT NULL, points numeric(5,2) NOT NULL CHECK(points BETWEEN -10 AND 10 AND points<>0),
            role text NOT NULL CHECK(role IN ('HSA','KORLAP')), actor text NOT NULL,
            note text NOT NULL, evidence_url text NOT NULL DEFAULT '', voided boolean NOT NULL DEFAULT false,
            revision integer NOT NULL DEFAULT 1, created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())''').format(schema, schema))
        conn.execute(sql.SQL('''CREATE UNIQUE INDEX IF NOT EXISTS technician_evaluations_incident
            ON {}.technician_evaluations(technician_id,event_date,event_key) WHERE NOT voided''').format(schema))
        conn.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.technician_evaluation_audit(
            id bigserial PRIMARY KEY, evaluation_id bigint NOT NULL REFERENCES {}.technician_evaluations(id),
            actor text NOT NULL, action text NOT NULL, reason text NOT NULL,
            before_data jsonb, after_data jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now())''').format(schema, schema))


def read_rows(cur):
    names = [column.name for column in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def save(payload, actor, role):
    if role not in {'HSA', 'KORLAP'} or not actor:
        raise PermissionError('Penilaian hanya untuk HSA atau Korlap terverifikasi.')
    if not store.is_write_enabled():
        raise ValueError('Penyimpanan tidak tersedia.')
    now = datetime.now(TZ)
    start, _ = month_bounds(str(payload.get('month', '')), now)
    ident = int(payload.get('id') or 0)
    revision = int(payload.get('revision') or 0)
    tech_id = int(payload.get('technician_id') or 0)
    action = str(payload.get('action') or 'save')
    if action not in {'save', 'void'}:
        raise ValueError('Tindakan tidak valid.')
    reason = str(payload.get('change_reason') or '').strip()
    if ident and not 3 <= len(reason) <= 2000:
        raise ValueError('Alasan perubahan/pembatalan wajib, minimal 3 karakter.')
    schema = sql.Identifier(store._schema_name())
    with store.get_connection() as conn, conn.cursor() as cur:
        cur.execute('SELECT pg_advisory_xact_lock(%s,%s)', (9162, tech_id))
        cur.execute(sql.SQL("SELECT id FROM {}.technicians WHERE id=%s AND active AND archived_at IS NULL AND upper(trim(job_id_real))='TEKNISI_PROVISIONING' FOR SHARE").format(schema), (tech_id,))
        if not cur.fetchone():
            raise ValueError('Teknisi aktif tidak ditemukan.')
        before = None
        if ident:
            cur.execute(sql.SQL('SELECT * FROM {}.technician_evaluations WHERE id=%s FOR UPDATE').format(schema), (ident,))
            found = read_rows(cur)
            if not found:
                raise ValueError('Penilaian tidak ditemukan.')
            before = found[0]
            if before['technician_id'] != tech_id or before['period'] != start or before['voided'] or before['revision'] != revision:
                raise ValueError('Penilaian berubah atau periode tidak sesuai. Muat ulang rincian.')
            if before['actor'] != actor and role != 'HSA':
                raise PermissionError('Hanya penilai asal atau HSA dapat mengubah penilaian.')
        elif action == 'void':
            raise ValueError('Penilaian tidak ditemukan.')
        record_role = before['role'] if before else role
        if action == 'void':
            values = before
            points = Decimal(0)
        else:
            try:
                points = Decimal(str(payload.get('points')))
            except InvalidOperation:
                raise ValueError('Poin harus berupa angka.')
            if not points.is_finite() or points == 0 or not -10 <= points <= 10 or points != points.quantize(Decimal('.01')):
                raise ValueError('Poin antara -10 dan +10, bukan nol, maksimal 2 desimal.')
            event = date.fromisoformat(str(payload.get('event_date', '')))
            label = str(payload.get('indicator') or '').strip()
            note = str(payload.get('note') or '').strip()
            url = str(payload.get('evidence_url') or '').strip()
            if event.replace(day=1) != start or event > now.date():
                raise ValueError('Tanggal kejadian harus dalam bulan evaluasi dan tidak di masa depan.')
            if not 3 <= len(label) <= 120 or not 3 <= len(note) <= 2000:
                raise ValueError('Indikator dan keterangan wajib diisi, minimal 3 karakter.')
            if url and (len(url) > 2000 or not url.lower().startswith(('https://', 'http://'))):
                raise ValueError('Tautan evidence harus HTTP/HTTPS.')
            if payload.get('confirm_unique') is not True:
                raise ValueError('Konfirmasi bahwa kejadian belum dinilai dan bukan pengurangan otomatis yang sama.')
            values = dict(event_date=event, indicator=label, event_key=' '.join(label.casefold().split()),
                          note=note, evidence_url=url)
        cur.execute(sql.SQL('''SELECT coalesce(sum(points),0) FROM {}.technician_evaluations
            WHERE technician_id=%s AND period=%s AND role=%s AND NOT voided AND id<>%s''').format(schema),
                    (tech_id, start, record_role, ident))
        total = Decimal(cur.fetchone()[0]) + points
        if not -10 <= total <= 10:
            raise ValueError('Total penyesuaian ' + record_role + ' per bulan wajib antara -10 dan +10 poin.')
        if action == 'save':
            cur.execute(sql.SQL('''SELECT id FROM {}.technician_evaluations WHERE technician_id=%s
                AND event_date=%s AND event_key=%s AND NOT voided AND id<>%s''').format(schema),
                        (tech_id, values['event_date'], values['event_key'], ident))
            if cur.fetchone():
                raise ValueError('Kejadian dengan tanggal dan indikator yang sama sudah dinilai.')
        if action == 'void':
            cur.execute(sql.SQL('UPDATE {}.technician_evaluations SET voided=true,revision=revision+1,updated_at=now() WHERE id=%s RETURNING *').format(schema), (ident,))
        elif ident:
            cur.execute(sql.SQL('''UPDATE {}.technician_evaluations SET event_date=%s,indicator=%s,event_key=%s,
                points=%s,note=%s,evidence_url=%s,revision=revision+1,updated_at=now() WHERE id=%s RETURNING *''').format(schema),
                        (values['event_date'], values['indicator'], values['event_key'], points, values['note'], values['evidence_url'], ident))
        else:
            cur.execute(sql.SQL('''INSERT INTO {}.technician_evaluations(technician_id,period,event_date,indicator,event_key,points,role,actor,note,evidence_url)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''').format(schema),
                        (tech_id,start,values['event_date'],values['indicator'],values['event_key'],points,record_role,actor,values['note'],values['evidence_url']))
        after = read_rows(cur)[0]
        cur.execute(sql.SQL('''INSERT INTO {}.technician_evaluation_audit(evaluation_id,actor,action,reason,before_data,after_data)
            VALUES(%s,%s,%s,%s,%s::jsonb,%s::jsonb)''').format(schema),
                    (after['id'],actor,action,reason or values['note'],json.dumps(before,default=str) if before else None,json.dumps(after,default=str)))
        return after


def rank_rows(rows):
    def punctuality(row):
        return row['punctuality_score'] if row['punctuality_score'] is not None else -1
    ordered = sorted(rows, key=lambda r: (-r['final'], -r['attainment'], -punctuality(r), r['name']))
    previous = None
    rank = 0
    for index, row in enumerate(ordered, 1):
        key = (row['final'], row['attainment'], punctuality(row))
        if key != previous:
            rank = index
        row['rank'] = rank
        previous = key
    return ordered


def dashboard(month):
    now = datetime.now(TZ)
    start, end = month_bounds(month, now)
    techs = [row for row in store.fetch_active_technicians()
             if str(row.get('job_id_real') or '').strip().upper() == 'TEKNISI_PROVISIONING'
             and store.normalize_nik(row.get('nik'))]
    schedules = store.fetch_jadwal_kehadiran_for_month(start.year, start.month)
    tactical = attendance.merge_tactical(store.fetch_tactical_status_between_dates(start,end), store.fetch_tactical_monthly_presence(start))
    local = store.fetch_attendance_between_dates(start,end)
    ps_rows = store.fetch_performance_dashboard(start_date=start,end_date=end).get('technician_rows', [])
    ps = {store.normalize_nik(row['technician_nik']): int(row['ps_count']) for row in ps_rows}
    schema = sql.Identifier(store._schema_name())
    with store.get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql.SQL('SELECT * FROM {}.activity_absence_reviews WHERE activity_date BETWEEN %s AND %s').format(schema),(start,end));activity_reviews=read_rows(cur)
        cur.execute(sql.SQL('SELECT * FROM {}.activity_checkins WHERE activity_date BETWEEN %s AND %s').format(schema),(start,end));checks=read_rows(cur)
        cur.execute(sql.SQL('SELECT * FROM {}.briefing_attendance WHERE briefing_date BETWEEN %s AND %s').format(schema),(start,end));proofs=read_rows(cur)
        cur.execute(sql.SQL('SELECT * FROM {}.technician_evaluations WHERE period=%s ORDER BY created_at,id').format(schema),(start,));evaluations=read_rows(cur)
        cur.execute(sql.SQL('''SELECT a.* FROM {}.technician_evaluation_audit a JOIN {}.technician_evaluations e
            ON e.id=a.evaluation_id WHERE e.period=%s ORDER BY a.id DESC''').format(schema,schema),(start,));audit=read_rows(cur)
    rows=[]
    for tech in techs:
        nik=store.normalize_nik(tech['nik']);ident=tech['id'];planned={}
        for row in schedules:
            if store.normalize_nik(row.get('nik'))==nik:
                planned.setdefault(attendance.day(row.get('schedule_date')),row)
        actual={attendance.day(r.get('status_date')):r for r in tactical if store.normalize_nik(r.get('nik'))==nik}
        lens={}
        for row in local:
            if store.normalize_nik(row.get('nik'))==nik:lens.setdefault(attendance.day(row.get('attendance_date')),row)
        own=[r for r in evaluations if r['technician_id']==ident]
        item=calculate(tech,start,end,ps.get(nik,0),planned,actual,lens,
                       {r['activity_date']:r for r in checks if r['technician_id']==ident},
                       {r['briefing_date']:r for r in proofs if r['technician_id']==ident},own,now,
                       reviews={r['activity_date']:r for r in activity_reviews if r['technician_id']==ident})
        item['audit']=[r for r in audit if r['evaluation_id'] in {e['id'] for e in own}]
        rows.append(item)
    rows = rank_rows(rows)
    return dict(month=month,start=str(start),end=str(end),rows=rows,generated_at=now.isoformat(),
                target=round(66*end.day/calendar.monthrange(start.year,start.month)[1],2),
                note='Ranking bulan berjalan bersifat sementara. Data belum terverifikasi tidak dianggap pelanggaran; ranking dihitung sesuai filter, termasuk skor sementara untuk baris belum lengkap. Evidence dinilai sejak 20/10/2026. PS mengikuti snapshot terakhir.')
