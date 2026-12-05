"""Web ranking reader and individually authenticated Telegram evaluation UI."""
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from flask import request, session, jsonify, render_template
import technician_evaluation as scoring
from kegiatan_app import validate_init_data

ROOT = Path(__file__).resolve().parent


def identity(uid, api):
    if str(uid) == str(api.get_primary_owner_chat_id()):
        return str(uid), 'HSA'
    if str(uid) == '178398311':  # Existing designated Decky Korlap identity.
        return str(uid), 'KORLAP'
    matches = [r for r in scoring.store.get_technician_by_telegram_identity(str(uid),'')
               if r.get('active') and not r.get('archived_at')]
    if len(matches) != 1:
        raise PermissionError('Akun Telegram belum terhubung ke satu master aktif.')
    role = str(matches[0].get('job_id_real') or '').strip().upper()
    return str(uid), role if role in {'HSA','KORLAP'} else 'VIEWER'


def register(app, api):
    def actor(write=False):
        signed = request.headers.get('X-Telegram-Init-Data','')
        if signed:
            uid = validate_init_data(signed,api.TOKEN)
            who, role = identity(uid, api)
        elif session.get('web_authenticated') is True and not write:
            return 'WEB_READER', 'VIEWER'
        else:
            raise PermissionError('Buka /penilaian dari chat pribadi bot untuk input penilaian.')
        if write and role not in {'HSA','KORLAP'}:
            raise PermissionError('Input penilaian hanya untuk HSA atau Korlap.')
        return who, role

    def review_identity(write=False):
        import os,secrets
        from urllib.parse import urlsplit
        if request.headers.get('X-Telegram-Init-Data'):
            return actor(write=write)
        expected=os.getenv('WEB_LOGIN_USERNAME','').strip()
        if expected and session.get('web_authenticated') is True and secrets.compare_digest(str(session.get('web_username') or ''),expected):
            if write:
                origin=request.headers.get('Origin') or request.headers.get('Referer')
                if not origin or urlsplit(origin).netloc!=request.host:raise PermissionError('Muat ulang halaman sebelum memverifikasi.')
            return 'WEB:'+expected,'HSA'
        return actor(write=write)

    from counseling import register as register_counseling
    counseling_endpoints=register_counseling(app,review_identity)

    @app.post('/api/ranking-teknisi/verifikasi-kegiatan')
    def activity_absence_review_save():
        try:
            who,role=review_identity(write=True)
            if (request.content_length or 0)>12000:raise ValueError('Data terlalu besar.')
            from activity_evaluation import save_review
            saved=save_review(request.get_json(silent=True),who,role)
            return jsonify(ok=True,revision=saved['revision'])
        except PermissionError as exc:return jsonify(error=str(exc)),403
        except (ValueError,TypeError) as exc:return jsonify(error=str(exc)),400
        except Exception:
            app.logger.exception('Activity absence review failed')
            return jsonify(error='Verifikasi belum tersimpan. Coba lagi.'),503

    @app.get('/ranking-teknisi')
    def technician_evaluation_page():
        return render_template('technician_evaluation.html', miniapp=False,
                               script=(ROOT/'static/technician_evaluation.js').read_text(encoding='utf-8'))

    @app.get('/miniapp/penilaian')
    def technician_evaluation_miniapp():
        response = app.make_response(render_template('technician_evaluation.html',miniapp=True,
                                  script=(ROOT/'static/technician_evaluation.js').read_text(encoding='utf-8')))
        response.headers['Cache-Control']='no-store'
        return response

    @app.get('/api/ranking-teknisi')
    def technician_evaluation_data():
        try:
            who, role = actor()
            month = request.args.get('month') or datetime.now(scoring.TZ).strftime('%Y-%m')
            data = scoring.dashboard(month)
            data.update(actor=who,role=role,review_role=review_identity()[1])
            # Decimal/date serialization has one explicit conversion at the API boundary.
            response=app.response_class(json.dumps(data,default=str,ensure_ascii=False),mimetype='application/json')
            response.headers['Cache-Control']='no-store'
            return response
        except PermissionError as exc:return jsonify(error=str(exc)),403
        except ValueError as exc:return jsonify(error=str(exc)),400
        except Exception:
            app.logger.exception('Gagal membaca ranking teknisi')
            return jsonify(error='Data ranking belum tersedia. Coba kembali.'),503

    @app.post('/api/ranking-teknisi/penilaian')
    def technician_evaluation_save():
        try:
            # A shared web login alone never authorizes an evaluator identity.
            who, role=actor(write=True)
            if request.content_length and request.content_length > 16000:
                raise ValueError('Data penilaian terlalu besar.')
            payload=request.get_json(silent=True)
            if not isinstance(payload,dict):raise ValueError('Data penilaian tidak valid.')
            result=scoring.save(payload,who,role)
            return jsonify(ok=True,id=result['id'],revision=result['revision'])
        except PermissionError as exc:return jsonify(error=str(exc)),403
        except (ValueError,TypeError) as exc:return jsonify(error=str(exc)),400
        except Exception:
            app.logger.exception('Gagal menyimpan penilaian teknisi')
            return jsonify(error='Penilaian belum tersimpan. Muat ulang sebelum mencoba lagi.'),503

    return counseling_endpoints | {'activity_absence_review_save','technician_evaluation_miniapp','technician_evaluation_data','technician_evaluation_save'}


async def evaluation_command(update,context):
    import os
    from bot_menu import api_module
    bot = api_module()
    from telegram import InlineKeyboardButton,InlineKeyboardMarkup,WebAppInfo
    if not update.effective_chat or update.effective_chat.type!='private':
        await update.effective_message.reply_text('Buka /penilaian di chat pribadi bot.')
        return
    try:
        _,role=identity(update.effective_user.id,bot)
    except PermissionError as exc:
        await update.effective_message.reply_text(str(exc));return
    base=os.getenv('WEB_PUBLIC_BASE_URL','https://sa-palangkaraya.telkomakses-borneo.id').rstrip('/')
    await update.effective_message.reply_text('Ranking teknisi dan rincian penilaian. Hak akses: '+role,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Buka Ranking & Penilaian',web_app=WebAppInfo(url=base+'/miniapp/penilaian'))]]))
