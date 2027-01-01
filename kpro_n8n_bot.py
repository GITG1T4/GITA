import asyncio
import base64
import csv
import io
from datetime import date
import logging
import os
import re
import time
import uuid
import zipfile
from urllib.parse import urlsplit

import requests
from telegram.ext import CommandHandler, ConversationHandler, MessageHandler, filters

CAPTCHA, OTP = 'kpro_n8n_captcha', 'kpro_n8n_otp'
KEY = 'kpro_n8n_pending'


def checked_url(value, base, callback=False):
    u, b = urlsplit(value), urlsplit(base)
    if (u.scheme != 'https' or u.netloc != b.netloc or u.username or u.password
            or u.fragment or (callback and not u.path.startswith('/webhook-waiting/'))):
        raise ValueError('Alamat bridge n8n tidak valid')
    return value


class BridgeUnavailable(ValueError):
    """Gateway temporarily unable to return an existing export."""


def post_once(url, payload, token, read_timeout=180):
    with requests.Session() as client:
        response = client.post(url, json=payload, headers={'X-KPRO-Bridge-Key': token},
                               timeout=(10, read_timeout), allow_redirects=False)
        if response.status_code in (502, 503, 504, 520, 522, 524):
            raise BridgeUnavailable(f"Gateway n8n HTTP {response.status_code}")
        if response.status_code != 200:
            raise ValueError('Bridge n8n menolak permintaan')
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError('Respons bridge tidak valid')
        return data


