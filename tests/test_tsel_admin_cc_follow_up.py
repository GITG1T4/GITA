import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openpyxl import Workbook

from ont_mission.tsel import InvalidWorkbook
from ont_mission.tsel_admin_cc import SOURCE, follow_up_rows, plan_admin_cc

HEADER = ['No. Internet', 'MSISDN', '', '', '', '', '', 'Lat / Long', '', 'Hasil Call', 'Note Not Contacted',
          'Hasil Caring', 'No. Tiket DSC', 'No. Tiket Insera', 'Nama Agent', 'Alasan', '', '']


def sheet_with(call, note, decision):
    book = Workbook()
    sheet = book.active
    sheet.append(HEADER)
    row = ['161401200001'] + [None] * 17
    row[9], row[10], row[11] = call, note, decision
    sheet.append(row)
    return sheet


class FollowUpCallStatusTests(unittest.TestCase):
    def test_plain_not_contacted_maps_to_call_again(self):
        mapped = list(follow_up_rows(sheet_with('Not Contacted', None, None)))
        self.assertEqual(mapped[0][35], 'Not Contacted')

    def test_rna_still_maps_to_rna(self):
        mapped = list(follow_up_rows(sheet_with('Not Contacted', 'RNA (Ring Not Answer)', None)))
        self.assertEqual(mapped[0][35], 'RNA')

    def test_unknown_combination_is_still_rejected(self):
        with self.assertRaises(InvalidWorkbook):
            list(follow_up_rows(sheet_with('Contacted', 'RNA (Ring Not Answer)', None)))


class AdminPreviewTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'random.xlsx'
        self.key = '161401200001'
        self.old = [self.key] + [''] * 25
        self.sheet = sheet_with('Contacted', None, 'Setuju')
        self.sheet['R1'] = 'Updated At'
        self.sheet['R2'] = '2026-12-13 10:00:00'

    def plan(self):
        self.sheet.parent.save(self.path)
        return plan_admin_cc(self.path, [self.old], {self.key: 'open'})

    def test_reordered_and_renamed(self):
        book = self.sheet.parent
        book.create_sheet('Pivot', 0)
        self.sheet.title = 'Renamed'
        for row in self.sheet.rows:
            row[0].value, row[9].value = row[9].value, row[0].value
        self.sheet.insert_rows(1)
        changes, stats = self.plan()
        self.assertEqual(stats['matched'], 1)
        self.assertIn((6, 13, '', 'Setuju'), changes)

    def test_conflict_does_not_write_any_cell(self):
        self.sheet['K2'] = 'Nomor tidak dapat dihubungi'
        self.sheet['L2'] = None
        self.sheet['B2'] = 'dummy'
        changes, stats = self.plan()
        self.assertEqual(changes, [])
        self.assertEqual(stats['conflicting_call_skipped'], 1)

    def test_existing_and_newer(self):
        for idx, value in [(16, '2026-12-14 10:00:00'), (11, 'Not Contacted'),
                           (12, 'Tidak Setuju'), (23, 'Manual TL'), (22, 'Manual TL')]:
            self.old[idx] = value
            self.assertEqual(self.plan()[0], [])
            self.old[idx] = ''

    def test_duplicate_number(self):
        self.sheet.append([self.key])
        with self.assertRaisesRegex(InvalidWorkbook, 'DUPLICATE_ADMIN_CC_KEY'):
            self.plan()

    def test_duplicate_header(self):
        self.sheet['C1'] = 'NO INTERNET'
        with self.assertRaisesRegex(InvalidWorkbook, 'DUPLICATE_HEADER'):
            self.plan()

    def test_formula(self):
        self.sheet['B2'] = '=1'
        with self.assertRaisesRegex(InvalidWorkbook, 'FORMULA_IN_SOURCE'):
            self.plan()

    def test_replacement_ont(self):
        self.sheet = Workbook().active
        self.sheet.title = 'Replacement Ont'
        self.sheet.append([SOURCE.get(i, '') for i in range(36)])
        self.sheet.append([self.key] + [''] * 34 + ['RNA'])
        self.assertIn((6, 14, '', 'RNA'), self.plan()[0])

    @patch('ont_mission.tsel_admin_bot.gspread.service_account')
    def test_manual_change_aborts_before_write(self, service):
        from ont_mission.tsel_admin_bot import import_file
        self.sheet.parent.save(self.path)
        book = service.return_value.open_by_key.return_value
        snapshot = book.get_worksheet_by_id.return_value
        snapshot.title = 'TSEL IMPORT SNAPSHOT'
        snapshot.get.return_value = [self.old]
        master = [[self.key, '', '', 'open']]
        book.worksheet.return_value.get.side_effect = [master, [['']], master, [['TL']]]
        with self.assertRaisesRegex(ValueError, 'SNAPSHOT_CHANGED_SINCE_PLAN'):
            import_file(self.path, 'dummy', self.path.parent)
        book.batch_update.assert_not_called()

    @patch('ont_mission.tsel_admin_bot.gspread.service_account')
    def test_preview_readonly(self, service):
        from ont_mission.tsel_admin_bot import import_file
        self.sheet.parent.save(self.path)
        book = service.return_value.open_by_key.return_value
        snapshot = book.get_worksheet_by_id.return_value
        snapshot.title = 'TSEL IMPORT SNAPSHOT'
        snapshot.get.return_value = [self.old]
        book.worksheet.return_value.get.return_value = [[self.key, '', '', 'open']]
        self.assertEqual(import_file(self.path, 'dummy', None, preview=True)[1], 1)
        self.assertTrue(service.call_args.kwargs['scopes'][0].endswith('.readonly'))
        book.batch_update.assert_not_called()


if __name__ == '__main__':
    unittest.main()
