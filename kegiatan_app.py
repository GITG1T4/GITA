"""Telegram-authenticated activity reporting with a camera-only Mini App UI."""
import asyncio
import hashlib
import hmac
import io
import json
import os
import secrets
import time
import warnings
from datetime import datetime,timedelta,time as dt_time
from pathlib import Path
from urllib.parse import parse_qsl
from zoneinfo import ZoneInfo
from flask import jsonify,request,render_template
from psycopg import sql
import postgres_store as store
import attendance_control
from briefing_rules import presence_time,evidence_time,presence_label,evidence_label

TZ=ZoneInfo('Asia/Jakarta')
ROOT=Path(__file__).resolve().parent
MAX_IMAGE=6*1024*1024

class ActivityError(ValueError):pass


def validate_init_data(raw,token,now=None):
    if not raw or len(raw)>12000:raise ActivityError('Buka halaman ini melalui /kegiatan di Telegram.')
    pairs=parse_qsl(raw,keep_blank_values=True)
    values=dict(pairs)
    if len(values)!=len(pairs):raise ActivityError('Identitas Telegram tidak valid.')
    supplied=values.pop('hash','')
    secret=hmac.new(b'WebAppData',token.encode(),hashlib.sha256).digest()
    expected=hmac.new(secret,'\n'.join(k+'='+values[k] for k in sorted(values)).encode(),hashlib.sha256).hexdigest()
    if not supplied or not hmac.compare_digest(supplied,expected):raise ActivityError('Identitas Telegram tidak valid.')
    current=time.time() if now is None else now
    try:
        age=current-int(values['auth_date']);user=json.loads(values['user']);uid=user['id']
        if isinstance(uid,bool) or not isinstance(uid,int) or uid<=0 or not -30<=age<=900:raise ValueError()
    except (ValueError,KeyError,TypeError):raise ActivityError('Sesi Telegram kedaluwarsa. Buka kembali /kegiatan.')
    return uid


def current_user(api):
    return validate_init_data(request.headers.get('X-Telegram-Init-Data',''),api.TOKEN)


def find_technician(uid):
    matches=store.get_technician_by_telegram_identity(str(uid),'')
    matches=[r for r in matches if r.get('active') and not r.get('archived_at')]
    if len(matches)!=1:raise ActivityError('Akun Telegram harus terhubung ke tepat satu teknisi aktif. Hubungi admin.')
    return matches[0]


def rule_context(cur,tech,now,lock=False):
    owner_id=str(os.getenv('TELEGRAM_OWNER_CHAT_ID','')).strip()
    identity=str(tech.get('telegram_user_id') or tech.get('telegram_chat_id') or tech.get('chat_id') or '').strip()
    owner=bool(owner_id.isdigit() and int(owner_id)>0 and identity==owner_id)
    if now.weekday()==6 and not owner:raise ActivityError('Tidak ada kegiatan terjadwal hari ini.')
    schema=sql.Identifier(store._schema_name())
    cur.execute(sql.SQL('''SELECT status FROM {}.jadwal_kehadiran_entries
        WHERE nik=%s AND schedule_date=%s ORDER BY updated_at DESC NULLS LAST,id DESC LIMIT 1''').format(schema)
        +sql.SQL(' FOR SHARE' if lock else ''),(tech['nik'],now.date()))
    schedule=cur.fetchone()
    if not owner and (not schedule or attendance_control.code(schedule[0])!='M'):raise ActivityError('Anda tidak terjadwal Masuk hari ini. Hubungi korlap jika jadwal berubah.')
    cur.execute(sql.SQL('SELECT checked_in_at,absence_reason FROM {}.activity_checkins WHERE activity_date=%s AND technician_id=%s').format(schema),(now.date(),tech['id']))
    check=cur.fetchone()
    checked=check[0].astimezone(TZ) if check and check[0] else None
    can_present=owner or now.time().replace(tzinfo=None)<presence_time(now) or bool(checked and checked.time().replace(tzinfo=None)<presence_time(now))
    return dict(owner_override=owner,activity=attendance_control.activity_name(now.date()) or 'Kegiatan HSA',date=now.date().isoformat(),name=tech['full_name'],nik=tech['nik'],
        can_present=can_present,checked_in_at=checked.isoformat() if checked else None,absence_reason=check[1] if check else '',
        presence_deadline=presence_label(now),evidence_deadline=evidence_label(now),evidence_late=now.time().replace(tzinfo=None)>=evidence_time(now))


