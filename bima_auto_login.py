"""Bounded BIMA session recovery; TOTP material stays outside the app tree."""
import asyncio
import json
import os
import time
from pathlib import Path

SESSION_EXPIRED = "Sesi login WFM belum aktif atau sudah kedaluwarsa."

def secret_path():
    return Path(os.getenv('BIMA_TOTP_CONFIG_FILE', str(Path.home() / '.config/sa1/bima_totp.json')))

def enabled():
    configured = os.getenv("BIMA_AUTO_LOGIN_ENABLED", "true").strip().lower()
    return configured in {"1", "true", "yes", "on"} and secret_path().is_file()

def attempt_path(path):
    # Keep the existing account-1 cooldown; isolate additional profiles.
    return path.with_name('bima_totp_attempt.json' if path.name == 'bima_totp.json' else path.stem + '_attempt.json')


async def recover(config):
    import pyotp
    from bima_client import BimaLoginSession
    path = secret_path()
    state = attempt_path(path)
    now = time.time()
    if state.exists() and now - json.loads(state.read_text()).get('at', 0) < 900:
        raise RuntimeError('Pemulihan BIMA dalam jeda 15 menit setelah percobaan sebelumnya.')
    data = json.loads(path.read_text())
    if data['account'] != config['WFM_USERNAME']:
        raise RuntimeError('Akun TOTP tidak cocok dengan akun BIMA.')
    totp = pyotp.parse_uri(data['uri'])
    if not isinstance(totp, pyotp.TOTP):
        raise RuntimeError('Konfigurasi harus TOTP.')
    state.write_text(json.dumps({'at': now})); state.chmod(0o600)
    session = BimaLoginSession(login_url=config['WFM_LOGIN_URL'], workorder_url=config['WFM_WORKORDER_URL'],
        oss_welcome_url=config['WFM_OSS_WELCOME_URL'], wfm_welcome_url=config['WFM_WELCOME_URL'],
        username=config['WFM_USERNAME'], password=config['WFM_PASSWORD'], user_data_dir=config['WFM_USER_DATA_DIR'],
        screenshot_dir=config['WFM_LOGIN_SCREENSHOT_DIR'], browser_name=config['WFM_BROWSER'],
        headless=True, timeout_ms=config['WFM_PAGE_TIMEOUT_SECONDS'] * 1000)
    # Never capture a page that could contain an entered OTP.
    async def no_capture(label):
        return None
    session.capture_page = no_capture
    success = False
    try:
        result = await session.start()
        used_otp = result.status == 'otp_required'
        if used_otp:
            remaining = totp.interval - time.time() % totp.interval
            if remaining < 8:
                await asyncio.sleep(remaining + 1)
            result = await session.submit_otp(totp.now())
        if result.status != 'success':
            raise RuntimeError('Login otomatis BIMA belum berhasil; periksa akun/SSO melalui login manual.')
        success = True
        return 'OTP_VERIFIED' if used_otp else 'SESSION_ACTIVE'
    except Exception:
        raise RuntimeError('Pemulihan sesi BIMA gagal. Percobaan berikutnya dibatasi; gunakan /bimalogin bila diperlukan.') from None
    finally:
        await session.close(save_storage_state=success)

async def run_with_recovery(operation, config):
    try:
        return await operation()
    except RuntimeError as exc:
        if SESSION_EXPIRED not in str(exc) or not enabled() or config['BIMA_LOGIN_SESSIONS']:
            raise
    try:
        await asyncio.wait_for(recover(config), timeout=240)
    except Exception:
        owner = config['get_primary_owner_chat_id']()
        if owner:
            from telegram import Bot
            try:
                async with Bot(config['TOKEN']) as client:
                    await client.send_message(chat_id=owner, text='⚠️ Pemulihan otomatis sesi BIMA belum berhasil. Silakan periksa /bimalogin. Percobaan login dibatasi agar tidak berulang terus.')
            except Exception:
                pass
        raise RuntimeError('Pemulihan otomatis BIMA gagal; periksa /bimalogin.') from None
    # Preserve the actual export failure after a successful session recovery.
    return await operation()
