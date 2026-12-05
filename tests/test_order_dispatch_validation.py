import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import bot
import web_app as web


class DispatchValidationTests(unittest.TestCase):
    def setUp(self):
        self.order = dict(order_code="AO-TEST", product="INDIHOME", crm_type="CREATE",
            odp="ODP-PLK-ABC/001", latitude="-2.21", longitude="113.92",
            package_name="75 Mbps Internet", customer_name="PELANGGAN UJI",
            contact_phone="+62 (812) 3456-7890", customer_address="Jalan Contoh Nomor 1")

    def evaluate(self):
        return bot.evaluate_work_order_dispatch_completeness({}, self.order)

    def test_valid_order(self):
        self.assertTrue(self.evaluate()["complete"])

    def test_masked_identity_blocked_for_every_category(self):
        for category in ("AO", "MO", "PDA", "INDIBIZ", "SC", ""):
            for crm in ("CREATE", "MODIFY", "", "-"):
                for field in ("customer_name", "contact_phone", "customer_address"):
                    for marker in ("*", "＊", "✱", "•", "●"):
                        with self.subTest(category=category, crm=crm, field=field, marker=marker):
                            order = dict(self.order, order_code=category + "-TEST", crm_type=crm)
                            order[field] += marker
                            self.assertFalse(bot.evaluate_work_order_dispatch_completeness({}, order)["complete"])

    def test_missing_identity_rejected(self):
        for field in ("customer_name", "contact_phone", "customer_address"):
            for value in ("", "-", "N/A", None):
                with self.subTest(field=field, value=value):
                    order = dict(self.order, **{field: value})
                    self.assertFalse(bot.evaluate_work_order_dispatch_completeness({}, order)["complete"])

    def test_unknown_ao_classification_does_not_bypass_full_checks(self):
        for product in ("", "-", "INDIHOME"):
            for crm in ("", "-", "CREATE"):
                order = dict(self.order, product=product, crm_type=crm, odp="-")
                self.assertIn("ODP", bot.evaluate_work_order_dispatch_completeness({}, order)["missing_fields"])

    def test_other_categories_do_not_require_optional_network_fields(self):
        self.order.update(order_code="MO-TEST", crm_type="MODIFY", odp="", package_name="", latitude="", longitude="")
        self.assertTrue(self.evaluate()["complete"])
        self.order["odp"] = "ODP-***"
        self.assertIn("ODP", self.evaluate()["missing_fields"])

    def test_phone_with_letters_is_not_valid(self):
        self.order["contact_phone"] = "628123456789abc"
        self.assertIn("Nomor kontak", self.evaluate()["missing_fields"])

    def test_masked_order_waits_without_ready_order_delivery(self):
        self.order.update(crm_type="-", customer_name="P***** U**")
        store = MagicMock()
        store.new_order_notification_delivery_eligible.return_value = True
        store.get_work_order_detail.return_value = self.order
        telegram = SimpleNamespace(send_message=AsyncMock())
        warning = AsyncMock(return_value=(1, ""))
        promote = AsyncMock()
        with patch.object(bot, "postgres_store", store), patch.object(bot, "send_or_update_incomplete_order_warning", warning), patch.object(bot, "promote_owner_warning_to_complete_order", promote):
            asyncio.run(bot._deliver_new_work_order_notifications(
                SimpleNamespace(bot=telegram), [{"id": 7, "work_order_id": 9}], {"personal_enabled": True}))
        store.wait_for_work_order_notification_data.assert_called_once()
        self.assertIn("Nama pelanggan", store.wait_for_work_order_notification_data.call_args.kwargs["missing_fields"])
        warning.assert_awaited_once()
        promote.assert_not_awaited()
        telegram.send_message.assert_not_awaited()
        store.finish_work_order_new_notification.assert_not_called()

    def test_web_assignment_rejected_before_database_write(self):
        self.order["contact_phone"] = "6***********"
        store = MagicMock()
        store.get_work_order_detail.return_value = self.order
        with web.app.test_request_context("/work-orders/9/assign", method="POST", data={"main_technician_id": "3"}), patch.object(web, "postgres_store", store):
            response = web.work_order_assign(9)
        self.assertEqual(response.status_code, 302)
        self.assertEqual([call[0] for call in store.mock_calls], ["get_work_order_detail"])

    def test_web_assignment_sends_kkn_to_same_group_topic(self):
        store = MagicMock()
        store.get_work_order_notification_settings.return_value = {"group_enabled": True}
        store.get_work_order_detail.return_value = {"sto2": "KKN", "area": "KKN", "order_code": "AO-TEST-KKN", "customer_name": "PELANGGAN KKN", "maps_url": "https://maps.google.com/?q=-2,113"}
        store.get_work_order_assignment.return_value = {"main_technician_username": "GUVI_84", "partner_technician_name": "Partner", "partner_technician_username": "partner_test"}
        telegram = SimpleNamespace(send_message=AsyncMock())

        def run_task(task_factory):
            asyncio.run(task_factory(telegram))

        assignment = {"id": 11, "work_order_id": 9, "wonum": "WO-1", "main_technician_name": "Teknisi KKN"}
        with patch.object(web, "postgres_store", store), \
             patch.object(web.bot, "WORK_ORDER_NEW_GROUP_CHAT_ID", "-100123"), \
             patch("wo_live_messages.track_assignment_message"), \
             patch.object(web, "run_telegram_task", side_effect=run_task):
            result = web.send_work_order_assignment_group_notification(assignment)

        self.assertEqual(result, {"sent": True, "detail": "WO KURUN"})
        telegram.send_message.assert_awaited_once()
        keyboard = telegram.send_message.call_args.kwargs["reply_markup"]
        self.assertEqual([b.callback_data for row in keyboard.inline_keyboard for b in row], ["wo:reassign:11", "wo:update:11:PROGRESS", "wo:update:11:BLOCKED", "wo:update:11:AHR_DONE"])
        store.get_work_order_assignment.assert_called_once_with(11)
        self.assertIn("Telegram : @GUVI_84", telegram.send_message.call_args.kwargs["text"])
        self.assertIn("Telegram partner : @partner_test", telegram.send_message.call_args.kwargs["text"])
        message = telegram.send_message.call_args.kwargs["text"]
        self.assertIn("AO-TEST-KKN", message)
        self.assertIn("PELANGGAN KKN", message)
        self.assertIn("https://maps.google.com/?q=-2,113", message)
        self.assertIn("Teknisi KKN", message)
        self.assertEqual(telegram.send_message.call_args.kwargs["chat_id"], "-100123")
        self.assertEqual(telegram.send_message.call_args.kwargs["message_thread_id"], bot.WORK_ORDER_TOPIC_KKN)

    def test_personal_assignment_sends_keyboard_to_main_and_partner(self):
        store = MagicMock()
        store.get_work_order_assignment.return_value = {"id": 11, "main_technician_chat_id": "111", "partner_technician_chat_id": "222"}
        telegram = SimpleNamespace(send_message=AsyncMock())
        with patch.object(web, "postgres_store", store), \
             patch("wo_live_messages.track_assignment_message"), \
             patch("technician_location.send_prompt", AsyncMock()), \
             patch.object(web, "run_telegram_task", side_effect=lambda f: asyncio.run(f(telegram))):
            result = web.send_work_order_assignment_notification(11)
        self.assertEqual(result["sent"], 2)
        for call in telegram.send_message.await_args_list:
            self.assertEqual(len([b for row in call.kwargs["reply_markup"].inline_keyboard for b in row]), 4)

    def test_assignment_mentions_user_without_username(self):
        text = web.build_work_order_assignment_message({"main_technician_name": "A & B", "main_technician_chat_id": "12345", "partner_technician_name": "Partner", "partner_technician_chat_id": "-100123"})
        self.assertIn('<a href="tg://user?id=12345">A &amp; B</a>', text)
        self.assertNotIn('tg://user?id=-100123', text)
        self.assertIn("Telegram partner : -", text)

    def test_web_assignment_group_skips_unrouted_sto(self):
        store = MagicMock()
        store.get_work_order_notification_settings.return_value = {"group_enabled": True}
        store.get_work_order_detail.return_value = {"sto2": "MTW", "area": "MUARA TEWEH"}
        with patch.object(web, "postgres_store", store), patch.object(web.bot, "WORK_ORDER_NEW_GROUP_CHAT_ID", "-100123"), patch.object(web, "run_telegram_task") as run_task:
            result = web.send_work_order_assignment_group_notification({"work_order_id": 9})
        self.assertEqual(result, {"sent": False, "detail": "Routing topik STO/Area belum tersedia"})
        run_task.assert_not_called()


if __name__ == "__main__":
    unittest.main()