def context_for(uid,now=None):
    now=now or datetime.now(TZ);tech=find_technician(uid)
    with store.get_connection() as conn,conn.cursor() as cur:return rule_context(cur,tech,now)


def issue_session(uid,now=None):
    if not store.is_write_enabled():raise ActivityError('Penyimpanan sedang tidak tersedia. Coba kembali.')
    now=now or datetime.now(TZ);tech=find_technician(uid);token=secrets.token_urlsafe(32)
    with store.get_connection() as conn,conn.cursor() as cur:
        context=rule_context(cur,tech,now)
        cur.execute(sql.SQL('''INSERT INTO {}.kegiatan_camera_sessions
            (token_hash,telegram_user_id,technician_id,activity_date,issued_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s)''').format(sql.Identifier(store._schema_name())),
            (hashlib.sha256(token.encode()).hexdigest(),uid,tech['id'],now.date(),now,now+timedelta(minutes=10)))
    return dict(token=token,issued_at=now.isoformat(),expires_at=(now+timedelta(minutes=10)).isoformat(),**context)


def validate_report(status,note,image,captured_at,issued_at,now,can_present):
    if status not in {'PRESENT','ABSENT'}:raise ActivityError('Pilih Hadir atau Tidak Hadir.')
    note=str(note or '').strip()
    if len(note)>2000:raise ActivityError('Keterangan maksimal 2.000 karakter.')
    if status=='ABSENT' and not note:raise ActivityError('Alasan tidak hadir wajib diisi.')
    if status=='PRESENT' and not can_present:raise ActivityError(f'Kehadiran sudah ditutup pukul {presence_label(now)}. Anda masih dapat mencatat alasan tidak hadir.')
    if status=='PRESENT' and not image:raise ActivityError('Hadir wajib menyertakan foto dari kamera langsung.')
    if image:
        if len(image)>MAX_IMAGE:raise ActivityError('Foto maksimal 6 MB.')
        try:
            captured=datetime.fromisoformat(str(captured_at).replace('Z','+00:00'))
            if captured.tzinfo is None:raise ValueError()
            captured=captured.astimezone(TZ)
        except (ValueError,TypeError):raise ActivityError('Waktu pengambilan foto tidak valid. Ambil ulang foto.')
        if captured.date()!=now.date() or captured<issued_at-timedelta(seconds=30) or captured>issued_at+timedelta(minutes=2) or captured>now+timedelta(seconds=30):
            raise ActivityError('Sesi pengambilan foto tidak sesuai. Ambil ulang foto dari kamera.')
        from PIL import Image,UnidentifiedImageError
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error',Image.DecompressionBombWarning)
                picture=Image.open(io.BytesIO(image))
                if picture.format!='JPEG' or not (64<=picture.width<=2560 and 64<=picture.height<=2560):raise ActivityError('Foto kamera harus JPEG berukuran wajar.')
                picture.load();picture=picture.convert('RGB')
                digest=hashlib.sha256(str(picture.size).encode()+picture.tobytes()).hexdigest()
                out=io.BytesIO();picture.save(out,format='JPEG',quality=90);clean=out.getvalue()
        except (UnidentifiedImageError,OSError,Image.DecompressionBombError,Image.DecompressionBombWarning):raise ActivityError('Foto tidak valid. Ambil ulang dengan kamera.')
        return note,clean,digest,captured
    return note,None,None,None


