"""Private immutable report generations. HTTP readers never build source reports."""
from __future__ import annotations
import hashlib,json,os,subprocess,sys,time,tempfile,gzip
from pathlib import Path
from report_snapshot_cache import _encode,_decode,_locked

class SnapshotUnavailable(Exception):
    pass

class SnapshotStore:
    def __init__(self,directory):
        self.root=Path(directory)
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)

    @staticmethod
    def digest(value):
        return hashlib.sha256(json.dumps(value,default=str,sort_keys=True).encode()).hexdigest()

    def write(self,path,value):
        # Several request threads may create the same view simultaneously.
        descriptor,name=tempfile.mkstemp(prefix=path.stem+'.',suffix='.tmp',dir=path.parent)
        os.close(descriptor)
        temp=Path(name)
        try:
            opener=(lambda:gzip.open(temp,'wt',encoding='utf-8',compresslevel=1)) if path.suffix=='.snapshot' else (lambda:temp.open('w',encoding='utf-8'))
            with opener() as f:
                json.dump(value,f,default=_encode,separators=(',',':'))
            os.chmod(temp,0o600);os.replace(temp,path)
        finally:temp.unlink(missing_ok=True)

    def read(self,path):
        try:
            with path.open('rb') as raw:
                compressed=raw.read(2)==b'\x1f\x8b'
            opener=gzip.open if compressed else open
            with opener(path,'rt',encoding='utf-8') as f:return json.load(f,object_hook=_decode)
        except (OSError,ValueError,EOFError):return None

    def latest(self,view,token=None):
        key=self.digest(view)
        if token is not None and (len(token)!=64 or any(c not in '0123456789abcdef' for c in token)):
            return None
        index=self.read(self.root/(key+'.active'))
        token=token or (index or {}).get('token')
        if not token:return None
        item=self.read(self.root/(token+'.snapshot'))
        return item if item and item.get('view_key')==key and item.get('complete') else None

    def publish(self,view,revision,payload):
        if payload[1] or not payload[2] or not payload[3]:
            raise SnapshotUnavailable('Incomplete report is never published')
        key=self.digest(view);token=self.digest([view,revision])
        previous=self.latest(view,token)
        if previous:
            self.write(self.root/(key+'.active'),{k:previous[k] for k in ('token','revision','published_at')})
            return previous
        self.cleanup()
        # A full cache must not consume unbounded hosting space or evict live readers.
        item={'complete':True,'view_key':key,'token':token,'revision':revision,
              'published_at':time.time(),'payload':payload}
        # Readers either see the old complete pointer or the new complete pointer.
        self.write(self.root/(token+'.snapshot'),item)
        if sum(p.stat().st_size for p in self.root.glob('*.snapshot'))>int(os.getenv('REPORT_SNAPSHOT_MAX_BYTES','268435456')):
            (self.root/(token+'.snapshot')).unlink(missing_ok=True)
            raise SnapshotUnavailable('Snapshot storage budget exceeded')
        self.write(self.root/(key+'.active'),{k:item[k] for k in ('token','revision','published_at')})
        return item

    def request(self,view,query):
        path=self.root/(self.digest(view)+'.request')
        try:
            # Nonblocking: one request creates the manifest, the others just read.
            with _locked(path.with_suffix('.request.lock'),blocking=False):
                if not path.exists():self.write(path,{'view':view,'query':query})
                elif time.time()-path.stat().st_mtime>60:path.touch()
        except (BlockingIOError,PermissionError):
            return

    def metadata(self,view):
        return self.read(self.root/(self.digest(view)+'.active'))

    def cleanup(self,now=None):
        now=now or time.time()
        active={x.get('token') for p in self.root.glob('*.active') if (x:=self.read(p))}
        for p in self.root.glob('*.snapshot'):
            # Pin support: retain previous generations for at least 30 minutes.
            if p.stem not in active and now-p.stat().st_mtime>1800:p.unlink(missing_ok=True)
        indexes=sorted(self.root.glob('*.active'),key=lambda p:p.stat().st_mtime,reverse=True)
        for p in indexes[16:]:
            if now-p.stat().st_mtime>1800:p.unlink(missing_ok=True)
        for p in self.root.glob('*.request'):
            if now-p.stat().st_mtime>86400:p.unlink(missing_ok=True)


def directory():return Path(__file__).resolve().parent/'run'/'report_read_snapshots'

def query_for_view(view):
    from urllib.parse import urlencode
    key=view[0];pairs=[('date',key[0]),('target_rate',str(key[5]*100))]
    for name,values in zip(('transaction','product','crm_order_type','order_category'),key[1:5]):
        pairs.extend((name,x) for x in values)
    return urlencode(pairs)

def request_view(web):
    from flask import request,session
    from report_snapshot_cache import ReportSnapshotCache
    def values(name,default):
        items=[x.strip() for x in request.args.getlist(name) if x.strip()] or [default]
        return ['ALL'] if any(x.upper()=='ALL' for x in items) else list(dict.fromkeys(items))
    try:rate=max(1.,min(float(request.args.get('target_rate','85') or '85'),100.))/100
    except ValueError:rate=.85
    day=web.parse_selected_date(request.args.get('date')) or web.bot.get_target_absen_date()
    key=[day.strftime('%Y-%m-%d'),values('transaction','NEW SALES'),values('product','INDIHOME'),
         values('crm_order_type','ALL'),values('order_category','ALL'),rate,None]
    scope=SnapshotStore.digest([session.get('web_username'),session.get('web_role'),session.get('web_authenticated')])
    return [key,scope,ReportSnapshotCache('').code_version(Path(web.__file__).resolve().parent)]

