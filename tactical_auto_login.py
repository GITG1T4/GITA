import asyncio
import logging
import re
import time
import os
import sys
from pathlib import Path
from gita.clients.captcha_ocr import TACTICAL_CAPTCHA, captcha_models, read_captcha_with_ollama
from tactical_otp_inbox import begin, consume, cancel, write

logger = logging.getLogger(__name__)
CAPTCHA_READ_ATTEMPTS = 3
MAX_LOGINS_PER_DAY = 6
MIN_SECONDS_BETWEEN_LOGINS = 90 * 60
MAX_SSO_TIMEOUTS_PER_DAY = 3


def read_captcha(path):
    engine = os.getenv('TACTICAL_OCR_ENGINE', 'tesseract')
    if engine == 'ollama':
        return read_captcha_with_ollama(path, TACTICAL_CAPTCHA, captcha_models('TACTICAL_CAPTCHA_OLLAMA_MODELS'))
    if engine == 'rapidocr':
        return read_rapid_captcha(path)
    import pytesseract
    from PIL import Image
    image = Image.open(path).convert('RGB')
    readings = []
    for mode in (7, 8):
        data = pytesseract.image_to_data(image, config=f'--psm {mode}',
                                       output_type=pytesseract.Output.DICT)
        tokens = [(text.strip(), float(conf)) for text, conf in zip(data['text'], data['conf']) if text.strip()]
        text = ''.join(token for token, _ in tokens)
        if not tokens or min(conf for _, conf in tokens) < 85 or not re.fullmatch('[A-Za-z0-9]{3,8}', text):
            raise RuntimeError('CAPTCHA belum terbaca meyakinkan; perlu bantuan owner.')
        readings.append(text)
    if readings[0] != readings[1]:
        raise RuntimeError('Hasil OCR CAPTCHA berbeda; login tidak dikirim.')
    return readings[0]


def read_rapid_captcha(path):
    import subprocess
    runtime = Path(__file__).resolve().parent / '.runtime' / 'tactical_ocr'
    env = dict(os.environ, PYTHONPATH=str(runtime), OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1')
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--ocr', str(path)],
                            env=env, capture_output=True, text=True, timeout=45)
    if result.returncode or not re.fullmatch('[A-Za-z0-9]{3,8}', result.stdout.strip()):
        raise RuntimeError('OCR CAPTCHA belum pasti atau runtime gagal; login tidak dikirim.')
    return result.stdout.strip()


def _rapid_captcha_worker(path):
    from PIL import Image
    runtime = Path(__file__).resolve().parent / '.runtime' / 'tactical_ocr'
    if str(runtime) not in sys.path:
        sys.path.insert(0, str(runtime))
    from rapidocr_onnxruntime import RapidOCR
    import numpy as np
    engine = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
    image = Image.open(path).convert('RGB')
    readings = []
    for scale in (2, 3):
        scaled = image.resize((image.width * scale, image.height * scale))
        result, _ = engine(np.asarray(scaled), use_det=False, use_cls=False, use_rec=True)
        if not result or len(result) != 1:
            raise RuntimeError('OCR CAPTCHA belum pasti; login tidak dikirim.')
        text, score = result[0][-2:]
        if float(score) < .95 or not re.fullmatch('[A-Za-z0-9]{3,8}', text):
            raise RuntimeError('Keyakinan OCR CAPTCHA rendah; login tidak dikirim.')
        readings.append(text)
    if readings[0] != readings[1]:
        raise RuntimeError('Hasil OCR CAPTCHA berbeda; login tidak dikirim.')
    return readings[0]


async def read_captcha_with_refresh(session, captcha_path):
    for attempt in range(1, CAPTCHA_READ_ATTEMPTS + 1):
        try:
            return await asyncio.to_thread(read_captcha, captcha_path)
        except RuntimeError as error:
            logger.warning('Captcha Tactical gagal dibaca (%s/%s): %s', attempt, CAPTCHA_READ_ATTEMPTS, error)
            if attempt == CAPTCHA_READ_ATTEMPTS:
                raise
            captcha_path = await session.refresh_captcha()


def is_ollama_captcha_enabled():
    return os.getenv('TACTICAL_OCR_ENGINE', 'tesseract') == 'ollama'


def read_attempts(guard, day):
    import json
    try:
        attempts = json.loads(guard.read_text())
    except (OSError, ValueError):
        return {'day': str(day), 'phase': 'success', 'logins': 0, 'last': 0, 'sso_timeouts': 0}
    if attempts.get('day') != str(day):
        return {'day': str(day), 'phase': 'success', 'logins': 0, 'last': 0, 'sso_timeouts': 0}
    return {'day': str(day), 'phase': attempts.get('phase'), 'logins': attempts.get('logins', 1),
            'last': attempts.get('last', 0), 'sso_timeouts': attempts.get('sso_timeouts', 0)}


def blocked_reason(attempts):
    if attempts['phase'] != 'success':
        return 'Login otomatis Tactical hari ini sudah gagal; perlu pemeriksaan owner.'
    if attempts['logins'] >= MAX_LOGINS_PER_DAY:
        return f'Batas {MAX_LOGINS_PER_DAY} login otomatis Tactical hari ini sudah tercapai.'
    if time.time() - attempts['last'] < MIN_SECONDS_BETWEEN_LOGINS:
        return 'Login otomatis Tactical terakhir belum 90 menit; menunggu jeda.'
    return None


async def recover(session, day):
    guard = Path(session.storage_state_path).with_name('tactical_auto_attempt.json')
    attempts = read_attempts(guard, day)
    reason = blocked_reason(attempts)
    if reason:
        return False, reason
    request = None
    try:
        write(guard, {**attempts, 'phase': 'preparing'})
        result = await session.start()
        if result.status == 'success':
            write(guard, attempts)
            return True, result.message
        if result.status != 'captcha_required' or not result.captcha_path:
            return False, 'Form login Tactical belum siap.'
        captcha = await read_captcha_with_refresh(session, result.captcha_path)
        request = begin(session.username)
        write(guard, {**attempts, 'phase': 'login_submitted'})
        result = await session.submit_captcha(captcha)
        if result.status == 'success':
            write(guard, {**attempts, 'logins': attempts['logins'] + 1, 'last': time.time()})
            return True, result.message
        if result.status == 'sso_timeout':
            sso_timeouts = attempts['sso_timeouts'] + 1
            retry_phase = 'success' if sso_timeouts < MAX_SSO_TIMEOUTS_PER_DAY else 'sso_timeout'
            write(guard, {**attempts, 'phase': retry_phase, 'sso_timeouts': sso_timeouts})
            return False, f'SSO Tactical timeout ({sso_timeouts}/{MAX_SSO_TIMEOUTS_PER_DAY}); dicoba lagi di sync berikutnya.'
        if result.status != 'otp_required':
            return False, 'Login Tactical tidak diterima; percobaan dihentikan.'
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            otp = consume(request)
            if otp:
                result = await session.submit_otp(otp)
                if result.status == 'success':
                    write(guard, {**attempts, 'logins': attempts['logins'] + 1, 'last': time.time()})
                return result.status == 'success', result.message
            await asyncio.sleep(2)
        return False, 'OTP Tactical tidak diterima dalam 120 detik; tidak mengirim ulang login.'
    finally:
        if request:
            cancel(request)
        await session.close()


if __name__ == '__main__' and len(sys.argv) == 3 and sys.argv[1] == '--ocr':
    print(_rapid_captcha_worker(sys.argv[2]))
