import unittest
from pathlib import Path

import postgres_store
from ffg_worker import classify_measurement


class FfgCanonicalServiceNumberTests(unittest.TestCase):
    def test_normalization_does_not_require_a_specific_prefix(self):
        self.assertEqual(postgres_store._normalize_canonical_service_number("161227209728"), "161227209728")
        self.assertEqual(postgres_store._normalize_canonical_service_number("162401234567"), "162401234567")
        self.assertEqual(postgres_store._normalize_canonical_service_number("1.62401234567E+11"), "162401234567")

    def test_canonical_lookup_accepts_case_variants(self):
        self.assertEqual(
            postgres_store._canonical_service_number({"Service No.": "161227209728"}, {}),
            "161227209728",
        )

    def test_ffg_template_has_worker_control_and_no_old_internet_ready_key(self):
        template = Path("templates/ffg_warranty.html").read_text(encoding="utf-8")
        self.assertNotIn("internet_ready", template)
        self.assertIn("No. internet valid", template)
        self.assertIn("Ukur yang belum diukur", template)
        self.assertIn("ffg-measure-pending", template)
        self.assertIn("repeat(6,minmax(0,1fr))", template)
        self.assertIn("Rilis &lt;24 jam", template)
        self.assertIn("Number(row.remaining_days) === 0", template)
        self.assertIn("ffg-modal-excel", template)
        self.assertNotIn("2 bulan kalender", template)

    def test_measurement_classifier_preserves_operational_states(self):
        self.assertEqual(classify_measurement({"status_cpe": "ONLINE", "onu_rx_pwr": "-21.5"}), "ONLINE_SPEC")
        self.assertEqual(classify_measurement({"status_cpe": "ONLINE", "onu_rx_pwr": "-24.1"}), "ONLINE_UNDERSPEC")
        self.assertEqual(classify_measurement({"status_cpe": "LOS", "onu_rx_pwr": "-40"}), "LOS")
        self.assertEqual(classify_measurement({"status_cpe": "OFFLINE"}), "OFFLINE")
        self.assertEqual(classify_measurement({"status_cpe": "DYING GASP"}), "DYING_GASP")
        self.assertEqual(classify_measurement({}, error="Nomor tidak memiliki usage"), "NO_USAGE")
        self.assertEqual(classify_measurement({}, error="Nomor bukan treg 6"), "BUKAN_TREG6")
        self.assertEqual(classify_measurement({}, error="Nomor tidak ditemukan"), "NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
