"""Monthly activity totals and source-bound HSA/Korlap absence reviews."""
from datetime import date,datetime
import hashlib,json
from psycopg import sql
import postgres_store as store
import attendance_control as attendance
from briefing_rules import presence_time,evidence_time
TZ=attendance.TZ
START=date(2026,10,20)
def local(value):return value.astimezone(TZ) if value.tzinfo else value.replace(tzinfo=TZ)
def reason_of(check,proof):
 meta=proof.get('metadata') or {};parts=[]
 for value in [check.get('absence_reason'),proof.get('absence_note'),meta.get('note') if isinstance(meta,dict) else '']:
  value=str(value or '').strip()
  if value and value not in parts:parts.append(value)
 return ' · '.join(parts)
def fingerprint(tech_id,day,check,proof):
 return hashlib.sha256(json.dumps([tech_id,str(day),str(check.get('checked_in_at') or ''),reason_of(check,proof)],ensure_ascii=False).encode()).hexdigest()
def summarize(tech_id,start,end,schedules,actual,checks,proofs,reviews,now):
 out=dict(required=0,present=0,briefing=0,dow=0,lmb=0,absent=0,urgent=0,pending=0,waiting=0,evidence_valid=0,evidence_late=0,evidence_missing=0,score_required=0,score_present=0,proof_due=0,proof_value=0.,days=[])
 for day,schedule in sorted(schedules.items()):
  if not start<=day<=end or day<START or day.weekday()==6 or attendance.code(schedule.get('status'))!='M':continue
  if attendance.code(actual.get(day,{}).get('attendance_code')) in {'I','S','C'}:continue
  check=checks.get(day,{}) or {};proof=proofs.get(day,{}) or {};review=reviews.get(day,{}) or {};checked=check.get('checked_in_at');note=reason_of(check,proof);closed=now>=datetime.combine(day,presence_time(day),TZ);proof_closed=now>=datetime.combine(day,evidence_time(day),TZ)
  current_hash=fingerprint(tech_id,day,check,proof);fresh=bool(review and review.get('source_hash')==current_hash);decision=review.get('decision') if fresh else 'PENDING';submitted=proof.get('submitted_at');valid=bool(checked and submitted and proof.get('validation_status')=='VALID');late=bool(valid and local(submitted)>=datetime.combine(day,evidence_time(day),TZ))
  out['required']+=1
  if checked:
   status='HADIR';out['present']+=1;out['dow' if day.weekday()==2 else 'lmb' if day.weekday()==5 else 'briefing']+=1
  elif not closed:status='MENUNGGU_BATAS';out['waiting']+=1
  elif note and decision=='APPROVED_URGENT':status='IZIN_WO_URGENT';out['urgent']+=1
  elif note and decision!='REJECTED':status='MENUNGGU_VERIFIKASI';out['pending']+=1
  else:status='TIDAK_HADIR';out['absent']+=1
  if valid:out['evidence_valid']+=1;out['evidence_late']+=int(late)
  elif checked and proof_closed:out['evidence_missing']+=1
  if closed and status not in {'IZIN_WO_URGENT','MENUNGGU_VERIFIKASI'}:
   out['score_required']+=1;out['score_present']+=int(bool(checked))
   if proof_closed:
    out['proof_due']+=1
    if valid:out['proof_value']+=.5 if late else 1
  out['days'].append(dict(date=str(day),activity=attendance.activity_name(day),status=status,note=note,checked_in_at=checked,submitted_at=submitted,evidence_valid=valid,evidence_late=late,source_hash=current_hash,revision=review.get('revision',0),decision=decision or 'PENDING',review_note=review.get('review_note',''),reviewed_by=review.get('actor',''),reviewed_at=review.get('updated_at'),wo_reference=review.get('wo_reference',''),stale=bool(review and not fresh),can_review=bool(note and not checked and closed)))
 return out

def migrate(conn,schema):
 s=sql.Identifier(schema)
 conn.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.activity_absence_reviews(technician_id bigint NOT NULL REFERENCES {}.technicians(id),activity_date date NOT NULL,decision text NOT NULL CHECK(decision IN ('APPROVED_URGENT','REJECTED','PENDING')),source_hash text NOT NULL,wo_reference text NOT NULL DEFAULT '',review_note text NOT NULL,actor text NOT NULL,role text NOT NULL CHECK(role IN ('HSA','KORLAP')),revision integer NOT NULL DEFAULT 1,updated_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(technician_id,activity_date))''').format(s,s))
 conn.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.activity_absence_review_audit(id bigserial PRIMARY KEY,technician_id bigint NOT NULL,activity_date date NOT NULL,actor text NOT NULL,role text NOT NULL,before_data jsonb,after_data jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now())''').format(s))
