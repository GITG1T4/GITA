import asyncio
import ast
import base64
import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, Mock, patch

import kpro_n8n_sync as sync


class SyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_expiry_notification_dedupes_across_checks_and_resets_after_recovery(self):
        sender = Mock(send_message=AsyncMock())
        with tempfile.TemporaryDirectory() as directory, patch.object(sync, 'ALERT_PATH', Path(directory) / 'alert.json'):
            self.assertTrue(await sync.notify_session_expired(sender, 'owner-fixture'))
            self.assertFalse(await sync.notify_session_expired(sender, 'owner-fixture'))
            sender.send_message.assert_awaited_once()
            await sync.clear_session_alert()
            self.assertTrue(await sync.notify_session_expired(sender, 'owner-fixture'))
            self.assertEqual(sender.send_message.await_count, 2)
        self.assertFalse(sync.session_needs_login({'within_retention': True,
            'http_status': None, 'verification_error': 'timeout'}))
        self.assertFalse(sync.session_needs_login({'within_retention': False}))
        self.assertFalse(sync.session_needs_login({'within_retention': False, 'live_verified': True, 'http_status': 200}))
        self.assertTrue(sync.session_needs_login({'within_retention': True, 'http_status': 302}))

    async def test_watchdog_only_requests_status_without_login_or_download(self):
        with patch.object(sync, 'post_once', return_value={'within_retention': False}) as post:
            status = await sync.check_session()
        self.assertFalse(sync.session_needs_login(status))
        self.assertEqual(post.call_args.args[1], {'operation': 'status'})

    def setUp(self):
        self.env = patch.dict(os.environ, {'KPRO_N8N_ENABLED': 'true',
            'KPRO_N8N_BASE_URL': 'https://example.test', 'KPRO_N8N_BRIDGE_TOKEN': 'fixture'})
        self.env.start()
        self.addCleanup(self.env.stop)
        raw = b'<html><table><tr><td>WONUM</td></tr><tr><td>WO1</td></tr></table></html>'
        self.data = {'endstate_success': True, 'branch': 'PALANGKARAYA',
            'export_scope_verified': True, 'date_start': '2026-01-01', 'date_end': '2026-10-08',
            'file_format': 'xls', 'file_size': len(raw), 'file_base64': base64.b64encode(raw).decode(),
            'total_orders': 1}

    async def test_gateway_reads_same_result_without_repeating_query(self):
        with patch.object(sync, 'post_once', side_effect=[ValueError('gateway'), self.data]) as post:
            await sync.download_export('2026-01-01', '2026-10-08')
        calls = [call.args[1] for call in post.call_args_list]
        self.assertEqual([c['operation'] for c in calls], ['endstate', 'export_result'])
        self.assertEqual(calls[0]['request_id'], calls[1]['request_id'])

    async def test_validated_snapshot_preserves_cycle_and_primary_source(self):
        persist = Mock(return_value={'enabled': True, 'run_id': 12, 'rows_written': 1})
        with patch.object(sync, 'post_once', return_value=self.data):
            result = await sync.sync_snapshot('2026-01-01', '2026-10-08',
                load_values=lambda _: [['WONUM'], ['WO1']], persist=persist,
                cycle_id='cycle', upstream_status='ERROR')
        self.assertEqual(result['rows_written'], 1)
        args = persist.call_args.kwargs
        self.assertEqual(args['source'], 'kpro_download')
        self.assertEqual(args['filters']['sync_cycle_id'], 'cycle')
        self.assertEqual(args['filters']['upstream_bima_status'], 'ERROR')

    async def test_expired_wrong_scope_and_missing_orders_never_import(self):
        for changes in ({'endstate_success': False}, {'branch': 'OTHER'}, {'total_orders': 2}):
            persist = Mock()
            with patch.object(sync, 'post_once', return_value={**self.data, **changes}):
                with self.assertRaises((ValueError, RuntimeError)):
                    await sync.sync_snapshot('2026-01-01', '2026-10-08',
                        load_values=lambda _: [['WONUM'], ['WO1']], persist=persist)
            persist.assert_not_called()

    async def test_failed_database_import_is_not_success(self):
        with patch.object(sync, 'post_once', return_value=self.data):
            with self.assertRaises(RuntimeError):
                await sync.sync_snapshot('2026-01-01', '2026-10-08',
                    load_values=lambda _: [['WONUM'], ['WO1']],
                    persist=lambda **_: {'enabled': True, 'rows_written': 0, 'error': 'db'})


