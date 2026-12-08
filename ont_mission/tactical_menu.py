import asyncio
import json
import logging
import os
from tempfile import TemporaryDirectory
import time

from dotenv import dotenv_values
from pathlib import Path
import re

from telegram import ForceReply, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import NetworkError
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters
from gita.clients.tactical import TacticalLoginSession

AUTH = 'NEEDS_INTERACTIVE_AUTH'
logger = logging.getLogger(__name__)
LOGIN_TTL = 300
START_TIMEOUT_SECONDS = 120
SUBMIT_TIMEOUT_SECONDS = 150
CLOSE_TIMEOUT_SECONDS = 20
SSO_TIMEOUT_REPLY = 'Tactical sedang gangguan (SSO Error Timeout). Coba /ontlogin lagi beberapa menit lagi.'
TACTICAL_BASE = 'https://tacticalpro.co.id'
REPLY_ATTEMPTS = 3


async def reply_after_saved_login(message, text):
    for attempt_number in range(1, REPLY_ATTEMPTS + 1):
        try:
            await message.reply_text(text)
            return True
        except NetworkError as error:
            logger.warning('ONT login reply failed attempt=%s type=%s', attempt_number, type(error).__name__)
            if attempt_number < REPLY_ATTEMPTS:
                await asyncio.sleep(2 * attempt_number)
    return False


