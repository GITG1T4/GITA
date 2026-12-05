import unittest
from unittest.mock import AsyncMock, patch
import pyotp
import bima_auto_login as auto

class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_expired_retries_once(self):
        op=AsyncMock(side_effect=[RuntimeError(auto.SESSION_EXPIRED), 'download'])
        with patch.object(auto,'enabled',return_value=True), patch.object(auto,'recover',new_callable=AsyncMock) as recovery:
            self.assertEqual(await auto.run_with_recovery(op, {'BIMA_LOGIN_SESSIONS':{}}),'download')
        self.assertEqual(op.await_count,2)
        recovery.assert_awaited_once()

    async def test_unrelated_failure_never_logs_in(self):
        op=AsyncMock(side_effect=RuntimeError('network timeout'))
        with patch.object(auto,'recover',new_callable=AsyncMock) as recovery:
            with self.assertRaises(RuntimeError): await auto.run_with_recovery(op,{})
        recovery.assert_not_awaited()

    async def test_export_error_after_recovery_remains_export_error(self):
        op=AsyncMock(side_effect=[RuntimeError(auto.SESSION_EXPIRED),RuntimeError('BIMA_EXPORT_QUOTA: limit')])
        with patch.object(auto,'enabled',return_value=True),patch.object(auto,'recover',new_callable=AsyncMock):
            with self.assertRaisesRegex(RuntimeError,'BIMA_EXPORT_QUOTA'):
                await auto.run_with_recovery(op,{'BIMA_LOGIN_SESSIONS':{}})
        self.assertEqual(op.await_count,2)

    async def test_manual_login_not_interrupted(self):
        op=AsyncMock(side_effect=RuntimeError(auto.SESSION_EXPIRED))
        with patch.object(auto,'enabled',return_value=True), patch.object(auto,'recover',new_callable=AsyncMock) as recovery:
            with self.assertRaises(RuntimeError): await auto.run_with_recovery(op,{'BIMA_LOGIN_SESSIONS':{'active':1}})
        recovery.assert_not_awaited()

    async def test_failure_does_not_loop_or_expose_exception(self):
        op=AsyncMock(side_effect=RuntimeError(auto.SESSION_EXPIRED))
        config={'BIMA_LOGIN_SESSIONS':{},'get_primary_owner_chat_id':lambda:None}
        with patch.object(auto,'enabled',return_value=True), patch.object(auto,'recover',new_callable=AsyncMock,side_effect=ValueError('sensitive')) as recovery:
            with self.assertRaisesRegex(RuntimeError,'Pemulihan otomatis') as error: await auto.run_with_recovery(op,config)
        self.assertNotIn('sensitive',str(error.exception));self.assertEqual(op.await_count,1)
        recovery.assert_awaited_once()

    def test_rfc6238_vector(self):
        self.assertEqual(pyotp.TOTP('GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ',digits=8).at(59),'94287082')

    async def test_rejected_otp_preserves_state_and_sets_cooldown(self):
        import tempfile,json
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'totp.json'
            path.write_text(json.dumps({'account':'test','uri':pyotp.TOTP('GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ').provisioning_uri(name='test')}))
            session=MagicMock()
            session.start=AsyncMock(return_value=SimpleNamespace(status='otp_required'))
            session.submit_otp=AsyncMock(return_value=SimpleNamespace(status='otp_required'))
            session.close=AsyncMock()
            config={k:'' for k in ['WFM_LOGIN_URL','WFM_WORKORDER_URL','WFM_OSS_WELCOME_URL','WFM_WELCOME_URL','WFM_PASSWORD','WFM_USER_DATA_DIR','WFM_LOGIN_SCREENSHOT_DIR','WFM_BROWSER']}
            config.update(WFM_USERNAME='test',WFM_PAGE_TIMEOUT_SECONDS=30)
            with patch.object(auto,'secret_path',return_value=path), patch('bima_client.BimaLoginSession',return_value=session), patch.object(auto.time,'time',return_value=60):
                with self.assertRaises(RuntimeError):await auto.recover(config)
                session.close.assert_awaited_once_with(save_storage_state=False)
                with self.assertRaisesRegex(RuntimeError,'jeda 15 menit'):await auto.recover(config)
            self.assertEqual(session.start.await_count,1)