def submit(uid,session_token,status,note,image,captured_at,now=None):
    if not store.is_write_enabled():raise ActivityError('Penyimpanan sedang tidak tersedia. Coba kembali.')
    now=now or datetime.now(TZ);tech=find_technician(uid)
    if not isinstance(session_token,str) or not 30<=len(session_token)<=100:raise ActivityError('Sesi laporan tidak valid. Buka ulang /kegiatan.')
    token_hash=hashlib.sha256(session_token.encode()).hexdigest()
    request_hash=hashlib.sha256(json.dumps([status,note,captured_at,hashlib.sha256(image or b'').hexdigest()],ensure_ascii=False).encode()).hexdigest()
    schema=sql.Identifier(store._schema_name());created_path=None
    try:
        with store.get_connection() as conn,conn.cursor() as cur:
            cur.execute(sql.SQL('SELECT * FROM {}.kegiatan_camera_sessions WHERE token_hash=%s FOR UPDATE').format(schema),(token_hash,))
            raw=cur.fetchone()
            if not raw:raise ActivityError('Sesi laporan tidak ditemukan. Buka ulang /kegiatan.')
            challenge=dict(zip([d.name for d in cur.description],raw))
            if challenge['telegram_user_id']!=uid or challenge['technician_id']!=tech['id']:raise ActivityError('Sesi laporan bukan milik akun Anda.')
            if challenge.get('consumed_at'):
                if challenge.get('request_hash')==request_hash:return challenge['result']
                raise ActivityError('Sesi ini sudah digunakan. Buka ulang /kegiatan untuk laporan baru.')
            if challenge['activity_date']!=now.date() or challenge['expires_at']<now:raise ActivityError('Sesi laporan kedaluwarsa. Ambil ulang foto.')
            # Serialize all submissions for this technician/day, including separate Mini App sessions.
            cur.execute('SELECT pg_advisory_xact_lock(%s,%s)',(7241,int(tech['id'])))
            cur.execute(sql.SQL('''SELECT id FROM {}.technicians WHERE active IS TRUE
                AND (telegram_user_id=%s OR telegram_chat_id=%s OR chat_id=%s) FOR SHARE''').format(schema),(str(uid),str(uid),str(uid)))
            identities=cur.fetchall()
            if len(identities)!=1 or identities[0][0]!=tech['id']:
                raise ActivityError('Identitas teknisi berubah atau tidak lagi aktif. Hubungi admin.')
            context=rule_context(cur,tech,now,lock=True)
            note,clean,digest,captured=validate_report(status,note,image,captured_at,challenge['issued_at'],now,context['can_present'])
            path=None;filename=None
            if clean:
                cur.execute(sql.SQL('SELECT 1 FROM {}.briefing_attendance WHERE evidence_sha256=%s LIMIT 1').format(schema),(digest,))
                if cur.fetchone():raise ActivityError('Foto ini sudah digunakan. Ambil foto baru dari kamera.')
                folder=ROOT/'uploads'/'kegiatan'/now.strftime('%Y%m%d');folder.mkdir(parents=True,exist_ok=True)
                filename=secrets.token_hex(24)+'.jpg';path=folder/filename
                with path.open('xb') as fh:fh.write(clean)
                created_path=path
            late=max(0,int((now-now.replace(hour=evidence_time(now).hour,minute=0,second=0,microsecond=0)).total_seconds()+59)//60)
            meta=dict(owner_override=context.get('owner_override',False),source='CAMERA_WEBAPP',activity=context['activity'],status=status,note=note,challenge_issued_at=challenge['issued_at'].isoformat(),
                captured_at=captured.isoformat() if captured else None,received_at=now.isoformat(),upload_late_minutes=late,
                capture_same_day=True if captured else None,available=bool(clean))
            cur.execute(sql.SQL('''INSERT INTO {}.activity_checkins(activity_date,technician_id,checked_in_at,absence_reason)
                VALUES (%s,%s,%s,%s) ON CONFLICT(activity_date,technician_id) DO UPDATE SET
                checked_in_at=excluded.checked_in_at,absence_reason=excluded.absence_reason''').format(schema),
                (now.date(),tech['id'],(context['checked_in_at'] or now) if status=='PRESENT' else None,note if status=='ABSENT' else None))
            cur.execute(sql.SQL('''INSERT INTO {}.briefing_attendance
                (briefing_date,technician_id,submitted_at,evidence_file_name,evidence_file_path,evidence_unique_id,evidence_sha256,mime_type,metadata,validation_status,validation_reason,absence_reason,absence_note,source)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,NULL,%s,%s,'CAMERA_WEBAPP')
                ON CONFLICT(briefing_date,technician_id) DO UPDATE SET submitted_at=excluded.submitted_at,
                evidence_file_name=excluded.evidence_file_name,evidence_file_path=excluded.evidence_file_path,
                evidence_unique_id=excluded.evidence_unique_id,evidence_sha256=excluded.evidence_sha256,mime_type=excluded.mime_type,
                metadata=excluded.metadata,validation_status=excluded.validation_status,validation_reason=NULL,
                absence_reason=excluded.absence_reason,absence_note=excluded.absence_note,source=excluded.source,updated_at=now()''').format(schema),
                (now.date(),tech['id'],now if clean else None,filename,str(path) if path else None,token_hash if clean else None,digest,'image/jpeg' if clean else None,
                 json.dumps(meta),'VALID' if clean else 'NOT_SUBMITTED',note if status=='ABSENT' else None,note))
            result=dict(ok=True,activity=context['activity'],date=now.date().isoformat(),status=status,name=tech['full_name'],received_at=now.isoformat(),
                evidence=bool(clean),late_minutes=late if clean else 0,message='Laporan kegiatan berhasil disimpan.')
            cur.execute(sql.SQL('''INSERT INTO {}.kegiatan_camera_audit(token_hash,telegram_user_id,technician_id,activity_date,status,evidence_file_path,metadata)
                VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb)''').format(schema),(token_hash,uid,tech['id'],now.date(),status,str(path) if path else None,json.dumps(meta)))
            cur.execute(sql.SQL('UPDATE {}.kegiatan_camera_sessions SET consumed_at=%s,request_hash=%s,result=%s::jsonb WHERE token_hash=%s').format(schema),
                (now,request_hash,json.dumps(result),token_hash))
            confirmation=('\u2705 Hadir' if status=='PRESENT' else '\u274c Tidak hadir')+' | '+context['activity']+'\n'+now.strftime('%d/%m/%Y %H:%M WIB')+'\n'+tech['full_name']
            if note:confirmation+='\nKeterangan: '+note
            if clean:confirmation+='\nEvidence kamera tersimpan.'+(' Terlambat '+str(late)+' menit.' if late else '')
            cur.execute(sql.SQL('''INSERT INTO {}.attendance_notifications(event_key,chat_id,message)
                VALUES (%s,%s,%s) ON CONFLICT(event_key) DO NOTHING''').format(schema),('KEGIATAN_CAMERA:'+token_hash,str(uid),confirmation))
            group_message = ('\u2705 Hadir' if status=='PRESENT' else '\u274c Tidak hadir')+' | '+context['activity']+'\n'+now.strftime('%d/%m/%Y %H:%M WIB')+'\n'+tech['full_name']+' | NIK '+tech['nik']
            if note:group_message+='\nKeterangan: '+note[:500]
            if clean:group_message+='\n\U0001f4f7 Evidence kamera'+(' | terlambat '+str(late)+' menit' if late else '')
            cur.execute(sql.SQL('''INSERT INTO {}.attendance_notifications(event_key,chat_id,thread_id,message,evidence_file_path)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT(event_key) DO NOTHING''').format(schema),
                ('KEGIATAN_GROUP:'+token_hash,attendance_control.BEST_CHAT,attendance_control.BEST_THREAD,group_message,str(path) if path else None))
        return result
    except Exception:
        if created_path:
            try:created_path.unlink(missing_ok=True)
            except OSError:pass
        raise


def install():
    schema=sql.Identifier(store._schema_name())
    with store.get_connection() as conn:
        conn.execute(sql.SQL('ALTER TABLE {}.attendance_notifications ADD COLUMN IF NOT EXISTS evidence_file_path text').format(schema))
        conn.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.kegiatan_camera_sessions(
            token_hash text PRIMARY KEY,telegram_user_id bigint NOT NULL,technician_id bigint NOT NULL REFERENCES {}.technicians(id),
            activity_date date NOT NULL,issued_at timestamptz NOT NULL,expires_at timestamptz NOT NULL,
            consumed_at timestamptz,request_hash text,result jsonb)''').format(schema,schema))
        conn.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.kegiatan_camera_audit(
            id bigserial PRIMARY KEY,token_hash text NOT NULL UNIQUE,telegram_user_id bigint NOT NULL,
            technician_id bigint NOT NULL REFERENCES {}.technicians(id),activity_date date NOT NULL,
            status text NOT NULL,evidence_file_path text,metadata jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now())''').format(schema,schema))


