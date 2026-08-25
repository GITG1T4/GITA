import unittest

import postgres_store


class TechnicianIdentityMergePreviewTests(unittest.TestCase):
    def test_fill_empty_preserves_active_and_reports_conflicts(self):
        active = {
            "id": 2,
            "nik": "16031379",
            "telegram_username": "",
            "telegram_user_id": None,
            "telegram_chat_id": "",
            "chat_id": None,
            "job_id_real": "TEKNISI_PROVISIONING",
            "mitra": "WAHANA SOLUSI MANDIRI",
            "sto": "PLK, PYM",
            "raw": {"NIK": "16031379", "TONE CHECKER": "ADA"},
        }
        legacy = {
            "id": 1,
            "nik": "25030221",
            "telegram_username": "dakbarr",
            "telegram_user_id": "7175763298",
            "telegram_chat_id": "7175763298",
            "chat_id": "7175763298",
            "job_id_real": "ASSURANCE [SEKTOR]",
            "mitra": "TA",
            "sto": "PLK, PYM",
            "raw": {
                "NIK": "25030221",
                "TONE CHECKER": "RUSAK",
                "OPM": "TA.OPM AMG.2026.30",
                "CRAFT TACC": "",
                "last_attendance": {"status": "LIBUR"},
                "_source_row_number": 20,
            },
        }
        active_assets = [
            {"asset_key": "tone_checker", "asset_name": "TONE CHECKER", "asset_value": "ADA"},
        ]
        legacy_assets = [
            {"asset_key": "tone_checker", "asset_name": "TONE CHECKER", "asset_value": "RUSAK"},
            {"asset_key": "opm", "asset_name": "OPM", "asset_value": "TA.OPM AMG.2026.30"},
        ]

        preview = postgres_store.build_technician_identity_merge_preview(
            active, legacy, active_assets, legacy_assets
        )
        fields = {item["field"]: item for item in preview["fields"]}
        assets = {item["asset_key"]: item for item in preview["assets"]}
        data_fields = {item["field"]: item for item in preview["data_fields"]}

        self.assertEqual(fields["telegram_username"]["action"], "COPY")
        self.assertEqual(fields["telegram_chat_id"]["action"], "COPY")
        self.assertEqual(fields["job_id_real"]["action"], "KEEP_ACTIVE_CONFLICT")
        self.assertEqual(fields["mitra"]["action"], "KEEP_ACTIVE_CONFLICT")
        self.assertEqual(fields["sto"]["action"], "KEEP_ACTIVE")
        self.assertEqual(assets["opm"]["action"], "COPY")
        self.assertEqual(assets["tone_checker"]["action"], "KEEP_ACTIVE_CONFLICT")
        self.assertNotIn("NIK", data_fields)
        self.assertNotIn("CRAFT TACC", data_fields)
        self.assertNotIn("last_attendance", data_fields)
        self.assertNotIn("_source_row_number", data_fields)
        self.assertEqual(data_fields["OPM"]["action"], "COPY")
        self.assertEqual(data_fields["TONE CHECKER"]["action"], "KEEP_ACTIVE_CONFLICT")


if __name__ == "__main__":
    unittest.main()
