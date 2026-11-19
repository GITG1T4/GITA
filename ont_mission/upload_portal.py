"""Authenticated private upload, unregistered and disabled by default.

No global Flask limits, session flags or legacy endpoints are changed.
"""
from dataclasses import dataclass
from pathlib import Path
import hmac
import os
import secrets
import tempfile
import time
from flask import Blueprint,abort,jsonify,make_response,render_template,request,session
from werkzeug.formparser import parse_form_data
from werkzeug.exceptions import RequestEntityTooLarge
from .tsel import parse,InvalidWorkbook,XLSX_MIME


@dataclass(frozen=True)
class PortalSettings:
    enabled: bool = False
    access_reviewed: bool = False
    private_root: Path = Path('instance/ont_mission')
    max_file_bytes: int = 64*1024*1024
    max_attempts: int = 5
    csrf_ttl: int = 1200
    allow_insecure_local: bool = False
    async_imports: bool = False


def blueprint(repository,settings,authorize,queue=None):
    """authorize(session) -> trusted actor ID or None, using existing web login + allowlist."""
    bp=Blueprint('ont_upload',__name__)

    @bp.before_request
    def gate():
        if not settings.enabled or not settings.access_reviewed:abort(404)
        if not request.is_secure and not (settings.allow_insecure_local and request.remote_addr in {'127.0.0.1','::1'}):
            abort(400)
        actor=authorize(session)
        if not actor or not isinstance(actor,int):abort(403)
        from flask import g
        g.ont_actor=actor

    @bp.after_request
    def headers(response):
        response.headers['Cache-Control']='private, no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'"
        return response

    @bp.get('/ont/upload')
    def form():
        session['ont_upload_csrf']=secrets.token_urlsafe(32);session['ont_upload_csrf_at']=int(time.time())
        return render_template('ont_upload.html',csrf=session['ont_upload_csrf'],limit_mb=settings.max_file_bytes//(1024*1024))

    @bp.get('/ont/jobs/<int:job_id>')
    def receipt(job_id):
        from flask import g
        if queue is None or not 0<job_id<2**63:abort(404)
        result=queue.receipt(job_id,g.ont_actor)
        if result is None:abort(404)
        return jsonify(ok=True,**result)

    def reject(actor,code,status):
        repository.audit_upload(actor,'UPLOAD_REJECTED',code)
        return jsonify(ok=False,error=code),status

    @bp.post('/ont/upload')
    def upload():
        from flask import g
        actor=g.ont_actor
        expected=session.get('ont_upload_csrf','');provided=request.headers.get('X-ONT-CSRF','')
        if not expected or not hmac.compare_digest(expected,provided) or time.time()-session.get('ont_upload_csrf_at',0)>settings.csrf_ttl:
            return reject(actor,'CSRF_INVALID',403)
        # Tokens are never put in the URL, logs or Google Sheets.
        if request.headers.get('Origin') and request.headers['Origin']!=request.host_url.rstrip('/'):
            return reject(actor,'ORIGIN_INVALID',403)
        if not repository.reserve_upload_attempt(actor,settings.max_attempts):
            return jsonify(ok=False,error='RATE_LIMIT'),429
        root=Path(settings.private_root)
        if root.is_symlink() or any(x.lower() in {'public_html','static','templates'} for x in root.resolve().parts):
            return reject(actor,'PRIVATE_STORAGE_REQUIRED',503)
        root=root.resolve();root.mkdir(parents=True,exist_ok=True,mode=0o700)
        if not request.content_length or request.content_length>settings.max_file_bytes+1024*1024:
            return reject(actor,'UPLOAD_TOO_LARGE_OR_INCOMPLETE',413)
        streams=[]
        def factory(total_content_length,content_type,filename,content_length=None):
            # Werkzeug chooses no client-provided filesystem paths. Large multipart data spools privately.
            stream=tempfile.SpooledTemporaryFile(max_size=1024*1024,mode='w+b',dir=root)
            streams.append(stream);return stream
        try:
            _,fields,files=parse_form_data(request.environ,stream_factory=factory,
                max_content_length=settings.max_file_bytes+1024*1024,max_form_memory_size=1024*1024,max_form_parts=3)
            if fields or len(files)!=1 or 'file' not in files or len(files.getlist('file'))!=1:
                return reject(actor,'ONE_FILE_REQUIRED',400)
            file=files['file']
            if not (file.filename or '').lower().endswith('.xlsx') or file.mimetype!=XLSX_MIME:
                return reject(actor,'XLSX_REQUIRED',400)
            with tempfile.TemporaryDirectory(prefix='portal-',dir=root) as temporary:
                path=Path(temporary)/'source.xlsx'
                size=0
                with path.open('xb') as output:
                    os.chmod(path,0o600)
                    while chunk:=file.stream.read(1024*1024):
                        size+=len(chunk)
                        if size>settings.max_file_bytes:raise RequestEntityTooLarge()
                        output.write(chunk)
                if size==0:return reject(actor,'EMPTY_UPLOAD',400)
                if settings.async_imports:
                    if queue is None:return reject(actor,'ASYNC_QUEUE_REQUIRED',503)
                    from .private_files import stage_file
                    return jsonify(ok=True,**stage_file(path,root,actor,queue)),202
                parsed=parse(path,repository.master())
                result=repository.commit_tsel(parsed,actor)
            repository.audit_upload(actor,'UPLOAD_ACCEPTED','COMMITTED',parsed.file_sha256)
            return jsonify(ok=True,job_id=result['job_id'],state=result['state'],duplicate=result['duplicate'],
                           file_sha256=parsed.file_sha256,stats=parsed.stats)
        except RequestEntityTooLarge:
            return reject(actor,'UPLOAD_TOO_LARGE',413)
        except InvalidWorkbook as exc:
            return reject(actor,str(exc),422)
        except Exception:
            # Never return SQL errors, customer fields, filenames or credential values.
            return reject(actor,'IMPORT_FAILED',503)
        finally:
            for stream in streams:stream.close()
    return bp


def existing_web_authorizer(usernames):
    """Mapping of explicitly approved web usernames to audit actor IDs."""
    def authorize(state):
        if state.get('web_authenticated') is not True:return None
        return usernames.get(state.get('web_username'))
    return authorize


def install(app,store,environ):
    # No registration, DB reads, secret parsing or directories while the flag is OFF.
    if environ.get('ONT_ENABLED','false').lower()!='true' or environ.get('ONT_PORTAL_ENABLED','false').lower()!='true':return False
    import json
    from .repository import Repository
    users=json.loads(environ.get('ONT_WEB_ACTORS_JSON','{}'))
    if not isinstance(users,dict) or not users or any(not isinstance(k,str) or type(v) is not int or v<=0 for k,v in users.items()):
        raise ValueError('ONT_WEB_ALLOWLIST_REQUIRED')
    settings=PortalSettings(enabled=True,access_reviewed=environ.get('ONT_PII_ACCESS_REVIEWED','false').lower()=='true',
                          private_root=Path(environ.get('ONT_PRIVATE_ROOT','instance/ont_mission')),
                          async_imports=environ.get('ONT_ASYNC_IMPORTS','false').lower()=='true')
    from .runtime_repository import select_repository
    repository=select_repository(Repository(store._connect),environ)
    from .job_queue import WorkQueue
    app.register_blueprint(blueprint(repository,settings,existing_web_authorizer(users),WorkQueue(repository) if settings.async_imports else None))
    return True
