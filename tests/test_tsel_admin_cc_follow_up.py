import unittest

from openpyxl import Workbook

from ont_mission.tsel import InvalidWorkbook
from ont_mission.tsel_admin_cc import follow_up_rows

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


if __name__ == '__main__':
    unittest.main()
