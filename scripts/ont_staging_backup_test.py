"""LOCAL staging backup/restore drill; no production URL, tables, files or services."""
import hashlib,json,os,secrets,subprocess
from pathlib import Path
from urllib.parse import urlparse,unquote
import psycopg
from psycopg import sql


def fingerprint(connection):
    result={}
    for table in ('ont_wo_current','ont_tsel_call_events','ont_dispatch','ont_import_jobs','ont_job_queue',
                  'ont_wo_snapshots','ont_qc_reviews','ont_notification_outbox','ont_audit_events',
                  'ont_service_nonces','ont_progress_history'):
        rows=connection.execute(sql.SQL('select row_to_json(t) from bot_sa.{} t').format(sql.Identifier(table))).fetchall()
        values=sorted(json.dumps(r[0],sort_keys=True,default=str) for r in rows)
        result[table]={'count':len(rows),'sha256':hashlib.sha256(json.dumps(values).encode()).hexdigest()}
    return result


def main():
    directory=Path('artifacts/ont_phase4_staging').resolve()
    env=json.loads((directory/'config.json').read_text());url=urlparse(env['ONT_STAGING_DATABASE_URL'])
    if url.hostname!='127.0.0.1' or url.port!=55438 or not url.path.startswith('/ont_staging_'):
        raise ValueError('LOCAL_STAGING_ONLY')
    if os.name=='nt':
        user=subprocess.run(['whoami'],capture_output=True,text=True,check=True).stdout.strip()
        subprocess.run(['icacls',str(directory),'/grant:r',user+':(OI)(CI)F','/Q'],stdout=subprocess.DEVNULL,check=True)
    cfg=dict(host=url.hostname,port=url.port,user=unquote(url.username),password=unquote(url.password),dbname=url.path[1:])
    child=os.environ.copy();child.update(PGHOST=cfg['host'],PGPORT=str(cfg['port']),PGUSER=cfg['user'],PGPASSWORD=cfg['password'],PGDATABASE=cfg['dbname'])
    backup=directory/('backup-'+secrets.token_hex(6)+'.dump')
    binary=Path('artifacts/pg_local/pgsql/bin').resolve()
    with psycopg.connect(**cfg) as conn:before=fingerprint(conn)
    subprocess.run([str(binary/'pg_dump.exe'),'-Fc','--no-owner','--no-acl','-f',str(backup)],env=child,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=60,check=True)
    backup.chmod(0o600)
    restore='ont_staging_restore_'+secrets.token_hex(6)
    with psycopg.connect(**dict(cfg,dbname='postgres'),autocommit=True) as conn:
        conn.execute(sql.SQL('create database {}').format(sql.Identifier(restore)))
    child['PGDATABASE']=restore
    subprocess.run([str(binary/'pg_restore.exe'),'--no-owner','--no-acl','--exit-on-error','-d',restore,str(backup)],env=child,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=60,check=True)
    with psycopg.connect(**dict(cfg,dbname=restore)) as conn:after=fingerprint(conn)
    if before!=after:raise ValueError('STAGING_RESTORE_FINGERPRINT_MISMATCH')
    result={'mode':'LOCAL_STAGING_BACKUP_RESTORE','verified':True,'tables':before,'backup_bytes':backup.stat().st_size,
            'backup_sha256':hashlib.sha256(backup.read_bytes()).hexdigest(),'restore_database':restore,
            'production_changes':False,'customer_values_logged':False}
    Path('artifacts/ont_phase4_backup_result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

if __name__=='__main__':main()
