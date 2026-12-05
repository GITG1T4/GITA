"""Month-to-date incident counts for the 14:00 attendance report. Read-only."""
from collections import Counter
from datetime import date,datetime,time,timedelta
from zoneinfo import ZoneInfo
import re
from briefing_rules import presence_time,evidence_time
TZ=ZoneInfo('Asia/Jakarta')
KEYS=('absent','late','briefing','missing_evidence','late_evidence')
LABELS={'absent':'Tidak hadir','late':'Telat absen','briefing':'Tidak briefing','missing_evidence':'Belum evidence','late_evidence':'Evidence terlambat'}
def day(v):
 if isinstance(v,datetime):return v.astimezone(TZ).date() if v.tzinfo else v.date()
 if isinstance(v,date):return v
 try:return date.fromisoformat(str(v)[:10])
 except (ValueError,TypeError):return None
def stamp(v,current):
 if isinstance(v,time):v=datetime.combine(current,v)
 if not isinstance(v,datetime):
  try:v=datetime.fromisoformat(str(v).replace('Z','+00:00'))
  except (ValueError,TypeError):return None
 return v.astimezone(TZ) if v.tzinfo else v.replace(tzinfo=TZ)
def code(v):return {'MASUK':'M','HADIR':'M','LIBUR':'L','IZIN':'I','SAKIT':'S','CUTI':'C','ALPA':'A','TIDAK ABSEN/MANGKIR':'A','TIDAK HADIR':'A'}.get(str(v or '').strip().upper(),str(v or '').strip().upper())
def version(row):
 current=day(row.get('schedule_date') or row.get('attendance_date') or row.get('activity_date') or row.get('briefing_date')) or date(1970,1,1)
 value=stamp(row.get('updated_at') or row.get('input_timestamp') or row.get('input_time') or row.get('submitted_at'),current)
 return value.timestamp() if value else 0,int(row.get('id') or 0)
