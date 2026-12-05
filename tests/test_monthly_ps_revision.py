import unittest,asyncio,tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
from monthly_ps_export import source_detail,command
class Revision(unittest.TestCase):
 def test_source_assignment_and_description_fallback(self):
  row=source_detail('WO1',{'Description':'Install STB','Workzone':'PLK','Product Name':''},{'CHIEF_NAME':'Source Tech','CHIEF_CODE':'123','PRODUCT':'INDIHOME','STATUS':'COMPWORK'},{})
  self.assertEqual(row[9:12],['Source Tech','123','KPRO CHIEF']);self.assertEqual(row[14],'Install STB');self.assertEqual(row[17],'BIMA Description');self.assertEqual(row[18],'INDIHOME');self.assertEqual(row[19],'KPRO PRODUCT')
 def test_no_web_fallback_when_source_assignment_missing(self):
  row=source_detail('WO1',{}, {}, {})
  self.assertEqual(row[11],'Tidak tersedia');self.assertNotIn('SA',row[9])
 def test_unknown_user_can_download_after_start(self):
  async def run():
   with tempfile.TemporaryDirectory() as folder:
    p=Path(folder)/'test.xlsx';p.write_bytes(b'test')
    msg=SimpleNamespace(reply_text=AsyncMock(),reply_document=AsyncMock());update=SimpleNamespace(effective_chat=SimpleNamespace(type='private'),effective_user=SimpleNamespace(id=999999),effective_message=msg);context=SimpleNamespace(args=['10','2026'],user_data={'monthly_ps_started':True})
    with patch('monthly_ps_export.notify_primary_owner',new=AsyncMock()),patch('bot_menu.api_module',return_value=SimpleNamespace()),patch('monthly_ps_export.build_export',return_value={'path':str(p),'wo':1,'missing_kpro':0}):await command(update,context)
    msg.reply_document.assert_awaited_once()
  asyncio.run(run())
 def test_start_required_for_new_user(self):
  async def run():
   msg=SimpleNamespace(reply_text=AsyncMock(),reply_document=AsyncMock());update=SimpleNamespace(effective_chat=SimpleNamespace(type='private'),effective_user=SimpleNamespace(id=999),effective_message=msg)
   with patch('monthly_ps_export.notify_primary_owner',new=AsyncMock()),patch('bot_menu.api_module',return_value=SimpleNamespace()),patch('monthly_ps_export.build_export') as build:
    await command(update,SimpleNamespace(args=['10'],user_data={}));build.assert_not_called()
   self.assertIn('/start',msg.reply_text.call_args.args[0])
  asyncio.run(run())
if __name__=='__main__':unittest.main()
