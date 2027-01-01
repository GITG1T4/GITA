import asyncio
import logging
from html import escape
from urllib.parse import urlencode
import time

import gspread
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from gita.owner_topics.routes import is_personal
from gita.owner_topics.telegram_bot import PERSONAL
from .technician_orders import Order, coordinates, distance_meters, open_orders
from .tsel import SA_BY_STO, number

WORKBOOK = '1Pl_vPfurdev38I6gOey251DQrbkuGHoJSrNSIKIjBw8'
PAGE_SIZE = 3
logger = logging.getLogger(__name__)
LOCATION_KEY = 'ont_location_request'
NEARBY_RADIUS_METERS = 3000
PREMIUM_MIN_MBPS = 200


PRIORITY_AREAS = {
    'PRIO': ('Branch', None),
    'PRIOPLK': ('SA Palangkaraya', 'Palangkaraya'),
    'PRIOMTW': ('SA Muara Teweh', 'Muara Teweh'),
}


def recommended_ont(required, speed):
    if required:
        return f'{required} (data Telkomsel)'
    if not speed:
        return ''
    return ('Premium' if int(speed) >= PREMIUM_MIN_MBPS else 'Dual Band') + ' (perkiraan dari paket)'


def read_open_orders(credentials, *, include_closed=False):
    client = gspread.service_account(filename=str(credentials), scopes=['https://www.googleapis.com/auth/spreadsheets.readonly'])
    client.set_timeout(20)
    book = client.open_by_key(WORKBOOK)
    branch_data, snapshot_data, master_ids, master_required = book.values_batch_get(
        ["'DATA BRANCH'!A5:R", "'TSEL IMPORT SNAPSHOT'!A6:W",
         "'MASTER ALL SOURCES'!A2:A", "'MASTER ALL SOURCES'!AC2:AC"],
        params={'valueRenderOption': 'FORMATTED_VALUE'},
    )['valueRanges']
    snapshot = {}
    for row in snapshot_data.get('values', []):
        if row and row[0]:
            key = number(row[0])
            if key in snapshot:
                raise ValueError('Duplicate ONT snapshot key')
            snapshot[key] = row + [''] * (23 - len(row))
    required_types = {
        number(row[0]): str(result[0]).strip()
        for row, result in zip(master_ids.get('values', []), master_required.get('values', []))
        if row and row[0] and result and result[0]
    }
    header, *branch_rows = branch_data.get('values', []) or [[]]
    has_speed = len(header) > 17 and header[17] == 'Paket Mbps'
    orders = []
    seen = set()
    for row in branch_rows:
        if not row or not row[0]:
            continue
        key, sto, status = number(row[0]), str(row[2]).strip().upper(), str(row[3]).strip().upper()
        if key in seen or sto not in SA_BY_STO:
            raise ValueError('Invalid ONT master')
        seen.add(key)
        if include_closed or status == 'OPEN':
            detail = snapshot.get(key, [''] * 23)
            point = str(detail[8]).split(',')
            speed = str(row[17]).strip() if has_speed and len(row) > 17 else ''
            speed = next((value for value in (speed, str(detail[9]).strip()) if value.isdecimal() and int(value)), '')
            orders.append(Order(key, sto, status, insera=str(detail[18]), contact=str(detail[4]),
                                note=' · '.join(dict.fromkeys(str(v).strip() for v in detail[13:15] if v)),
                                address=str(detail[6]), coordinates=coordinates(*point) if len(point) == 2 else None,
                                replacement_type=recommended_ont(required_types.get(key, ''), speed),
                                old_type=str(detail[10]), old_serial=str(row[6]) if len(row) > 6 else '',
                                speed_mbps=speed, ticket_dsc=str(detail[19]), tactical_ticket=str(row[5]) if len(row) > 5 else '',
                                new_serial=str(row[7]) if len(row) > 7 else '',
                                calling_result=str(detail[22]).strip()))
    return orders


def order_block(order, distance="—"):
    fields = (
        ('No Internet', order.no_internet), ('STO', order.sto), ('Status', order.status),
        ('Jarak', distance), ('Kecepatan', f'{order.speed_mbps} Mbps' if order.speed_mbps else ''),
        ('ONT pengganti', order.replacement_type), ('Tipe ONT lama', order.old_type),
        ('SN lama', order.old_serial), ('SN baru', order.new_serial), ('CP', order.contact), ('Tiket Insera', order.insera),
        ('Tiket DSC', order.ticket_dsc), ('Tiket Tactical', order.tactical_ticket),
        ('Alamat', order.address), ('Hasil calling', order.calling_result), ('Catatan TSEL', order.note),
    )
    body = '\n'.join(f'{label:<14} {value[:200] or "—"}' for label, value in fields)
    lines = ['<pre>' + escape(body) + '</pre>']
    if order.coordinates:
        destination = ','.join(map(str, order.coordinates))
        link = 'https://www.google.com/maps/dir/?' + urlencode(
            {'api': 1, 'destination': destination, 'travelmode': 'walking'})
        lines.append(f'<a href="{escape(link, quote=True)}">Buka rute jalan kaki</a>')
    return '\n'.join(lines)