class ChainTests(unittest.IsolatedAsyncioTestCase):
    async def test_watchdog_alerts_primary_owner_but_not_on_network_failure(self):
        tree = ast.parse(Path('bot.py').read_text(encoding='utf-8'))
        function = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
                        and n.name == 'check_kpro_n8n_session_job')
        function.args.args[0].annotation = None
        function.returns = None
        for status in ('expired', 'timeout', 'active'):
            context = Mock()
            ns = {'KPRO_N8N_JOB_LOCK': asyncio.Lock(), 'build_kpro_operator_chat_ids': lambda: ('owner','fachry','decky'),
                  'logger': Mock()}
            exec(compile(ast.Module(body=[function], type_ignores=[]), '<actual-watchdog>', 'exec'), ns)
            with patch.object(sync, 'check_session', new=AsyncMock(
                    side_effect=TimeoutError() if status == 'timeout' else None,
                    return_value={'within_retention': status != 'expired', 'live_verified': status == 'active', 'http_status': 302 if status=='expired' else 200})), \
                 patch.object(sync, 'notify_session_expired', new=AsyncMock()) as notice, \
                 patch.object(sync, 'clear_session_alert', new=AsyncMock()) as clear:
                await ns[function.name](context)
            if status == 'expired':
                notice.assert_awaited_once_with(context.bot, ('owner','fachry','decky'))
            else:
                notice.assert_not_awaited()
            if status == 'active':
                clear.assert_awaited_once()

    async def test_n8n_job_records_success_or_terminal_failure_without_local_fallback(self):
        tree = ast.parse(Path('bot.py').read_text(encoding='utf-8'))
        function = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
                        and n.name == 'process_kpro_n8n_jobs')
        function.args.args[0].annotation = None
        function.returns = None
        for failure in (False, True):
            store = Mock()
            store.claim_integration_job.return_value = {'id': 7, 'payload': {
                'sync_cycle_id': 'cycle', 'upstream_bima_status': 'ERROR'}}
            ns = {'asyncio': asyncio, 'KPRO_N8N_JOB_LOCK': asyncio.Lock(), 'postgres_store': store,
                  'KPRO_REMOTE_WORKER_JOB_TYPE': 'KPRO_ENDSTATE_N8N',
                  'reporting_sync_date_range': lambda _: ('2026-01-01', '2026-10-08'),
                  'KPRO_DEFAULT_DATE_START': '2026-01-01', 'load_wfm_xlsx_values': Mock(),
                  'persist_integration_values_to_db': Mock(), 'logger': Mock()}
            exec(compile(ast.Module(body=[function], type_ignores=[]), '<actual-n8n-job>', 'exec'), ns)
            with patch('report_snapshot_cache.queue_report_prewarm'), patch('kpro_queue_guard.expire_abandoned_jobs', return_value=0), patch.object(sync, 'enabled', return_value=True), patch.object(sync, 'sync_snapshot',
                    new=AsyncMock(side_effect=RuntimeError('expired') if failure else None,
                                  return_value={'run_id': 12, 'rows_written': 1})) as download:
                await ns[function.name](Mock())
            download.assert_awaited_once()
            if failure:
                store.complete_integration_job.assert_not_called()
                self.assertFalse(store.fail_integration_job.call_args.kwargs['retryable'])
            else:
                store.fail_integration_job.assert_not_called()
                store.complete_integration_job.assert_called_once()

    async def test_bima_success_and_failure_each_trigger_kpro_once(self):
        # Execute the actual function's try/finally structure with external I/O mocked.
        tree = ast.parse(Path('bot.py').read_text(encoding='utf-8'))
        function = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
                        and n.name == '_send_wfm_auto_download_unlocked')
        function.decorator_list = []
        function.args.args[0].annotation = None
        function.returns = None
        for failure in (False, True):
            kpro = AsyncMock()
            context = Mock(job=object())
            ns = {'build_wfm_target_chat_ids': lambda: ['fixture'],
                'build_bima_kpro_sync_cycle_id': lambda: 'cycle',
                'record_bima_auto_cycle': AsyncMock(), 'BIMA_LOGIN_SESSIONS': {},
                'reporting_wfm_sync_date_range': lambda _: ('2026-01-01', '2026-10-09'),
                'WFM_DATE_START': '2026-01-01', 'WFM_REGION_SITE': 'fixture', 'WFM_HEADLESS': True,
                'run_wfm_download_exclusive': AsyncMock(side_effect=RuntimeError('BIMA') if failure else None,
                    return_value=(Path('fixture.xlsx'), None)),
                'build_wfm_download_caption': Mock(return_value='caption'),
                'append_wfm_gsheet_status_to_caption': AsyncMock(return_value=('caption', None)),
                'log_bot_usage': AsyncMock(), 'logger': Mock(),
                'BIMA_KPRO_AUTO_CHAIN_ENABLED': True, 'KPRO_AUTO_UPDATE_ENABLED': True,
                'send_kpro_auto_update': kpro}
            exec(compile(ast.Module(body=[function], type_ignores=[]), '<actual-chain>', 'exec'), ns)
            await ns[function.name](context)
            kpro.assert_awaited_once_with(context, sync_cycle_id='cycle',
                upstream_bima_status='ERROR' if failure else 'SUCCESS')


if __name__ == '__main__':
    unittest.main()
