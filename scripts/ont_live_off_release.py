"""Guarded OFF-only Aren release. Default preflight is read-only; --apply is explicit.

No Bot SA restart, Telegram API, Tactical login, Google writes or n8n execution.
Backups remain private outside public_html. No production values are printed.
"""
import argparse,hashlib,json,re,subprocess,sys,zipfile
from datetime import datetime,timezone
from pathlib import Path

REMOTE = r'''
import ast,hashlib,json,os,shutil,subprocess,tempfile,zipfile
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen,Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError
from dotenv import dotenv_values
import psycopg
from psycopg.conninfo import conninfo_to_dict
root=Path('/home/telkomak/public_html/apps_ta_palangkaraya')
home=Path('/home/telkomak')
release=home/'ont_release_backups'/CONFIG['release']
manifest=CONFIG['manifest']
tables=['ont_import_jobs','ont_wo_snapshots','ont_wo_current','ont_tsel_call_events','ont_dispatch',
        'ont_qc_reviews','ont_notification_outbox','ont_audit_events','ont_job_queue','ont_service_nonces','ont_progress_history']
flags=['ONT_ENABLED','ONT_PORTAL_ENABLED','ONT_DASHBOARD_ENABLED','ONT_HISTORY_ENABLED','ONT_ASYNC_IMPORTS',
       'ONT_IMPORT_WORKER_ENABLED','ONT_QUEUE_API_ENABLED','ONT_REPORTS_ENABLED','ONT_SEND_ENABLED',
       'ONT_TACTICAL_ENABLED','ONT_PII_ACCESS_REVIEWED','ONT_STAGING_RUNTIME_APPROVED','ONT_SHEETS_SYNC_ENABLED']
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def processes():
 result=[]
 for directory in Path('/proc').iterdir():
  if not directory.name.isdigit():continue
  try:
   if directory.stat().st_uid!=os.getuid():continue
   args=(directory/'cmdline').read_bytes().decode(errors='replace').split('\0')
   cwd=(directory/'cwd').resolve()
   if not(cwd==root or any(str(root) in a for a in args)):continue
   if not any(Path(a).name=='bot.py' for a in args):continue
   stat=(directory/'stat').read_text().split(') ',1)[1].split()
   environment=(directory/'environ').read_bytes().split(b'\0')
   unsafe=[]
   for entry in environment:
    key,_,value=entry.partition(b'=')
    if key.decode(errors='ignore') in flags and value.lower() in (b'true',b'1',b'yes',b'on'):unsafe.append(key.decode())
   result.append({'pid':int(directory.name),'start_ticks':stat[19],'unsafe_ont_flags':unsafe})
  except (OSError,ValueError,IndexError):continue
 return sorted(result,key=lambda p:p['pid'])
def http(path):
 class NoRedirect(HTTPRedirectHandler):
  def redirect_request(self,*args,**kwargs):return None
 try:
  response=build_opener(NoRedirect).open(Request('https://sa-palangkaraya.telkomakses-borneo.id'+path,headers={'User-Agent':'ONT-Off-Release-Check'}),timeout=20)
  body=response.read();return {'status':response.status,'bytes':len(body)}
 except HTTPError as e:return {'status':e.code}
def connect(readonly=True):
 cfg=dotenv_values(root/'.env')
 return psycopg.connect(cfg['DATABASE_URL'],connect_timeout=8,autocommit=not readonly,
   options='-c statement_timeout=15000 -c lock_timeout=3000'+(' -c default_transaction_read_only=on' if readonly else ''))
def state():
 with connect() as conn:
  existing=[r[0] for r in conn.execute("select tablename from pg_tables where schemaname='bot_sa' and tablename=any(%s)",(tables,)).fetchall()]
  legacy=[r[0] for r in conn.execute("select tablename from pg_tables where schemaname='bot_sa' and not(tablename=any(%s)) order by tablename",(tables,)).fetchall()]
  schema_create=conn.execute("select has_schema_privilege(current_user,'bot_sa','CREATE')").fetchone()[0]
 cfg=dotenv_values(root/'.env')
 return {'live_hashes':{n:sha(root/n) for n in manifest['live_before_sha256']},'bot_processes':processes(),
  'health':http('/health'),'ont_tables':sorted(existing),'legacy_table_names_sha256':hashlib.sha256(json.dumps(legacy).encode()).hexdigest(),
  'schema_create':schema_create,'ont_flags_true':[k for k in flags if str(cfg.get(k,'false')).lower() in ('true','1','yes','on')]}
def atomic_copy(source,target):
 target.parent.mkdir(parents=True,exist_ok=True)
 if target.is_symlink() or not target.resolve().is_relative_to(root):raise ValueError('DEPLOY_PATH_ESCAPE')
 mode=target.stat().st_mode&0o777 if target.exists() else 0o644
 with tempfile.NamedTemporaryFile(prefix='.ont-release-',dir=target.parent,delete=False) as stream:
  temporary=Path(stream.name);stream.write(source.read_bytes());stream.flush();os.fsync(stream.fileno())
 temporary.chmod(mode);os.replace(temporary,target)
def run():
 if CONFIG['action']=='preflight':
  before=state()
  if before['live_hashes']!=manifest['live_before_sha256']:raise ValueError('LIVE_HASH_DRIFT_REBUILD_REQUIRED')
  if before['health']['status']!=200 or not before['bot_processes']:raise ValueError('BASELINE_NOT_HEALTHY')
  if before['ont_tables']:raise ValueError('EXISTING_ONT_SCHEMA_REQUIRES_REVIEW')
  if before['ont_flags_true'] or any(p['unsafe_ont_flags'] for p in before['bot_processes']):raise ValueError('ONT_NOT_OFF')
  if not before['schema_create']:raise ValueError('SCHEMA_CREATE_NOT_AVAILABLE')
  return before
 if CONFIG['action']=='backup':
  before=state()
  if before['live_hashes']!=manifest['live_before_sha256'] or before['health']['status']!=200 or before['ont_tables']:raise ValueError('BACKUP_PREFLIGHT_CHANGED')
  parent=release.parent
  if parent.is_symlink() or not parent.resolve().is_relative_to(home):raise ValueError('PRIVATE_BACKUP_PATH_REQUIRED')
  parent.mkdir(mode=0o700,exist_ok=True);parent.chmod(0o700)
  release.mkdir(mode=0o700)
  (release/'files').mkdir(mode=0o700)
  files={}
  for name in set(manifest['overlay_sha256'])|{'.env'}:
   target=root/name
   if target.is_symlink():raise ValueError('LIVE_SYMLINK_REVIEW_REQUIRED')
   if target.is_file():
    backup=release/'files'/name;backup.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(target,backup);backup.chmod(0o600)
    files[name]=sha(target)
  # Only schema/related ONT are changed by this release. No existing ONT data exist.
  # Back up the complete bot_sa schema, not an unbounded dump of live customer rows.
  cfg=dotenv_values(root/'.env');info=conninfo_to_dict(cfg['DATABASE_URL']);env=os.environ.copy()
  for k,v in info.items():
   mapping={'host':'PGHOST','port':'PGPORT','user':'PGUSER','password':'PGPASSWORD','dbname':'PGDATABASE',
            'sslmode':'PGSSLMODE','sslrootcert':'PGSSLROOTCERT'}
   if k in mapping:env[mapping[k]]=v
  env.update(PGCONNECT_TIMEOUT='8',PGOPTIONS='-c statement_timeout=30000 -c lock_timeout=3000')
  dump=release/'bot_sa_schema_before.dump'
  subprocess.run(['/usr/bin/pg_dump','-Fc','--schema-only','--schema=bot_sa','--lock-wait-timeout=5s','-f',str(dump)],
                 env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=60)
  dump.chmod(0o600)
  metadata={'before':before,'backed_up_files':files,'schema_backup_bytes':dump.stat().st_size,'schema_backup_sha256':sha(dump),
            'backup_scope':'complete bot_sa schema; ONT tables absent, no prior ONT rows to dump'}
  (release/'backup.json').write_text(json.dumps(metadata,indent=2));(release/'backup.json').chmod(0o600)
  return {'backup_path':str(release),'schema_backup_bytes':dump.stat().st_size,'files_backed_up':len(files)}
 if CONFIG['action']=='apply':
  backup=json.loads((release/'backup.json').read_text())
  before=state()
  if before['live_hashes']!=manifest['live_before_sha256'] or before['ont_tables'] or before['ont_flags_true']:raise ValueError('APPLY_PREFLIGHT_CHANGED')
  package=release/'incoming.zip';package.chmod(0o600)
  if sha(package)!=CONFIG['package_sha256']:raise ValueError('PACKAGE_DIGEST_MISMATCH')
  unpack=release/'unpacked';unpack.mkdir(mode=0o700)
  with zipfile.ZipFile(package) as z:
   for name in z.namelist():
    if Path(name).is_absolute() or '..' in Path(name).parts or '\\' in name:raise ValueError('PACKAGE_PATH_ESCAPE')
   z.extractall(unpack)
  for name,digest in manifest['overlay_sha256'].items():
   if sha(unpack/'overlay'/name)!=digest:raise ValueError('OVERLAY_DIGEST_MISMATCH')
  ast.parse((unpack/'overlay/web_app.py').read_text(),feature_version=(3,11))
  migration_files=sorted((unpack/'manual_ont_migrations').glob('*.sql'))
  if [f.name for f in migration_files]!=CONFIG['migrations']:raise ValueError('MIGRATION_SET_MISMATCH')
  with connect(False) as conn:
   conn.execute("select pg_advisory_lock(hashtext('ont:off-release'))")
   try:
    for f in migration_files:
     if sha(f)!=CONFIG['migration_sha256'][f.name]:raise ValueError('SQL_DIGEST_MISMATCH')
     conn.execute(f.read_text())
   finally:conn.execute("select pg_advisory_unlock(hashtext('ont:off-release'))")
  private=home/'ont_private'/'ont_mission'
  if private.is_symlink() or not private.resolve().is_relative_to(home):raise ValueError('PRIVATE_ROOT_ESCAPE')
  private.parent.mkdir(mode=0o700,exist_ok=True);private.mkdir(mode=0o700,exist_ok=True);private.chmod(0o700)
  # Explicit OFF block only; existing credentials/settings bytes are preserved.
  env_file=root/'.env';original=env_file.read_bytes()
  block='\n# BEGIN ONT OFF RELEASE '+CONFIG['release']+'\nONT_ENVIRONMENT=existing\n'+''.join(k+'=false\n' for k in flags)+\
        'ONT_WEB_ACTORS_JSON={}\nONT_SERVICE_KEYS_JSON={}\nONT_PRIVATE_ROOT='+str(private)+'\n# END ONT OFF RELEASE\n'
  with tempfile.NamedTemporaryFile(dir=root,prefix='.ont-env-',delete=False) as stream:
   tmp=Path(stream.name);stream.write(original+block.encode());stream.flush();os.fsync(stream.fileno())
  tmp.chmod(env_file.stat().st_mode&0o777);os.replace(tmp,env_file)
  for name in sorted(set(manifest['overlay_sha256'])-{'web_app.py','templates/base.html'}):atomic_copy(unpack/'overlay'/name,root/name)
  atomic_copy(unpack/'overlay/templates/base.html',root/'templates/base.html')
  atomic_copy(unpack/'overlay/web_app.py',root/'web_app.py')
  hashes_ok=all(sha(root/n)==v for n,v in manifest['overlay_sha256'].items())
  if not hashes_ok:raise ValueError('DEPLOY_FILE_READBACK_MISMATCH')
  # Passenger reload marker only; never touch the Bot SA process/service.
  (root/'tmp').mkdir(exist_ok=True);(root/'tmp/restart.txt').touch()
  receipt={'installed_files':len(manifest['overlay_sha256']),'migrations':[f.name for f in migration_files],
           'private_root':str(private),'flags':'OFF','bot_restart':False,'web_reload_requested':True}
  (release/'applied.json').write_text(json.dumps(receipt,indent=2));(release/'applied.json').chmod(0o600)
  return receipt
 if CONFIG['action']=='verify':
  after=state();backup=json.loads((release/'backup.json').read_text())
  checks={'file_hashes':all(sha(root/n)==v for n,v in manifest['overlay_sha256'].items()),
          'health_200':after['health']['status']==200,'tables_complete':set(after['ont_tables'])==set(tables),
          'legacy_table_set_unchanged':after['legacy_table_names_sha256']==backup['before']['legacy_table_names_sha256'],
          'bot_pid_and_start_unchanged':after['bot_processes']==backup['before']['bot_processes'],
          'flags_off':not after['ont_flags_true']}
  with connect() as conn:
   counts={t:conn.execute('select count(*) from bot_sa.'+t).fetchone()[0] for t in tables}
  checks['ont_tables_empty']=all(c==0 for c in counts.values())
  negative={p:http(p)['status'] for p in ('/ont-control-center','/ont/upload','/api/ont/jobs')}
  checks['no_public_ont_page']=all(s in (302,303,401,403,404,405) for s in negative.values())
  result={'checks':checks,'negative_http':negative,'after':after,'ont_row_counts':counts}
  (release/'verified.json').write_text(json.dumps(result,indent=2));(release/'verified.json').chmod(0o600)
  return result
 if CONFIG['action']=='rollback':
  # Keep additive ONT tables/new inactive modules and OFF block for audit. Restore only hooks.
  for name in ('web_app.py','templates/base.html'):atomic_copy(release/'files'/name,root/name)
  (root/'tmp/restart.txt').touch()
  return {'state':'HOOKS_RESTORED_FLAGS_OFF','database_deleted':False,'bot_restart':False}
 raise ValueError('UNKNOWN_RELEASE_ACTION')
try:print(json.dumps({'ok':True,'result':run()}))
except Exception as e:print(json.dumps({'ok':False,'error_type':type(e).__name__,'code':str(e) if isinstance(e,ValueError) else 'RELEASE_ACTION_FAILED'}))
'''


