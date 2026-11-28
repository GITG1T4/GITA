"""Restricted Drive source contract. Inject a reviewed gateway; no credentials auto-loaded."""
from pathlib import Path
from uuid import uuid4
from .tsel import XLSX_MIME


class DriveSourceAdapter:
    def __init__(self,gateway,inbox,archive,*,access_reviewed=False):
        self.gateway=gateway;self.inbox=inbox;self.archive=archive;self.reviewed=access_reviewed

    def _check(self,metadata):
        if not self.reviewed or not self.inbox or not self.archive or self.inbox==self.archive:
            raise ValueError('DRIVE_ACCESS_REVIEW_REQUIRED')
        if (self.inbox not in metadata.get('parents',[]) or metadata.get('trashed')
            or metadata.get('mimeType')!=XLSX_MIME or not 0<int(metadata.get('size',0))<=64*1024*1024
            or not metadata.get('permissions') or any(p.get('type')=='anyone' for p in metadata['permissions'])
            or not metadata.get('version')):raise ValueError('DRIVE_PRIVATE_SOURCE_REQUIRED')

    def fetch(self,file_id,directory):
        metadata=self.gateway.metadata(file_id);self._check(metadata)
        directory=Path(directory)
        if directory.is_symlink():raise ValueError('PRIVATE_STORAGE_REQUIRED')
        directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        path=directory/(uuid4().hex+'.xlsx');size=0
        try:
            with path.open('xb') as stream:
                path.chmod(0o600)
                for chunk in self.gateway.chunks(file_id):
                    size+=len(chunk)
                    if size>64*1024*1024:raise ValueError('DRIVE_DOWNLOAD_LIMIT')
                    stream.write(chunk)
            after=self.gateway.metadata(file_id);self._check(after)
            if size!=int(metadata['size']) or metadata['version']!=after['version']:
                raise ValueError('DRIVE_SOURCE_CHANGED_OR_PARTIAL')
            return path,metadata['version']
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def archive_after_commit(self,file_id,version,receipt):
        if receipt.get('state')!='COMMITTED':raise ValueError('COMMITTED_RECEIPT_REQUIRED')
        metadata=self.gateway.metadata(file_id);self._check(metadata)
        if metadata['version']!=version:raise ValueError('DRIVE_SOURCE_CHANGED_BEFORE_ARCHIVE')
        # Gateway may move between approved folders only; never changes permissions or deletes files.
        self.gateway.move(file_id,self.inbox,self.archive)
