import io
import os
import asyncio
import inspect
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from openpyxl import load_workbook

from flask import Flask

from bot import (
    build_ffg_completion_caption,
    build_ffg_completion_workbook,
    process_ffg_cycle_report_jobs,
    render_ffg_completion_image,
)
from ffg_worker_api import init_ffg_worker_api
import postgres_store


def sample_report():
    branch = {
        "service_area": "BRANCH PALANGKARAYA", "total": 2786,
        "online_spec": 2073, "underspec": 185, "los": 0, "offline": 0,
        "dying_gasp": 0, "invalid": 375, "error": 103, "belum_diukur": 0,
    }
    report = {
        "cycle_id": "2026-08-29-test", "as_of": "2026-08-29",
        "scope": {"categories": ["AO"], "service_area": "", "sto": ""},
        "batch_count": 3, "total": 2786, "completed": 2786,
        "remaining": 0, "progress": 100.0, "duration_seconds": 732,
        "completed_at": datetime(2026, 8, 29, 10, 25, tzinfo=timezone.utc),
        "summary": branch,
        "per_sa": [
            {**branch, "service_area": "SA MUARA TEWEH", "total": 1347, "online_spec": 940,
             "underspec": 86, "invalid": 255, "error": 48},
            {**branch, "service_area": "SA PALANGKARAYA", "total": 1439, "online_spec": 1133,
             "underspec": 99, "invalid": 120, "error": 55},
        ],
    }
    report["rows"] = [{
        "service_number": "162401234567", "canonical_order_id": "AOi426082900001",
        "work_order_no": "WO062700001", "source": "BIMA+KPRO", "order_prefix": "AO",
        "product": "INDIHOME", "crm_order_type": "CREATE", "service_area": "SA PALANGKARAYA",
        "sto": "PLK", "area": "PALANGKARAYA", "measurement_status": "ONLINE_SPEC",
        "onu_link_status": "ONLINE", "olt_rx_power": -26.0, "onu_rx_power": -23.78,
        "measurement_odp": "ODP-PLK-001", "ont_serial_number": "ZTE123",
        "fiber_length": "2.1 km", "measured_at": datetime(2026, 8, 29, 10, 25, tzinfo=timezone.utc),
        "integration_job_id": 1666, "measurement_error": "", "technician_nik": "25010001",
        "technician_name": "TEKNISI SATU", "customer": "PELANGGAN SATU",
    }]
    return report


class DeliveryStore:
    def ffg_daily_report_delivery_allowed(self, job_id):
        return True

    def checkpoint_ffg_report_delivery(self, job_id, worker_id, delivery):
        pass


