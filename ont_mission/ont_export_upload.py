import asyncio
import json
from pathlib import Path
import re
import secrets
import sys
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from gita.owner_topics.routes import is_personal
from gita.owner_topics.telegram_bot import PERSONAL
from .tsel import XLSX_MIME

MAX_FILE_BYTES = 20 * 1024 * 1024
WAIT_SECONDS = 900
PREVIEW_SECONDS = 900
PIPELINE_TIMEOUT_SECONDS = 300
STATUS_LABELS = (('open', 'Open'), ('assign', 'Assign'), ('kendala', 'Kendala'), ('complete', 'Complete'), ('close', 'Close'))
ERROR_REPLIES = {
    'ONT_EXPORT_HEADERS_INVALID': 'Kolom file tidak cocok. Kirim file export ONT Priority dari dashboard_v2 TacticalPro.',
    'ONT_EXPORT_SCOPE_INVALID': 'Isi file di luar Branch Palangkaraya, ada status tidak dikenal, atau nomor internet ganda.',
    'ONT_EXPORT_STO_COVERAGE_INVALID': 'File tidak memuat ke-12 STO Branch Palangkaraya. Pastikan filter export lengkap.',
    'ONT_ACTIVITY_DATE_IN_FUTURE': 'Ada tanggal aktivitas di masa depan, jadi file ditolak.',
    'INVALID_INTERNET_NUMBER': 'Ada nomor internet yang tidak valid di file.',
    'ONT_UPLOAD_BUSY': 'Update ONT lain sedang berjalan. Tekan Simpan lagi beberapa menit lagi.',
}
GENERIC_REPLY = 'File belum bisa diproses. Pastikan ini file export ONT asli (.xlsx) dari TacticalPro.'
SAVE_FAILED_REPLY = 'Penyimpanan belum terverifikasi. Cek tab DATA BRANCH sebelum mengirim ulang file.'


def number_text(value):
    return f'{value:,}'.replace(',', '.')


def signed(value):
    if value > 0:
        return f'+{number_text(value)}'
    return f'−{number_text(-value)}' if value < 0 else '±0'


def failure_reason(output):
    match = re.search(r'ONT_UPLOAD_FAILED: ([A-Z_]+)', output)
    return match.group(1) if match else ''


