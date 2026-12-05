"""Read-only daily activity/Lensa indicators for assignment pickers (Jakarta time)."""
from __future__ import annotations
from collections import defaultdict
from datetime import date,datetime,time
from zoneinfo import ZoneInfo
import logging
from flask import jsonify,make_response
from psycopg import sql

TZ=ZoneInfo('Asia/Jakarta')

def day(value):
    if isinstance(value,datetime):return value.astimezone(TZ).date() if value.tzinfo else value.date()
    if isinstance(value,date):return value
    try:return date.fromisoformat(str(value)[:10])
    except (ValueError,TypeError):return None

def norm(value):return str(value or '').strip().upper()
def nik(value):return str(value or '').strip().removesuffix('.0')
def ident(value):
    try:return int(value)
    except (TypeError,ValueError):return None

def version(row):
    raw=row.get('updated_at') or row.get('input_timestamp') or row.get('checked_in_at') or row.get('submitted_at') or row.get('input_time')
    try:
        dt=raw if isinstance(raw,datetime) else datetime.fromisoformat(str(raw).replace('Z','+00:00'))
        stamp=dt.replace(tzinfo=TZ).timestamp() if dt.tzinfo is None else dt.timestamp()
    except (ValueError,TypeError):stamp=0
    return stamp,ident(row.get('id')) or 0

def indicator(state,label,late=False):return {'state':state,'label':label,'late':bool(late)}

def activity_indicator(check,proof,ready,target):
    metadata=proof.get('metadata') or {}
    if not isinstance(metadata,dict):metadata={}
    explicit=norm(metadata.get('status'))
    present=bool(check.get('checked_in_at'))
    absent=bool(str(check.get('absence_reason') or proof.get('absence_reason') or '').strip())
    if (present and absent) or (present and explicit=='ABSENT') or (absent and explicit=='PRESENT'):
        return indicator('unverified','Perlu verifikasi')
    if present or explicit=='PRESENT':return indicator('present','Hadir')
    if absent or explicit=='ABSENT' or proof.get('absence_reason'):return indicator('absent','Tidak hadir')
    # A valid evidence photo alone is not proof of a recorded attendance choice.
    if not ready:return indicator('unverified','Belum terverifikasi')
    if target.weekday()==6:return indicator('not_scheduled','Tidak dijadwalkan')
    return indicator('not_recorded','Belum tercatat')

def lensa_indicator(row,ready):
    if not ready:return indicator('unverified','Belum terverifikasi')
    if not row:return indicator('not_recorded','Belum tercatat')
    code=norm(row.get('keterangan'))
    if code in {'HADIR','MASUK','H','M','PRESENT'}:
        late=row.get('is_late') is True or any(word in norm(row.get('status_waktu'))+' '+norm(row.get('status_absen')) for word in ['TELAT','TERLAMBAT'])
        return indicator('present','Hadir · terlambat' if late else 'Hadir',late)
    if code in {'SAKIT','IZIN','CUTI','LIBUR','TIDAK HADIR','TIDAK ABSEN/MANGKIR','ALPA','A','L','I','S','C','ABSENT'}:
        return indicator('absent','Tidak hadir')
    if code in {'BELUM ADA USER LENSA','GAGAL LOGIN'}:return indicator('blocked','Kendala Lensa')
    return indicator('unverified','Belum terverifikasi')

