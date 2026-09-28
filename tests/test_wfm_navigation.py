import unittest
from unittest.mock import Mock

from wfm_downloader import goto_best_effort


class WfmNavigationTests(unittest.TestCase):
    def test_uses_dom_ready_before_short_network_idle_wait(self):
        page = Mock()
        goto_best_effort(page, "https://example.test/workorder", 120_000, "WFM")
        page.goto.assert_called_once_with(
            "https://example.test/workorder", wait_until="domcontentloaded", timeout=120_000
        )
        page.wait_for_load_state.assert_called_once_with("networkidle", timeout=15_000)

    def test_keeps_working_when_network_stays_open(self):
        page = Mock()
        page.wait_for_load_state.side_effect = TimeoutError("still streaming")
        goto_best_effort(page, "https://example.test/workorder", 20_000, "WFM")
        page.wait_for_timeout.assert_called_once_with(1500)


if __name__ == "__main__":
    unittest.main()
