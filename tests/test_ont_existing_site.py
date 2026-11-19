"""Existing-site composition: same login/store, isolated ONT routes and worker."""
import io,json,os,secrets,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse
from unittest.mock import Mock,patch
from flask import Flask,render_template
from ont_mission.integration import install
from ont_mission.existing_worker import create_worker
from ont_mission.repository import Repository
from tests.test_ont_mission import xlsx
from ont_mission.tsel import XLSX_MIME


class ExistingConfigTests(unittest.TestCase):
    def app(self):
        app=Flask(__name__,template_folder='../templates');app.secret_key='synthetic-session'
        app.add_url_rule('/','dashboard',lambda:render_template('ont_site_navigation.html'))
        return app

    def env(self):return {'ONT_ENVIRONMENT':'existing','ONT_ENABLED':'true','ONT_DASHBOARD_ENABLED':'true',
        'ONT_PORTAL_ENABLED':'true','ONT_ASYNC_IMPORTS':'true','ONT_PII_ACCESS_REVIEWED':'true',
        'ONT_WEB_ACTORS_JSON':'{"reviewer":7}'}

    def test_off_preserves_existing_routes_and_menu_without_db_access(self):
        app=self.app();store=Mock();before=list(app.url_map.iter_rules())
        self.assertFalse(install(app,store,{'ONT_ENABLED':'false','ONT_WEB_ACTORS_JSON':'bad'}))
        self.assertEqual(before,list(app.url_map.iter_rules()))
        self.assertNotIn('ONT Mission',app.test_client().get('/').text)
        store._connect.assert_not_called();self.assertIsNone(create_worker(store,{}))

    def test_existing_portal_cannot_enable_synchronous_excel_processing(self):
        env=self.env();env['ONT_ASYNC_IMPORTS']='false';app=self.app();before=list(app.url_map.iter_rules())
        with self.assertRaisesRegex(ValueError,'ASYNC_UPLOAD_REQUIRED'):install(app,Mock(),env)
        self.assertEqual(before,list(app.url_map.iter_rules()))

    def test_bad_service_keys_leave_no_partially_registered_portal(self):
        env=self.env();env.update(ONT_QUEUE_API_ENABLED='true',ONT_SERVICE_KEYS_JSON='{}')
        app=self.app();before=list(app.url_map.iter_rules())
        with self.assertRaisesRegex(ValueError,'SCOPED_SERVICE_KEYS'):install(app,Mock(),env)
        self.assertEqual(before,list(app.url_map.iter_rules()))

    def test_same_login_allowlist_menu_and_missing_tables_are_safe(self):
        app=self.app();store=Mock();install(app,store,self.env());client=app.test_client()
        self.assertNotIn('ONT Mission',client.get('/').text)
        self.assertEqual(client.get('/ont-control-center',base_url='https://localhost').status_code,403)
        with client.session_transaction() as s:s.update(web_authenticated=True,web_username='other')
        self.assertNotIn('ONT Mission',client.get('/').text)
        with client.session_transaction() as s:s['web_username']='reviewer'
        self.assertIn('ONT Mission Control',client.get('/').text)
        with patch('ont_mission.repository.Repository.snapshot',side_effect=RuntimeError('sensitive connection detail')):
            response=client.get('/ont-control-center',base_url='https://localhost')
        self.assertEqual(response.status_code,503);self.assertNotIn('sensitive',response.text)
        self.assertIn('no-store',response.headers['Cache-Control'])

    def test_empty_master_is_not_presented_as_operational_zero(self):
        app=self.app();install(app,Mock(),self.env());client=app.test_client()
        with client.session_transaction() as s:s.update(web_authenticated=True,web_username='reviewer')
        with patch('ont_mission.repository.Repository.snapshot',return_value=[]):
            page=client.get('/ont-control-center',base_url='https://localhost')
        self.assertEqual(page.status_code,200)
        self.assertIn('Master ONT belum diimpor',page.text)

    def test_only_hmac_endpoint_exempt_from_existing_login(self):
        env=self.env();env.update(ONT_QUEUE_API_ENABLED='true',ONT_SERVICE_KEYS_JSON=json.dumps(
            {k:secrets.token_urlsafe(40) for k in ('tactical.fetch','tsel.import','report.progress','exceptions.scan')}))
        app=self.app();store=Mock();install(app,store,env)
        self.assertEqual(app.extensions['ont_existing_integration']['public_endpoints'],{'ont_service_queue.submit'})
        response=app.test_client().post('/api/ont/jobs',base_url='https://localhost',json={'kind':'report.progress'})
        self.assertEqual(response.status_code,403);store._connect.assert_not_called()

    def test_live_overlay_preserves_original_code_and_fails_closed(self):
        from scripts.ont_existing_bundle import patch_web,patch_navigation,HOOK
        source="import os\napp=None\npostgres_store=None\nWEB_PUBLIC_ENDPOINTS=set()\nif __name__ == '__main__':\n    pass\n"
        self.assertEqual(patch_web(source).replace(HOOK,''),source)
        html='<nav class="nav unified-sidebar-nav">original menu</nav>'
        self.assertEqual(patch_navigation(html).replace("\n{% include 'ont_site_navigation.html' %}",''),html)
        with self.assertRaises(ValueError):patch_web(patch_web(source))
        app=Mock();store=Mock();public={'login'}
        with patch.dict('sys.modules',{'ont_mission.integration':None}):
            exec(HOOK,{'app':app,'postgres_store':store,'os':Mock(),'WEB_PUBLIC_ENDPOINTS':public})
        app.logger.warning.assert_called_once();store._connect.assert_not_called()
        self.assertEqual(public,{'login'})


