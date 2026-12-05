import asyncio
from collections import Counter

import gspread
from telegram.ext import ApplicationHandlerStop, CommandHandler

from .tsel import SA_BY_STO, number

WORKBOOK = '1Pl_vPfurdev38I6gOey251DQrbkuGHoJSrNSIKIjBw8'
PAGE_SIZE = 15
ACTIVE = {'open', 'assign'}
SUCCESS = {'complete', 'close'}
HANDLED = SUCCESS | {'kendala'}
CALLS = {
    'Berminat': 'berminat', 'Tidak Berminat': 'tidakminat',
    'Belum Berhasil Dihubungi': 'callulang', 'Menunggu Keputusan': 'menunggu',
    'Perlu Validasi': 'validasi',
}
LABELS = {
    'ditangani': 'Sudah ditangani', 'belum': 'Belum ditangani',
    'berhasil': 'Berhasil', 'kendala': 'Kendala', 'sudahcall': 'Sudah diproses calling (semua WO)',
    'aktifcall': 'Sudah diproses calling (WO aktif)',
    'belumcall': 'Belum diproses calling (WO aktif)', 'berminat': 'Berminat',
    'tidakminat': 'Tidak berminat', 'callulang': 'Perlu call ulang',
    'menunggu': 'Menunggu keputusan', 'validasi': 'Hasil perlu validasi',
}
AREAS = {'plk-sa': 'Palangkaraya', 'mtw-sa': 'Muara Teweh'}


def read_orders(credentials):
    client = gspread.service_account(filename=str(credentials), scopes=['https://www.googleapis.com/auth/spreadsheets.readonly'])
    client.set_timeout(20)
    book = client.open_by_key(WORKBOOK)
    values = book.values_batch_get(["'DATA BRANCH'!A6:D5005", "'TSEL IMPORT SNAPSHOT'!A6:A961",
                                   "'TSEL IMPORT SNAPSHOT'!W6:W961"])['valueRanges']
    master, references, results = (r.get('values', []) for r in values)
    calling = {}
    for index, row in enumerate(references):
        if not row or not row[0]:
            continue
        key = number(row[0])
        if key in calling:
            raise ValueError('ONT_CALL_DUPLICATE')
        value = results[index] if index < len(results) else []
        calling[key] = str(value[0]).strip() if value else ''
    output = []
    seen = set()
    for row in master:
        if not row or not row[0]:
            continue
        key, area, sto, status = number(row[0]), *row[1:4]
        if key in seen or SA_BY_STO.get(sto) != area or status not in ACTIVE | HANDLED:
            raise ValueError('ONT_MASTER_INVALID')
        seen.add(key)
        result = calling.get(key, '')
        if result and result not in CALLS:
            result = 'Perlu Validasi'
        output.append((key, area, sto, status, result))
    if not output or set(calling) != seen:
        raise ValueError('ONT_CALL_MASTER_DRIFT')
    return output


def categories(order):
    status, result = order[3:]
    tags = ['ditangani' if status in HANDLED else 'belum']
    if status in HANDLED:
        tags.append('berhasil' if status in SUCCESS else 'kendala')
    if result:
        tags.extend(('sudahcall', CALLS[result]))
        if status in ACTIVE:
            tags.append('aktifcall')
    elif status in ACTIVE:
        tags.append('belumcall')
    return tags


def render(orders, category='', scope='branch', page=1):
    scoped = [order for order in orders if scope == 'branch' or AREAS.get(scope) == order[1]
              or scope.upper() == order[2]]
    label = 'Branch Palangkaraya' if scope == 'branch' else AREAS.get(scope, f'STO {scope.upper()}')
    header = f'ONT · {label} · {len(scoped)} WO'
    if not category:
        counts = Counter(tag for order in scoped for tag in categories(order))
        return '\n'.join([header, '', 'Pekerjaan',
                          *[f'{LABELS[k]}: {counts[k]} · /ontlist {k}' for k in list(LABELS)[:4]],
                          '', 'Calling', *[f'{LABELS[k]}: {counts[k]} · /ontlist {k}' for k in list(LABELS)[4:]],
                          '', 'Filter: /ontlist belum KKN atau /ontlist sudahcall mtw-sa 2'])
    selected = sorted((order for order in scoped if category in categories(order)), key=lambda r: (r[1], r[2], r[0]))
    pages = max(1, (len(selected) + PAGE_SIZE - 1) // PAGE_SIZE)
    if page > pages:
        return f'{LABELS[category]} · {label} · Halaman tersedia 1–{pages}.'
    lines = [header, f'{LABELS[category]} · {len(selected)} WO · Halaman {page}/{pages}', '']
    for key, _, sto, status, result in selected[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]:
        lines.append(f'{key} · {sto} · {status.upper()} · {result or "Belum ada hasil calling"}')
    if not selected:
        lines.append('Tidak ada WO untuk filter ini.')
    if page < pages:
        lines += ['', f'Berikutnya: /ontlist {category} {scope} {page + 1}']
    return '\n'.join(lines)


def register_list(app, owner, credentials):
    async def command(update, context):
        args = [value.lower() for value in context.args]
        category = args[0] if args else ''
        scope = args[1] if len(args) > 1 else 'branch'
        page_text = args[2] if len(args) > 2 else '1'
        if (len(args) > 3 or (category and category not in LABELS)
                or (scope not in {'branch', *AREAS} and scope.upper() not in SA_BY_STO)
                or not page_text.isascii() or not page_text.isdigit() or len(page_text) > 4
                or int(page_text) < 1):
            await update.effective_message.reply_text('Lihat kategori dengan /ontlist. Contoh: /ontlist belum KKN 1')
            raise ApplicationHandlerStop
        try:
            orders = await asyncio.to_thread(read_orders, credentials)
            message = render(orders, category, scope, int(page_text))
        except Exception:
            message = 'Daftar ONT belum bisa dibaca. Coba lagi beberapa saat.'
        await update.effective_message.reply_text(message)
        raise ApplicationHandlerStop

    app.add_handler(CommandHandler('ontlist', command, filters=owner), group=-11)