def remote(config):
    code='CONFIG='+repr(config)+'\n'+REMOTE
    args=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=15','-i',str(Path.home()/'.ssh/arenhost_codex'),
          'telkomak@195.88.211.214','/home/telkomak/virtualenv/public_html/apps_ta_palangkaraya/3.11/bin/python -']
    run=subprocess.run(args,input=code,text=True,capture_output=True,timeout=100)
    if run.returncode:raise RuntimeError('SSH_RELEASE_ACTION_FAILED_NO_RAW_OUTPUT_LOGGED')
    result=json.loads(run.stdout)
    if not result['ok']:raise RuntimeError(json.dumps({'action':config['action'],'failure':result}))
    return result['result']


def validate_migrations(files):
    try:from pglast import parse_sql
    except ImportError:
        sys.path.insert(0,str(Path('artifacts/ont_test_deps').resolve()))
        from pglast import parse_sql
    allowed={'TransactionStmt','CreateStmt','IndexStmt','GrantStmt'}
    for path in files:
        source=path.read_text()
        if any(node.stmt.__class__.__name__ not in allowed for node in parse_sql(source)):
            raise ValueError('NON_ADDITIVE_SQL_REJECTED')
        if any(not name.startswith('ont_') for name in re.findall(r'bot_sa\.([a-zA-Z_][a-zA-Z_0-9]*)',source)):
            raise ValueError('LEGACY_SQL_TARGET_REJECTED')