def last_json(output):
    for line in reversed(output.splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def format_preview(file_name, preview):
    lines = ['Pratinjau export ONT', f'File: {file_name}',
             f"WO: {number_text(preview['rows'])} (sebelumnya {number_text(preview['previous_rows'])}) • "
             f"baru {number_text(preview['added'])} • hilang {number_text(preview['removed'])}",
             f"Status berubah: {number_text(preview['changed'])} WO", '']
    lines += [f"{label}: {number_text(preview['status'][key][0])} ({signed(preview['status'][key][1])})"
              for key, label in STATUS_LABELS]
    if preview['large_drop']:
        lines += ['', '⚠️ Lebih dari 1% WO hilang dibanding data sekarang. Periksa filter export sebelum menyimpan.']
    lines += ['', 'Simpan ke Google Sheet ONT?']
    return '\n'.join(lines)


def format_saved(result, preview):
    return (f"✅ Google Sheet ONT diperbarui dari upload manual.\n"
            f"{number_text(result.get('source_rows', 0))} WO • {number_text(preview['changed'])} status berubah • "
            f"baru {number_text(result.get('added', 0))} • hilang {number_text(result.get('removed', 0))}\n"
            f"Histori harian: {result.get('history', '-')} • DAPROS: {result.get('dapros', '-')}")


async def run_pipeline(pipeline_dir, *arguments):
    process = await asyncio.create_subprocess_exec(
        sys.executable, '-m', 'scripts.ont_manual_upload', *arguments, cwd=pipeline_dir,
        env={'HOME': str(Path.home()), 'PATH': '/usr/local/bin:/usr/bin:/bin', 'TZ': 'Asia/Jakarta', 'LANG': 'C.UTF-8'},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=PIPELINE_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        return 124, ''
    return process.returncode, output.decode(errors='replace')


def register_export_upload(app, owner_id, pipeline_dir):
    pipeline_dir = Path(pipeline_dir)
    uploads = pipeline_dir / 'ont_mission' / 'uploads'
    if not isinstance(owner_id, int) or owner_id <= 0 or not uploads.is_dir() or uploads.is_symlink():
        raise ValueError('ONT_EXPORT_UPLOAD_CONFIG_INVALID')
    owner = PERSONAL & filters.User(user_id=owner_id)
    waiting_key = 'ont_export_upload_until'
    pending = {}
    lock = asyncio.Lock()

    def discard(token):
        entry = pending.pop(token, None)
        if entry is not None:
            entry['path'].unlink(missing_ok=True)

    def discard_expired():
        for token in [token for token, entry in pending.items() if entry['expires'] < time.monotonic()]:
            discard(token)

    async def start(update, context):
        context.user_data[waiting_key] = time.monotonic() + WAIT_SECONDS
        await update.effective_message.reply_text(
            'Kirim file export ONT dari TacticalPro (dashboard_v2, .xlsx, maks 20 MB) yang diunduh lewat browser biasa.\n'
            '/ontcancel untuk batal.')
        raise ApplicationHandlerStop

    async def cancel(update, context):
        if context.user_data.pop(waiting_key, None) is None:
            return
        await update.effective_message.reply_text('Upload export ONT dibatalkan.')
        raise ApplicationHandlerStop

    async def document(update, context):
        if context.user_data.get(waiting_key, 0) < time.monotonic():
            context.user_data.pop(waiting_key, None)
            return
        message = update.effective_message
        upload = message.document
        if (not upload.file_size or upload.file_size > MAX_FILE_BYTES or upload.mime_type != XLSX_MIME
                or not (upload.file_name or '').lower().endswith('.xlsx')):
            await message.reply_text('Kirim file Excel .xlsx asli, maksimal 20 MB.')
            raise ApplicationHandlerStop
        context.user_data.pop(waiting_key, None)
        discard_expired()
        token = secrets.token_hex(8)
        path = uploads / f'upload_{token}.xlsx'
        try:
            await (await upload.get_file()).download_to_drive(custom_path=path)
            path.chmod(0o600)
            if path.stat().st_size != upload.file_size:
                raise ValueError('PARTIAL_UPLOAD')
            code, output = await run_pipeline(pipeline_dir, 'preview', str(path))
            preview = last_json(output) if code == 0 else None
            if not preview or preview.get('state') != 'PREVIEW':
                path.unlink(missing_ok=True)
                await message.reply_text(ERROR_REPLIES.get(failure_reason(output), GENERIC_REPLY))
                raise ApplicationHandlerStop
        except ApplicationHandlerStop:
            raise
        except Exception:
            path.unlink(missing_ok=True)
            await message.reply_text(GENERIC_REPLY)
            raise ApplicationHandlerStop
        file_name = (upload.file_name or 'export.xlsx')[:120]
        pending[token] = {'path': path, 'preview': preview, 'expires': time.monotonic() + PREVIEW_SECONDS}
        keyboard = InlineKeyboardMarkup([[InlineKeyboardButton('✅ Simpan', callback_data=f'ont-export:save:{token}'),
                                          InlineKeyboardButton('Batal', callback_data=f'ont-export:drop:{token}')]])
        await message.reply_text(format_preview(file_name, preview), reply_markup=keyboard)
        raise ApplicationHandlerStop

    async def decide(update, context):
        query = update.callback_query
        if query.message is None or not is_personal(query.message.chat) or query.from_user.id != owner_id:
            await query.answer('Khusus owner utama.', show_alert=True)
            raise ApplicationHandlerStop
        _, action, token = query.data.split(':')
        discard_expired()
        entry = pending.get(token)
        if entry is None:
            await query.answer('Pratinjau sudah kedaluwarsa. Kirim ulang file dengan /ontexport.', show_alert=True)
            raise ApplicationHandlerStop
        await query.answer()
        await query.edit_message_reply_markup(reply_markup=None)
        if action == 'drop':
            discard(token)
            await query.message.reply_text('Upload export ONT dibatalkan. Google Sheet tidak berubah.')
            raise ApplicationHandlerStop
        await query.message.reply_text('Menyimpan ke Google Sheet ONT…')
        async with lock:
            code, output = await run_pipeline(pipeline_dir, 'apply', str(entry['path']))
        result = last_json(output) if code == 0 else None
        if result and result.get('state') in {'VERIFIED', 'VERIFIED_NO_CHANGES'}:
            pending.pop(token, None)
            await query.message.reply_text(format_saved(result, entry['preview']))
        elif failure_reason(output) == 'ONT_UPLOAD_BUSY':
            entry['expires'] = time.monotonic() + PREVIEW_SECONDS
            keyboard = InlineKeyboardMarkup([[InlineKeyboardButton('✅ Simpan', callback_data=f'ont-export:save:{token}'),
                                              InlineKeyboardButton('Batal', callback_data=f'ont-export:drop:{token}')]])
            await query.message.reply_text(ERROR_REPLIES['ONT_UPLOAD_BUSY'], reply_markup=keyboard)
        else:
            discard(token)
            await query.message.reply_text(SAVE_FAILED_REPLY)
        raise ApplicationHandlerStop

    app.add_handler(CommandHandler('ontexport', start, filters=owner), group=-12)
    app.add_handler(CommandHandler('ontcancel', cancel, filters=owner), group=-12)
    app.add_handler(MessageHandler(owner & filters.Document.ALL, document), group=-12)
    app.add_handler(CallbackQueryHandler(decide, pattern=r'^ont-export:(save|drop):[0-9a-f]{16}$'), group=-12)


async def refresh_dapros(pipeline_dir):
    code, output = await run_pipeline(Path(pipeline_dir), 'dapros')
    result = last_json(output) if code == 0 else None
    return result.get('rows') if result else None
