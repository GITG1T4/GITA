import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import bot


class KirimFileDownloadTests(unittest.TestCase):
    def test_semua_returns_latest_file_per_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            upload_dir = root / "uploads"
            kpro_dir = root / "downloads" / "kpro"
            wfm_file = upload_dir / "wfm" / "bima.xlsx"
            kpro_file = kpro_dir / "kpro.xlsx"
            wfm_file.parent.mkdir(parents=True)
            kpro_file.parent.mkdir(parents=True)
            wfm_file.write_bytes(b"bima")
            kpro_file.write_bytes(b"kpro")

            with (
                patch.object(bot, "BOT_ROOT", root),
                patch.object(bot, "UPLOAD_DIR", upload_dir),
                patch.object(bot, "KPRO_SCREENSHOT_DIR", kpro_dir),
                patch.dict(bot.os.environ, {"WFM_DOWNLOAD_DIR": "downloads/wfm"}),
            ):
                files = bot.find_latest_download_files("semua", limit=1)

            self.assertEqual(files, [wfm_file.resolve(), kpro_file.resolve()])

    def test_kpro_snapshot_is_materialized_from_latest_database_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            kpro_dir = Path(directory) / "downloads" / "kpro"
            store = MagicMock()
            store.is_read_enabled.return_value = True
            store.fetch_latest_integration_snapshot.return_value = [
                {
                    "imported_at": datetime(2026, 8, 2, 8, 0, tzinfo=bot.LOCAL_TIMEZONE),
                    "raw_object": {"WONUM": "WO1", "FINAL_STATUS": "STARTWORK"},
                }
            ]
            with (
                patch.object(bot, "postgres_store", store),
                patch.object(bot, "KPRO_SCREENSHOT_DIR", kpro_dir),
            ):
                output = bot.export_latest_kpro_snapshot_file()

            self.assertIsNotNone(output)
            self.assertTrue(output.exists())
            self.assertEqual(output.suffix, ".xlsx")


if __name__ == "__main__":
    unittest.main()
