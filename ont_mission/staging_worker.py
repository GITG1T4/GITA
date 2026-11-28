"""Separate staging worker factory. OFF performs no DB access or filesystem creation."""
from pathlib import Path
from .staging_app import validate_database_url
from .config import Settings


def create_worker(env):
    if env.get('ONT_ENABLED','false').lower()!='true' or env.get('ONT_IMPORT_WORKER_ENABLED','false').lower()!='true':return None
    if env.get('ONT_ENVIRONMENT')!='staging' or env.get('ONT_PII_ACCESS_REVIEWED','false').lower()!='true':
        raise ValueError('STAGING_ACCESS_REQUIRED')
    url=validate_database_url(env.get('ONT_STAGING_DATABASE_URL',''))
    root=Path(env.get('ONT_PRIVATE_ROOT',''))
    if not root.is_absolute() or root.name!='ont_mission' or any(p.lower() in {'public_html','static','templates'} for p in root.parts):
        raise ValueError('PRIVATE_WORKER_ROOT_REQUIRED')
    import psycopg
    from .repository import Repository
    from .job_queue import WorkQueue
    from .import_worker import ImportWorker
    repo=Repository(lambda:psycopg.connect(url,connect_timeout=8,options='-c statement_timeout=15000 -c lock_timeout=3000'))
    settings=Settings(enabled=True,access_reviewed=True,reports_enabled=env.get('ONT_REPORTS_ENABLED','false').lower()=='true')
    return ImportWorker(repo,WorkQueue(repo),root,settings,enabled=True)
