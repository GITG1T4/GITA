import unittest
from datetime import datetime,date,timezone
from unittest.mock import MagicMock
from flask import Flask,session,redirect
import assignment_attendance as a

class AttendanceProjectionTests(unittest.TestCase):
 def setUp(self):self.day=date(2026,11,2);self.tech=[{'id':1,'nik':'101','active':True},{'id':2,'nik':'102','active':True},{'id':3,'nik':'103','active':True}]
 def test_explicit_presence_and_late_lensa_are_independent(self):
  out=a.project(self.tech,[{'technician_id':1,'attendance_date':self.day,'keterangan':'HADIR','status_absen':'TELAT ABSEN'}],[{'technician_id':1,'activity_date':self.day,'checked_in_at':datetime(2026,11,2,7,tzinfo=a.TZ)}],[],self.day)
  self.assertEqual(out['1']['briefing']['state'],'present');self.assertEqual(out['1']['lensa']['state'],'present');self.assertTrue(out['1']['lensa']['late'])
  self.assertEqual(out['2']['briefing']['state'],'not_recorded');self.assertEqual(out['2']['lensa']['state'],'not_recorded')
 def test_absent_and_lensa_login_failure_are_not_conflated(self):
  out=a.project(self.tech,[{'technician_id':1,'attendance_date':self.day,'keterangan':'GAGAL LOGIN'},{'technician_id':2,'attendance_date':self.day,'keterangan':'LIBUR'}],[{'technician_id':1,'activity_date':self.day,'absence_reason':'private reason'}],[],self.day)
  self.assertEqual(out['1']['briefing']['state'],'absent');self.assertEqual(out['1']['lensa']['state'],'blocked');self.assertEqual(out['2']['lensa']['state'],'absent');self.assertNotIn('private reason',str(out))
 def test_evidence_alone_does_not_imply_activity_presence(self):
  proof=[{'technician_id':1,'briefing_date':self.day,'validation_status':'VALID','evidence_file_path':'SECRET'}]
  out=a.project(self.tech,[],[],proof,self.day);self.assertEqual(out['1']['briefing']['state'],'not_recorded');self.assertNotIn('SECRET',str(out))
 def test_source_failure_unknown_and_explicit_activity_still_usable(self):
  ready={'lensa':False,'activities':True,'briefings':False}
  out=a.project(self.tech,[],[{'technician_id':1,'activity_date':self.day,'checked_in_at':'2026-11-02T07:00:00+07:00'}],[],self.day,ready=ready)
  self.assertEqual(out['1']['briefing']['state'],'present');self.assertEqual(out['2']['briefing']['state'],'unverified');self.assertEqual(out['1']['lensa']['state'],'unverified')
 def test_latest_today_wins_and_conflicts_are_unknown(self):
  records=[{'id':1,'technician_id':1,'attendance_date':self.day,'keterangan':'HADIR','input_timestamp':'2026-11-02T00:05:00Z'}, {'id':2,'technician_id':1,'attendance_date':self.day,'keterangan':'IZIN','input_timestamp':'2026-11-02T07:10:00+07:00'}, {'id':9,'technician_id':2,'attendance_date':'2026-11-01','keterangan':'HADIR'}]
  out=a.project(self.tech,records,[{'technician_id':1,'activity_date':self.day,'checked_in_at':'2026-11-02T07:00:00+07:00','absence_reason':'later correction'}],[],self.day)
  self.assertEqual(out['1']['lensa']['state'],'absent');self.assertEqual(out['2']['lensa']['state'],'not_recorded');self.assertEqual(out['1']['briefing']['state'],'unverified')
 def test_stable_identity_ignores_name_and_conflicting_nik(self):
  rows=[{'technician_id':1,'nik':'102','attendance_date':self.day,'keterangan':'HADIR'},{'technician_id':999,'nik':'103','attendance_date':self.day,'keterangan':'HADIR'},{'full_name':'same name','attendance_date':self.day,'keterangan':'HADIR'}]
  out=a.project(self.tech,rows,[],[],self.day);self.assertEqual(out['1']['lensa']['state'],'not_recorded');self.assertEqual(out['2']['lensa']['state'],'not_recorded');self.assertEqual(out['3']['lensa']['state'],'present')
 def test_duplicate_nik_and_archived_records_never_match_by_name(self):
  tech=self.tech+[{'id':4,'nik':'103','active':True},{'id':5,'nik':'105','active':False}];rows=[{'technician_id':999,'nik':'103','attendance_date':self.day,'keterangan':'HADIR'}]
  out=a.project(tech,rows,[],[],self.day);self.assertNotIn('5',out);self.assertEqual(out['3']['lensa']['state'],'not_recorded')
 def test_tactical_presence_matches_schedule_and_overrides_missing_local(self):
  store=MagicMock();store.fetch_tactical_status_for_date.return_value=[{'nik':'101','status_date':self.day,'is_present':True,'attendance_code':'MASUK','presence_at':datetime(2026,11,2,5,42,tzinfo=a.TZ)}];store.fetch_tactical_monthly_presence.return_value=[];store.fetch_attendance_for_date.return_value=[]
  rows=a.read_lensa(store,self.day);out=a.project(self.tech,rows,[],[],self.day)
  self.assertEqual(out['1']['lensa']['state'],'present');self.assertFalse(out['1']['lensa']['late'])
 def test_planned_schedule_alone_is_not_presence(self):
  store=MagicMock();store.fetch_tactical_status_for_date.return_value=[];store.fetch_tactical_monthly_presence.return_value=[];store.fetch_attendance_for_date.return_value=[]
  self.assertEqual(a.read_lensa(store,self.day),[])
 def test_collect_uses_jakarta_day_and_batch_reads(self):
  store=MagicMock();store.is_read_enabled.return_value=True;store.fetch_active_technicians.return_value=self.tech;store.fetch_attendance_for_date.return_value=[];store.fetch_briefing_attendance_for_date.return_value=[];reader=MagicMock(return_value=[])
  data=a.collect(store,datetime(2026,11,1,18,tzinfo=timezone.utc),activity_reader=reader)
  self.assertEqual(data['date'],'2026-11-02');store.fetch_attendance_for_date.assert_called_once_with(self.day);store.fetch_briefing_attendance_for_date.assert_called_once_with(self.day);reader.assert_called_once_with(store,self.day)
 def test_route_honors_app_authentication_and_never_writes(self):
  app=Flask(__name__);app.secret_key='test';store=MagicMock();store.is_read_enabled.return_value=True;store.fetch_active_technicians.return_value=self.tech;store.fetch_attendance_for_date.return_value=[];store.fetch_briefing_attendance_for_date.return_value=[]
  @app.before_request
  def auth():
   if not session.get('web_authenticated'):return redirect('/login')
  a.register(app,store,clock=lambda:datetime(2026,11,2,7,tzinfo=a.TZ),activity_reader=lambda *_:[]);client=app.test_client();self.assertEqual(client.get('/api/dispatch/technician-attendance').status_code,302);store.fetch_active_technicians.assert_not_called()
  with client.session_transaction() as s:s['web_authenticated']=True
  response=client.get('/api/dispatch/technician-attendance');self.assertEqual(response.status_code,200);self.assertEqual(response.headers['Cache-Control'],'private, no-store');self.assertEqual(set(response.json['technicians']['1']),{'briefing','lensa'});store.insert_work_order_update.assert_not_called()
 def test_failed_lensa_does_not_erase_activity(self):
  store=MagicMock();store.is_read_enabled.return_value=True;store.fetch_active_technicians.return_value=self.tech;store.fetch_attendance_for_date.side_effect=RuntimeError('SECRET');store.fetch_briefing_attendance_for_date.return_value=[]
  out=a.collect(store,datetime(2026,11,2,7,tzinfo=a.TZ),activity_reader=lambda *_:[{'technician_id':1,'activity_date':self.day,'checked_in_at':'2026-11-02T07:00:00+07:00'}]);self.assertEqual(out['technicians']['1']['lensa']['state'],'unverified');self.assertEqual(out['technicians']['1']['briefing']['state'],'present');self.assertNotIn('SECRET',str(out))

if __name__=='__main__':unittest.main()
