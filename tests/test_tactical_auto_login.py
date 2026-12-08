import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from tactical_auto_login import recover
from tactical_otp_inbox import begin, deliver, consume
from gita.clients.tactical import TacticalLoginSession


class TacticalRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_capture_uses_actual_captcha_image_before_form(self):
        with tempfile.TemporaryDirectory() as directory:
            image = SimpleNamespace(count=AsyncMock(return_value=1),
                is_visible=AsyncMock(return_value=True), screenshot=AsyncMock())
            image.first = image
            calls = []
            def locator(selector):
                calls.append(selector)
                return image
            session = TacticalLoginSession(login_url='', otp_url='', username='', password='',
                storage_state_path=Path(directory)/'state.json', screenshot_dir=Path(directory))
            session.page = SimpleNamespace(locator=locator)
            await session.capture_captcha()
            self.assertEqual(calls, ['img#CaptchaDiv'])
            image.screenshot.assert_awaited_once()

    async def test_split_otp_filled_one_digit_per_box(self):
        boxes = SimpleNamespace(count=AsyncMock(return_value=6))
        inputs = [SimpleNamespace(fill=AsyncMock()) for _ in range(6)]
        boxes.nth = lambda index: inputs[index]
        session = TacticalLoginSession(login_url='', otp_url='', username='', password='',
            storage_state_path=Path('state.json'), screenshot_dir=Path('screens'))
        session.page = SimpleNamespace(locator=lambda selector: boxes)
        await session._fill_otp('654321')
        for index, digit in enumerate('654321'):
            inputs[index].fill.assert_awaited_once_with(digit)

    async def test_failed_login_is_not_repeated_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            session = SimpleNamespace(storage_state_path=Path(directory) / 'state.json', username='12345678',
                start=AsyncMock(return_value=SimpleNamespace(status='captcha_required', captcha_path=Path('captcha.png'))),
                submit_captcha=AsyncMock(return_value=SimpleNamespace(status='captcha_required')),
                close=AsyncMock())
            with patch('tactical_auto_login.read_captcha', return_value='ABC'), patch('tactical_otp_inbox.directory', return_value=Path(directory)):
                self.assertFalse((await recover(session, '2026-10-03'))[0])
                self.assertFalse((await recover(session, '2026-10-03'))[0])
            session.submit_captcha.assert_awaited_once()
            session.close.assert_awaited_once()

    async def test_unreadable_captcha_is_refreshed_before_login_is_sent(self):
        with tempfile.TemporaryDirectory() as directory:
            session = SimpleNamespace(storage_state_path=Path(directory) / 'state.json', username='12345678',
                start=AsyncMock(return_value=SimpleNamespace(status='captcha_required', captcha_path=Path('first.png'))),
                refresh_captcha=AsyncMock(side_effect=[Path('second.png'), Path('third.png')]),
                submit_captcha=AsyncMock(return_value=SimpleNamespace(status='success', message='ok')),
                close=AsyncMock())
            readings = [RuntimeError('berbeda'), RuntimeError('berbeda'), 'OXX']
            with patch('tactical_auto_login.read_captcha', side_effect=readings), patch('tactical_otp_inbox.directory', return_value=Path(directory)):
                self.assertTrue((await recover(session, '2026-10-03'))[0])
            self.assertEqual(session.refresh_captcha.await_count, 2)
            session.submit_captcha.assert_awaited_once_with('OXX')

    async def test_captcha_gives_up_after_three_unreadable_images(self):
        with tempfile.TemporaryDirectory() as directory:
            session = SimpleNamespace(storage_state_path=Path(directory) / 'state.json', username='12345678',
                start=AsyncMock(return_value=SimpleNamespace(status='captcha_required', captcha_path=Path('first.png'))),
                refresh_captcha=AsyncMock(return_value=Path('next.png')),
                submit_captcha=AsyncMock(), close=AsyncMock())
            with patch('tactical_auto_login.read_captcha', side_effect=RuntimeError('berbeda')), patch('tactical_otp_inbox.directory', return_value=Path(directory)):
                with self.assertRaises(RuntimeError):
                    await recover(session, '2026-10-03')
            self.assertEqual(session.refresh_captcha.await_count, 2)
            session.submit_captcha.assert_not_awaited()

    def test_relay_rejects_old_wrong_account_and_other_app(self):
        with tempfile.TemporaryDirectory() as directory, patch('tactical_otp_inbox.directory', return_value=Path(directory)):
            request = begin('12345678')
            self.assertFalse(deliver('12345678', 'TACTICALPRO', '654321', request['started'] - 1))
            self.assertFalse(deliver('87654321', 'TACTICALPRO', '654321', request['started']))
            self.assertFalse(deliver('12345678', 'OTHER', '654321', request['started']))
            self.assertTrue(deliver('12345678', 'TACTICALPRO', '654321', request['started']))
            self.assertEqual(consume(request), '654321')
            self.assertIsNone(consume(request))
