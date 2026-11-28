"""Real XLSX -> private portal -> LOCAL PostgreSQL only. Aggregate output only."""
import argparse,hashlib,json,time
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime
import psycopg
from flask import Flask
from scripts.ont_pg_tests import new_database
from scripts.ont_dashboard_audit import connect
from ont_mission.repository import Repository
from ont_mission.upload_portal import blueprint,PortalSettings,existing_web_authorizer
from ont_mission.tsel import TZ,XLSX_MIME


def fingerprint(conn,table):
    # Used internally to assert exact conservation; never emit row content.
    rows=conn.execute(f'select row_to_json(t) from bot_sa.{table} t order by no_internet').fetchall()
    return hashlib.sha256(json.dumps(rows,sort_keys=True,default=str).encode()).hexdigest()


def main():
    p=argparse.ArgumentParser();p.add_argument('file');p.add_argument('--google-config-root',required=True)
    p.add_argument('--local-config',default='artifacts/pg_local/test_connection.json');args=p.parse_args();started=time.monotonic()
    cfg=new_database(args.local_config)
    with psycopg.connect(**cfg) as conn:
        conn.execute('create schema bot_sa');conn.execute(Path('migrations/ont_staging/032_ont_mission_control.sql').read_text())
    repo=Repository(lambda:psycopg.connect(**cfg))
    # A read-only snapshot clone. Timestamp below is LOCAL test-copy time, not a Tactical business timestamp.
    rows=connect(args.google_config_root).worksheet('DATA BRANCH').get('A6:D5005')
    copied_at=datetime.now(TZ).isoformat()
    master=[dict(no_internet=str(r[0]),sto=str(r[2]),status=str(r[3]).strip().lower(),source_updated_at=copied_at)
            for r in rows if len(r)>=4 and r[0]]
    master_hash=hashlib.sha256(json.dumps(master,sort_keys=True).encode()).hexdigest()
    repo.commit_tactical(master_hash,master,99)
    with psycopg.connect(**cfg) as conn:
        # Synthetic manual allocation is deliberately present during the real-file import.
        conn.execute('insert into bot_sa.ont_dispatch(no_internet,technician,note,confirmed) values(%s,%s,%s,true)',
                     (master[0]['no_internet'],'Synthetic TL allocation','Must remain unchanged'))
    with psycopg.connect(**cfg) as conn:before_current=fingerprint(conn,'ont_wo_current');before_manual=fingerprint(conn,'ont_dispatch')
    with TemporaryDirectory() as temporary:
        app=Flask(__name__,template_folder=str(Path('templates').resolve()));app.secret_key='local-realfile-integration-only'
        settings=PortalSettings(True,True,Path(temporary)/'ont_mission',allow_insecure_local=True)
        app.register_blueprint(blueprint(repo,settings,existing_web_authorizer({'staging-uploader':99})))
        client=app.test_client()
        assert client.get('/ont/upload').status_code==403
        with client.session_transaction() as state:state.update(web_authenticated=True,web_username='staging-uploader')
        assert client.get('/ont/upload').status_code==200
        with client.session_transaction() as state:csrf=state['ont_upload_csrf']
        receipts=[]
        for _ in range(2):
            with Path(args.file).open('rb') as source:
                response=client.post('/ont/upload',data={'file':(source,'source.xlsx',XLSX_MIME)},headers={'X-ONT-CSRF':csrf})
            if response.status_code!=200:raise RuntimeError('PORTAL_STAGING_FAILED_'+str(response.status_code)+'_'+str(response.json.get('error','UNKNOWN')))
            receipts.append(response.json)
        assert receipts[0]['job_id']==receipts[1]['job_id'] and receipts[1]['duplicate']
        assert not list(settings.private_root.glob('portal-*'))
    with psycopg.connect(**cfg) as conn:
        assert before_current==fingerprint(conn,'ont_wo_current');assert before_manual==fingerprint(conn,'ont_dispatch')
        event_count=conn.execute('select count(*) from bot_sa.ont_tsel_call_events').fetchone()[0]
        audit_count=conn.execute('select count(*) from bot_sa.ont_audit_events').fetchone()[0]
    output=dict(mode='REAL_XLSX_LOCAL_POSTGRESQL_PORTAL',bytes=Path(args.file).stat().st_size,master_count=len(master),
                matched_events=event_count,stats=receipts[0]['stats'],same_file_idempotent=True,tactical_unchanged=True,
                manual_tl_unchanged=True,temp_removed=True,audit_events=audit_count,elapsed_seconds=round(time.monotonic()-started,2),
                source_time_semantics='Local test-copy timestamp only; not a Tactical business event')
    Path('artifacts/ont_realfile_staging_result.json').write_text(json.dumps(output,indent=2),encoding='utf-8')
    print(json.dumps(output))

if __name__=='__main__':main()