def create_handler(is_owner):
    def permitted(update):
        from gita.owner_topics.routes import is_personal
        return bool(is_personal(update.effective_chat)
                    and is_owner(update))

    async def finish_error(update, context):
        context.user_data.pop(KEY, None)
        await update.message.reply_text(
            '❌ Proses n8n gagal/tidak mendapat respons. Tidak ada retry otomatis. '
            'Periksa eksekusi n8n sebelum memulai lagi.')
        return ConversationHandler.END

    async def show(update, context, data):
        phase = data.get('phase')
        if phase in ('captcha', 'otp'):
            base = os.getenv('KPRO_N8N_BASE_URL', '').rstrip('/')
            callback = checked_url(str(data.get('callback_url', '')), base, True)
            expires = float(data.get('expires_at', 0)) / 1000
            if expires <= time.time() or expires > time.time() + 610:
                raise ValueError('Sesi n8n kedaluwarsa')
            context.user_data[KEY] = {'url': callback, 'expires': expires, 'phase': phase}
            if phase == 'captcha':
                raw = base64.b64decode(data.get('captcha_base64', ''), validate=True)
                if len(raw) > 1000000 or not raw.startswith(b'\x89PNG\r\n\x1a\n'):
                    raise ValueError('CAPTCHA bukan PNG valid')
                await update.message.reply_photo(
                    photo=io.BytesIO(raw),
                    caption='🔐 CAPTCHA KPRO\nBalas kode CAPTCHA saja. '
                    'Dengan mengirim CAPTCHA Anda menyetujui Terms KPRO: '
                    'https://kpro.telkom.co.id/kpro/public/terms/')
                return CAPTCHA
            await update.message.reply_text('✅ Tahap OTP siap. Balas OTP 6 digit dari bot KPRO.')
            return OTP
        context.user_data.pop(KEY, None)
        if phase == 'result' and data.get('login_success_confirmed') is True:
            await update.message.reply_text('✅ Login KPRO terverifikasi dari server n8n.')
        else:
            status = data.get('http_status')
            status = str(status) if isinstance(status, int) and 100 <= status <= 599 else 'tidak tersedia'
            reason = ('Verifikasi Endstate gagal atau timeout.' if data.get('verification_error')
                      else 'Halaman Endstate belum membuktikan sesi login aktif.')
            logging.getLogger(__name__).warning('KPRO n8n result: confirmed=false http_status=%s verification_failed=%s',
                                               status, bool(data.get('verification_error')))
            await update.message.reply_text(
                '⚠️ Login belum terkonfirmasi.\nHTTP Endstate: ' + status + '\n' + reason +
                '\nTidak ada login ulang otomatis.')
        return ConversationHandler.END

    async def start(update, context):
        if not permitted(update):
            return ConversationHandler.END
        if context.user_data.get(KEY, {}).get('expires', 0) > time.time():
            await update.message.reply_text('Sesi KPRO n8n masih menunggu input. Gunakan /batal dahulu.')
            return CAPTCHA if context.user_data[KEY]['phase'] == 'captcha' else OTP
        enabled = os.getenv('KPRO_N8N_ENABLED', 'false').lower() in ('1', 'true', 'yes')
        base = os.getenv('KPRO_N8N_BASE_URL', '').rstrip('/')
        url = os.getenv('KPRO_N8N_START_URL', '')
        token = os.getenv('KPRO_N8N_BRIDGE_TOKEN', '')
        username, password = os.getenv('KPRO_USERNAME', ''), os.getenv('KPRO_PASSWORD', '')
        if not enabled or not all((base, url, token, username, password)):
            await update.message.reply_text('Jalur KPRO n8n belum diaktifkan/dikonfigurasi.')
            return ConversationHandler.END
        try:
            checked_url(url, base)
            await update.message.reply_text('⏳ Menyiapkan CAPTCHA KPRO melalui server n8n.')
            data = await asyncio.to_thread(post_once, url,
                {'uname': username, 'passw': password}, token)
            return await show(update, context, data)
        except Exception:
            return await finish_error(update, context)

    async def receive(update, context):
        if not permitted(update):
            return ConversationHandler.END
        session = context.user_data.get(KEY)
        if not session or time.time() >= session['expires']:
            context.user_data.pop(KEY, None)
            await update.message.reply_text('Sesi habis. Tidak ada request login atau OTP yang dikirim.')
            return ConversationHandler.END
        value = (update.message.text or '').strip()
        phase = session['phase']
        pattern = r'[A-Za-z0-9]{1,32}' if phase == 'captcha' else r'\d{6}'
        if not re.fullmatch(pattern, value):
            await update.message.reply_text('Balas kode CAPTCHA saja.' if phase == 'captcha'
                                            else 'OTP harus 6 digit, termasuk nol di depan.')
            return CAPTCHA if phase == 'captcha' else OTP
        context.user_data.pop(KEY, None)
        try:
            checked_url(session['url'], os.getenv('KPRO_N8N_BASE_URL', '').rstrip('/'), True)
            payload = {'captcha': value, 'terms': 'SETUJU'} if phase == 'captcha' else {'otp': value}
            data = await asyncio.to_thread(post_once, session['url'], payload,
                                          os.getenv('KPRO_N8N_BRIDGE_TOKEN', ''))
            return await show(update, context, data)
        except Exception:
            return await finish_error(update, context)

    async def cancel(update, context):
        context.user_data.pop(KEY, None)
        await update.message.reply_text('Input KPRO n8n dibatalkan. Sesi server dibiarkan kedaluwarsa.')
        return ConversationHandler.END

    async def session_status(update, context):
        if not permitted(update):
            return ConversationHandler.END
        pending = context.user_data.get(KEY)
        state = CAPTCHA if pending and pending['phase'] == 'captcha' else OTP if pending else ConversationHandler.END
        base = os.getenv('KPRO_N8N_BASE_URL', '').rstrip('/')
        token = os.getenv('KPRO_N8N_BRIDGE_TOKEN', '')
        if not base or not token:
            await update.message.reply_text('Bridge n8n belum dikonfigurasi.')
            return state
        try:
            url = checked_url(base + '/webhook/kpro-session-status', base)
            data = await asyncio.to_thread(post_once, url, {}, token)
            if data.get('live_verified'):
                message = 'Sesi KPRO aktif dan terverifikasi dari server n8n. Tidak ada login baru.'
            elif data.get('session_present') and data.get('within_retention'):
                message = 'Sesi KPRO tersimpan, tetapi pemeriksaan langsung belum membuktikan sesi aktif. Tidak ada login otomatis.'
            elif data.get('session_present'):
                message = 'Batas penyimpanan sesi KPRO habis. Tidak ada login otomatis.'
            else:
                message = 'Belum ada sesi KPRO tersimpan. Tidak ada login yang dijalankan.'
            await update.message.reply_text(message)
        except Exception:
            await update.message.reply_text('Status sesi n8n belum dapat dibaca. Tidak ada login yang dijalankan.')
        return state

    async def endstate(update, context):
        if not permitted(update):
            return ConversationHandler.END
        pending = context.user_data.get(KEY)
        if pending:
            await update.message.reply_text('Selesaikan input CAPTCHA/OTP atau /batal dahulu.')
            return CAPTCHA if pending['phase'] == 'captcha' else OTP
        base = os.getenv('KPRO_N8N_BASE_URL', '').rstrip('/')
        token = os.getenv('KPRO_N8N_BRIDGE_TOKEN', '')
        if not base or not token:
            await update.message.reply_text('Bridge n8n belum dikonfigurasi.')
            return ConversationHandler.END
        args = context.args or []
        if len(args) not in (0, 2):
            await update.message.reply_text('Format: /kpron8nendstate [YYYY-MM-DD YYYY-MM-DD]')
            return ConversationHandler.END
        try:
            start = args[0] if args else os.getenv('KPRO_DEFAULT_DATE_START', '2026-01-01')
            end = args[1] if args else os.getenv('KPRO_DEFAULT_DATE_END', '2027-01-01')
            if date.fromisoformat(start) > date.fromisoformat(end):
                raise ValueError('date')
        except ValueError:
            await update.message.reply_text('Tanggal tidak valid atau awal melebihi akhir.')
            return ConversationHandler.END
        await update.message.reply_text('Mengunduh Excel Endstate Palangkaraya dari n8n menggunakan sesi tersimpan.')
        try:
            url = checked_url(base + '/webhook/kpro-session-status', base)
            request_id = uuid.uuid4().hex
            try:
                data = await asyncio.to_thread(post_once, url, {
                    'operation': 'endstate', 'date_start': start, 'date_end': end,
                    'request_id': request_id}, token, 540)
            except Exception:
                await update.message.reply_text('Unduhan masih diproses. Memeriksa hasil n8n tanpa mengulang query atau login.')
                deadline = time.monotonic() + 480
                while True:
                    data = await asyncio.to_thread(post_once, url, {
                        'operation': 'export_result', 'request_id': request_id}, token, 180)
                    if data.get('export_pending') is not True:
                        break
                    if time.monotonic() >= deadline:
                        raise TimeoutError('export-result')
                    await asyncio.sleep(10)
            if data.get('endstate_success') is not True:
                if not data.get('within_retention') or data.get('http_status') in (301, 302, 303, 401, 403):
                    message = 'Sesi belum tersedia atau batas penyimpanannya habis. Login melalui /kpron8nlogin sebelum mengambil Endstate.'
                else:
                    message = 'Endstate belum berhasil diverifikasi. Periksa hasil n8n; tidak ada retry atau login otomatis.'
                await update.message.reply_text(message)
                return ConversationHandler.END
            if data.get('file_base64') is not None:
                encoded = data['file_base64']
                file_format = data.get('file_format')
                if (data.get('branch') != 'PALANGKARAYA' or data.get('export_scope_verified') is not True
                        or file_format not in ('xls', 'xlsx') or not isinstance(encoded, str)
                        or len(encoded) > 134000000):
                    raise ValueError('invalid-export')
                raw = base64.b64decode(encoded, validate=True)
                prefix = raw[:4096].lower()
                valid_file = (raw.startswith(b'PK') if file_format == 'xlsx' else
                              raw.startswith(b'\xd0\xcf\x11\xe0') or b'<table' in prefix or b'<html' in prefix)
                if (not raw or len(raw) > 100000000 or len(raw) != data.get('file_size')
                        or not valid_file or b'login to your account' in prefix or b'/public/otp' in prefix):
                    raise ValueError('invalid-export')
                filename = f'kpro_endstate_palangkaraya_{start}_{end}.{file_format}'
                if len(raw) > 45000000:
                    archive = io.BytesIO()
                    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as output_zip:
                        output_zip.writestr(filename, raw)
                    raw = archive.getvalue()
                    if len(raw) > 45000000:
                        raise ValueError('telegram-file-size')
                    filename += '.zip'
                await update.message.reply_document(document=io.BytesIO(raw),
                    filename=filename,
                    caption=f'Excel Endstate Palangkaraya · {start} s/d {end}\nSumber: Total paling kanan pada baris NASIONAL; filter Branch PALANGKARAYA.')
                return ConversationHandler.END
            rows = data.get('rows')
            if (data.get('branch') != 'PALANGKARAYA' or not isinstance(rows, list)
                    or not rows or len(rows) > 10000
                    or any(not isinstance(row, list) or len(row) > 500
                           or any(not isinstance(cell, str) for cell in row) for row in rows)):
                raise ValueError('invalid-table')
            output = io.StringIO(newline='')
            writer = csv.writer(output)
            for row in rows:
                writer.writerow(["'" + cell if cell.lstrip().startswith(('=', '+', '-', '@')) else cell for cell in row])
            raw = output.getvalue().encode('utf-8-sig')
            if len(raw) > 2000000:
                raise ValueError('size')
            await update.message.reply_document(document=io.BytesIO(raw),
                filename=f'kpro_endstate_palangkaraya_{start}_{end}.csv',
                caption=f'Ringkasan Endstate Palangkaraya · {start} s/d {end}\nSumber: server n8n; sesi tanpa login baru.')
        except Exception:
            await update.message.reply_text('Pengambilan Endstate gagal atau timeout. Tidak ada retry atau login otomatis.')
        return ConversationHandler.END

    return ConversationHandler(
        entry_points=[CommandHandler('kpron8nlogin', start), CommandHandler('kpron8nstatus', session_status),
                      CommandHandler('kpron8nendstate', endstate)],
        states={CAPTCHA: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive)],
                OTP: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive)]},
        fallbacks=[CommandHandler('batal', cancel)], allow_reentry=True,
        name='kpro_n8n_login', persistent=False)
