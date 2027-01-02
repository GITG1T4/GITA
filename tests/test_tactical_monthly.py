import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import tactical_monthly
import web_app


class TacticalMonthlyParserTests(unittest.TestCase):
    def test_parser_preserves_unknown_codes_without_inventing_status(self):
        values = [
            ["REG", "WITEL", "SEKTOR", "STO", "NIK", "NAMA", "UNIT", "CRAFT", "AGUSTUS 2026", "", "", ""],
            ["", "", "", "", "", "", "", "", 1, 2, 3, 4],
            ["REG 11", "PALANGKARAYA", "SEKTOR 1", "PLK", "22020116", "ADITYA", "B2C", "TEKNISI_B2C", "M", "L", "S", "A"],
            ["REG 11", "PALANGKARAYA", "SEKTOR 1", "KKN", 25940147.0, "ABDA", "B2C", "TEKNISI_B2C", "M", "", "", ""],
        ]
        parsed = tactical_monthly.parse_tactical_monthly_presence(values, date(2026, 8, 1))

        self.assertEqual(parsed.technician_count, 2)
        self.assertEqual(parsed.status_cell_count, 5)
        self.assertEqual(parsed.known_status_count, 4)
        self.assertEqual(parsed.unknown_status_count, 1)
        self.assertEqual(parsed.unknown_codes, ("A",))
        self.assertEqual(parsed.available_dates, (date(2026, 8, 1), date(2026, 8, 2), date(2026, 8, 3)))
        unknown = next(row for row in parsed.rows if row["raw_code"] == "A")
        self.assertIsNone(unknown["normalized_status"])
        leave = next(row for row in parsed.rows if row["raw_code"] == "S")
        self.assertEqual(leave["normalized_status"], "CUTI")

    def test_parser_rejects_file_without_required_headers(self):
        with self.assertRaisesRegex(ValueError, "Header rekap bulanan"):
            tactical_monthly.parse_tactical_monthly_presence([["NAMA", "TANGGAL"]], date(2026, 8, 1))

    def test_parser_accepts_current_export_craft_asal_as_unit(self):
        values = [
            [
                "REG", "WITEL", "SEKTOR", "STO", "NIK", "NAMA",
                "CRAFT_ASAL", "CRAFT", "Presensi Teknisi 2026-08", "",
            ],
            ["", "", "", "", "", "", "", "", "01", "02"],
            [
                "REG 11", "PALANGKARAYA", "SEKTOR - KALTENG - PALANGKARAYA 1",
                "PLK, PYM", "25940147", "ABDA SABIKUL HASAN MAULANA",
                "B2C", "TEKNISI_B2C", "M", "L",
            ],
        ]

        parsed = tactical_monthly.parse_tactical_monthly_presence(values, date(2026, 8, 1))

        self.assertEqual(parsed.technician_count, 1)
        self.assertEqual(parsed.status_cell_count, 2)
        self.assertEqual(parsed.rows[0]["unit"], "B2C")
        self.assertEqual(parsed.rows[0]["craft"], "TEKNISI_B2C")


