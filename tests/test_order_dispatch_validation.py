import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import bot
import postgres_store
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

    def test_ao_indihome_create_without_odp_is_assignable(self):
        """KPRO can legitimately omit ODP from an otherwise usable order."""
        for value in ("", None):
            with self.subTest(odp=value):
                order = dict(self.order, odp=value)
                completeness = bot.evaluate_work_order_dispatch_completeness({}, order)
                self.assertTrue(completeness["complete"])
                self.assertNotIn("ODP", completeness["missing_fields"])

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
        store.get_work_order_detail.return_value = {"sto2": "KKN", "area": "KKN"}
        telegram = SimpleNamespace(send_message=AsyncMock())

        def run_task(task_factory):
            asyncio.run(task_factory(telegram))

        assignment = {"id": 11, "work_order_id": 9, "wonum": "WO-1", "main_technician_name": "Teknisi KKN"}
        store.get_work_order_assignment.return_value = {**assignment, "sc_order": "AOk1", "customer_name": "Pelanggan Uji", "main_technician_username": "teknisi_kkn"}
        with patch.object(web, "postgres_store", store), \
             patch.object(web.bot, "WORK_ORDER_NEW_GROUP_CHAT_ID", "-100123"), \
             patch.object(web, "run_telegram_task", side_effect=run_task):
            result = web.send_work_order_assignment_group_notification(assignment)

        self.assertEqual(result, {"sent": True, "detail": "WO KURUN"})
        telegram.send_message.assert_awaited_once()
        self.assertEqual(telegram.send_message.call_args.kwargs["chat_id"], "-100123")
        self.assertEqual(telegram.send_message.call_args.kwargs["message_thread_id"], bot.WORK_ORDER_TOPIC_KKN)
        self.assertIn("AOk1", telegram.send_message.call_args.kwargs["text"])
        self.assertIn("Pelanggan Uji", telegram.send_message.call_args.kwargs["text"])
        self.assertIn("@teknisi_kkn", telegram.send_message.call_args.kwargs["text"])
        self.assertIsNotNone(telegram.send_message.call_args.kwargs["reply_markup"])

    def test_group_button_authorizes_only_assigned_telegram_users(self):
        assignment = {"main_technician_chat_id": "101", "partner_technician_chat_id": "202"}
        self.assertTrue(postgres_store._work_order_update_actor(assignment, "101"))
        self.assertTrue(postgres_store._work_order_update_actor(assignment, "202"))
        self.assertFalse(postgres_store._work_order_update_actor(assignment, "303"))

    def test_web_assignment_group_skips_unrouted_sto(self):
        store = MagicMock()
        store.get_work_order_notification_settings.return_value = {"group_enabled": True}
        store.get_work_order_detail.return_value = {"sto2": "MTW", "area": "MUARA TEWEH"}
        store.get_work_order_assignment.return_value = {"id": 11, "work_order_id": 9}
        with patch.object(web, "postgres_store", store), patch.object(web.bot, "WORK_ORDER_NEW_GROUP_CHAT_ID", "-100123"), patch.object(web, "run_telegram_task") as run_task:
            result = web.send_work_order_assignment_group_notification({"id": 11, "work_order_id": 9})
        self.assertEqual(result, {"sent": False, "detail": "Routing topik STO/Area belum tersedia"})
        run_task.assert_not_called()


if __name__ == "__main__":
    unittest.main()
