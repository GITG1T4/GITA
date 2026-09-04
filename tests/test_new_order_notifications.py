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
                "description": "Pull Drop Core",
            },
        )

        self.assertIn("ORDER BARU · STARTWORK", message)
        self.assertIn("WO-STARTWORK", message)
        self.assertIn("AO-1", message)
        self.assertIn("IDENTITAS ORDER", message)
        self.assertIn("LOKASI PEKERJAAN", message)
        self.assertIn("DATA PELANGGAN", message)
        self.assertIn("DETAIL PEKERJAAN", message)
        self.assertIn("Description   : Pull Drop Core", message)
        self.assertEqual(message.count("<pre>"), 4)
        self.assertIn("WONUM         : WO-STARTWORK", message)

    def test_personal_destinations_add_decky_only_for_selected_sto(self):
        with unittest.mock.patch.object(bot, "OWNER_CHAT_ID", "OWNER"), unittest.mock.patch.object(
            bot, "WORK_ORDER_NEW_ADMIN_CHAT_IDS", ("FACHRY", "ALRASYID")
        ), unittest.mock.patch.object(bot, "WORK_ORDER_NEW_ADMIN_LABELS", ("Owner", "Fachry", "Alrasyid")), unittest.mock.patch.object(
            bot, "WORK_ORDER_DECKY_CHAT_ID", "178398311"
        ):
            self.assertEqual(
                bot.build_work_order_personal_destinations(
                    {"service_area": "SA MUARA TEWEH", "sto2": "MTW"}
                ),
                (("OWNER", "Owner"),),
            )
            self.assertEqual(
                bot.build_work_order_personal_destinations(
                    {"service_area": "SA PALANGKARAYA", "sto2": "PLK"}
                ),
                (("OWNER", "Owner"), ("FACHRY", "Fachry"), ("ALRASYID", "Alrasyid"), ("178398311", "Decky")),
            )
            for sto in ("PYM", "KKN", "KSO", "KRI", "KKP", "PPS"):
                with self.subTest(sto=sto):
                    self.assertIn(
                        ("178398311", "Decky"),
                        bot.build_work_order_personal_destinations({"sto2": sto}),
                    )
            self.assertNotIn(
                ("178398311", "Decky"),
                bot.build_work_order_personal_destinations({"sto2": "MTW"}),
            )

    def test_decky_destination_is_not_duplicated_when_already_admin(self):
        with unittest.mock.patch.object(bot, "OWNER_CHAT_ID", "OWNER"), unittest.mock.patch.object(
            bot, "WORK_ORDER_NEW_ADMIN_CHAT_IDS", ("178398311",)
        ), unittest.mock.patch.object(bot, "WORK_ORDER_NEW_ADMIN_LABELS", ("Owner", "Decky")), unittest.mock.patch.object(
            bot, "WORK_ORDER_DECKY_CHAT_ID", "178398311"
        ):
            destinations = bot.build_work_order_personal_destinations({"sto2": "PLK"})
            self.assertEqual(sum(chat_id == "178398311" for chat_id, _label in destinations), 1)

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

    def test_ao_indihome_create_classification(self):
        notification = {"canonical_order_id": "AOi426082600000001"}
        self.assertTrue(
            bot.is_ao_indihome_create_order(
                notification, {"product": "INDIHOME", "crm_type": "CREATE"}
            )
        )
        self.assertFalse(
            bot.is_ao_indihome_create_order(
                notification, {"product": "ORBIT", "crm_type": "CREATE"}
            )
        )
        self.assertFalse(
            bot.is_ao_indihome_create_order(
                notification, {"product": "INDIHOME", "crm_type": "MODIFY"}
            )
        )

    def test_ao_indihome_create_completeness_rejects_failed_or_placeholder_data(self):
        result = bot.evaluate_ao_indihome_create_completeness(
            {
                "odp": "-",
                "latitude": "0",
                "longitude": "0",
                "package_name": "FAILED Order Detail Not Found",
                "customer_name": "PELANGGAN",
                "contact_phone": "628123456789",
                "customer_address": "Jalan pelanggan nomor 1",
            }
        )
        self.assertFalse(result["complete"])
        self.assertEqual(result["missing_fields"], ["ODP", "Koordinat", "Paket"])

    def test_ao_indihome_create_completeness_accepts_valid_required_fields(self):
        result = bot.evaluate_ao_indihome_create_completeness(
            {
                "odp": "ODP-PLK-ABC/001",
                "latitude": "-2.210000000",
                "longitude": "113.920000000",
                "package_name": "EZnet 20 Mbps",
                "customer_name": "PELANGGAN VALID",
                "contact_phone": "628123456789",
                "customer_address": "Jalan pelanggan nomor 1",
            }
        )
        self.assertTrue(result["complete"])
        self.assertEqual(result["missing_fields"], [])

    def test_incomplete_warning_has_no_assignment_button(self):
        message = bot.build_incomplete_order_message(
            {"canonical_order_id": "AO-1"},
            {
                "wonum": "WO-1",
                "kpro_status": "STARTWORK",
                "service_area": "SA PALANGKARAYA",
                "sto2": "KKN",
            },
            ["ODP", "Koordinat"],
        )
        keyboard = bot.build_incomplete_order_keyboard(7, 9)
        callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row if button.callback_data]

        self.assertIn("DATA BELUM LENGKAP", message)
        self.assertIn("SA PALANGKARAYA", message)
        self.assertIn("KKN", message)
        self.assertIn("❌ ODP", message)
        self.assertNotIn("Assign Teknisi", message)
        self.assertEqual(callbacks, ["wo:newrecheck:7"])

    def test_waiting_data_notifications_are_rechecked_without_new_ao(self):
        claim_source = inspect.getsource(postgres_store.claim_pending_new_order_notifications)
        wait_source = inspect.getsource(postgres_store.wait_for_work_order_notification_data)

        self.assertIn("notification_state = 'WAITING_DATA'", claim_source)
        self.assertIn("notification_state = 'WAITING_DATA'", wait_source)
        self.assertIn("payload_snapshot", wait_source)

    def test_group_delivery_only_happens_after_admin_assignment(self):
        discovery_source = inspect.getsource(bot.send_new_work_order_notifications)
        assignment_source = inspect.getsource(bot.work_order_admin_assign_partner_select)
        group_source = inspect.getsource(bot.send_assigned_order_to_group)

        self.assertNotIn('destinations.append(("GROUP_TOPIC"', discovery_source)
        self.assertIn("send_assigned_order_to_group", assignment_source)
        self.assertIn('notification.get("assignment_id")', group_source)
        self.assertIn('destination_type="GROUP_TOPIC"', group_source)
        self.assertIn("reply_markup=None", group_source)

    def test_settings_explains_group_is_post_assignment(self):
        text, _keyboard = bot.build_work_order_notification_settings_message(
            {"personal_enabled": True, "group_enabled": True}
        )
        self.assertIn("Grup setelah admin assign", text)

    def test_assigned_group_message_tags_technician_username(self):
        message = bot.build_new_order_admin_message(
            {
                "canonical_order_id": "AO-1",
                "assignment_id": 99,
                "main_technician_name": "BOBI PRATAMA",
                "main_technician_nik": "25020199",
                "main_technician_username": "bobipratama",
                "partner_technician_name": "DODI SETIAWAN",
                "partner_technician_nik": "26020248",
                "partner_technician_username": "Dodisetwan",
                "assigned_by_name": "ADMIN",
            },
            {"wonum": "WO-1"},
        )
        self.assertIn("Telegram : @bobipratama", message)
        self.assertIn("Partner  : @Dodisetwan", message)
        self.assertIn("Partner    : DODI SETIAWAN", message)
        self.assertIn("<pre>Teknisi    : BOBI PRATAMA", message)

    def test_assignment_and_group_revalidate_completeness(self):
        start_source = inspect.getsource(bot.work_order_admin_assign_start)
        select_source = inspect.getsource(bot.work_order_admin_assign_select)
        partner_source = inspect.getsource(bot.work_order_admin_assign_partner_select)
        group_source = inspect.getsource(bot.send_assigned_order_to_group)

        for source in (start_source, select_source, partner_source, group_source):
            self.assertIn("evaluate_work_order_dispatch_completeness", source)
            self.assertNotIn("if is_ao_indihome_create_order", source)
        self.assertIn("assignment_start", start_source)
        self.assertIn("assignment_select", select_source)
        self.assertIn("assignment_partner_select", partner_source)

    def test_kpro_snapshot_duplicate_keys_keep_last_row(self):
        rows = [
            ("WO-1", "older"),
            ("WO-2", "only"),
            ("WO-1", "newer"),
        ]
        deduplicated = postgres_store._deduplicate_kpro_normalized_rows(rows)

        self.assertEqual(deduplicated, [("WO-1", "newer"), ("WO-2", "only")])

    def test_notification_query_loads_assigned_technician_username(self):
        source = inspect.getsource(postgres_store.get_work_order_new_notification)
        self.assertIn("main_technician_username", source)
        self.assertIn("partner_technician_username", source)
        self.assertIn("technicians tech", source)

    def test_partner_picker_offers_solo_and_partner_callbacks(self):
        keyboard = bot.build_work_order_technician_picker(
            7,
            [{"id": 2, "full_name": "PARTNER DUA", "nik": "222"}],
            0,
            selection_mode="partner",
        )
        buttons = [button for row in keyboard.inline_keyboard for button in row]
        self.assertEqual(buttons[0].text, "👤 Solo · tanpa partner")
        self.assertEqual(buttons[0].callback_data, "wo:newpartner:7:0")
        self.assertTrue(any(button.callback_data == "wo:newpartner:7:2" for button in buttons))

    def test_bot_assignment_supports_partner_and_notifies_both(self):
        store_source = inspect.getsource(postgres_store.assign_work_order_notification)
        select_source = inspect.getsource(bot.work_order_admin_assign_partner_select)

        self.assertIn("partner_technician_id", store_source)
        self.assertIn("partner_technician_name", store_source)
        self.assertIn("partner_technician_chat_id", store_source)
        self.assertIn('assignment.get("partner_technician_chat_id")', select_source)


if __name__ == "__main__":
    unittest.main()
