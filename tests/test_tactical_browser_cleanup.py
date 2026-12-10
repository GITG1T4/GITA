import asyncio
import sys
import types
import unittest
from unittest import mock

from gita.clients.tactical import TacticalSummaryClient


class _Chromium:
    async def launch(self, **_):
        raise RuntimeError("browser launch failed")


class _Playwright:
    def __init__(self):
        self.chromium = _Chromium()
        self.stopped = False

    async def stop(self):
        self.stopped = True


class _Starter:
    def __init__(self, playwright):
        self.playwright = playwright

    async def start(self):
        return self.playwright


class TacticalBrowserCleanupTest(unittest.TestCase):
    def test_failed_browser_launch_stops_playwright_driver(self):
        playwright = _Playwright()
        fake_module = types.SimpleNamespace(async_playwright=lambda: _Starter(playwright))
        client = TacticalSummaryClient(
            login_url="https://example.test/login",
            otp_url="https://example.test/otp",
            summary_url="https://example.test/summary",
            storage_state_path="unused-state.json",
            screenshot_dir="downloads/test-tactical-cleanup",
        )
        with mock.patch.dict(sys.modules, {"playwright.async_api": fake_module}), \
                mock.patch("pathlib.Path.mkdir"):
            with self.assertRaises(RuntimeError):
                asyncio.run(client._open())
        self.assertTrue(playwright.stopped)
        self.assertIsNone(client.playwright)


if __name__ == "__main__":
    unittest.main()
