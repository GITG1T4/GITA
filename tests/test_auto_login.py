import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from auto_login import complete_login_automatically
from tactical_otp_inbox import begin, consume, deliver


class AutomaticLoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_reads_captcha_then_uses_relay_otp(self):
        with tempfile.TemporaryDirectory() as directory:
            session = SimpleNamespace(
                submit_captcha=AsyncMock(return_value=SimpleNamespace(status='otp_required')),
                submit_otp=AsyncMock(return_value=SimpleNamespace(status='success')),
            )
            started = SimpleNamespace(status='captcha_required', captcha_path=Path('captcha.png'))
            with patch('auto_login.wait_for_otp', AsyncMock(return_value='654321')), \
                    patch('tactical_otp_inbox.directory', return_value=Path(directory)):
                result = await complete_login_automatically(session, started, Mock(return_value='50224'), 'KPRO', '')
            self.assertEqual(result.status, 'success')
            session.submit_captcha.assert_awaited_once_with('50224')
            session.submit_otp.assert_awaited_once_with('654321')
            self.assertFalse((Path(directory) / 'request-kpro.json').exists())

    async def test_retries_new_captcha_until_attempts_run_out(self):
        with tempfile.TemporaryDirectory() as directory:
            rejected = SimpleNamespace(status='captcha_required', captcha_path=Path('next.png'))
            session = SimpleNamespace(submit_captcha=AsyncMock(return_value=rejected), submit_otp=AsyncMock())
            started = SimpleNamespace(status='captcha_required', captcha_path=Path('captcha.png'))
            with patch('tactical_otp_inbox.directory', return_value=Path(directory)):
                result = await complete_login_automatically(
                    session, started, Mock(return_value='11111'), 'KPRO', '', captcha_attempts=3)
            self.assertIs(result, rejected)
            self.assertEqual(session.submit_captcha.await_count, 3)
            session.submit_otp.assert_not_awaited()

    async def test_stops_without_submit_when_captcha_uncertain(self):
        session = SimpleNamespace(submit_captcha=AsyncMock())
        started = SimpleNamespace(status='captcha_required', captcha_path=Path('captcha.png'))
        result = await complete_login_automatically(
            session, started, Mock(side_effect=RuntimeError('ragu')), 'TACTICALPRO', '12345678')
        self.assertIs(result, started)
        session.submit_captcha.assert_not_awaited()

    async def test_uncertain_captcha_is_refreshed_instead_of_submitted(self):
        with tempfile.TemporaryDirectory() as directory:
            fresh = SimpleNamespace(status='captcha_required', captcha_path=Path('fresh.png'))
            session = SimpleNamespace(
                refresh_captcha=AsyncMock(return_value=fresh),
                submit_captcha=AsyncMock(return_value=SimpleNamespace(status='success')),
            )
            started = SimpleNamespace(status='captcha_required', captcha_path=Path('captcha.png'))
            read_captcha = Mock(side_effect=[RuntimeError('ragu'), '96208'])
            with patch('tactical_otp_inbox.directory', return_value=Path(directory)):
                result = await complete_login_automatically(session, started, read_captcha, 'KPRO', '', captcha_attempts=3)
            self.assertEqual(result.status, 'success')
            session.refresh_captcha.assert_awaited_once()
            session.submit_captcha.assert_awaited_once_with('96208')

    def test_kpro_otp_is_kept_apart_from_tactical(self):
        with tempfile.TemporaryDirectory() as directory, patch('tactical_otp_inbox.directory', return_value=Path(directory)):
            tactical = begin('12345678')
            kpro = begin('', 'KPRO')
            self.assertTrue(deliver('', 'KPRO', '111222', time.time()))
            self.assertIsNone(consume(tactical))
            self.assertEqual(consume(kpro), '111222')
            self.assertFalse(deliver('', 'KPRO', '333444', kpro['started'] - 1))
            self.assertFalse(deliver('', 'WFM', '333444', time.time()))
