import unittest
from pathlib import Path
from unittest.mock import patch

import bot
import web_app


class BriefingAttendanceTests(unittest.TestCase):
    def test_hierarchy_popup_links_name_to_exact_technician_edit_record(self):
        template = Path("templates/dashboard.html").read_text(encoding="utf-8")
        self.assertIn("briefing_overview.personnel_hierarchy.matrix_rows", template)
        self.assertIn("Wahana Solusi Mandiri", template)
        self.assertIn("item.technician_id", template)
        self.assertIn("/teknisi/id/${encodeURIComponent(item.technician_id)}/edit", template)
        self.assertIn('class="personnel-edit-link"', template)
        self.assertIn('collapsePersonnelHierarchy")?.addEventListener("click", () => { expanded.clear(); refresh(); }', template)

    def test_branch_service_area_aliases_are_normalized(self):
        self.assertEqual(web_app.normalize_branch_service_area("PALANGKARAYA"), "SA PALANGKARAYA")
        self.assertEqual(web_app.normalize_branch_service_area("SA MUARATEWEH"), "SA MUARA TEWEH")
        self.assertEqual(web_app.normalize_branch_service_area("muara teweh"), "SA MUARA TEWEH")

    def test_partner_hierarchy_keeps_unique_nik_and_splits_sto_assignments(self):
        technicians = [
            {
                "id": 1,
                "nik": "26040025",
                "full_name": "GAGAS SATRIO WIBOWO",
                "active": True,
                "service_area": "PALANGKARAYA",
                "sto": "PLK, PYM",
                "job_id_real": "TEKNISI_PROVISIONING",
                "mitra": "WAHANA SOLUSI MANDIRI",
            }
        ]
        tactical = [
            {
                "nik": "26040025",
                "mitra": "WAHANA SOLUSI MANDIRI",
                "raw": {"JENIS TEKNISI": "TEKNISI_FREELANCE"},
            }
        ]
        hierarchy = web_app.build_partner_personnel_hierarchy(technicians, tactical)
        rows = hierarchy["rows"]
        self.assertEqual(hierarchy["unique_total"], 1)
        self.assertEqual(hierarchy["placement_total"], 2)
        self.assertEqual(
            {row["label"] for row in rows if row["kind"] == "sto" and row["has_data"]},
            {"PLK", "PYM"},
        )
        type_rows = [row for row in rows if row["kind"] == "technician_type"]
        self.assertEqual({row["label"] for row in type_rows}, {"TEKNISI_FREELANCE"})
        self.assertTrue(all(row["total"] == 1 for row in type_rows))
        matrix_rows = hierarchy["matrix_rows"]
        branch_row = next(row for row in matrix_rows if row["kind"] == "branch")
        service_area_rows = [row for row in matrix_rows if row["kind"] == "service_area"]
        self.assertTrue(all(row["parent_id"] == "" for row in service_area_rows))
        sto_rows = [row for row in matrix_rows if row["kind"] == "sto"]
        self.assertTrue(all(row["parent_id"] == "" for row in sto_rows))
        branch_cells = {cell["key"]: cell["total"] for cell in branch_row["cells"]}
        self.assertEqual(branch_cells, {"telkom_ta": 0, "wahana_freelance": 1, "wahana_mitra": 0, "other": 0})
        self.assertEqual(
            [row["label"] for row in matrix_rows if row["kind"] == "sto" and row["has_data"]],
            ["PLK", "PYM"],
        )

    def test_tactical_mitra_overrides_stale_db_with_empty_tactical_fallback(self):
        technicians = [
            {"id": i, "nik": str(i), "full_name": str(i), "service_area": "PALANGKARAYA", "sto": "PLK", "job_id_real": "TEKNISI_PROVISIONING", "mitra": mitra}
            for i, mitra in [(1, "TELKOM AKSES"), (2, "TELKOM AKSES"), (3, "")]
        ]
        tactical = [
            {"nik": "1", "mitra": "WAHANA SOLUSI MANDIRI", "raw": {"JENIS TEKNISI": "TEKNISI_FREELANCE"}},
            {"nik": "2", "mitra": "  ", "raw": {"JENIS TEKNISI": "TEKNISI_TA"}},
        ]
        result = web_app.build_partner_personnel_hierarchy(technicians, tactical)
        branch = next(row for row in result["matrix_rows"] if row["kind"] == "branch")
        self.assertEqual({cell["key"]: cell["total"] for cell in branch["cells"]}, {"telkom_ta": 1, "wahana_freelance": 1, "wahana_mitra": 0, "other": 1})
        members = {member["nik"]: member for row in result["rows"] if row["kind"] == "branch" for member in row["technicians"]}
        self.assertEqual(members["1"]["mitra_source"], "TACC")
        self.assertTrue(members["1"]["mitra_conflict"])
        self.assertEqual(members["2"]["mitra_source"], "DB")
        self.assertEqual(members["3"]["mitra"], "BELUM TERMAPPING")

    def test_personnel_matrix_never_hides_unexpected_mitra_or_type(self):
        technicians = [
            {"id": 1, "nik": "1", "full_name": "TA", "service_area": "PALANGKARAYA", "sto": "PLK", "job_id_real": "TEKNISI_B2C", "mitra": "TELKOM AKSES"},
            {"id": 2, "nik": "2", "full_name": "TELKOM ANOMALI", "service_area": "PALANGKARAYA", "sto": "PLK", "job_id_real": "TEKNISI_B2C", "mitra": "TELKOM AKSES"},
            {"id": 3, "nik": "3", "full_name": "FREELANCE", "service_area": "PALANGKARAYA", "sto": "PLK", "job_id_real": "TEKNISI_PROVISIONING", "mitra": "WAHANA SOLUSI MANDIRI"},
            {"id": 4, "nik": "4", "full_name": "MITRA", "service_area": "PALANGKARAYA", "sto": "PLK", "job_id_real": "TEKNISI_PROVISIONING", "mitra": "WAHANA SOLUSI MANDIRI"},
            {"id": 5, "nik": "5", "full_name": "ICC", "service_area": "PALANGKARAYA", "sto": "PLK", "job_id_real": "TEKNISI_PROV_MYREPUBLIC", "mitra": "ICC"},
        ]
        tactical = [
            {"nik": "1", "raw": {"JENIS TEKNISI": "TEKNISI_TA"}},
            {"nik": "2", "raw": {"JENIS TEKNISI": "TEKNISI_MITRA"}},
            {"nik": "3", "raw": {"JENIS TEKNISI": "TEKNISI_FREELANCE"}},
            {"nik": "4", "raw": {"JENIS TEKNISI": "TEKNISI_MITRA"}},
            {"nik": "5", "raw": {"JENIS TEKNISI": "BELUM TERMAPPING"}},
        ]
        hierarchy = web_app.build_partner_personnel_hierarchy(technicians, tactical)
        branch_row = next(row for row in hierarchy["matrix_rows"] if row["kind"] == "branch")
        cells = {cell["key"]: cell["total"] for cell in branch_row["cells"]}
        self.assertEqual(cells, {"telkom_ta": 1, "wahana_freelance": 1, "wahana_mitra": 1, "other": 2})
        self.assertEqual(sum(cells.values()), branch_row["total"])

    @patch("attendance_control.activity_rows", return_value=[])
    @patch("web_app.postgres_store.fetch_jadwal_kehadiran_for_month", return_value=[
        {"id": 1, "nik": "1001", "schedule_date": "2026-08-20", "status": "M"},
        {"id": 2, "nik": "1002", "schedule_date": "2026-08-20", "status": "M"},
    ])
    @patch("web_app.postgres_store.fetch_latest_tactical_master_rows", return_value=(None, []))
    @patch("web_app.postgres_store.fetch_briefing_attendance_for_date")
    @patch("web_app.bot.fetch_valid_db_tacc_technicians")
    @patch("web_app.build_web_absen_stats")
    def test_real_job_overview_uses_master_sto_and_separates_briefing(
        self, stats_mock, technicians_mock, briefing_mock, _tactical_master_mock, _schedule_mock, _activity_mock
    ):
        technicians_mock.return_value = [
            {"id": 1, "nik": "1001", "full_name": "TEKNISI A", "service_area": "SA PALANGKARAYA", "sto": "PLK", "job_id_real": "TEKNISI_PROVISIONING"},
            {"id": 2, "nik": "1002", "full_name": "TEKNISI B", "service_area": "SA PALANGKARAYA", "sto": "PYM", "job_id_real": "TEKNISI_B2C"},
        ]
        stats_mock.return_value = {
            "status_terisi_set": {"TEKNISI A"},
            "masuk_set": {"TEKNISI A"},
            "status_by_name": {"TEKNISI A": "MASUK", "TEKNISI B": "BELUM ADA STATUS"},
        }
        briefing_mock.return_value = [
            {"technician_id": 1, "validation_status": "VALID"},
            {"technician_id": 2, "validation_status": "REJECTED", "validation_reason": "tanggal bukan hari H"},
        ]
        result = web_app.build_briefing_real_job_overview(web_app.datetime(2026, 8, 20))
        by_sto = {row["sto"]: row for row in result["groups"]}
        self.assertEqual(by_sto["PLK"]["submitted"], 1)
        self.assertEqual(by_sto["PLK"]["masuk"], 1)
        self.assertEqual(by_sto["PLK"]["briefing_valid"], 1)
        self.assertEqual(by_sto["PYM"]["missing"], 1)
        self.assertEqual(by_sto["PYM"]["evidence_rejected"], 1)
        areas = {row["service_area"]: row for row in result["areas"]}
        self.assertTrue(areas["SA PALANGKARAYA"]["has_data"])
        self.assertEqual(areas["SA PALANGKARAYA"]["scheduled"], 2)
        self.assertFalse(areas["SA MUARA TEWEH"]["has_data"])
        self.assertIsNone(areas["SA MUARA TEWEH"]["scheduled"])

    @patch("bot.postgres_store.fetch_tactical_status_for_date", return_value=[])
    @patch(
        "bot.build_absen_stats",
        return_value={
            "status_by_name": {
                "TEKNISI A": "MASUK",
                "TEKNISI B": "BELUM ADA STATUS",
            },
            "status_counts": {
                "MASUK": 1,
                "LIBUR": 0,
                "CUTI": 0,
                "IZIN": 0,
                "SAKIT": 0,
                "STATUS LAINNYA": 0,
                "BELUM ADA STATUS": 1,
            },
        },
    )
    @patch("bot.postgres_store.fetch_briefing_attendance_for_date", return_value=[])
    @patch("bot.fetch_valid_db_tacc_technicians")
    def test_group_recap_uses_masuk_denominator_and_lists_action_names(
        self,
        technicians_mock,
        _briefing_mock,
        _stats_mock,
        _tactical_mock,
    ):
        technicians_mock.return_value = [
            {"id": 1, "nik": "100", "full_name": "TEKNISI A", "service_area": "PALANGKARAYA", "job_id_real": "TEKNISI_PROVISIONING", "telegram_username": "teknisi_a"},
            {"id": 2, "full_name": "TEKNISI B", "service_area": "PALANGKARAYA", "job_id_real": "TEKNISI_B2C"},
        ]
        report = bot.build_briefing_group_report(web_app.datetime(2026, 8, 20))
        message = report["summary"]
        detail = "\n".join(report["details"])
        self.assertIn("SA PALANGKARAYA", message)
        self.assertIn("Total teknisi aktif DB: 2", message)
        self.assertIn("Lensa MASUK (Tactical): 1", message)
        self.assertIn("Belum terbaca di Tactical: 1", message)
        self.assertIn("Wajib briefing: 1", message)
        self.assertIn("PROVISIONING", message)
        self.assertNotIn("B2C", message)
        self.assertIn("TEKNISI_PROVISIONING — 1", detail)
        self.assertIn("TEKNISI A @teknisi_a", detail)
        self.assertNotIn("TEKNISI B", detail)


if __name__ == "__main__":
    unittest.main()
