import unittest
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import postgres_store
from openpyxl import load_workbook
from ffg_worker import classify_measurement
from web_app import _build_ffg_excel_workbook, _ffg_signal_status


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
        self.assertIn("OLT RX", template)
        self.assertIn("ONU RX", template)
        self.assertIn("Status Signal", template)
        self.assertNotIn("2 bulan kalender", template)

    def test_measurement_classifier_preserves_operational_states(self):
        self.assertEqual(classify_measurement({"status_cpe": "ONLINE", "onu_rx_pwr": "-21.5"}), "ONLINE_SPEC")
        self.assertEqual(classify_measurement({"status_cpe": "ONLINE", "onu_rx_pwr": "-23.99", "olt_rx_pwr": "-30"}), "ONLINE_SPEC")
        self.assertEqual(classify_measurement({"status_cpe": "ONLINE", "onu_rx_pwr": "-23.78", "olt_rx_pwr": "-26"}), "ONLINE_SPEC")
        self.assertEqual(classify_measurement({"status_cpe": "ONLINE", "onu_rx_pwr": "-24.00", "olt_rx_pwr": "-18"}), "ONLINE_UNDERSPEC")
        self.assertEqual(classify_measurement({"status_cpe": "ONLINE", "onu_rx_pwr": "-24.1"}), "ONLINE_UNDERSPEC")
        self.assertEqual(classify_measurement({"status_cpe": "LOS", "onu_rx_pwr": "-40"}), "LOS")
        self.assertEqual(classify_measurement({"status_cpe": "OFFLINE"}), "OFFLINE")
        self.assertEqual(classify_measurement({"status_cpe": "DYING GASP"}), "DYING_GASP")
        self.assertEqual(classify_measurement({}, error="Nomor tidak memiliki usage"), "NO_USAGE")
        self.assertEqual(classify_measurement({}, error="Nomor bukan treg 6"), "BUKAN_TREG6")
        self.assertEqual(classify_measurement({}, error="Nomor tidak ditemukan"), "NOT_FOUND")

    def test_signal_status_uses_persisted_measurement_classification(self):
        self.assertEqual(_ffg_signal_status({"measurement_status": "ONLINE_SPEC"}), "NORMAL")
        self.assertEqual(_ffg_signal_status({"measurement_status": "ONLINE_UNDERSPEC"}), "UNDERSPEC")
        self.assertEqual(_ffg_signal_status({"measurement_status": "INVALID_NULL"}), "-")

    def test_excel_export_has_dashboard_and_rx_detail(self):
        rows = [{
            "canonical_order_id": "AOi42608281234567890", "work_order_no": "WO062700123",
            "service_number": "162401234567", "source": "BIMA+KPRO", "order_prefix": "AO",
            "product": "INDIHOME", "crm_order_type": "CREATE", "service_area": "SA PALANGKARAYA",
            "sto": "PLK", "area": "PALANGKARAYA", "ps_at": datetime(2026, 8, 28, 8, 0),
            "age_days": 0, "warranty_end": date(2026, 10, 27), "remaining_days": 60,
            "measurement_status": "ONLINE_SPEC", "onu_link_status": "ONLINE",
            "olt_rx_power": -18.42, "onu_rx_power": -21.76, "measurement_odp": "ODP-PLK-FBV/066",
            "fiber_length": "2.73 km", "ont_serial_number": "ZTEGFA12345678",
            "measured_at": datetime(2026, 8, 28, 17, 57, tzinfo=timezone.utc),
            "integration_job_id": 1638, "measurement_error": "-", "technician_nik": "25010219",
            "technician_name": "IBNU NOORHIDAYAT", "customer": "BUDI SANTOSO",
            "refreshed_at": datetime(2026, 8, 28, 18, 0, tzinfo=timezone.utc),
        }]
        workbook = _build_ffg_excel_workbook(
            rows, selected=date(2026, 8, 28), metric="active",
            scope={"categories": "AO", "service_area": "SA PALANGKARAYA", "sto": "PLK", "measurement_status": ""},
        )
        payload = BytesIO()
        workbook.save(payload)
        payload.seek(0)
        with ZipFile(payload) as archive:
            self.assertNotIn("xl/tables/table1.xml", archive.namelist())
            detail_xml = archive.read("xl/worksheets/sheet2.xml").decode("utf-8")
            self.assertIn('<autoFilter ref="A1:AC2"', detail_xml)
        payload.seek(0)
        exported = load_workbook(payload, data_only=False)
        self.assertEqual(exported.sheetnames, ["Dashboard", "Detail Pengukuran"])
        detail = exported["Detail Pengukuran"]
        headers = [cell.value for cell in detail[1]]
        self.assertIn("OLT RX (dBm)", headers)
        self.assertIn("ONU RX (dBm)", headers)
        self.assertIn("Status Signal", headers)
        self.assertEqual(detail.cell(2, headers.index("OLT RX (dBm)") + 1).value, -18.42)
        self.assertEqual(detail.cell(2, headers.index("Status Signal") + 1).value, "NORMAL")
        self.assertEqual(len(exported["Dashboard"]._charts), 2)


if __name__ == "__main__":
    unittest.main()
