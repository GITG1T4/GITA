import unittest
from bima_kpro_analysis import build_bima_kpro_report

class KnownStoFallbackTests(unittest.TestCase):
 def test_odp_fallback_does_not_move_known_kkn_order_to_gcl(self):
  bima={'Workorder':'WO_TEST','SC Order No/Track ID/CSRM No':'DGPS-AOi42610310332382816aec90_123','Status':'STARTWORK','Workzone':'KKN','Date Created':'2026-10-31 15:57:41','Date Modified':'2026-10-31 15:57:41','Status Date':'2026-10-31 15:57:41','Product Name':'INDIHOME','CRM Order Type':'CREATE','Booking Date':'2026-11-01 11:00:00'}
  kpro={'WONUM':'WO_TEST','SCORDERNO':'DGPS-AOi42610310332382816aec90_123','STATUS':'STARTWORK','STO':'KKN','ODP_NAME':'ODP-GCL-FA/001','DATECREATED':'2026-10-31 15:57:41','PRODUCT':'INDIHOME','CRMORDERTYPE':'CREATE'}
  report=build_bima_kpro_report([{'raw_object':bima,'integration':'WFM'}],[{'raw_object':kpro,'integration':'KPRO'}],report_date='2026-10-31',transaction='ALL',product='ALL',crm_order_type='ALL',order_category='ALL')
  row=next(r for r in report['detail_records'] if r['work_order_no']=='WO_TEST')
  self.assertEqual(row['sto'],'KKN');self.assertEqual(row['service_area'],'SA PALANGKARAYA')

if __name__=='__main__':unittest.main()