def render(orders, page, origin, sto=None):
    if sto is None:
        selected = open_orders(orders, None, origin, radius_meters=NEARBY_RADIUS_METERS)
        scope = 'ONT OPEN · Lintas STO · radius 3 km garis lurus'
    else:
        if sto in PRIORITY_AREAS:
            label, service_area = PRIORITY_AREAS[sto]
            matching = [order for order in orders if order.status in {'OPEN', 'ASSIGN'}
                        and order.calling_result.casefold() in {'berminat', 'menunggu keputusan'}
                        and (service_area is None or SA_BY_STO.get(order.sto) == service_area)]
        elif sto == 'ALL':
            matching = orders
        else:
            matching = [order for order, _ in open_orders(orders, sto)]
        selected = [(order, distance_meters(origin, order.coordinates) if origin and order.coordinates else None)
                    for order in matching]
        selected.sort(key=lambda item: (item[1] is None, item[1] or 0, item[0].no_internet))
        scope = {'ALL': 'Replacement ONT · Semua status'}.get(sto, f'ONT OPEN · STO {sto}')
        if sto in PRIORITY_AREAS:
            scope = f'Replacement ONT · Prioritas · {label}'
    total = len(selected)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    if page > pages:
        return f'Halaman tersedia 1–{pages}.', None
    lines = [f'{scope} · {total} WO · Halaman {page}/{pages}']
    if not selected:
        lines.append('Tidak ada WO yang cocok.')
    for order, meters in selected[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]:
        distance = '—' if meters is None else (f'{meters:.0f} m' if meters < 1000 else f'{meters / 1000:.1f} km')
        lines.append(order_block(order, distance))
    buttons = []
    callback_scope = sto.lower() if sto in {'ALL', *PRIORITY_AREAS} else (sto or 'NEAR')
    if page > 1:
        data = f'replace-page:{page - 1}:{callback_scope}'
        buttons.append(InlineKeyboardButton('Back', callback_data=data))
    if page < pages:
        data = f'replace-page:{page + 1}:{callback_scope}'
        buttons.append(InlineKeyboardButton('Next', callback_data=data))
    markup = InlineKeyboardMarkup([buttons]) if buttons else None
    return '\n'.join(lines), markup


