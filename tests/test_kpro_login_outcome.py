import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from kpro_client import KproLoginSession


def make_session():
    return KproLoginSession(
        login_url='', otp_url='', endstate_url='', username='u', password='p',
        storage_state_path=Path('state.json'), screenshot_dir=Path('screens'),
    )


class KproLoginOutcomeTests(unittest.IsolatedAsyncioTestCase):
    async def test_waits_for_slow_otp_page_after_captcha(self):
        session = make_session()
        session.is_otp_page = AsyncMock(side_effect=[False, False, True])
        session.is_authenticated = AsyncMock(return_value=False)
        with patch('kpro_client.asyncio.sleep', AsyncMock()):
            self.assertEqual(await session._wait_for_login_outcome(), 'otp_required')

    async def test_reports_rejected_captcha_after_waiting(self):
        session = make_session()
        session.is_otp_page = AsyncMock(return_value=False)
        session.is_authenticated = AsyncMock(return_value=False)
        with patch('kpro_client.asyncio.sleep', AsyncMock()):
            self.assertEqual(await session._wait_for_login_outcome(wait_seconds=0), 'captcha_required')
