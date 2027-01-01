import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, AsyncMock, patch

import postgres_store as store
import bot


class UpdateAccessTests(unittest.TestCase):
    def actor_cursor(self):
        cur = MagicMock()
        cur.description = [SimpleNamespace(name=k) for k in
                           ('id', 'nik', 'full_name', 'telegram_user_id', 'telegram_chat_id', 'chat_id')]
        cur.fetchall.return_value = [(10, 'N1', 'Main', '111', '999', ''),
                                    (20, 'N2', 'Partner', '', '222', '')]
        return cur

    def test_main_and_partner_numeric_identity(self):
        assignment = dict(active=True, main_technician_id=10, partner_technician_id=20)
        for user, expected in [('111', 10), ('222', 20)]:
            self.assertEqual(store._work_order_update_actor(self.actor_cursor(), 'public', assignment, user)['id'], expected)
        for user in ('999', '-222', '', '@Partner', '333'):
            with self.assertRaises(ValueError):
                store._work_order_update_actor(self.actor_cursor(), 'public', assignment, user)

    def test_primary_owner_uses_own_audit_identity(self):
        cur = self.actor_cursor()
        cur.fetchall.return_value = [(50, '88250008', 'MOHAMAD NOOR', '147679171', '', '')]
        with patch.dict(store.os.environ, {'TELEGRAM_OWNER_CHAT_ID': '147679171'}):
            actor = store._work_order_update_actor(cur, 'public', dict(active=True), '147679171')
        self.assertEqual(actor['id'], 50)
        self.assertEqual(cur.execute.call_args.args[1][-2:], (True, '147679171'))

    def test_inactive_assignment_and_ambiguous_account_denied(self):
        with self.assertRaises(ValueError):
            store._work_order_update_actor(self.actor_cursor(), 'public', dict(active=False), '111')
        cur = self.actor_cursor()
        cur.fetchall.return_value *= 2
        with self.assertRaises(ValueError):
            store._work_order_update_actor(cur, 'public', dict(active=True), '111')

    def test_save_checks_latest_assignment_and_rejects_outsider_before_insert(self):
        for latest, user in [(None, '111'), (99, '111'), (2, '333')]:
            cur = self.actor_cursor()
            assignment = dict(id=2, active=True, work_order_id=1, main_technician_id=10, partner_technician_id=20)
            calls = iter([(latest,), tuple(assignment.values())])
            def fetch():
                result = next(calls)
                if len(result) > 1:
                    cur.description = [SimpleNamespace(name=k) for k in assignment]
                return result
            cur.fetchone.side_effect = fetch
            conn = MagicMock()
            conn.__enter__.return_value.cursor.return_value.__enter__.return_value = cur
            with patch.object(store, 'is_write_enabled', return_value=True), patch.object(store, '_connect', return_value=conn):
                with self.assertRaises(ValueError):
                    store.insert_work_order_update(2, status_code='OTW', telegram_user_id=user)
            self.assertFalse(any('insert into' in str(call.args[0]).lower() for call in cur.execute.call_args_list))

    def test_menu_rejects_other_user_without_sending_private_message(self):
        query = SimpleNamespace(data='wo:menu:2', answer=AsyncMock())
        update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=333))
        context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        with patch.object(store, 'authorize_work_order_update', side_effect=ValueError('Tidak berhak')):
            asyncio.run(bot.work_order_update_menu(update, context))
        context.bot.send_message.assert_not_awaited()
        query.answer.assert_awaited_once_with('Tidak berhak', show_alert=True)

    def test_menu_sends_to_user_not_group(self):
        query = SimpleNamespace(data='wo:menu:2', answer=AsyncMock())
        update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=222), effective_chat=SimpleNamespace(type='supergroup'))
        context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        with patch.object(store, 'authorize_work_order_update', return_value=dict(id=2, wonum='WO1')):
            asyncio.run(bot.work_order_update_menu(update, context))
        self.assertEqual(context.bot.send_message.await_args.kwargs['chat_id'], 222)


    def test_all_three_updates_open_note_in_personal(self):
        for status in ("PROGRESS", "BLOCKED", "AHR_DONE"):
            query = SimpleNamespace(data=f'wo:update:2:{status}', answer=AsyncMock(), message=SimpleNamespace(reply_text=AsyncMock()))
            update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=111), effective_chat=SimpleNamespace(type="private"))
            context = SimpleNamespace(user_data={}, bot=SimpleNamespace(send_message=AsyncMock()))
            with patch.object(store, 'is_write_enabled', return_value=True), patch.object(store, 'authorize_work_order_update', return_value=dict(id=2, active=True, wonum="WO1")):
                result = asyncio.run(bot.work_order_update_callback(update, context))
            self.assertEqual(result, bot.STATE_WO_UPDATE_NOTE)
            self.assertEqual(context.user_data['pending_work_order_update']['status_code'], status)

    def test_group_updates_send_private_keyboard_without_pending_group_state(self):
        for status in ("PROGRESS", "BLOCKED", "AHR_DONE"):
            query = SimpleNamespace(data=f'wo:update:2:{status}', answer=AsyncMock(), message=SimpleNamespace(reply_text=AsyncMock()))
            update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=111), effective_chat=SimpleNamespace(type="supergroup"))
            context = SimpleNamespace(user_data={}, bot=SimpleNamespace(send_message=AsyncMock()))
            with patch.object(store, 'is_write_enabled', return_value=True), patch.object(store, 'authorize_work_order_update', return_value=dict(id=2, active=True, wonum="WO1")):
                asyncio.run(bot.work_order_update_callback(update, context))
            self.assertEqual(context.bot.send_message.await_args.kwargs['chat_id'], 111)
            self.assertNotIn('pending_work_order_update', context.user_data)

    def test_group_update_when_private_chat_unavailable_explains_start(self):
        query = SimpleNamespace(data='wo:update:2:PROGRESS',answer=AsyncMock(),message=SimpleNamespace(reply_text=AsyncMock()))
        update = SimpleNamespace(callback_query=query,effective_user=SimpleNamespace(id=111),effective_chat=SimpleNamespace(type='supergroup'))
        context = SimpleNamespace(user_data={},bot=SimpleNamespace(send_message=AsyncMock(side_effect=bot.TelegramError('Forbidden'))))
        with patch.object(store,'is_write_enabled',return_value=True),patch.object(store,'authorize_work_order_update',return_value=dict(id=2,active=True)):
            asyncio.run(bot.work_order_update_callback(update,context))
        self.assertIn('Start',query.message.reply_text.await_args.args[0])
        self.assertNotIn('pending_work_order_update',context.user_data)


if __name__ == '__main__':
    unittest.main()
