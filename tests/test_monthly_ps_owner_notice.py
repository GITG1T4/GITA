import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
from monthly_ps_export import notify_primary_owner,command
class OwnerNotice(unittest.IsolatedAsyncioTestCase):
 async def test_only_primary_owner_gets_username_and_id(self):
  bot=SimpleNamespace(send_message=AsyncMock());api=SimpleNamespace(get_primary_owner_chat_id=lambda:'primary-only')
  update=SimpleNamespace(effective_user=SimpleNamespace(id=123,username='sample_user',full_name='Sample User'))
  await notify_primary_owner(update,SimpleNamespace(bot=bot,args=['10','2026']),api)
  bot.send_message.assert_awaited_once();kw=bot.send_message.call_args.kwargs
  self.assertEqual(kw['chat_id'],'primary-only');self.assertIn('@sample_user',kw['text']);self.assertIn('ID: 123',kw['text']);self.assertIsNone(kw['parse_mode'])
 async def test_missing_username_and_invalid_args(self):
  bot=SimpleNamespace(send_message=AsyncMock());api=SimpleNamespace(get_primary_owner_chat_id=lambda:'primary-only')
  await notify_primary_owner(SimpleNamespace(effective_user=SimpleNamespace(id=321)),SimpleNamespace(bot=bot,args=['invalid']),api)
  self.assertIn('Tidak memiliki username',bot.send_message.call_args.kwargs['text']);self.assertIn('ID: 321',bot.send_message.call_args.kwargs['text'])
 async def test_notice_failure_does_not_stop_command(self):
  bot=SimpleNamespace(send_message=AsyncMock(side_effect=RuntimeError('offline')));api=SimpleNamespace(get_primary_owner_chat_id=lambda:'primary-only');msg=SimpleNamespace(reply_text=AsyncMock())
  update=SimpleNamespace(effective_user=SimpleNamespace(id=1),effective_chat=SimpleNamespace(type='private'),effective_message=msg)
  with patch('bot_menu.api_module',return_value=api),patch('logging.Logger.exception'):
   await command(update,SimpleNamespace(bot=bot,args=['10'],user_data={}))
  self.assertIn('/start',msg.reply_text.call_args.args[0])
if __name__=='__main__':unittest.main()
