from __future__ import annotations
import gc,hashlib,json,os,subprocess,sys,time,tempfile,gzip
from pathlib import Path
from types import SimpleNamespace
from report_snapshot_cache import ReportSnapshotCache,_encode,_decode,_locked

SHARED_SCOPE='shared'
DEFAULT_FILTERS=(['NEW SALES'],['INDIHOME'],['ALL'],['ALL'])
DEFAULT_TARGET_RATE=.85
BUILD_TIMEOUT_SECONDS=150
FAILED_BUILD_PAUSE_SECONDS=600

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
        item={'complete':True,'view_key':key,'token':token,'revision':revision,
              'published_at':time.time(),'payload':payload}
        self.write(self.root/(token+'.snapshot'),item)
        current=(self.metadata(view) or {}).get('token')
        if not self.make_room(keep={token,current}):
            (self.root/(token+'.snapshot')).unlink(missing_ok=True)
            raise SnapshotUnavailable('Snapshot storage budget exceeded')
        self.write(self.root/(key+'.active'),{k:item[k] for k in ('token','revision','published_at')})
        return item

    def make_room(self,keep):
        budget=int(os.getenv('REPORT_SNAPSHOT_MAX_BYTES','268435456'))
        sizes={p:p.stat() for p in self.root.glob('*.snapshot')}
        excess=sum(info.st_size for info in sizes.values())-budget
        removable=sorted((p for p in sizes if p.stem not in keep),key=lambda p:sizes[p].st_mtime)
        if excess>sum(sizes[p].st_size for p in removable):return False
        removed=set()
        for p in removable:
            if excess<=0:break
            excess-=sizes[p].st_size;removed.add(p.stem);p.unlink(missing_ok=True)
        if removed:
            for p in self.root.glob('*.active'):
                if (self.read(p) or {}).get('token') in removed:p.unlink(missing_ok=True)
        return True

    def request(self,view,query):
        path=self.root/(self.digest(view)+'.request')
        try:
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
            if p.stem not in active and now-p.stat().st_mtime>1800:p.unlink(missing_ok=True)
        indexes=sorted(self.root.glob('*.active'),key=lambda p:p.stat().st_mtime,reverse=True)
        for p in indexes[16:]:
            if now-p.stat().st_mtime>1800:p.unlink(missing_ok=True)
        for p in self.root.glob('*.request'):
            if now-p.stat().st_mtime>86400:p.unlink(missing_ok=True)


def directory():return Path(__file__).resolve().parent/'run'/'report_read_snapshots'

def normalize_kpi_scope(value):
    value = (value or "").strip().upper()
    return value if value in {"SA PALANGKARAYA", "SA MUARA TEWEH"} else "BRANCH PALANGKARAYA"


def query_for_view(view):
    from urllib.parse import urlencode
    key=view[0];pairs=[('date',key[0]),('target_rate',str(key[5]*100))]
    if len(key) > 7:
        pairs.append(("kpi_scope", normalize_kpi_scope(key[7])))
    for name,values in zip(('transaction','product','crm_order_type','order_category'),key[1:5]):
        pairs.extend((name,x) for x in values)
    return urlencode(pairs)

def shared_view(key):
    return [key,SHARED_SCOPE,ReportSnapshotCache('').code_version(Path(__file__).resolve().parent)]


def default_view(day):
    return shared_view([day.strftime('%Y-%m-%d'),*DEFAULT_FILTERS,DEFAULT_TARGET_RATE,None,normalize_kpi_scope(None)])


def request_view(web):
    from flask import request
    def values(name,default):
        items=[x.strip() for x in request.args.getlist(name) if x.strip()] or [default]
        return ['ALL'] if any(x.upper()=='ALL' for x in items) else list(dict.fromkeys(items))
    try:rate=max(1.,min(float(request.args.get('target_rate','85') or '85'),100.))/100
    except ValueError:rate=.85
    day=web.parse_selected_date(request.args.get('date')) or web.bot.get_target_absen_date()
    key=[day.strftime('%Y-%m-%d'),values('transaction','NEW SALES'),values('product','INDIHOME'),
         values('crm_order_type','ALL'),values('order_category','ALL'),rate,None,normalize_kpi_scope(request.args.get("kpi_scope"))]
    return shared_view(key)

def worker_process_options():
    options={'cwd':Path(__file__).resolve().parent,'stdout':subprocess.DEVNULL,'stderr':subprocess.DEVNULL}
    return dict(options,creationflags=subprocess.CREATE_NO_WINDOW) if os.name=='nt' else dict(options,start_new_session=True)


def worker_command():return [sys.executable,str(Path(__file__).resolve())]


def needs_build(cache,view,revision):
    current=cache.metadata(view) or {}
    if current.get('revision')==revision and (cache.root/(current['token']+'.snapshot')).exists():return False
    job=cache.read(cache.root/(cache.digest(view)+'.job')) or {}
    return not (job.get('state')=='ERROR' and time.time()-job.get('finished_at',0)<FAILED_BUILD_PAUSE_SECONDS)


def prepare_default_reports(store,days):
    cache=SnapshotStore(directory())
    try:revision,_=revision_stamp(SimpleNamespace(postgres_store=store))
    except SnapshotUnavailable:return 0
    outdated=[view for view in map(default_view,days) if needs_build(cache,view,revision)]
    for view in outdated:cache.request(view,query_for_view(view))
    if outdated:subprocess.run(worker_command(),timeout=BUILD_TIMEOUT_SECONDS,check=False,**worker_process_options())
    return len(outdated)


def queue_worker():
    root=directory();root.mkdir(parents=True,exist_ok=True,mode=0o700)
    claim=root/'worker.lock'
    try:
        with _locked(claim,blocking=False):
            lease=root/'launch.lease'
            try:
                if time.time()-lease.stat().st_mtime<30:return False
            except FileNotFoundError:pass
            lease.touch(mode=0o600)
            subprocess.Popen(worker_command(),**worker_process_options())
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
    now = time.time() if now is None else now
    return sorted((p for p in cache.root.glob('*.request')
                   if now-p.stat().st_mtime <= 15*60),
                  key=lambda p:p.stat().st_mtime, reverse=True)[:128]


def release_previous_report(web):
    web._BIMA_KPRO_REPORT_CACHE.clear()
    gc.collect()


def build_and_publish(web,cache,view,query,revision,timing):
    from flask import g
    build_started=time.monotonic()
    with web.app.test_request_context('/bima-kpro-report?'+query):
        g.report_snapshot_worker=True
        report,_,warnings,bima,kpro=web._build_bima_kpro_report_from_args()
    timing['build_seconds']=round(time.monotonic()-build_started,3)
    after,_=revision_stamp(web)
    if after!=revision:raise SnapshotUnavailable('Sources changed during build')
    item=cache.publish(view,revision,[report,warnings,bima,kpro])
    return item['published_at'],bima,kpro


def run_worker():
    cache=SnapshotStore(directory())
    try:
        with _locked(cache.root/'worker.lock',blocking=False):
            import web_app as web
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
                    release_previous_report(web)
                    published_at,bima,kpro=build_and_publish(web,cache,view,task['query'],revision,timing)
                    cache.write(path.with_suffix('.job'),dict(timing,state='READY',
                        published_at=published_at,finished_at=time.time(),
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
                    if transient:break
            cache.cleanup()
    except (BlockingIOError,OSError):return

if __name__=='__main__':
    try:
        run_worker()
    except Exception as exc:
        cache=SnapshotStore(directory())
        cache.write(cache.root/'worker.error',{'state':'ERROR','error_type':type(exc).__name__,'finished_at':time.time()})
