"""Real PostgreSQL tests guarded to disposable local databases only."""
import hashlib,io,os,secrets,unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse
from datetime import datetime
import psycopg
from flask import Flask
from ont_mission.repository import Repository
from ont_mission.tsel import Parsed,TZ,XLSX_MIME
from ont_mission.upload_portal import blueprint,PortalSettings,existing_web_authorizer
from tests.test_ont_mission import xlsx


@unittest.skipUnless(os.getenv('ONT_TEST_DATABASE_URL'),'Dedicated local PostgreSQL not provided')
class PostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url=os.environ['ONT_TEST_DATABASE_URL'];parts=urlparse(cls.url)
        if parts.hostname!='127.0.0.1' or parts.port!=55438 or not parts.path.startswith('/ont_test_'):
            raise ValueError('LOCAL_POSTGRESQL_ONLY')
        with psycopg.connect(cls.url) as conn:
            conn.execute('create schema if not exists bot_sa')
            conn.execute(Path('migrations/ont_staging/032_ont_mission_control.sql').read_text())
            conn.execute(Path('migrations/ont_staging/033_ont_upload_audit_index.sql').read_text())
            conn.execute(Path('migrations/ont_staging/033_ont_upload_audit_index.sql').read_text())
        cls.repo=Repository(lambda:psycopg.connect(cls.url))
        cls.repo.commit_tactical('f'*64,[dict(no_internet='001234567890',sto='PLK',status='open',source_updated_at='2026-11-01T01:00:00+07:00'),
                                          dict(no_internet='162400000002',sto='KKP',status='assign',source_updated_at='2026-11-01T01:00:00+07:00')],1)

    def parsed(self,stamp='2026-11-02T10:00:00+07:00',result='Berminat',key='001234567890'):
        event=dict(no_internet=key,event_key=hashlib.sha256((stamp+result+key).encode()).hexdigest(),
                   source_updated_at=stamp,result=result,anomaly=False,payload={'note':'synthetic'})
        return Parsed(secrets.token_hex(32),[event],{'matched_events':1})

    def test_atomic_failure_leaves_no_job_or_event(self):
        parsed=self.parsed();bad=self.parsed(key='999999999999').events[0];parsed.events.append(bad)
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):self.repo.commit_tsel(parsed,101)
        with psycopg.connect(self.url) as conn:
            self.assertEqual(conn.execute('select count(*) from bot_sa.ont_import_jobs where file_sha256=%s',(parsed.file_sha256,)).fetchone()[0],0)

    def test_concurrent_duplicate_only_one_job(self):
        parsed=self.parsed(stamp='2026-11-03T10:00:00+07:00')
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:self.repo.commit_tsel(parsed,102),range(2)))
        self.assertEqual(sum(not r['duplicate'] for r in results),1);self.assertEqual(len({r['job_id'] for r in results}),1)

    def test_older_call_does_not_override_current_or_manual(self):
        new=self.parsed(stamp='2026-11-05T10:00:00+07:00',result='Tidak Berminat');self.repo.commit_tsel(new,103)
        with psycopg.connect(self.url) as conn:
            conn.execute("insert into bot_sa.ont_dispatch(no_internet,technician,confirmed,note) values('001234567890','Synthetic TL',true,'Do not overwrite') on conflict(no_internet) do nothing")
            before=conn.execute("select status,source_updated_at,version from bot_sa.ont_wo_current where no_internet='001234567890'").fetchone()
            manual=conn.execute("select * from bot_sa.ont_dispatch where no_internet='001234567890'").fetchone()
        old=self.parsed(stamp='2026-11-04T10:00:00+07:00');self.repo.commit_tsel(old,103)
        row=next(r for r in self.repo.snapshot() if r['no_internet']=='001234567890');self.assertEqual(row['result'],'Tidak Berminat')
        with psycopg.connect(self.url) as conn:
            self.assertEqual(conn.execute("select status,source_updated_at,version from bot_sa.ont_wo_current where no_internet='001234567890'").fetchone(),before)
            self.assertEqual(conn.execute("select * from bot_sa.ont_dispatch where no_internet='001234567890'").fetchone(),manual)

    def test_same_timestamp_conflict_is_atomic(self):
        self.repo.commit_tsel(self.parsed(stamp='2026-11-06T10:00:00+07:00'),104)
        bad=self.parsed(stamp='2026-11-06T10:00:00+07:00',result='Tidak Berminat')
        with self.assertRaisesRegex(ValueError,'SAME_TIME_CONFLICT'):self.repo.commit_tsel(bad,104)
        with psycopg.connect(self.url) as conn:self.assertIsNone(conn.execute('select id from bot_sa.ont_import_jobs where file_sha256=%s',(bad.file_sha256,)).fetchone())

    def test_soft_rollback_restores_previous_call(self):
        first=self.repo.commit_tsel(self.parsed(stamp='2026-11-07T10:00:00+07:00',key='162400000002'),105)
        second=self.repo.commit_tsel(self.parsed(stamp='2026-11-08T10:00:00+07:00',result='Tidak Berminat',key='162400000002'),105)
        self.repo.rollback_tsel(second['job_id'],105)
        self.assertEqual(next(r for r in self.repo.snapshot() if r['no_internet']=='162400000002')['result'],'Berminat')

    def test_portal_auth_csrf_size_and_commit(self):
        with TemporaryDirectory() as temporary:
            app=Flask(__name__,template_folder=str(Path('templates').resolve()));app.secret_key='synthetic-test-only'
            settings=PortalSettings(True,True,Path(temporary)/'ont_mission',max_file_bytes=1024*1024,max_attempts=3,allow_insecure_local=True)
            app.register_blueprint(blueprint(self.repo,settings,existing_web_authorizer({'test-admin':106})))
            client=app.test_client();self.assertEqual(client.get('/ont/upload').status_code,403)
            with client.session_transaction() as state:state.update(web_authenticated=True,web_username='test-admin')
            self.assertEqual(client.get('/ont/upload').status_code,200)
            with client.session_transaction() as state:token=state['ont_upload_csrf']
            self.assertEqual(client.post('/ont/upload').status_code,403)
            self.assertEqual(client.post('/ont/upload',headers={'X-ONT-CSRF':token,'Origin':'https://other.invalid'}).status_code,403)
            path=Path(temporary)/'fixture.xlsx';xlsx(path,calls=[['001234567890','Contacted','Setuju','2026-11-09 10:00:00']])
            response=client.post('/ont/upload',data={'file':(io.BytesIO(path.read_bytes()),'fixture.xlsx',XLSX_MIME)},headers={'X-ONT-CSRF':token})
            self.assertEqual(response.status_code,200,response.json);self.assertEqual(response.json['state'],'COMMITTED')
            self.assertFalse(list(settings.private_root.glob('portal-*')))
            too_big=client.post('/ont/upload',data={'file':(io.BytesIO(b'a'*(1024*1024+1)),'large.xlsx',XLSX_MIME)},headers={'X-ONT-CSRF':token})
            self.assertEqual(too_big.status_code,413)

    def test_portal_off_has_no_db_access(self):
        from unittest.mock import MagicMock
        repo=MagicMock();app=Flask(__name__);app.secret_key='test'
        app.register_blueprint(blueprint(repo,PortalSettings(),lambda _:1))
        self.assertEqual(app.test_client().get('/ont/upload').status_code,404);repo.master.assert_not_called()
    def test_audit_rate_limit_serialized_and_indexed(self):
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:self.repo.reserve_upload_attempt(111,1),range(2)))
        self.assertEqual(sorted(results),[False,True])
        with psycopg.connect(self.url) as conn:
            self.assertIsNotNone(conn.execute("select indexname from pg_indexes where schemaname='bot_sa' and indexname='ont_upload_attempt_actor_time_idx'").fetchone())
