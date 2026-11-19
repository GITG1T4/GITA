"""Approved owner-only dashboard activation. No source import, worker, login or sender."""
import base64,hashlib,json,subprocess
from datetime import datetime,timezone
from pathlib import Path


def owner_updates(config):
    yes=lambda v:str(v).lower() in ('true','1','yes','on')
    username=str(config.get('WEB_LOGIN_USERNAME') or '').strip()
    raw=str(config.get('TELEGRAM_OWNER_CHAT_ID') or '').strip()
    if not yes(config.get('WEB_AUTH_ENABLED')) or not username or not raw.isdigit() or not 0<int(raw)<2**63:
        raise ValueError('EXISTING_OWNER_IDENTITY_REQUIRED')
    updates={k:'false' for k in ('ONT_PORTAL_ENABLED','ONT_ASYNC_IMPORTS','ONT_IMPORT_WORKER_ENABLED',
             'ONT_QUEUE_API_ENABLED','ONT_REPORTS_ENABLED','ONT_SEND_ENABLED','ONT_TACTICAL_ENABLED',
             'ONT_STAGING_RUNTIME_APPROVED','ONT_SHEETS_SYNC_ENABLED')}
    updates.update(ONT_ENABLED='true',ONT_DASHBOARD_ENABLED='true',ONT_HISTORY_ENABLED='true',
                   ONT_PII_ACCESS_REVIEWED='true',ONT_ENVIRONMENT='existing',
                   ONT_WEB_ACTORS_JSON=json.dumps({username:int(raw)},separators=(',',':')))
    return updates


REMOTE=r'''
import ast,base64,hashlib,json,os,shutil,tempfile
from pathlib import Path
from dotenv import dotenv_values
import psycopg
from urllib.request import urlopen,Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError
root=Path('/home/telkomak/public_html/apps_ta_palangkaraya')
backup=Path('/home/telkomak/ont_release_backups')/DATA['release']
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def pids():
 result=[]
 for p in Path('/proc').iterdir():
  if not p.name.isdigit():continue
  try:
   if p.stat().st_uid!=os.getuid():continue
   args=(p/'cmdline').read_bytes().decode(errors='replace').split('\0')
   if (p/'cwd').resolve()!=root and not any(str(root) in a for a in args):continue
   if any(Path(a).name=='bot.py' for a in args):result.append((int(p.name),(p/'stat').read_text().split(') ',1)[1].split()[19]))
  except OSError:continue
 return sorted(result)
def health():
 request=Request('https://sa-palangkaraya.telkomakses-borneo.id/health',headers={'User-Agent':'ONT-Off-Release-Check'})
 with urlopen(request,timeout=20) as r:return r.status
def write(target,content):
 if target.is_symlink():raise ValueError('SYMLINK_REVIEW_REQUIRED')
 mode=target.stat().st_mode&0o777
 with tempfile.NamedTemporaryFile(dir=target.parent,delete=False,prefix='.ont-owner-') as f:
  temp=Path(f.name);f.write(content);f.flush();os.fsync(f.fileno())
 temp.chmod(mode);os.replace(temp,target)
cfg=dotenv_values(root/'.env');updates=owner_updates(cfg)
before_pids=pids()
if not before_pids or health()!=200:raise ValueError('BASELINE_NOT_HEALTHY')
for name,item in DATA['files'].items():
 if digest(root/name)!=item['expected']:raise ValueError('LIVE_FILE_CHANGED_REVIEW_REQUIRED')
backup.mkdir(mode=0o700)
for name in ['.env',*DATA['files']]:
 destination=backup/name;destination.parent.mkdir(parents=True,exist_ok=True)
 shutil.copy2(root/name,destination);destination.chmod(0o600)
old_env=(root/'.env').read_bytes()
block='\n# BEGIN ONT OWNER ACTIVATION '+DATA['release']+'\n'+''.join(k+'='+v+'\n' for k,v in updates.items())+'# END ONT OWNER ACTIVATION\n'
try:
 for name,item in DATA['files'].items():
  content=base64.b64decode(item['content'])
  if name.endswith('.py'):ast.parse(content.decode(),feature_version=(3,11))
  write(root/name,content)
 write(root/'.env',old_env+block.encode())
 if not (root/'.env').read_bytes().startswith(old_env):raise ValueError('LEGACY_CONFIG_BYTES_CHANGED')
 (root/'tmp/restart.txt').touch()
 if health()!=200:raise ValueError('WEBSITE_HEALTH_FAILED')
 after=dotenv_values(root/'.env')
 if any(after.get(k)!=v for k,v in updates.items()):raise ValueError('ACTIVATION_READBACK_FAILED')
 if pids()!=before_pids:raise ValueError('BOT_PROCESS_CHANGED_DURING_ACTIVATION')
 with psycopg.connect(cfg['DATABASE_URL'],connect_timeout=8,options='-c statement_timeout=5000 -c lock_timeout=2000') as conn:
  conn.execute("insert into bot_sa.ont_audit_events(actor_id,action,metadata) values(%s,'OWNER_DASHBOARD_ACTIVATED',%s::jsonb)",
               (int(cfg['TELEGRAM_OWNER_CHAT_ID']),json.dumps({'release':DATA['release'],'dashboard':True,'portal':False,'source_import':False})))
 result={'release':DATA['release'],'backup_path':str(backup),'health':200,'owner_accounts':1,
         'enabled':['dashboard','history'],'portal':False,'tactical':False,'n8n':False,'telegram':False,
         'worker':False,'source_imported':False,'legacy_config_preserved':True,'bot_process_unchanged':True}
 (backup/'activation.json').write_text(json.dumps(result,indent=2));(backup/'activation.json').chmod(0o600)
 print(json.dumps({'ok':True,'result':result}))
except Exception as e:
 for name in DATA['files']:write(root/name,(backup/name).read_bytes())
 # Restore only this activation; keep prior release and any unrelated settings untouched.
 if (root/'.env').read_bytes()==old_env+block.encode():write(root/'.env',old_env)
 (root/'tmp/restart.txt').touch()
 print(json.dumps({'ok':False,'rolled_back':True,'error_type':type(e).__name__}))
'''


def main():
    manifest=json.loads(Path('artifacts/ont_existing_overlay_final/manifest.json').read_text())
    files={name:{'expected':manifest['overlay_sha256'][name],
                 'content':base64.b64encode(Path(name).read_bytes()).decode()}
           for name in ('ont_mission/web.py','templates/ont_mission.html')}
    data={'release':datetime.now(timezone.utc).strftime('ont_owner_%Y%m%dT%H%M%SZ'),'files':files}
    source=Path(__file__).read_text()
    function=source[source.index('def owner_updates('):source.index('\n\nREMOTE=')]
    code='DATA='+repr(data)+'\nimport json\n'+function+'\n'+REMOTE
    args=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=15','-i',str(Path.home()/'.ssh/arenhost_codex'),
          'telkomak@195.88.211.214','/home/telkomak/virtualenv/public_html/apps_ta_palangkaraya/3.11/bin/python -']
    run=subprocess.run(args,input=code,text=True,capture_output=True,timeout=90)
    if run.returncode:raise RuntimeError('OWNER_ACTIVATION_FAILED_NO_RAW_OUTPUT')
    result=json.loads(run.stdout)
    if not result['ok']:raise RuntimeError(json.dumps(result))
    Path('artifacts/ont_owner_activation.json').write_text(json.dumps(result['result'],indent=2),encoding='utf-8')
    print(json.dumps(result['result']))

if __name__=='__main__':main()
