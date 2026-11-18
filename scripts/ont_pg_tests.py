"""Start no services, use no production env. Requires an already-running local test cluster."""
import argparse,json,os,secrets,subprocess,sys
from pathlib import Path
from urllib.parse import quote
import psycopg
from psycopg import sql


def local_config(path):
    cfg=json.loads(Path(path).read_text())
    if cfg.get('host')!='127.0.0.1' or cfg.get('port')!=55438 or cfg.get('user')!='ont_staging':
        raise ValueError('DEDICATED_LOCAL_CLUSTER_REQUIRED')
    return cfg


def new_database(path):
    cfg=local_config(path);cfg['dbname']='postgres'
    name='ont_test_'+secrets.token_hex(6)
    with psycopg.connect(**cfg,autocommit=True) as conn:conn.execute(sql.SQL('create database {}').format(sql.Identifier(name)))
    cfg['dbname']=name
    return cfg


def main():
    p=argparse.ArgumentParser();p.add_argument('--local-config',default='artifacts/pg_local/test_connection.json');p.add_argument('--all',action='store_true');args=p.parse_args()
    cfg=new_database(args.local_config)
    uri=f"postgresql://{quote(cfg['user'])}:{quote(cfg['password'])}@127.0.0.1:55438/{cfg['dbname']}"
    env=os.environ.copy();env['ONT_TEST_DATABASE_URL']=uri
    if args.all:
        # Dedicated local loopback cluster only. Never change production SSL settings.
        env.update(DATABASE_URL=uri,DB_SSLMODE='disable',RUN_NOTIFICATION_SQL_TEST='1',RUN_RELEASE_SQL_TEST='1',RUN_FFG_DAILY_SQL_TEST='1',
                   ONT_ENABLED='false',ONT_PORTAL_ENABLED='false',ONT_TACTICAL_ENABLED='false',ONT_REPORTS_ENABLED='false',TELEGRAM_BOT_TOKEN='',BOT_TOKEN='')
        env['PYTHONPATH']=str(Path('artifacts/ont_test_deps').resolve())+os.pathsep+str(Path('.').resolve())
        with Path('artifacts/ont_phase2_pytest_all.log').open('w',encoding='utf-8') as log:
            result=subprocess.run([sys.executable,'-m','pytest','tests','-q','-rs'],env=env,stdout=log,stderr=log)
        lines=Path('artifacts/ont_phase2_pytest_all.log').read_text(encoding='utf-8').splitlines()
        print(json.dumps({'summary':lines[-1:]}))
    else:
        result=subprocess.run([sys.executable,'-m','unittest','tests.test_ont_pg_integration','tests.test_ont_pg_extended','-v'],env=env)
    # Only opaque local test DB name, no credential URL or customer data.
    print(json.dumps({'mode':'LOCAL_POSTGRESQL_STAGING','database':cfg['dbname'],'return_code':result.returncode}))
    return result.returncode

if __name__=='__main__':raise SystemExit(main())
