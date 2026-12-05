import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import web_app


class TacticalReadonlyProfileTests(unittest.TestCase):
    def test_template_uses_readonly_not_disabled_so_values_remain_copyable(self):
        template = Path("templates/teknisi_edit.html").read_text(encoding="utf-8")
        self.assertIn("readonly aria-readonly=\"true\"", template)
        self.assertNotIn(" disabled aria-readonly", template)
        self.assertIn("TACTICAL · READ ONLY", template)

    def test_latest_tactical_values_define_readonly_fields(self):
        values, readonly = web_app.build_tactical_readonly_profile(
            {
                "nik": "25940147",
                "full_name": "ABDA SABIKUL HASAN MAULANA",
                "craft": "TEKNISI_B2C",
                "service_area": "PALANGKARAYA",
                "unit": "B2C",
                "mitra": "TELKOM AKSES",
                "raw": {"SEKTOR": "SEKTOR 2"},
            }
        )
        self.assertEqual(values["job_tactical"], "TEKNISI_B2C")
        self.assertEqual(values["sektor"], "SEKTOR 2")
        self.assertTrue({"full_name", "nik", "job_tactical", "service_area", "sektor", "mitra", "unit", "craft"} <= readonly)
        self.assertNotIn("job_id_real", readonly)
        self.assertNotIn("sto", readonly)
        self.assertNotIn("telegram_username", readonly)

    def test_forged_post_cannot_overwrite_tactical_owned_fields(self):
        technician = {
            "id": 7,
            "nik": "25940147",
            "full_name": "DB NAME",
            "job_tactical": "DB CRAFT",
            "service_area": "DB SA",
            "sektor": "DB SEKTOR",
            "mitra": "DB MITRA",
            "unit": "DB UNIT",
            "craft": "DB CRAFT",
        }
        tactical = {
            "nik": "25940147",
            "full_name": "TACTICAL NAME",
            "craft": "TEKNISI_B2C",
            "service_area": "PALANGKARAYA",
            "unit": "B2C",
            "mitra": "TELKOM AKSES",
            "raw": {"SEKTOR": "TACTICAL SEKTOR"},
        }
        with (
            patch("web_app.web_db_read_enabled", return_value=True),
            patch("web_app.postgres_store.get_technician_by_id", return_value=technician),
            patch("web_app.postgres_store.fetch_latest_tactical_status", return_value=(None, [])),
            patch("web_app.postgres_store.fetch_latest_tactical_master_rows", return_value=(date(2026, 8, 24), [tactical])),
            patch("web_app.postgres_store.update_technician_profile", return_value=technician) as update_mock,
        ):
            client = web_app.app.test_client()
            with client.session_transaction() as session:
                session["web_authenticated"] = True
                session["csrf_token"] = "test-token"
            response = client.post(
                "/teknisi/id/7/edit",
                data={
                    "csrf_token": "test-token",
                    "full_name": "FORGED NAME",
                    "nik": "999",
                    "job_tactical": "FORGED CRAFT",
                    "service_area": "FORGED SA",
                    "sektor": "FORGED SEKTOR",
                    "mitra": "FORGED MITRA",
                    "unit": "FORGED UNIT",
                    "craft": "FORGED CRAFT",
                    "job_id_real": "TEKNISI_PROVISIONING",
                    "sto": "KKN",
                    "telegram_username": "editable_user",
                    "active": "on",
                },
            )
        self.assertEqual(response.status_code, 302)
        payload = update_mock.call_args.args[1]
        for key in ("full_name", "nik", "job_tactical", "service_area", "sektor", "mitra", "unit", "craft"):
            self.assertNotIn(key, payload)
        self.assertEqual(payload["job_id_real"], "TEKNISI_PROVISIONING")
        self.assertEqual(payload["sto"], "KKN")
        self.assertEqual(payload["telegram_username"], "editable_user")


if __name__ == "__main__":
    unittest.main()
