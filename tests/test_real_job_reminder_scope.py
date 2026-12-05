import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import bot
import web_app


class RealJobReminderScopeTests(unittest.TestCase):
    def test_dashboard_group_overview_keeps_real_job_categories(self):
        rows = web_app.build_group_overview(
            {
                "job_real_stats": [
                    {
                        "job_id_real": "TEKNISI_B2C",
                        "total": 23,
                        "hadir": 22,
                        "belum": 1,
                        "persen_hadir": 95.7,
                    },
                    {
                        "job_id_real": "TEKNISI_BGES_SERVICES",
                        "total": 5,
                        "hadir": 5,
                        "belum": 0,
                        "persen_hadir": 100.0,
                    },
                ]
            }
        )
        self.assertEqual(
            [row["name"] for row in rows],
            ["TEKNISI_B2C", "TEKNISI_BGES_SERVICES"],
        )
        self.assertNotIn("B2B", {row["name"] for row in rows})
    def test_tactical_status_distinguishes_submission_from_physical_presence(self):
        for code in ("MASUK", "LIBUR", "CUTI", "IZIN", "SAKIT"):
            self.assertTrue(bot.postgres_store.tactical_status_is_submitted(code))
        self.assertTrue(bot.postgres_store.tactical_status_is_present("MASUK"))
        for code in ("LIBUR", "CUTI", "IZIN", "SAKIT", "", "BELUM ADA STATUS"):
            self.assertFalse(bot.postgres_store.tactical_status_is_present(code))

    def test_tactical_row_requires_same_day_row_evidence(self):
        target = bot.datetime(2026, 8, 24, tzinfo=bot.LOCAL_TIMEZONE)
        self.assertEqual(
            bot.postgres_store.tactical_row_status_category(
                {"attendance_code": "LIBUR", "status_date": target.date()}, target
            ),
            "BELUM ADA STATUS",
        )
        self.assertEqual(
            bot.postgres_store.tactical_row_status_category(
                {
                    "attendance_code": "LIBUR",
                    "status_date": target.date(),
                    "last_sync_at": target.replace(hour=7),
                },
                target,
            ),
            "LIBUR",
        )
        self.assertEqual(
            bot.postgres_store.tactical_row_status_category(
                {
                    "attendance_code": "LIBUR",
                    "status_date": target.date(),
                    "last_sync_at": target.replace(day=23, hour=7),
                },
                target,
            ),
            "BELUM ADA STATUS",
        )
        self.assertEqual(
            bot.postgres_store.tactical_row_status_category(
                {
                    "attendance_code": "MASUK",
                    "status_date": target.date(),
                    "presence_at": target.replace(hour=6),
                },
                target,
            ),
            "MASUK",
        )

    def test_real_job_labels_are_canonical_codes(self):
        expected = {
            "ASSURANCE [SEKTOR]": "TEKNISI_B2C",
            "PROVISIONING": "TEKNISI_PROVISIONING",
            "NODE B": "TEKNISI_TSEL",
            "MAINTENANCE": "TEKNISI_MAINTENANCE",
            "MT MYREP": "TEKNISI_PROV_MYREPUBLIC",
            "WIFI ID": "TEKNISI_WIFI",
        }
        for source, canonical in expected.items():
            self.assertEqual(bot.normalize_real_job_label(source), canonical)

    @patch("bot.postgres_store.fetch_latest_tactical_master_rows")
    @patch("bot.postgres_store.fetch_active_technicians")
    @patch("bot.db_read_available", return_value=True)
    def test_valid_db_tacc_excludes_non_target_and_unmatched_nik(
        self, _db_mock, technicians_mock, tactical_mock
    ):
        technicians_mock.return_value = [
            {"id": 1, "nik": "100", "active": True, "service_area": "PALANGKARAYA"},
            {"id": 2, "nik": "200", "active": True, "service_area": "MUARA TEWEH"},
            {"id": 3, "nik": "300", "active": True, "service_area": "PALANGKARAYA"},
            {"id": 4, "nik": "400", "active": False, "service_area": "PALANGKARAYA"},
        ]
        tactical_mock.return_value = (None, [{"nik": "100"}, {"nik": "200"}, {"nik": "400"}])
        self.assertEqual([row["id"] for row in bot.fetch_valid_db_tacc_technicians()], [1])

    @patch("bot.postgres_store.fetch_active_technicians")
    @patch("bot.db_read_available", return_value=True)
    def test_dated_roster_keeps_active_technician_without_attendance_row(
        self, _db_mock, technicians_mock
    ):
        technicians_mock.return_value = [
            {"id": 1, "nik": "100", "active": True, "service_area": "PALANGKARAYA"},
            {"id": 2, "nik": "200", "active": True, "service_area": "PALANGKARAYA"},
            {"id": 3, "nik": "300", "active": False, "service_area": "PALANGKARAYA"},
        ]
        target = bot.datetime(2026, 8, 24, tzinfo=bot.LOCAL_TIMEZONE)
        self.assertEqual(
            [row["id"] for row in bot.fetch_valid_db_tacc_technicians(target)],
            [1, 2],
        )

    @patch("bot.postgres_store.fetch_active_technicians")
    @patch("bot.db_read_available", return_value=True)
    def test_web_branch_scope_includes_palangka_and_muara_teweh(
        self, _db_mock, technicians_mock
    ):
        technicians_mock.return_value = [
            {"id": 1, "nik": "100", "active": True, "service_area": "PALANGKARAYA"},
            {"id": 2, "nik": "200", "active": True, "service_area": "SA MUARA TEWEH"},
            {"id": 3, "nik": "300", "active": True, "service_area": "BANJARMASIN"},
        ]
        target = bot.datetime(2026, 8, 25, tzinfo=bot.LOCAL_TIMEZONE)
        result = bot.fetch_valid_db_tacc_technicians(
            target,
            service_areas=bot.BRANCH_ATTENDANCE_SERVICE_AREAS,
        )
        self.assertEqual([row["id"] for row in result], [1, 2])

    @patch("web_app.build_db_technician_profiles")
    @patch("web_app.postgres_store.fetch_latest_attendance", return_value=[])
    @patch("web_app.postgres_store.fetch_tactical_status_for_date")
    @patch("web_app.postgres_store.fetch_attendance_for_date")
    @patch("web_app.bot.fetch_valid_db_tacc_technicians")
    def test_technician_list_uses_branch_scope_and_bot_does_not_fill_tactical_status(
        self, technicians_mock, attendance_mock, tactical_mock, _latest_mock, profiles_mock
    ):
        technicians_mock.return_value = [
            {"id": 1, "nik": "100", "full_name": "PALANGKA BOT", "service_area": "PALANGKARAYA", "active": True},
            {"id": 2, "nik": "200", "full_name": "MUARA TACC", "service_area": "MUARA TEWEH", "active": True},
        ]
        profiles_mock.return_value = {
            "PALANGKA BOT": {"id": 1, "nik": "100", "real_job": "TEKNISI_B2C", "sto": "PLK"},
            "MUARA TACC": {"id": 2, "nik": "200", "real_job": "TEKNISI_B2C", "sto": "KKP"},
        }
        target = bot.datetime(2026, 8, 25, tzinfo=bot.LOCAL_TIMEZONE)
        attendance_mock.return_value = [
            {"nik": "100", "full_name": "PALANGKA BOT", "status_absen": "HADIR"},
        ]
        tactical_mock.return_value = [
            {"nik": "200", "attendance_code": "MASUK", "status_date": target.date(), "last_sync_at": target.replace(hour=7)},
        ]
        rows = {row["nik"]: row for row in web_app.build_db_teknisi_rows(target)}
        self.assertEqual(rows["100"]["status_category"], "belum ada status")
        self.assertEqual(rows["100"]["attendance_source"], "BOT/LENSA (BUKAN STATUS TACTICAL)")
        self.assertEqual(rows["200"]["status_category"], "masuk")
        technicians_mock.assert_called_once_with(
            target,
            service_areas=bot.BRANCH_ATTENDANCE_SERVICE_AREAS,
        )

    @patch("bot.postgres_store.fetch_tactical_status_for_date")
    @patch("bot.postgres_store.fetch_attendance_for_date", return_value=[])
    @patch("bot.fetch_valid_db_tacc_technicians")
    @patch("bot.db_read_available", return_value=True)
    def test_absen_stats_stop_reminder_after_matching_tactical_nik(
        self, _db_mock, valid_mock, _attendance_mock, tactical_mock
    ):
        valid_mock.return_value = [
            {"id": 1, "nik": "100", "full_name": "TEKNISI A", "job_id_real": "TEKNISI_B2C"},
            {"id": 2, "nik": "200", "full_name": "TEKNISI B", "job_id_real": "TEKNISI_TSEL"},
        ]
        target = bot.datetime(2026, 8, 24, tzinfo=bot.LOCAL_TIMEZONE)
        tactical_mock.return_value = [
            {"nik": "100", "full_name": "TEKNISI A", "is_present": True, "attendance_code": "MASUK", "status_date": target.date(), "last_sync_at": target.replace(hour=7)},
            {"nik": "999", "full_name": "LUAR DB", "is_present": True, "attendance_code": "MASUK", "status_date": target.date(), "last_sync_at": target.replace(hour=7)},
        ]
        stats = bot.build_absen_stats(target)
        self.assertEqual(stats["total_count"], 2)
        self.assertEqual(stats["hadir_count"], 1)
        self.assertEqual(stats["belum_absen_list"], ["TEKNISI B"])
        self.assertNotIn("LUAR DB", stats["hadir_set"])

    @patch("bot.postgres_store.fetch_tactical_status_for_date")
    @patch("bot.fetch_valid_db_tacc_technicians")
    @patch("bot.db_read_available", return_value=True)
    def test_absen_stats_regression_59_masuk_24_libur_6_missing(
        self, _db_mock, valid_mock, tactical_mock
    ):
        technicians = [
            {
                "id": index,
                "nik": str(10000000 + index),
                "full_name": f"TEKNISI {index:02d}",
                "job_id_real": "TEKNISI_B2C",
            }
            for index in range(89)
        ]
        valid_mock.return_value = technicians
        target = bot.datetime(2026, 8, 24, tzinfo=bot.LOCAL_TIMEZONE)
        tactical_mock.return_value = [
            {
                "nik": row["nik"],
                "full_name": row["full_name"],
                "attendance_code": "MASUK" if index < 59 else ("LIBUR" if index < 83 else ""),
                "status_date": target.date(),
                "last_sync_at": target.replace(hour=7) if index < 83 else None,
            }
            for index, row in enumerate(technicians)
        ]

        stats = bot.build_absen_stats(target)

        self.assertEqual(stats["total_count"], 89)
        self.assertEqual(stats["hadir_count"], 83)
        self.assertEqual(stats["masuk_count"], 59)
        self.assertEqual(stats["libur_count"], 24)
        self.assertEqual(stats["belum_count"], 6)
        self.assertEqual(stats["waktu_tidak_tersedia_count"], 83)
        self.assertEqual(stats["persen_hadir"], 93.3)

    @patch("bot.GROUP_CHAT_ID", "-100123")
    def test_scheduler_uses_agreed_non_spam_times(self):
        queue = SimpleNamespace(run_daily=MagicMock(), run_repeating=MagicMock())
        bot.register_reminder_jobs(SimpleNamespace(job_queue=queue))
        names = {call.kwargs.get("name") for call in queue.run_daily.call_args_list}
        self.assertIn("personal_reminder_0600", names)
        self.assertIn("personal_reminder_0645", names)
        self.assertNotIn("attendance_group_reminder_0705", names)
        self.assertNotIn("briefing_final_reminder_0815", names)
        self.assertNotIn("briefing_group_recap_0831", names)
        self.assertNotIn("briefing_group_update_1031", names)
        self.assertNotIn("briefing_group_final_1401", names)
        self.assertIn("final_report_1400", names)
        self.assertNotIn("personal_reminder_0030", names)
        self.assertNotIn("personal_reminder_0430", names)


if __name__ == "__main__":
    unittest.main()
