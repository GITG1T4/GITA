"""Materialized BIMA read model. No auto-DDL; legacy raw imports remain immutable."""
from contextlib import contextmanager
from collections import Counter
from datetime import datetime,timedelta
import json,time
from psycopg import sql
import bima_hybrid as model
LOCK_ID=63428107


def _rows(cur):return [dict(zip([d.name for d in cur.description],r)) for r in cur.fetchall()]
def installed(cur,schema):
    cur.execute('SELECT to_regclass(%s),to_regclass(%s)',(schema+'.bima_hybrid_state',schema+'.bima_hybrid_orders'))
    return all(cur.fetchone())

def health(store):
    if not model.enabled():return {'enabled':False,'status':'DISABLED'}
    try:
        with store.get_connection() as conn,conn.cursor() as cur:
            if not installed(cur,store._schema_name()):return {'enabled':True,'status':'NOT_READY'}
            cur.execute(sql.SQL('SELECT * FROM {}.bima_hybrid_state WHERE singleton').format(sql.Identifier(store._schema_name())))
            rows=_rows(cur)
        if not rows or not rows[0]['ready']:return {'enabled':True,'status':'NOT_READY'}
        state=rows[0]
        state['primary_source']='INJECT' if model.inject_primary() else 'DOWNLOAD'
        state.update(enabled=True,status='PROCESSING' if (state['generation']!=state['projected_generation'] or state.get('projection_pending')) else 'DEGRADED' if state['last_error'] else 'READY')
        import hashlib
        state['version']=hashlib.sha256((str(state['generation'])+str(state.get('projected_revision') or '')).encode()).hexdigest()[:24]
        return state
    except Exception:return {'enabled':True,'status':'UNAVAILABLE'}

def effective_relation(store,cur):
    if not model.enabled() or not installed(cur,store._schema_name()):return sql.SQL('{}.integration_data_rows').format(sql.Identifier(store._schema_name()))
    cur.execute(sql.SQL('SELECT ready FROM {}.bima_hybrid_state WHERE singleton').format(sql.Identifier(store._schema_name())))
    state=cur.fetchone()
    if not state or not state[0]:return sql.SQL('{}.integration_data_rows').format(sql.Identifier(store._schema_name()))
    return sql.SQL("""(SELECT h.raw_object,CASE WHEN {inject_primary} AND (s.last_error IS NULL OR s.last_error='INJECT_ROWS_QUARANTINED') THEN coalesce(s.inject_at,s.download_at) ELSE s.download_at END AS imported_at,
        row_number() OVER(ORDER BY h.wonum) AS row_number,'WFM'::text AS integration
        FROM {s}.bima_hybrid_orders h CROSS JOIN {s}.bima_hybrid_state s WHERE s.singleton) AS hybrid_wfm""").format(s=sql.Identifier(store._schema_name()),inject_primary=sql.Literal(model.inject_primary()))

def effective_rows(store,names,limit=None):
    if not model.enabled() or not (set(names)&model.ALIASES):return None
    with store.get_connection() as conn,conn.cursor() as cur:
        if not installed(cur,store._schema_name()):return None
        cur.execute(sql.SQL("""SELECT h.wonum,h.raw_object,h.row_hash,s.download_run_id AS run_id,
            CASE WHEN {inject_primary} AND (s.last_error IS NULL OR s.last_error='INJECT_ROWS_QUARANTINED') THEN coalesce(s.inject_at,s.download_at) ELSE s.download_at END AS imported_at,s.generation FROM {s}.bima_hybrid_orders h
            CROSS JOIN {s}.bima_hybrid_state s WHERE s.singleton AND s.ready ORDER BY h.wonum""").format(s=sql.Identifier(store._schema_name()),inject_primary=sql.Literal(model.inject_primary()))+ (sql.SQL(' LIMIT %s') if limit is not None else sql.SQL('')),([max(1,int(limit))] if limit is not None else []))
        rows=_rows(cur)
    if not rows:return None
    return [dict(id=i+1,run_id=r['run_id'],integration='WFM',source='bima_hybrid',row_number=i+1,
        raw_object=r['raw_object'],raw_values=[r['raw_object'].get(h,'') for h in model.HEADERS],row_hash=r['row_hash'],
        imported_at=r['imported_at'],hybrid_generation=r['generation']) for i,r in enumerate(rows)]


