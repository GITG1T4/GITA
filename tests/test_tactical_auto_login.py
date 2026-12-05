import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from tactical_auto_login import _ask_ollama_captcha, complete_login_automatically, read_ollama_captcha, recover
from tactical_otp_inbox import begin, deliver, consume
from tactical_client import TacticalLoginSession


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

    def test_ollama_captcha_requires_all_models_to_agree(self):
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / 'captcha.png'
            image_path.write_bytes(b'png')
            with patch.dict('os.environ', {'TACTICAL_CAPTCHA_OLLAMA_MODELS': 'small,large'}):
                with patch('tactical_auto_login._ask_ollama_captcha', side_effect=['HOR', 'HOR']) as ask:
                    self.assertEqual(read_ollama_captcha(image_path), 'HOR')
                    self.assertEqual([call.args[1] for call in ask.call_args_list], ['small', 'large'])
                with patch('tactical_auto_login._ask_ollama_captcha', side_effect=['HOR', 'H0R']), self.assertRaises(RuntimeError):
                    read_ollama_captcha(image_path)

    def test_ollama_captcha_rejects_invalid_or_failed_answers(self):
        def ollama_response(content):
            return io.BytesIO(json.dumps({'message': {'content': content}}).encode())
        with patch('urllib.request.urlopen', return_value=ollama_response('{"captcha": " HOR "}')):
            self.assertEqual(_ask_ollama_captcha('http://ollama', 'model', 'aW1n'), 'HOR')
        for content in ('{"captcha": "H R"}', 'bukan json', '{"kode": "HOR"}'):
            with patch('urllib.request.urlopen', return_value=ollama_response(content)), self.assertRaises(RuntimeError):
                _ask_ollama_captcha('http://ollama', 'model', 'aW1n')
        with patch('urllib.request.urlopen', side_effect=OSError('timeout')), self.assertRaises(RuntimeError):
            _ask_ollama_captcha('http://ollama', 'model', 'aW1n')

    async def test_automatic_login_reads_captcha_then_relay_otp(self):
        with tempfile.TemporaryDirectory() as directory:
            session = SimpleNamespace(username='12345678',
                submit_captcha=AsyncMock(return_value=SimpleNamespace(status='otp_required')),
                submit_otp=AsyncMock(return_value=SimpleNamespace(status='success')))
            started = SimpleNamespace(status='captcha_required', captcha_path=Path('captcha.png'))
            with patch('tactical_auto_login.read_captcha', return_value='HOR'), \
                    patch('tactical_auto_login.wait_for_otp', AsyncMock(return_value='654321')), \
                    patch('tactical_otp_inbox.directory', return_value=Path(directory)):
                result = await complete_login_automatically(session, started)
            self.assertEqual(result.status, 'success')
            session.submit_captcha.assert_awaited_once_with('HOR')
            session.submit_otp.assert_awaited_once_with('654321')
            self.assertFalse((Path(directory) / 'request.json').exists())

    async def test_automatic_login_stops_without_submit_when_captcha_uncertain(self):
        session = SimpleNamespace(username='12345678', submit_captcha=AsyncMock())
        started = SimpleNamespace(status='captcha_required', captcha_path=Path('captcha.png'))
        with patch('tactical_auto_login.read_captcha', side_effect=RuntimeError('ragu')):
            result = await complete_login_automatically(session, started)
        self.assertIs(result, started)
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
