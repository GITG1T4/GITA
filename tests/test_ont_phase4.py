"""Staging integration tests: local DB only, synthetic files and fake Telegram transport."""
import asyncio,hashlib,hmac,io,json,os,re,secrets,time,unittest
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse
from unittest.mock import Mock,AsyncMock,patch
from uuid import uuid4
import psycopg
from werkzeug.security import generate_password_hash
from ont_mission.staging_app import create_app,validate_database_url
from ont_mission.repository import Repository
from ont_mission.job_queue import WorkQueue
from ont_mission.import_worker import ImportWorker
from ont_mission.config import Settings
from ont_mission.delivery import DeliverySettings,deliver_one
from ont_mission.dashboard_data import update_manual,record_observation,history
from ont_mission.tsel import XLSX_MIME
from ont_mission.drive_source import DriveSourceAdapter
from ont_mission.private_files import stage_file
from ont_mission.staging_worker import create_worker
from tests.test_ont_mission import xlsx


class OffTests(unittest.TestCase):
    def test_ont_migrations_are_outside_legacy_auto_discovery(self):
        legacy={p.name for root in (Path('migrations'),Path('migrations/supabase')) for p in root.glob('*.sql')}
        ont={p.name for p in Path('migrations/ont_staging').glob('*.sql')}
        self.assertEqual(len(ont),3);self.assertFalse(legacy & ont)

    def test_standalone_off_ignores_production_env_and_invalid_unused_values(self):
        connect=Mock();app=create_app({'DATABASE_URL':'do-not-use','ONT_STAGING_USERS_JSON':'broken'},connect=connect)
        self.assertEqual(app.test_client().get('/health').json['state'],'DISABLED')
        self.assertEqual(app.test_client().get('/ont/upload').status_code,404)
        connect.assert_not_called()

    def test_production_database_name_rejected(self):
        for url in ['postgresql://user@localhost/production','', 'sqlite:///ont_staging_test']:
            with self.assertRaises(ValueError):validate_database_url(url)
        with self.assertRaisesRegex(ValueError,'TLS_REQUIRED'):
            validate_database_url('postgresql://user@db.invalid/telkomak_ont_staging')
        self.assertEqual(validate_database_url('postgresql://user@db.invalid/telkomak_ont_staging?sslmode=verify-full'),
                         'postgresql://user@db.invalid/telkomak_ont_staging?sslmode=verify-full')

    def test_staging_repository_never_falls_back_to_production(self):
        from ont_mission.runtime_repository import select_repository
        existing=Mock()
        with self.assertRaises(ValueError):select_repository(existing,{'ONT_ENVIRONMENT':'staging'})
        selected=select_repository(existing,{'ONT_ENVIRONMENT':'staging','ONT_STAGING_DATABASE_URL':
                                           'postgresql://synthetic@127.0.0.1:55438/ont_test_routing'})
        self.assertIsNot(selected,existing)
        existing.connect.assert_not_called()

    def test_delivery_off_has_no_db_or_transport_side_effect(self):
        repo=Mock();bot=Mock()
        self.assertEqual(asyncio.run(deliver_one(repo,bot,DeliverySettings())),{'state':'DISABLED'})
        repo.transaction.assert_not_called();bot.send_message.assert_not_called()

    def test_worker_off_and_ambiguous_enqueue_preserves_source(self):
        self.assertIsNone(create_worker({'ONT_STAGING_DATABASE_URL':'production-do-not-use'}))
        with TemporaryDirectory() as folder:
            root=Path(folder)/'ont_mission';path=Path(folder)/'fixture.xlsx';xlsx(path)
            queue=Mock();queue.enqueue.side_effect=OSError('synthetic unknown commit outcome')
            with self.assertRaises(OSError):stage_file(path,root,4001,queue)
            self.assertEqual(len(list((root/'pending').glob('*.xlsx'))),1)

    def test_drive_refuses_public_and_moved_sources(self):
        gateway=Mock();adapter=DriveSourceAdapter(gateway,'restricted-inbox','archive',access_reviewed=True)
        gateway.metadata.return_value={'parents':['restricted-inbox'],'mimeType':XLSX_MIME,'size':'20',
                                       'permissions':[{'type':'anyone'}],'version':'1'}
        with TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):adapter.fetch('synthetic-id',Path(folder))
        gateway.chunks.assert_not_called();gateway.move.assert_not_called()

    def test_bot_small_upload_queues_without_parsing_in_bot(self):
        from ont_mission.bot_adapter import register,WAIT_DOCUMENT
        from telegram.ext import ApplicationHandlerStop
        with TemporaryDirectory() as folder:
            root=Path(folder)/'ont_mission';source=Path(folder)/'source.xlsx';xlsx(source)
            app=Mock();repo=Mock();queue=Mock()
            queue.enqueue.return_value={'job_id':1,'state':'PENDING','duplicate':False}
            cfg=Settings(enabled=True,access_reviewed=True,allowed_users=frozenset({7}),private_root=root,async_imports=True)
            register(app,repo,lambda update:True,cfg)
            handler=app.add_handler.call_args_list[0].args[0]
            update=Mock();update.effective_user.id=7;update.effective_chat.type='private'
            update.effective_message.reply_text=AsyncMock()
            doc=update.effective_message.document;doc.file_size=source.stat().st_size
            doc.file_name='source.xlsx';doc.mime_type=XLSX_MIME
            async def copy(custom_path):Path(custom_path).write_bytes(source.read_bytes())
            file=Mock();file.download_to_drive=AsyncMock(side_effect=copy);doc.get_file=AsyncMock(return_value=file)
            with patch('ont_mission.job_queue.WorkQueue',return_value=queue),patch('ont_mission.bot_adapter.parse') as parser:
                with self.assertRaises(ApplicationHandlerStop):asyncio.run(handler.states[WAIT_DOCUMENT][0].callback(update,Mock()))
            parser.assert_not_called();repo.master.assert_not_called();queue.enqueue.assert_called_once()
            update.effective_message.reply_text.assert_awaited_once()


