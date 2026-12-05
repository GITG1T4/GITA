import unittest
from monthly_ps_export import period,ps_date,branch
class TestPS(unittest.TestCase):
 def test_old_created_but_ps_october(self):
  self.assertEqual(str(ps_date({'Status':'COMPWORK','Status Date':'2026-10-01 00:00:00','Date Created':'2026-09-01'},'BIMA')),'2026-10-01')
 def test_no_creation_fallback_and_no_nonps(self):
  self.assertIsNone(ps_date({'STATUS':'COMPWORK','DATECREATED':'2026-10-02'},'KPRO'))
  self.assertIsNone(ps_date({'STATUS':'VALCOMP','STATUSDATE':'2026-10-02'},'KPRO'))
 def test_period_end_and_invalid(self):
  self.assertEqual(str(period(10,2026)[1]),'2026-11-01')
  for args in [(0,2026),(13,2026),(10,2099)]:
   with self.assertRaises(ValueError):period(*args)
 def test_branch_scope(self):
  self.assertTrue(branch({'Workzone':'KKP'},'BIMA'));self.assertFalse(branch({'STO':'JKT'},'KPRO'))
if __name__=='__main__':unittest.main()
