import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import web_app as web
import web_security
from gita.web.upload_context import UploadContextStore


def run_now(coroutine_factory, telegram_bot):
    import asyncio
    asyncio.run(coroutine_factory(telegram_bot))


class SavedAssignmentTests(unittest.TestCase):
    def setUp(self):
        self.store = Mock()
        self.store.get_work_order_detail.return_value = {"id": 9}
        self.store.create_work_order_assignment.return_value = {"id": 11, "work_order_id": 9}
        self.client = web.app.test_client()
        with self.client.session_transaction() as session:
            session["csrf_token"] = "valid"

    def assign(self, **patches):
        with patch.object(web, "WEB_AUTH_ENABLED", False), patch.object(web, "postgres_store", self.store), patch.object(web, "log_web_action"), patch.multiple(web, **patches):
            return self.client.post("/api/bima-kpro-report/9/assign", data={"csrf_token": "valid", "main_technician_id": "1", "notify_telegram": "1"})

    def test_telegram_failure_still_reports_saved(self):
        broken = Mock(side_effect=RuntimeError("telegram down"))
        response = self.assign(send_work_order_assignment_notification=broken, send_work_order_assignment_group_notification=Mock(return_value={"sent": True, "detail": "PLK"}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.json["ok"], response.json["telegram_failed"], response.json["group_sent"]), (True, 1, True))

    def test_database_failure_hides_internal_text(self):
        self.store.create_work_order_assignment.side_effect = RuntimeError("password=rahasia host=db")
        response = self.assign(notify_saved_assignment=Mock())
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("rahasia", response.text)

    def test_one_failed_recipient_does_not_skip_partner(self):
        self.store.get_work_order_assignment.return_value = {"id": 11, "main_technician_chat_id": "1", "partner_technician_chat_id": "2"}
        telegram_bot = SimpleNamespace(send_message=AsyncMock(side_effect=[RuntimeError("blocked"), SimpleNamespace(message_id=5)]))
        with patch.object(web, "postgres_store", self.store), patch.object(web, "run_telegram_task", lambda task: run_now(task, telegram_bot)), patch.object(web, "build_work_order_assignment_message", return_value="x"), patch("wo_live_messages.track_assignment_message"), patch("technician_location.send_prompt", new=AsyncMock()):
            result = web.send_work_order_assignment_notification(11)
        self.assertEqual((result["sent"], result["failed"]), (1, 1))
        self.store.mark_work_order_assignment_sent.assert_called_once_with(11)


class DataPauseTests(unittest.TestCase):
    def test_failure_only_pauses_its_own_source(self):
        with patch.dict(web.WEB_DATA_PAUSED_UNTIL, clear=True):
            warnings = []
            self.assertEqual(web.safe_web_data("OPS", Mock(side_effect=RuntimeError("host=db")), 0, warnings), 0)
            self.assertNotIn("host=db", warnings[0])
            self.assertEqual(web.safe_web_data("Absen", lambda: 7, 0, warnings), 7)
            skipped = Mock()
            web.safe_web_data("OPS", skipped, 0, warnings)
            skipped.assert_not_called()


class ClientAddressTests(unittest.TestCase):
    def address(self, peer, header, proxies):
        with patch.dict(os.environ, {"WEB_TRUSTED_PROXIES": proxies}), web.app.test_request_context("/", environ_base={"REMOTE_ADDR": peer}, headers={"CF-Connecting-IP": header}):
            return web_security.client_ip()

    def test_header_is_used_only_from_trusted_proxy(self):
        self.assertEqual(self.address("10.0.0.2", "203.0.113.9", "10.0.0.2"), "203.0.113.9")
        self.assertEqual(self.address("198.51.100.4", "203.0.113.9", "10.0.0.2"), "198.51.100.4")
        self.assertEqual(self.address("198.51.100.4", "203.0.113.9", ""), "198.51.100.4")
        self.assertEqual(self.address("198.51.100.4", "203.0.113.9", "0.0.0.0/0"), "198.51.100.4")
        self.assertEqual(self.address("10.0.0.2", "bukan-ip", "10.0.0.2"), "10.0.0.2")


class PublicSurfaceTests(unittest.TestCase):
    def test_health_shows_only_status_to_visitors(self):
        store = Mock()
        store.health_check.return_value = {"ok": True, "schema": "bot_sa", "technicians": 5}
        with patch.object(web, "postgres_store", store):
            self.assertEqual(web.app.test_client().get("/health").json, {"status": "ok"})
            store.health_check.side_effect = RuntimeError("host=db")
            response = web.app.test_client().get("/health")
        self.assertEqual((response.status_code, response.json), (503, {"status": "error"}))

    def test_oversized_upload_is_refused(self):
        with patch.object(web, "WEB_AUTH_ENABLED", False), patch.object(web_security, "MAX_UPLOAD_BYTES", 1000):
            client = web.app.test_client()
            with client.session_transaction() as session:
                session["csrf_token"] = "valid"
            response = client.post("/ops/capture/X/upload", data={"photo": (io.BytesIO(b"x" * 5000), "a.jpg")}, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 413)

    def test_only_real_photos_are_accepted(self):
        photo = lambda content: SimpleNamespace(stream=io.BytesIO(content))
        self.assertTrue(web.is_photo(photo(b"\xff\xd8\xff\xe0" + b"0" * 20)))
        self.assertFalse(web.is_photo(photo(b"<script>alert(1)</script>")))

    def test_month_label_is_indonesian(self):
        from datetime import date
        self.assertEqual(web.month_label(date(2026, 12, 1)), "Desember 2026")


class UploadContextTests(unittest.TestCase):
    def test_second_process_sees_the_documents_and_old_ones_expire(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
            path = Path(root) / "context.sqlite3"
            first, second = UploadContextStore(path), UploadContextStore(path)
            for number in range(4):
                first.add("web:a", f"{number}.txt", "isi")
            self.assertEqual([item["name"] for item in second.documents("web:a")], ["1.txt", "2.txt", "3.txt"])
            self.assertEqual(second.documents("web:b"), [])
            with patch("gita.web.upload_context.time.time", return_value=time.time() + 13 * 3600):
                self.assertEqual(second.documents("web:a"), [])
            first.store.connection().close()
            second.store.connection().close()


if __name__ == "__main__":
    unittest.main()
