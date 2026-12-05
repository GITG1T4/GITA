"""Private, shared report cache; source revisions control invalidation."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path


def _encode(value):
    if isinstance(value, datetime):
        return {"__report_datetime__": value.isoformat()}
    if isinstance(value, date):
        return {"__report_date__": value.isoformat()}
    raise TypeError(type(value).__name__)


def _decode(value):
    if set(value) == {"__report_datetime__"}:
        return datetime.fromisoformat(value["__report_datetime__"])
    if set(value) == {"__report_date__"}:
        return date.fromisoformat(value["__report_date__"])
    return value


@contextmanager
def _locked(path, *, blocking=True):
    # OS locks are released even when a worker exits during a build.
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            if not handle.read(1):
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


class ReportSnapshotCache:
    def __init__(self, directory):
        self.directory = Path(directory)

    def code_version(self, root):
        # Any reporting-code deployment invalidates old results, not just data imports.
        return tuple((name, (Path(root) / name).stat().st_mtime_ns)
                     for name in ('web_app.py', 'bima_kpro_analysis.py', 'report_snapshot_cache.py', 'report_read_model.py', 'saldo_report_layout.py')
                     if (Path(root) / name).exists())

    def get_or_build(self, key, build):
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        digest = hashlib.sha256(json.dumps(key, default=str, sort_keys=True).encode()).hexdigest()
        path = self.directory / (digest + ".json")
        def read_cached():
            try:
                value = json.loads(path.read_text(encoding="utf-8"), object_hook=_decode)
                if value.get("version") == 1:
                    return value["payload"]
            except (OSError, ValueError, KeyError):
                pass
            return None
        cached = read_cached()
        if cached is not None:
            return cached, True
        # One shared lock prevents multiple web workers rebuilding the same data.
        with _locked(self.directory / "build.lock"):
            cached = read_cached()
            if cached is not None:
                return cached, True
            payload = build()
            # Never persist partial reports when a source could not be read.
            if payload[1]:
                return payload, False
            temporary = path.with_suffix(f".{os.getpid()}.tmp")
            try:
                with temporary.open("w", encoding="utf-8") as handle:
                    json.dump({"version": 1, "payload": payload}, handle, default=_encode, separators=(",", ":"))
                os.chmod(temporary, 0o600)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
            view = json.loads(json.dumps(key[:6], default=str)) if isinstance(key, (list, tuple)) and len(key) >= 6 else None
            if view:
                views_path = self.directory / 'recent_views.meta'
                try:
                    views = json.loads(views_path.read_text())
                except (OSError, ValueError):
                    views = []
                views = [item for item in views if item != view][-3:] + [view]
                views_tmp = views_path.with_suffix('.tmp')
                views_tmp.write_text(json.dumps(views), encoding='utf-8')
                os.chmod(views_tmp, 0o600)
                os.replace(views_tmp, views_path)
            # Bound disk use across filters and revisions, including old snapshots.
            entries = sorted(self.directory.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old in entries[8:]:
                old.unlink(missing_ok=True)
            return payload, False


def queue_report_prewarm():
    """Prepare recent views after a BIMA/KPRO cycle without blocking the bot."""
    from report_read_model import queue_worker
    queue_worker()


def _prewarm():
    from urllib.parse import urlencode
    root = Path(__file__).resolve().parent
    directory = root / 'run' / 'bima_kpro_report_cache'
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with _locked(directory / 'prewarm.lock', blocking=False):
            import web_app as web
            today = datetime.now(web.bot.LOCAL_TIMEZONE).date().isoformat()
            try:
                views = json.loads((directory / 'recent_views.meta').read_text())
            except (OSError, ValueError):
                views = []
            if not views:
                views = [[today, ['NEW SALES'], ['INDIHOME'], ['ALL'], ['ALL'], 0.85]]
            queries = set()
            for view in views:
                # Prepare today's active views; historical filters are calculated on demand.
                pairs = [('date', today), ('target_rate', str(float(view[5]) * 100))]
                for name, values in zip(('transaction', 'product', 'crm_order_type', 'order_category'), view[1:5]):
                    pairs.extend((name, value) for value in values)
                queries.add('/bima-kpro-report?' + urlencode(pairs))
            import time
            for query in sorted(queries):
                started = time.monotonic()
                with web.app.test_request_context(query):
                    _, _, warnings, bima, kpro = web._build_bima_kpro_report_from_args()
                print('REPORT_PREWARM seconds=%.2f bima=%s kpro=%s warnings=%s' %
                      (time.monotonic() - started, bima, kpro, len(warnings)), flush=True)
    except BlockingIOError:
        print('REPORT_PREWARM already running', flush=True)


if __name__ == '__main__':
    _prewarm()
