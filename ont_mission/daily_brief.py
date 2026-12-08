import json
from html import escape
from pathlib import Path

import gspread

SUMMARY_TAB = '1 RINGKASAN'
CONTROL_TAB = '00 KAMUS & KONTROL'
LAGGING_STO_COUNT = 3
RANGES = (f"'{CONTROL_TAB}'!A4", f"'{SUMMARY_TAB}'!A6:L8", f"'{SUMMARY_TAB}'!A12:L23", f"'{SUMMARY_TAB}'!A45:K49")


def cell(rows, row, column):
    if row < len(rows) and column < len(rows[row]):
        return str(rows[row][column]).strip()
    return ''


def read_brief_values(config_path):
    config = json.loads(Path(config_path).read_text())
    book = gspread.service_account(filename=config['credentials_file']).open_by_key(config['spreadsheet_id'])
    verdict, tiles, sto_table, actions = (block.get('values', []) for block in book.values_batch_get(list(RANGES))['valueRanges'])
    return {'verdict': cell(verdict, 0, 0), 'tiles': tiles, 'sto_table': sto_table, 'actions': actions}


def format_brief(values, generated_at):
    tiles = values['tiles']
    lines = [
        f'<b>ONT Replacement • Branch Palangkaraya</b>',
        f'<i>{escape(generated_at)}</i>',
        escape(values['verdict']),
        '',
        f'<b>Sisa backlog:</b> {escape(cell(tiles, 0, 0))} — {escape(cell(tiles, 2, 0))}',
        f'<b>Laju 7 hari:</b> {escape(cell(tiles, 0, 3))} — {escape(cell(tiles, 2, 3))}',
        f'<b>Berhasil:</b> {escape(cell(tiles, 0, 6))} — {escape(cell(tiles, 2, 6))}',
        f'<b>Proyeksi selesai:</b> {escape(cell(tiles, 0, 9))} — {escape(cell(tiles, 2, 9))}',
    ]
    lagging = [row for row in values['sto_table'] if cell([row], 0, 0)][:LAGGING_STO_COUNT]
    if lagging:
        lines += ['', '<b>STO paling tertinggal</b>']
        lines += [f'• {escape(cell([row], 0, 0))}: {escape(cell([row], 0, 7))} dari target — {escape(cell([row], 0, 11))}' for row in lagging]
    actions = [row for row in values['actions'] if cell([row], 0, 1)]
    if actions:
        lines += ['', '<b>Aksi hari ini</b>']
        lines += [f'{escape(cell([row], 0, 0))}. {escape(cell([row], 0, 1))} <i>({escape(cell([row], 0, 8))})</i>' for row in actions]
    return '\n'.join(lines)
