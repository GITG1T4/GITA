import unittest,os
from unittest.mock import patch,Mock
from datetime import datetime
from pathlib import Path
import bima_hybrid as h

NOW=datetime(2026,10,31,15,tzinfo=h.TZ)
def raw(status='STARTWORK',at='2026-10-31 09:00:00',wonum='WO_TEST_001'):
 return dict.fromkeys(h.HEADERS,'')|{'Workorder':wonum,'SC Order No/Track ID/CSRM No':'AO123456','Date Created':'2026-10-01 08:00:00','Date Modified':at,'Status Date':at,'Status':status,'Workzone':'PLK','Region/Site ID':'PLK','Product Name':'INDIHOME','CRM Order Type':'CREATE','Description':'Field Validation','Customer Name':'TEST CUSTOMER','Address':'TEST ADDRESS','Contact Number':'08123456789','Service No.':'001234','OSS Order ID':'TEST_OSS','Booking ID':'TEST_BOOK','Channel ID TSEL':'TEST_CHANNEL','Order ID TSEL':'TEST_ORDER','No. Kontrak(KB/KL/P8)':'TEST_CONTRACT'}
def inject(status='COMPWORK',at='2026-10-31 10:00:00',wonum='WO_TEST_001'):
 return dict(id=1,wonum=wonum,scorderno='AO123456',status=status,datecreated='2026-10-01T01:00:00+00:00',datemodified=at,statusdate=at,workzone='PLK',regional='PLK',updated_at=at,servicenum=0,customer_name='',serviceaddress='',contact_telephone_number='')

