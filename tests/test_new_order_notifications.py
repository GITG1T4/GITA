import inspect
import unittest
import unittest.mock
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
        self.assertIn("IDENTITAS ORDER", message)
        self.assertIn("LOKASI PEKERJAAN", message)
        self.assertIn("DATA PELANGGAN", message)
        self.assertIn("DETAIL PEKERJAAN", message)

    def test_muara_teweh_personal_destination_is_owner_only(self):
        with unittest.mock.patch.object(bot, "OWNER_CHAT_ID", "OWNER"), unittest.mock.patch.object(
            bot, "WORK_ORDER_NEW_ADMIN_CHAT_IDS", ("FACHRY", "ALRASYID")
        ), unittest.mock.patch.object(bot, "WORK_ORDER_NEW_ADMIN_LABELS", ("Owner", "Fachry", "Alrasyid")):
            self.assertEqual(
                bot.build_work_order_personal_destinations(
                    {"service_area": "SA MUARA TEWEH", "sto2": "MTW"}
                ),
                (("OWNER", "Owner"),),
            )
            self.assertEqual(
                len(bot.build_work_order_personal_destinations(
                    {"service_area": "SA PALANGKARAYA", "sto2": "PLK"}
                )),
                3,
            )

    def test_assignment_picker_shows_direct_scoped_technician_names(self):
        technicians = [
            {"id": 1, "full_name": "TEKNISI PLK", "nik": "111", "sto": "PLK, PYM", "active": True, "archived_at": None},
            {"id": 2, "full_name": "TEKNISI KKN", "nik": "222", "sto": "KKN", "active": True, "archived_at": None},
        ]
        scoped = bot.filter_work_order_assignment_technicians(
            {"service_area": "SA PALANGKARAYA", "sto2": "PLK"}, technicians
        )
        self.assertEqual([item["id"] for item in scoped], [1])
        keyboard = bot.build_work_order_technician_picker(7, scoped, 0)
        self.assertEqual(keyboard.inline_keyboard[0][0].text, "TEKNISI PLK · 111")
        self.assertEqual(keyboard.inline_keyboard[0][0].callback_data, "wo:newtech:7:1")

    def test_admin_message_refresh_preserves_unassigned_keyboard(self):
        source = inspect.getsource(bot.update_new_order_admin_messages)
        self.assertIn('if notification.get("assignment_id")', source)
        self.assertIn("build_new_order_admin_keyboard", source)
        self.assertIn("reply_markup=keyboard", source)

    def test_assignment_search_is_not_limited_to_picker_sto(self):
        source = inspect.getsource(bot.work_order_admin_assign_start)
        page_source = inspect.getsource(bot.work_order_admin_assign_page)
        search_source = inspect.getsource(bot.work_order_admin_assign_search)
        self.assertIn('"candidate_ids": [', source)
        self.assertIn("for item in technicians", source)
        self.assertIn('"picker_candidate_ids"', source)
        self.assertIn('pending.get("picker_candidate_ids")', page_source)
        self.assertIn('pending.get("candidate_ids")', search_source)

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
