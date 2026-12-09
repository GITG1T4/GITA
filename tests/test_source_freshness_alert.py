import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import source_freshness_alert as freshness

WIB = freshness.WIB


def at(hour, minute=0, day=9):
    return datetime(2026, 12, day, hour, minute, tzinfo=WIB)


class StaleSourceTests(unittest.TestCase):
    def test_source_updated_within_two_hours_is_fresh(self):
        self.assertEqual(freshness.stale_sources({'BIMA': at(12), 'KPRO': at(13)}, at(13, 30)), {})

    def test_source_silent_for_more_than_two_hours_is_stale(self):
        self.assertEqual(freshness.stale_sources({'BIMA': at(10), 'KPRO': at(13)}, at(12, 30)), {'BIMA': at(10)})

    def test_night_silence_counts_only_from_eight_in_the_morning(self):
        last_night = at(23, 0, day=8)
        self.assertEqual(freshness.stale_sources({'BIMA': last_night}, at(9, 30)), {})
        self.assertEqual(freshness.stale_sources({'BIMA': last_night}, at(10, 1)), {'BIMA': last_night})

    def test_no_alert_outside_watch_hours(self):
        self.assertEqual(freshness.stale_sources({'BIMA': at(12), 'KPRO': None}, at(23)), {})


class AlertDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_alert_is_sent_once_per_outage_and_again_after_recovery(self):
        bot = Mock(send_message=AsyncMock())
        updates = {'BIMA': at(9), 'KPRO': at(12)}
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(freshness, 'STATE_PATH', Path(directory) / 'state.json'), \
                patch.object(freshness, 'read_last_updates', side_effect=lambda _: dict(updates)):
            self.assertEqual(await freshness.check_and_alert(bot, None, ('owner', 'fachry'), now=at(12)), ['BIMA'])
            await freshness.check_and_alert(bot, None, ('owner', 'fachry'), now=at(12, 10))
            self.assertEqual(bot.send_message.await_count, 2)
            self.assertIn('Data BIMA', bot.send_message.await_args.kwargs['text'])
            updates['BIMA'] = at(12, 15)
            self.assertEqual(await freshness.check_and_alert(bot, None, ('owner',), now=at(12, 20)), [])
            updates['KPRO'] = at(14)
            await freshness.check_and_alert(bot, None, ('owner',), now=at(12, 20) + timedelta(hours=2))
            self.assertEqual(bot.send_message.await_count, 3)


if __name__ == '__main__':
    unittest.main()
