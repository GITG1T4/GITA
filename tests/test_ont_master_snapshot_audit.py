from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook

from scripts.ont_master_snapshot_audit import TZ, audit


def _snapshot(path: Path, sto: str, internet: str, upload: datetime) -> None:
    book = Workbook()
    data = book.active
    data.title = "DATA TACTICAL"
    data.append(["no_inet", "id_sto", "status_ticket", "status", "updated_at", "service_area"])
    service_area = "SA PALANGKARAYA" if sto == "PLK" else "SA MUARA TEWEH"
    data.append([internet, sto, None, "open", "2026-11-19 10:00:00", service_area])
    log = book.create_sheet("IMPORT LOG")
    log.append(["UPLOAD WIB", "HASIL"])
    log.append([upload, "Berhasil"])
    book.save(path)
    book.close()


class MasterSnapshotAuditTests(unittest.TestCase):
    def test_snapshot_validation_allows_empty_optional_ticket_status(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.xlsx"
            now = datetime(2026, 11, 19, 12, tzinfo=TZ)
            _snapshot(path, "PLK", "162400000000", datetime(2026, 11, 19, 11))

            result, ids = audit(path, "PALANGKARAYA", now, 24)

            self.assertTrue(result["valid"])
            self.assertTrue(result["fresh_by_import_log"])
            self.assertEqual(result["blank_optional_ticket_status"], 1)
            self.assertEqual(ids, {"162400000000"})


    def test_snapshot_flags_stale_import_log(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.xlsx"
            now = datetime(2026, 11, 19, 12, tzinfo=TZ)
            _snapshot(path, "MTW", "162400000001", datetime(2026, 10, 23, 18))

            result, _ = audit(path, "MUARA TEWEH", now, 24)

            self.assertTrue(result["valid"])
            self.assertFalse(result["fresh_by_import_log"])


    def test_snapshot_flags_duplicate_identifiers(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.xlsx"
            book = Workbook()
            data = book.active
            data.title = "DATA TACTICAL"
            data.append(["no_inet", "id_sto", "status_ticket", "status", "updated_at", "service_area"])
            data.append(["162400000002", "PLK", None, "open", "2026-11-19 10:00:00", "SA PALANGKARAYA"])
            data.append(["162400000002", "PLK", None, "open", "2026-11-19 10:00:00", "SA PALANGKARAYA"])
            log = book.create_sheet("IMPORT LOG")
            log.append(["UPLOAD WIB", "HASIL"])
            log.append([datetime(2026, 11, 19, 11), "Berhasil"])
            book.save(path)
            book.close()

            result, _ = audit(path, "PALANGKARAYA", datetime(2026, 11, 19, 12, tzinfo=TZ), 24)

            self.assertFalse(result["valid"])
            self.assertEqual(result["duplicates_within_source"], 1)

    def test_snapshot_flags_service_area_sto_mismatch(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.xlsx"
            _snapshot(path, "PLK", "162400000003", datetime(2026, 11, 19, 11))
            book = Workbook()
            data = book.active
            data.title = "DATA TACTICAL"
            data.append(["no_inet", "id_sto", "status_ticket", "status", "updated_at", "service_area"])
            data.append(["162400000003", "PLK", None, "open", "2026-11-19 10:00:00", "SA MUARA TEWEH"])
            log = book.create_sheet("IMPORT LOG")
            log.append(["UPLOAD WIB", "HASIL"])
            log.append([datetime(2026, 11, 19, 11), "Berhasil"])
            book.save(path)
            book.close()

            result, _ = audit(path, "PALANGKARAYA", datetime(2026, 11, 19, 12, tzinfo=TZ), 24)

            self.assertFalse(result["valid"])
            self.assertEqual(result["service_area_mismatch"], 1)


if __name__ == "__main__":
    unittest.main()