def queue_worker():
    """One spawned worker including startup/import time, across web processes."""
    root=directory();root.mkdir(parents=True,exist_ok=True,mode=0o700)
    claim=root/'worker.lock'
    try:
        with _locked(claim,blocking=False):
            # Launch via a short-lived lease; worker takes the OS lock immediately.
            lease=root/'launch.lease'
            try:
                if time.time()-lease.stat().st_mtime<30:return False
            except FileNotFoundError:pass
            lease.touch(mode=0o600)
            with open(os.devnull,'w') as output:
                subprocess.Popen([sys.executable,str(Path(__file__).resolve())],
                    cwd=Path(__file__).resolve().parent,stdout=output,stderr=output,
                    **({'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {'start_new_session':True}))
            return True
    except (BlockingIOError,OSError):return False


def revision_stamp(web):
    from bima_hybrid_store import health
    state=health(web.postgres_store)
    if state.get('status') in {'PROCESSING','UNAVAILABLE','NOT_READY'}:
        raise SnapshotUnavailable('Source publication not complete')
    revision=web.postgres_store.fetch_bima_kpro_report_revision()
    from bima_kpro_analysis import _source_freshness
    freshness={name:_source_freshness([{'imported_at':stamp}])['status'] for name,stamp in revision['latest_at'].items()}
    return SnapshotStore.digest([revision,freshness]),state


def observed_revision(web,ttl=10):
    """Share the expensive raw-source version check across viewers, never builders."""
    cache=SnapshotStore(directory());path=cache.root/'source-observation.meta'
    def valid():
        value=cache.read(path)
        return value if value and time.time()-value['observed_at']<ttl else None
    value=valid()
    if not value:
        try:
            with _locked(cache.root/'source-observation.lock',blocking=False):
                value=valid()
                if not value:
                    try:
                        revision,state=revision_stamp(web)
                        value={'revision':revision,'status':state.get('status'),'observed_at':time.time()}
                    except SnapshotUnavailable:
                        value={'revision':None,'status':'PROCESSING','observed_at':time.time()}
                    cache.write(path,value)
        except (BlockingIOError,PermissionError):
            raise SnapshotUnavailable('Status check already in progress')
    if value['revision'] is None:raise SnapshotUnavailable('Publication in progress')
    return value['revision'],{'status':value['status']}


def active_requests(cache, now=None):
    """Only refresh views recently requested by a reader; old archives are on demand."""
    now = time.time() if now is None else now
    return sorted((p for p in cache.root.glob('*.request')
                   if now-p.stat().st_mtime <= 15*60),
                  key=lambda p:p.stat().st_mtime, reverse=True)[:128]


def run_worker():
    cache=SnapshotStore(directory())
    try:
        with _locked(cache.root/'worker.lock',blocking=False):
            import web_app as web
            from flask import g
            deadline=time.monotonic()+90
            for path in active_requests(cache):
                if time.monotonic()>deadline:break
                task=cache.read(path)
                if not task:continue
                view=task['view'];started=time.monotonic();started_at=time.time()
                timing={'started_at':started_at,
                        'request_seen_at':path.stat().st_mtime,
                        'queue_seconds':round(max(0,started_at-path.stat().st_mtime),3)}
                cache.write(path.with_suffix('.job'),dict(timing,state='RUNNING'))
                try:
                    revision,_=revision_stamp(web)
                    previous=cache.metadata(view)
                    if previous and previous['revision']==revision:
                        cache.write(path.with_suffix('.job'),dict(timing,state='READY',
                            reused=True,finished_at=time.time(),duration_seconds=round(time.monotonic()-started,3)))
                        continue
                    build_started=time.monotonic()
                    with web.app.test_request_context('/bima-kpro-report?'+task['query']):
                        g.report_snapshot_worker=True
                        payload=web._build_bima_kpro_report_from_args()
                        report,page,warnings,bima,kpro=payload
                    timing['build_seconds']=round(time.monotonic()-build_started,3)
                    after,_=revision_stamp(web)
                    if after!=revision:raise SnapshotUnavailable('Sources changed during build')
                    item=cache.publish(view,revision,[report,warnings,bima,kpro])
                    cache.write(path.with_suffix('.job'),dict(timing,state='READY',
                        published_at=item['published_at'],finished_at=time.time(),
                        duration_seconds=round(time.monotonic()-started,3)))
                    web.app.logger.info('REPORT_SNAPSHOT_BUILD seconds=%.3f bima=%s kpro=%s',time.monotonic()-started,bima,kpro)
                except Exception as exc:
                    reasons={'Source publication not complete':'SOURCE_PROCESSING',
                             'Sources changed during build':'SOURCE_CHANGED',
                             'Incomplete report is never published':'INCOMPLETE_SOURCE'}
                    reason=reasons.get(str(exc),'BUILD_FAILED')
                    transient=reason in {'SOURCE_PROCESSING','SOURCE_CHANGED'}
                    cache.write(path.with_suffix('.job'),dict(timing,state='WAITING' if transient else 'ERROR',
                        error_type=type(exc).__name__,reason=reason,finished_at=time.time(),
                        duration_seconds=round(time.monotonic()-started,3)))
                    web.app.logger.warning('REPORT_SNAPSHOT_FAILED type=%s reason=%s',type(exc).__name__,reason)
                    # A moving source affects every view: do not repeat expensive checks/builds.
                    if transient:break
            cache.cleanup()
    except (BlockingIOError,OSError):return

if __name__=='__main__':
    try:
        run_worker()
    except Exception as exc:
        # Startup failures must be observable without recording credentials or SQL.
        cache=SnapshotStore(directory())
        cache.write(cache.root/'worker.error',{'state':'ERROR','error_type':type(exc).__name__,'finished_at':time.time()})
