"""Durable metadata queue. No network calls, no legacy job queue dependencies."""
import json
from uuid import uuid4


class WorkQueue:
    def __init__(self, repository):self.repository=repository

    def enqueue(self,kind,request_id,scope,actor,payload):
        with self.repository.transaction() as cur:
            # Bound backlog globally; reject before retaining another 64 MiB source.
            cur.execute("select pg_advisory_xact_lock(hashtext('ont:enqueue'))")
            cur.execute('select id,actor_id,scope,payload from bot_sa.ont_job_queue where kind=%s and request_id=%s',(kind,request_id))
            old=cur.fetchone()
            if old:
                if old[1]!=actor:raise ValueError('SOURCE_ALREADY_QUEUED_OTHER_ACTOR')
                # Uploads use a fresh private token for each transfer; hash is their identity.
                equal_payload=(old[3].get('sha256')==payload.get('sha256')) if kind=='tsel.local' else old[3]==payload
                if old[2]!=scope or not equal_payload:raise ValueError('JOB_REQUEST_ID_CONFLICT')
                return {'job_id':old[0],'state':'DUPLICATE','duplicate':True}
            cur.execute("select count(*) from bot_sa.ont_job_queue where state in ('PENDING','RUNNING','BLOCKED')")
            if cur.fetchone()[0]>=10:raise ValueError('ONT_BACKLOG_LIMIT')
            cur.execute("""insert into bot_sa.ont_job_queue(kind,request_id,scope,actor_id,payload)
                values(%s,%s,%s,%s,%s::jsonb) returning id""",(kind,request_id,scope,actor,json.dumps(payload)))
            job=cur.fetchone()[0]
            cur.execute("insert into bot_sa.ont_audit_events(actor_id,action,metadata) values(%s,'QUEUE_ENQUEUED',%s::jsonb)",
                        (actor,json.dumps({'queue_id':job,'kind':kind})))
            return {'job_id':job,'state':'PENDING','duplicate':False}

    def claim_nonce(self,nonce,stamp,kind):
        with self.repository.transaction() as cur:
            cur.execute('insert into bot_sa.ont_service_nonces(nonce,stamp,kind) values(%s,%s,%s) on conflict do nothing returning nonce',(nonce,stamp,kind))
            return cur.fetchone() is not None

    def claim(self):
        lease=uuid4().hex
        with self.repository.transaction() as cur:
            cur.execute("""update bot_sa.ont_job_queue set state='RUNNING',claimed_at=now(),lease_id=%s
                where id=(select id from bot_sa.ont_job_queue where state='PENDING' order by id
                for update skip locked limit 1) returning id,kind,scope,actor_id,payload""",(lease,))
            row=cur.fetchone()
            return dict(zip(['id','kind','scope','actor_id','payload'],row),lease=lease) if row else None

    def finish(self,job,state,result):
        if state not in {'COMMITTED','FAILED','BLOCKED','UNCERTAIN'}:raise ValueError('INVALID_JOB_FINISH')
        with self.repository.transaction() as cur:
            cur.execute("""update bot_sa.ont_job_queue set state=%s,result=%s::jsonb,finished_at=now()
                where id=%s and state='RUNNING' and lease_id=%s returning id""",(state,json.dumps(result),job['id'],job['lease']))
            if cur.fetchone() is None:raise ValueError('STALE_JOB_LEASE')
            cur.execute("insert into bot_sa.ont_audit_events(actor_id,action,metadata) values(%s,'QUEUE_FINISHED',%s::jsonb)",
                        (job['actor_id'],json.dumps({'queue_id':job['id'],'state':state})))

    def receipt(self,job_id,actor):
        with self.repository.transaction() as cur:
            cur.execute('select id,state,result from bot_sa.ont_job_queue where id=%s and actor_id=%s',(job_id,actor))
            row=cur.fetchone()
            return dict(zip(['job_id','state','result'],row)) if row else None

    def hold_stale(self):
        # Never silently replay a crash: commit or external outcome may already exist.
        with self.repository.transaction() as cur:
            cur.execute("""update bot_sa.ont_job_queue set state='UNCERTAIN',finished_at=now(),
                result='{"code":"WORKER_LEASE_EXPIRED_RECONCILE"}'::jsonb
                where state='RUNNING' and claimed_at<now()-interval '20 minutes' returning id,actor_id""")
            rows=cur.fetchall()
            for queue_id,actor in rows:
                cur.execute("insert into bot_sa.ont_audit_events(actor_id,action,metadata) values(%s,'QUEUE_LEASE_UNCERTAIN',%s::jsonb)",
                            (actor,json.dumps({'queue_id':queue_id})))
            return len(rows)
