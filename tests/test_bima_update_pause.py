import tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,MagicMock,patch
import bima_update_pause as pause

class PauseTests(unittest.IsolatedAsyncioTestCase):
 async def test_pause_preserves_kpro_and_does_not_download(self):
  with tempfile.TemporaryDirectory() as folder:
   marker=Path(folder)/'pause';marker.write_text('{}')
   api=SimpleNamespace(logger=MagicMock(),BIMA_KPRO_AUTO_CHAIN_ENABLED=True,KPRO_AUTO_UPDATE_ENABLED=True,send_kpro_without_bima_export=AsyncMock())
   with patch.object(pause,'PAUSE_FILE',marker):self.assertTrue(await pause.skip_automatic_bima('context',api))
   api.send_kpro_without_bima_export.assert_awaited_once_with('context')
 async def test_no_marker_leaves_original_behavior(self):
  with tempfile.TemporaryDirectory() as folder:
   with patch.object(pause,'PAUSE_FILE',Path(folder)/'missing'):
    self.assertFalse(await pause.skip_automatic_bima(None,SimpleNamespace()))
 async def test_pause_does_not_enable_disabled_kpro(self):
  with tempfile.TemporaryDirectory() as folder:
   marker=Path(folder)/'pause';marker.write_text('{}')
   api=SimpleNamespace(logger=MagicMock(),BIMA_KPRO_AUTO_CHAIN_ENABLED=True,KPRO_AUTO_UPDATE_ENABLED=False,send_kpro_without_bima_export=AsyncMock())
   with patch.object(pause,'PAUSE_FILE',marker):self.assertTrue(await pause.skip_automatic_bima(None,api))
   api.send_kpro_without_bima_export.assert_not_awaited()
