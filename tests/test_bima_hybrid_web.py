import unittest,os
from io import BytesIO
from unittest.mock import Mock,patch
from flask import Flask
from openpyxl import load_workbook
import bima_hybrid_web as web
import bima_hybrid_store as store
from tests.test_bima_hybrid import raw

LIVE_PAGES=('/dispatch','/work-orders','/performance','/api/ranking-teknisi')

class HybridWebTests(unittest.TestCase):
 def setUp(self):
  self.app=Flask(__name__);web.register(self.app,Mock())
  for path in LIVE_PAGES:self.app.add_url_rule(path,path,lambda:'isi')
  self.client=self.app.test_client()
  self.flag=patch.dict(os.environ,BIMA_HYBRID_ENABLED='true');self.flag.start();self.addCleanup(self.flag.stop)
 def test_pending_projection_blocked(self):
  with patch.object(web,'health',return_value=dict(status='PROCESSING')):
   r=self.client.get('/bima-hybrid/raw.xlsx');self.assertEqual(r.status_code,503);self.assertEqual(r.headers['Retry-After'],'5')
 def open_live_page(self,path,states):
  with patch.object(web,'health',side_effect=states):return self.client.get(path)
 def test_live_pages_stay_open_while_data_is_recalculated(self):
  for path in LIVE_PAGES:
   with self.subTest(path):
    r=self.open_live_page(path,[dict(status='PROCESSING',version='lama')])
    self.assertEqual((r.status_code,r.text,r.headers['X-BIMA-Source-Version']),(200,'isi','lama'))
    self.assertEqual(r.headers['Cache-Control'],'private, no-store')
 def test_unreadable_source_page_retries_by_itself(self):
  r=self.open_live_page('/dispatch',[dict(status='UNAVAILABLE')])
  self.assertEqual((r.status_code,r.headers['Refresh']),(503,'15'))
 def test_stale_page_generation_denied(self):
  with patch.object(web,'health',return_value=dict(status='READY',version='new')):
   self.assertEqual(self.client.get('/bima-hybrid/raw.xlsx?source_generation=old').status_code,409)
 def test_source_changed_mid_request_denied(self):
  with patch.object(web,'health',side_effect=[dict(status='READY',version='old'),dict(status='READY',version='new')]),patch.object(web,'effective_rows',return_value=[]):
   self.assertEqual(self.client.get('/bima-hybrid/raw.xlsx').status_code,503)
 def test_excel_31_columns_formula_text_and_leading_zero(self):
  item=raw();item['Customer Name']='=1+1'
  with patch.object(web,'health',return_value=dict(status='READY',version='same')),patch.object(web,'effective_rows',return_value=[dict(raw_object=item)]):
   response=self.client.get('/bima-hybrid/raw.xlsx');self.assertEqual(response.status_code,200)
  sheet=load_workbook(BytesIO(response.data),read_only=True).active
  rows=list(sheet);self.assertEqual(len(rows[0]),31)
  values={c.value:v for c,v in zip(rows[0],rows[1])}
  self.assertEqual(values['Customer Name'].data_type,'s');self.assertEqual(values['Customer Name'].value,'=1+1')
  self.assertEqual(values['Service No.'].value,'001234');self.assertEqual(response.headers['X-BIMA-Source-Version'],'same')
 def test_export_denied_by_main_auth_without_session(self):
  import web_app
  with patch.object(web_app,'WEB_AUTH_ENABLED',True),patch.object(web_app,'web_auth_is_configured',return_value=True),patch.object(web,'effective_rows') as read:
   self.assertEqual(web_app.app.test_client().get('/bima-hybrid/raw.xlsx').status_code,302)
   read.assert_not_called()
 def test_flag_off_never_reads_database(self):
  with patch.dict(os.environ,BIMA_HYBRID_ENABLED='false'):
   db=Mock();self.assertEqual(store.run_sync(db),{'enabled':False});self.assertIsNone(store.effective_rows(db,['WFM']))
   db.get_connection.assert_not_called()

if __name__=='__main__':unittest.main()
