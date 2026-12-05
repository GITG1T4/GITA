import unittest
from datetime import date,datetime,timezone
from unittest.mock import MagicMock,patch
import briefing_rules as rules
import attendance_control as ac
import kegiatan_app as k
import technician_evaluation as evaluation

class BriefingDeadlineTests(unittest.TestCase):
 def test_effective_date_preserves_history_and_uses_wib(self):
  self.assertEqual(rules.presence_time(date(2026,11,1)).hour,8);self.assertEqual(rules.evidence_time(date(2026,11,1)).hour,9)
  self.assertEqual(rules.presence_time(date(2026,11,2)).hour,10);self.assertEqual(rules.evidence_time(date(2026,11,2)).hour,10)
  self.assertEqual(rules.presence_time(datetime(2026,11,1,18,tzinfo=timezone.utc)).hour,10)
 def context(self,hour,minute=0,checked=None):
  cur=MagicMock();cur.fetchone.side_effect=[('M',),(checked,None) if checked else None]
  return k.rule_context(cur,{'id':1,'nik':'001','full_name':'Test'},datetime(2026,11,2,hour,minute,tzinfo=k.TZ))
 def test_presence_before_10_and_closed_at_10(self):
  self.assertTrue(self.context(9,59)['can_present']);self.assertFalse(self.context(10)['can_present'])
  self.assertEqual(self.context(9)['presence_deadline'],'10:00 WIB');self.assertEqual(self.context(9)['evidence_deadline'],'10:00 WIB')
 def test_checked_in_technician_can_finish_evidence_late(self):
  result=self.context(10,15,datetime(2026,11,2,9,50,tzinfo=k.TZ));self.assertTrue(result['can_present']);self.assertTrue(result['evidence_late']);self.assertFalse(self.context(9,59)['evidence_late'])
 def test_record_activity_cutoff_never_writes_after_deadline(self):
  with patch.object(ac,'_rows',return_value=[{'status':'M'}]) as rows:
   ac.record_activity(1,datetime(2026,11,2,9,59,tzinfo=ac.TZ));self.assertEqual(rows.call_count,2)
  with patch.object(ac,'_rows') as rows:
   with self.assertRaisesRegex(ValueError,'10:00'):ac.record_activity(1,datetime(2026,11,2,10,tzinfo=ac.TZ))
   rows.assert_not_called()
 def test_projection_pending_before_10_and_evidence_not_late_at_930(self):
  target=date(2026,11,2);tech=[{'id':1,'nik':'001','full_name':'Test'}];schedule=[{'nik':'001','schedule_date':target,'status':'M'}];proof=[{'technician_id':1,'submitted_at':datetime(2026,11,2,9,30,tzinfo=ac.TZ),'validation_status':'VALID'}]
  row=ac.assemble(target,tech,schedule,[],proof,[],[],datetime(2026,11,2,9,59,tzinfo=ac.TZ))[0]
  self.assertEqual(row['activity_status'],'PENDING');self.assertEqual(row['evidence_late'],0)
  row=ac.assemble(target,tech,schedule,[],proof,[],[],datetime(2026,11,2,10,tzinfo=ac.TZ))[0];self.assertEqual(row['activity_status'],'ABSENT')
 def test_evaluation_gives_full_evidence_credit_before_10(self):
  day=date(2026,11,2);tech={'id':1,'nik':'001','full_name':'Test'};schedules={day:{'status':'M'}};actual={day:{'is_present':True,'presence_at':datetime(2026,11,2,7,tzinfo=ac.TZ)}};activities={day:{'checked_in_at':datetime(2026,11,2,9,30,tzinfo=ac.TZ)}};proof={day:{'submitted_at':datetime(2026,11,2,9,45,tzinfo=ac.TZ),'validation_status':'VALID'}}
  result=evaluation.calculate(tech,day,day,3,schedules,actual,{},activities,proof,[],datetime(2026,11,2,11,tzinfo=ac.TZ));self.assertEqual(result['activity_score'],100)

if __name__=='__main__':unittest.main()
