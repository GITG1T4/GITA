"""One file-staging path shared by portal and Bot SA; no customer filenames retained."""
from pathlib import Path
from uuid import uuid4
import hashlib
from .tsel import InvalidWorkbook


def private_root(root):
    root=Path(root)
    if root.is_symlink() or any(p.lower() in {'public_html','static','templates'} for p in root.resolve().parts):
        raise ValueError('PRIVATE_STORAGE_REQUIRED')
    return root.resolve()


def stage_file(path,root,actor,queue):
    root=private_root(root);path=Path(path)
    if not 0<path.stat().st_size<=64*1024*1024:raise InvalidWorkbook('FILE_SIZE_OR_EXTENSION')
    with path.open('rb') as source:
        if source.read(4)!=b'PK\x03\x04':raise InvalidWorkbook('NOT_XLSX')
        source.seek(0);digest=hashlib.file_digest(source,'sha256').hexdigest()
    pending=root/'pending'
    if pending.is_symlink() or not pending.resolve().is_relative_to(root):raise ValueError('PRIVATE_STORAGE_REQUIRED')
    pending.mkdir(parents=True,mode=0o700,exist_ok=True)
    token=uuid4().hex;retained=pending/(token+'.xlsx')
    path.replace(retained)
    try:
        retained.chmod(0o600)
        result=queue.enqueue('tsel.local','upload:'+digest,'Branch',actor,{'file_token':token,'sha256':digest})
        if result['duplicate']:retained.unlink(missing_ok=True)
        return dict(result,file_sha256=digest,status_url='/ont/jobs/'+str(result['job_id']))
    except ValueError:
        retained.unlink(missing_ok=True)
        raise
    # An ambiguous DB commit must retain the private source for reconciliation.
    # Never erase a source which a committed queue row may already reference.
