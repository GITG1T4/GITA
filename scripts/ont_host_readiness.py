"""Read-only Aren probe. Never imports the application or prints secrets/process arguments."""
import json, subprocess
from pathlib import Path

PROBE = r'''
import os,json,importlib.metadata as m,subprocess,shutil
from pathlib import Path
root=Path('/home/telkomak/public_html/apps_ta_palangkaraya')
result={'mode':'READ_ONLY_NO_SERVICE_CHANGE','packages':{},'env_presence':{},'source_checks':{}}
for p in ['Flask','Werkzeug','psycopg','openpyxl','playwright','python-telegram-bot']:
 try:result['packages'][p]=m.version(p)
 except m.PackageNotFoundError:result['packages'][p]=None
from dotenv import dotenv_values
cfg=dotenv_values(root/'.env')
for k in ['DATABASE_URL','SECRET_KEY','WEB_SECRET_KEY','ONT_ENABLED','ONT_PORTAL_ENABLED','ONT_TACTICAL_ENABLED','ONT_REPORTS_ENABLED']:
 result['env_presence'][k]={'present':bool(cfg.get(k))}
 if k.startswith('ONT_'):result['env_presence'][k]['enabled']=str(cfg.get(k,'false')).lower()=='true'
for f in ['web_app.py','passenger_wsgi.py','.htaccess']:
 path=root/f
 if not path.exists():continue
 text=path.read_text(errors='replace')
 result['source_checks'][f]={word:word in text for word in ['MAX_CONTENT_LENGTH','ProxyFix','web_authenticated','SESSION_COOKIE_SECURE','Passenger','timeout','ont_mission']}
result['private_root_exists']=(Path('/home/telkomak')/'ont_mission').exists()
stat=os.statvfs(root);result['disk_available_bytes']=stat.f_bavail*stat.f_frsize
used=stat.f_blocks-stat.f_bfree
result['disk_used_percent']=round(100*used/(used+stat.f_bavail),1)
result['inode_free']=stat.f_favail
result['cpanel_uapi_available']=Path('/usr/local/cpanel/bin/uapi').is_file()
result['quota_tool_available']=bool(shutil.which('quota'))
if result['cpanel_uapi_available']:
 try:
  run=subprocess.run(['/usr/local/cpanel/bin/uapi','--output=json','Quota','get_quota_info'],capture_output=True,text=True,timeout=10)
  payload=json.loads(run.stdout).get('result',{})
  result['account_quota']={'status':payload.get('status'),'numeric_fields':{k:v for k,v in (payload.get('data') or {}).items() if isinstance(v,(int,float)) or (isinstance(v,str) and v.replace('.','',1).isdigit())}}
 except Exception:result['account_quota']={'status':'UNAVAILABLE'}
if shutil.which('quota'):
 try:
  q=subprocess.run(['quota','-w'],capture_output=True,text=True,timeout=5)
  # Do not expose paths, user names or arbitrary CLI output.
  result['quota_probe']={'exit_code':q.returncode,'reported_numeric_limit':any(c.isdigit() for c in q.stdout)}
 except Exception:result['quota_probe']={'state':'UNAVAILABLE'}
for name,path in [('cgroup_memory','/sys/fs/cgroup/memory.max'),('cgroup_cpu','/sys/fs/cgroup/cpu.max')]:
 try:
  v=Path(path).read_text().strip()
  result[name]=v if all(x.isdigit() or x=='max' for x in v.split()) else 'UNKNOWN'
 except OSError:result[name]='UNAVAILABLE'
try:
 import psycopg
 url=cfg.get('DATABASE_URL')
 if url:
  with psycopg.connect(url,connect_timeout=8,options='-c default_transaction_read_only=on -c statement_timeout=5000') as conn:
   row=conn.execute("select current_setting('server_version'),current_setting('transaction_read_only'),has_schema_privilege(current_user,'public','USAGE')").fetchone()
   result['postgres']={'reachable':True,'version':row[0],'transaction_read_only':row[1],'public_schema_usage':row[2]}
   role=conn.execute('select rolcreatedb,rolcreaterole,rolsuper from pg_roles where rolname=current_user').fetchone()
   result['postgres']['role_capabilities']=dict(zip(['createdb','createrole','superuser'],role))
   has_schema=conn.execute("select exists(select 1 from pg_namespace where nspname='bot_sa')").fetchone()[0]
   result['postgres']['existing_bot_schema_present']=has_schema
   result['postgres']['existing_bot_schema_create']=conn.execute("select has_schema_privilege(current_user,'bot_sa','CREATE')").fetchone()[0] if has_schema else False
   result['postgres']['staging_database_exists']=conn.execute("select exists(select 1 from pg_database where datname='ont_mission_staging')").fetchone()[0]
 else:result['postgres']={'reachable':False,'reason':'DATABASE_URL_ABSENT'}
except Exception as e:result['postgres']={'reachable':False,'error_type':type(e).__name__}
print(json.dumps(result))
'''

def main():
    command=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=15','-i',str(Path.home()/'.ssh/arenhost_codex'),
             'telkomak@195.88.211.214','/home/telkomak/virtualenv/public_html/apps_ta_palangkaraya/3.11/bin/python -']
    run=subprocess.run(command,input=PROBE,text=True,capture_output=True,timeout=45)
    if run.returncode:raise SystemExit('READ_ONLY_PROBE_UNAVAILABLE')
    data=json.loads(run.stdout)
    Path('artifacts/ont_phase3_host.json').write_text(json.dumps(data,indent=2))
    print(json.dumps(data))

if __name__=='__main__':main()
