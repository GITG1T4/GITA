import asyncio

from telegram.error import NetworkError

from ont_mission import tactical_menu


class FlakyMessage:
    def __init__(self, failures):
        self.failures = failures
        self.sent = []

    async def reply_text(self, text):
        if self.failures:
            self.failures -= 1
            raise NetworkError('httpx.ReadError')
        self.sent.append(text)


def run_reply(message, monkeypatch):
    async def skip_sleep(seconds):
        return None

    monkeypatch.setattr(tactical_menu.asyncio, 'sleep', skip_sleep)
    return asyncio.run(tactical_menu.reply_after_saved_login(message, 'tersimpan'))


def test_saved_login_reply_retries_after_network_error(monkeypatch):
    message = FlakyMessage(failures=2)

    assert run_reply(message, monkeypatch) is True
    assert message.sent == ['tersimpan']


def test_saved_login_reply_never_raises_after_saved_session(monkeypatch):
    message = FlakyMessage(failures=5)

    assert run_reply(message, monkeypatch) is False
    assert message.sent == []
