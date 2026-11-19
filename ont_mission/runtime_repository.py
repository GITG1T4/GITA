"""Explicit staging routing; never falls back to Bot SA production DB in staging mode."""
def select_repository(existing,environ):
    if environ.get('ONT_ENVIRONMENT')!='staging':return existing
    from .staging_app import validate_database_url
    from .repository import Repository
    import psycopg
    url=validate_database_url(environ.get('ONT_STAGING_DATABASE_URL',''))
    return Repository(lambda:psycopg.connect(url,connect_timeout=8,options='-c statement_timeout=15000 -c lock_timeout=3000'))
