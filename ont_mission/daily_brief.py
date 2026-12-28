import json
from html import escape
from pathlib import Path

import gspread

SUMMARY_RANGE = "'RINGKASAN'!A1:J40"
TOP_STO_COUNT = 3
FIGURES = (
    ('Belum berhasil', 'Sisa WO'),
    ('Sudah berhasil', 'Sudah berhasil'),
    ('Berhasil per hari, 7 hari', 'Laju 7 hari'),
    ('Kebutuhan per hari', 'Kebutuhan per hari'),
    ('Perkiraan selesai', 'Perkiraan selesai'),
    ('Batas program', 'Batas program'),
)


def cell(row, column):
    return str(row[column]).strip() if column < len(row) else ''


def find_row(rows, label):
    for index, row in enumerate(rows):
        if cell(row, 0) == label:
            return index
    raise ValueError('ONT_BRIEF_LAYOUT_CHANGED')


def read_brief_values(config_path):
    config = json.loads(Path(config_path).read_text())
    client = gspread.service_account(filename=config['credentials_file'],
                                     scopes=['https://www.googleapis.com/auth/spreadsheets.readonly'])
    client.set_timeout(20)
    book = client.open_by_key(config['spreadsheet_id'])
    return parse_brief(book.values_batch_get([SUMMARY_RANGE])['valueRanges'][0].get('values', []))


def parse_brief(rows):
    area = find_row(rows, 'Area')
    actions = find_row(rows, 'Tindakan hari ini')
    if cell(rows[actions], 5) != 'STO terberat':
        raise ValueError('ONT_BRIEF_LAYOUT_CHANGED')
    figures = [(title, cell(rows[row], 1), cell(rows[row], 2))
               for title, row in ((title, find_row(rows, label)) for label, title in FIGURES)]
    details = rows[actions + 1:]
    return {
        'freshness': cell(rows[area - 1], 0) if area else '',
        'area': cell(rows[area], 1),
        'verdict': cell(rows[area + 1], 0) if area + 1 < len(rows) else '',
        'figures': figures,
        'actions': [(cell(row, 0), cell(row, 1)) for row in details if cell(row, 1) not in ('', '0')],
        'stos': [(cell(row, 5), cell(row, 6), cell(row, 8)) for row in details if cell(row, 5)][:TOP_STO_COUNT],
    }


def format_brief(values, generated_at):
    lines = [
        '<b>Ringkasan penggantian ONT</b>',
        f"Area: {escape(values['area'])}",
        f'<i>{escape(generated_at)}</i>',
        escape(values['freshness']),
        '',
        escape(values['verdict']),
        '',
    ]
    for title, value, note in values['figures']:
        lines.append(f"<b>{escape(title)}:</b> {escape(value)}{f' ({escape(note)})' if note else ''}")
    if values['stos']:
        lines += ['', '<b>STO terberat</b>']
        lines += [f'• {escape(sto)}: {escape(open_count)} belum ditangani, {escape(rate)} berhasil'
                  for sto, open_count, rate in values['stos']]
    if values['actions']:
        lines += ['', '<b>Tindakan hari ini</b>']
        lines += [f'• {escape(name)}: {escape(count)}' for name, count in values['actions']]
    return '\n'.join(lines)