def main():
    p=argparse.ArgumentParser();p.add_argument('--apply',action='store_true');args=p.parse_args()
    folder=Path('artifacts/ont_existing_overlay_final');manifest=json.loads((folder/'manifest.json').read_text())
    migrations=sorted(Path('migrations/ont_staging').glob('*.sql'))
    validate_migrations(migrations)
    release=datetime.now(timezone.utc).strftime('ont_off_%Y%m%dT%H%M%SZ')
    base={'release':release,'manifest':manifest,'action':'preflight'}
    preflight=remote(base);print(json.dumps({'phase':'PREFLIGHT','result':preflight}),flush=True)
    if not args.apply:return
    backup=remote(dict(base,action='backup'));print(json.dumps({'phase':'BACKUP','result':backup}),flush=True)
    package=folder/'ont_approved_off_release.zip'
    with zipfile.ZipFile(package,'w',zipfile.ZIP_DEFLATED) as z:
        for name in manifest['overlay_sha256']:z.write(folder/'overlay'/name,'overlay/'+name)
        for f in migrations:z.write(f,'manual_ont_migrations/'+f.name)
    cfg=dict(base,package_sha256=hashlib.sha256(package.read_bytes()).hexdigest(),
             migrations=[f.name for f in migrations],migration_sha256={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in migrations})
    dest='telkomak@195.88.211.214:'+backup['backup_path']+'/incoming.zip'
    subprocess.run(['scp','-q','-o','BatchMode=yes','-o','ConnectTimeout=15','-i',str(Path.home()/'.ssh/arenhost_codex'),str(package),dest],check=True,timeout=60)
    try:
        applied=remote(dict(cfg,action='apply'));print(json.dumps({'phase':'APPLIED_OFF','result':applied}),flush=True)
        verified=remote(dict(cfg,action='verify'))
        if not all(verified['checks'].values()):raise RuntimeError('POST_RELEASE_CHECK_FAILED')
    except Exception:
        rollback=remote(dict(cfg,action='rollback'));print(json.dumps({'phase':'ROLLBACK','result':rollback}),flush=True)
        raise
    evidence={'release':release,'backup':backup,'preflight':preflight,'applied':applied,'verified':verified}
    Path('artifacts/ont_live_off_release_result.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')
    print(json.dumps({'phase':'VERIFIED','release':release,'checks':verified['checks'],'backup_path':backup['backup_path']}))

if __name__=='__main__':main()