def promote_session(root, candidate):
    import fcntl

    live = root / 'sessions' / 'ont_tactical_storage_state.json'
    if not candidate.is_file() or live.is_symlink() or not live.resolve().is_relative_to(root):
        raise ValueError('Invalid ONT session destination')
    with (root / 'scheduled_update.lock').open('a+b') as scheduled:
        fcntl.flock(scheduled, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with (root / 'worker.lock').open('a+b') as worker:
            fcntl.flock(worker, fcntl.LOCK_EX | fcntl.LOCK_NB)
            candidate.chmod(0o600)
            os.replace(candidate, live)
            (root / 'worker_state.json').unlink(missing_ok=True)


def update_result(output, code):
    if code == 75:
        return 'Update ONT sedang berjalan. Coba lagi setelah selesai.'
    if code == 124:
        return 'Update ONT melewati batas waktu.'
    if 'COOLDOWN' in output.split():
        return 'Worker ONT sedang dalam jeda setelah sesi gagal. Jika sudah login ulang, pastikan sesi baru sudah tersimpan di Aren.'
    if AUTH in output:
        return 'Sesi Tactical khusus ONT perlu login ulang.'
    for line in reversed(output.splitlines()):
        try:
            result = json.loads(line)
        except ValueError:
            continue
        if code == 0 and isinstance(result, dict) and result.get('state') in {'VERIFIED', 'VERIFIED_NO_CHANGES'}:
            count = result.get('source_rows', 0)
            changed = result.get('changed_wo', result.get('changed', 0))
            return f'Google Sheet ONT terverifikasi. {count} WO dibaca, {changed} WO diperbarui.'
    return 'Update ONT gagal atau hasil Google Sheet belum terverifikasi. Periksa status sesi dan log Aren.'


def register_tactical_menu(app, owner_id, scheduled_script):
    script = Path(scheduled_script)
    owner_filter = filters.ChatType.PRIVATE & filters.User(user_id=owner_id)

    root = (script.parent / 'ont_mission').resolve()
    active = None
    last_start = 0.0

    async def close_login(attempt):
        nonlocal active
        if active is not attempt:
            return
        active = None
        try:
            await asyncio.wait_for(attempt['client'].close(), timeout=CLOSE_TIMEOUT_SECONDS)
        except Exception as error:
            logger.warning('ONT login browser close failed type=%s', type(error).__name__)
        finally:
            attempt['directory'].cleanup()

    async def expire_login(attempt):
        await asyncio.sleep(LOGIN_TTL)
        if active is attempt and not attempt['busy']:
            await close_login(attempt)

    async def advance(message, attempt, result):
        if result.status == 'success':
            client = attempt['client']
            await client.page.goto(TACTICAL_BASE + '/migrasi_nte/dashboard', wait_until='domcontentloaded', timeout=25000)
            if client.page.url != TACTICAL_BASE + '/migrasi_nte/dashboard':
                raise ValueError('ONT dashboard verification failed')
            await client.page.locator('#prioritas70k').wait_for(state='attached', timeout=15000)
            await client.save_state()
            await asyncio.to_thread(promote_session, root, client.storage_state_path)
            await close_login(attempt)
            await reply_after_saved_login(message, 'Login Tactical ONT terverifikasi. Sesi sudah tersimpan di Aren. Tekan Update sekarang.')
            return

        if result.status == 'locked':
            logger.warning('ONT login stopped: Tactical account locked')
            await close_login(attempt)
            await message.reply_text(f'Akun Tactical ONT terkunci: {result.message}\nAktifkan ulang lewat portal sebelum /ontlogin lagi.')
            return

        if result.status == 'captcha_required' and result.captcha_path:
            if attempt.get('stage') == 'captcha' and result.message:
                await message.reply_text(f'Tactical menolak login: {result.message}')
            with result.captcha_path.open('rb') as photo:
                prompt = await message.reply_photo(photo, caption='Balas foto ini dengan kode CAPTCHA Tactical ONT. /ontbatal untuk berhenti.',
                                                   reply_markup=ForceReply(selective=True))
            attempt['stage'] = 'captcha'
        elif result.status == 'otp_required':
            prompt = await message.reply_text('Balas pesan ini dengan OTP Tactical ONT terbaru. /ontbatal untuk berhenti.',
                                              reply_markup=ForceReply(selective=True))
            attempt['stage'] = 'otp'
        elif result.status == 'sso_timeout':
            logger.info('ONT login stopped by Tactical SSO timeout stage=%s', attempt.get('stage', 'start'))
            await close_login(attempt)
            await message.reply_text(SSO_TIMEOUT_REPLY)
            return
        else:
            raise ValueError('Unexpected ONT authentication result')
        attempt['prompt'] = prompt.message_id

    async def fail_login(message, attempt, error):
        logger.info('ONT login failed stage=%s type=%s', attempt.get('stage', 'start'), type(error).__name__)
        await close_login(attempt)
        if isinstance(error, BlockingIOError):
            hint = 'Update masih berjalan. Tunggu selesai, lalu mulai /ontlogin lagi.'
        elif isinstance(error, TimeoutError):
            hint = 'Tactical tidak merespons tepat waktu. Mulai /ontlogin lagi beberapa menit lagi.'
        else:
            hint = 'Login Tactical ONT gagal. Mulai /ontlogin lagi.'
        await message.reply_text(hint)

    async def start_login(message):
        nonlocal active, last_start
        if active is not None:
            await message.reply_text('Login ONT sedang berjalan. Balas pesan CAPTCHA/OTP atau gunakan /ontbatal.')
            return
        if time.monotonic() - last_start < 60:
            await message.reply_text('Tunggu satu menit sebelum memulai login ONT lagi.')
            return
        config_path = root / 'config' / 'ont_tactical.env'
        config = dotenv_values(config_path) if config_path.is_file() else {}
        username, password = (config.get(key) for key in ('ONT_TACTICAL_USERNAME', 'ONT_TACTICAL_PASSWORD'))
        if not username or not password:
            await message.reply_text('Kredensial akun khusus Tactical ONT belum dikonfigurasi di Aren.')
            return
        directory = TemporaryDirectory(prefix='bot-login-', dir=root / 'sessions')
        work = Path(directory.name)
        client = TacticalLoginSession(login_url=TACTICAL_BASE + '/auth/login', otp_url=TACTICAL_BASE + '/auth/otp',
                                      username=username, password=password, storage_state_path=work / 'state.json',
                                      screenshot_dir=work, timeout_ms=90000)
        attempt = {'client': client, 'directory': directory, 'busy': True,
                   'expires': time.monotonic() + LOGIN_TTL, 'remaining': 4}
        active = attempt
        last_start = time.monotonic()
        asyncio.create_task(expire_login(attempt))
        try:
            await message.reply_text('Menyiapkan CAPTCHA untuk akun Tactical khusus ONT.')
            await advance(message, attempt, await asyncio.wait_for(client.start(), timeout=START_TIMEOUT_SECONDS))
        except Exception as error:
            await fail_login(message, attempt, error)
        finally:
            attempt['busy'] = False

    async def receive_code(update, context):
        message = update.effective_message
        attempt = active
        if attempt is None or message.reply_to_message is None or message.reply_to_message.message_id != attempt.get('prompt'):
            return
        if attempt['busy']:
            raise ApplicationHandlerStop
        if time.monotonic() >= attempt['expires'] or not attempt['remaining']:
            await close_login(attempt)
            await message.reply_text('Sesi login ONT berakhir. Jalankan /ontlogin lagi.')
            raise ApplicationHandlerStop
        code = message.text.strip()
        otp = attempt['stage'] == 'otp'
        if not re.fullmatch(r'[0-9]{4,8}' if otp else r'[A-Za-z0-9]{2,12}', code):
            await message.reply_text('Format kode tidak sesuai. Balas pesan CAPTCHA atau OTP dengan kodenya saja.')
            raise ApplicationHandlerStop
        attempt['remaining'] -= 1
        attempt['busy'] = True
        try:
            submit = attempt['client'].submit_otp if otp else attempt['client'].submit_captcha
            await advance(message, attempt, await asyncio.wait_for(submit(code), timeout=SUBMIT_TIMEOUT_SECONDS))
        except Exception as error:
            await fail_login(message, attempt, error)
        finally:
            attempt['busy'] = False
            if active is attempt and time.monotonic() >= attempt['expires']:
                await close_login(attempt)
        raise ApplicationHandlerStop

    async def cancel_login(update, context):
        attempt = active
        if attempt is not None and attempt['busy']:
            await update.effective_message.reply_text('Tactical sedang memproses kode. Tunggu respons sebelum membatalkan.')
        else:
            if attempt is not None:
                await close_login(attempt)
            await update.effective_message.reply_text('Alur login Tactical ONT dihentikan.')
        raise ApplicationHandlerStop

    async def show(message, action):
        if action == 'login':
            await start_login(message)
        elif action == 'update':
            await message.reply_text('Menjalankan update Tactical khusus ONT.')
            try:
                home = str(Path.home())
                worker_env = {'HOME': home, 'PATH': '/usr/local/bin:/usr/bin:/bin',
                              'TZ': 'Asia/Jakarta', 'LANG': 'C.UTF-8'}
                process = await asyncio.create_subprocess_exec(
                    '/bin/sh', str(script), env=worker_env, cwd=script.parent,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                )
                output, _ = await process.communicate()
                decoded = output.decode(errors='replace')
                marker = re.search(r'ONT_EXPORT_FAILED: ([A-Z][A-Za-z_]{1,80})', decoded)
                tags = [tag for tag in (AUTH, 'COOLDOWN', 'DOWNLOADED_PENDING_VALIDATION',
                                       'VERIFIED_NO_CHANGES', 'VERIFIED') if tag in decoded]
                logger.info('ONT manual update exit=%s states=%s error=%s', process.returncode,
                            ','.join(tags) or '-', marker.group(1) if marker else '-')
                result = update_result(decoded, process.returncode)
            except OSError:
                result = 'Worker Tactical ONT belum bisa dijalankan di Aren.'
            await message.reply_text(result)
        else:
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton('Login Tactical ONT', callback_data='ont-tactical:login')],
                [InlineKeyboardButton('Update sekarang', callback_data='ont-tactical:update')],
            ])
            await message.reply_text('Tactical Replacement ONT\nJadwal otomatis 12.00 dan 20.00 WIB.',
                                     reply_markup=keyboard)

    async def command(update, context):
        name = update.effective_message.text.split()[0].split('@')[0].lower()
        action = {'/ontlogin': 'login', '/ontupdate': 'update'}.get(name)
        if action == 'update':
            app.create_task(show(update.effective_message, action))
        else:
            await show(update.effective_message, action)
        raise ApplicationHandlerStop

    async def callback(update, context):
        query = update.callback_query
        if query.message is None or query.message.chat.type != 'private' or query.from_user.id != owner_id:
            await query.answer('Khusus owner utama.', show_alert=True)
            raise ApplicationHandlerStop
        await query.answer()
        action = query.data.split(':')[1]
        if action == 'update':
            app.create_task(show(query.message, action))
        else:
            await show(query.message, action)
        raise ApplicationHandlerStop

    app.add_handler(CommandHandler(['onttactical', 'ontlogin', 'ontupdate'], command, filters=owner_filter), group=-12)
    app.add_handler(CommandHandler('ontbatal', cancel_login, filters=owner_filter), group=-12)
    app.add_handler(MessageHandler(owner_filter & filters.REPLY & filters.TEXT & ~filters.COMMAND, receive_code), group=-13)
    app.add_handler(CallbackQueryHandler(callback, pattern=re.compile(r'^ont-tactical:(login|update)$')), group=-12)
