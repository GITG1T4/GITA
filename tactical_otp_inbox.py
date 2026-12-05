import json
import os
import time
import uuid
from pathlib import Path


def directory():
    return Path(os.getenv('TACTICAL_OTP_INBOX_DIR', 'sessions/tactical_otp'))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(value, stream)
    os.replace(temporary, path)


SUPPORTED_APPS = ('TACTICALPRO', 'KPRO')


def request_path(app):
    return directory() / ('request.json' if app == 'TACTICALPRO' else f'request-{app.lower()}.json')


def begin(nik, app='TACTICALPRO'):
    request = {'id': uuid.uuid4().hex, 'nik': str(nik), 'app': app, 'started': time.time()}
    write(request_path(app), request)
    return request


def deliver(nik, app, otp, message_timestamp):
    if app not in SUPPORTED_APPS or len(otp) != 6 or not otp.isdigit():
        return False
    try:
        request = json.loads(request_path(app).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    now = time.time()
    if str(nik) != request['nik'] or not request['started'] <= message_timestamp <= now + 5:
        return False
    if now - request['started'] > 180:
        return False
    write(directory() / (request['id'] + '.json'), {'otp': otp})
    return True


def consume(request):
    path = directory() / (request['id'] + '.json')
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    path.unlink(missing_ok=True)
    cancel(request)
    if time.time() - request['started'] <= 180:
        return value.get('otp')
    return None


def cancel(request):
    path = request_path(request.get('app', 'TACTICALPRO'))
    try:
        current = json.loads(path.read_text(encoding='utf-8'))
        if current['id'] == request['id']:
            path.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass
    (directory() / (request['id'] + '.json')).unlink(missing_ok=True)
