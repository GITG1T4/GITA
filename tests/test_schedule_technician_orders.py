import unittest
from unittest.mock import patch
from flask import Flask
import schedule_technician_orders as orders
class ScheduleOrderTests(unittest.TestCase):
 def setUp(self):
  self.app=Flask(__name__);orders.register(self.app);self.client=self.app.test_client()
 def test_all_statuses_are_kept_and_filters_forwarded(self):
  data={'technician':{'id':22,'nik':'25020199'},'rows':[{'status':'STARTWORK'},{'status':'COMPWORK'}]}
  with patch.object(orders,'fetch_orders',return_value=data) as fetch:
   response=self.client.get('/api/jadwal/technician/22/orders?view=summary&status=ALL&page=2&search=WO123')
  self.assertEqual(response.status_code,200);self.assertEqual(len(response.json['rows']),2)
  fetch.assert_called_once_with(22,'ALL','WO123',2)
 def test_unknown_technician_is_not_an_empty_success(self):
  with patch.object(orders,'fetch_orders',return_value=None):self.assertEqual(self.client.get('/api/jadwal/technician/999/orders?view=summary').status_code,404)
 def test_invalid_page(self):
  with patch.object(orders,'fetch_orders') as fetch:self.assertEqual(self.client.get('/api/jadwal/technician/22/orders?page=x').status_code,400);fetch.assert_not_called()
 def test_name_is_a_button_and_script_is_loaded_once(self):
  from pathlib import Path
  text=Path('templates/jadwal_kehadiran.html').read_text(encoding='utf-8')
  self.assertEqual(text.count('schedule_technician_orders.js'),1)
  self.assertIn('class="schedule-total-detail schedule-technician-orders"',text)

class ProgressVersionTests(unittest.TestCase):
 def test_progress_mode_enriches_the_same_order_list(self):
  app=Flask(__name__);orders.register(app)
  data={'rows':[{'status':'COMPWORK','work_order_id':1}]}
  with patch.object(orders,'fetch_orders',return_value=data),patch.object(orders,'progress_rows',return_value=[{'status':'COMPWORK','real_status':'PS','priority':'NORMAL'}]) as enrich:
   response=app.test_client().get('/api/jadwal/technician/22/orders?view=progress')
  self.assertEqual(response.status_code,200);self.assertEqual(response.json['rows'][0]['real_status'],'PS');enrich.assert_called_once()
 def test_ps_row_without_assignment_does_not_invent_progress(self):
  rows=orders.progress_rows([{'work_order_id':None,'status':'COMPWORK','product':'INDIHOME','re_at':'01/10/2026'}])
  self.assertEqual(rows[0]['real_status'],'PS');self.assertEqual(rows[0]['duration'],'-')

class WorkloadTests(unittest.TestCase):
 def test_popup_uses_only_matching_dispatch_individual_group(self):
  from unittest.mock import MagicMock
  from time import monotonic
  fake=MagicMock();fake.__enter__.return_value.execute.return_value.fetchone.return_value=(22,'25020199','BOBI')
  context={'data_warnings':[],'individual_sections':[{'technicians':[
   {'nik':'25020199','orders':[{'id':1,'kpro_status':'STARTWORK','manja_label':'H-','is_kendala':True,'partner_technician_name':'DODI'},{'id':2,'kpro_status':'COMPWORK','is_ps_order':True}]},
   {'nik':'OTHER','orders':[{'id':3,'kpro_status':'STARTWORK'}]}]}]}
  with patch.object(orders.store,'get_connection',return_value=fake),patch.dict(orders._WORKLOAD_CACHE,{'2026-10-18':(monotonic(),context)},clear=True):
   data=orders.fetch_workload(22,'2026-10-18')
  self.assertEqual([r['work_order_id'] for r in data['rows']],[1,2])
  self.assertEqual((data['startwork'],data['ps'],data['workload']['due'],data['workload']['kendala']),(1,1,1,1))
  self.assertFalse(data['workload']['idle'])
 def test_default_endpoint_uses_selected_date_and_workload(self):
  app=Flask(__name__);orders.register(app)
  with patch.object(orders,'fetch_workload',return_value={'rows':[],'workload':{'idle':True}}) as fetch:
   response=app.test_client().get('/api/jadwal/technician/22/orders?date=2026-10-18')
  self.assertEqual(response.status_code,200);fetch.assert_called_once_with(22,'2026-10-18')
