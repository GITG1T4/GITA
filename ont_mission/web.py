"""Read-only companion; register only after approval. No import/login/sync routes."""
from flask import Blueprint,abort,render_template,request,session
from .reporting import summary
from .tsel import SA_BY_STO


def blueprint(repository,allowed_usernames, *, allow_insecure_local=False, include_history=False,existing_site=False):
    bp=Blueprint('ont_mission',__name__)

    @bp.get('/ont-control-center')
    def dashboard():
        if not request.is_secure and not (allow_insecure_local and request.remote_addr in {'127.0.0.1','::1'}):
            abort(403)
        if session.get('web_authenticated') is not True or session.get('web_username') not in allowed_usernames:
            abort(403)
        sa=request.args.get('sa') or None;sto=request.args.get('sto') or None
        try:
            rows=repository.snapshot();data=summary(rows,sa,sto)
        except ValueError:abort(400)
        except Exception:
            return unavailable()
        selected=[r for r in rows if (not sa or SA_BY_STO[r['sto']]==sa) and (not sto or r['sto']==sto)]
        masked=[dict(sto=r['sto'],status=r['status'],number=r['no_internet'][:3]+'••••'+r['no_internet'][-3:],
                     call=r.get('result') or 'Belum diproses',anomaly=bool(r.get('anomaly'))) for r in selected]
        from flask import make_response
        observations=[]
        if include_history:
            from .dashboard_data import history
            try:observations=history(repository,data['scope'])
            except Exception:return unavailable()
        from flask import current_app,url_for
        home=url_for('dashboard') if existing_site and 'dashboard' in current_app.view_functions else None
        response=make_response(render_template('ont_mission.html',data=data,rows=masked,sa=sa or '',sto=sto or '',stos=SA_BY_STO,observations=observations,
            existing_home=home,upload_available='ont_upload.form' in current_app.view_functions,master_available=bool(rows)))
        response.headers['Cache-Control']='private, no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
        return response
    def unavailable():
        from flask import make_response
        response=make_response(render_template('ont_unavailable.html'),503)
        response.headers['Cache-Control']='private, no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        return response
    return bp
