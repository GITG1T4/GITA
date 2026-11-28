import unittest
from unittest.mock import Mock, MagicMock, patch
from flask import Flask
from ont_mission.integration import install
from ont_mission.config import Settings
from ont_mission.progress_service import prepare
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime, timezone
from ont_mission.tactical_worker import Worker
from ont_mission.tactical_export import DedicatedExportAdapter, ExportPlan


class ReadinessTests(unittest.TestCase):
    def test_off_does_not_parse_config_connect_or_register(self):
        app=Flask(__name__); store=Mock()
        before=list(app.url_map.iter_rules())
        self.assertFalse(install(app,store,{'ONT_WEB_ACTORS_JSON':'invalid'}))
        self.assertEqual(before,list(app.url_map.iter_rules()))
        store._connect.assert_not_called()

    def test_review_required_before_any_route(self):
        app=Flask(__name__)
        with self.assertRaisesRegex(ValueError,'ACCESS_REVIEW'):
            install(app,Mock(),{'ONT_ENABLED':'true','ONT_DASHBOARD_ENABLED':'true'})
        self.assertEqual(len(list(app.url_map.iter_rules())),1)

    def test_dashboard_uses_existing_identity_https_and_no_startup_query(self):
        app=Flask(__name__,template_folder='../templates'); app.secret_key='local-test'
        store=Mock()
        self.assertTrue(install(app,store,{'ONT_ENABLED':'true','ONT_DASHBOARD_ENABLED':'true',
             'ONT_PII_ACCESS_REVIEWED':'true','ONT_WEB_ACTORS_JSON':'{"reviewer":123}'}))
        store._connect.assert_not_called()
        client=app.test_client()
        self.assertEqual(client.get('/ont-control-center',base_url='https://localhost').status_code,403)
        with client.session_transaction() as s:s.update(web_authenticated=True,web_username='reviewer')
        self.assertEqual(client.get('/ont-control-center').status_code,403)
        with patch('ont_mission.repository.Repository.snapshot',return_value=[]):
            response=client.get('/ont-control-center',base_url='https://localhost')
        self.assertEqual(response.status_code,200)
        self.assertIn('no-store',response.headers['Cache-Control'])

    def test_reports_off_never_queries_or_sends(self):
        repo=Mock()
        self.assertEqual(prepare(repo,Settings()),{'state':'DISABLED'})
        repo.snapshot.assert_not_called()

    def test_reports_empty_validated_snapshot_not_queued(self):
        repo=Mock();repo.snapshot.return_value=[]
        self.assertEqual(prepare(repo,Settings(enabled=True,access_reviewed=True,reports_enabled=True)),
                         {'state':'NO_VALIDATED_DATA'})
        repo.transaction.assert_not_called()

    def test_report_uses_validated_read_model_and_outbox_only(self):
        repo=Mock();repo.snapshot.return_value=[dict(no_internet='001234567890',sto='PLK',status='open',
            source_updated_at=datetime.now(timezone.utc))]
        with patch('ont_mission.progress_service.enqueue',return_value=11) as queue:
            result=prepare(repo,Settings(enabled=True,access_reviewed=True,reports_enabled=True))
        self.assertEqual(result,{'state':'QUEUED','outbox_id':11})
        self.assertEqual(queue.call_args.args[1]['active'],1)
        self.assertNotIn('no_internet',queue.call_args.args[1])

    def test_worker_rejects_download_outside_dedicated_root(self):
        with TemporaryDirectory() as folder:
            adapter=Mock();worker=Worker(Path(folder)/'ont_mission',True,adapter)
            worker.session.parent.mkdir(parents=True);worker.session.write_text('{}')
            adapter.download_existing_session.return_value=Path(folder)/'legacy.xlsx'
            with self.assertRaisesRegex(ValueError,'PATH_ESCAPE'):worker.run(approved=True)
            adapter.login.assert_not_called()

    def test_unreviewed_tactical_plan_never_starts_browser(self):
        factory=Mock()
        adapter=DedicatedExportAdapter(ExportPlan('https://tacticalpro.co.id/export','','',''),factory)
        with self.assertRaises(ValueError):adapter.download_existing_session(Path('unused'),Path('unused'),Path('unused'))
        factory.assert_not_called()

    def test_tactical_account_and_source_paths_are_required(self):
        factory=Mock();plan=ExportPlan('https://tacticalpro.co.id/export','#export','#account','ONT dedicated',True)
        with self.assertRaisesRegex(ValueError,'DEDICATED_ONT_PATHS'):
            DedicatedExportAdapter(plan,factory).download_existing_session(Path('legacy/state.json'),Path('legacy'),Path('legacy'))
        factory.assert_not_called()

    def test_dedicated_export_download_and_browser_cleanup_with_synthetic_driver(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)/'ont_mission';session=root/'sessions/ont_tactical_storage_state.json'
            session.parent.mkdir(parents=True);session.write_text('{}')
            factory=MagicMock();runtime=factory.return_value.__enter__.return_value
            browser=runtime.chromium.launch.return_value;context=browser.new_context.return_value
            page=context.new_page.return_value;page.url='https://tacticalpro.co.id/export'
            identity=page.locator.return_value;identity.count.return_value=1
            identity.inner_text.return_value='ONT dedicated'
            download=page.expect_download.return_value.__enter__.return_value.value
            download.suggested_filename='test.xlsx'
            download.save_as.side_effect=lambda target:Path(target).write_bytes(b'synthetic-download-not-imported')
            plan=ExportPlan(page.url,'#export','#account','ONT dedicated',True)
            target=DedicatedExportAdapter(plan,factory).download_existing_session(session,root/'browser',root/'downloads')
            self.assertTrue(target.is_file());self.assertEqual(target.parent,root/'downloads')
            browser.close.assert_called_once()
            self.assertEqual(browser.new_context.call_args.kwargs['storage_state'],str(session))
            context.storage_state.assert_not_called()