class Repository:
    def __init__(self,store):self.store=store;self.schema=store._schema_name()
    def execute(self,cur,q,params=()):
        cur.execute(sql.SQL(q).format(s=sql.Identifier(self.schema)),params)
        return _rows(cur) if cur.description else []
    def apply(self,conn,query,params,provider,stats,deadline):
        with conn.cursor(name='hybrid_'+provider.lower()) as stream,conn.cursor() as writer:
            stream.itersize=300;stream.execute(sql.SQL(query).format(s=sql.Identifier(self.schema)),params)
            batch=[];last=None
            for incoming,old,meta,oldhash in stream:
                if time.monotonic()>deadline:raise TimeoutError('HYBRID_BUDGET_EXCEEDED')
                try:
                    payload=model.adapt_inject(incoming) if provider=='INJECT' else incoming
                    if provider=='DOWNLOAD' and set(model.HEADERS)-set(payload):raise ValueError('DOWNLOAD_HEADERS_INCOMPLETE')
                    merged,fields,issues=model.merge(old,meta,payload,provider)
                    for issue in issues:stats[issue]+=1
                    if provider=='INJECT' and (not incoming.get('updated_at') or not incoming.get('id')):raise ValueError('INJECT_VERSION_MISSING')
                    digest=model.checksum(merged,fields)
                    if digest!=oldhash and 'SC_IDENTITY_CONFLICT' not in issues and 'FUTURE_BUSINESS_CLOCK' not in issues:
                        batch.append((merged['Workorder'],json.dumps(merged),json.dumps(fields),digest));stats['changed']+=1;stats['new']+=not bool(old)
                    stats[provider.lower()+'_seen']+=1
                except ValueError as exc:stats[str(exc) if str(exc).isupper() else 'INVALID_ROW']+=1
                if provider=='INJECT' and incoming.get('updated_at'):
                    clock=model.parse_time(incoming['updated_at'])
                    if clock and clock<=datetime.now(model.TZ)+timedelta(minutes=2):last=(clock,int(incoming['id']))
                if len(batch)>=300:self.write(writer,batch);batch=[]
            if batch:self.write(writer,batch)
            return last
    def write(self,cur,batch):
        cur.executemany(sql.SQL("""INSERT INTO {s}.bima_hybrid_orders(wonum,raw_object,field_meta,row_hash)
            VALUES(%s,%s::jsonb,%s::jsonb,%s) ON CONFLICT(wonum) DO UPDATE
            SET raw_object=excluded.raw_object,field_meta=excluded.field_meta,row_hash=excluded.row_hash,last_changed_at=now()
            WHERE {s}.bima_hybrid_orders.row_hash IS DISTINCT FROM excluded.row_hash""").format(s=sql.Identifier(self.schema)),batch)
    def synchronize(self,rescan=False):
        stats=Counter();deadline=time.monotonic()+150
        with self.store.get_connection() as conn,conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cur.execute("SET LOCAL statement_timeout='25s'")
            if not installed(cur,self.schema):raise RuntimeError('HYBRID_NOT_INSTALLED')
            state=self.execute(cur,'SELECT * FROM {s}.bima_hybrid_state WHERE singleton FOR UPDATE')[0]
            latest=self.execute(cur,"""SELECT id,run_time,rows_written FROM {s}.integration_runs WHERE upper(integration)=any(%s)
                AND status='SUCCESS' AND rows_written>0 ORDER BY run_time DESC,id DESC LIMIT 1""",(sorted(model.ALIASES),))
            if not latest and not state['ready']:raise RuntimeError('NO_FULL_BASELINE')
            previous_stats = state.get('stats') or {}
            if latest and latest[0]['id'] != state['download_run_id']:
                run = latest[0]
                if state['ready'] and not rescan and run['id'] == previous_stats.get('rejected_download_run_id'):
                    stats['rejected_download_run_id'] = run['id']
                    stats['download_identity_conflicts'] = previous_stats.get('download_identity_conflicts', 0)
                else:
                    download_stats = Counter()
                    try:
                        # Roll back all writes from an invalid export before applying inject.
                        with conn.transaction():
                            count=self.execute(cur,'SELECT count(*) AS n FROM {s}.integration_data_rows WHERE run_id=%s',(run['id'],))[0]['n']
                            if count!=run['rows_written']:raise RuntimeError('BASELINE_ROW_COUNT_MISMATCH')
                            duplicates=self.execute(cur,"""SELECT count(*) AS n FROM(SELECT raw_object->>'Workorder' FROM {s}.integration_data_rows
                                WHERE run_id=%s GROUP BY 1 HAVING count(*)>1 OR nullif(trim(raw_object->>'Workorder'),'') IS NULL) d""",(run['id'],))[0]['n']
                            if duplicates:raise RuntimeError('BASELINE_KEY_INVALID')
                            self.apply(conn,"""SELECT r.raw_object,h.raw_object,h.field_meta,h.row_hash FROM {s}.integration_data_rows r
                                LEFT JOIN {s}.bima_hybrid_orders h ON h.wonum=r.raw_object->>'Workorder'
                                WHERE r.run_id=%s ORDER BY r.row_number""",(run['id'],),'DOWNLOAD',download_stats,deadline)
                            if any(key.startswith(('INVALID_','DOWNLOAD_')) or key in {'SC_IDENTITY_CONFLICT','FUTURE_BUSINESS_CLOCK'} for key in download_stats):raise RuntimeError('BASELINE_VALIDATION_FAILED')
                    except RuntimeError as exc:
                        if not state['ready'] or str(exc) not in {
                            'BASELINE_ROW_COUNT_MISMATCH', 'BASELINE_KEY_INVALID', 'BASELINE_VALIDATION_FAILED',
                        }:
                            raise
                        stats['rejected_download_run_id'] = run['id']
                        stats['download_identity_conflicts'] = download_stats['SC_IDENTITY_CONFLICT']
                    else:
                        stats.update(download_stats)
                        state.update(download_run_id=run['id'],download_at=run['run_time'])
            source=self.execute(cur,'SELECT to_regclass(%s) AS name',(self.schema+'.work_order_fulfillment',))[0]['name']
            last=None;error=None
            if source:
                cols=self.execute(cur,"SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name='work_order_fulfillment'",(self.schema,))
                duplicate=self.execute(cur,"SELECT count(*) AS n FROM(SELECT upper(trim(wonum)) FROM {s}.work_order_fulfillment GROUP BY 1 HAVING count(*)>1) d")[0]['n'] if 'wonum' in {r['column_name'] for r in cols} else 0
                if duplicate:error='INJECT_DUPLICATE_WONUM'
                elif model.REQUIRED<={r['column_name'] for r in cols}:
                    watermark=(None if rescan else state['inject_at']) or datetime(1970,1,1,tzinfo=model.TZ)
                    last=self.apply(conn,"""SELECT to_jsonb(f),h.raw_object,h.field_meta,h.row_hash FROM {s}.work_order_fulfillment f
                        LEFT JOIN {s}.bima_hybrid_orders h ON h.wonum=upper(trim(f.wonum))
                        WHERE f.updated_at>=%s AND f.updated_at<=now()+interval '2 minutes'
                        ORDER BY f.updated_at,f.id""",(watermark-timedelta(minutes=20),),'INJECT',stats,deadline)
                else:error='INJECT_SCHEMA_INCOMPLETE'
            else:error='INJECT_UNAVAILABLE'
            if not error and any(stats[k] for k in ('INVALID_DATE','INVALID_WONUM','INVALID_ROW','INJECT_VERSION_MISSING','SC_IDENTITY_CONFLICT','FUTURE_BUSINESS_CLOCK')):
                error='INJECT_ROWS_QUARANTINED'
            if last and (not state['inject_at'] or last[0]>=state['inject_at']):state.update(inject_at=last[0],inject_id=last[1])
            count=self.execute(cur,'SELECT count(*) AS n FROM {s}.bima_hybrid_orders')[0]['n']
            if not count:raise RuntimeError('EMPTY_EFFECTIVE_BASELINE')
            generation=state['generation']+int(bool(stats['changed']) or not state['ready'])
            self.execute(cur,"""UPDATE {s}.bima_hybrid_state SET ready=true,generation=%s,order_count=%s,projection_pending=(projected_generation<>%s OR projection_pending),
                download_run_id=%s,download_at=%s,inject_at=%s,inject_id=%s,last_success_at=now(),last_error=%s,stats=%s::jsonb WHERE singleton""",
                (generation,count,generation,state['download_run_id'],state['download_at'],state['inject_at'],state['inject_id'],error,json.dumps(dict(stats))))
            return dict(generation=generation,projected_generation=state['projected_generation'],order_count=count,download_run_id=state['download_run_id'],inject_error=error,**dict(stats))


