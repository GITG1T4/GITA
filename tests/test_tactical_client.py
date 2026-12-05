import unittest

from gita.clients.tactical import TacticalLoginSession


class _Locator:
    def __init__(self, count=0, visible=False):
        self._count = count
        self._visible = visible
        self.first = self

    async def count(self):
        return self._count

    async def is_visible(self, timeout=0):
        return self._visible


class _Page:
    def __init__(self, *, url="", selectors=None, body_text=""):
        self.url = url
        self.selectors = selectors or {}
        self.body_text = body_text

    def locator(self, selector):
        if selector == "body":
            return _BodyLocator(self.body_text)
        return self.selectors.get(selector, _Locator())


class _BodyLocator:
    def __init__(self, text):
        self.text = text

    async def inner_text(self, timeout=0):
        return self.text


def _session(page):
    session = TacticalLoginSession(
        login_url="https://tacticalpro.co.id/auth/login",
        otp_url="https://tacticalpro.co.id/auth/otp",
        username="user",
        password="password",
        storage_state_path="sessions/test.json",
        screenshot_dir="downloads/test",
    )
    session.page = page
    return session


class TacticalLoginSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_detects_otp_from_url(self):
        session = _session(_Page(url="https://tacticalpro.co.id/auth/otp"))
        self.assertTrue(await session.is_otp_page())

    async def test_detects_otp_from_visible_otp_input(self):
        session = _session(
            _Page(
                url="https://tacticalpro.co.id/auth/challenge",
                selectors={"input[name*='otp' i]": _Locator(count=1, visible=True)},
            )
        )
        self.assertTrue(await session.is_otp_page())

    async def test_detects_otp_from_six_digit_boxes(self):
        session = _session(
            _Page(
                url="https://tacticalpro.co.id/auth/challenge",
                selectors={"input[maxlength='1']": _Locator(count=6)},
            )
        )
        self.assertTrue(await session.is_otp_page())

    async def test_detects_otp_from_page_text(self):
        session = _session(
            _Page(
                url="https://tacticalpro.co.id/auth/challenge",
                body_text="One Time Password (OTP)",
            )
        )
        self.assertTrue(await session.is_otp_page())

    async def test_login_page_is_not_misclassified_as_otp(self):
        session = _session(
            _Page(
                url="https://tacticalpro.co.id/auth/login",
                body_text="Username/NIK Password Type Login",
            )
        )
        self.assertFalse(await session.is_otp_page())


if __name__ == "__main__":
    unittest.main()
