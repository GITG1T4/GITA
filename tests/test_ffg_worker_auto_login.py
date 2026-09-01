import os
import inspect
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import requests

import ffg_worker


class FakeLocator:
    def __init__(self, page, kind):
        self.page = page
        self.kind = kind
        self.value = ""

    async def count(self):
        return 1

    async def fill(self, value):
        self.value = value

    async def click(self):
        self.page.url = ffg_worker.MASS_URL


class FakePage:
    def __init__(self):
        self.url = "https://maintenance-bppn.treg6.my.id/login"
        self.username = FakeLocator(self, "username")
        self.password = FakeLocator(self, "password")
        self.button = FakeLocator(self, "button")

    async def goto(self, url, **kwargs):
        self.url = "https://maintenance-bppn.treg6.my.id/login"

    def get_by_placeholder(self, value):
        return self.username if value == "Enter username" else self.password

    def get_by_role(self, role, name):
        return self.button

    async def wait_for_url(self, predicate, **kwargs):
        assert predicate(self.url)

    async def wait_for_load_state(self, state):
        return None


class FakeContext:
    def __init__(self):
        self.cookies_cleared = False

    async def clear_cookies(self):
        self.cookies_cleared = True

    async def storage_state(self):
        return {"cookies": [{"name": "session", "value": "new"}], "origins": []}


class FfgWorkerAutoLoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_auto_login_fills_verified_form_and_saves_session(self):
        page = FakePage()
        context = FakeContext()
        import tempfile

        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "state.json"
            with (
                patch.dict(os.environ, {"FFG_USERNAME": "operator", "FFG_PASSWORD": "secret"}),
                patch.object(ffg_worker, "STORAGE_STATE_PATH", state_path),
                patch.object(ffg_worker, "AUTO_LOGIN_ENABLED", True),
            ):
                result = await ffg_worker.auto_login_ukur_massal(context, page, reason="test")

            self.assertTrue(result)
            self.assertEqual(page.username.value, "operator")
            self.assertEqual(page.password.value, "secret")
            self.assertTrue(state_path.exists())
            self.assertIn('"session"', state_path.read_text(encoding="utf-8"))

    async def test_auto_login_stops_when_credentials_are_missing(self):
        page = FakePage()
        with (
            patch.dict(os.environ, {"FFG_USERNAME": "", "FFG_PASSWORD": ""}),
            patch.object(ffg_worker, "AUTO_LOGIN_ENABLED", True),
        ):
            result = await ffg_worker.auto_login_ukur_massal(FakeContext(), page, reason="test")

        self.assertFalse(result)
        self.assertEqual(page.username.value, "")
        self.assertEqual(page.password.value, "")

    async def test_forced_recovery_clears_old_cookies_before_login(self):
        page = FakePage()
        context = FakeContext()
        import tempfile

        with tempfile.TemporaryDirectory() as temp_dir:
            with (
                patch.dict(os.environ, {"FFG_USERNAME": "operator", "FFG_PASSWORD": "secret"}),
                patch.object(ffg_worker, "STORAGE_STATE_PATH", Path(temp_dir) / "state.json"),
                patch.object(ffg_worker, "AUTO_LOGIN_ENABLED", True),
            ):
                result = await ffg_worker.auto_login_ukur_massal(
                    context, page, reason="server paused auth", force_login=True,
                )
        self.assertTrue(result)
        self.assertTrue(context.cookies_cleared)

    async def test_worker_main_has_self_recovery_supervisor(self):
        source = inspect.getsource(ffg_worker.main)
        self.assertIn("while True", source)
        self.assertIn("WORKER_RESTART_SECONDS", source)

    async def test_api_request_retries_transient_network_failure(self):
        response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"ok": True, "job": None},
        )
        with (
            patch.object(ffg_worker, "API_BASE_URL", "https://example.test"),
            patch.object(ffg_worker, "API_TOKEN", "token"),
            patch.object(ffg_worker, "API_REQUEST_RETRIES", 2),
            patch.object(ffg_worker.time, "sleep"),
            patch.object(
                ffg_worker.requests, "post",
                side_effect=[requests.ConnectionError("dns"), response],
            ) as post,
        ):
            result = ffg_worker.api_request("/claim", {})
        self.assertTrue(result["ok"])
        self.assertEqual(post.call_count, 2)


if __name__ == "__main__":
    unittest.main()
