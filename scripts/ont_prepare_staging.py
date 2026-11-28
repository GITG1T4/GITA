"""Provision ONLY a private local staging database/bundle. No Aren/prod URL accepted."""
import json,secrets,subprocess,os
from pathlib import Path
from urllib.parse import quote
import psycopg
from psycopg import sql
from werkzeug.security import generate_password_hash
from scripts.ont_pg_tests import local_config


def prepare():
    cfg=local_config('artifacts/pg_local/test_connection.json')
    directory=Path('artifacts/ont_phase4_staging').resolve()
    directory.mkdir(mode=0o700,exist_ok=True)
    config=directory/'config.json'
    if config.exists():raise ValueError('STAGING_BUNDLE_EXISTS_NO_OVERWRITE')
    name='ont_staging_'+secrets.token_hex(6)
    admin=dict(cfg,dbname='postgres')
    with psycopg.connect(**admin,autocommit=True) as conn:
        conn.execute(sql.SQL('create database {}').format(sql.Identifier(name)))
    cfg['dbname']=name
    with psycopg.connect(**cfg) as conn:
        conn.execute('create schema bot_sa')
        for migration in ('032_ont_mission_control.sql','033_ont_upload_audit_index.sql','034_ont_staging_queue.sql'):
            conn.execute((Path('migrations/ont_staging')/migration).read_text())
    password=secrets.token_urlsafe(32)
    env={'ONT_ENVIRONMENT':'staging','ONT_ENABLED':'false','ONT_PORTAL_ENABLED':'false',
         'ONT_DASHBOARD_ENABLED':'false','ONT_QUEUE_API_ENABLED':'false','ONT_ASYNC_IMPORTS':'false',
         'ONT_IMPORT_WORKER_ENABLED':'false','ONT_STAGING_RUNTIME_APPROVED':'false',
         'ONT_TACTICAL_ENABLED':'false','ONT_REPORTS_ENABLED':'false','ONT_SEND_ENABLED':'false',
         'ONT_PII_ACCESS_REVIEWED':'false','ONT_STAGING_DATABASE_URL':
          f"postgresql://{quote(cfg['user'])}:{quote(cfg['password'])}@127.0.0.1:55438/{name}",
         'ONT_PRIVATE_ROOT':str(directory/'ont_mission'),'ONT_STAGING_SESSION_SECRET':secrets.token_urlsafe(48),
         'ONT_STAGING_USERS_JSON':json.dumps({'staging-reviewer':{'actor':4001,'password_hash':generate_password_hash(password)}}),
         'ONT_SERVICE_KEYS_JSON':json.dumps({kind:secrets.token_urlsafe(48) for kind in
             ('tsel.import','tactical.fetch','report.progress','exceptions.scan')})}
    config.write_text(json.dumps(env,indent=2));config.chmod(0o600)
    login=directory/'local_login.json';login.write_text(json.dumps({'username':'staging-reviewer','password':password}));login.chmod(0o600)
    if os.name=='nt':
        user=subprocess.run(['whoami'],capture_output=True,text=True,check=True).stdout.strip()
        subprocess.run(['icacls',str(directory),'/inheritance:r','/grant:r',user+':(OI)(CI)F'],stdout=subprocess.DEVNULL,check=True)
        subprocess.run(['icacls',str(directory),'/inheritance:r','/grant:r',user+':F','/T','/Q'],stdout=subprocess.DEVNULL,check=True)
        subprocess.run(['icacls',str(directory),'/grant:r',user+':(OI)(CI)F','/Q'],stdout=subprocess.DEVNULL,check=True)
    print(json.dumps({'state':'LOCAL_STAGING_PREPARED_OFF','database':name,'config_path':str(config),
                      'production_changes':False,'secrets_printed':False}))

if __name__=='__main__':prepare()