@unittest.skipUnless(os.getenv('ONT_TEST_DATABASE_URL'),'Dedicated local PostgreSQL required')
class StagingIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url=os.environ['ONT_TEST_DATABASE_URL'];p=urlparse(cls.url)
        if p.hostname!='127.0.0.1' or p.port!=55438 or not p.path.startswith('/ont_test_'):
            raise ValueError('LOCAL_TEST_DATABASE_ONLY')
        with psycopg.connect(cls.url) as conn:
            conn.execute('create schema if not exists bot_sa')
            for f in ('032_ont_mission_control.sql','033_ont_upload_audit_index.sql','034_ont_staging_queue.sql','034_ont_staging_queue.sql'):
                conn.execute((Path('migrations/ont_staging')/f).read_text())
        cls.repo=Repository(lambda:psycopg.connect(cls.url));cls.queue=WorkQueue(cls.repo)
        cls.repo.commit_tactical(secrets.token_hex(32),[dict(no_internet='001234567890',sto='PLK',status='open',source_updated_at='2026-11-01T01:00:00+07:00')],4001)

    def setUp(self):
        # ONT-only synthetic queue data. Never touches any legacy table.
        with psycopg.connect(self.url) as c:
            c.execute('delete from bot_sa.ont_job_queue');c.execute('delete from bot_sa.ont_notification_outbox')
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'ont_mission'
        self.keys={k:secrets.token_urlsafe(40) for k in ('tactical.fetch','tsel.import','report.progress','exceptions.scan')}
        self.env={'ONT_ENABLED':'true','ONT_ENVIRONMENT':'staging','ONT_PII_ACCESS_REVIEWED':'true',
            'ONT_PORTAL_ENABLED':'true','ONT_DASHBOARD_ENABLED':'true','ONT_QUEUE_API_ENABLED':'true',
            'ONT_STAGING_DATABASE_URL':self.url,'ONT_PRIVATE_ROOT':str(self.root),
            'ONT_STAGING_SESSION_SECRET':secrets.token_urlsafe(40),'ONT_SERVICE_KEYS_JSON':json.dumps(self.keys),
            'ONT_STAGING_USERS_JSON':json.dumps({'reviewer':{'actor':4001,'password_hash':generate_password_hash('synthetic-pass')}})}
        self.app=create_app(self.env,connect=lambda:psycopg.connect(self.url));self.client=self.app.test_client()
        self.settings=Settings(enabled=True,access_reviewed=True,reports_enabled=True)

    def auth(self):
        response=self.client.get('/ont/staging/login',base_url='https://localhost')
        csrf=re.search('name="csrf" value="([^"]+)"',response.text).group(1)
        result=self.client.post('/ont/staging/login',base_url='https://localhost',data={'csrf':csrf,'username':'reviewer','password':'synthetic-pass'})
        self.assertEqual(result.status_code,200)

    def signed(self,kind,request_id=None,scope='Branch'):
        body=json.dumps({'kind':kind,'scope':scope,'request_id':request_id or uuid4().hex,
            **({'file_id':'SYNTHETIC_PRIVATE_FILE_ID'} if kind=='tsel.import' else {})}).encode()
        stamp=str(int(time.time()));nonce=str(uuid4())
        signature=hmac.new(self.keys[kind].encode(),'\n'.join(('POST','/api/ont/jobs',stamp,nonce,hashlib.sha256(body).hexdigest())).encode(),hashlib.sha256).hexdigest()
        return body,{'Content-Type':'application/json','X-ONT-Timestamp':stamp,'X-ONT-Nonce':nonce,'X-ONT-Signature':signature}

    def test_signed_api_nonce_dedupe_and_scopes(self):
        body,headers=self.signed('report.progress',request_id='same-execution')
        first=self.client.post('/api/ont/jobs',base_url='https://localhost',data=body,headers=headers)
        self.assertEqual(first.status_code,202)
        self.assertEqual(self.client.post('/api/ont/jobs',base_url='https://localhost',data=body,headers=headers).status_code,403)
        body,headers=self.signed('report.progress',request_id='same-execution')
        second=self.client.post('/api/ont/jobs',base_url='https://localhost',data=body,headers=headers)
        self.assertTrue(second.json['duplicate']);self.assertEqual(second.json['job_id'],first.json['job_id'])
        badbody=body+b' '
        self.assertEqual(self.client.post('/api/ont/jobs',base_url='https://localhost',data=badbody,headers=headers).status_code,403)

    def test_queue_concurrency_lease_and_crash_hold(self):
        self.queue.enqueue('exceptions.scan','concurrent','Branch',4001,{})
        with ThreadPoolExecutor(max_workers=2) as pool:claims=list(pool.map(lambda _:self.queue.claim(),range(2)))
        self.assertEqual(sum(c is not None for c in claims),1)
        job=next(c for c in claims if c)
        wrong=dict(job,lease='wrong')
        with self.assertRaises(ValueError):self.queue.finish(wrong,'COMMITTED',{})
        with psycopg.connect(self.url) as c:c.execute("update bot_sa.ont_job_queue set claimed_at=now()-interval '30 minutes' where id=%s",(job['id'],))
        self.assertEqual(self.queue.hold_stale(),1);self.assertIsNone(self.queue.claim())

    def test_async_upload_worker_dashboard_report_and_fake_sender(self):
        self.auth()
        self.client.get('/ont/upload',base_url='https://localhost')
        with self.client.session_transaction() as state:csrf=state['ont_upload_csrf']
        before=self.repo.snapshot()
        path=self.root.parent/'synthetic.xlsx';xlsx(path)
        with path.open('rb') as source:
            result=self.client.post('/ont/upload',base_url='https://localhost',headers={'X-ONT-CSRF':csrf},
                data={'file':(source,'source.xlsx',XLSX_MIME)},content_type='multipart/form-data')
        self.assertEqual(result.status_code,202)
        self.assertEqual(self.repo.snapshot(),before)  # HTTP transfer did not parse or update DB.
        job=result.json['job_id']
        with self.client.session_transaction() as s:s['web_username']='other'
        self.assertEqual(self.client.get('/ont/jobs/'+str(job),base_url='https://localhost').status_code,403)
        with self.client.session_transaction() as s:s['web_username']='reviewer'
        worker=ImportWorker(self.repo,self.queue,self.root,self.settings,enabled=True)
        self.assertEqual(worker.run_one()['state'],'COMMITTED')
        receipt=self.client.get('/ont/jobs/'+str(job),base_url='https://localhost')
        self.assertEqual(receipt.json['state'],'COMMITTED');self.assertEqual(list((self.root/'pending').glob('*.xlsx')),[])
        observation=record_observation(self.repo,sa='Palangkaraya',sto='PLK')
        self.assertEqual(observation['total'],observation['active']+observation['handled'])
        self.assertTrue(history(self.repo,'PLK'))
        page=self.client.get('/ont-control-center?sa=Palangkaraya&sto=PLK',base_url='https://localhost')
        self.assertEqual(page.status_code,200);self.assertEqual(page.text.count('class="panel"'),3)
        self.assertNotIn('001234567890',page.text)
        self.assertEqual(self.client.get('/ont-control-center?sa=Muara+Teweh&sto=PLK',base_url='https://localhost').status_code,400)
        self.queue.enqueue('report.progress','report-test','Branch',0,{})
        self.assertEqual(worker.run_one()['state'],'COMMITTED')
        bot=Mock();bot.send_message=AsyncMock(return_value=Mock(message_id=123))
        delivery=DeliverySettings(True,True,{'Branch':(-999,None)})
        self.assertEqual(asyncio.run(deliver_one(self.repo,bot,delivery))['state'],'SENT')
        self.assertEqual(asyncio.run(deliver_one(self.repo,bot,delivery))['state'],'IDLE')
        self.assertEqual(bot.send_message.await_count,1)
        self.assertNotIn('001234567890',bot.send_message.call_args.kwargs['text'])

    def test_delivery_ambiguous_failure_is_not_retried(self):
        from ont_mission.outbox import enqueue
        from ont_mission.reporting import summary
        enqueue(self.repo,summary(self.repo.snapshot()))
        bot=Mock();bot.send_message=AsyncMock(side_effect=TimeoutError())
        settings=DeliverySettings(True,True,{'Branch':(-999,None)})
        self.assertEqual(asyncio.run(deliver_one(self.repo,bot,settings))['state'],'UNCERTAIN')
        self.assertEqual(asyncio.run(deliver_one(self.repo,bot,settings))['state'],'IDLE')
        bot.send_message.assert_awaited_once()

    def test_manual_tl_edit_conflict_and_tsel_cannot_overwrite(self):
        with psycopg.connect(self.url) as c:
            row=c.execute("select version from bot_sa.ont_dispatch where no_internet='001234567890'").fetchone()
        old=row[0] if row else 0
        version=update_manual(self.repo,'001234567890',4001,expected_version=old,scheduled_at=None,technician='Synthetic TL',confirmed=True,note='manual')
        with self.assertRaisesRegex(ValueError,'VERSION_CONFLICT'):
            update_manual(self.repo,'001234567890',4001,expected_version=old,scheduled_at=None,technician='overwrite',confirmed=False,note='')
        self.assertGreater(version,old)

    def test_source_workflows_block_without_approved_adapters(self):
        for kind in ('tactical.fetch','tsel.import'):
            self.queue.enqueue(kind,uuid4().hex,'Branch',0,{'file_id':'SYNTHETIC_PRIVATE_FILE_ID'})
            worker=ImportWorker(self.repo,self.queue,self.root,self.settings,enabled=True)
            self.assertEqual(worker.run_one()['state'],'BLOCKED')

    def test_monitoring_is_authenticated_and_does_not_expose_source_data(self):
        self.assertEqual(self.client.get('/ont/staging/health',base_url='https://localhost').status_code,403)
        self.auth()
        response=self.client.get('/ont/staging/health',base_url='https://localhost')
        self.assertEqual(response.status_code,200)
        self.assertIn('queue',response.json);self.assertNotIn('001234567890',response.text)
        self.assertEqual(response.headers['Cache-Control'],'no-store')

    def test_actual_exported_n8n_code_to_queue_and_worker(self):
        for file in sorted(Path('workflows/ont').glob('*.json')):
            workflow=json.loads(file.read_text());code=next(n['parameters']['jsCode'] for n in workflow['nodes'] if n['type']=='n8n-nodes-base.code')
            # Synthetic keys only, actual exported JS. No n8n instance or HTTP network.
            env={'ONT_STAGING_RUNTIME_APPROVED':'true','ONT_ENVIRONMENT':'staging','ONT_API_BASE_URL':'https://localhost'}
            for kind,name in [('tactical.fetch','ONT_TACTICAL_QUEUE_HMAC_KEY'),('tsel.import','ONT_TSEL_QUEUE_HMAC_KEY'),
                              ('report.progress','ONT_REPORT_QUEUE_HMAC_KEY'),('exceptions.scan','ONT_EXCEPTION_QUEUE_HMAC_KEY')]:env[name]=self.keys[kind]
            harness="const fn=new Function('$env','$execution','$input','require',"+json.dumps(code)+");console.log(JSON.stringify(fn("+json.dumps(env)+",{id:"+json.dumps(uuid4().hex)+"},{first:()=>({json:{file_id:'SYNTHETIC_PRIVATE_FILE_ID'}})},require)[0].json));"
            signed=json.loads(subprocess.run(['node','-e',harness],capture_output=True,text=True,check=True).stdout)
            response=self.client.post('/api/ont/jobs',base_url='https://localhost',data=signed['body'],headers={
                'Content-Type':'application/json','X-ONT-Timestamp':signed['timestamp'],
                'X-ONT-Nonce':signed['nonce'],'X-ONT-Signature':signed['signature']})
            self.assertEqual(response.status_code,202)
            outcome=ImportWorker(self.repo,self.queue,self.root,self.settings,enabled=True).run_one()
            kind=json.loads(signed['body'])['kind']
            self.assertEqual(outcome['state'],'BLOCKED' if kind in {'tactical.fetch','tsel.import'} else 'COMMITTED')

    def test_drive_import_archives_only_after_committed_receipt(self):
        path=self.root.parent/'drive-fixture.xlsx';xlsx(path)
        gateway=Mock();gateway.metadata.return_value={'parents':['inbox'],'mimeType':XLSX_MIME,'size':str(path.stat().st_size),
             'permissions':[{'type':'user','role':'owner'}],'version':'1'}
        gateway.chunks.return_value=[path.read_bytes()]
        adapter=DriveSourceAdapter(gateway,'inbox','archive',access_reviewed=True)
        self.queue.enqueue('tsel.import','drive-test','Branch',0,{'file_id':'SYNTHETIC_PRIVATE_FILE_ID'})
        result=ImportWorker(self.repo,self.queue,self.root,self.settings,enabled=True,drive_adapter=adapter).run_one()
        self.assertEqual(result['state'],'COMMITTED')
        gateway.move.assert_called_once_with('SYNTHETIC_PRIVATE_FILE_ID','inbox','archive')
        gateway.move.reset_mock()
        with self.assertRaises(ValueError):adapter.archive_after_commit('synthetic','1',{'state':'FAILED'})
        gateway.move.assert_not_called()

    def test_bad_source_and_changed_request_id_do_not_overwrite_data(self):
        before=self.repo.snapshot()
        source=self.root.parent/'corrupt.xlsx';source.write_bytes(b'PK\x03\x04corrupt')
        job=stage_file(source,self.root,4001,self.queue)
        result=ImportWorker(self.repo,self.queue,self.root,self.settings,enabled=True).run_one()
        self.assertEqual(result['state'],'FAILED');self.assertEqual(self.repo.snapshot(),before)
        self.assertEqual(self.queue.receipt(job['job_id'],9999),None)
        self.queue.enqueue('exceptions.scan','same-id','Branch',0,{})
        with self.assertRaisesRegex(ValueError,'REQUEST_ID_CONFLICT'):
            self.queue.enqueue('exceptions.scan','same-id','Muara Teweh',0,{})
