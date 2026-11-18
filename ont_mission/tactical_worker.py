"""Isolated worker contract. No legacy Tactical imports and no built-in login."""
from contextlib import contextmanager
from pathlib import Path
import json
import os
import time


class NeedsInteractiveAuth(RuntimeError): pass


class Worker:
    def __init__(self, root, enabled=False, adapter=None, cooldown=1800):
        original=Path(root)
        if original.is_symlink():raise ValueError('DEDICATED_ONT_ROOT_REQUIRED')
        self.root=original.resolve()
        # All auth/browser/lock/state paths MUST stay inside the dedicated ONT directory.
        if self.root.name != 'ont_mission' or self.root.is_symlink():
            raise ValueError('DEDICATED_ONT_ROOT_REQUIRED')
        self.enabled=enabled; self.adapter=adapter; self.cooldown=cooldown
        self.session=self.root/'sessions'/'ont_tactical_storage_state.json'
        self.profile=self.root/'browser';self.state=self.root/'worker_state.json'

    def validate_paths(self):
        for path in (self.session,self.profile,self.state,self.root/'downloads',self.root/'worker.lock'):
            if path.is_symlink() or not path.resolve().is_relative_to(self.root):
                raise ValueError('ONT_PATH_ESCAPE')

    def health(self):
        if not self.enabled: return {'state':'DISABLED'}
        if not self.adapter: return {'state':'SELECTOR_AUDIT_REQUIRED'}
        if not self.session.is_file(): return {'state':'NEEDS_INTERACTIVE_AUTH'}
        return {'state':'SESSION_NOT_YET_VERIFIED'}

    @contextmanager
    def single_flight(self):
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        lock=self.root/'worker.lock'
        # Kernel lock is released after a crash; no stale lock-file deletion race.
        with lock.open('a+b') as stream:
            if os.name=='nt':
                import msvcrt
                stream.seek(0);stream.write(b'0');stream.flush();stream.seek(0)
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            try: yield
            finally:
                if os.name=='nt':
                    stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
                else: fcntl.flock(stream.fileno(),fcntl.LOCK_UN)

    def run(self, *, approved=False):
        if not self.enabled or not approved: return {'state':'DISABLED'}
        if self.adapter is None: return {'state':'SELECTOR_AUDIT_REQUIRED'}
        self.validate_paths()
        with self.single_flight():
            previous=json.loads(self.state.read_text()) if self.state.exists() else {}
            if previous.get('retry_after',0)>time.time(): return {'state':'COOLDOWN'}
            if not self.session.exists(): return {'state':'NEEDS_INTERACTIVE_AUTH'}
            # Adapter must ONLY reuse ONT session and return a validated local XLSX path.
            # No login method is invoked, including after expiry/CAPTCHA/OTP.
            try:
                result=self.adapter.download_existing_session(self.session,self.profile,self.root/'downloads')
            except NeedsInteractiveAuth:
                self.state.write_text(json.dumps({'state':'NEEDS_INTERACTIVE_AUTH','retry_after':time.time()+self.cooldown}))
                self.state.chmod(0o600)
                return {'state':'NEEDS_INTERACTIVE_AUTH'}
            downloaded=Path(result)
            if downloaded.is_symlink() or not downloaded.resolve().is_relative_to((self.root/'downloads').resolve()):
                raise ValueError('ONT_DOWNLOAD_PATH_ESCAPE')
            if not downloaded.is_file() or downloaded.suffix.lower()!='.xlsx':
                raise ValueError('ONT_DOWNLOAD_XLSX_REQUIRED')
            return {'state':'DOWNLOADED_PENDING_VALIDATION','path':result}
