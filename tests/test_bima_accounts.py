import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
import bima_accounts as a


class AccountTests(unittest.TestCase):
    def base(self):
        return dict(WFM_USERNAME='first', WFM_PASSWORD='private', WFM_USER_DATA_DIR=Path('profile1'),
                    WFM_STORAGE_STATE='profile1/storage_state.json', WFM_LOGIN_SCREENSHOT_DIR=Path('screen1'),
                    BIMA_TOTP_CONFIG_FILE='totp1.json')

    def test_separate_sessions_and_credentials(self):
        first = a.profile('1', self.base(), {})
        second = a.profile('2', self.base(), {'WFM_ACCOUNT_2_USERNAME':'second','WFM_ACCOUNT_2_PASSWORD':'private2'})
        self.assertNotEqual(first['WFM_USER_DATA_DIR'], second['WFM_USER_DATA_DIR'])
        self.assertNotEqual(first['BIMA_TOTP_CONFIG_FILE'], second['BIMA_TOTP_CONFIG_FILE'])
        self.assertEqual(first['WFM_USERNAME'], 'first')
        self.assertEqual(second['WFM_USERNAME'], 'second')

    def test_same_profile_denied(self):
        with self.assertRaises(ValueError):
            a.profile('2', self.base(), {'WFM_ACCOUNT_2_USER_DATA_DIR':'profile1'})

    def test_json_quota_marked_and_rejected_without_rotation(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(a, 'ROOT', Path(folder)), patch.dict(a.os.environ, {'WFM_USERNAME':'first'}):
            export = Path(folder)/'export.xlsx'
            export.write_text(json.dumps({'code':'429','message':'quota reached'}))
            with self.assertRaisesRegex(RuntimeError, 'BIMA_EXPORT_QUOTA'):a.validate_export(export)
            with self.assertRaisesRegex(RuntimeError, 'BIMA_EXPORT_QUOTA'):a.require_export_available()
            with patch.dict(a.os.environ, {'WFM_USERNAME':'other'}):a.require_export_available()
            self.assertEqual(a.os.environ['WFM_USERNAME'], 'first')

    def test_busy_switch_denied(self):
        lock = SimpleNamespace(locked=lambda:True)
        update = SimpleNamespace(effective_message=SimpleNamespace(reply_text=AsyncMock()),effective_chat=SimpleNamespace(type='private'))
        config={'is_primary_owner_user':lambda u:True,'BROWSER_AUTOMATION_LOCK':lock}
        asyncio.run(a.account_command(update,SimpleNamespace(args=['2']),config))
        self.assertNotIn('BIMA_ACTIVE_ACCOUNT',config)

    def test_outsider_cannot_view_or_switch(self):
        update=SimpleNamespace(effective_message=SimpleNamespace(reply_text=AsyncMock()))
        asyncio.run(a.account_command(update, SimpleNamespace(args=['2']), {'is_primary_owner_user':lambda u:False}))
        self.assertIn('owner utama',update.effective_message.reply_text.call_args.args[0])

    def test_restart_restores_slot_without_mixing_first_account(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(a,'ROOT',Path(folder)), patch.object(a,'STATE',Path(folder)/'account.json'), patch.object(Path,'home',return_value=Path(folder)), patch.dict(a.os.environ, {'WFM_ACCOUNT_2_USERNAME':'second','WFM_ACCOUNT_2_PASSWORD':'p2'}, clear=True):
            a.atomic_json(a.STATE,{'account':'2'})
            config=self.base()
            a.initialize(config)
            self.assertEqual(config['BIMA_ACTIVE_ACCOUNT'],'2')
            self.assertEqual(config['BIMA_ACCOUNT_BASE']['WFM_USERNAME'],'first')
            self.assertEqual(a.os.environ['WFM_STORAGE_STATE'],config['WFM_STORAGE_STATE'])

    def test_reload_after_selecting_second_keeps_original_first_profile(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(a,'ROOT',Path(folder)), patch.object(a,'STATE',Path(folder)/'account.json'), patch.dict(a.os.environ,{'WFM_ACCOUNT_2_USERNAME':'second','WFM_ACCOUNT_2_PASSWORD':'p2'}):
            (Path(folder)/'.env').write_text('WFM_USERNAME=first\nWFM_PASSWORD=p1\n',encoding='utf-8')
            a.atomic_json(a.STATE,{'account':'2'})
            first=self.base();a.initialize(first)
            self.assertEqual(first['BIMA_ACTIVE_ACCOUNT'],'2')
            reloaded={k:a.os.environ.get(k,'') for k in self.base()}
            a.initialize(reloaded)
            self.assertEqual(reloaded['BIMA_ACCOUNT_BASE']['WFM_USERNAME'],'first')
            self.assertEqual(reloaded['BIMA_ACCOUNT_BASE']['WFM_USER_DATA_DIR'],Path('.wfm-browser'))
            self.assertEqual(reloaded['BIMA_ACTIVE_ACCOUNT'],'2')

    def test_large_worksheet_only_first_rows_are_read(self):
        import zipfile
        with tempfile.TemporaryDirectory() as folder:
            export=Path(folder)/'large.xlsx'
            with zipfile.ZipFile(export,'w',compression=zipfile.ZIP_DEFLATED) as z:
                # Invalid tail would fail a full-tree parse; it must not be read
                # merely to establish that the worksheet contains two rows.
                z.writestr('xl/worksheets/sheet1.xml','<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"/><row r="2"/>'+' '*1000000+'<bad-tail')
            self.assertTrue(a.export_has_data_rows(export))

    def test_valid_binary_not_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            export=Path(folder)/'data.xlsx';export.write_bytes(b'PK\x03\x04binary')
            a.validate_export(export)
