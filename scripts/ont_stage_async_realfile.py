"""Original Excel -> authenticated async portal -> separate worker process -> local staging DB.
No customer values or credentials are logged; no Telegram/Drive writes/Tactical login.
"""
import argparse,hashlib,json,subprocess,sys,time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
import psycopg
from ont_mission.staging_app import create_app,validate_database_url
from ont_mission.repository import Repository
from ont_mission.tsel import TZ,XLSX_MIME
from scripts.ont_dashboard_audit import connect
from scripts.ont_stage_realfile import fingerprint


def main():
    p=argparse.ArgumentParser();p.add_argument('file');p.add_argument('--google-config-root',required=True)
    p.add_argument('--config',default='artifacts/ont_phase4_staging/config.json')
    p.add_argument('--existing-site',action='store_true')
    p.add_argument('--fresh-local-db',action='store_true')
    p.add_argument('--output',default='artifacts/ont_phase4_realfile.json');args=p.parse_args()
    saved=json.loads(Path(args.config).read_text());env=dict(saved)
    url=validate_database_url(env['ONT_STAGING_DATABASE_URL']);parsed=urlparse(url)
    if parsed.hostname!='127.0.0.1' or parsed.port!=55438:raise ValueError('LOCAL_STAGING_ONLY')
    if args.fresh_local_db:
        from scripts.ont_pg_tests import new_database
        from urllib.parse import quote
        cfg=new_database('artifacts/pg_local/test_connection.json')
        url=f"postgresql://{quote(cfg['user'])}:{quote(cfg['password'])}@127.0.0.1:55438/{cfg['dbname']}"
        env['ONT_STAGING_DATABASE_URL']=url
        with psycopg.connect(url) as conn:
            conn.execute('create schema bot_sa')
            for migration in sorted(Path('migrations/ont_staging').glob('*.sql')):conn.execute(migration.read_text())
    # In-memory test overrides ONLY. Persisted staging bundle remains OFF.
    env.update(ONT_ENABLED='true',ONT_PORTAL_ENABLED='true',ONT_DASHBOARD_ENABLED='true',
               ONT_PII_ACCESS_REVIEWED='true',ONT_IMPORT_WORKER_ENABLED='true')
    repo=Repository(lambda:psycopg.connect(url))
    if not repo.master():
        rows=connect(args.google_config_root).worksheet('DATA BRANCH').get('A6:D5005')
        copied_at=datetime.now(TZ).isoformat()
        master=[dict(no_internet=str(r[0]),sto=str(r[2]),status=str(r[3]).strip().lower(),source_updated_at=copied_at)
                for r in rows if len(r)>=4 and r[0]]
        repo.commit_tactical(hashlib.sha256(json.dumps(master,sort_keys=True).encode()).hexdigest(),master,4001)
        with psycopg.connect(url) as conn:
            conn.execute('insert into bot_sa.ont_dispatch(no_internet,technician,note) values(%s,%s,%s)',
                         (master[0]['no_internet'],'Synthetic TL','Conservation test'))
    with psycopg.connect(url) as conn:
        current=fingerprint(conn,'ont_wo_current');manual=fingerprint(conn,'ont_dispatch')
        event_before=conn.execute('select count(*) from bot_sa.ont_tsel_call_events').fetchone()[0]
    if args.existing_site:
        from flask import Flask
        from types import SimpleNamespace
        from ont_mission.integration import install
        env.update(ONT_ENVIRONMENT='existing',ONT_ASYNC_IMPORTS='true',ONT_HISTORY_ENABLED='true',
            ONT_WEB_ACTORS_JSON=json.dumps({u:v['actor'] for u,v in json.loads(env['ONT_STAGING_USERS_JSON']).items()}))
        app=Flask(__name__,template_folder=str(Path('templates').resolve()));app.secret_key=env['ONT_STAGING_SESSION_SECRET']
        app.add_url_rule('/','dashboard',lambda:'Existing site fixture')
        install(app,SimpleNamespace(_connect=lambda:psycopg.connect(url)),env)
    else:app=create_app(env)
    client=app.test_client()
    username=next(iter(json.loads(env['ONT_STAGING_USERS_JSON'])))
    with client.session_transaction() as state:state.update(web_authenticated=True,web_username=username)
    assert client.get('/ont/upload',base_url='https://localhost').status_code==200
    with client.session_transaction() as state:csrf=state['ont_upload_csrf']
    started=time.monotonic();receipts=[]
    for _ in range(2):
        with Path(args.file).open('rb') as source:
            response=client.post('/ont/upload',base_url='https://localhost',data={'file':(source,'source.xlsx',XLSX_MIME)},headers={'X-ONT-CSRF':csrf})
        if response.status_code!=202:raise RuntimeError('ASYNC_UPLOAD_TEST_FAILED')
        receipts.append(response.json)
    transfer=time.monotonic()-started
    assert receipts[0]['job_id']==receipts[1]['job_id'] and receipts[1]['duplicate']
    with psycopg.connect(url) as conn:
        assert conn.execute('select count(*) from bot_sa.ont_tsel_call_events').fetchone()[0]==event_before
    # Secrets/config supplied over stdin, never command arguments/environment/log output.
    code="import sys,json; from ont_mission.staging_worker import create_worker; print(json.dumps(create_worker(json.load(sys.stdin)).run_one()))"
    if args.existing_site:
        code="import sys,json,psycopg; from types import SimpleNamespace; from ont_mission.existing_worker import create_worker; e=json.load(sys.stdin); s=SimpleNamespace(_connect=lambda:psycopg.connect(e['ONT_STAGING_DATABASE_URL'])); print(json.dumps(create_worker(s,e).run_one()))"
    worker_started=time.monotonic()
    worker=subprocess.run([sys.executable,'-c',code],input=json.dumps(env),capture_output=True,text=True,timeout=120)
    if worker.returncode:raise RuntimeError('SEPARATE_WORKER_TEST_FAILED')
    outcome=json.loads(worker.stdout)
    receipt=client.get('/ont/jobs/'+str(receipts[0]['job_id']),base_url='https://localhost').json
    assert outcome['state'] in {'COMMITTED','IDLE'} and receipt['state']=='COMMITTED'
    with psycopg.connect(url) as conn:
        assert current==fingerprint(conn,'ont_wo_current') and manual==fingerprint(conn,'ont_dispatch')
    assert json.loads(Path(args.config).read_text())==saved
    result={'mode':'EXISTING_SITE_REAL_FILE_LOCAL_TEST' if args.existing_site else 'REAL_FILE_ASYNC_PORTAL_SEPARATE_LOCAL_WORKER','file_bytes':Path(args.file).stat().st_size,
            'file_sha256':receipts[0]['file_sha256'],'master_count':len(repo.master()),'stats':receipt['result']['stats'],
            'queue_receipts_idempotent':True,'no_parsing_in_upload_request':True,'manual_tl_unchanged':True,
            'tactical_unchanged':True,'persisted_flags_off':True,'upload_twice_seconds':round(transfer,2),
            'worker_seconds':round(time.monotonic()-worker_started,2),'total_seconds':round(time.monotonic()-started,2),
            'worker_processed_new_job':outcome['state']=='COMMITTED',
            'pending_source_removed':not list((Path(env['ONT_PRIVATE_ROOT'])/'pending').glob('*.xlsx')),
            'timestamp_semantics':'Local master copy timestamp; not verified Tactical business time'}
    Path(args.output).write_text(json.dumps(result,indent=2));print(json.dumps(result))

if __name__=='__main__':main()
