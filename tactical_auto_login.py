import asyncio
import re
import time
import os
import sys
from pathlib import Path
from tactical_otp_inbox import begin, consume, cancel, write


CAPTCHA_PATTERN = '[A-Za-z0-9]{3,8}'
OLLAMA_CAPTCHA_PROMPT = 'Gambar ini CAPTCHA berisi 3 sampai 8 huruf/angka. Abaikan garis pengganggu. Tulis kodenya persis.'


def read_captcha(path):
    engine = os.getenv('TACTICAL_OCR_ENGINE', 'tesseract')
    if engine == 'ollama':
        return read_ollama_captcha(path)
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


def read_ollama_captcha(path):
    import base64
    base_url = os.getenv('OLLAMA_BASE_URL', 'http://127.0.0.1:11434').rstrip('/').removesuffix('/v1')
    models = [model.strip() for model in os.getenv('TACTICAL_CAPTCHA_OLLAMA_MODELS', 'qwen3.5:4b,qwen3.5:9b').split(',') if model.strip()]
    image_base64 = base64.b64encode(Path(path).read_bytes()).decode()
    readings = [_ask_ollama_captcha(base_url, model, image_base64) for model in models]
    if not readings or len(set(readings)) != 1:
        raise RuntimeError('Hasil OCR CAPTCHA berbeda; login tidak dikirim.')
    return readings[0]


def _ask_ollama_captcha(base_url, model, image_base64):
    import json
    import urllib.request
    request_body = json.dumps({
        'model': model,
        'stream': False,
        'think': False,
        'options': {'temperature': 0},
        'format': {'type': 'object', 'properties': {'captcha': {'type': 'string'}}, 'required': ['captcha']},
        'messages': [{'role': 'user', 'content': OLLAMA_CAPTCHA_PROMPT, 'images': [image_base64]}],
    }).encode()
    request = urllib.request.Request(f'{base_url}/api/chat', data=request_body, headers={'Content-Type': 'application/json'})
    timeout_seconds = int(os.getenv('TACTICAL_CAPTCHA_OLLAMA_TIMEOUT_SECONDS', '90'))
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            captcha = json.loads(json.load(response)['message']['content'])['captcha'].strip()
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise RuntimeError('OCR CAPTCHA Ollama gagal; login tidak dikirim.') from error
    if not re.fullmatch(CAPTCHA_PATTERN, captcha):
        raise RuntimeError('OCR CAPTCHA Ollama belum pasti; login tidak dikirim.')
    return captcha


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


def is_ollama_captcha_enabled():
    return os.getenv('TACTICAL_OCR_ENGINE', 'tesseract') == 'ollama'


async def wait_for_otp(request, wait_seconds):
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        otp = consume(request)
        if otp:
            return otp
        await asyncio.sleep(2)
    return None


async def complete_login_automatically(session, result, captcha_attempts=2, step_timeout_seconds=90, otp_wait_seconds=120):
    request = None
    try:
        for _ in range(captcha_attempts):
            if result.status != 'captcha_required' or not result.captcha_path:
                break
            try:
                captcha = await asyncio.to_thread(read_captcha, result.captcha_path)
            except RuntimeError:
                return result
            if request:
                cancel(request)
            request = begin(session.username)
            result = await asyncio.wait_for(session.submit_captcha(captcha), timeout=step_timeout_seconds)
        if result.status == 'otp_required' and request:
            otp = await wait_for_otp(request, otp_wait_seconds)
            if otp:
                result = await asyncio.wait_for(session.submit_otp(otp), timeout=step_timeout_seconds)
        return result
    finally:
        if request:
            cancel(request)


async def recover(session, day):
    guard = Path(session.storage_state_path).with_name('tactical_auto_attempt.json')
    import json
    try:
        if json.loads(guard.read_text())['day'] == str(day):
            return False, 'Percobaan otomatis hari ini sudah digunakan; perlu pemeriksaan owner.'
    except (OSError, ValueError, KeyError):
        pass
    request = None
    try:
        write(guard, {'day': str(day), 'phase': 'preparing'})
        result = await session.start()
        if result.status == 'success':
            return True, result.message
        if result.status != 'captcha_required' or not result.captcha_path:
            return False, 'Form login Tactical belum siap.'
        captcha = await asyncio.to_thread(read_captcha, result.captcha_path)
        request = begin(session.username)
        write(guard, {'day': str(day), 'phase': 'login_submitted'})
        result = await session.submit_captcha(captcha)
        if result.status == 'success':
            return True, result.message
        if result.status != 'otp_required':
            return False, 'Login Tactical tidak diterima; percobaan dihentikan.'
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            otp = consume(request)
            if otp:
                result = await session.submit_otp(otp)
                return result.status == 'success', result.message
            await asyncio.sleep(2)
        return False, 'OTP Tactical tidak diterima dalam 120 detik; tidak mengirim ulang login.'
    finally:
        if request:
            cancel(request)
        await session.close()


if __name__ == '__main__' and len(sys.argv) == 3 and sys.argv[1] == '--ocr':
    print(_rapid_captcha_worker(sys.argv[2]))
