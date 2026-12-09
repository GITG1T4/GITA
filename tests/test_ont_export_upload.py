import unittest

from ont_mission.ont_export_upload import failure_reason, format_preview, format_saved, last_json, signed

PREVIEW = {'state': 'PREVIEW', 'rows': 16540, 'previous_rows': 16536, 'added': 4, 'removed': 0, 'changed': 37,
           'status': {'open': [12720, -20], 'assign': [3290, 2], 'kendala': [150, 7], 'complete': [378, 15], 'close': [2, 0]},
           'large_drop': False}


class OntExportUploadTests(unittest.TestCase):
    def test_preview_shows_totals_changes_and_status_deltas(self):
        text = format_preview('export.xlsx', PREVIEW)
        self.assertIn('WO: 16.540 (sebelumnya 16.536) • baru 4 • hilang 0', text)
        self.assertIn('Status berubah: 37 WO', text)
        self.assertIn('Open: 12.720 (−20)', text)
        self.assertIn('Close: 2 (±0)', text)
        self.assertNotIn('⚠️', text)

    def test_preview_warns_on_large_drop(self):
        self.assertIn('⚠️', format_preview('export.xlsx', {**PREVIEW, 'removed': 500, 'large_drop': True}))

    def test_saved_message_reports_history_and_dapros(self):
        text = format_saved({'state': 'VERIFIED', 'source_rows': 16540, 'added': 4, 'removed': 0, 'history': 12, 'dapros': 956}, PREVIEW)
        self.assertIn('16.540 WO • 37 status berubah', text)
        self.assertIn('Histori harian: 12 • DAPROS: 956', text)

    def test_pipeline_output_parsing(self):
        self.assertEqual(last_json('log line\n{"state": "PREVIEW"}\n'), {'state': 'PREVIEW'})
        self.assertIsNone(last_json('no json here'))
        self.assertEqual(failure_reason('ONT_UPLOAD_FAILED: ONT_EXPORT_HEADERS_INVALID'), 'ONT_EXPORT_HEADERS_INVALID')
        self.assertEqual(signed(3), '+3')
