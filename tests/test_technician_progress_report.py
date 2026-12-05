import unittest
from datetime import datetime, timezone, timedelta
from technician_progress_report import build_messages, idle_duration, technician_mention

class ProgressReportTests(unittest.TestCase):
    def test_idle_uses_last_progress_and_reports_days(self):
        now=datetime(2026,10,3,12,tzinfo=timezone(timedelta(hours=7)))
        self.assertEqual(idle_duration('2026-10-02T13:49:09+07:00',now),'22 jam 10 menit')
        self.assertEqual(idle_duration('2026-09-25T03:54:56+07:00',now),'8 hari 8 jam 5 menit')
        row={'id':1,'_assignment_id':2,'main_technician_nik':'123','_last_progress_at':'2026-10-02T13:49:09+07:00'}
        text=build_messages([row],'03/10/2026 12:00 WIB')[0][0]
        self.assertIn('Tanpa progress: 22 jam 10 menit',text)

    def test_no_progress_uses_assignment_instead_of_snapshot(self):
        row={'id':1,'_assignment_id':2,'main_technician_nik':'123','_assigned_at':'2026-10-01T12:00:00+07:00','updated_at':'2026-10-03T11:59:00+07:00'}
        text=build_messages([row],'03/10/2026 12:00 WIB')[0][0]
        self.assertIn('Belum progress: 2 hari 0 jam 0 menit',text)
        self.assertIn('Dihitung sejak assign',text)

    def test_mentions_username_and_numeric_id_fallback(self):
        self.assertEqual(technician_mention({'main_technician_username':'@Wonderkiid'}),'@Wonderkiid')
        self.assertEqual(technician_mention({'main_technician_chat_id':'123','main_technician_name':'A & B'}),'<a href="tg://user?id=123">A &amp; B</a>')

if __name__=='__main__':unittest.main()
