"""Explicit opt-in Flask composition. No startup DB queries or background services."""
import json


def install(app, store, environ):
    if environ.get('ONT_ENABLED', 'false').lower() != 'true':
        return False
    portal = environ.get('ONT_PORTAL_ENABLED', 'false').lower() == 'true'
    dashboard = environ.get('ONT_DASHBOARD_ENABLED', 'false').lower() == 'true'
    queue_api = environ.get('ONT_QUEUE_API_ENABLED', 'false').lower() == 'true'
    if not portal and not dashboard and not queue_api:
        return False
    if environ.get('ONT_PII_ACCESS_REVIEWED', 'false').lower() != 'true':
        raise ValueError('ONT_ACCESS_REVIEW_REQUIRED')
    users = json.loads(environ.get('ONT_WEB_ACTORS_JSON', '{}'))
    if not isinstance(users, dict) or not users or any(
        not isinstance(k, str) or not k.strip() or type(v) is not int or v <= 0 for k, v in users.items()
    ):
        raise ValueError('ONT_WEB_ALLOWLIST_REQUIRED')
    # Preflight everything before registering routes; a bad ONT setting cannot leave a
    # partially installed feature on the existing website.
    if environ.get('ONT_ENVIRONMENT')=='existing' and portal and environ.get('ONT_ASYNC_IMPORTS','false').lower()!='true':
        raise ValueError('EXISTING_SITE_ASYNC_UPLOAD_REQUIRED')
    from .repository import Repository
    from .runtime_repository import select_repository
    repository=select_repository(Repository(store._connect),environ)
    keys={}
    if queue_api:
        from .service_auth import KINDS
        keys=json.loads(environ.get('ONT_SERVICE_KEYS_JSON','{}'))
        if not isinstance(keys,dict) or set(keys)!=KINDS or any(not isinstance(v,str) or len(v)<32 for v in keys.values()) or len(set(keys.values()))!=len(keys):
            raise ValueError('SCOPED_SERVICE_KEYS_REQUIRED')
    if portal:
        from .upload_portal import install as install_portal
        install_portal(app, store, environ)
    if dashboard:
        from .web import blueprint
        app.register_blueprint(blueprint(repository,frozenset(users),
            include_history=environ.get('ONT_HISTORY_ENABLED','false').lower()=='true',
            existing_site=environ.get('ONT_ENVIRONMENT')=='existing'))
    public=set()
    if queue_api:
        from .job_queue import WorkQueue
        from .service_api import blueprint as service_blueprint
        app.register_blueprint(service_blueprint(WorkQueue(repository),keys,enabled=True))
        # Exact signed endpoint only; upload/dashboard still use the existing login.
        public.add('ont_service_queue.submit')
    app.extensions['ont_existing_integration']={'public_endpoints':frozenset(public)}
    @app.context_processor
    def ont_navigation():
        from flask import session
        return {'ont_navigation':{'dashboard':dashboard,'upload':portal} if
                (portal or dashboard) and session.get('web_authenticated') is True and session.get('web_username') in users else None}
    return True
