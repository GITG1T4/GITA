import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tactical_switch import is_auto_login_on, set_auto_login


class TacticalSwitchTests(unittest.TestCase):
    def test_defaults_on_then_follows_owner_choice(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'switch.json')
            with patch.dict(os.environ, {'TACTICAL_AUTO_LOGIN_SWITCH': path}):
                self.assertTrue(is_auto_login_on())
                set_auto_login(False, 'owner')
                self.assertFalse(is_auto_login_on())
                set_auto_login(True, 'owner')
                self.assertTrue(is_auto_login_on())

    def test_unreadable_switch_keeps_auto_login_on(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'switch.json'
            path.write_text('not json', encoding='utf-8')
            with patch.dict(os.environ, {'TACTICAL_AUTO_LOGIN_SWITCH': str(path)}):
                self.assertTrue(is_auto_login_on())