def save_review(payload,actor,role):
 if role not in {'HSA','KORLAP'}:raise PermissionError('Verifikasi hanya untuk HSA/Korlap.')
 if not store.is_write_enabled():raise ValueError('Penyimpanan belum aktif.')
 if not isinstance(payload,dict):raise ValueError('Data verifikasi tidak valid.')
 tech=int(payload.get('technician_id',0));day=date.fromisoformat(str(payload.get('date','')));revision=int(payload.get('revision',0));decision=payload.get('decision');note=str(payload.get('review_note','')).strip();wo=str(payload.get('wo_reference','')).strip().upper()
 if decision not in {'APPROVED_URGENT','REJECTED','PENDING'} or not 3<=len(note)<=2000 or len(wo)>180 or revision<0:raise ValueError('Lengkapi keputusan dan catatan verifikasi (3–2000 karakter).')
 if day<START or day>datetime.now(TZ).date() or day.weekday()==6:raise ValueError('Tanggal kegiatan tidak valid.')
 if decision=='APPROVED_URGENT' and not wo:raise ValueError('Nomor WO wajib untuk izin operasional urgent.')
 s=sql.Identifier(store._schema_name())
 with store.get_connection() as c:
  c.execute('SELECT pg_advisory_xact_lock(%s,%s)',(9174,tech))
  t=c.execute(sql.SQL("SELECT nik FROM {}.technicians WHERE id=%s AND active AND archived_at IS NULL AND upper(trim(job_id_real))='TEKNISI_PROVISIONING' FOR SHARE").format(s),(tech,)).fetchone()
  if not t:raise ValueError('Teknisi provisioning aktif tidak ditemukan.')
  schedule=c.execute(sql.SQL('SELECT status FROM {}.jadwal_kehadiran_entries WHERE nik=%s AND schedule_date=%s').format(s),(t[0],day)).fetchone()
  if not schedule or attendance.code(schedule[0])!='M':raise ValueError('Teknisi tidak dijadwalkan masuk pada tanggal tersebut.')
  # Lock the technician's source report while binding a decision to its contents.
  check=c.execute(sql.SQL('SELECT checked_in_at,absence_reason FROM {}.activity_checkins WHERE technician_id=%s AND activity_date=%s FOR UPDATE').format(s),(tech,day)).fetchone()
  proof=c.execute(sql.SQL('SELECT absence_note,metadata FROM {}.briefing_attendance WHERE technician_id=%s AND briefing_date=%s FOR UPDATE').format(s),(tech,day)).fetchone()
  check=dict(zip(('checked_in_at','absence_reason'),check or (None,None)));proof=dict(zip(('absence_note','metadata'),proof or (None,None)));current=fingerprint(tech,day,check,proof)
  if check.get('checked_in_at') or not reason_of(check,proof):raise ValueError('Tidak ada alasan ketidakhadiran yang perlu diverifikasi.')
  if datetime.now(TZ)<datetime.combine(day,presence_time(day),TZ):raise ValueError('Kegiatan hari ini belum ditutup.')
  if payload.get('source_hash')!=current:raise ValueError('Keterangan teknisi berubah. Muat ulang sebelum memutuskan.')
  if decision=='APPROVED_URGENT':
   exists=c.execute(sql.SQL('SELECT 1 FROM {}.reporting_canonical_orders WHERE upper(work_order_no)=%s OR upper(canonical_order_id)=%s LIMIT 1').format(s),(wo,wo)).fetchone()
   if not exists:exists=c.execute(sql.SQL('SELECT 1 FROM {}.bima_hybrid_orders WHERE upper(wonum)=%s LIMIT 1').format(s),(wo,)).fetchone()
   if not exists:raise ValueError('Nomor WO tidak ditemukan. Gunakan WONUM atau canonical order yang valid.')
  cur=c.execute(sql.SQL('SELECT decision,source_hash,wo_reference,review_note,actor,role,revision FROM {}.activity_absence_reviews WHERE technician_id=%s AND activity_date=%s FOR UPDATE').format(s),(tech,day));row=cur.fetchone();before=dict(zip(('decision','source_hash','wo_reference','review_note','actor','role','revision'),row)) if row else None
  if (before or {}).get('revision',0)!=revision:raise ValueError('Keputusan telah berubah. Muat ulang terlebih dahulu.')
  new=dict(decision=decision,source_hash=current,wo_reference=wo,review_note=note,actor=str(actor),role=role,revision=revision+1)
  c.execute(sql.SQL('''INSERT INTO {}.activity_absence_reviews(technician_id,activity_date,decision,source_hash,wo_reference,review_note,actor,role,revision) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(technician_id,activity_date) DO UPDATE SET decision=excluded.decision,source_hash=excluded.source_hash,wo_reference=excluded.wo_reference,review_note=excluded.review_note,actor=excluded.actor,role=excluded.role,revision=excluded.revision,updated_at=now()''').format(s),(tech,day,*new.values()))
  c.execute(sql.SQL('INSERT INTO {}.activity_absence_review_audit(technician_id,activity_date,actor,role,before_data,after_data) VALUES(%s,%s,%s,%s,%s::jsonb,%s::jsonb)').format(s),(tech,day,str(actor),role,json.dumps(before,default=str) if before else None,json.dumps(new,default=str)))
 return new
