"""Optional handlers on the existing Application; no second polling/webhook."""
import asyncio
import tempfile
from pathlib import Path
from telegram import InlineKeyboardButton,InlineKeyboardMarkup
from telegram.ext import (ApplicationHandlerStop, CommandHandler, ConversationHandler,
                          MessageHandler, filters)
from .config import Settings
from .tsel import CLOUD_LIMIT, XLSX_MIME, InvalidWorkbook, parse
from .reporting import summary, report

WAIT_DOCUMENT = 9181801


def register(app, store, authorized, settings=None):
    settings = settings or Settings.from_env()
    if not settings.enabled:
        return False  # No handlers, jobs, directories or DB reads when disabled.
    import os
    from .runtime_repository import select_repository
    store=select_repository(store,os.environ)

    def allowed(update):
        return settings.authorize_upload(update.effective_user.id,
            update.effective_chat.type == 'private', authorized(update))

    async def start(update, context):
        if not allowed(update):
            await update.effective_message.reply_text('Akses ONT belum diaktifkan atau belum diizinkan.')
            raise ApplicationHandlerStop(ConversationHandler.END)
        portal=settings.safe_portal()
        keyboard=InlineKeyboardMarkup([[InlineKeyboardButton('Upload Excel besar · portal privat',url=portal)]]) if portal else None
        await update.effective_message.reply_text('Kirim Excel Telkomsel .xlsx maksimal 20 MB. /ontcancel untuk batal. File besar: gunakan portal privat yang telah disetujui.',reply_markup=keyboard)
        raise ApplicationHandlerStop(WAIT_DOCUMENT)

    async def cancel(update, context):
        await update.effective_message.reply_text('Upload ONT dibatalkan.')
        raise ApplicationHandlerStop(ConversationHandler.END)

    async def document(update, context):
        if not allowed(update):
            raise ApplicationHandlerStop(ConversationHandler.END)
        doc = update.effective_message.document
        if not doc or not doc.file_size or doc.file_size > CLOUD_LIMIT:
            portal = settings.safe_portal()
            await update.effective_message.reply_text('File melebihi batas unduh Telegram 20 MB atau ukurannya tidak valid. '+
                ('Unggah melalui portal privat: '+portal if portal else 'Portal privat belum tersedia; hubungi admin untuk Drive INBOX restricted.'))
            raise ApplicationHandlerStop(WAIT_DOCUMENT)
        if doc.mime_type != XLSX_MIME or not (doc.file_name or '').lower().endswith('.xlsx'):
            await update.effective_message.reply_text('Hanya workbook .xlsx asli yang diterima.')
            raise ApplicationHandlerStop(WAIT_DOCUMENT)
        # Controlled path, never use the user-supplied filename. Temporary files are deleted even on failure.
        try:
            from .private_files import private_root,stage_file
            root=private_root(settings.private_root);root.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tempfile.TemporaryDirectory(prefix='upload-',dir=root) as temporary:
                path=Path(temporary)/'source.xlsx'
                file=await doc.get_file()
                await file.download_to_drive(custom_path=path)
                if path.stat().st_size != doc.file_size: raise InvalidWorkbook('PARTIAL_UPLOAD')
                path.chmod(0o600)
                if settings.async_imports:
                    from .job_queue import WorkQueue
                    result=await asyncio.to_thread(stage_file,path,root,update.effective_user.id,WorkQueue(store))
                    await update.effective_message.reply_text(f"Upload ONT diterima · job {result['job_id']} · {result['state']}. Diproses worker terpisah.")
                    raise ApplicationHandlerStop(ConversationHandler.END)
                master=await asyncio.to_thread(store.master)
                parsed=await asyncio.to_thread(parse,path,master)
                result=await asyncio.to_thread(store.commit_tsel,parsed,update.effective_user.id)
            await update.effective_message.reply_text(f"Import ONT {result['state']} · job {result['job_id']} · {parsed.stats['matched_events']} event cocok. SHA256 {parsed.file_sha256[:12]}.")
        except ApplicationHandlerStop:
            raise
        except InvalidWorkbook as exc:
            await update.effective_message.reply_text('File ditolak: '+str(exc))
        except Exception:
            # Never include exception strings containing DB URLs, file IDs or PII.
            await update.effective_message.reply_text('Import belum selesai. Data lama tetap aman; admin perlu memeriksa job.')
        raise ApplicationHandlerStop(ConversationHandler.END)

    async def progress(update, context):
        if not settings.reports_enabled: raise ApplicationHandlerStop()
        if not allowed(update): raise ApplicationHandlerStop()
        try:
            rows=await asyncio.to_thread(store.snapshot)
            await update.effective_message.reply_text(report(summary(rows)))
        except Exception:
            await update.effective_message.reply_text('Snapshot ONT belum tersedia.')
        raise ApplicationHandlerStop()

    handler=ConversationHandler(entry_points=[CommandHandler(['ontupload','ontimport','ontportal'],start)],
        states={WAIT_DOCUMENT:[MessageHandler(filters.Document.ALL & filters.ChatType.PRIVATE,document)]},
        fallbacks=[CommandHandler('ontcancel',cancel)],allow_reentry=True,
        per_chat=True,per_user=True,name='ont_upload_isolated')
    # HandlerStop prevents the same uploaded document reaching legacy conversations.
    app.add_handler(handler,group=-10)
    app.add_handler(CommandHandler('ontreport',progress),group=-10)
    return True
