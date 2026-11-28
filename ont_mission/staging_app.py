"""Standalone staging WSGI factory. Does NOT import web_app.py, bot.py or production .env."""
from pathlib import Path
from datetime import timedelta
from urllib.parse import urlparse,unquote,parse_qs
import json,hmac,secrets,re
from flask import Flask,abort,jsonify,request,session,render_template
from werkzeug.security import check_password_hash


def validate_database_url(url):
    parsed=urlparse(url)
    name=unquote(parsed.path.lstrip('/'))
    allowed_name=re.fullmatch(r'(?:ont_staging_[a-z0-9_]+|ont_test_[a-z0-9_]+|telkomak_ont_staging(?:_[a-z0-9]+)?)',name)
    if parsed.scheme not in {'postgres','postgresql'} or not parsed.hostname or not allowed_name or len(name)>63:
        raise ValueError('DEDICATED_STAGING_DATABASE_REQUIRED')
    if parsed.hostname not in {'127.0.0.1','localhost','::1'} and parse_qs(parsed.query).get('sslmode')!=['verify-full']:
        raise ValueError('VERIFIED_STAGING_DATABASE_TLS_REQUIRED')
    return url


def create_app(environ=None,*,connect=None):
    import os
    env=dict(os.environ if environ is None else environ)
    base=Path(__file__).resolve().parent.parent
    app=Flask('ont_staging',template_folder=str(base/'templates'),static_folder=str(base/'static'))
    enabled=env.get('ONT_ENABLED','false').lower()=='true'
    app.config.update(SESSION_COOKIE_NAME='ont_staging_session',SESSION_COOKIE_SECURE=True,
                      SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Strict',
                      PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),MAX_CONTENT_LENGTH=65*1024*1024)

    @app.get('/health')
    def health():return jsonify(service='ont-staging',state='READY' if enabled else 'DISABLED')

    if not enabled:return app
    if env.get('ONT_ENVIRONMENT')!='staging':raise ValueError('STAGING_ONLY')
    if env.get('ONT_PII_ACCESS_REVIEWED','false').lower()!='true':raise ValueError('ONT_ACCESS_REVIEW_REQUIRED')
    url=validate_database_url(env.get('ONT_STAGING_DATABASE_URL',''))
    secret=env.get('ONT_STAGING_SESSION_SECRET','')
    if len(secret)<32:raise ValueError('STAGING_SESSION_SECRET_REQUIRED')
    root=Path(env.get('ONT_PRIVATE_ROOT',''))
    if not root.is_absolute() or root.name!='ont_mission' or any(p.lower() in {'public_html','static','templates'} for p in root.parts):
        raise ValueError('STAGING_PRIVATE_ROOT_REQUIRED')
    users=json.loads(env.get('ONT_STAGING_USERS_JSON','{}'))
    if not isinstance(users,dict) or not users or any(not isinstance(u,str) or not u or not isinstance(v,dict)
        or type(v.get('actor')) is not int or v['actor']<=0 or not isinstance(v.get('password_hash'),str)
        or not v['password_hash'].startswith(('scrypt:','pbkdf2:')) for u,v in users.items()):
        raise ValueError('STAGING_USER_HASHES_REQUIRED')
    app.secret_key=secret
    if connect is None:
        import psycopg
        connect=lambda:psycopg.connect(url,connect_timeout=8,options='-c statement_timeout=15000 -c lock_timeout=3000')
    from .repository import Repository
    from .job_queue import WorkQueue
    from .upload_portal import blueprint as upload,PortalSettings,existing_web_authorizer
    from .web import blueprint as dashboard
    repo=Repository(connect);queue=WorkQueue(repo)
    app.extensions.update(ont_repository=repo,ont_queue=queue)
    @app.get('/ont/staging/health')
    def private_health():
        if not request.is_secure or session.get('web_authenticated') is not True or session.get('web_username') not in users:abort(403)
        from .monitoring import snapshot
        return jsonify(snapshot(repo))
    # Disabled feature routes are not registered, not merely hidden in the UI.
    if env.get('ONT_PORTAL_ENABLED','false').lower()=='true':
        settings=PortalSettings(enabled=True,access_reviewed=True,private_root=root,async_imports=True)
        app.register_blueprint(upload(repo,settings,existing_web_authorizer({u:v['actor'] for u,v in users.items()}),queue))
    if env.get('ONT_DASHBOARD_ENABLED','false').lower()=='true':app.register_blueprint(dashboard(repo,frozenset(users),include_history=True))
    if env.get('ONT_QUEUE_API_ENABLED','false').lower()=='true':
        from .service_api import blueprint as service
        keys=json.loads(env.get('ONT_SERVICE_KEYS_JSON','{}'))
        from .service_auth import KINDS
        if set(keys)!=KINDS or any(not isinstance(v,str) or len(v)<32 for v in keys.values()) or len(set(keys.values()))!=len(keys):raise ValueError('SCOPED_SERVICE_KEYS_REQUIRED')
        app.register_blueprint(service(queue,keys,enabled=True))

    @app.route('/ont/staging/login',methods=['GET','POST'])
    def login():
        if not request.is_secure:abort(403)
        if request.method=='GET':
            session['login_csrf']=secrets.token_urlsafe(32)
            return render_template('ont_staging_login.html',csrf=session['login_csrf'])
        if request.content_length is None or request.content_length>4096:abort(400)
        token=request.form.get('csrf','')
        if not token or not hmac.compare_digest(token,session.pop('login_csrf','')):abort(403)
        username=request.form.get('username','');user=users.get(username)
        # Every POST consumes its CSRF; use existing DB-backed upload rate guard for auth attempts too.
        if not repo.reserve_upload_attempt(0,10):abort(429)
        valid=check_password_hash((user or next(iter(users.values())))['password_hash'],request.form.get('password',''))
        if not user or not valid:
            repo.audit_upload(0,'STAGING_LOGIN_FAILED','DENIED');abort(403)
        session.clear();session.permanent=True
        session.update(web_authenticated=True,web_username=username)
        repo.audit_upload(user['actor'],'STAGING_LOGIN','ACCEPTED')
        return jsonify(ok=True)

    @app.after_request
    def protect(response):
        response.headers['Cache-Control']='no-store';response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers.setdefault('Content-Security-Policy',"default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        return response
    return app
