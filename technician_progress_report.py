import asyncio
import logging
from datetime import datetime, timezone, timedelta
from html import escape
from typing import NamedTuple

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, NetworkError, RetryAfter
from work_order_reporting import unique_orders, classify_order

NOTE = "Mohon setiap teknisi memperbarui progres WO yang menjadi tanggung jawabnya melalui chat pribadi dengan bot atau tombol Update Progres pada masing-masing order."

SEND_INTERVAL_SECONDS = 3.1
FLOOD_WAIT_LIMIT = 5
REPLY_TIMEOUT_SECONDS = 30
CONNECT_RETRY_WAITS = (5, 15)
CONSECUTIVE_FAILURE_LIMIT = 3
NEVER_LEFT_THE_BOT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)

logger = logging.getLogger(__name__)


class Delivery(NamedTuple):
    confirmed: int
    total: int


def never_sent(error):
    return isinstance(error.__cause__, NEVER_LEFT_THE_BOT)


async def send_after_flood_wait(client, **message):
    flood_waits = 0
    connect_waits = iter(CONNECT_RETRY_WAITS)
    while True:
        try:
            return await client.send_message(read_timeout=REPLY_TIMEOUT_SECONDS, **message)
        except RetryAfter as error:
            if flood_waits == FLOOD_WAIT_LIMIT:
                raise
            flood_waits += 1
            wait = error.retry_after
            seconds = (wait.total_seconds() if isinstance(wait, timedelta) else wait) + 1
        except NetworkError as error:
            seconds = next(connect_waits, None) if never_sent(error) else None
            if seconds is None:
                raise
        await asyncio.sleep(seconds)


