import asyncio
from pathlib import Path

from gita.clients.tactical import TacticalAuthResult
from ont_mission import tactical_menu


class FinishedProcess:
    def __init__(self, code):
        self.code = code

    async def wait(self):
        return self.code

    def kill(self):
        pass


class FakeClient:
    def __init__(self):
        self.submitted = []

    async def refresh_captcha(self):
        return Path('fresh.png')

    async def submit_captcha(self, code):
        self.submitted.append(code)
        return TacticalAuthResult(status='otp_required')


def state_for_exit(code, monkeypatch):
    async def fake_exec(*arguments, **options):
        return FinishedProcess(code)

    monkeypatch.setattr(tactical_menu.asyncio, 'create_subprocess_exec', fake_exec)
    return asyncio.run(tactical_menu.session_state(Path('run_keepalive.sh')))


def test_keepalive_exit_codes_map_to_session_state(monkeypatch):
    assert state_for_exit(0, monkeypatch) == 'alive'
    assert state_for_exit(tactical_menu.SESSION_LOCKED_EXIT, monkeypatch) == 'busy'
    assert state_for_exit(1, monkeypatch) == 'expired'


def test_readable_captcha_is_submitted_without_owner(monkeypatch):
    async def read_captcha(client, path):
        return 'AB12'

    monkeypatch.setattr(tactical_menu, 'read_captcha_with_refresh', read_captcha)
    client = FakeClient()
    attempt = {'client': client, 'remaining': 4}
    result = asyncio.run(tactical_menu.solve_captcha_automatically(attempt, TacticalAuthResult('captcha_required', captcha_path=Path('a.png'))))

    assert result.status == 'otp_required'
    assert client.submitted == ['AB12']
    assert attempt['stage'] == 'captcha' and attempt['remaining'] == 3


def test_unreadable_captcha_falls_back_to_owner_with_fresh_image(monkeypatch):
    async def read_captcha(client, path):
        raise RuntimeError('unreadable')

    monkeypatch.setattr(tactical_menu, 'read_captcha_with_refresh', read_captcha)
    client = FakeClient()
    attempt = {'client': client, 'remaining': 4}
    result = asyncio.run(tactical_menu.solve_captcha_automatically(attempt, TacticalAuthResult('captcha_required', captcha_path=Path('a.png'))))

    assert result.status == 'captcha_required' and result.captcha_path == Path('fresh.png')
    assert client.submitted == [] and 'stage' not in attempt and attempt['remaining'] == 4