class TacticalMonthlyWebTests(unittest.TestCase):
    def test_monthly_overview_uses_db_snapshot_and_separates_unknown(self):
        monthly_rows = [
            {
                "status_date": date(2026, 8, 1),
                "nik": "22020116",
                "full_name": "ADITYA",
                "service_area_db": "PALANGKARAYA",
                "sto_db": "PLK, PYM",
                "real_job_db": "TEKNISI_B2C",
                "mitra_db": "TELKOM AKSES",
                "master_active": True,
                "raw_code": "M",
                "normalized_status": "MASUK",
            },
            {
                "status_date": date(2026, 8, 2),
                "nik": "22020116",
                "full_name": "ADITYA",
                "service_area_db": "PALANGKARAYA",
                "sto_db": "PLK, PYM",
                "real_job_db": "TEKNISI_B2C",
                "mitra_db": "TELKOM AKSES",
                "master_active": True,
                "raw_code": "A",
                "normalized_status": None,
            },
            {
                "status_date": date(2026, 8, 3),
                "nik": "22020116",
                "full_name": "ADITYA",
                "service_area_db": "PALANGKARAYA",
                "sto_db": "PLK, PYM",
                "real_job_db": "TEKNISI_B2C",
                "mitra_db": "TELKOM AKSES",
                "master_active": True,
                "raw_code": "S",
                "normalized_status": "CUTI",
            },
        ]
        with (
            patch("web_app.web_db_read_enabled", return_value=True),
            patch("web_app.postgres_store.fetch_tactical_monthly_presence", return_value=monthly_rows),
            patch("web_app.postgres_store.fetch_latest_tactical_monthly_batch", return_value={"id": 9}),
        ):
            overview = web_app.build_tactical_monthly_overview(
                datetime(2026, 8, 1, tzinfo=web_app.bot.LOCAL_TIMEZONE),
                service_area="SA PALANGKARAYA",
                sto="PYM",
                real_job="TEKNISI_B2C",
            )

        self.assertEqual(overview["technician_count"], 1)
        self.assertEqual(overview["masuk_count"], 1)
        self.assertEqual(overview["non_masuk_count"], 1)
        self.assertEqual(overview["absent_count"], 1)
        self.assertEqual(overview["real_job_rows"][0]["absent"], 1)
        self.assertEqual(overview["unknown_status_count"], 0)
        self.assertEqual(overview["available_days"], [1, 3])
        self.assertEqual(overview["rows"][0]["service_area"], "SA PALANGKARAYA")
        self.assertEqual(overview["rows"][0]["cells"][1]["state"], "unknown")
        self.assertEqual(overview["rows"][0]["cells"][2]["label"], "C")
        self.assertEqual(
            overview["rows"][0]["status_totals"],
            {"M": 1, "L": 0, "S": 0, "C": 1, "I": 0, "A": 1},
        )

    def overview_for(self, codes, now):
        rows = [
            {"status_date": date(2027, 1, day), "nik": "22020116", "full_name": "ADITYA",
             "service_area_db": "PALANGKARAYA", "sto_db": "PLK", "real_job_db": "TEKNISI_B2C",
             "raw_code": raw_code, "normalized_status": tactical_monthly.TACTICAL_MONTHLY_STATUS_MAP.get(raw_code)}
            for day, raw_code in enumerate(codes, 1)
        ]
        with (
            patch("web_app.web_db_read_enabled", return_value=True),
            patch("web_app.postgres_store.fetch_tactical_monthly_presence", return_value=rows),
            patch("web_app.postgres_store.fetch_latest_tactical_monthly_batch", return_value={"id": 9}),
            patch("web_app.datetime", wraps=datetime) as clock,
        ):
            clock.now.return_value = now
            return web_app.build_tactical_monthly_overview(datetime(2027, 1, 1, tzinfo=web_app.bot.LOCAL_TIMEZONE))

    def test_absence_is_counted_only_until_today(self):
        zone = web_app.bot.LOCAL_TIMEZONE
        codes = ["M", "A"] + ["A"] * 29
        overview = self.overview_for(codes, datetime(2027, 1, 2, 16, 35, tzinfo=zone))
        cells = overview["rows"][0]["cells"]
        self.assertEqual(overview["absent_count"], 1)
        self.assertEqual(overview["rows"][0]["status_totals"]["A"], 1)
        self.assertEqual((cells[1]["label"], cells[1]["title"]), ("A", "Belum absen"))
        self.assertEqual({(cell["label"], cell["state"]) for cell in cells[2:]}, {("·", "empty")})
        self.assertEqual(overview["unmapped_codes"], [])
        finished = self.overview_for(codes, datetime(2027, 2, 1, 0, 1, tzinfo=zone))
        self.assertEqual(finished["absent_count"], 30)

    def test_future_leave_stays_visible_and_new_codes_are_named(self):
        overview = self.overview_for(["M", "X", "L"], datetime(2027, 1, 2, 9, 0, tzinfo=web_app.bot.LOCAL_TIMEZONE))
        self.assertEqual([cell["label"] for cell in overview["rows"][0]["cells"][:3]], ["M", "X", "L"])
        self.assertEqual((overview["unmapped_codes"], overview["unknown_status_count"], overview["absent_count"]), (["X"], 1, 0))

    def test_monthly_template_explains_person_day_and_unknown_codes(self):
        template = Path("templates/kehadiran_bulanan.html").read_text(encoding="utf-8")
        self.assertIn("Jumlah person-day", template)
        self.assertIn("Tidak dihitung sebagai hadir atau tidak hadir", template)
        self.assertIn("snapshot Master DB", template)
        self.assertIn("Total belum absen sampai hari ini", template)


if __name__ == "__main__":
    unittest.main()