def idle_duration(value, now):
    if not value:
        return 'Waktu belum tercatat'
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone(timedelta(hours=7)))
        minutes = max(0, int((now - dt).total_seconds() // 60))
        days, rest = divmod(minutes, 1440)
        hours, minutes = divmod(rest, 60)
        return (f'{days} hari ' if days else '') + (f'{hours} jam ' if hours or days else '') + f'{minutes} menit'
    except (ValueError, TypeError):
        return 'Waktu belum tercatat'

def technician_mention(row):
    username = str(row.get('main_technician_username') or '').strip().lstrip('@')
    if username:
        return '@' + escape(username)
    chat_id = str(row.get('main_technician_chat_id') or '').strip()
    if chat_id.isdigit():
        return f'<a href="tg://user?id={chat_id}">{escape(str(row.get("main_technician_name") or "Teknisi"))}</a>'
    return escape(str(row.get('main_technician_name') or 'Teknisi belum memiliki identitas Telegram'))

def needs_update_reminder(row):
    return str(row.get("kpro_status") or "").strip().upper() in {"WAPPR", "STARTWORK"}


def stamp(value):
    if not value:
        return "Waktu status belum tercatat"
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone(timedelta(hours=7)))
        return dt.astimezone(timezone(timedelta(hours=7))).strftime('%d/%m/%Y %H:%M:%S WIB')
    except ValueError:
        return str(value)

def build_messages(rows, report_time, *, ps_by_technician=None, now=None):
    if now is None:
        try:
            now = datetime.strptime(report_time, '%d/%m/%Y %H:%M WIB').replace(tzinfo=timezone(timedelta(hours=7)))
        except ValueError:
            now = datetime.now(timezone(timedelta(hours=7)))
    ps_by_technician = ps_by_technician or {}
    groups = {}
    for row in unique_orders(rows):
        key = str(row.get('main_technician_nik') or '') if row.get('_assignment_id') else ''
        groups.setdefault(key, []).append(row)
    result = []
    for nik, items in sorted(groups.items(), key=lambda pair: (not pair[0], pair[0])):
        first = items[0]
        header = ['POSISI PEKERJAAN', report_time, '─' * 28]
        if nik:
            header += [first.get('main_technician_name') or 'NAMA BELUM TERSEDIA', 'NIK     : ' + nik,
                       'Telegram: @' + str(first['main_technician_username']).lstrip('@') if first.get('main_technician_username') else 'Telegram: Belum terdaftar']
            header += [f"PS HARI INI: {int(ps_by_technician.get(nik, 0) or 0)}"]
            partners = {r.get('partner_technician_name') or 'Solo' for r in items}
            if len(partners) == 1:
                header += ['Partner : ' + next(iter(partners))]
        else:
            header += ['BELUM ASSIGN / TEKNISI BELUM TERIDENTIFIKASI']
            partners = set()
        header = '\n'.join(header + ['─' * 28]) + '\n\n'
        footer = f"\n{'─' * 28}\nTOTAL ORDER: {len(items)}\n\n{NOTE}"
        body, buttons = '', []
        for index, row in enumerate(items, 1):
            lines = [f'ORDER {index}', str(row.get('order_code') or row.get('canonical_order_id') or row.get('order_key') or row['id']),
                     f"Produk  : {classify_order(row)}", f"Jenis   : {row.get('order_prefix') or '-'}", f"STO     : {row.get('sto2') or row.get('sto') or '-'}"]
            if len(partners) > 1:
                lines += ['Partner : ' + (row.get('partner_technician_name') or 'Solo')]
            lines += ['Status  : ' + str(row.get('assignment_status') or 'UNASSIGNED'), 'Waktu   : ' + stamp(row.get('_status_at')).replace(' ', '\n          ', 1)]
            if row.get('_assignment_id'):
                if row.get('_last_progress_at'):
                    lines += ['Tanpa progress: ' + idle_duration(row['_last_progress_at'], now), 'Sejak update terakhir teknisi']
                else:
                    lines += ['Belum progress: ' + idle_duration(row.get('_assigned_at') or row.get('_status_at'), now), 'Dihitung sejak assign']
            if row.get('_status_note'):
                lines += ['Catatan : ' + str(row['_status_note'])]
            block = '\n'.join(lines) + '\n\n'
            if body and len((header + body + block + footer).encode('utf-16-le')) // 2 > 3700:
                result.append((header + body + footer, buttons))
                body, buttons = '', []
            if len((header + block + footer).encode('utf-16-le')) // 2 > 3700:
                raise ValueError('Detail satu order melebihi batas Telegram')
            body += block
            if row.get('_assignment_id') and needs_update_reminder(row):
                buttons.append([InlineKeyboardButton(f'📝 Update Progres · Order {index}', callback_data=f"wo:menu:{row['_assignment_id']}"), InlineKeyboardButton(f'🔄 Reassign · Order {index}', callback_data=f"wo:reassign:{row['_assignment_id']}")])
        result.append((header + body + footer, buttons))
    return [(text if buttons else text.removesuffix('\n\n' + NOTE), buttons) for text, buttons in result]

async def send_grouped_report(client, chat_id, rows, *, report_time, store, message_kwargs=None):
    message_kwargs = message_kwargs or {}
    today_ps_rows = await asyncio.to_thread(store.fetch_work_order_ps_by_technician)
    ps_by_technician = {
        str(item.get('technician_nik') or '').strip(): int(item.get('ps') or 0)
        for item in today_ps_rows
        if str(item.get('technician_nik') or '').strip()
    }
    enriched = []
    for original in unique_orders(rows):
        row = dict(original)
        detail = await asyncio.to_thread(store.get_work_order_detail, int(row['id'])) or {}
        active = detail.get('active_assignment') or {}
        assignment = await asyncio.to_thread(store.get_work_order_assignment, int(active['id'])) if active else None
        if assignment:
            row.update({k: v for k, v in assignment.items() if k.startswith(('main_technician_', 'partner_technician_'))})
            row['_assignment_id'] = assignment['id']
            row['assignment_status'] = assignment.get('status') or row.get('assignment_status')
            updates = [u for u in detail.get('updates', []) if u.get('assignment_id') == assignment['id']]
            updates.sort(key=lambda u: str(u.get('created_at') or ''), reverse=True)
            latest = updates[0] if updates else {}
            row['_status_at'] = latest.get('created_at') or assignment.get('created_at')
            row['_status_note'] = latest.get('note')
            technician_ids = {int(assignment[k]) for k in ('main_technician_id','partner_technician_id') if assignment.get(k)}
            progress = [u for u in updates if u.get('telegram_chat_id') and u.get('technician_id') in technician_ids]
            row['_last_progress_at'] = progress[0].get('created_at') if progress else None
            row['_assigned_at'] = assignment.get('created_at')
        else:
            row.update(assignment_status='UNASSIGNED', main_technician_nik=None, _assignment_id=None)
        enriched.append(row)
    messages = build_messages(enriched, report_time, ps_by_technician=ps_by_technician)
    confirmed = failures_in_a_row = 0
    for number, (text, buttons) in enumerate(messages, 1):
        nik = next((line.split(':',1)[1].strip() for line in text.splitlines() if line.startswith('NIK     :')), '')
        technician = next((r for r in enriched if str(r.get('main_technician_nik') or '') == nik and nik), None)
        mention = '\n\n👷 Teknisi: ' + technician_mention(technician) if technician else ''
        try:
            await send_after_flood_wait(client, chat_id=chat_id, text='<pre>' + escape(text.removesuffix('\n\n' + NOTE)) + '</pre>' + mention + ('\n\n' + escape(NOTE) if buttons else ''), parse_mode='HTML',
                                      reply_markup=InlineKeyboardMarkup(buttons) if buttons else None,
                                      **message_kwargs)
            confirmed += 1
            failures_in_a_row = 0
        except BadRequest:
            raise
        except NetworkError as error:
            failures_in_a_row += 1
            logger.warning("Laporan progres WO pesan %s dari %s %s (%s)", number, len(messages),
                           "tidak terkirim" if never_sent(error) else "belum pasti terkirim",
                           type(error.__cause__ or error).__name__)
            if failures_in_a_row == CONSECUTIVE_FAILURE_LIMIT:
                logger.error("Laporan progres WO dihentikan di pesan %s dari %s: Telegram tidak bisa dihubungi", number, len(messages))
                break
        await asyncio.sleep(SEND_INTERVAL_SECONDS)
    return Delivery(confirmed, len(messages))
