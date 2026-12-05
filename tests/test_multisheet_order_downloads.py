import tempfile,unittest
from pathlib import Path
from openpyxl import Workbook
import bot
class MultiSheetTests(unittest.TestCase):
 def file(self,root,headers2):
  w=Workbook();w.active.title='Data 1';w.active.append(['Workorder','Status']);w.active.append(['WO1','STARTWORK']);s=w.create_sheet('Data 2');s.append(headers2);s.append(['WO2','COMPWORK']);w.create_sheet('Empty');p=Path(root)/'export.xlsx';w.save(p);return p
 def test_all_sheets_without_repeated_headers(self):
  with tempfile.TemporaryDirectory() as d:r=bot.load_wfm_xlsx_values(self.file(d,['Workorder','Status']))
  self.assertEqual(r,[['Workorder','Status'],['WO1','STARTWORK'],['WO2','COMPWORK']])
 def test_incompatible_sheet_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   with self.assertRaisesRegex(RuntimeError,'Header sheet'):bot.load_wfm_xlsx_values(self.file(d,['Other','Status']))
 def test_50000_boundary(self):
  with tempfile.TemporaryDirectory() as d:
   w=Workbook(write_only=True);s=w.create_sheet('Data 1');s.append(['WONUM'])
   for i in range(50000):s.append([f'WO{i}'])
   s=w.create_sheet('Data 2');s.append(['WONUM']);s.append(['WO50000']);p=Path(d)/'large.xlsx';w.save(p);r=bot.load_wfm_xlsx_values(p)
  self.assertEqual(len(r)-1,50001);self.assertEqual(r[-1],['WO50000'])
if __name__=='__main__':unittest.main()
