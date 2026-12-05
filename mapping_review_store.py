"""Transactional PostgreSQL adapter. No automatic DDL, deployment or data backfill."""
from contextlib import contextmanager
import json,hashlib
from psycopg import sql
import mapping_review as rules


class Repository:
    def __init__(self,store):self.store=store

    @contextmanager
    def transaction(self):
        if not self.store.is_write_enabled():raise RuntimeError('Penulisan master belum diaktifkan.')
        with self.store.get_connection() as conn,conn.cursor() as cur:yield cur

    def execute(self,cur,query,args=()):
        cur.execute(sql.SQL(query).format(s=sql.Identifier(self.store._schema_name())),args)
        return [dict(zip([d.name for d in cur.description],row)) for row in cur.fetchall()] if cur.description else []

    def tech(self,cur,ident):
        rows=self.execute(cur,'SELECT id,full_name,service_area,sto,job_id_real,active,archived_at,updated_at FROM {s}.technicians WHERE id=%s FOR UPDATE',(ident,))
        if not rows:raise ValueError('Teknisi tidak ditemukan.')
        return rows[0]

    def event(self,cur,case,actor,kind,data):
        self.execute(cur,'INSERT INTO {s}.mapping_review_events(case_id,actor,actor_role,event_type,detail) VALUES (%s,%s,%s,%s,%s::jsonb)',(case,actor.uid,actor.role,kind,json.dumps(data,default=str)))

    def create(self,actor,ident,data):
        # Lock the technician before queue rows on every write to avoid lock inversions.
        with self.transaction() as cur:
            tech=self.tech(cur,ident);rules.authorize(actor,tech)
            request_id=rules.token(data.get('request_id'))
            fingerprint=hashlib.sha256(json.dumps({k:data.get(k) for k in ['field','value','reason','evidence','revision']},sort_keys=True).encode()).hexdigest()
            old=self.execute(cur,'SELECT id,request_fingerprint FROM {s}.mapping_review_cases WHERE created_by=%s AND request_id=%s',(actor.uid,request_id))
            if old:
                if old[0]['request_fingerprint']!=fingerprint:raise rules.Conflict('ID pengiriman telah dipakai untuk usulan lain.')
                case=self.execute(cur,'SELECT technician_id FROM {s}.mapping_review_cases WHERE id=%s',(old[0]['id'],))[0]
                if case['technician_id']!=ident:raise rules.Conflict('ID pengiriman telah dipakai untuk teknisi lain.')
                return dict(id=old[0]['id'],replayed=True)
            clean=rules.proposal(data,actor,tech)
            opened=self.execute(cur,"SELECT id FROM {s}.mapping_review_cases WHERE technician_id=%s AND field_name=%s AND status='OPEN'",(ident,clean['field']))
            if opened:raise rules.Conflict('Sudah ada usulan terbuka untuk kolom ini.')
            case=self.execute(cur,"""INSERT INTO {s}.mapping_review_cases
                (technician_id,field_name,old_value,proposed_value,master_revision,reason,evidence,created_by,pic,request_id,request_fingerprint)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (ident,clean['field'],str(tech.get(clean['field']) or ''),clean['value'],rules.revision(tech),clean['reason'],clean['evidence'],actor.uid,actor.uid,request_id,fingerprint))[0]
            self.event(cur,case['id'],actor,'PROPOSED',dict(field=clean['field'],old=tech.get(clean['field']),new=clean['value'],reason=clean['reason'],evidence=clean['evidence']))
            return dict(id=case['id'],replayed=False)

    def decide(self,actor,ident,data):
        action=data.get('decision');reason=str(data.get('reason') or '').strip();request_id=rules.token(data.get('request_id'))
        if action not in {'approve','reject'} or not 5<=len(reason)<=1000:raise ValueError('Keputusan dan keterangan wajib diisi.')
        with self.transaction() as cur:
            # Unlocked ID lookup only; technician and case are re-read under locks below.
            rows=self.execute(cur,'SELECT technician_id FROM {s}.mapping_review_cases WHERE id=%s',(ident,))
            if not rows:raise ValueError('Usulan tidak ditemukan.')
            tech=self.tech(cur,rows[0]['technician_id'])
            case=self.execute(cur,'SELECT * FROM {s}.mapping_review_cases WHERE id=%s FOR UPDATE',(ident,))[0]
            rules.authorize(actor,tech,case['field_name'],case['proposed_value'])
            status='APPLIED' if action=='approve' else 'REJECTED'
            if case['status']!='OPEN':
                if case['status']==status and case['decided_by']==actor.uid and str(case.get('decision_request_id'))==request_id and case.get('decision_reason')==reason:
                    return dict(id=ident,status=status,replayed=True)
                raise rules.Conflict('Usulan sudah diputuskan. Muat ulang antrean.')
            if data.get('revision')!=case['master_revision']:raise rules.Conflict('Versi usulan tidak cocok.')
            if action=='approve':
                if rules.revision(tech)!=case['master_revision']:raise rules.Conflict('Master berubah sejak usulan dibuat. Tolak usulan lama dan buat ulang setelah pemeriksaan.')
                rules.proposal(dict(field=case['field_name'],value=case['proposed_value'],reason=case['reason'],evidence=case['evidence'],revision=case['master_revision'],request_id=case['request_id']),actor,tech)
                # Column is chosen from a closed whitelist, never from interpolated user text.
                query='UPDATE {s}.technicians SET sto=%s,updated_at=now() WHERE id=%s' if case['field_name']=='sto' else 'UPDATE {s}.technicians SET job_id_real=%s,updated_at=now() WHERE id=%s'
                self.execute(cur,query,(case['proposed_value'],tech['id']))
            self.execute(cur,"UPDATE {s}.mapping_review_cases SET status=%s,decided_by=%s,decision_reason=%s,decision_request_id=%s,decided_at=now() WHERE id=%s",(status,actor.uid,reason,request_id,ident))
            self.event(cur,ident,actor,status,dict(field=case['field_name'],old=case['old_value'],new=case['proposed_value'],reason=reason,master_revision=case['master_revision']))
            return dict(id=ident,status=status,replayed=False)

    def search(self,actor,query):
        if actor.role not in {'HSA','KORLAP'}:raise PermissionError('Role tidak diizinkan.')
        text=str(query or '').strip()
        if not 2<=len(text)<=100:return []
        with self.store.get_connection() as conn,conn.cursor() as cur:
            rows=self.execute(cur,"""SELECT t.id,t.full_name,t.service_area,t.sto,t.job_id_real,t.active,t.archived_at,t.updated_at
                FROM {s}.technicians t WHERE t.active IS TRUE AND t.archived_at IS NULL
                  AND upper(coalesce(t.job_id_real,'')) NOT IN ('HSA','KORLAP','ADMIN','OWNER','OWNER_UTAMA')
                  AND t.full_name ILIKE %s
                  AND (%s='HSA' OR (regexp_replace(upper(t.service_area),'[^A-Z]','','g')=any(%s)
                    AND nullif(trim(t.sto),'') IS NOT NULL
                    AND regexp_split_to_array(upper(trim(t.sto)),'[,;/|[:space:]]+') <@ %s::text[]))
                ORDER BY t.full_name,t.id LIMIT 25""",('%'+text+'%',actor.role,[actor.service_area.replace(' ',''),actor.service_area.replace('SA ','').replace(' ','')],list(actor.allowed_stos)))
            result=[]
            for row in rows:
                try:rules.authorize(actor,row)
                except PermissionError:continue
                result.append({k:row.get(k) for k in ['id','full_name','service_area','sto','job_id_real']})
            return result

    def listing(self,actor,page=1):
        # Reads need no write-enabled flag; all response fields are whitelisted.
        with self.store.get_connection() as conn,conn.cursor() as cur:
            rows=self.execute(cur,"""SELECT c.id,c.technician_id,t.full_name,t.service_area,t.sto,c.field_name,c.old_value,c.proposed_value,
                c.master_revision,c.reason,c.evidence,c.pic,c.status,c.created_at,c.decided_at,c.decided_by,c.decision_reason
                FROM {s}.mapping_review_cases c JOIN {s}.technicians t ON t.id=c.technician_id
                WHERE t.active IS TRUE AND t.archived_at IS NULL AND
                  (%s='HSA' OR (regexp_replace(upper(t.service_area),'[^A-Z]','','g')=any(%s)
                    AND nullif(trim(t.sto),'') IS NOT NULL
                    AND regexp_split_to_array(upper(trim(t.sto)),'[,;/|[:space:]]+') <@ %s::text[]))
                ORDER BY c.id DESC LIMIT 26 OFFSET %s""",(actor.role,[actor.service_area.replace(' ',''),actor.service_area.replace('SA ','').replace(' ','')],list(actor.allowed_stos),(page-1)*25))
            visible=[]
            for row in rows:
                try:rules.authorize(actor,dict(row,active=True,archived_at=None),row['field_name'],row['proposed_value'])
                except PermissionError:continue
                visible.append(row)
            return dict(rows=visible[:25],has_next=len(rows)>25,page=page)
