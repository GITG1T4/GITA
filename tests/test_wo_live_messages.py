import unittest
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock
from telegram.error import BadRequest, Forbidden, NetworkError, TimedOut
import bot
import wo_live_messages as live

class LiveMessagesTests(unittest.IsolatedAsyncioTestCase):
    async def test_assigned_notification_refresh_keeps_all_update_buttons(self):
        notification={'id':5,'work_order_id':7,'assignment_id':8}
        for chat in ('111','-100123'):
            client=SimpleNamespace(edit_message_text=AsyncMock())
            row={'notification_id':5,'chat_id':chat,'message_id':44,'content_hash':'old'}
            with patch.object(live,'candidates',return_value=[row]), patch.object(live.store,'is_write_enabled',return_value=True), patch.object(live.store,'get_work_order_new_notification',return_value=notification), patch.object(live.store,'get_work_order_detail',return_value={'id':7,'wonum':'WO1'}), patch.object(live,'save_result'):
                await live.refresh_live_messages(SimpleNamespace(bot=client))
            markup=str(client.edit_message_text.await_args.kwargs['reply_markup'].to_dict())
            for status in ('PROGRESS','BLOCKED','AHR_DONE'):
                self.assertIn('wo:update:8:'+status,markup)

    async def test_assignment_edit_restores_buttons_in_personal_and_group(self):
        notification={'id':5,'work_order_id':7,'assignment_id':8}
        deliveries=[{'delivery_status':'SENT','chat_id':chat,'telegram_message_id':44} for chat in ('111','-100123')]
        client=SimpleNamespace(edit_message_text=AsyncMock())
        with patch.object(bot.postgres_store,'get_work_order_new_notification',return_value=notification), patch.object(bot.postgres_store,'get_work_order_detail',return_value={'id':7,'wonum':'WO1'}), patch.object(bot.postgres_store,'fetch_work_order_notification_deliveries',return_value=deliveries):
            await bot.update_new_order_admin_messages(client,5)
        self.assertEqual(client.edit_message_text.await_count,2)
        for call in client.edit_message_text.await_args_list:
            markup=str(call.kwargs['reply_markup'].to_dict())
            for status in ('PROGRESS','BLOCKED','AHR_DONE'):
                self.assertIn('wo:update:8:'+status,markup)

    async def test_updated_data_edits_same_message_and_preserves_assignment(self):
        row={'chat_id':'123','message_id':44,'assignment_id':8,'content_hash':'old'}
        assignment={'id':8,'work_order_id':7,'active':True,'wonum':'WO1','odp':'ODP-NEW','contact_phone':'08123456789'}
        client=SimpleNamespace(edit_message_text=AsyncMock())
        with patch.object(live,'candidates',return_value=[row]),patch.object(live.store,'is_write_enabled',return_value=True),patch.object(live.store,'get_work_order_assignment',return_value=assignment),patch.object(live,'save_result') as save:
            await live.refresh_live_messages(SimpleNamespace(bot=client))
        args=client.edit_message_text.call_args.kwargs
        self.assertEqual((args['chat_id'],args['message_id']),('123',44))
        self.assertIn('ODP-NEW',args['text'])
        self.assertIn('08123456789',args['text'])
        self.assertIn('wo:update:8:PROGRESS',str(args['reply_markup'].to_dict()))
        self.assertTrue(save.call_args.args[1])

    async def test_unchanged_data_does_not_call_telegram(self):
        keyboard=bot.build_bot_assignment_keyboard(8)
        row={'chat_id':'123','message_id':44,'content_hash':live.content_hash('same',keyboard)}
        client=SimpleNamespace(edit_message_text=AsyncMock())
        with patch.object(live,'candidates',return_value=[row]),patch.object(live.store,'is_write_enabled',return_value=True),patch.object(live,'render',return_value=('same',keyboard)),patch.object(live,'save_result'):
            await live.refresh_live_messages(SimpleNamespace(bot=client))
        client.edit_message_text.assert_not_called()

    async def refresh_with_error(self,error):
        keyboard=bot.build_bot_assignment_keyboard(8)
        row={'chat_id':'123','message_id':44,'content_hash':'old'}
        client=SimpleNamespace(edit_message_text=AsyncMock(side_effect=error))
        with patch.object(live,'candidates',return_value=[row]),patch.object(live.store,'is_write_enabled',return_value=True),patch.object(live,'render',return_value=('new',keyboard)),patch.object(live,'save_result') as save,self.assertLogs(live.logger,'WARNING'):
            await live.refresh_live_messages(SimpleNamespace(bot=client))
        return save.call_args.args[1:]

    async def test_permanent_rejection_stops_further_edits(self):
        for error in (Forbidden('Forbidden: user is deactivated'),BadRequest('Message to edit not found'),BadRequest("Message can't be edited")):
            self.assertEqual(await self.refresh_with_error(error),(None,True),str(error))

    async def test_temporary_failure_is_tried_again(self):
        for error in (TimedOut(),NetworkError('httpx.ConnectError'),Forbidden('Forbidden: bot was blocked by the user')):
            self.assertEqual(await self.refresh_with_error(error),(None,False),str(error))

    async def test_incomplete_order_is_distributed_without_waiting(self):
        notification={'id':7,'work_order_id':9,'canonical_order_id':'AO1'}
        order={'id':9,'wonum':'WO1','sto2':'PLK'}
        client=SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=44)))
        with patch.object(bot.postgres_store,'new_order_notification_delivery_eligible',return_value=True),patch.object(bot.postgres_store,'get_work_order_detail',return_value=order),patch.object(bot,'promote_owner_warning_to_complete_order',new=AsyncMock()),patch.object(bot.postgres_store,'fetch_work_order_notification_deliveries',return_value=[]),patch.object(bot,'build_work_order_personal_destinations',return_value=[('123','Owner')]),patch.object(bot.postgres_store,'record_work_order_notification_delivery'),patch.object(bot.postgres_store,'finish_work_order_new_notification'),patch.object(bot.postgres_store,'wait_for_work_order_notification_data') as wait:
            await bot._deliver_new_work_order_notifications(SimpleNamespace(bot=client),[notification],{'personal_enabled':True})
        wait.assert_not_called()
        self.assertIn('wo:newassign:7',str(client.send_message.call_args.kwargs['reply_markup'].to_dict()))
