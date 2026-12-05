import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock,patch
import postgres_store as p
import bot
class CompleteSnapshotTests(unittest.TestCase):
 def test_all_50001_rows_are_returned(self):
  cur=MagicMock();cur.description=[SimpleNamespace(name='row_number')];cur.fetchall.return_value=[(i,) for i in range(1,50002)]
  conn=MagicMock();conn.__enter__.return_value.cursor.return_value.__enter__.return_value=cur
  for fn in [p.fetch_latest_integration_data_rows,p.fetch_latest_integration_snapshot]:
   with patch.object(p,'is_read_enabled',return_value=True),patch.object(p,'_connect',return_value=conn): rows=fn(['WFM','KPRO'])
   self.assertEqual(len(rows),50001);self.assertEqual(rows[-1]['row_number'],50001)
   args=cur.execute.call_args.args[1]
   self.assertNotIn(50000,args)
 def test_explicit_limit_above_50000_is_not_clamped(self):
  cur=MagicMock();cur.description=[];cur.fetchall.return_value=[]
  conn=MagicMock();conn.__enter__.return_value.cursor.return_value.__enter__.return_value=cur
  with patch.object(p,'is_read_enabled',return_value=True),patch.object(p,'_connect',return_value=conn):p.fetch_latest_integration_snapshot(['KPRO'],limit=60000)
  self.assertEqual(cur.execute.call_args.args[1][-1],60000)
if __name__=='__main__':unittest.main()
