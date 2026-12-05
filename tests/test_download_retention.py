import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from download_retention import cleanup

class RetentionTests(unittest.TestCase):
    def test_monthly_archive_and_download_age(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)/'downloads/wfm'
            folder.mkdir(parents=True)
            names = ['20260901_080000_old.xlsx', '20260930_080000_last.xlsx',
                     '20261001_080000_old.xlsx', '20261008_080000_new.xlsx']
            for name in names:
                (folder/name).write_bytes(b'x')
            now = datetime(2026,10,9,12).timestamp()
            cleanup(root,now=now)
            self.assertEqual(sorted(p.name for p in folder.iterdir()),[names[1],names[3]])
            self.assertEqual(cleanup(root,now=now)['deleted'],0)
