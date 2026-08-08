import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import postgres_store


class ReportingCanonicalRefreshTests(unittest.TestCase):
    def test_latest_bima_alias_snapshot_is_selected_without_unioning_old_rows(self):
        now = datetime.now()
        rows = [
            {"integration": "WFM", "imported_at": now - timedelta(minutes=5), "row_index": 1},
            {"integration": "BIMA", "imported_at": now, "row_index": 2},
            {"integration": "BIMA", "imported_at": now, "row_index": 3},
        ]

        selected = postgres_store._latest_integration_family_rows(rows, {"BIMA", "WFM", "WFM_DOWNLOAD"})

        self.assertEqual([row["row_index"] for row in selected], [2, 3])

    def test_refresh_passes_endstated_mapping_into_report_builder(self):
        mapping_rows = [{"sc_order": "AO1", "sto2": "PLK", "area": "PALANGKARAYA"}]

        with (
            patch.object(postgres_store, "is_write_enabled", return_value=True),
            patch.object(postgres_store, "fetch_latest_integration_data_rows", return_value=[]),
            patch.object(postgres_store, "fetch_kpro_endstated_order_mapping", return_value=mapping_rows),
            patch(
                "bima_kpro_analysis.build_bima_kpro_report",
                side_effect=RuntimeError("stop-after-build-call"),
            ) as build_report,
        ):
            with self.assertRaisesRegex(RuntimeError, "stop-after-build-call"):
                postgres_store.refresh_bima_kpro_reporting_canonical()

        self.assertIs(build_report.call_args.kwargs["kpro_mapping_rows"], mapping_rows)

    def test_refresh_reads_complete_latest_snapshots_without_shared_limit(self):
        with (
            patch.object(postgres_store, "is_write_enabled", return_value=True),
            patch.object(postgres_store, "fetch_latest_integration_data_rows", return_value=[]) as fetch_rows,
            patch.object(postgres_store, "fetch_kpro_endstated_order_mapping", return_value=[]),
            patch(
                "bima_kpro_analysis.build_bima_kpro_report",
                side_effect=RuntimeError("stop-after-build-call"),
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "stop-after-build-call"):
                postgres_store.refresh_bima_kpro_reporting_canonical()

        self.assertIsNone(fetch_rows.call_args.kwargs["limit"])


if __name__ == "__main__":
    unittest.main()
