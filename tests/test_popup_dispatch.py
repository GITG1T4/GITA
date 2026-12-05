import unittest
from unittest.mock import MagicMock
from datetime import date
from flask import Flask
from popup_dispatch import register


class PopupDispatchTests(unittest.TestCase):
 def setUp(self):
  self.app=Flask(__name__);self.app.secret_key='test-only-session-key';self.store=MagicMock();self.log=MagicMock()
  self.store.get_work_order_detail.return_value={'id':10,'order_code':'AO10','sto2':'PLK','customer_name':'TEST','coordinates':'-2,113',
   'active_assignment':{'id':21,'main_technician_id':1,'partner_technician_id':2,'priority':'HIGH','target_date':date(2026,10,28),'status':'ACCEPTED'}}
  register(self.app,self.store,lambda:'WEB TEST',self.log);self.client=self.app.test_client()
 def test_context_prefills_current_team_and_whitelists_fields(self):
  self.store.get_work_order_detail.return_value['bima_raw']={'SECRET':'hidden'}
  r=self.client.get('/api/bima-kpro-report/10/assignment-context');self.assertEqual(r.status_code,200)
  self.assertEqual(r.json['assignment']['main_technician_id'],1);self.assertEqual(r.json['target_date'],'2026-10-28')
  self.assertNotIn('bima_raw',r.json['order']);self.store.insert_work_order_update.assert_not_called()
  self.assertTrue(r.json['release_csrf']);self.assertTrue(r.json['can_release'])
  self.assertEqual(r.headers['Cache-Control'],'private, no-store')
 def test_terminal_context_disables_release(self):
  self.store.get_work_order_detail.return_value['kpro_status']='COMPWORK'
  self.assertFalse(self.client.get('/api/bima-kpro-report/10/assignment-context').json['can_release'])
 def test_valid_status_updates_only_the_active_assignment(self):
  for status in ['PROGRESS','BLOCKED','AHR_DONE']:
   r=self.client.post('/api/bima-kpro-report/10/field-update',data={'assignment_id':'21','status_code':status,'note':'Test'})
   self.assertEqual(r.status_code,200);self.assertEqual(self.store.insert_work_order_update.call_args.args,(21,))
   self.assertEqual(self.store.insert_work_order_update.call_args.kwargs['status_code'],status)
 def test_stale_assignment_and_unsupported_status_never_write(self):
  for data,expected in [({'assignment_id':'20','status_code':'BLOCKED'},409),({'assignment_id':'21','status_code':'CANCELLED'},400)]:
   r=self.client.post('/api/bima-kpro-report/10/field-update',data=data);self.assertEqual(r.status_code,expected)
  self.store.insert_work_order_update.assert_not_called()
 def test_unassigned_and_missing_order(self):
  self.store.get_work_order_detail.return_value={'active_assignment':None}
  self.assertEqual(self.client.post('/api/bima-kpro-report/10/field-update').status_code,409)
  self.store.get_work_order_detail.return_value=None
  self.assertEqual(self.client.get('/api/bima-kpro-report/10/assignment-context').status_code,404)
