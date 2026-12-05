import unittest
from datetime import datetime
from unittest.mock import patch

import web_app
import postgres_store


class TechnicianArchiveCleanupTests(unittest.TestCase):
    def test_dependency_guard_uses_actual_work_order_updates_table(self):
        self.assertIn("work_order_updates", postgres_store.TECHNICIAN_DEPENDENCY_QUERIES["progres_pekerjaan"])
        self.assertNotIn("work_order_progress", postgres_store.TECHNICIAN_DEPENDENCY_QUERIES["progres_pekerjaan"])

    def setUp(self):
        self.technicians = [
            {
                "id": 1,
                "nik": "1001",
                "full_name": "ACTIVE TECH",
                "active": True,
                "archived_at": None,
                "archived_by": None,
                "archive_reason": None,
            },
            {
                "id": 2,
                "nik": "",
                "full_name": "OLD TECH",
                "active": False,
                "archived_at": datetime(2026, 8, 24, 10, 0),
                "archived_by": "owner",
                "archive_reason": "NIK lama",
            },
        ]

    def _comparison_patches(self):
        return (
            patch("web_app.web_db_read_enabled", return_value=True),
            patch("web_app.postgres_store.fetch_technicians", return_value=self.technicians),
            patch("web_app.postgres_store.fetch_latest_tactical_status", return_value=(None, [])),
            patch("web_app.postgres_store.fetch_latest_tactical_master_rows", return_value=(None, [])),
            patch("web_app.postgres_store.fetch_technician_dependency_counts", return_value={"absensi": 0}),
        )

    def test_active_is_default_and_archive_has_separate_view(self):
        patches = self._comparison_patches()
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            client = web_app.app.test_client()
            with client.session_transaction() as session:
                session["web_authenticated"] = True
            active = client.get("/master-teknisi")
            archived = client.get("/master-teknisi?visibility=archived")
        self.assertEqual(active.status_code, 200)
        self.assertIn(b"ACTIVE TECH", active.data)
        self.assertNotIn(b"OLD TECH", active.data)
        self.assertIn(b"OLD TECH", archived.data)
        self.assertIn(b"NIK lama", archived.data)

    def test_archive_route_requires_reason_and_selected_master(self):
        with (
            patch("web_app.web_db_read_enabled", return_value=True),
            patch("web_app.postgres_store.archive_technician", return_value={"id": 1}) as archive_mock,
        ):
            client = web_app.app.test_client()
            with client.session_transaction() as session:
                session["web_authenticated"] = True
                session["web_username"] = "owner"
                session["csrf_token"] = "test-token"
            response = client.post(
                "/master-teknisi/archive",
                data={"technician_id": ["1"], "reason": "Duplikat tervalidasi", "csrf_token": "test-token"},
            )
        self.assertEqual(response.status_code, 302)
        archive_mock.assert_called_once_with(1, reason="Duplikat tervalidasi", changed_by="owner")

    def test_permanent_delete_is_owner_gated(self):
        with patch.object(web_app, "WEB_AUTH_ENABLED", False):
            client = web_app.app.test_client()
            with client.session_transaction() as session:
                session["csrf_token"] = "test-token"
            response = client.post("/master-teknisi/2/delete", data={"csrf_token": "test-token"})
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
