"""Auditable completed manual work; never writes PS or canonical order tables."""
from datetime import date,datetime
from uuid import UUID
from zoneinfo import ZoneInfo
import re
from psycopg import sql
from psycopg.errors import UniqueViolation
import postgres_store as store
TZ=ZoneInfo('Asia/Jakarta')

def validate(payload):
    if not isinstance(payload,dict):raise ValueError('Data pekerjaan tidak valid.')
    try:
        tech=int(payload.get('technician_id',0));day=date.fromisoformat(str(payload.get('work_date','')))
        request_id=str(UUID(str(payload.get('request_id',''))))
    except (ValueError,TypeError):raise ValueError('Teknisi, tanggal dan identitas pengiriman wajib valid.')
    if tech<=0 or day>datetime.now(TZ).date():raise ValueError('Pekerjaan harus sudah selesai; tanggal tidak boleh di masa depan.')
    values={}
    for key,minimum,maximum in [('kind',3,80),('reference',3,128),('description',3,2000)]:
        value=str(payload.get(key,'')).strip()
        if not minimum<=len(value)<=maximum:raise ValueError('Lengkapi jenis, referensi dan keterangan pekerjaan sesuai batas panjang.')
        values[key]=value
    values.update(technician_id=tech,work_date=day,request_id=request_id,
                  reference_key=re.sub(r'\s+',' ',values['reference']).upper())
    return values

def save(payload,actor,role):
    if role not in {'HSA','KORLAP'}:raise PermissionError('Hanya HSA/Korlap yang dapat mengesahkan pekerjaan manual.')
    if not store.is_write_enabled():raise RuntimeError('Penyimpanan database belum diaktifkan.')
    data=validate(payload);schema=sql.Identifier(store._schema_name())
    with store.get_connection() as conn:
        prior=conn.execute(sql.SQL('SELECT id FROM {}.manual_productivity_jobs WHERE request_id=%s').format(schema),(data['request_id'],)).fetchone()
        if prior:return {'id':prior[0],'repeated':True}
        tech=conn.execute(sql.SQL('SELECT id,nik,full_name,service_area,sto FROM {}.technicians WHERE id=%s AND active AND archived_at IS NULL FOR SHARE').format(schema),(data['technician_id'],)).fetchone()
        if not tech:raise ValueError('Teknisi aktif tidak ditemukan.')
        tech=list(tech)
        compact=str(tech[3] or '').upper().replace(' ','').replace('_','')
        tech[3]={'PALANGKARAYA':'SA PALANGKARAYA','SAPALANGKARAYA':'SA PALANGKARAYA','MUARATEWEH':'SA MUARA TEWEH','SAMUARATEWEH':'SA MUARA TEWEH'}.get(compact,tech[3])
        try:
            row=conn.execute(sql.SQL('''INSERT INTO {}.manual_productivity_jobs
                (technician_id,technician_nik,technician_name,service_area,sto,work_date,kind,reference,reference_key,description,approved_by,approved_role,request_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''').format(schema),
                (*tech,data['work_date'],data['kind'],data['reference'],data['reference_key'],data['description'],str(actor),role,data['request_id'])).fetchone()
        except UniqueViolation:
            raise ValueError('Pekerjaan/referensi tersebut sudah dicatat untuk teknisi ini. Muat ulang daftar sebelum mengirim lagi.')
    return {'id':row[0],'repeated':False}

def void(job_id,reason,actor,role):
    if role not in {'HSA','KORLAP'}:raise PermissionError('Hanya HSA/Korlap yang dapat membatalkan.')
    if not store.is_write_enabled():raise RuntimeError('Penyimpanan database belum diaktifkan.')
    reason=str(reason or '').strip()
    if not 3<=len(reason)<=2000:raise ValueError('Alasan pembatalan wajib diisi, 3–2000 karakter.')
    with store.get_connection() as conn:
        row=conn.execute(sql.SQL('''UPDATE {}.manual_productivity_jobs SET voided_at=now(),voided_by=%s,void_reason=%s
             WHERE id=%s AND voided_at IS NULL RETURNING id''').format(sql.Identifier(store._schema_name())),(str(actor),reason,int(job_id))).fetchone()
    if not row:raise ValueError('Pekerjaan sudah dibatalkan atau tidak ditemukan.')
    return {'id':row[0]}

def load(start,end,nik=None,limit=None):
    if end<start:raise ValueError('Rentang tanggal tidak valid.')
    schema=sql.Identifier(store._schema_name())
    query=sql.SQL('''SELECT j.*, EXISTS(SELECT 1 FROM {s}.reporting_canonical_orders co
        WHERE co.final_status='COMPWORK' AND co.technician_nik=j.technician_nik
        AND (upper(co.canonical_order_id)=j.reference_key OR upper(co.work_order_no)=j.reference_key)) AS already_ps
        FROM {s}.manual_productivity_jobs j WHERE work_date BETWEEN %s AND %s''').format(s=schema)
    params=[start,end]
    if nik:query+=sql.SQL(' AND technician_nik=%s');params.append(nik)
    query+=sql.SQL(' ORDER BY work_date DESC,id DESC')
    if limit is not None:query+=sql.SQL(' LIMIT %s');params.append(limit)
    with store.get_connection() as conn:
        cur=conn.execute(query,params);rows=[dict(zip([d.name for d in cur.description],r)) for r in cur.fetchall()]
    return rows

def merge(rows,manual_rows):
    result={str(row['technician_nik']):dict(row,manual_count=0) for row in rows}
    for job in manual_rows:
        if job.get('voided_at') or job.get('already_ps'):continue
        nik=str(job['technician_nik'])
        row=result.setdefault(nik,dict(technician_nik=nik,technician_name=job['technician_name'],
            service_area=job['service_area'],sto=job['sto'],ps_count=0,ao_count=0,mo_count=0,pda_count=0,sc_count=0,active_days=0,manual_count=0))
        row['manual_count']+=1
    for row in result.values():row['total_productivity']=int(row.get('ps_count') or 0)+row['manual_count']
    return sorted(result.values(),key=lambda r:(-r['total_productivity'],-int(r.get('ps_count') or 0),str(r['technician_nik'])))

def migrate(conn,schema):
    conn.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {s}.manual_productivity_jobs (
        id bigserial PRIMARY KEY,technician_id bigint NOT NULL REFERENCES {s}.technicians(id),
        technician_nik text NOT NULL,technician_name text NOT NULL,service_area text,sto text,
        work_date date NOT NULL,kind text NOT NULL,reference text NOT NULL,reference_key text NOT NULL,
        description text NOT NULL,approved_by text NOT NULL,approved_role text NOT NULL CHECK(approved_role IN ('HSA','KORLAP')),
        request_id uuid NOT NULL UNIQUE,created_at timestamptz NOT NULL DEFAULT now(),
        voided_at timestamptz,voided_by text,void_reason text)''').format(s=sql.Identifier(schema)))
    conn.execute(sql.SQL('CREATE UNIQUE INDEX IF NOT EXISTS manual_productivity_reference_unique ON {}.manual_productivity_jobs(technician_id,reference_key) WHERE voided_at IS NULL').format(sql.Identifier(schema)))
    conn.execute(sql.SQL('CREATE INDEX IF NOT EXISTS manual_productivity_date_idx ON {}.manual_productivity_jobs(work_date,technician_nik)').format(sql.Identifier(schema)))