def register(app,api):
    @app.get('/miniapp/kegiatan')
    def kegiatan_camera_page():
        response=app.make_response(render_template('kegiatan_camera.html',camera_script=(ROOT/'static'/'kegiatan_camera.js').read_text(encoding='utf-8-sig')))
        response.headers['Cache-Control']='no-store'
        response.headers['Permissions-Policy']='camera=(self), microphone=()'
        response.headers['Referrer-Policy']='no-referrer'
        return response
    @app.post('/api/kegiatan/context')
    def kegiatan_camera_context():return handle(lambda uid:context_for(uid))
    @app.post('/api/kegiatan/session')
    def kegiatan_camera_session():return handle(lambda uid:issue_session(uid))
    @app.post('/api/kegiatan/submit')
    def kegiatan_camera_submit():
        if request.content_length and request.content_length>MAX_IMAGE+100000:return jsonify(ok=False,error='Foto terlalu besar.'),413
        def operation(uid):
            photo=request.files.get('photo');raw=photo.read(MAX_IMAGE+1) if photo else None
            return submit(uid,request.form.get('token'),request.form.get('status'),request.form.get('note',''),raw,request.form.get('captured_at'))
        return handle(operation)
    def handle(operation):
        try:
            uid=current_user(api)
            if not store.is_read_enabled():return jsonify(ok=False,error='Database belum tersedia. Coba kembali.'),503
            result=operation(uid);return jsonify(ok=True,**{k:v for k,v in result.items() if k!='ok'})
        except ActivityError as exc:return jsonify(ok=False,error=str(exc)),400
        except Exception:
            app.logger.exception('Gagal memproses laporan kamera kegiatan')
            return jsonify(ok=False,error='Laporan belum tersimpan. Coba kembali; jika perlu buka ulang /kegiatan.'),503
    return {'kegiatan_camera_page','kegiatan_camera_context','kegiatan_camera_session','kegiatan_camera_submit'}


