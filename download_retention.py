"""Keep three days of downloads and the latest export of each month."""
import json
import re
import time
from datetime import datetime
from pathlib import Path

FOLDERS = ('downloads/kpro', 'downloads/kpro_reports', 'downloads/tactical',
           'downloads/wfm', 'downloads/wfm_login', 'downloads/bima', 'uploads/wfm')
EXPORTS = {'.xls', '.xlsx', '.csv'}

def downloaded_at(path):
    match = re.match(r'(\d{8})_(\d{6})', path.name)
    if match:
        try:
            return datetime.strptime(''.join(match.groups()), '%Y%m%d%H%M%S').timestamp()
        except ValueError:
            pass
    return path.stat().st_mtime

def cleanup(root, *, now=None, dry_run=False):
    root = Path(root).resolve()
    now = time.time() if now is None else now
    result = {'deleted': 0, 'bytes': 0, 'monthly_kept': 0, 'dry_run': dry_run}
    for folder in FOLDERS:
        directory = root / folder
        files = [p for p in directory.rglob('*') if p.is_file() and not p.is_symlink()
                 and p.resolve().is_relative_to(root)]
        newest = {}
        for p in files:
            if p.suffix.lower() in EXPORTS:
                month = datetime.fromtimestamp(downloaded_at(p)).strftime('%Y-%m')
                if month not in newest or downloaded_at(p) > downloaded_at(newest[month]):
                    newest[month] = p
        keep = set(newest.values())
        result['monthly_kept'] += len(keep)
        for p in files:
            if p in keep or downloaded_at(p) > now - 3 * 86400:
                continue
            size = p.stat().st_size
            if not dry_run:
                p.unlink()
            result['deleted'] += 1
            result['bytes'] += size
    return result

if __name__ == '__main__':
    import sys
    print(json.dumps(cleanup(Path(__file__).resolve().parent, dry_run='--dry-run' in sys.argv)))
