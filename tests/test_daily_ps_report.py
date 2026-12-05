import unittest
from unittest.mock import MagicMock, patch
from datetime import date
import daily_ps_report as report

class DailyPsTests(unittest.TestCase):
    def test_targets_and_hours(self):
        self.assertEqual([report.category(i) for i in [0,1,2,3,4,500]], [*report.LABELS, report.LABELS[-1]])
        self.assertEqual(report.HOURS, tuple(range(10,23)))

    def test_live_roster_changes_and_report_excludes_unscheduled_ps(self):
        store=MagicMock()
        store.normalize_nik.side_effect=lambda value: str(value or '')
        store.fetch_performance_dashboard.return_value={'technician_rows':[dict(technician_nik='1',technician_name='A',ps_count=4,ao_count=4,mo_count=0,pda_count=0,sc_count=0,sto='PLK')]}
        store.fetch_technicians.return_value=[dict(nik='2',full_name='B',sto='KSO',telegram_username='boby')]
        roster=[dict(nik='2',full_name='B',schedule_date=date(2026,10,11),status='L',id=1)]
        store.fetch_jadwal_kehadiran_for_month.side_effect=lambda *args:list(roster)
        with patch.object(report,'postgres_store',store):
            rows=report.load_day_rows(date(2026,10,11))
            self.assertEqual(len(rows),2)
            self.assertIn('Teknisi jadwal LIBUR',report.report_pages(rows,'11/10/2026')[0][1])
            roster.append(dict(nik='2',full_name='B',schedule_date=date(2026,10,11),status='M',id=2))
            rows=report.load_day_rows(date(2026,10,11))
        self.assertEqual(sum(r['ps_count'] for r in rows),4)
        pages=report.report_pages(rows,'11/10/2026')
        self.assertEqual(len(pages),1)
        self.assertIn('@boby — <b>0 PS</b>',pages[0][1])
        self.assertIn('KSO',pages[0][0])
        self.assertIn('Perlu konseling',pages[0][0])
        self.assertNotIn('>A<',pages[0][0])

    def test_off_separate_no_negative_category_and_actual_ps(self):
        rows=[dict(technician_nik='1',technician_name='Libur',scheduled_off_h=True,scheduled_on_h=False,ps_count=2,sto='PLK',category='Kurang produktif',telegram_username='off_user'),dict(technician_nik='2',technician_name='Masuk',scheduled_on_h=True,ps_count=0,sto='PLK',ao_count=0,mo_count=0,pda_count=0,sc_count=0,category='Perlu konseling')]
        document,caption=report.report_pages(rows,'today')[0]
        self.assertIn('1 teknisi MASUK',caption)
        self.assertIn('@off_user',caption)
        self.assertIn('2 PS',caption)
        self.assertIn('LIBUR',document)
        self.assertNotIn('Kurang produktif',document)
        self.assertEqual(caption.count('@off_user'),1)

if __name__=='__main__':unittest.main()
