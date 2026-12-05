import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from gita.clients.captcha_ocr import KPRO_CAPTCHA, TACTICAL_CAPTCHA, ask_ollama_captcha, encode_image, read_captcha_with_ollama


def ollama_response(content):
    return io.BytesIO(json.dumps({'message': {'content': content}}).encode())


class CaptchaOcrTests(unittest.TestCase):
    def test_all_models_must_agree(self):
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / 'captcha.png'
            image_path.write_bytes(b'png')
            with patch('gita.clients.captcha_ocr.ask_ollama_captcha', side_effect=['HOR', 'HOR']) as ask:
                self.assertEqual(read_captcha_with_ollama(image_path, TACTICAL_CAPTCHA, ['small', 'large']), 'HOR')
                self.assertEqual([call.args[1] for call in ask.call_args_list], ['small', 'large'])
            with patch('gita.clients.captcha_ocr.ask_ollama_captcha', side_effect=['HOR', 'H0R']), self.assertRaises(RuntimeError):
                read_captcha_with_ollama(image_path, TACTICAL_CAPTCHA, ['small', 'large'])

    def test_answer_must_match_portal_pattern(self):
        with patch('urllib.request.urlopen', return_value=ollama_response('{"captcha": " HOR "}')):
            self.assertEqual(ask_ollama_captcha('http://ollama', 'model', 'aW1n', TACTICAL_CAPTCHA), 'HOR')
        with patch('urllib.request.urlopen', return_value=ollama_response('{"captcha": "50224"}')):
            self.assertEqual(ask_ollama_captcha('http://ollama', 'model', 'aW1n', KPRO_CAPTCHA), '50224')
        rejected = [
            (TACTICAL_CAPTCHA, '{"captcha": "H R"}'),
            (TACTICAL_CAPTCHA, 'bukan json'),
            (TACTICAL_CAPTCHA, '{"kode": "HOR"}'),
            (KPRO_CAPTCHA, '{"captcha": "5022A"}'),
            (KPRO_CAPTCHA, '{"captcha": "5022"}'),
        ]
        for profile, content in rejected:
            with patch('urllib.request.urlopen', return_value=ollama_response(content)), self.assertRaises(RuntimeError):
                ask_ollama_captcha('http://ollama', 'model', 'aW1n', profile)
        with patch('urllib.request.urlopen', side_effect=OSError('timeout')), self.assertRaises(RuntimeError):
            ask_ollama_captcha('http://ollama', 'model', 'aW1n', TACTICAL_CAPTCHA)

    def test_kpro_image_is_enlarged_before_reading(self):
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / 'captcha.png'
            Image.new('RGB', (200, 50), 'white').save(image_path)
            enlarged = Image.open(io.BytesIO(base64.b64decode(encode_image(image_path, KPRO_CAPTCHA.scale))))
            self.assertEqual(enlarged.size, (600, 150))
