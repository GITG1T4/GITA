import inspect
import unittest
from pathlib import Path

import bot
import postgres_store


class NewOrderNotificationTests(unittest.TestCase):
    def test_discovery_uses_canonical_ao_startwork_and_activation_watermark(self):
        source = inspect.getsource(postgres_store.discover_new_startwork_notifications)

        self.assertIn("upper(trim(co.canonical_order_id))", source)
        self.assertIn("upper(trim(co.final_status)) = 'STARTWORK'", source)
        self.assertIn("upper(trim(coalesce(w.kpro_status, ''))) = 'STARTWORK'", source)
        self.assertIn("w.first_seen_at >= settings.activated_at", source)
        self.assertIn("older.first_seen_at < settings.activated_at", source)
        self.assertIn("from new_aos fresh", source)
        self.assertIn("order by status_at desc", source)
        self.assertIn("on conflict (canonical_order_id) do nothing", source)

    def test_migration_keeps_one_notification_per_canonical_ao(self):
        migration = (
            Path(__file__).parents[1]
            / "migrations"
            / "supabase"
            / "024_work_order_new_notifications.sql"
        ).read_text(encoding="utf-8")

        self.assertIn("unique (canonical_order_id)", migration.lower())
        self.assertIn("activated_at timestamptz not null default now()", migration.lower())
        self.assertIn("work_order_notification_deliveries", migration)

    def test_topic_routing_prioritizes_samba_manggu_over_general_kri(self):
        self.assertEqual(
            bot.route_work_order_topic({"sto2": "KRI", "area": "SAMBA"}),
            (bot.WORK_ORDER_TOPIC_SAMBA_MANGGU, "WO SAMBA MANGGU"),
        )
        self.assertEqual(
            bot.route_work_order_topic({"sto2": "KRI", "area": "KRI"}),
            (bot.WORK_ORDER_TOPIC_KRI_KSO, "WO KRI & KSO"),
        )
        self.assertEqual(
            bot.route_work_order_topic({"sto2": "KKN", "area": "KKN"}),
            (bot.WORK_ORDER_TOPIC_KKN, "WO KURUN"),
        )
        self.assertEqual(
            bot.route_work_order_topic({"sto2": "MTW", "area": "MUARA TEWEH"}),
            (None, "BELUM ADA ROUTING TOPIK"),
        )

    def test_admin_message_uses_selected_startwork_wonum(self):
        message = bot.build_new_order_admin_message(
            {"canonical_order_id": "AO-1", "work_order_id": 9},
            {
                "wonum": "WO-STARTWORK",
                "oss_order_id": "OSS-1",
                "service_no_display": "1620001",
                "service_area": "SA PALANGKARAYA",
                "sto2": "PLK",
                "area": "PALANGKARAYA",
                "booking_date_display": "26/08/2026 15:00 WIB",
                "customer_name": "PELANGGAN",
                "customer_address": "ALAMAT",
            },
        )

        self.assertIn("ORDER BARU · STARTWORK", message)
        self.assertIn("WO-STARTWORK", message)
        self.assertIn("AO-1", message)

    def test_bot_assignment_is_locked_and_never_reassigns_existing_order(self):
        source = inspect.getsource(postgres_store.assign_work_order_notification)

        self.assertIn("for update", source.lower())
        self.assertIn('if notification.get("assignment_id")', source)
        self.assertIn("and active is true", source)
        self.assertNotIn("set active = false", source.lower())

    def test_owner_can_toggle_personal_and_group_independently(self):
        _text, keyboard = bot.build_work_order_notification_settings_message(
            {"personal_enabled": True, "group_enabled": False}
        )
        callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]

        self.assertIn("wo:notif:toggle:personal", callbacks)
        self.assertIn("wo:notif:toggle:group", callbacks)


if __name__ == "__main__":
    unittest.main()
