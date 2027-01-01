import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
import time

import gspread
from telegram.ext import ApplicationHandlerStop, CommandHandler, MessageHandler, filters

from gita.owner_topics.telegram_bot import PERSONAL
from .tsel import InvalidWorkbook, XLSX_MIME, number
from .tsel_admin_cc import plan_admin_cc

WORKBOOK = '1Pl_vPfurdev38I6gOey251DQrbkuGHoJSrNSIKIjBw8'
SNAPSHOT_ID = 393833916
MAX_FILE_BYTES = 20 * 1024 * 1024
logger = logging.getLogger(__name__)


def import_file(path, credentials, backup_root, *, preview=False):
    scope = 'https://www.googleapis.com/auth/spreadsheets' + ('.readonly' if preview else '')
    client = gspread.service_account(filename=str(credentials), scopes=[scope])
    client.set_timeout(25)
    book = client.open_by_key(WORKBOOK)
    snapshot = book.get_worksheet_by_id(SNAPSHOT_ID)
    if snapshot.title != 'TSEL IMPORT SNAPSHOT':
        raise ValueError('SNAPSHOT_TARGET_MISMATCH')

    def read_snapshot():
        return [list(r) + [''] * (26 - len(r)) for r in snapshot.get('A6:Z961', value_render_option='FORMULA')]

    def read_manual():
        values = list(book.worksheet('ALOKASI TL').get('L6:O1100', value_render_option='FORMULA'))
        return hashlib.sha256(json.dumps(values, default=str).encode()).hexdigest()

    def read_master():
        return {number(r[0]): r[3] for r in book.worksheet('DATA BRANCH').get('A6:D20005') if r and r[0]}

    master, before = read_master(), read_snapshot()
    snapshot_keys = {number(row[0]) for row in before if row and row[0]}
    if not snapshot_keys or not snapshot_keys & set(master):
        raise ValueError('SNAPSHOT_MASTER_DRIFT')
    changes, stats = plan_admin_cc(path, before, master)
    if stats.get('conflicting_call_skipped'):
        logger.warning('Admin CC rows skipped reason=CONFLICTING_CALL_NOTE count=%d preview=%s',
                       stats['conflicting_call_skipped'], preview)
    if preview:
        return stats, len({row for row, *_ in changes})
    if not changes:
        return stats, 0
    manual = read_manual()
    receipt = backup_root / f'tsel_admin_cc_{time.time_ns()}.json'
    descriptor = os.open(receipt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
        json.dump({'sheet_id': SNAPSHOT_ID, 'cells': [(row, col, old) for row, col, old, _ in changes]}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    if read_snapshot() != before or read_master() != master or read_manual() != manual:
        raise ValueError('SNAPSHOT_CHANGED_SINCE_PLAN')
    requests = []
    for row, col, _, new in changes:
        requests.append({'updateCells': {'start': {'sheetId': SNAPSHOT_ID, 'rowIndex': row - 1, 'columnIndex': col - 1},
                         'rows': [{'values': [{'userEnteredValue': {'stringValue': new}}]}], 'fields': 'userEnteredValue'}})
        before[row - 6][col - 1] = new
    book.batch_update({'requests': requests})
    if read_snapshot() != before or read_manual() != manual:
        raise ValueError('SNAPSHOT_READBACK_RECONCILIATION_REQUIRED')
    return stats, len({row for row, *_ in changes})


def register_admin_cc(app, owner_id, private_root, credentials, after_import=None):
    root = Path(private_root)
    if not isinstance(owner_id, int) or owner_id <= 0 or not root.is_absolute() or root.is_symlink():
        raise ValueError('TSEL_UPLOAD_CONFIG_INVALID')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o077 or not Path(credentials).is_file():
        raise ValueError('TSEL_UPLOAD_PRIVATE_ROOT_REQUIRED')
    lock = asyncio.Lock()
    key = 'ont_admin_cc_upload_until'
    owner = PERSONAL & filters.User(user_id=owner_id)

    async def start(update, context):
        context.user_data[key] = time.monotonic() + 900
        await update.effective_message.reply_text('Kirim Excel Admin CC Telkomsel (.xlsx). /ontcancel untuk batal.')
        raise ApplicationHandlerStop

    async def cancel(update, context):
        if context.user_data.pop(key, None) is not None:
            await update.effective_message.reply_text('Upload ONT dibatalkan.')
            raise ApplicationHandlerStop

    async def document(update, context):
        if context.user_data.get(key, 0) < time.monotonic():
            context.user_data.pop(key, None)
            return
        doc = update.effective_message.document
        if (not doc.file_size or doc.file_size > MAX_FILE_BYTES or doc.mime_type != XLSX_MIME
                or not (doc.file_name or '').lower().endswith('.xlsx')):
            logger.warning('Admin CC file rejected reason=%s',
                           'UPLOAD_SIZE' if not doc.file_size or doc.file_size > MAX_FILE_BYTES
                           else 'UPLOAD_MIME' if doc.mime_type != XLSX_MIME else 'UPLOAD_EXTENSION')
            await update.effective_message.reply_text('Kirim file Excel .xlsx asli, maksimal 20 MB.')
            raise ApplicationHandlerStop
        context.user_data.pop(key, None)
        try:
            async with lock:
                with tempfile.TemporaryDirectory(prefix='admincc-', dir=root) as tmp:
                    path = Path(tmp) / 'Telkomsel Admin CC via Bot SA.xlsx'
                    file = await doc.get_file()
                    await file.download_to_drive(custom_path=path)
                    if path.stat().st_size != doc.file_size:
                        raise InvalidWorkbook('PARTIAL_UPLOAD')
                    path.chmod(0o600)
                    stats, changed = await asyncio.to_thread(import_file, path, credentials, root)
                    refreshed = await after_import() if changed and after_import else None
            refresh_note = '' if not changed or after_import is None else (
                f' · DAPROS {refreshed} baris diperbarui' if refreshed else ' · DAPROS belum diperbarui, cek log')
            await update.effective_message.reply_text(
                f"DAPROS terverifikasi · {stats.get('matched', 0)} WO cocok · {changed} WO diperbarui · "
                f"{stats.get('conflicting_call_skipped', 0)} konflik status dilewati · "
                f"{stats.get('invalid_nd', 0)} nomor tidak valid{refresh_note}.")
        except InvalidWorkbook as error:
            reason = str(error)
            logger.warning('Admin CC file rejected reason=%s',
                           reason if reason.isascii() and reason.replace('_', '').isalpha()
                           and reason.isupper() else 'INVALID_WORKBOOK')
            await update.effective_message.reply_text('File ditolak. Gunakan format Excel Admin CC Telkomsel.')
        except Exception as error:
            logger.warning('Admin CC import failed type=%s', type(error).__name__)
            await update.effective_message.reply_text('Impor belum terverifikasi. Cek DAPROS sebelum mengirim ulang.')
        raise ApplicationHandlerStop

    app.add_handler(CommandHandler('ontupload', start, filters=owner), group=-11)
    app.add_handler(CommandHandler('ontcancel', cancel, filters=owner), group=-11)
    app.add_handler(MessageHandler(owner & filters.Document.ALL, document), group=-11)
    from .list_bot import register_list
    register_list(app, owner, credentials)
