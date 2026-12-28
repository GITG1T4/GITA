import asyncio
from types import SimpleNamespace

import pytest

import bot
from gita.clients.tactical import TacticalAuthResult, TacticalLoginSession


def test_login_sends_captcha_photo_to_owner_without_reading_it(monkeypatch, tmp_path):
    captcha = tmp_path / 'captcha.png'
    captcha.write_bytes(b'gambar')
    replies, photos, submitted = [], [], []

    class Session:
        def __init__(self, **options):
            pass

        async def start(self):
            return TacticalAuthResult('captcha_required', captcha_path=captcha)

        async def submit_captcha(self, text):
            submitted.append(text)
            return TacticalAuthResult('otp_required')

        async def close(self):
            pass

    async def reply_text(text, **options):
        replies.append(text)

    async def reply_photo(photo, caption):
        photos.append((photo.read(), caption))

    async def no_log(*args, **options):
        pass

    monkeypatch.setenv('TACTICAL_OCR_ENGINE', 'ollama')
    monkeypatch.setattr(bot, 'TacticalLoginSession', Session)
    monkeypatch.setattr(bot, 'is_owner_user', lambda update: True)
    monkeypatch.setattr(bot, 'is_tactical_env_ready', lambda: True)
    monkeypatch.setattr(bot, 'log_bot_usage', no_log)
    message = SimpleNamespace(text='/tacticallogin', reply_text=reply_text, reply_photo=reply_photo)
    update = SimpleNamespace(message=message, effective_chat=SimpleNamespace(id=1, type='private'),
                             effective_user=SimpleNamespace(id=1))
    context = SimpleNamespace(user_data={}, bot=None)

    async def scenario():
        assert await bot.tactical_login_command(update, context) == bot.STATE_TACTICAL_CAPTCHA
        assert submitted == []
        assert [photo for photo, _ in photos] == [b'gambar']
        message.text = 'AbC'
        assert await bot.tactical_captcha_input(update, context) == bot.STATE_TACTICAL_OTP
        assert submitted == ['AbC']
        await bot.tactical_cancel(SimpleNamespace(message=None), context)

    asyncio.run(scenario())


def test_wrong_password_stops_login_and_closes_browser(monkeypatch):
    replies, closed = [], []

    class Session:
        async def submit_captcha(self, text):
            return TacticalAuthResult('locked', 'Password salah ! Salah password 3 kali akan menyebabkan user terkunci. 1')

        async def close(self):
            closed.append(True)

    async def reply_text(text, **options):
        replies.append(text)

    monkeypatch.setitem(bot.TACTICAL_LOGIN_SESSIONS, 'uji', Session())
    update = SimpleNamespace(message=SimpleNamespace(text='LIV', reply_text=reply_text))
    context = SimpleNamespace(user_data={'tactical_session_id': 'uji'})

    assert asyncio.run(bot.tactical_captcha_input(update, context)) == bot.ConversationHandler.END
    assert closed == [True] and 'uji' not in bot.TACTICAL_LOGIN_SESSIONS and context.user_data == {}
    assert 'Password salah' in replies[-1] and 'Jangan ulangi' in replies[-1]


@pytest.mark.parametrize('alert,status', [
    ('Password salah ! Salah password 3 kali akan menyebabkan user terkunci. 1', 'locked'),
    ('Password salah', 'locked'),
    ('Captcha salah', 'captcha_required'),
])
def test_client_separates_wrong_password_from_wrong_captcha(monkeypatch, tmp_path, alert, status):
    session = TacticalLoginSession(login_url='', otp_url='', username='u', password='p',
                                   storage_state_path=tmp_path / 's.json', screenshot_dir=tmp_path)
    session.page = SimpleNamespace(url='https://tacticalpro.co.id/auth/login')

    def answer(value):
        async def call(*args, **options):
            return value
        return call

    for name, value in {'_fill_captcha': None, '_click_text': None, '_wait_after_submit': None, 'is_otp_page': False,
                        'is_authenticated': False, 'has_sso_timeout': False, 'login_alert_text': alert,
                        'capture_captcha': tmp_path / 'c.png'}.items():
        monkeypatch.setattr(session, name, answer(value))

    result = asyncio.run(session.submit_captcha('ABC'))
    assert (result.status, result.message) == (status, alert)
