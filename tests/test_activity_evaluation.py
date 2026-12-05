import unittest
from datetime import date,datetime
from activity_evaluation import summarize,fingerprint
from technician_evaluation import calculate,TZ
class ActivityRanking(unittest.TestCase):
 def setUp(self):
  self.day=date(2026,11,3);self.now=datetime(2026,11,5,12,tzinfo=TZ);self.schedule={self.day:{'status':'M'}};self.actual={self.day:{'is_present':True,'presence_at':datetime(2026,11,3,7,tzinfo=TZ)}};self.check={self.day:{'absence_reason':'Mendahulukan WO urgent'}};self.proof={self.day:{'absence_note':'Mendahulukan WO urgent'}}
 def summary(self,decision=None,changed=False):
  reviews={}
  if decision:reviews[self.day]={'decision':decision,'source_hash':fingerprint(1,self.day,self.check[self.day],self.proof[self.day]),'revision':1}
  if changed:self.check[self.day]['absence_reason']='Alasan berubah'
  return summarize(1,self.day,self.day,self.schedule,self.actual,self.check,self.proof,reviews,self.now)
 def test_reason_pending_not_automatic_excuse_or_penalty(self):
  r=self.summary();self.assertEqual((r['present'],r['urgent'],r['absent'],r['pending'],r['score_required']),(0,0,0,1,0))
 def test_approved_urgent_is_neither_present_nor_violation(self):
  r=self.summary('APPROVED_URGENT');self.assertEqual((r['present'],r['urgent'],r['absent'],r['score_required']),(0,1,0,0))
 def test_rejected_absence_counts(self):
  r=self.summary('REJECTED');self.assertEqual((r['absent'],r['score_required'],r['pending']),(1,1,0))
 def test_changed_reason_invalidates_approval(self):
  r=self.summary('APPROVED_URGENT',True);self.assertEqual(r['urgent'],0);self.assertEqual(r['pending'],1);self.assertTrue(r['days'][0]['stale'])
 def test_missing_reason_counts_after_cutoff(self):
  self.check={};self.proof={};self.assertEqual(self.summary()['absent'],1)
 def test_today_before_deadline_is_not_absent(self):
  self.now=datetime(2026,11,3,9,tzinfo=TZ);r=self.summary();self.assertEqual((r['waiting'],r['absent'],r['pending']),(1,0,0))
 def test_official_exemption_and_non_schedule_not_required(self):
  self.actual[self.day]['attendance_code']='I';self.assertEqual(self.summary()['required'],0)
 def test_urgent_review_never_changes_attendance_score(self):
  tech={'id':1,'nik':'1','full_name':'Fixture'};review={self.day:{'decision':'APPROVED_URGENT','source_hash':fingerprint(1,self.day,self.check[self.day],self.proof[self.day])}}
  args=(tech,self.day.replace(day=1),self.day,10,self.schedule,self.actual,{},self.check,self.proof,[],self.now)
  before=calculate(*args);after=calculate(*args,reviews=review)
  self.assertEqual(before['attendance_score'],after['attendance_score']);self.assertEqual(before['present'],after['present']);self.assertEqual(after['activity_summary']['urgent'],1)
 def test_categories_and_evidence_late(self):
  self.check[self.day]={'checked_in_at':datetime(2026,11,3,9,tzinfo=TZ)};self.proof[self.day]={'submitted_at':datetime(2026,11,3,10,1,tzinfo=TZ),'validation_status':'VALID'};r=self.summary();self.assertEqual((r['briefing'],r['present'],r['evidence_valid'],r['evidence_late'],r['proof_value']),(1,1,1,1,.5))
if __name__=='__main__':unittest.main()