def source_revision(store):
    with store.get_connection() as conn,conn.cursor() as cur:
        cur.execute(sql.SQL("""SELECT
            coalesce((SELECT max(run_id) FROM {s}.integration_data_rows WHERE upper(integration)=any(%s)),0),
            (SELECT max(updated_at) FROM {s}.kpro_endstated_branch_rows),
            (SELECT max(updated_at) FROM {s}.kpro_odc_area_mapping),
            (SELECT generation FROM {s}.bima_hybrid_state WHERE singleton)
        """).format(s=sql.Identifier(store._schema_name()),inject_primary=sql.Literal(model.inject_primary())),(['KPRO','KPRO_ENDSTATE','KPRO_DOWNLOAD','KPRO_ENDSTATED','KPRO_FULFILLMENT_ENDSTATE','AUTO_KPRO_UPDATE'],))
        return json.dumps([str(v) for v in cur.fetchone()])


def project_stable(store,result,force=False):
    """Retry a moving KPRO snapshot immediately while retaining the worker lock."""
    for attempt in range(2):
        revision=source_revision(store);current=health(store)
        if not (force or attempt or revision!=current.get('projected_revision') or result['generation']!=result['projected_generation'] or current.get('projection_pending')):
            return
        with store.get_connection() as conn,conn.cursor() as writer:
            writer.execute(sql.SQL('UPDATE {}.bima_hybrid_state SET projection_pending=true WHERE singleton').format(sql.Identifier(store._schema_name())))
        store.sync_work_orders_from_sources();store.refresh_bima_kpro_reporting_canonical()
        if revision!=source_revision(store):
            continue
        with store.get_connection() as conn,conn.cursor() as writer:
            writer.execute(sql.SQL('UPDATE {}.bima_hybrid_state SET projected_generation=%s,projected_revision=%s,projection_pending=false,last_projection_at=now() WHERE singleton AND generation=%s').format(sql.Identifier(store._schema_name())),(result['generation'],revision,result['generation']))
        return
    raise RuntimeError('PROJECTION_SOURCE_CHANGED_TWICE')


def run_sync(store,project=True,force=False,rescan=False):
    if not model.enabled():return {'enabled':False}
    if not store.is_write_enabled():return {'enabled':False,'reason':'WRITE_DISABLED'}
    with store.get_connection() as lock,lock.cursor() as cur:
        cur.execute('SELECT pg_try_advisory_lock(%s)',(LOCK_ID,))
        if not cur.fetchone()[0]:return {'enabled':True,'skipped':'LOCKED'}
        try:
            result=Repository(store).synchronize(rescan=rescan)
            if project:
                project_stable(store,result,force=force)
            return dict(enabled=True,**result)
        except Exception as exc:
            try:
                with store.get_connection() as conn,conn.cursor() as writer:
                    if installed(writer,store._schema_name()):writer.execute(sql.SQL("UPDATE {}.bima_hybrid_state SET last_error=%s WHERE singleton").format(sql.Identifier(store._schema_name())),('SYNC_FAILED_'+type(exc).__name__,))
            except Exception:pass
            raise
        finally:cur.execute('SELECT pg_advisory_unlock(%s)',(LOCK_ID,))
