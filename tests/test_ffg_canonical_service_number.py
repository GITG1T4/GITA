import unittest
from pathlib import Path

import postgres_store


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

    def test_ffg_template_has_no_redundant_valid_number_card(self):
        template = Path("templates/ffg_warranty.html").read_text(encoding="utf-8")
        self.assertNotIn("internet_ready", template)
        self.assertNotIn("No. internet valid", template)
        self.assertIn("repeat(6,minmax(0,1fr))", template)
        self.assertIn("Rilis &lt;24 jam", template)
        self.assertIn("Number(row.remaining_days) === 0", template)
        self.assertIn("ffg-modal-excel", template)
        self.assertNotIn("2 bulan kalender", template)


if __name__ == "__main__":
    unittest.main()
