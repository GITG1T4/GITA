import unittest
from datetime import datetime,date
from unittest.mock import patch
import monthly_discipline as m
import attendance_control as ac
D=date(2026,11,2)
NOW=datetime(2026,11,2,14,tzinfo=m.TZ)
class MonthlyDisciplineTests(unittest.TestCase):
 def base(self,**kw):
  data=dict(technicians=[{'id':1,'nik':'001','full_name':'A','telegram_username':'teknisiA'}],schedules=[{'nik':'001','schedule_date':D,'status':'M'}],tactical=[],lensa=[],checkins=[],proofs=[]);data.update(kw);return m.project(NOW,**data)
 def test_verified_absence_counts_once_not_three_times(self):
  result=self.base(tactical=[{'nik':'001','status_date':D,'is_present':False,'attendance_code':'A','last_sync_at':NOW}]);self.assertEqual(result[0]['counts']['absent'],1);self.assertEqual(result[0]['total'],1)
 def test_lensa_lateness_and_missing_briefing_are_distinct_incidents(self):
  result=self.base(lensa=[{'technician_id':1,'attendance_date':D,'keterangan':'HADIR','input_timestamp':NOW.replace(hour=7,minute=15)}]);self.assertEqual(result[0]['counts']['late'],1);self.assertEqual(result[0]['counts']['briefing'],1);self.assertEqual(result[0]['total'],2)
 def test_missing_activity_never_also_counts_missing_evidence(self):
  r=self.base()[0];self.assertEqual(r['counts']['briefing'],1);self.assertEqual(r['counts']['missing_evidence'],0)
 def test_present_missing_evidence_and_late_evidence_are_exclusive(self):
  check=[{'technician_id':1,'activity_date':D,'checked_in_at':NOW.replace(hour=9)}]
  r=self.base(checkins=check)[0];self.assertEqual(r['counts']['missing_evidence'],1);self.assertEqual(r['total'],1)
  proof=[{'technician_id':1,'briefing_date':D,'submitted_at':NOW.replace(hour=10,minute=2),'validation_status':'VALID'}]
  r=self.base(checkins=check,proofs=proof)[0];self.assertEqual(r['counts']['late_evidence'],1);self.assertEqual(r['counts']['missing_evidence'],0)
 def test_excused_unscheduled_sunday_and_unverified_absence(self):
  self.assertEqual(self.base(schedules=[{'nik':'001','schedule_date':D,'status':'L'}]),[])
  self.assertEqual(self.base(lensa=[{'technician_id':1,'attendance_date':D,'keterangan':'IZIN'}]),[])
  check=[{'technician_id':1,'activity_date':D,'checked_in_at':NOW.replace(hour=9)}];proof=[{'technician_id':1,'briefing_date':D,'submitted_at':NOW.replace(hour=9,minute=30),'validation_status':'VALID'}]
  self.assertEqual(self.base(checkins=check,proofs=proof,tactical=[{'nik':'001','status_date':D,'is_present':False,'attendance_code':'A'}]),[])
  self.assertEqual(self.base(schedules=[{'nik':'001','schedule_date':date(2026,11,1),'status':'M'}]),[])
 def test_pending_and_conflicting_activity_are_excluded(self):
  data=dict(technicians=[{'id':1,'nik':'001'}],schedules=[{'nik':'001','schedule_date':D,'status':'M'}],tactical=[],lensa=[],checkins=[],proofs=[])
  self.assertEqual(m.project(NOW.replace(hour=9,minute=59),**data),[])
  self.assertEqual(self.base(checkins=[{'technician_id':1,'activity_date':D,'checked_in_at':NOW,'absence_reason':'private'}]),[])
 def test_month_date_window_latest_schedule_and_duplicate_rows(self):
  schedule=[{'id':1,'nik':'001','schedule_date':D,'status':'M'},{'id':2,'nik':'001','schedule_date':D,'status':'L'}];self.assertEqual(self.base(schedules=schedule),[])
  r=self.base(schedules=[{'nik':'001','schedule_date':date(2026,10,31),'status':'M'},{'nik':'001','schedule_date':date(2026,11,3),'status':'M'}]);self.assertEqual(r,[])
  r=self.base(lensa=[{'id':1,'technician_id':1,'attendance_date':D,'keterangan':'HADIR','is_late':True}]*2);self.assertEqual(r[0]['counts']['late'],1)
 def test_top_five_only_nonzero_sorted_by_total_then_name(self):
  techs=[{'id':i,'nik':str(i),'full_name':str(i)} for i in range(1,8)];schedule=[{'nik':str(i),'schedule_date':D,'status':'M'} for i in range(1,7)];result=self.base(technicians=techs,schedules=schedule);self.assertEqual([r['id'] for r in result],[1,2,3,4,5]);self.assertNotIn(7,[r['id'] for r in result])
 def test_section_has_counts_no_percent_and_no_overview(self):
  rows=self.base()
  with patch.object(m,'collect',return_value=rows):text='\n'.join(m.section(NOW,{1}))
  self.assertIn('5 TEKNISI PRIORITAS PEMBINAAN',text);self.assertIn('01/11/2026–02/11/2026',text);self.assertIn('@teknisiA — Tidak briefing 1×',text);self.assertNotIn('%',text)
 def test_section_failure_never_calls_unknown_clean_record(self):
  with patch.object(m,'collect',side_effect=RuntimeError('secret')):text='\n'.join(m.section(NOW,{1}))
  self.assertIn('belum terverifikasi',text);self.assertNotIn('secret',text)
 def test_only_hour_14_adds_section_and_preserves_outbox(self):
  row=dict(id=1,schedule='M',present=True,attendance='Hadir',activity_present=True,evidence_time=NOW,sppd='—',reason='',username='test',name='Test')
  with patch.object(ac,'overview',return_value={'rows':[row],'activity':'Briefing'}),patch.object(ac,'_rows') as queue,patch.object(m,'section',return_value=['','TOP5']) as section:
   for hour in [5,8]:ac.queue_report(NOW.replace(hour=hour))
   section.assert_not_called();ac.queue_report(NOW);section.assert_called_once_with(NOW,{1});self.assertIn('TOP5',''.join(c.args[1][-1] for c in queue.call_args_list))
if __name__=='__main__':unittest.main()