def project(now,technicians,schedules,tactical,lensa,checkins,proofs):
 now=now.astimezone(TZ) if now.tzinfo else now.replace(tzinfo=TZ);start=now.date().replace(day=1);end=now.date();techs={int(t['id']):t for t in technicians if t.get('active') is not False and not t.get('archived_at')};niks={}
 for ident,t in techs.items():niks.setdefault(str(t.get('nik') or '').strip().removesuffix('.0'),[]).append(ident)
 def idx(rows,field,by_nik=False):
  out={}
  for r in sorted(rows,key=version,reverse=True):
   current=day(r.get(field))
   if not current or not start<=current<=end:continue
   number=str(r.get('nik') or '').strip().removesuffix('.0')
   if by_nik:
    matches=niks.get(number,[]);ident=matches[0] if number and len(matches)==1 else None
   else:
    try:ident=int(r.get('technician_id') or 0)
    except (TypeError,ValueError):ident=None
    if ident in techs and number and str(techs[ident].get('nik') or '').strip().removesuffix('.0')!=number:continue
    if ident not in techs:
     matches=niks.get(number,[]);ident=matches[0] if number and len(matches)==1 else None
   if ident in techs:out.setdefault((ident,current),r)
  return out
 planned=idx(schedules,'schedule_date',True);actual=idx(tactical,'status_date',True);attendance=idx(lensa,'attendance_date');activities=idx(checkins,'activity_date');evidence=idx(proofs,'briefing_date');result=[]
 for ident,tech in techs.items():
  counts=Counter({key:0 for key in KEYS});current=start
  while current<=end:
   key=(ident,current);current+=timedelta(days=1);date_=key[1]
   if code(planned.get(key,{}).get('status'))!='M':continue
   source=actual.get(key,{});local=attendance.get(key,{});actual_code=code(source.get('attendance_code') or source.get('normalized_status'));local_code=code(local.get('keterangan'))
   if actual_code in {'L','I','S','C'} or local_code in {'L','I','S','C'}:continue
   synced=stamp(source.get('last_sync_at') or source.get('source_synced_at'),date_)
   confirmed_absence=(source.get('is_present') is False and actual_code=='A' and synced is not None and synced>=datetime.combine(date_,time(13,45),TZ) and now>=datetime.combine(date_,time(13,45),TZ))
   if confirmed_absence and local_code!='M' and str(local.get('keterangan') or '').upper() not in {'GAGAL LOGIN','BELUM ADA USER LENSA'}:
    counts['absent']+=1;continue  # A missing working day is one incident, not three.
   if local_code=='M':
    check_time=stamp(local.get('input_timestamp') or local.get('input_time'),date_)
    if local.get('is_late') is True or (check_time and check_time>datetime.combine(date_,time(7),TZ)) or 'TELAT' in str(local.get('status_absen') or '').upper():counts['late']+=1
   if date_.weekday()==6 or now<datetime.combine(date_,presence_time(date_),TZ):continue
   check=activities.get(key,{});proof=evidence.get(key,{});meta=proof.get('metadata') or {};meta=meta if isinstance(meta,dict) else {};explicit=str(meta.get('status') or '').upper();present=bool(check.get('checked_in_at')) or explicit=='PRESENT';absent=bool(check.get('absence_reason') or proof.get('absence_reason')) or explicit=='ABSENT'
   if present and absent:continue  # Conflicting attendance is unverified.
   if not present:
    if proof.get('submitted_at') and not absent:continue  # Evidence alone cannot establish presence/absence.
    counts['briefing']+=1;continue
   deadline=datetime.combine(date_,evidence_time(date_),TZ)
   if now<deadline:continue
   submitted=stamp(proof.get('submitted_at'),date_)
   if not submitted:counts['missing_evidence']+=1
   elif proof.get('validation_status')=='VALID' and submitted>=deadline:counts['late_evidence']+=1
  total=sum(counts.values())
  if total:result.append({'id':ident,'name':str(tech.get('full_name') or '').strip(),'username':str(tech.get('telegram_username') or '').lstrip('@'),'counts':dict(counts),'total':total})
 return sorted(result,key=lambda r:(-r['total'],r['name'].casefold(),r['id']))[:5]
def collect(now,allowed_ids):
 import attendance_control as ac
 store=ac.store;start=now.date().replace(day=1);end=now.date()
 if not store.is_read_enabled():raise RuntimeError('Read source unavailable')
 technicians=[t for t in store.fetch_active_technicians() if int(t['id']) in allowed_ids]
 tactical=ac.merge_tactical(store.fetch_tactical_status_between_dates(start,end),store.fetch_tactical_monthly_presence(start))
 return project(now,technicians,store.fetch_jadwal_kehadiran_for_month(start.year,start.month),tactical,store.fetch_attendance_between_dates(start,end),
  ac._rows('select * from {s}.activity_checkins where activity_date between %s and %s',(start,end)),
  ac._rows('select * from {s}.briefing_attendance where briefing_date between %s and %s',(start,end)))
def section(now,allowed_ids):
 heading=['','📋 5 TEKNISI PRIORITAS PEMBINAAN',f'Periode: {now.replace(day=1):%d/%m/%Y}–{now:%d/%m/%Y}']
 try:rows=collect(now,allowed_ids)
 except Exception:
  import logging;logging.getLogger(__name__).warning('Monthly discipline sources unavailable')
  return heading+['Ringkasan bulanan belum tersedia; data belum terverifikasi.']
 if not rows:return heading+['Belum ada kejadian terkonfirmasi untuk ditampilkan.']
 for rank,row in enumerate(rows,1):
  username=row['username'];label='@'+username if re.fullmatch(r'[A-Za-z0-9_]+',username) else ' '.join(row['name'].split())[:80]
  detail=' · '.join(f"{LABELS[key]} {row['counts'][key]}×" for key in KEYS if row['counts'][key])
  heading.append(f'{rank}. {label} — {detail}')
 return heading+['Urutan berdasarkan total kejadian; data belum terverifikasi tidak dihitung.']
