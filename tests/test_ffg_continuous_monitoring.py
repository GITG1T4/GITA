import inspect
import unittest
from unittest.mock import MagicMock, patch
from datetime import datetime, timezone

import bot
import postgres_store


class FfgContinuousMonitoringTests(unittest.TestCase):
    def test_los_alert_is_monotype_and_complete(self):
        detail = {
            "service_number": "162401234567",
            "canonical_order_id": "AOi426083000001",
            "service_area": "SA PALANGKARAYA",
            "sto": "PLK",
            "area": "PALANGKARAYA",
            "ps_at": datetime(2026, 8, 1, tzinfo=timezone.utc),
            "technician_nik": "25010001",
            "technician_name": "TEKNISI SATU",
            "measurement_status": "LOS",
            "onu_link_status": "LOS",
            "olt_rx_power": -26.0,
            "onu_rx_power": None,
            "odp_name": "ODP-PLK-001",
            "serial_number": "ZTE123",
            "measured_at": datetime(2026, 8, 30, 3, 15, tzinfo=timezone.utc),
        }
        caption = bot.build_ffg_los_alert_caption(detail, "CONFIRMED")
        self.assertIn("<pre>", caption)
        self.assertIn("ALERT LOS FFG", caption)
        self.assertIn("162401234567", caption)
        self.assertIn("AOi426083000001", caption)
        self.assertIn("ODP-PLK-001", caption)
        self.assertIn("TEKNISI SATU", caption)
        self.assertIn("pengukuran terbaru", caption)

    def test_recovery_caption_is_distinct(self):
        caption = bot.build_ffg_los_alert_caption(
            {"service_number": "162401234567", "measurement_status": "ONLINE_SPEC"},
            "RECOVERED",
        )
        self.assertIn("LINK FFG PULIH", caption)
        self.assertIn("Alarm LOS dinyatakan pulih", caption)

    def test_persistence_queues_confirmed_reminder_and_recovery(self):
        source = inspect.getsource(postgres_store.persist_ffg_measurement_results)
        self.assertIn('event_type = "CONFIRMED"', source)
        self.assertIn('event_type = "REMINDER"', source)
        self.assertIn('event_type = "RECOVERED"', source)
        self.assertIn('"job_type": "FFG_LOS_ALERT"', source)

    def test_continuous_cycle_always_full(self):
        source = inspect.getsource(postgres_store.schedule_ffg_continuous_cycle)
        self.assertNotIn("FFG_CONTINUOUS_RISK_STATUSES", source)
        self.assertNotIn("timedelta(minutes=", source)
        self.assertIn("only_unmeasured=False", source)
        self.assertIn("report_on_complete=True", source)
        self.assertIn("full_refresh_deferred", source)

    def test_scheduler_ignores_old_future_schedule_and_enqueues_full(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [(True,), None]
        connection = MagicMock()
        connection.__enter__.return_value.cursor.return_value.__enter__.return_value = cursor
        with patch.object(postgres_store, "is_write_enabled", return_value=True), \
             patch.object(postgres_store, "_connect", return_value=connection), \
             patch.object(postgres_store, "get_ffg_monitoring_settings", return_value={
                 "enabled": True, "next_run_at": datetime(2099, 1, 1, tzinfo=timezone.utc),
                 "categories": ["AO"], "sto": "PLK",
             }), patch.object(postgres_store, "enqueue_ffg_measurement_jobs", return_value={"cycle_id": "test"}) as enqueue:
            result = postgres_store.schedule_ffg_continuous_cycle()
        self.assertEqual(result["interval_minutes"], 0)
        self.assertFalse(enqueue.call_args.kwargs["only_unmeasured"])
        self.assertIsNone(enqueue.call_args.kwargs["measurement_statuses"])
        self.assertEqual(enqueue.call_args.kwargs["sto"], "PLK")

    def test_scheduler_does_not_overlap_active_or_paused_cycle(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [(True,), (1,)]
        connection = MagicMock()
        connection.__enter__.return_value.cursor.return_value.__enter__.return_value = cursor
        with patch.object(postgres_store, "is_write_enabled", return_value=True), \
             patch.object(postgres_store, "_connect", return_value=connection), \
             patch.object(postgres_store, "get_ffg_monitoring_settings", return_value={"enabled": True}), \
             patch.object(postgres_store, "enqueue_ffg_measurement_jobs") as enqueue:
            self.assertIsNone(postgres_store.schedule_ffg_continuous_cycle())
        enqueue.assert_not_called()

    def test_continuous_cycles_do_not_spam_completion_reports(self):
        source = inspect.getsource(postgres_store.enqueue_ffg_cycle_report_if_complete)
        self.assertIn('payload.get("report_on_complete") is False', source)

    def test_first_los_and_only_online_recovery(self):
        source = inspect.getsource(postgres_store.persist_ffg_measurement_results)
        self.assertIn("confirmation_count = 1", source)
        self.assertIn('elif status in {"ONLINE_SPEC", "ONLINE_UNDERSPEC"}', source)

    def test_alert_reads_triggering_measurement_not_next_cycle(self):
        source = inspect.getsource(postgres_store.fetch_ffg_los_alert_detail)
        self.assertIn("and (%s::bigint is null or id=%s)", source)

    def test_ffg_claim_prioritizes_newest_measurement_date(self):
        source = inspect.getsource(postgres_store.claim_integration_job)
        self.assertIn("job_type = 'FFG_MEASURE'", source)
        self.assertIn("payload->>'as_of'", source)

    def test_dashboard_recognizes_worker_busy_on_another_cycle(self):
        source = inspect.getsource(postgres_store.fetch_ffg_measurement_control)
        self.assertIn("active_worker_heartbeat", source)
        self.assertIn('"worker_busy_other_cycle"', source)


if __name__ == "__main__":
    unittest.main()
