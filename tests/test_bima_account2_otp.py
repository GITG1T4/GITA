import unittest
from pathlib import Path
import bima_auto_login as auto


class OtpIsolationTests(unittest.TestCase):
    def test_first_account_retains_existing_cooldown(self):
        self.assertEqual(auto.attempt_path(Path('/config/bima_totp.json')), Path('/config/bima_totp_attempt.json'))

    def test_second_account_has_separate_cooldown(self):
        first = auto.attempt_path(Path('/config/bima_totp.json'))
        second = auto.attempt_path(Path('/config/bima_totp_account2.json'))
        self.assertNotEqual(first, second)
        self.assertEqual(second.name, 'bima_totp_account2_attempt.json')
