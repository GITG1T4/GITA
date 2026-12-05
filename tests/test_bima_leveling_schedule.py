import ast,asyncio,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,Mock
class ScheduleTests(unittest.TestCase):
 def setUp(self):
  self.source=Path('bot.py').read_text(encoding='utf-8'); self.tree=ast.parse(self.source)
 def function(self,name):
  return next(n for n in self.tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name)
 def test_original_kpro_72_exact_slots(self):
  ns={};exec(compile(ast.Module(body=[self.function('original_kpro_chain_slots')],type_ignores=[]),'bot.py','exec'),ns)
  slots=ns['original_kpro_chain_slots']();self.assertEqual(len(slots),72);self.assertEqual(len(set(slots)),72)
  self.assertEqual(slots[:4],((0,0),(2,0),(4,0),(6,0)));self.assertEqual(slots[4],(7,0));self.assertEqual(slots[-1],(23,45))
 def test_hourly_bima_account_slots_and_preserved_kpro_union(self):
  ns={}
  nodes=[self.function(name) for name in ['bima_auto_download_slots','bima_scheduled_account','original_kpro_chain_slots']]
  exec(compile(ast.Module(body=nodes,type_ignores=[]),'bot.py','exec'),ns)
  slots=ns['bima_auto_download_slots']()
  self.assertEqual(slots,tuple((h,0) for h in range(9,24)))
  self.assertEqual([ns['bima_scheduled_account'](h) for h,_ in slots],['1']*5+['2']*5+['1','2','1','2','1'])
  for h in [0,8,24]:
   with self.assertRaises(ValueError):ns['bima_scheduled_account'](h)
  original=set(ns['original_kpro_chain_slots']())
  standalone=original-set(slots)
  self.assertEqual(len(standalone),57)
  self.assertFalse(standalone & set(slots))
  self.assertEqual(standalone | set(slots),original)
 def test_skip_either_running_and_run_when_idle(self):
  for bima,kpro in ((True,False),(False,True),(False,False)):
   lock=asyncio.Lock()
   if bima: asyncio.run(lock.acquire())
   task=AsyncMock();ns={'WFM_SYNC_LOCK':lock,'KPRO_N8N_JOB_LOCK':SimpleNamespace(locked=lambda:kpro),'logger':Mock(),'_send_wfm_auto_download_unlocked':task,'ContextTypes':SimpleNamespace(DEFAULT_TYPE=object)}
   exec(compile(ast.Module(body=[self.function('send_wfm_auto_download')],type_ignores=[]),'bot.py','exec'),ns)
   asyncio.run(ns['send_wfm_auto_download'](object()));self.assertEqual(task.await_count,0 if bima or kpro else 1)
 def test_chain_in_finally(self):
  node=self.function('_send_wfm_auto_download_unlocked'); self.assertTrue(any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='send_kpro_auto_update' for t in ast.walk(node) if isinstance(t,ast.Try) for f in t.finalbody for n in ast.walk(f)))
if __name__=='__main__':unittest.main()
