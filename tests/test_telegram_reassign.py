import unittest
from types import SimpleNamespace as NS
from unittest.mock import MagicMock,AsyncMock,patch
import telegram_reassign as reassign
import postgres_store

class ReassignTests(unittest.IsolatedAsyncioTestCase):
 def api(self):
  store=MagicMock()
  store.get_work_order_assignment.return_value={'id':10,'work_order_id':100,'active':True,'kpro_status':'STARTWORK','main_technician_name':'OLD'}
  store.fetch_active_technicians.return_value=[{'id':1,'full_name':'A','nik':'111'},{'id':2,'full_name':'B','nik':'222'}]
  store.get_technician_by_id.return_value={'id':1,'full_name':'A'}
  return NS(postgres_store=store,get_primary_owner_chat_id=lambda:'147679171',WORK_ORDER_DECKY_CHAT_ID='178398311',build_work_order_admin_destinations=lambda:(('8274106960','Fachry'),),build_bot_assignment_message=lambda a:'ORDER',build_bot_assignment_keyboard=lambda i:None,logger=MagicMock())
 def update(self,uid=147679171,data='wo:reassign:10'):
  return NS(effective_user=NS(id=uid),effective_chat=NS(id=uid),callback_query=NS(data=data,answer=AsyncMock(),message=NS(reply_text=AsyncMock())))
 async def test_role_gate_and_confirm_recheck(self):
  api=self.api()
  for uid in [147679171,8274106960,178398311]:self.assertTrue(reassign.allowed(api,self.update(uid)))
  denied=self.update(999);self.assertFalse(reassign.allowed(api,denied))
  handler=reassign.create_handler(api);context=NS(user_data={},bot=NS(send_message=AsyncMock()))
  await handler.entry_points[0].callback(denied,context)
  api.postgres_store.get_work_order_assignment.assert_not_called()
  update=self.update();await handler.entry_points[0].callback(update,context)
  update.callback_query.data='wo:rapick:1';await handler.states[reassign.STATE][0].callback(update,context)
  update.callback_query.data='wo:rapick:0';await handler.states[reassign.STATE][0].callback(update,context)
  await handler.states[reassign.STATE][1].callback(denied,context)
  api.postgres_store.create_work_order_assignment.assert_not_called()
  api.postgres_store.create_work_order_assignment.return_value={'id':11}
  api.postgres_store.get_work_order_assignment.return_value={'id':11,'main_technician_name':'A','main_technician_chat_id':'123'}
  update.callback_query.data='wo:raconfirm';await handler.states[reassign.STATE][1].callback(update,context)
  self.assertEqual(api.postgres_store.create_work_order_assignment.call_args.kwargs['expected_assignment_id'],10)
  self.assertEqual(api.postgres_store.create_work_order_assignment.call_args.kwargs['main_technician_id'],1)
  self.assertNotIn(reassign.KEY,context.user_data)
 async def test_paging_and_search_reach_technicians_after_first_twelve(self):
  from telegram import ForceReply
  api=self.api();api.postgres_store.fetch_active_technicians.return_value=[{'id':i,'full_name':'TEKNISI '+str(i).zfill(2),'nik':str(100+i)} for i in range(1,26)]+[{'id':99,'full_name':'ZULFIKAR','nik':'99999'}]
  handler=reassign.create_handler(api);update=self.update();update.callback_query.message.edit_text=AsyncMock();context=NS(user_data={})
  await handler.entry_points[0].callback(update,context)
  self.assertEqual(len(context.user_data[reassign.KEY]['choices']),12)
  self.assertNotIn(99,context.user_data[reassign.KEY]['choices'])
  update.callback_query.data='wo:rapage:1';await handler.states[reassign.STATE][3].callback(update,context)
  self.assertEqual(context.user_data[reassign.KEY]['page'],1)
  self.assertIn(13,context.user_data[reassign.KEY]['choices'])
  update.callback_query.data='wo:rasearch';await handler.states[reassign.STATE][4].callback(update,context)
  self.assertIsInstance(update.callback_query.message.reply_text.call_args.kwargs['reply_markup'],ForceReply)
  update.callback_query=None;update.message=NS(text='99999',reply_text=AsyncMock())
  await handler.states[reassign.STATE][5].callback(update,context)
  self.assertEqual(context.user_data[reassign.KEY]['choices'],[99])
  self.assertEqual(context.user_data[reassign.KEY]['page'],0)

 async def test_inactive_assignment_cannot_open(self):
  api=self.api();api.postgres_store.get_work_order_assignment.return_value={'id':10,'active':False}
  handler=reassign.create_handler(api);context=NS(user_data={})
  await handler.entry_points[0].callback(self.update(),context)
  self.assertNotIn(reassign.KEY,context.user_data)

 async def test_stale_group_button_resolves_same_order_for_each_admin(self):
  for uid in [147679171,8274106960,178398311]:
   for chat_id in [-1003936924358,uid]:
    with self.subTest(uid=uid,chat=chat_id):
     api=self.api();old={'id':10,'work_order_id':100,'active':False}
     latest={'id':11,'work_order_id':100,'active':True,'kpro_status':'STARTWORK'}
     api.postgres_store.get_work_order_assignment.side_effect=[old,latest]
     api.postgres_store.get_work_order_detail.return_value={'latest_assignment_id':11}
     update=self.update(uid);update.effective_chat.id=chat_id
     context=NS(user_data={});handler=reassign.create_handler(api)
     state=await handler.entry_points[0].callback(update,context)
     self.assertEqual(state,reassign.STATE)
     self.assertEqual(context.user_data[reassign.KEY]['assignment_id'],11)
     update.callback_query.message.reply_text.assert_awaited_once()
     api.postgres_store.create_work_order_assignment.assert_not_called()

 async def test_stale_button_never_switches_to_another_order_or_final_order(self):
  for latest in [{'id':11,'work_order_id':200,'active':True},
                 {'id':11,'work_order_id':100,'active':True,'kpro_status':'COMPWORK'}]:
   api=self.api();api.postgres_store.get_work_order_assignment.side_effect=[{'id':10,'work_order_id':100,'active':False},latest]
   api.postgres_store.get_work_order_detail.return_value={'latest_assignment_id':11}
   context=NS(user_data={});handler=reassign.create_handler(api)
   await handler.entry_points[0].callback(self.update(),context)
   self.assertNotIn(reassign.KEY,context.user_data)

 async def test_unauthorized_group_user_cannot_resolve_stale_button(self):
  api=self.api();u=self.update(999);u.effective_chat.id=-1003936924358
  await reassign.create_handler(api).entry_points[0].callback(u,NS(user_data={}))
  api.postgres_store.get_work_order_assignment.assert_not_called()

