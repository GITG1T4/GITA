from datetime import date,datetime
import unittest
from saldo_report_layout import enrich_saldo
from bima_kpro_analysis import select_bima_kpro_detail_rows

class SaldoLayoutTests(unittest.TestCase):
 def test_totals_and_popup_membership(self):
  target=date(2026,10,15)
  records=[]
  for i,(created,scheduled) in enumerate([(14,16),(15,15),(14,None),(15,14)]):
   records.append(dict(canonical_id=str(i),service_area='SA PALANGKARAYA',sto='PLK',area='A',re_at=datetime(2026,10,created),schedule_at=datetime(2026,10,scheduled) if scheduled else None,manja='H+' if scheduled==16 else 'HI' if scheduled==15 else 'H-' if scheduled else '',status='STARTWORK'))
  row=dict(service_area='SA PALANGKARAYA',sto='PLK',area='A',total=4)
  group=dict(sto='PLK',rows=[row],total=4)
  section=dict(service_area='SA PALANGKARAYA',rows=[row],sto_groups=[group],total=4)
  report=dict(date=target,saldo_wo_records=records,saldo_area_rows=[row],saldo_area_sections=[section],saldo_mapping_audit={'total':4})
  enrich_saldo(report)
  self.assertEqual((row['re_old'],row['re_today'],row['manja_future'],row['manja_missing']),(2,2,1,1))
  self.assertEqual(row['re_old']+row['re_today'],row['total'])
  self.assertEqual(len(select_bima_kpro_detail_rows(report,metric='SALDO_WO',re_period='SALDO_RE_OLD')),2)
  self.assertEqual(len(select_bima_kpro_detail_rows(report,metric='SALDO_WO',manja='FUTURE')),1)
  self.assertEqual(len(select_bima_kpro_detail_rows(report,metric='SALDO_WO',manja='EMPTY')),1)

class AssignLinkTests(unittest.TestCase):
 def test_exact_wo_id_and_ambiguous_order_are_not_mixed(self):
  from unittest.mock import MagicMock,patch
  import postgres_store
  from saldo_report_layout import attach_work_order_ids
  connection=MagicMock();cursor=connection.__enter__.return_value.cursor.return_value.__enter__.return_value
  cursor.fetchall.return_value=[(0,1,11,'MAIN / PARTNER','111 / 222',['111','222'],'BLOCKED: test',None,''),
                              (1,3,None,None,None,None,None,None,''),(2,None,None,None,None,None,None,None,'')]
  rows=[{'order_no':'AO1','work_order_no':'WO1'},{'order_no':'AO2','work_order_no':'WO3'},{'order_no':'AO2'}]
  with patch.object(postgres_store,'_connect',return_value=connection),patch.object(postgres_store,'sql',MagicMock()):
   attach_work_order_ids(rows)
  self.assertEqual(rows[0]['work_order_id'],1)
  self.assertEqual(rows[1]['work_order_id'],3)
  self.assertNotIn('work_order_id',rows[2])
  self.assertEqual(rows[0]['technician'],'MAIN / PARTNER')
  self.assertEqual(rows[0]['field_status'],'BLOCKED: test')
  self.assertEqual(rows[0]['assigned_technician_niks'],['111','222'])
  self.assertEqual(rows[1]['technician'],'Belum di-assign')
  self.assertEqual(rows[2]['technician'],'Belum di-assign')

 def test_source_names_never_used_when_no_assignment(self):
  from unittest.mock import MagicMock,patch
  import postgres_store
  from popup_assignment import attach_assignments
  connection=MagicMock();cursor=connection.__enter__.return_value.cursor.return_value.__enter__.return_value
  cursor.fetchall.return_value=[(0,1,None,None,'',[],None,None,None)]
  rows=[dict(order_no='AO1',technician='SOURCE ENGINEER',technician_nik='999')]
  with patch.object(postgres_store,'_connect',return_value=connection):attach_assignments(rows)
  self.assertEqual(rows[0]['technician'],'Belum di-assign')
  self.assertEqual(rows[0]['technician_nik'],'')
  self.assertEqual(rows[0]['technician_type'],'')
  self.assertEqual(rows[0]['source_technician'],'SOURCE ENGINEER')
  self.assertEqual(rows[0]['source_technician_nik'],'999')

 def test_source_technician_survives_second_attach(self):
  from unittest.mock import MagicMock,patch
  import postgres_store
  from popup_assignment import attach_assignments
  connection=MagicMock();cursor=connection.__enter__.return_value.cursor.return_value.__enter__.return_value
  cursor.fetchall.return_value=[(0,1,2,'WEB TEAM','1',['1'],'ASSIGNED',None,'Telkom Akses')]
  rows=[dict(order_no='AO1',technician='WEB TEAM',technician_nik='1',source_technician='',source_technician_nik='')]
  with patch.object(postgres_store,'_connect',return_value=connection):attach_assignments(rows)
  self.assertEqual(rows[0]['technician'],'WEB TEAM')
  self.assertEqual(rows[0]['source_technician'],'')

 def test_technician_type_follows_assignment(self):
  from unittest.mock import MagicMock,patch
  import postgres_store
  from popup_assignment import attach_assignments
  connection=MagicMock();cursor=connection.__enter__.return_value.cursor.return_value.__enter__.return_value
  cursor.fetchall.return_value=[(0,1,2,'A / B','1 / 2',['1','2'],'ASSIGNED',None,'Telkom Akses / Freelance')]
  rows=[dict(order_no='AO1')]
  with patch.object(postgres_store,'_connect',return_value=connection):attach_assignments(rows)
  self.assertEqual(rows[0]['technician_type'],'Telkom Akses / Freelance')

class TechnicianAlignmentTests(unittest.TestCase):
 def check(self,**row):
  from popup_assignment import technician_alignment
  return technician_alignment(row)

 def test_same_nik_or_same_name_is_aligned(self):
  self.assertEqual(self.check(technician='BUDI',assigned_technician_niks=['111'],source_technician='B. SANTOSO',source_technician_nik='111'),'Lurus')
  self.assertEqual(self.check(technician='Budi  Santoso',assigned_technician_niks=['111'],source_technician='BUDI SANTOSO',source_technician_nik=''),'Lurus')

 def test_partner_counts_as_aligned(self):
  self.assertEqual(self.check(technician='BUDI / ANDI',assigned_technician_niks=['111','222'],source_technician='ANDI',source_technician_nik='222'),'Lurus')

 def test_different_technician_is_reassign_candidate(self):
  self.assertEqual(self.check(technician='BUDI',assigned_technician_niks=['111'],source_technician='ANDI',source_technician_nik='222'),'Potensi reassign')
  self.assertEqual(self.check(technician='BUDI',assigned_technician_niks=['111'],source_technician='BUDIMAN',source_technician_nik=''),'Potensi reassign')

 def test_missing_side_has_no_label(self):
  self.assertEqual(self.check(technician='Belum di-assign',assigned_technician_niks=[],source_technician='ANDI',source_technician_nik='222'),'')
  self.assertEqual(self.check(technician='BUDI',assigned_technician_niks=['111'],source_technician='',source_technician_nik=''),'')

if __name__=='__main__':unittest.main()
