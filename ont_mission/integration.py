"""Explicit opt-in Flask composition. No startup DB queries or background services."""
import json


def install(app, store, environ):
    if environ.get('ONT_ENABLED', 'false').lower() != 'true':
        return False
    portal = environ.get('ONT_PORTAL_ENABLED', 'false').lower() == 'true'
    dashboard = environ.get('ONT_DASHBOARD_ENABLED', 'false').lower() == 'true'
    if not portal and not dashboard:
        return False
    if environ.get('ONT_PII_ACCESS_REVIEWED', 'false').lower() != 'true':
        raise ValueError('ONT_ACCESS_REVIEW_REQUIRED')
    users = json.loads(environ.get('ONT_WEB_ACTORS_JSON', '{}'))
    if not isinstance(users, dict) or not users or any(
        not isinstance(k, str) or not k.strip() or type(v) is not int or v <= 0 for k, v in users.items()
    ):
        raise ValueError('ONT_WEB_ALLOWLIST_REQUIRED')
    # Validate all configuration before registering either route family.
    if portal:
        from .upload_portal import install as install_portal
        install_portal(app, store, environ)
    if dashboard:
        from .repository import Repository
        from .runtime_repository import select_repository
        from .web import blueprint
        app.register_blueprint(blueprint(select_repository(Repository(store._connect),environ), frozenset(users)))
    return True