def project(technicians,attendance,activities,briefings,target,*,ready=None):
    ready=ready or {'lensa':True,'activities':True,'briefings':True}
    active={ident(t.get('id')):t for t in technicians if ident(t.get('id')) and t.get('active') is not False and not t.get('archived_at')}
    by_nik=defaultdict(list)
    for key,t in active.items():
        if nik(t.get('nik')):by_nik[nik(t['nik'])].append(key)
    def index(rows,date_field):
        result={}
        for row in sorted(rows,key=version,reverse=True):
            if day(row.get(date_field))!=target:continue
            key=ident(row.get('technician_id'));number=nik(row.get('nik'))
            if key in active:
                if number and nik(active[key].get('nik')) and number!=nik(active[key].get('nik')):continue
            elif number and len(by_nik[number])==1:key=by_nik[number][0]
            else:continue
            result.setdefault(key,row)
        return result
    lensa=index(attendance,'attendance_date');checks=index(activities,'activity_date');proof=index(briefings,'briefing_date')
    return {str(key):{'briefing':activity_indicator(checks.get(key,{}),proof.get(key,{}),ready.get('activities',False) and ready.get('briefings',False),target),
                      'lensa':lensa_indicator(lensa.get(key,{}),ready.get('lensa',False))} for key in active}

def read_activities(store,target):
    with store._connect() as conn,conn.cursor() as cur:
        cur.execute(sql.SQL('select technician_id,activity_date,checked_in_at,absence_reason from {}.activity_checkins where activity_date=%s').format(sql.Identifier(store._schema_name())),(target,))
        return [dict(zip([d.name for d in cur.description],row)) for row in cur.fetchall()]

def read_lensa(store,target):
    # Use the same daily/monthly Tactical projection as the schedule page.
    from attendance_control import merge_tactical
    tactical = merge_tactical(store.fetch_tactical_status_for_date(target),
                              store.fetch_tactical_monthly_presence(target.replace(day=1)))
    result=[]
    for row in tactical:
        if day(row.get('status_date'))!=target:continue
        present=row.get('is_present') is True
        stamp=row.get('presence_at')
        local_stamp=stamp.astimezone(TZ) if isinstance(stamp,datetime) and stamp.tzinfo else stamp
        result.append({**row,'attendance_date':target,
                       'keterangan':'HADIR' if present else row.get('attendance_code'),
                       'is_late':bool(present and isinstance(local_stamp,datetime) and local_stamp.time().replace(tzinfo=None)>time(7)),
                       'updated_at':row.get('last_sync_at')})
    known={nik(r.get('nik')) for r in result if nik(r.get('nik'))}
    result.extend(r for r in store.fetch_attendance_for_date(target) if nik(r.get('nik')) not in known)
    return result

def collect(store,now=None,activity_reader=None):
    now=now or datetime.now(TZ)
    if now.tzinfo is None:now=now.replace(tzinfo=TZ)
    target=now.astimezone(TZ).date()
    if not store or not store.is_read_enabled():raise RuntimeError('Attendance source unavailable')
    technicians=store.fetch_active_technicians();ready={};rows={}
    providers={'lensa':lambda:read_lensa(store,target),'activities':lambda:(activity_reader or read_activities)(store,target),'briefings':lambda:store.fetch_briefing_attendance_for_date(target)}
    for source,read in providers.items():
        try:rows[source]=read();ready[source]=True
        except Exception:
            logging.getLogger(__name__).warning('Assignment attendance source unavailable: %s',source)
            rows[source]=[];ready[source]=False
    activity='Apel DOW' if target.weekday()==2 else 'LMB' if target.weekday()==5 else 'Kegiatan' if target.weekday()==6 else 'Briefing'
    return {'ok':True,'date':target.isoformat(),'timezone':'Asia/Jakarta','activity_label':activity,'sources_ready':ready,
            'technicians':project(technicians,rows['lensa'],rows['activities'],rows['briefings'],target,ready=ready)}

def register(app,store,clock=None,activity_reader=None):
    @app.get('/api/dispatch/technician-attendance')
    def assignment_attendance_status():
        # The application's existing before_request authentication applies to this endpoint.
        try:payload=collect(store,now=clock() if clock else None,activity_reader=activity_reader);status=200
        except Exception:
            logging.getLogger(__name__).warning('Assignment attendance snapshot unavailable')
            payload={'ok':False,'error':'Status kehadiran belum dapat dibaca.'};status=503
        response=make_response(jsonify(payload),status);response.headers['Cache-Control']='private, no-store';return response
