import ast
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bima_kpro_analysis import _source_freshness
from report_snapshot_cache import ReportSnapshotCache, queue_report_prewarm, _prewarm


class SnapshotCacheTests(unittest.TestCase):
    def test_survives_new_instance_and_preserves_dates(self):
        with tempfile.TemporaryDirectory() as root:
            payload = [{'detail': [{'created': datetime(2026, 10, 9, 8), 'day': date(2026, 10, 9)}]}, [], 51758, 22508]
            first, hit = ReportSnapshotCache(root).get_or_build(['snapshot-1', 'AO'], lambda: payload)
            self.assertFalse(hit)
            second, hit = ReportSnapshotCache(root).get_or_build(['snapshot-1', 'AO'], lambda: self.fail('rebuilt'))
            self.assertTrue(hit)
            self.assertEqual(first, second)
            self.assertEqual(second, payload)
            _, hit = ReportSnapshotCache(root).get_or_build(['snapshot-2', 'AO'], lambda: payload)
            self.assertFalse(hit)
            _, hit = ReportSnapshotCache(root).get_or_build(['snapshot-2', 'MO'], lambda: payload)
            self.assertFalse(hit)

    def test_partial_and_corrupt_reports_do_not_get_reused(self):
        with tempfile.TemporaryDirectory() as root:
            cache = ReportSnapshotCache(root)
            cache.get_or_build('x', lambda: [{}, ['BIMA unavailable'], 0, 2])
            self.assertFalse(list(Path(root).glob('*.json')))
            cache.get_or_build('x', lambda: [{}, [], 1, 2])
            next(Path(root).glob('*.json')).write_text('{broken')
            result, hit = cache.get_or_build('x', lambda: [{'new': True}, [], 3, 4])
            self.assertFalse(hit)
            self.assertEqual(result[2:], [3, 4])

    def test_web_uses_revision_cache_after_memory_expiry(self):
        source = Path('web_app.py').read_text(encoding='utf-8')
        function = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == '_build_bima_kpro_report_from_args')
        compiled = compile(ast.Module(body=[function], type_ignores=[]), 'web_app.py', 'exec')
        import json
        import time
        import os
        with tempfile.TemporaryDirectory() as root:
            db = Mock()
            for name in ('web_app.py', 'bima_kpro_analysis.py', 'report_snapshot_cache.py'):
                (Path(root) / name).write_text('# test')
            now = datetime.now().astimezone()
            revision = {'versions': [('snapshot', 'KPRO', 1, 1, 1, now)], 'latest_at': {'BIMA': now, 'KPRO': now}}
            db.fetch_bima_kpro_report_revision.return_value = revision
            db.fetch_latest_integration_data_rows.return_value = [{'raw_object': {}}]
            db.fetch_reporting_fixed_rows.return_value = []
            db.fetch_kpro_endstated_order_mapping.return_value = []
            args = SimpleNamespace(get=lambda name, default=None: default, getlist=lambda name: [])
            build = Mock(return_value={'date': date(2026,10,9), 'saldo_area_sections': [], 'saldo_mapping_audit': {}, 'source_freshness': {}, 'rows': [{'at': now}], 'cards': {'PS': 49}})
            env = dict(g=SimpleNamespace(report_snapshot_worker=True),Any=object, request=SimpleNamespace(args=args), build_page_context=lambda d: {'selected_date_value': '2026-10-09', 'target_date': date(2026, 10, 9)}, parse_selected_date=lambda d: d, postgres_store=db, _source_freshness=_source_freshness, _BIMA_KPRO_REPORT_CACHE={}, json=json, time=time, os=os, Path=Path, __file__=str(Path(root) / 'web_app.py'), ReportSnapshotCache=ReportSnapshotCache, build_bima_kpro_report=build, bot=SimpleNamespace(logger=Mock()))
            exec(compiled, env)
            get = env['_build_bima_kpro_report_from_args']
            first = get()
            env['_BIMA_KPRO_REPORT_CACHE'].clear()  # Another worker or restart.
            second = get()
            self.assertEqual(first, second)
            self.assertEqual(build.call_count, 1)
            self.assertEqual(db.fetch_latest_integration_data_rows.call_count, 2)
            revision['versions'] = [('snapshot', 'KPRO', 2, 1, 2, now)]
            get()
            self.assertEqual(build.call_count, 2)
            revision['latest_at'] = {'BIMA': now - timedelta(hours=3), 'KPRO': now}
            get()  # Crossing freshness boundaries must rebuild quarantine/merge rules.
            self.assertEqual(build.call_count, 3)
            import os
            web_path = Path(root) / 'web_app.py'
            stamp = web_path.stat().st_mtime_ns
            os.utime(web_path, ns=(stamp + 1000000000, stamp + 1000000000))
            get()
            self.assertEqual(build.call_count, 4)

    def test_disk_cache_is_bounded(self):
        with tempfile.TemporaryDirectory() as root:
            cache = ReportSnapshotCache(root)
            for revision in range(12):
                cache.get_or_build(revision, lambda: [{}, [], 1, 1])
            self.assertEqual(len(list(Path(root).glob('*.json'))), 8)

    def test_prewarm_uses_recent_filters_for_today_without_login(self):
        import json
        from contextlib import nullcontext
        from datetime import timezone
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / 'run' / 'bima_kpro_report_cache'
            directory.mkdir(parents=True)
            views = [['2026-01-01', ['NEW SALES'], ['INDIHOME'], ['CREATE'], ['AO'], .9]]
            (directory / 'recent_views.meta').write_text(json.dumps(views))
            build = Mock(return_value=({}, {}, [], 100, 50))
            request_context = Mock(side_effect=lambda query: nullcontext())
            web = SimpleNamespace(bot=SimpleNamespace(LOCAL_TIMEZONE=timezone.utc), app=SimpleNamespace(test_request_context=request_context), _build_bima_kpro_report_from_args=build)
            with patch('report_snapshot_cache.__file__', str(Path(root) / 'report_snapshot_cache.py')), patch.dict('sys.modules', {'web_app': web}):
                _prewarm()
            self.assertEqual(build.call_count, 1)
            query = request_context.call_args.args[0]
            self.assertIn('date=' + datetime.now(timezone.utc).date().isoformat(), query)
            self.assertIn('target_rate=90.0', query)
            self.assertIn('crm_order_type=CREATE', query)

    def test_queue_starts_only_report_worker(self):
        with tempfile.TemporaryDirectory() as root, patch('report_snapshot_cache.subprocess.Popen') as spawn, patch('report_snapshot_cache.__file__', str(Path(root) / 'report_snapshot_cache.py')), patch('report_read_model.directory', return_value=Path(root)):
            queue_report_prewarm()
            args = spawn.call_args.args[0]
            self.assertEqual(Path(args[1]).name, 'report_read_model.py')
            self.assertNotIn('bot.py', args)

    def test_cycle_prewarm_runs_after_success_and_failure(self):
        import asyncio
        source = Path('bot.py').read_text(encoding='utf-8')
        function = next(n for n in ast.parse(source).body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'process_kpro_n8n_jobs')
        code = compile(ast.Module(body=[function], type_ignores=[]), 'bot.py', 'exec')
        async def run_case(failed):
            db = Mock()
            db.is_write_enabled.return_value = True
            db.claim_integration_job.return_value = {'id': 10, 'payload': {'sync_cycle_id': 'test'}}
            env = dict(ContextTypes=SimpleNamespace(DEFAULT_TYPE=object), asyncio=asyncio,
                       KPRO_N8N_JOB_LOCK=asyncio.Lock(), postgres_store=db,
                       KPRO_REMOTE_WORKER_JOB_TYPE='KPRO', KPRO_DEFAULT_DATE_START='2026-01-01',
                       reporting_sync_date_range=lambda start: (start, '2027-01-01'),
                       load_wfm_xlsx_values=Mock(), persist_integration_values_to_db=Mock(),
                       logger=Mock(), get_primary_owner_chat_id=lambda: 1)
            exec(code, env)
            sync = AsyncMock(side_effect=RuntimeError('test failure') if failed else None,
                             return_value={'run_id': 1, 'rows_written': 2})
            with patch('kpro_queue_guard.expire_abandoned_jobs', return_value=0), patch('kpro_n8n_sync.enabled', return_value=True), patch('kpro_n8n_sync.sync_snapshot', sync), patch('kpro_n8n_sync.clear_session_alert', AsyncMock()), patch('report_snapshot_cache.queue_report_prewarm') as prepare:
                await env['process_kpro_n8n_jobs'](SimpleNamespace(bot=Mock()))
                prepare.assert_called_once()
                (db.fail_integration_job if failed else db.complete_integration_job).assert_called_once()
        asyncio.run(run_case(False))
        asyncio.run(run_case(True))


if __name__ == '__main__':
    unittest.main()
