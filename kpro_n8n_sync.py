"""Download an existing n8n session's Excel and persist the validated snapshot.

No login, CAPTCHA, OTP, query retry, or Telegram polling is performed here.
"""
import asyncio
import base64
import json
from datetime import date
import os
from pathlib import Path
import tempfile
import time
import uuid

from kpro_n8n_bot import checked_url, post_once

SYNC_LOCK = asyncio.Lock()
ALERT_LOCK = asyncio.Lock()
ALERT_PATH = Path(__file__).resolve().parent / 'run' / 'kpro_n8n_session_alert.json'


class KproSessionExpired(RuntimeError):
    pass


def session_needs_login(data):
    # Session lifetime belongs to KPRO; local retention is not expiry evidence.
    return (data.get('http_status') in (301, 302, 303, 401, 403)
            or (data.get('http_status') == 200 and data.get('live_verified') is False
                and not data.get('verification_error')))


async def check_session():
    base = os.getenv('KPRO_N8N_BASE_URL', '').rstrip('/')
    token = os.getenv('KPRO_N8N_BRIDGE_TOKEN', '')
    if not enabled() or not base or not token:
        raise RuntimeError('Bridge KPRO n8n belum dikonfigurasi')
    return await asyncio.to_thread(post_once,
        checked_url(base + '/webhook/kpro-session-status', base),
        {'operation': 'status'}, token, 180)


