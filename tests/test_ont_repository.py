"""Contract tests; these do NOT claim live PostgreSQL integration."""
from unittest import TestCase
from contextlib import contextmanager
from datetime import datetime
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import MagicMock,AsyncMock
import asyncio
from telegram.ext import ApplicationHandlerStop
from ont_mission.repository import Repository
from ont_mission.tsel import Parsed
from ont_mission.outbox import enqueue
from scripts.ont_preview import create_app
from tests.test_ont_mission import xlsx,MASTER,WAIT_DOCUMENT
import tests.test_ont_mission as fixture


class RecordingCursor:
    def __init__(self,answers):self.answers=iter(answers);self.statements=[]
    def execute(self,query,params=()):self.statements.append((query,params))
    def fetchone(self):return next(self.answers)


class FakeRepository(Repository):
    def __init__(self,answers):self.cursor=RecordingCursor(answers);self.committed=False;self.rolled_back=False
    @contextmanager
    def transaction(self):
        try:yield self.cursor;self.committed=True
        except Exception:self.rolled_back=True;raise


class RepositoryTests(TestCase):
    def test_idempotent_job_does_not_insert_events(self):
        repo=FakeRepository([None,(9,'COMMITTED')]);result=repo.commit_tsel(Parsed('a'*64,[],{}),7)
        self.assertTrue(result['duplicate']);self.assertEqual(result['job_id'],9)
        self.assertFalse(any('insert into bot_sa.ont_tsel_call_events' in q for q,_ in repo.cursor.statements))
    def test_commit_never_writes_tactical_or_manual_allocation(self):
        repo=FakeRepository([(9,),None])
        event=dict(event_key='b'*64,no_internet='001234567890',source_updated_at='2026-11-18T10:00:00+07:00',result='Berminat',anomaly=False,payload={})
        self.assertEqual(repo.commit_tsel(Parsed('a'*64,[event],{}),7)['state'],'COMMITTED')
        writes=' '.join(q for q,_ in repo.cursor.statements if q.startswith(('insert','update','delete')))
        self.assertNotIn('ont_wo_current',writes);self.assertNotIn('ont_dispatch',writes);self.assertTrue(repo.committed)
    def test_tsel_conflicting_version_rolls_back(self):
        repo=FakeRepository([(9,),('different','2026-11-18T10:00:00+07:00')])
        event=dict(event_key='b'*64,no_internet='001234567890',source_updated_at='2026-11-18T10:00:00+07:00',result='Berminat',anomaly=False,payload={})
        with self.assertRaisesRegex(ValueError,'TSEL_SAME_TIME_CONFLICT'):repo.commit_tsel(Parsed('a'*64,[event],{}),7)
        self.assertTrue(repo.rolled_back)
    def test_tactical_only_newer_timestamp_changes_current(self):
        repo=FakeRepository([(9,),None,('001234567890',)])
        result=repo.commit_tactical('b'*64,[dict(no_internet='001234567890',sto='PLK',status='open',source_updated_at='2026-11-18T10:00:00+07:00')],7)
        self.assertEqual(result['changed_rows'],1)
        self.assertTrue(any('excluded.source_updated_at>ont_wo_current.source_updated_at' in q for q,_ in repo.cursor.statements))
    def test_missing_commit_answer_rolls_back(self):
        repo=FakeRepository([])
        with self.assertRaises(StopIteration):repo.commit_tsel(Parsed('a'*64,[],{}),7)
        self.assertTrue(repo.rolled_back)
    def test_rollback_soft_preserves_immutable_events(self):
        repo=FakeRepository([(9,)]);repo.rollback_tsel(9,7)
        self.assertFalse(any('delete ' in q.lower() for q,_ in repo.cursor.statements))
    def test_report_enqueue_dedupes(self):
        repo=FakeRepository([None]);data=dict(generated_at='2026-11-18',scope='Branch',revision='x',total=0,active=0,handled=0,success=0,kendala=0,interested=0,scheduled=0,ready=0,anomalies=0)
        self.assertIsNone(enqueue(repo,data));self.assertIn('on conflict(dedupe_key) do nothing',repo.cursor.statements[0][0])
    def test_local_preview_filters_and_three_panels(self):
        client=create_app().test_client();response=client.get('/ont-control-center?sa=Muara+Teweh')
        self.assertEqual(response.status_code,200);self.assertEqual(response.text.count('class="panel"'),3)
        self.assertIn('KKP',response.text);self.assertEqual(response.headers['Cache-Control'],'private, no-store')
        self.assertEqual(client.get('/ont-control-center?sto=INVALID').status_code,400)
    def test_web_route_denies_unapproved_identity(self):
        from flask import Flask
        from ont_mission.web import blueprint
        app=Flask(__name__);app.secret_key='test';repo=MagicMock();app.register_blueprint(blueprint(repo,{'hsa'}))
        self.assertEqual(app.test_client().get('/ont-control-center').status_code,403);repo.snapshot.assert_not_called()
    def test_upload_complete_then_temp_removed(self):
        with TemporaryDirectory() as root:
            setup=fixture.BotTests();handler,repo=setup.handlers(root);u=setup.update();source=Path(root)/'synthetic.xlsx';xlsx(source)
            u.effective_message.document.file_size=source.stat().st_size
            async def download(custom_path):Path(custom_path).write_bytes(source.read_bytes())
            file=MagicMock();file.download_to_drive=AsyncMock(side_effect=download)
            u.effective_message.document.get_file.return_value=file
            repo.master.return_value=MASTER;repo.commit_tsel.return_value={'state':'COMMITTED','job_id':1}
            with self.assertRaises(ApplicationHandlerStop):asyncio.run(handler.states[WAIT_DOCUMENT][0].callback(u,MagicMock()))
            repo.commit_tsel.assert_called_once();self.assertFalse(list((Path(root)/'ont_mission').glob('upload-*')))
    def test_upload_partial_does_not_commit(self):
        with TemporaryDirectory() as root:
            setup=fixture.BotTests();handler,repo=setup.handlers(root);u=setup.update(1000)
            async def download(custom_path):Path(custom_path).write_bytes(b'PK')
            file=MagicMock();file.download_to_drive=AsyncMock(side_effect=download);u.effective_message.document.get_file.return_value=file
            with self.assertRaises(ApplicationHandlerStop):asyncio.run(handler.states[WAIT_DOCUMENT][0].callback(u,MagicMock()))
            repo.commit_tsel.assert_not_called()
