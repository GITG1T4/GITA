import ast,asyncio,sys,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,Mock,patch
class BrowserQueueTests(unittest.IsolatedAsyncioTestCase):
 def build(self,lock,recovery):
  tree=ast.parse(Path('bot.py').read_text(encoding='utf-8'));n=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='run_wfm_download_exclusive');n.returns=None
  ns={'asyncio':asyncio,'BROWSER_AUTOMATION_LOCK':lock,'BIMA_LOGIN_SESSIONS':{},'logger':Mock(),'run_wfm_download':AsyncMock()}
  exec(compile(ast.Module(body=[n],type_ignores=[]),'bot.py','exec'),ns)
  return ns[n.name]
 async def test_wait_then_download_and_release(self):
  lock=asyncio.Lock();await lock.acquire();recovery=AsyncMock(return_value='ok');fn=self.build(lock,recovery)
  with patch.dict(sys.modules,{'bima_auto_login':SimpleNamespace(run_with_recovery=recovery)}), patch('bima_update_pause.download_paused',return_value=False), patch('bima_accounts.require_export_available'):
   task=asyncio.create_task(fn(browser_wait_seconds=1));await asyncio.sleep(.01);recovery.assert_not_awaited();lock.release();self.assertEqual(await task,'ok')
  self.assertFalse(lock.locked())
 async def test_timeout_does_not_release_other_owner(self):
  lock=asyncio.Lock();await lock.acquire();fn=self.build(lock,None)
  with self.assertRaises(RuntimeError):await fn(browser_wait_seconds=.01)
  self.assertTrue(lock.locked());lock.release()
 async def test_download_error_releases_lock(self):
  lock=asyncio.Lock();recovery=AsyncMock(side_effect=ValueError('download'));fn=self.build(lock,recovery)
  with patch.dict(sys.modules,{'bima_auto_login':SimpleNamespace(run_with_recovery=recovery)}), patch('bima_update_pause.download_paused',return_value=False), patch('bima_accounts.require_export_available'):
   with self.assertRaises(ValueError):await fn(browser_wait_seconds=1)
  self.assertFalse(lock.locked())
if __name__=='__main__':unittest.main()