class AtomicGuardTests(unittest.TestCase):
 def test_web_assignment_updates_notification_reference(self):
  connection=MagicMock();cursor=connection.__enter__.return_value.cursor.return_value.__enter__.return_value
  cursor.fetchone.side_effect=[(100,),(1,'111','A','123',None,None),(11,100,'A')]
  cursor.fetchall.return_value=[(42,)]
  def execute(query,params=None):
   if params==(1,):cursor.description=[NS(name=n) for n in ['id','nik','full_name','telegram_chat_id','chat_id','telegram_user_id']]
   if params and len(params)==14:cursor.description=[NS(name=n) for n in ['id','work_order_id','main_technician_name']]
  cursor.execute.side_effect=execute
  with patch.object(postgres_store,'is_write_enabled',return_value=True),patch.object(postgres_store,'_connect',return_value=connection):
   result=postgres_store.create_work_order_assignment(100,main_technician_id=1,assigned_by='WEB PANEL')
  self.assertEqual(result['notification_ids'],[42])
  self.assertEqual(cursor.execute.call_args.args[1],(11,100))

 def test_stale_assignment_rejected_before_any_insert(self):
  connection=MagicMock();cursor=connection.__enter__.return_value.cursor.return_value.__enter__.return_value
  cursor.fetchone.side_effect=[(100,),(999,)]
  with patch.object(postgres_store,'is_write_enabled',return_value=True),patch.object(postgres_store,'_connect',return_value=connection),patch.object(postgres_store,'sql',MagicMock()):
   with self.assertRaisesRegex(ValueError,'Assignment sudah berubah'):
    postgres_store.create_work_order_assignment(100,main_technician_id=1,expected_assignment_id=10)
  self.assertEqual(cursor.execute.call_count,2)

if __name__=='__main__':unittest.main()
