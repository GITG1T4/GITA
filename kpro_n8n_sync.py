import asyncio
import base64
from datetime import date
import os
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
import tempfile
import time
import uuid

from requests.exceptions import ConnectionError, Timeout
from kpro_n8n_bot import BridgeUnavailable, checked_url, post_once

SYNC_LOCK = asyncio.Lock()


EXPORT_RETRY_WINDOW_SECONDS = 600


class KproSessionExpired(RuntimeError):
    pass


class ExportCountMismatch(ValueError):
    pass


def session_needs_login(data):
    return (data.get('http_status') in (301, 302, 303, 401, 403)
            or (data.get('http_status') == 200 and data.get('live_verified') is False
                and not data.get('verification_error')))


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
    deadline = time.monotonic() + 1200
    try:
        data = await asyncio.to_thread(post_once, url, {
            'operation': 'endstate', 'date_start': start, 'date_end': end,
            'request_id': request_id}, token, 540)
    except Exception:
        data = {'export_pending': True}
    # Only read the same result. Never resubmit an export or start a login.
    failures = 0
    while data.get('export_pending') is True:
        remaining = deadline - time.monotonic()
        if remaining <= 10:
            raise TimeoutError('Hasil unduhan n8n belum tersedia')
        try:
            data = await asyncio.to_thread(post_once, url, {
                'operation': 'export_result', 'request_id': request_id}, token, min(180, remaining - 10))
            failures = 0
        except (Timeout, ConnectionError, BridgeUnavailable):
            failures += 1
            if failures >= 4:
                raise
        if data.get('export_pending') is True:
            await asyncio.sleep(min(60, 10 * 2**failures))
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


def audit_export(values, started, start, end):
    """Return aggregate evidence only. Never log customer fields or order IDs."""
    columns = {str(v).strip().upper().replace("_", "").replace(" ", ""): i
               for i, v in enumerate(values[0])}
    required = ("NO", "WONUM", "DATECREATED", "DISTRICTTIF")
    if not all(k in columns for k in required):
        return {"schema_known": False}
    indexes = [columns[k] for k in required]
    seen = set()
    seq = set()
    wrong_area = invalid = late = 0
    latest = None
    for row in values[1:]:
        number, wo, created, area = (str(row[i] or "").strip() if i < len(row) else "" for i in indexes)
        if wo:
            seen.add(wo.upper())
        if number.isdecimal() and len(number) < 10 and 0 < int(number) < len(values):
            seq.add(int(number))
        wrong_area += area.upper() != "PALANGKARAYA"
        try:
            at = datetime.fromisoformat(created)
            if at.tzinfo:
                at = at.astimezone(timezone(timedelta(hours=7))).replace(tzinfo=None)
            invalid += not (start <= at.date().isoformat() <= end)
            late += at > started
            latest = max(latest, at) if latest else at
        except ValueError:
            invalid += 1
    return dict(unique_wo=len(seen),sequence=len(seq),other_area=wrong_area,
                invalid_dates=invalid,created_after_request=late,latest=str(latest))


async def sync_snapshot(start, end, *, load_values, persist, cycle_id='', upstream_status=''):
    if SYNC_LOCK.locked():
        raise RuntimeError('Sinkronisasi KPRO n8n sebelumnya masih berjalan')
    async with SYNC_LOCK:
        began = time.monotonic()
        options = dict(load_values=load_values, persist=persist, cycle_id=cycle_id, upstream_status=upstream_status)
        try:
            return await _sync_export(start, end, **options)
        except ExportCountMismatch:
            if time.monotonic() - began > EXPORT_RETRY_WINDOW_SECONDS:
                raise
            logging.getLogger(__name__).warning("KPRO: jumlah baris berbeda, ekspor diambil ulang satu kali")
        return await _sync_export(start, end, **options)


async def _sync_export(start, end, *, load_values, persist, cycle_id, upstream_status):
    started = datetime.now(timezone(timedelta(hours=7))).replace(tzinfo=None)
    raw, fmt, metadata = await download_export(start, end)
    with tempfile.TemporaryDirectory(prefix='kpro-n8n-') as directory:
        path = Path(directory) / ('endstate.' + fmt)
        await asyncio.to_thread(path.write_bytes, raw)
        file_size = len(raw)
        del raw
        metadata.pop("file_base64", None)
        values = await asyncio.to_thread(load_values, path)
        if len(values) < 2:
            raise ValueError('Ekspor KPRO tidak memiliki detail order')
        headers = {str(cell).strip().upper().replace(' ', '').replace('_', '') for cell in values[0]}
        if not headers.intersection({'WONUM', 'WORKORDER', 'ORDERID', 'AO'}):
            raise ValueError('Header detail order KPRO tidak dikenali')
        total = metadata.get('total_orders')
        if isinstance(total, int) and total > 0 and len(values) - 1 != total:
            evidence = await asyncio.to_thread(audit_export, values, started, start, end)
            logging.getLogger(__name__).warning("KPRO_EXPORT_AUDIT total=%s rows=%s %s", total, len(values)-1, evidence)
            raise ExportCountMismatch('Jumlah detail KPRO berbeda dari total ekspor: excel=%s, total_n8n=%s, scope=PALANGKARAYA' % (len(values) - 1, total))
        filters = {
            'territory': 'TIF', 'area': 'AREA 4', 'regional': 'KALIMANTAN',
            'branch': 'PALANGKARAYA', 'mode': 'ALL', 'date_start': start,
            'date_end': end, 'transaksi': 'ALL', 'product': 'ALL',
            'reseller': 'ALL', 'tbg': 'ALL', 'homepassid': 'ALL',
            'sync_cycle_id': cycle_id, 'upstream_bima_status': upstream_status,
        }
        result = await asyncio.to_thread(persist, integration='KPRO', command='KPRO_ENDSTATE',
            values=values, filters=filters, source='kpro_download',
            detail='Excel melalui server n8n; sesi tersimpan', sync_targets=['PostgreSQL'])
        if (not result.get('enabled') or result.get('error')
                or result.get('validation_status') == 'INVALID'
                or result.get('rows_written') != len(values) - 1):
            raise RuntimeError('Snapshot KPRO belum tersimpan lengkap ke PostgreSQL')
        return {**result, 'sync_cycle_id': cycle_id, 'upstream_bima_status': upstream_status,
                'file_size': file_size, 'date_start': start, 'date_end': end}
