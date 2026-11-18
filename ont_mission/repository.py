"""Uses the existing Aren connection factory; never opens a second database."""
import json
from contextlib import contextmanager


class Repository:
    def __init__(self, connect):
        self.connect = connect

    @contextmanager
    def transaction(self):
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute("set local statement_timeout='15s'")
            yield cur

    def master(self):
        with self.transaction() as cur:
            cur.execute("select no_internet,sto from bot_sa.ont_wo_current")
            return {key: {'sto': sto} for key, sto in cur.fetchall()}

    def audit_upload(self,actor,action,code,file_sha256=None):
        with self.transaction() as cur:
            metadata={'code':code}
            if file_sha256:metadata['file_sha256']=file_sha256
            cur.execute('insert into bot_sa.ont_audit_events(actor_id,action,metadata) values(%s,%s,%s::jsonb)',
                        (actor,action,json.dumps(metadata)))

    def reserve_upload_attempt(self,actor,limit):
        with self.transaction() as cur:
            cur.execute('select pg_advisory_xact_lock(hashtext(%s))',('ont:upload:'+str(actor),))
            cur.execute("select count(*) from bot_sa.ont_audit_events where actor_id=%s and action='UPLOAD_ATTEMPT' and created_at>now()-interval '10 minutes'",(actor,))
            if cur.fetchone()[0]>=limit:return False
            cur.execute("insert into bot_sa.ont_audit_events(actor_id,action) values(%s,'UPLOAD_ATTEMPT')",(actor,))
            return True

    def commit_tactical(self, file_sha256, rows, actor_id):
        """Only an approved Tactical adapter may supply these validated records."""
        from .tsel import number,timestamp,SA_BY_STO,InvalidWorkbook
        from datetime import datetime
        from .tsel import TZ
        normalized={}
        for row in rows:
            key=number(row['no_internet']);stamp=timestamp(row['source_updated_at']);sto=row['sto'].upper()
            if row['status'] not in {'open','assign','kendala','complete','close'} or sto not in SA_BY_STO:
                raise InvalidWorkbook('INVALID_TACTICAL_STATE')
            if stamp>datetime.now(TZ):raise InvalidWorkbook('FUTURE_SOURCE_TIMESTAMP')
            value=(sto,row['status'],stamp)
            if key in normalized and normalized[key]!=value:raise InvalidWorkbook('CONFLICTING_TACTICAL_ROW')
            normalized[key]=value
        if not normalized:raise InvalidWorkbook('EMPTY_TACTICAL_SNAPSHOT')
        with self.transaction() as cur:
            cur.execute("select pg_advisory_xact_lock(hashtext(%s))", ('ont:tactical:commit',))
            cur.execute("insert into bot_sa.ont_import_jobs(source,file_sha256,actor_id) values('TACTICAL',%s,%s) on conflict(source,file_sha256) do nothing returning id",(file_sha256,actor_id))
            item=cur.fetchone()
            if not item:return {'duplicate':True}
            job=item[0];changed=0
            for key,(sto,status,stamp) in normalized.items():
                cur.execute("select status,source_updated_at,sto from bot_sa.ont_wo_current where no_internet=%s for update",(key,))
                old=cur.fetchone()
                if old and old[1]==stamp and (old[0],old[2])!=(status,sto):raise ValueError('TACTICAL_SAME_TIME_CONFLICT')
                cur.execute("insert into bot_sa.ont_wo_snapshots(job_id,no_internet,source_updated_at,status,sto) values(%s,%s,%s,%s,%s)", (job,key,stamp,status,sto))
                cur.execute("""insert into bot_sa.ont_wo_current(no_internet,sto,status,source,source_updated_at,job_id)
                    values(%s,%s,%s,'TACTICAL',%s,%s) on conflict(no_internet) do update
                    set sto=excluded.sto,status=excluded.status,source_updated_at=excluded.source_updated_at,
                        job_id=excluded.job_id,version=ont_wo_current.version+1
                    where excluded.source_updated_at>ont_wo_current.source_updated_at returning no_internet""", (key,sto,status,stamp,job))
                changed+=bool(cur.fetchone())
            cur.execute("update bot_sa.ont_import_jobs set state='COMMITTED',committed_at=now(),stats=%s::jsonb where id=%s",(json.dumps({'changed_rows':changed,'ignored_older_or_equal_rows':len(normalized)-changed}),job))
            cur.execute("insert into bot_sa.ont_audit_events(actor_id,action,job_id) values(%s,'TACTICAL_COMMIT',%s)",(actor_id,job))
            return {'job_id':job,'changed_rows':changed,'state':'COMMITTED'}

    def commit_tsel(self, parsed, actor_id):
        # Only call events are written. Tactical status and manual TL fields are untouched.
        with self.transaction() as cur:
            cur.execute("select pg_advisory_xact_lock(hashtext(%s))", ('ont:tsel:commit',))
            cur.execute("""insert into bot_sa.ont_import_jobs(source,file_sha256,actor_id)
                values('TSEL',%s,%s) on conflict(source,file_sha256) do nothing returning id""",
                        (parsed.file_sha256, actor_id))
            inserted = cur.fetchone()
            if not inserted:
                cur.execute("select id,state from bot_sa.ont_import_jobs where source='TSEL' and file_sha256=%s", (parsed.file_sha256,))
                job, state = cur.fetchone()
                return {'job_id': job, 'duplicate': True, 'state': state}
            job = inserted[0]
            stats=dict(parsed.stats)
            for event in parsed.events:
                cur.execute("""select e.event_key,e.source_updated_at from bot_sa.ont_tsel_call_events e
                    join bot_sa.ont_import_jobs j on j.id=e.job_id and j.state='COMMITTED'
                    where e.no_internet=%s
                    order by (e.source_updated_at=%s::timestamptz) desc,e.source_updated_at desc,e.id desc limit 1""",
                            (event['no_internet'],event['source_updated_at']))
                previous=cur.fetchone()
                if previous:
                    from .tsel import timestamp
                    old_time=timestamp(previous[1]);new_time=timestamp(event['source_updated_at'])
                    if old_time==new_time and previous[0]!=event['event_key']:
                        raise ValueError('TSEL_SAME_TIME_CONFLICT')
                    if old_time>new_time:stats['ignored_older_rows']=stats.get('ignored_older_rows',0)+1
                # Concurrent disappearance of master keys aborts the whole transaction via FK.
                cur.execute("""insert into bot_sa.ont_tsel_call_events
                    (job_id,event_key,no_internet,source_updated_at,result,anomaly,payload)
                    values(%s,%s,%s,%s,%s,%s,%s::jsonb) on conflict(job_id,event_key) do nothing""",
                            (job,event['event_key'],event['no_internet'],event['source_updated_at'],
                             event['result'],event['anomaly'],json.dumps(event['payload'])))
            cur.execute("update bot_sa.ont_import_jobs set state='COMMITTED',committed_at=now(),stats=%s::jsonb where id=%s",
                        (json.dumps(stats),job))
            cur.execute("insert into bot_sa.ont_audit_events(actor_id,action,job_id) values(%s,'TSEL_COMMIT',%s)", (actor_id,job))
            return {'job_id': job, 'duplicate': False, 'state': 'COMMITTED'}

    def rollback_tsel(self, job, actor_id):
        # Soft rollback: immutable events remain auditable; read model excludes this job.
        with self.transaction() as cur:
            cur.execute("select pg_advisory_xact_lock(hashtext(%s))", ('ont:tsel:commit',))
            cur.execute("update bot_sa.ont_import_jobs set state='ROLLED_BACK' where id=%s and source='TSEL' and state='COMMITTED' returning id", (job,))
            if not cur.fetchone(): raise ValueError('JOB_NOT_COMMITTED_TSEL')
            cur.execute("insert into bot_sa.ont_audit_events(actor_id,action,job_id) values(%s,'TSEL_ROLLBACK',%s)", (actor_id,job))

    def snapshot(self):
        with self.transaction() as cur:
            cur.execute("""select w.no_internet,w.sto,w.status,w.source_updated_at,
                       c.result,c.anomaly,d.scheduled_at,d.confirmed,d.technician
                from bot_sa.ont_wo_current w
                left join lateral (select e.result,e.anomaly from bot_sa.ont_tsel_call_events e
                  join bot_sa.ont_import_jobs j on j.id=e.job_id and j.state='COMMITTED'
                  where e.no_internet=w.no_internet order by e.source_updated_at desc,e.id desc limit 1) c on true
                left join bot_sa.ont_dispatch d on d.no_internet=w.no_internet""")
            names=[d.name for d in cur.description]
            return [dict(zip(names,row)) for row in cur.fetchall()]