@unittest.skipUnless(os.getenv('ONT_TEST_DATABASE_URL'),'Dedicated local PostgreSQL required')
class ExistingDatabaseTests(unittest.TestCase):
    def test_same_store_async_import_history_and_legacy_data_conservation(self):
        import psycopg
        url=os.environ['ONT_TEST_DATABASE_URL'];p=urlparse(url)
        if p.hostname!='127.0.0.1' or p.port!=55438 or not p.path.startswith('/ont_test_'):raise ValueError('LOCAL_ONLY')
        with psycopg.connect(url) as conn:
            conn.execute('create schema if not exists bot_sa')
            for f in sorted(Path('migrations/ont_staging').glob('*.sql')):conn.execute(f.read_text())
            conn.execute('create table if not exists public.legacy_ont_test_sentinel(id int primary key,value text)')
            conn.execute("insert into public.legacy_ont_test_sentinel values(1,'unchanged') on conflict do nothing")
        store=Mock();store._connect.side_effect=lambda:psycopg.connect(url)
        repo=Repository(store._connect)
        key='001234567899'
        repo.commit_tactical(secrets.token_hex(32),[dict(no_internet=key,sto='PLK',status='open',source_updated_at='2026-11-01T01:00:00+07:00')],7)
        with TemporaryDirectory() as folder:
            root=Path(folder)/'ont_mission'
            env=ExistingConfigTests().env();env.update(ONT_PRIVATE_ROOT=str(root),ONT_IMPORT_WORKER_ENABLED='true',ONT_HISTORY_ENABLED='true')
            app=Flask(__name__,template_folder='../templates');app.secret_key='synthetic-session'
            app.add_url_rule('/','dashboard',lambda:'Legacy website intact')
            install(app,store,env);client=app.test_client()
            with client.session_transaction() as s:s.update(web_authenticated=True,web_username='reviewer')
            self.assertEqual(client.get('/ont/upload',base_url='https://localhost').status_code,200)
            with client.session_transaction() as s:csrf=s['ont_upload_csrf']
            path=Path(folder)/'synthetic.xlsx'
            xlsx(path,references=[[key,'0800000000','Synthetic']],calls=[[key,'Contacted','Setuju','2026-11-18 10:00:00']])
            with path.open('rb') as source:
                receipt=client.post('/ont/upload',base_url='https://localhost',headers={'X-ONT-CSRF':csrf},data={'file':(source,'source.xlsx',XLSX_MIME)})
            self.assertEqual(receipt.status_code,202)
            self.assertEqual(create_worker(store,env).run_one()['state'],'COMMITTED')
            from ont_mission.dashboard_data import record_observation
            record_observation(repo,sa='Palangkaraya',sto='PLK')
            page=client.get('/ont-control-center?sa=Palangkaraya&sto=PLK',base_url='https://localhost')
            self.assertEqual(page.status_code,200);self.assertIn('Histori observasi',page.text)
            self.assertIn('Kembali ke website SA',page.text);self.assertIn('/ont/upload',page.text)
            self.assertEqual(client.get('/').text,'Legacy website intact')
        with psycopg.connect(url) as conn:
            self.assertEqual(conn.execute('select value from public.legacy_ont_test_sentinel where id=1').fetchone()[0],'unchanged')
