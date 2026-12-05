from datetime import date,datetime
from pathlib import Path
from flask import request,session,jsonify,render_template
from kegiatan_app import validate_init_data
from technician_evaluation_web import identity
import manual_productivity as jobs

def register(app,api):
    import secrets
    import os
    from urllib.parse import urlsplit
    def web_owner():
        expected=os.getenv("WEB_LOGIN_USERNAME", "").strip()
        return bool(expected and session.get("web_authenticated") is True and secrets.compare_digest(str(session.get("web_username") or ""),expected))
    def actor(write=False):
        signed=request.headers.get('X-Telegram-Init-Data','')
        if signed:
            who,role=identity(validate_init_data(signed,api.TOKEN),api)
        elif web_owner():
            if write:
                source=request.headers.get('Origin') or request.headers.get('Referer')
                if not source or urlsplit(source).netloc!=request.host:
                    raise PermissionError('Muat ulang halaman web sebelum menyimpan pekerjaan.')
            return 'WEB:'+str(session['web_username']),'HSA'
        elif session.get('web_authenticated') is True and not write:return 'WEB_READER','VIEWER'
        else:raise PermissionError('Untuk input, buka /pekerjaanmanual di chat pribadi bot.')
        if write and role not in {'HSA','KORLAP'}:raise PermissionError('Hanya HSA/Korlap yang dapat mengesahkan pekerjaan manual.')
        return who,role

    from provisioning_cycle import register as register_cycle
    cycle_endpoints=register_cycle(app,actor)

    @app.get('/pekerjaan-manual')
    @app.get('/miniapp/pekerjaan-manual',endpoint='manual_productivity_miniapp')
    def manual_productivity_page():
        return render_template('manual_productivity.html')

    @app.route('/api/pekerjaan-manual',methods=['GET','POST'])
    def manual_productivity_api():
        try:
            who,role=actor(write=request.method=='POST')
            if request.method=='POST':
                if (request.content_length or 0)>10000:raise ValueError('Data terlalu besar.')
                return jsonify(ok=True,**jobs.save(request.get_json(silent=True),who,role))
            today=datetime.now(jobs.TZ).date();start=date.fromisoformat(request.args.get('start_date') or today.replace(day=1).isoformat());end=date.fromisoformat(request.args.get('end_date') or today.isoformat())
            rows=jobs.load(start,end,request.args.get('technician_nik'),limit=500)
            techs=[{'id':t['id'],'name':t['full_name'],'nik':t['nik']} for t in jobs.store.fetch_active_technicians()] if role in {'HSA','KORLAP'} else []
            return jsonify(role=role,rows=rows,technicians=techs)
        except PermissionError as exc:return jsonify(error=str(exc)),403
        except (ValueError,TypeError) as exc:return jsonify(error=str(exc)),400
        except Exception:
            app.logger.exception('Manual productivity request failed')
            return jsonify(error='Data pekerjaan manual belum tersedia. Coba lagi.'),503

    @app.post('/api/pekerjaan-manual/<int:job_id>/batalkan')
    def manual_productivity_void(job_id):
        try:
            who,role=actor(write=True)
            body=request.get_json(silent=True) or {}
            return jsonify(ok=True,**jobs.void(job_id,body.get('reason'),who,role))
        except PermissionError as exc:return jsonify(error=str(exc)),403
        except (ValueError,TypeError) as exc:return jsonify(error=str(exc)),400
        except Exception:
            app.logger.exception('Manual productivity cancellation failed')
            return jsonify(error='Pembatalan belum tersimpan.'),503

    return cycle_endpoints | {'manual_productivity_api','manual_productivity_void','manual_productivity_page','manual_productivity_miniapp'}

async def command(update,context):
    from bot_menu import api_module
    from telegram import InlineKeyboardButton,InlineKeyboardMarkup,WebAppInfo
    import os
    api=api_module()
    if not update.effective_chat or update.effective_chat.type!='private':
        await update.effective_message.reply_text('Buka /pekerjaanmanual di chat pribadi bot.');return
    try:
        _,role=identity(update.effective_user.id,api)
        if role not in {'HSA','KORLAP'}:raise PermissionError('Input pekerjaan manual hanya untuk HSA/Korlap.')
    except PermissionError as exc:
        await update.effective_message.reply_text(str(exc));return
    base=os.getenv('WEB_PUBLIC_BASE_URL','https://sa-palangkaraya.telkomakses-borneo.id').rstrip('/')
    await update.effective_message.reply_text('Pekerjaan selesai yang disahkan dihitung 1 poin produktivitas. PS BIMA/KPRO tetap terpisah.',
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Tambah pekerjaan manual',web_app=WebAppInfo(url=base+'/miniapp/pekerjaan-manual'))]]))
