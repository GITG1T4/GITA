import unittest
from datetime import date
from unittest.mock import MagicMock,patch
import postgres_store as store
from bima_kpro_analysis import build_bima_kpro_report,select_bima_kpro_detail_rows

class ActivePotentialTests(unittest.TestCase):
 def test_old_active_statuses_included_once_and_completed_excluded(self):
  rows=[]
  for i,status in enumerate(['INSTCOMP','ACTCOMP','VALSTART','VALCOMP','COMPWORK','STARTWORK']):
   raw={'Workorder':'WO_ACTIVE_'+str(i),'SC Order No/Track ID/CSRM No':'DGPS-AOi42610ABC'+str(i)+'_123','Status':status,'Workzone':'PLK' if i!=3 else 'MTW','Date Created':'2026-09-01 08:00:00','Date Modified':'2026-09-01 09:00:00','Status Date':'2026-09-01 09:00:00','Product Name':'INDIHOME','CRM Order Type':'CREATE'}
   if status=='COMPWORK':raw['Status Date']='2026-10-31 10:00:00'
   rows.append({'raw_object':raw,'integration':'WFM'})
  report=build_bima_kpro_report(rows+[rows[0]],[],report_date='2026-10-31',transaction='ALL',product='ALL',crm_order_type='ALL',order_category='ALL')
  self.assertEqual(report['dashboard_totals']['potensi_total'],4)
  self.assertEqual(report['dashboard_totals']['estimasi'],5)
  self.assertEqual(len(select_bima_kpro_detail_rows(report,metric='POTENSI')),4)
  self.assertEqual(len(select_bima_kpro_detail_rows(report,metric='POTENSI',sto='PLK')),3)
  self.assertEqual(len(select_bima_kpro_detail_rows(report,metric='ESTIMASI')),5)
 def test_sql_popup_and_unlimited_export_use_active_status_not_status_day(self):
  for metric in ['POTENSI','ESTIMASI']:
   for limit in [10,None]:
    cur=MagicMock();cur.description=[];cur.fetchall.return_value=[]
    conn=MagicMock();conn.__enter__.return_value.cursor.return_value.__enter__.return_value=cur
    with patch.object(store,'is_read_enabled',return_value=True),patch.object(store,'_connect',return_value=conn):
     store.fetch_bima_kpro_reporting_details(report_date=date(2026,10,31),metric=metric,transactions=['ALL'],products=['ALL'],crm_order_types=['ALL'],order_categories=['ALL'],per_page=limit)
    query,params=cur.execute.call_args.args
    text=query.as_string();self.assertNotIn('status_at::date = %s',text)
    self.assertEqual(text.count('%s'),len(params))
    self.assertEqual(len(params),7 if metric=='POTENSI' else 8)

if __name__=='__main__':unittest.main()
