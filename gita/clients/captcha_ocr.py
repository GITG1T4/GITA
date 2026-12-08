import logging
import base64
import io
import json
import os
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CaptchaProfile:
    prompt: str
    pattern: str
    scale: int


TACTICAL_CAPTCHA = CaptchaProfile(
    prompt='Gambar ini CAPTCHA berisi 3 sampai 8 huruf/angka. Abaikan garis pengganggu. Tulis kodenya persis.',
    pattern='[A-Za-z0-9]{3,8}',
    scale=1,
)
KPRO_CAPTCHA = CaptchaProfile(
    prompt='Gambar ini CAPTCHA berisi tepat 5 angka (0-9). Abaikan garis dan titik pengganggu. Tulis 5 angkanya persis dari kiri ke kanan.',
    pattern='[0-9]{5}',
    scale=3,
)


def ollama_base_url():
    return os.getenv('OLLAMA_BASE_URL', 'http://127.0.0.1:11434').rstrip('/').removesuffix('/v1')


def captcha_models(env_name):
    configured = os.getenv(env_name) or os.getenv('TACTICAL_CAPTCHA_OLLAMA_MODELS') or 'qwen3.5:4b,qwen3.5:9b'
    return [model.strip() for model in configured.split(',') if model.strip()]


def encode_image(path, scale):
    if scale <= 1:
        return base64.b64encode(Path(path).read_bytes()).decode()
    from PIL import Image
    image = Image.open(path).convert('RGB')
    enlarged = image.resize((image.width * scale, image.height * scale), Image.LANCZOS)
    buffer = io.BytesIO()
    enlarged.save(buffer, format='PNG')
    return base64.b64encode(buffer.getvalue()).decode()


def read_captcha_with_ollama(path, profile, models):
    image_base64 = encode_image(path, profile.scale)
    readings = [ask_ollama_captcha(ollama_base_url(), model, image_base64, profile) for model in models]
    if not readings or len(set(readings)) != 1:
        logger.warning('Bacaan CAPTCHA per model: %s', dict(zip(models, readings)))
        raise RuntimeError('Hasil OCR CAPTCHA berbeda; login tidak dikirim.')
    return readings[0]


def ask_ollama_captcha(base_url, model, image_base64, profile):
    request_body = json.dumps({
        'model': model,
        'stream': False,
        'think': False,
        'options': {'temperature': 0},
        'format': {
            'type': 'object',
            'properties': {'captcha': {'type': 'string', 'pattern': f'^{profile.pattern}$'}},
            'required': ['captcha'],
        },
        'messages': [{'role': 'user', 'content': profile.prompt, 'images': [image_base64]}],
    }).encode()
    request = urllib.request.Request(f'{base_url}/api/chat', data=request_body, headers={'Content-Type': 'application/json'})
    timeout_seconds = int(os.getenv('TACTICAL_CAPTCHA_OLLAMA_TIMEOUT_SECONDS', '180'))
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            captcha = json.loads(json.load(response)['message']['content'])['captcha'].strip()
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise RuntimeError('OCR CAPTCHA Ollama gagal; login tidak dikirim.') from error
    if not re.fullmatch(profile.pattern, captcha):
        raise RuntimeError('OCR CAPTCHA Ollama belum pasti; login tidak dikirim.')
    return captcha