class FfgCompletionReportTests(unittest.TestCase):
    def test_resume_auth_resets_exhausted_attempts(self):
        source = inspect.getsource(postgres_store.resume_ffg_measurement_jobs)
        self.assertIn("attempts=0", source)

    def test_caption_and_capture_show_exact_completed_cycle(self):
        report = sample_report()
        caption = build_ffg_completion_caption(report)
        self.assertIn("PENGUKURAN FFG SELESAI", caption)
        self.assertIn("2,786", caption)
        self.assertIn("<pre>", caption)
        self.assertIn("AO · SEMUA SA · SEMUA STO", caption)
        self.assertIn("Tidak ditemukan nomor internet berstatus LOS", caption)
        self.assertIn("tindak lanjut preventif", caption)
        self.assertIn("verifikasi atau pengukuran ulang", caption)
        self.assertIn("CC: @AlrasyidS @De_ky @rezaliansyah", caption)
        self.assertNotIn("Capture dan Excel memakai hasil siklus", caption)
        image = render_ffg_completion_image(report)
        output = io.BytesIO()
        image.save(output, format="PNG")
        self.assertGreater(len(output.getvalue()), 10_000)
        self.assertEqual(image.width, 1600)

    def test_caption_prioritizes_los_when_detected(self):
        report = sample_report()
        report["summary"]["los"] = 3
        caption = build_ffg_completion_caption(report)
        self.assertIn("Ditemukan <b>3</b> nomor internet berstatus LOS", caption)
        self.assertIn("prioritaskan tindak lanjut preventif", caption)

    def test_completion_workbook_has_dashboard_detail_and_signal_rule(self):
        workbook = build_ffg_completion_workbook(sample_report())
        output = io.BytesIO()
        workbook.save(output)
        output.seek(0)
        exported = load_workbook(output, data_only=False)
        self.assertEqual(exported.sheetnames, ["Dashboard", "Detail Pengukuran"])
        dashboard = exported["Dashboard"]
        self.assertIn("Karantina FFG 60 Hari", dashboard["A1"].value)
        self.assertNotIn("Patokan signal", dashboard["A5"].value)
        self.assertEqual(dashboard["B14"].data_type, "f")
        self.assertEqual(dashboard["G13"].value, "% Komposisi")
        self.assertEqual({chart.title.tx.rich.p[0].r[0].t for chart in dashboard._charts}, {"Profil Karantina FFG 60 Hari", "Komposisi order per SA"})
        detail = exported["Detail Pengukuran"]
        headers = [cell.value for cell in detail[1]]
        self.assertEqual(detail.cell(2, headers.index("OLT RX (dBm)") + 1).value, -26.0)
        self.assertEqual(detail.cell(2, headers.index("ONU RX (dBm)") + 1).value, -23.78)
        self.assertEqual(detail.cell(2, headers.index("Status Signal") + 1).value, "NORMAL")
        self.assertEqual(detail.cell(2, headers.index("Sisa (hari)") + 1).data_type, "f")
        self.assertEqual(len(detail.tables), 0)
        self.assertEqual(detail.auto_filter.ref, f"A1:AC{detail.max_row}")

    def test_report_job_sends_capture_and_excel_to_owner(self):
        class Store(DeliveryStore):
            def __init__(self):
                self.completed = []

            def is_write_enabled(self):
                return True

            def claim_integration_job(self, worker_id, job_types):
                return {"id": 91, "payload": {"cycle_id": "2026-08-29-test"}}

            def fetch_ffg_cycle_report(self, cycle_id):
                return sample_report()

            def complete_integration_job(self, job_id, worker_id, result):
                self.completed.append(result)

            def fail_integration_job(self, *args, **kwargs):
                raise AssertionError("report job should not fail")

        store = Store()
        telegram = SimpleNamespace(
            send_photo=AsyncMock(return_value=SimpleNamespace(message_id=77)),
            send_document=AsyncMock(),
        )
        context = SimpleNamespace(bot=telegram)
        with (
            patch("bot.postgres_store", store),
            patch("bot.get_primary_owner_chat_id", return_value="123"),
            patch("bot.FFG_LOS_ALERT_GROUP_CHAT_ID", ""),
        ):
            asyncio.run(process_ffg_cycle_report_jobs(context))
        telegram.send_photo.assert_awaited_once()
        telegram.send_document.assert_awaited_once()
        document_call = telegram.send_document.await_args.kwargs
        self.assertEqual(document_call["reply_to_message_id"], 77)
        self.assertTrue(document_call["filename"].endswith(".xlsx"))
        self.assertTrue(store.completed[0]["excel_filename"].endswith(".xlsx"))

    def test_report_without_los_also_sends_capture_and_excel_to_group_topic(self):
        class Store(DeliveryStore):
            def is_write_enabled(self):
                return True

            def claim_integration_job(self, worker_id, job_types):
                return {"id": 92, "payload": {"cycle_id": "cycle-los"}}

            def fetch_ffg_cycle_report(self, cycle_id):
                return sample_report()

            def complete_integration_job(self, *args):
                return True

            def fail_integration_job(self, *args, **kwargs):
                raise AssertionError("report job should not fail")

        telegram = SimpleNamespace(
            send_photo=AsyncMock(return_value=SimpleNamespace(message_id=77)),
            send_document=AsyncMock(),
        )
        context = SimpleNamespace(bot=telegram)
        with (
            patch("bot.postgres_store", Store()),
            patch("bot.get_primary_owner_chat_id", return_value="123"),
            patch("bot.FFG_LOS_ALERT_GROUP_CHAT_ID", "-1003652585127"),
            patch("bot.FFG_LOS_ALERT_GROUP_THREAD_ID", 0),
        ):
            asyncio.run(process_ffg_cycle_report_jobs(context))
        self.assertEqual(telegram.send_photo.await_count, 2)
        self.assertEqual(telegram.send_document.await_count, 2)
        group_photo = telegram.send_photo.await_args_list[1].kwargs
        self.assertEqual(group_photo["chat_id"], "-1003652585127")
        self.assertIsNone(group_photo["message_thread_id"])

    def test_group_only_resend_does_not_duplicate_owner_report(self):
        class Store(DeliveryStore):
            def is_write_enabled(self):
                return True

            def claim_integration_job(self, worker_id, job_types):
                return {"id": 93, "payload": {"cycle_id": "cycle-resend", "group_only": True}}

            def fetch_ffg_cycle_report(self, cycle_id):
                return sample_report()

            def complete_integration_job(self, *args):
                return True

            def fail_integration_job(self, *args, **kwargs):
                raise AssertionError("report job should not fail")

        telegram = SimpleNamespace(
            send_photo=AsyncMock(return_value=SimpleNamespace(message_id=88)),
            send_document=AsyncMock(),
        )
        with (
            patch("bot.postgres_store", Store()),
            patch("bot.get_primary_owner_chat_id", return_value="123"),
            patch("bot.FFG_LOS_ALERT_GROUP_CHAT_ID", "-1003652585127"),
            patch("bot.FFG_LOS_ALERT_GROUP_THREAD_ID", 0),
        ):
            asyncio.run(process_ffg_cycle_report_jobs(SimpleNamespace(bot=telegram)))
        telegram.send_photo.assert_awaited_once()
        self.assertEqual(telegram.send_photo.await_args.kwargs["chat_id"], "-1003652585127")

    def test_worker_complete_queues_report_only_after_successful_update(self):
        class Store:
            def __init__(self):
                self.report_calls = []

            def complete_integration_job(self, job_id, worker_id, result):
                return True

            def enqueue_ffg_cycle_report_if_complete(self, job_id):
                self.report_calls.append(job_id)
                return {"id": 99, "status": "PENDING"}

        store = Store()
        app = Flask(__name__)
        with patch.dict(os.environ, {"FFG_WORKER_API_TOKEN": "test-token"}, clear=False):
            init_ffg_worker_api(app, store)
            response = app.test_client().post(
                "/api/internal/ffg-worker/complete",
                headers={"Authorization": "Bearer test-token"},
                json={"job_id": 42, "worker_id": "worker-1", "result": {}},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(store.report_calls, [42])
        self.assertEqual(response.get_json()["report_job"]["id"], 99)

    def test_worker_can_poll_server_auth_recovery_status(self):
        class Store:
            def ffg_auth_recovery_status(self):
                return {"required": True, "paused_jobs": 1, "last_error": "expired"}

        app = Flask(__name__)
        with patch.dict(os.environ, {"FFG_WORKER_API_TOKEN": "test-token"}, clear=False):
            init_ffg_worker_api(app, Store())
            response = app.test_client().post(
                "/api/internal/ffg-worker/auth-recovery-status",
                headers={"Authorization": "Bearer test-token"},
                json={},
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["required"])
        self.assertEqual(response.get_json()["paused_jobs"], 1)


if __name__ == "__main__":
    unittest.main()