async def kegiatan_command(update,context):
    from telegram import InlineKeyboardButton,InlineKeyboardMarkup,WebAppInfo
    if not update.effective_user or not update.effective_message:return
    if not update.effective_chat or update.effective_chat.type!='private':
        await update.effective_message.reply_text('Buka /kegiatan di chat pribadi bot untuk mencatat kegiatan dan membuka kamera.');return
    try:
        data=await asyncio.to_thread(context_for,update.effective_user.id)
        base=os.getenv('WEB_PUBLIC_BASE_URL','https://sa-palangkaraya.telkomakses-borneo.id').strip().rstrip('/')
        if not base.startswith('https://'):raise ActivityError('Alamat kamera belum tersedia. Hubungi admin.')
        text=data['activity']+' · '+data['date']+'\n'+data['name']+'\nPilih Hadir / Tidak Hadir, ambil foto langsung dari kamera, lalu isi keterangan dan kirim.\nHadir ditutup 10:00 WIB. Evidence setelah 10:00 WIB tetap disimpan sebagai terlambat.'
        if data.get('owner_override'):text=data['activity']+' | '+data['date']+'\n'+data['name']+'\nMode HSA / Owner utama: akses penuh kegiatan tanpa batas jadwal. Foto kamera dan waktu aktual tetap dicatat dalam audit.'
        await update.effective_message.reply_text(text,reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('📷 Buka Kegiatan & Kamera',web_app=WebAppInfo(url=base+'/miniapp/kegiatan'))]]))
    except ActivityError as exc:await update.effective_message.reply_text(str(exc))
    except Exception:
        import logging;logging.getLogger(__name__).exception('Gagal membuka kegiatan')
        await update.effective_message.reply_text('Kegiatan belum dapat dibuka. Silakan coba kembali.')
