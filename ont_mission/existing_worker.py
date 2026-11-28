"""Worker for the existing site's connection, separate process, no new database required."""
from pathlib import Path
from .config import Settings
from .private_files import private_root


def create_worker(store,environ):
    if environ.get('ONT_ENABLED','false').lower()!='true' or environ.get('ONT_IMPORT_WORKER_ENABLED','false').lower()!='true':return None
    if environ.get('ONT_ENVIRONMENT')!='existing' or environ.get('ONT_PII_ACCESS_REVIEWED','false').lower()!='true':
        raise ValueError('EXISTING_ONT_ACCESS_REQUIRED')
    configured=Path(environ.get('ONT_PRIVATE_ROOT',''))
    if not configured.is_absolute() or configured.name!='ont_mission':raise ValueError('PRIVATE_WORKER_ROOT_REQUIRED')
    root=private_root(configured)
    from .repository import Repository
    from .job_queue import WorkQueue
    from .import_worker import ImportWorker
    repository=Repository(store._connect)
    settings=Settings(enabled=True,access_reviewed=True,
        reports_enabled=environ.get('ONT_REPORTS_ENABLED','false').lower()=='true',async_imports=True)
    return ImportWorker(repository,WorkQueue(repository),root,settings,enabled=True)