def register_technician_ont(app, credentials, is_authorized):
    private = PERSONAL

    async def reply_list(message, page, origin, sto=None, remove_keyboard=False):
        try:
            orders = await asyncio.to_thread(read_open_orders, credentials, include_closed=sto in {'ALL', *PRIORITY_AREAS})
            reply, markup = render(orders, page, origin, sto)
        except Exception:
            reply, markup = 'Daftar ONT belum bisa dibaca dari Google Sheet. Coba lagi beberapa saat.', None
        if remove_keyboard:
            await message.reply_text('Lokasi diterima.', reply_markup=ReplyKeyboardRemove())
        await message.reply_text(reply, reply_markup=markup, parse_mode='HTML',
                                 disable_web_page_preview=True, protect_content=False)
        raise ApplicationHandlerStop

    async def command(update, context):
        message = update.effective_message
        if not await asyncio.to_thread(is_authorized, update.effective_user.id):
            await message.reply_text('Daftar ONT hanya tersedia untuk teknisi terdaftar.')
            raise ApplicationHandlerStop
        command_name = message.text.split()[0].split('@')[0].lower()
        sto = command_name.removeprefix('/replace').upper() or None
        if sto == 'PRIO':
            buttons = [[InlineKeyboardButton(label, callback_data=f'replace-page:1:{scope.lower()}')]
                       for scope, (label, _) in PRIORITY_AREAS.items()]
            await message.reply_text('Pilih cakupan WO prioritas.', reply_markup=InlineKeyboardMarkup(buttons))
            raise ApplicationHandlerStop
        saved = context.user_data.get('ont_recent_location')
        origin = saved[0] if saved and saved[1] >= time.monotonic() else None
        if sto or origin is not None:
            await reply_list(message, 1, origin, sto)
        if message.chat.type != 'private':
            if not sto and origin is None:
                await message.reply_text('Di grup, pilih STO, misalnya /replaceplk. Daftar berdasarkan lokasi tersedia di chat pribadi bot.')
            raise ApplicationHandlerStop
        context.user_data[LOCATION_KEY] = (time.monotonic() + 300, sto)
        keyboard = ReplyKeyboardMarkup([[KeyboardButton('Pakai lokasi saya', request_location=True)]],
                                       resize_keyboard=True, one_time_keyboard=True)
        scope = f'STO {sto}' if sto else 'lintas STO'
        await message.reply_text(f'Bagikan lokasi untuk melihat WO OPEN dalam radius 3 km garis lurus, {scope}.',
                                 reply_markup=keyboard)
        raise ApplicationHandlerStop

    async def location(update, context):
        request = context.user_data.pop(LOCATION_KEY, None)
        if request is None:
            return
        message = update.effective_message
        expires, sto = request
        point = coordinates(message.location.latitude, message.location.longitude)
        if expires < time.monotonic() or point is None:
            await message.reply_text(f'Lokasi belum bisa dipakai. Jalankan /replace lagi.',
                                     reply_markup=ReplyKeyboardRemove())
            raise ApplicationHandlerStop
        if not await asyncio.to_thread(is_authorized, update.effective_user.id):
            await message.reply_text('Akses daftar ONT tidak tersedia.', reply_markup=ReplyKeyboardRemove())
            raise ApplicationHandlerStop
        context.user_data['ont_recent_location'] = point, time.monotonic() + 900
        await reply_list(message, 1, point, sto, remove_keyboard=True)

    async def search(update, context):
        message = update.effective_message
        if not await asyncio.to_thread(is_authorized, update.effective_user.id):
            await message.reply_text('Daftar ONT hanya tersedia untuk teknisi terdaftar.')
            raise ApplicationHandlerStop
        if len(context.args) != 1 or not (3 <= len(context.args[0]) <= 48):
            await message.reply_text('Contoh /ontcari 162400000001. Bisa juga pakai tiket Insera, DSC, Tactical, atau SN lama/baru.')
            raise ApplicationHandlerStop
        key = context.args[0].casefold()
        try:
            orders = await asyncio.to_thread(read_open_orders, credentials, include_closed=True)
        except Exception:
            await message.reply_text('Daftar Replacement ONT belum bisa dibaca. Coba lagi beberapa saat.')
            raise ApplicationHandlerStop
        found = [o for o in orders if key in {v.strip().casefold() for v in
                 (o.no_internet, o.insera, o.ticket_dsc, o.tactical_ticket, o.old_serial, o.new_serial) if v.strip()}]
        if not found:
            text = 'Data tidak ditemukan di daftar Replacement ONT.'
        elif len(found) > PAGE_SIZE:
            text = f'Ada {len(found)} WO cocok. Gunakan No. Internet untuk membuka satu WO.'
        else:
            text = 'Terdaftar di Replacement ONT\n' + '\n'.join(map(order_block, found))
        await message.reply_text(text, parse_mode='HTML', disable_web_page_preview=True, protect_content=False)
        raise ApplicationHandlerStop

    async def next_page(update, context):
        query = update.callback_query
        if query.message is None or not is_personal(query.message.chat) or not await asyncio.to_thread(is_authorized, query.from_user.id):
            await query.answer('Akses daftar ONT tidak tersedia.', show_alert=True)
            raise ApplicationHandlerStop
        _, page_text, *scope = query.data.split(':')
        page = int(page_text)
        sto = scope[0].upper() if scope and scope[0].upper() in {*SA_BY_STO, 'ALL', *PRIORITY_AREAS} else None
        saved = context.user_data.get('ont_recent_location')
        origin = saved[0] if saved and saved[1] >= time.monotonic() else None
        if sto is None and origin is None:
            await query.answer(f'Lokasi kedaluwarsa. Jalankan /replace lagi.', show_alert=True)
            raise ApplicationHandlerStop
        await query.answer()
        try:
            orders = await asyncio.to_thread(read_open_orders, credentials, include_closed=sto in {'ALL', *PRIORITY_AREAS})
            body, markup = render(orders, page, origin, sto)
        except Exception:
            await query.message.reply_text('Daftar ONT belum bisa dibaca. Coba tekan Next lagi.')
            raise ApplicationHandlerStop
        await query.edit_message_text(body, reply_markup=markup, parse_mode='HTML',
                                      disable_web_page_preview=True)
        raise ApplicationHandlerStop

    app.add_handler(CommandHandler(['replace', 'replaceall', 'replaceprio', *(f'replace{sto.lower()}' for sto in SA_BY_STO)], command, filters=private), group=-12)
    app.add_handler(CommandHandler('ontcari', search, filters=private), group=-12)
    app.add_handler(MessageHandler(private & filters.LOCATION, location), group=-12)
    app.add_handler(CallbackQueryHandler(next_page, pattern=r"^replace-page:[1-9][0-9]{0,3}(?::(?:[A-Z]{3}|all|prio(?:plk|mtw)?))?$"), group=-12)
    try:
        from gita.technician_progress.bot_menu import register_from_settings
        register_from_settings(app, credentials, read_open_orders)
    except Exception as error:
        logger.warning('ONT order menu registration failed: %s', type(error).__name__)
