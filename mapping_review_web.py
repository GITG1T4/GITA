"""Mapping review endpoints: signed personal identity for every write."""
from flask import request,jsonify,render_template
from psycopg.errors import UndefinedTable,UniqueViolation
from kegiatan_app import validate_init_data,ActivityError
import mapping_review as rules
from mapping_review_store import Repository


def register(app,api,store):
    repo=Repository(store)
    def principal():
        uid=validate_init_data(request.headers.get('X-Telegram-Init-Data',''),api.TOKEN)
        return rules.resolve_actor(uid,api,store)

    def payload():
        import os
        from urllib.parse import urlsplit
        def origin(value):
            parsed=urlsplit(value)
            return (parsed.scheme.lower(),parsed.netloc.lower())
        allowed={origin(request.host_url),origin(os.getenv('WEB_PUBLIC_BASE_URL','https://sa-palangkaraya.telkomakses-borneo.id'))}
        if request.headers.get('Origin') and origin(request.headers['Origin']) not in allowed:
            raise PermissionError('Asal permintaan tidak diizinkan.')
        if request.mimetype!='application/json' or (request.content_length or 0)>16000:raise ValueError('Data permintaan tidak valid.')
        value=request.get_json(silent=True)
        if not isinstance(value,dict):raise ValueError('Data permintaan tidak valid.')
        return value

    def guarded(fn):
        try:return jsonify(ok=True,**fn())
        except ActivityError:return jsonify(ok=False,error='Identitas belum terverifikasi atau sesi kedaluwarsa. Buka kembali /validasimapping dari chat pribadi bot.'),403
        except PermissionError as exc:return jsonify(ok=False,error=str(exc)),403
        except (rules.Conflict,UniqueViolation):return jsonify(ok=False,error='Data berubah atau usulan duplikat. Muat ulang dan periksa kembali.'),409
        except (ValueError,TypeError,KeyError):return jsonify(ok=False,error='Data tidak valid. Periksa kolom, alasan, sumber dan versi master.'),400
        except UndefinedTable:return jsonify(ok=False,error='Antrean validasi belum tersedia. Hubungi pengelola.'),503
        except Exception:
            app.logger.error('Mapping review gagal; detail sensitif tidak ditulis ke log.')
            return jsonify(ok=False,error='Antrean belum dapat diproses. Muat ulang sebelum mencoba lagi.'),503

    @app.get('/mapping-review')
    def mapping_review_page():
        # Normal web authentication remains in force; this page is read-only without signed identity.
        return render_template('mapping_review.html',miniapp=False)

    @app.get('/miniapp/mapping-review')
    def mapping_review_miniapp():return render_template('mapping_review.html',miniapp=True)

    @app.get('/api/mapping-review')
    def mapping_review_list():
        def read():
            actor=principal()
            from control_center_contracts import positive_int
            return dict(repo.listing(actor,positive_int(request.args.get('page'),1,10000)),role=actor.role)
        return guarded(read)

    @app.get('/api/mapping-review/technicians')
    def mapping_review_technicians():return guarded(lambda:dict(rows=repo.search(principal(),request.args.get('q',''))))

    @app.get('/api/mapping-review/master/<int:technician_id>')
    def mapping_review_master(technician_id):
        def read():
            actor=principal();tech=store.get_technician_by_id(technician_id);rules.authorize(actor,tech)
            return dict(master={k:tech.get(k) for k in ['id','full_name','service_area','sto','job_id_real']},revision=rules.revision(tech))
        return guarded(read)

    @app.post('/api/mapping-review')
    def mapping_review_create():
        def write():
            actor=principal();data=payload();ident=data.get('technician_id')
            if isinstance(ident,bool) or not isinstance(ident,int) or ident<=0:raise ValueError()
            return repo.create(actor,ident,data)
        return guarded(write)

    @app.post('/api/mapping-review/<int:case_id>/decision')
    def mapping_review_decide(case_id):return guarded(lambda:repo.decide(principal(),case_id,payload()))

    @app.after_request
    def mapping_review_private(response):
        if request.path.startswith(('/mapping-review','/miniapp/mapping-review','/api/mapping-review')):
            response.headers['Cache-Control']='private, no-store';response.vary.add('X-Telegram-Init-Data');response.vary.add('Cookie')
        return response

    return {'mapping_review_miniapp','mapping_review_list','mapping_review_master','mapping_review_technicians','mapping_review_create','mapping_review_decide'}


async def mapping_review_command(update,context):
    from bot_menu import api_module
    from telegram import InlineKeyboardButton,InlineKeyboardMarkup,WebAppInfo
    import os
    api=api_module()
    if not update.effective_chat or update.effective_chat.type!='private':
        await update.effective_message.reply_text('Buka /validasimapping di chat pribadi bot.');return
    try:rules.resolve_actor(update.effective_user.id,api,api.postgres_store)
    except PermissionError as exc:
        await update.effective_message.reply_text(str(exc));return
    except Exception:
        await update.effective_message.reply_text('Validasi mapping belum dapat dibuka. Coba lagi setelah layanan tersedia.');return
    base=os.getenv('WEB_PUBLIC_BASE_URL','https://sa-palangkaraya.telkomakses-borneo.id').rstrip('/')
    target=str(context.args[0]) if context.args and str(context.args[0]).isdigit() else ''
    link=base+'/miniapp/mapping-review'+('?technician_id='+target if target else '')
    await update.effective_message.reply_text('Validasi mapping STO / Real Job. Persetujuan mengikuti wilayah kewenangan.',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Buka Validasi Mapping',web_app=WebAppInfo(link))]]))
