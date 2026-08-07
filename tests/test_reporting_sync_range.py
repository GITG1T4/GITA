from datetime import datetime, timedelta
import unittest

import bot


class ReportingSyncRangeTests(unittest.TestCase):
    def test_wfm_manual_inclusive_end_is_advanced_for_exclusive_portal_filter(self):
        self.assertEqual(bot.wfm_exclusive_end_date("2026-08-07"), "2026-08-08")

    def test_wfm_dynamic_end_covers_the_current_operational_day(self):
        _, end = bot.reporting_wfm_sync_date_range("2026-01-01")
        expected = datetime.now(bot.LOCAL_TIMEZONE).date() + timedelta(days=1)
        self.assertEqual(end, expected.isoformat())


if __name__ == "__main__":
    unittest.main()
