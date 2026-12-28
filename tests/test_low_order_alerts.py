import unittest
from unittest.mock import patch,AsyncMock
from datetime import datetime,date
from types import SimpleNamespace
import low_order_alerts as a

class AlertTests(unittest.TestCase):
 def test_window(self):
  for stamp,expected in [('06:59',False),('07:00',True),('17:59',True),('18:00',True),('18:01',False),('19:00',False)]:
   self.assertEqual(a.in_window(datetime.fromisoformat('2026-10-18T'+stamp).replace(tzinfo=a.TZ)),expected)
 def test_transitions_do_not_repeat_but_zero_gets_new_alert(self):
  now=datetime(2026,10,18,11,20,tzinfo=a.TZ)
  rows=[{'nik':'a','active':0},{'nik':'b','active':1},{'nik':'c','active':2}]
  first,_=a.choose(rows,{},now);self.assertEqual([r['nik'] for r in first],['a','b'])
  state={'date':'2026-10-18','levels':{'a':0,'b':1,'c':2}}
  self.assertEqual(a.choose(rows,state,now)[0],[])
  rows[1]['active']=0;rows[2]['active']=1
  self.assertEqual([r['nik'] for r in a.choose(rows,state,now)[0]],['b','c'])
 def test_hourly_recap(self):
  now=datetime(2026,10,18,12,0,tzinfo=a.TZ);rows=[{'nik':'a','active':1}]
  state={'date':'2026-10-18','levels':{'a':1},'last_hour':11}
  self.assertEqual(a.choose(rows,state,now),(rows,True))
  state['last_hour']=12;self.assertEqual(a.choose(rows,state,now),([],False))
 def test_schedule_and_partner_counts(self):
  techs=[{'nik':'1','full_name':'Same Name','active':True},{'nik':'2','full_name':'Same Name','active':True},{'nik':'3','active':True}]
  schedules=[{'nik':n,'schedule_date':'2026-10-18','status':'M','id':1} for n in ['1','2','3']]
  schedules.append({'nik':'3','schedule_date':'2026-10-18','status':'L','id':2})
  order={'id':1,'canonical_order_id':'AO1','kpro_status':'STARTWORK','assignment_status':'BLOCKED','main_technician_nik':'1','partner_technician_nik':'2'}
  rows=a.build_snapshot(date(2026,10,18),techs,schedules,[order,order,{**order,'id':2,'canonical_order_id':'AO2','kpro_status':'COMPWORK'}],[{'technician_nik':'1','ps':2}])
  self.assertEqual({r['nik']:r['active'] for r in rows},{'1':1,'2':1})
  self.assertEqual(rows[0]['blocked'],1)
  self.assertEqual(next(r['ps'] for r in rows if r['nik']=='1'),2)
 def test_rescheduled_back_to_masuk_is_new_alert(self):
  now=datetime(2026,10,18,12,30,tzinfo=a.TZ)
  self.assertEqual(len(a.choose([{'nik':'1','active':0}],{'date':'2026-10-18','levels':{}},now)[0]),1)

class AlertJobTests(unittest.IsolatedAsyncioTestCase):
 async def test_destination_and_state(self):
  client=SimpleNamespace(send_message=AsyncMock())
  row={'nik':'1','name':'A','username':'abc','sto':'PLK','active':0,'blocked':0,'ps':2}
  with patch.object(a,'load_snapshot',return_value=[row]),patch.object(a,'read_state',return_value={}),patch.object(a,'write_state') as save:
   await a.tick(SimpleNamespace(bot=client),datetime(2026,10,18,11,30,tzinfo=a.TZ))
  kwargs=client.send_message.call_args.kwargs
  self.assertEqual((kwargs['chat_id'],kwargs['message_thread_id']),(-1003936924358,193))
  self.assertIn('2 PS hari ini',kwargs['text']);save.assert_called_once()
 async def test_outside_hours_does_not_read_data(self):
  with patch.object(a,'load_snapshot') as load:
   await a.tick(SimpleNamespace(),datetime(2026,10,18,18,1,tzinfo=a.TZ))
  load.assert_not_called()
 async def test_checks_once_per_half_hour_and_keeps_hourly_recap(self):
  client=SimpleNamespace(send_message=AsyncMock());saved={};checked=[];hourly=[]
  row={'nik':'1','name':'A','username':'','sto':'PLK','active':0,'blocked':0,'ps':0}
  def save(data):saved.clear();saved.update(data)
  with patch.object(a,'load_snapshot',return_value=[row]) as load,patch.object(a,'read_state',side_effect=lambda:dict(saved)),patch.object(a,'write_state',side_effect=save):
   for minute in range(7*60,18*60+1):
    now=datetime(2026,10,18,minute//60,minute%60,40,tzinfo=a.TZ);loads=load.call_count;sends=client.send_message.call_count
    await a.tick(SimpleNamespace(bot=client),now)
    if load.call_count>loads:checked.append(now.minute)
    if client.send_message.call_count>sends:hourly.append((now.hour,now.minute))
  self.assertEqual(len(checked),23);self.assertEqual(set(checked),{0,30})
  self.assertEqual(hourly,[(hour,0) for hour in range(7,19)])
 async def test_new_low_technician_waits_for_next_half_hour(self):
  client=SimpleNamespace(send_message=AsyncMock());row={'nik':'1','name':'A','username':'','sto':'PLK','active':0,'blocked':0,'ps':0}
  state={'date':'2026-10-18','levels':{'1':3},'last_hour':11,'checked_at':'2026-10-18T11:00:40+07:00'}
  with patch.object(a,'load_snapshot',return_value=[row]),patch.object(a,'read_state',return_value=state),patch.object(a,'write_state'):
   await a.tick(SimpleNamespace(bot=client),datetime(2026,10,18,11,29,tzinfo=a.TZ));client.send_message.assert_not_called()
   await a.tick(SimpleNamespace(bot=client),datetime(2026,10,18,11,30,tzinfo=a.TZ));client.send_message.assert_called_once()
 async def test_failure_does_not_commit_dedup_state(self):
  client=SimpleNamespace(send_message=AsyncMock(side_effect=RuntimeError('Telegram down')))
  row={'nik':'1','name':'A','username':'','sto':'PLK','active':1,'blocked':0,'ps':0}
  with patch.object(a,'load_snapshot',return_value=[row]),patch.object(a,'read_state',return_value={}),patch.object(a,'write_state') as save,patch.object(a.logger,'exception'):
   await a.tick(SimpleNamespace(bot=client),datetime(2026,10,18,11,30,tzinfo=a.TZ))
  save.assert_not_called()