class MergeTests(unittest.TestCase):
 def baseline(self):return h.merge(None,None,raw(),'DOWNLOAD',NOW)[:2]
 def test_exact_31_headers_export_contract(self):
  import json
  expected=json.loads(Path('artifacts/inject_fulfillment_validation_20261031.json').read_text())['file_headers']
  self.assertEqual(h.HEADERS,expected);self.assertEqual(len(h.HEADERS),31)
 def test_new_status_preserves_download_identity_and_profile(self):
  base,meta=self.baseline();new,trace,_=h.merge(base,meta,h.adapt_inject(inject()),'INJECT',NOW)
  self.assertEqual(new['Status'],'COMPWORK');self.assertEqual(new['Status Date'],'2026-10-31 10:00:00')
  for key in ['Customer Name','Contact Number','Address','Service No.',*h.DOWNLOAD_ONLY,'No. Kontrak(KB/KL/P8)']:self.assertEqual(base[key],new[key])
  self.assertEqual(trace['Status']['source'],'INJECT')
 def test_old_business_clock_never_overwrites_even_if_polled_later(self):
  base,meta=h.merge(None,None,raw('COMPWORK','2026-10-31 12:00:00'),'DOWNLOAD',NOW)[:2]
  row=inject('STARTWORK','2026-10-31 10:00:00');row['updated_at']='2026-10-31 14:00:00'
  new,_,issues=h.merge(base,meta,h.adapt_inject(row),'INJECT',NOW)
  self.assertEqual(new['Status'],'COMPWORK');self.assertIn('STATUS_CLOCK_NOT_NEWER',issues)
 def test_later_download_cannot_regress_newer_inject_event(self):
  base,meta=self.baseline();new,trace,_=h.merge(base,meta,h.adapt_inject(inject()),'INJECT',NOW)
  final,_,_=h.merge(new,trace,raw('STARTWORK','2026-10-31 09:30:00'),'DOWNLOAD',NOW)
  self.assertEqual(final['Status'],'COMPWORK')
 def test_download_wins_on_tie_and_unverified_ids_are_not_mapped(self):
  new,meta,_=h.merge(None,None,h.adapt_inject(inject()),'INJECT',NOW)
  self.assertTrue(all(not new[key] for key in h.DOWNLOAD_ONLY))
  result,_,_=h.merge(new,meta,raw('STARTWORK','2026-10-31 10:00:00'),'DOWNLOAD',NOW)
  self.assertEqual(result['Status'],'STARTWORK');self.assertEqual(result['OSS Order ID'],'TEST_OSS')
 def test_replay_is_idempotent(self):
  base,meta=self.baseline();one,trace,_=h.merge(base,meta,h.adapt_inject(inject()),'INJECT',NOW)
  again,trace2,_=h.merge(one,trace,h.adapt_inject(inject()),'INJECT',NOW)
  self.assertEqual(h.checksum(one,trace),h.checksum(again,trace2))
 def test_datetime_converts_to_wib_without_double_shift(self):
  row=inject();row['datecreated']='2026-10-31T16:30:00+00:00';new=h.adapt_inject(row)
  self.assertEqual(new['Date Created'],'2026-10-31 23:30:00')
 def test_invalid_identity_and_future_clocks_are_quarantined(self):
  base,meta=self.baseline();row=inject();row['scorderno']='OTHER_ID'
  new,_,issues=h.merge(base,meta,h.adapt_inject(row),'INJECT',NOW);self.assertEqual(new,base);self.assertIn('SC_IDENTITY_CONFLICT',issues)
  row=inject(at='2027-10-31 10:00:00');new,_,issues=h.merge(base,meta,h.adapt_inject(row),'INJECT',NOW);self.assertEqual(new,base);self.assertIn('FUTURE_BUSINESS_CLOCK',issues)
 def test_unmasked_profile_beats_mask_without_fabricating_data(self):
  base,meta=self.baseline();row=inject();row['customer_name']='TEST ***';new,_,_=h.merge(base,meta,h.adapt_inject(row),'INJECT',NOW)
  self.assertEqual(new['Customer Name'],'TEST CUSTOMER')
 def test_identical_value_still_advances_clock_to_prevent_stale_overwrite(self):
  base,meta=self.baseline();new,trace,_=h.merge(base,meta,raw(at='2026-10-31 12:00:00'),'DOWNLOAD',NOW)
  row=inject(at='2026-10-31 11:00:00');row['customer_name']='OLD NAME'
  final,_,_=h.merge(new,trace,h.adapt_inject(row),'INJECT',NOW);self.assertEqual(final['Customer Name'],'TEST CUSTOMER')
 def test_numeric_zero_never_becomes_valid_service_identifier(self):
  result=h.adapt_inject(inject());self.assertEqual(result['Service No.'],'')
  result=h.clean(raw()|{'Service No.':'001234'});self.assertEqual(result['Service No.'],'001234')
 def test_analytics_uses_hybrid_status_dates_without_timezone_shift(self):
  from bima_kpro_analysis import _order_record
  base,meta=self.baseline();row=inject('COMPWORK','2026-10-31 23:30:00')
  from datetime import timedelta
  final,_,_=h.merge(base,meta,h.adapt_inject(row),'INJECT',NOW+timedelta(days=1))
  result=_order_record({'raw_object':final,'integration':'WFM'},source='BIMA',fallback_index=1)
  self.assertEqual(result['status'],'COMPWORK');self.assertEqual(result['sto'],'PLK')
  self.assertEqual(result['ps_at'],datetime(2026,10,31,23,30))
  self.assertEqual(result['re_at'],datetime(2026,10,1,8))
 def test_numeric_service_format_preserves_leading_zeros(self):
  self.assertEqual(h.clean(raw()|{'Service No.':'001234.0'})['Service No.'],'001234')
 def test_known_transport_suffix_is_not_a_different_sc_order(self):
  base,meta=self.baseline();row=inject();row['scorderno']='AO123456~20261031120000~12345~78901~3~WSA'
  result,_,issues=h.merge(base,meta,h.adapt_inject(row),'INJECT',NOW)
  self.assertEqual(result['Status'],'COMPWORK');self.assertNotIn('SC_IDENTITY_CONFLICT',issues)
  self.assertEqual(result['SC Order No/Track ID/CSRM No'],'AO123456')
 def test_sc_ncx_suffix_matches_only_exact_sc(self):
  self.assertEqual(h.sc_identity('SC1002676431_3-389921917983'),'SC1002676431')
  self.assertNotEqual(h.sc_identity('SC1002676432_3-389921917983'),'SC1002676431')
  self.assertNotEqual(h.sc_identity('SC1002676431_unverified'),'SC1002676431')
 def test_verified_myia_promotion_is_scoped_to_exact_wo_and_id(self):
  base=raw()|{'Workorder':'WO068206431','SC Order No/Track ID/CSRM No':'MYIA-068138848565'}
  base,meta=h.merge(None,None,base,'DOWNLOAD',NOW)[:2]
  inc=h.adapt_inject(inject(wonum='WO068206431')|{'scorderno':'SC1002674944_3-389923467623'})
  out,trace,issues=h.merge(base,meta,inc,'INJECT',NOW)
  self.assertNotIn('SC_IDENTITY_CONFLICT',issues);self.assertEqual(out['Status'],'COMPWORK');self.assertEqual(out['SC Order No/Track ID/CSRM No'],'SC1002674944')
  self.assertEqual(trace['SC Order No/Track ID/CSRM No']['previous_identity'],'MYIA-068138848565')
  bad=inc|{'SC Order No/Track ID/CSRM No':'SC1002999999'}
  self.assertIn('SC_IDENTITY_CONFLICT',h.merge(base,meta,bad,'INJECT',NOW)[2])
  base['Workorder']=inc['Workorder']='WO_OTHER'
  self.assertIn('SC_IDENTITY_CONFLICT',h.merge(base,meta,inc,'INJECT',NOW)[2])
 def test_different_base_or_unknown_suffix_stays_quarantined(self):
  base,meta=self.baseline()
  for sc in ['AO999999~20261031120000~12345~78901~3~WSA','AO123456~unverified']:
   row=inject();row['scorderno']=sc
   result,_,issues=h.merge(base,meta,h.adapt_inject(row),'INJECT',NOW)
   self.assertEqual(result['Status'],'STARTWORK');self.assertIn('SC_IDENTITY_CONFLICT',issues)
 def test_download_promotes_unique_legacy_identity_and_inject_replay_keeps_sc(self):
  for legacy in ('MYIA-068138848565','MYDB-068138848565'):
   base=raw()|{'Workorder':'WO_PROMOTION','SC Order No/Track ID/CSRM No':legacy}
   base,meta=h.merge(None,None,base,'DOWNLOAD',NOW)[:2]
   downloaded=raw('STARTWORK','2026-10-31 10:00:00','WO_PROMOTION')|{
       'SC Order No/Track ID/CSRM No':'SC1002674944_3-389923467623'}
   out,trace,issues=h.merge(base,meta,downloaded,'DOWNLOAD',NOW)
   self.assertNotIn('SC_IDENTITY_CONFLICT',issues)
   self.assertEqual(out['SC Order No/Track ID/CSRM No'],'SC1002674944')
   self.assertEqual(trace['SC Order No/Track ID/CSRM No']['previous_identity'],legacy)
   self.assertEqual(trace['SC Order No/Track ID/CSRM No']['source'],'DOWNLOAD_IDENTITY_PROMOTION')
   replay=h.adapt_inject(inject('COMPWORK','2026-10-31 11:00:00','WO_PROMOTION')|{'scorderno':legacy})
   final,_,replay_issues=h.merge(out,trace,replay,'INJECT',NOW)
   self.assertNotIn('SC_IDENTITY_CONFLICT',replay_issues)
   self.assertEqual(final['SC Order No/Track ID/CSRM No'],'SC1002674944')
   self.assertEqual(final['Status'],'COMPWORK')
 def test_unrelated_legacy_identity_cannot_be_promoted_by_inject(self):
  base=raw()|{'SC Order No/Track ID/CSRM No':'MYIA-068138848565'}
  base,meta=h.merge(None,None,base,'DOWNLOAD',NOW)[:2]
  incoming=h.adapt_inject(inject()|{'scorderno':'SC1002674944_3-389923467623'})
  _,_,issues=h.merge(base,meta,incoming,'INJECT',NOW)
  self.assertIn('SC_IDENTITY_CONFLICT',issues)
 def test_history_is_union_not_replaced_by_rolling_window(self):
  state={}
  for i in range(5):
   r=raw(wonum='WO_TEST_'+str(i));state[r['Workorder']]=h.merge(None,None,r,'DOWNLOAD',NOW)[:2]
  r=h.adapt_inject(inject(wonum='WO_TEST_1'));state[r['Workorder']]=h.merge(*state[r['Workorder']],r,'INJECT',NOW)[:2]
  self.assertEqual(len(state),5)
 def test_default_disabled_does_not_read_or_write_database(self):
  from bima_hybrid_store import run_sync,effective_rows,health
  store=Mock()
  with patch.dict(os.environ,{'BIMA_HYBRID_ENABLED':'false'}):
   self.assertEqual(run_sync(store),{'enabled':False});self.assertIsNone(effective_rows(store,['WFM']));self.assertEqual(health(store)['status'],'DISABLED')
  store.get_connection.assert_not_called()

if __name__=='__main__':unittest.main()