def _read_alert():
    try:
        return json.loads(ALERT_PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def _write_alert(value):
    ALERT_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = ALERT_PATH.with_suffix('.tmp')
    temporary.write_text(json.dumps(value), encoding='utf-8')
    temporary.replace(ALERT_PATH)


async def clear_session_alert():
    async with ALERT_LOCK:
        if _read_alert().get('notified'):
            _write_alert({'notified': False})


async def notify_session_expired(telegram_bot, owner_chat_id):
    recipients = list(dict.fromkeys(str(value).strip() for value in (owner_chat_id if isinstance(owner_chat_id, (tuple, list)) else [owner_chat_id]) if value))
    if not recipients:
        return False
    async with ALERT_LOCK:
        state = _read_alert()
        sent = set(state.get('recipient_ids') or [])
        # Older alerts were sent only to the primary owner.
        if state.get('notified') and 'recipient_ids' not in state:
            sent.add(recipients[0])
        delivered = False
        for chat_id in recipients:
            if chat_id in sent:
                continue
            try:
                await telegram_bot.send_message(chat_id=chat_id, text=(
                    '⚠️ Sesi KPRO n8n sudah tidak aktif. Perlu login ulang.\n'
                    'Jalankan /kpron8nlogin di chat private bot SA, lalu isi CAPTCHA dan OTP.\n'
                    'Data KPRO terakhir tetap tersimpan; tidak ada login otomatis.'))
            except Exception:
                import logging
                logging.getLogger(__name__).exception('Notifikasi sesi KPRO gagal untuk operator %s', chat_id)
                continue
            sent.add(chat_id)
            delivered = True
            _write_alert({'notified': True, 'sent_at': time.time(), 'recipient_ids': sorted(sent)})
        return delivered


def enabled():
    return os.getenv('KPRO_N8N_ENABLED', 'false').lower() in ('1', 'true', 'yes')


async def download_export(start, end):
    if not enabled():
        raise RuntimeError('KPRO n8n belum aktif')
    if date.fromisoformat(start) > date.fromisoformat(end):
        raise ValueError('Rentang tanggal KPRO tidak valid')
    base = os.getenv('KPRO_N8N_BASE_URL', '').rstrip('/')
    token = os.getenv('KPRO_N8N_BRIDGE_TOKEN', '')
    if not base or not token:
        raise RuntimeError('Konfigurasi bridge KPRO n8n belum lengkap')
    url = checked_url(base + '/webhook/kpro-session-status', base)
    request_id = uuid.uuid4().hex
    try:
        data = await asyncio.to_thread(post_once, url, {
            'operation': 'endstate', 'date_start': start, 'date_end': end,
            'request_id': request_id}, token, 540)
    except Exception:
        # A gateway timeout does not cancel n8n. Read the same result only.
        deadline = time.monotonic() + 480
        while True:
            data = await asyncio.to_thread(post_once, url, {
                'operation': 'export_result', 'request_id': request_id}, token, 180)
            if data.get('export_pending') is not True:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError('Hasil unduhan n8n belum tersedia')
            await asyncio.sleep(10)
    if data.get('endstate_success') is not True:
        if session_needs_login(data):
            raise KproSessionExpired('Sesi KPRO n8n tidak aktif; perlu login ulang')
        raise RuntimeError('Endstate n8n belum terverifikasi: http=%s, response_http=%s, verification_error=%s' % (data.get('http_status'), data.get('response_http_status'), str(data.get('verification_error') or 'tidak tersedia')[:160]))
    encoded = data.get('file_base64')
    fmt = data.get('file_format')
    if (data.get('branch') != 'PALANGKARAYA'
            or data.get('export_scope_verified') is not True
            or data.get('date_start') != start or data.get('date_end') != end
            or fmt not in ('xls', 'xlsx') or not isinstance(encoded, str)
            or len(encoded) > 134000000):
        raise ValueError('Cakupan atau format ekspor KPRO tidak valid')
    raw = base64.b64decode(encoded, validate=True)
    prefix = raw[:4096].lower()
    valid = (raw.startswith(b'PK') if fmt == 'xlsx' else
             raw.startswith(b'\xd0\xcf\x11\xe0') or b'<table' in prefix or b'<html' in prefix)
    if (not raw or len(raw) > 100000000 or len(raw) != data.get('file_size')
            or not valid or b'login to your account' in prefix or b'/public/otp' in prefix):
        raise ValueError('Isi ekspor KPRO tidak valid')
    return raw, fmt, data


async def sync_snapshot(start, end, *, load_values, persist, cycle_id='', upstream_status=''):
    if SYNC_LOCK.locked():
        raise RuntimeError('Sinkronisasi KPRO n8n sebelumnya masih berjalan')
    async with SYNC_LOCK:
        raw, fmt, metadata = await download_export(start, end)
        with tempfile.TemporaryDirectory(prefix='kpro-n8n-') as directory:
            path = Path(directory) / ('endstate.' + fmt)
            await asyncio.to_thread(path.write_bytes, raw)
            values = await asyncio.to_thread(load_values, path)
            if len(values) < 2:
                raise ValueError('Ekspor KPRO tidak memiliki detail order')
            headers = {str(cell).strip().upper().replace(' ', '').replace('_', '') for cell in values[0]}
            if not headers.intersection({'WONUM', 'WORKORDER', 'ORDERID', 'AO'}):
                raise ValueError('Header detail order KPRO tidak dikenali')
            total = metadata.get('total_orders')
            if isinstance(total, int) and total > 0 and len(values) - 1 != total:
                raise ValueError('Jumlah detail KPRO berbeda dari total ekspor: excel=%s, total_n8n=%s, scope=PALANGKARAYA' % (len(values) - 1, total))
            filters = {
                'territory': 'TIF', 'area': 'AREA 4', 'regional': 'KALIMANTAN',
                'branch': 'PALANGKARAYA', 'mode': 'ALL', 'date_start': start,
                'date_end': end, 'transaksi': 'ALL', 'product': 'ALL',
                'reseller': 'ALL', 'tbg': 'ALL', 'homepassid': 'ALL',
                'sync_cycle_id': cycle_id, 'upstream_bima_status': upstream_status,
            }
            result = await asyncio.to_thread(persist, integration='KPRO', command='KPRO_ENDSTATE',
                values=values, filters=filters, source='kpro_download',
                detail='Excel melalui server n8n; sesi tersimpan', sync_targets=['PostgreSQL ArenHost'])
            if (not result.get('enabled') or result.get('error')
                    or result.get('validation_status') == 'INVALID'
                    or result.get('rows_written') != len(values) - 1):
                raise RuntimeError('Snapshot KPRO belum tersimpan lengkap ke PostgreSQL')
            return {**result, 'sync_cycle_id': cycle_id, 'upstream_bima_status': upstream_status,
                    'file_size': len(raw), 'date_start': start, 'date_end': end}
