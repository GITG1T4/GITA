"""Reversible pause of scheduled BIMA exports without changing KPRO slots."""
import os
from pathlib import Path

PAUSE_FILE=Path(__file__).resolve().parent/'run'/'bima_updates_paused.json'


def download_paused():
    return PAUSE_FILE.exists()


async def skip_automatic_bima(context,api):
    if not download_paused():return False
    api.logger.info('BIMA otomatis dijeda untuk pengujian inject work_orders')
    if api.BIMA_KPRO_AUTO_CHAIN_ENABLED and api.KPRO_AUTO_UPDATE_ENABLED:
        await api.send_kpro_without_bima_export(context)
    return True


def set_download_paused(paused):
    if not paused:
        PAUSE_FILE.unlink(missing_ok=True)
        return
    PAUSE_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(PAUSE_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return
    with os.fdopen(descriptor, 'w', encoding='utf-8') as marker:
        marker.write('{"source":"telegram_owner"}\n')


def register_download_switch(app, api):
    from telegram.ext import ApplicationHandlerStop, CommandHandler, filters

    owner_id = str(api.get_primary_owner_chat_id() or '')
    if not owner_id.isascii() or not owner_id.isdigit() or int(owner_id) <= 0:
        return

    async def switch(update, context):
        args = [value.lower() for value in context.args]
        if args not in ([], ['status'], ['on'], ['off']):
            await update.effective_message.reply_text('Gunakan /bimadownload on, /bimadownload off, atau /bimadownload status.')
            raise ApplicationHandlerStop
        try:
            if args in (['on'], ['off']):
                set_download_paused(args[0] == 'off')
                api.logger.info('Sakelar download BIMA diatur ke %s oleh owner', args[0])
        except OSError:
            await update.effective_message.reply_text('Sakelar BIMA gagal disimpan. Coba lagi.')
            raise ApplicationHandlerStop
        if not api.WFM_AUTO_DOWNLOAD_ENABLED or not api.build_wfm_target_chat_ids():
            message = 'Jadwal download BIMA belum tersedia di bot ini.'
        elif download_paused():
            message = 'Download BIMA per jam: OFF. Inject BIMA dan jadwal KPRO tetap mengikuti konfigurasi masing-masing.'
        else:
            slots = api.bima_auto_download_slots()
            first, last = slots[0], slots[-1]
            message = (f'Download BIMA per jam: ON · {first[0]:02d}:{first[1]:02d}–'
                       f'{last[0]:02d}:{last[1]:02d} WIB. Berlaku mulai slot berikutnya.')
        await update.effective_message.reply_text(message)
        raise ApplicationHandlerStop

    app.add_handler(CommandHandler('bimadownload', switch,
                                    filters=filters.ChatType.PRIVATE & filters.User(user_id=int(owner_id))), group=-11)
