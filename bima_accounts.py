"""Explicit BIMA profile selection; never rotate accounts on export rejection."""
import hashlib
import json
import os
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
STATE = ROOT / 'run' / 'bima_account.json'
TZ = ZoneInfo('Asia/Jakarta')


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data), encoding='utf-8')
    temp.chmod(0o600)
    temp.replace(path)


def profile(number, base, env=None):
    env = os.environ if env is None else env
    if str(number) not in {'1', '2'}:
        raise ValueError('Pilih akun 1 atau 2.')
    number = str(number)
    if number == '1':
        return dict(base, number='1')
    directory = Path(env.get('WFM_ACCOUNT_2_USER_DATA_DIR') or str(ROOT / '.wfm-browser-account2'))
    if directory.resolve() == Path(base['WFM_USER_DATA_DIR']).resolve():
        raise ValueError('Direktori sesi akun 2 harus berbeda dari akun 1.')
    return dict(number='2', WFM_USERNAME=env.get('WFM_ACCOUNT_2_USERNAME', ''),
                WFM_PASSWORD=env.get('WFM_ACCOUNT_2_PASSWORD', ''),
                WFM_USER_DATA_DIR=directory,
                WFM_STORAGE_STATE=str(directory / 'storage_state.json'),
                WFM_LOGIN_SCREENSHOT_DIR=ROOT / 'uploads' / 'wfm-login-account2',
                BIMA_TOTP_CONFIG_FILE=env.get('BIMA_ACCOUNT_2_TOTP_CONFIG_FILE') or
                str(Path.home() / '.config/sa1/bima_totp_account2.json'))


def apply(config, chosen):
    for key, value in chosen.items():
        if key == 'number':
            continue
        config[key] = value
        os.environ[key] = str(value)
    config['BIMA_ACTIVE_ACCOUNT'] = chosen['number']
    os.environ['BIMA_ACTIVE_ACCOUNT'] = chosen['number']


def initialize(config):
    base = {key: config.get(key, os.getenv(key, '')) for key in
            ['WFM_USERNAME', 'WFM_PASSWORD', 'WFM_USER_DATA_DIR', 'WFM_LOGIN_SCREENSHOT_DIR']}
    base['WFM_STORAGE_STATE'] = os.getenv('WFM_STORAGE_STATE') or str(Path(base['WFM_USER_DATA_DIR']) / 'storage_state.json')
    base['BIMA_TOTP_CONFIG_FILE'] = os.getenv('BIMA_TOTP_CONFIG_FILE') or str(Path.home() / '.config/sa1/bima_totp.json')
    # apply() mutates the active process environment. A later import of bot must
    # reconstruct account 1 from the immutable .env file, never from account 2.
    source = ROOT / '.env'
    if source.is_file():
        from dotenv import dotenv_values
        values = dotenv_values(source)
        base.update(WFM_USERNAME=values.get('WFM_USERNAME') or '',
                    WFM_PASSWORD=values.get('WFM_PASSWORD') or '',
                    WFM_USER_DATA_DIR=Path(values.get('WFM_USER_DATA_DIR') or '.wfm-browser'),
                    WFM_LOGIN_SCREENSHOT_DIR=Path(values.get('WFM_LOGIN_SCREENSHOT_DIR') or 'downloads/wfm_login'),
                    WFM_STORAGE_STATE=values.get('WFM_STORAGE_STATE') or str(Path(values.get('WFM_USER_DATA_DIR') or '.wfm-browser')/'storage_state.json'),
                    BIMA_TOTP_CONFIG_FILE=values.get('BIMA_TOTP_CONFIG_FILE') or str(Path.home()/'.config/sa1/bima_totp.json'))
    config['BIMA_ACCOUNT_BASE'] = base
    selected = '1'
    try:
        selected = str(json.loads(STATE.read_text(encoding='utf-8'))['account'])
    except (OSError, ValueError, KeyError):
        pass
    if selected not in {'1', '2'}:
        selected = '1'
    chosen = profile(selected, base)
    if not chosen['WFM_USERNAME'] or not chosen['WFM_PASSWORD']:
        chosen = profile('1', base)
    apply(config, chosen)


def quota_path(username=None):
    # Separate by credential identity, not slot, so moving slots never resets a limit.
    identity = (os.getenv('WFM_USERNAME', '') if username is None else username).strip().casefold()
    key = hashlib.sha256(identity.encode()).hexdigest()[:24]
    return ROOT / 'run' / ('bima_export_quota_' + key + '.json')


def export_day_state(username=None):
    day = datetime.now(TZ).date().isoformat()
    try:
        state = json.loads(quota_path(username).read_text(encoding='utf-8'))
    except FileNotFoundError:
        state = {}
    if state.get('day') != day:
        return {'day': day, 'count': 0, 'blocked': False}
    return {'day': day, 'count': state.get('count', 0), 'blocked': state.get('blocked', 'count' not in state)}


def require_export_available(username=None):
    state = export_day_state(username)
    if state['blocked']:
        raise RuntimeError('BIMA_EXPORT_QUOTA: ekspor akun aktif ditolak WFM hari ini. Tidak mengulang atau mengganti akun otomatis.')
    if state['count'] >= 5:
        raise RuntimeError('BIMA_EXPORT_QUOTA: 5 unduhan berhasil sudah tercatat untuk akun ini hari ini.')


def record_export_success(username=None):
    state = export_day_state(username)
    state['count'] += 1
    atomic_json(quota_path(username), state)


def export_has_data_rows(path, username=None):
    """Read only the first two worksheet rows, not the entire large XML tree."""
    import zipfile
    from xml.etree import ElementTree
    validate_export(path, username)
    with zipfile.ZipFile(path) as archive:
        if 'xl/worksheets/sheet1.xml' not in archive.namelist():
            return False
        with archive.open('xl/worksheets/sheet1.xml') as source:
            count = 0
            for _, element in ElementTree.iterparse(source, events=('start',)):
                if element.tag == '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}row':
                    count += 1
                    if count > 1:
                        return True
    return False


def validate_export(path, username=None):
    path = Path(path)
    if path.stat().st_size > 65536:
        return
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (ValueError, UnicodeError):
        return
    if isinstance(data, dict) and str(data.get('code')) == '429':
        state = export_day_state(username)
        state['blocked'] = True
        atomic_json(quota_path(username), state)
        raise RuntimeError('BIMA_EXPORT_QUOTA: ' + str(data.get('message') or 'Ekspor ditolak WFM.'))
    raise RuntimeError('WFM mengirim respons JSON, bukan file Excel. Data belum diperbarui.')


async def account_command(update, context, config):
    if not config['is_primary_owner_user'](update):
        await update.effective_message.reply_text('Menu ini khusus owner utama.')
        return
    if not update.effective_chat or update.effective_chat.type != 'private':
        await update.effective_message.reply_text('Gunakan /bimaakun di chat pribadi bot.')
        return
    args = context.args or []
    if args:
        # No await between busy checks and configuration switch.
        locks = [config.get(k) for k in ['BROWSER_AUTOMATION_LOCK', 'WFM_SYNC_LOCK', 'SESSION_WATCHDOG_LOCK']]
        if config.get('BIMA_LOGIN_SESSIONS') or any(lock and lock.locked() for lock in locks):
            await update.effective_message.reply_text('BIMA/browser sedang dipakai. Selesaikan proses atau /bimaclose sebelum memilih akun.')
            return
        try:
            chosen = profile(args[0], config['BIMA_ACCOUNT_BASE'])
            if not chosen['WFM_USERNAME'] or not chosen['WFM_PASSWORD']:
                raise ValueError('Akun belum dikonfigurasi di .env. Jangan kirim password melalui chat.')
            previous = config['BIMA_ACTIVE_ACCOUNT']
            atomic_json(STATE, {'account': chosen['number'], 'previous': previous,
                               'actor': str(update.effective_user.id), 'at': datetime.now(TZ).isoformat()})
            apply(config, chosen)
        except ValueError as exc:
            await update.effective_message.reply_text(str(exc))
            return
    lines = ['Akun BIMA aktif: ' + config['BIMA_ACTIVE_ACCOUNT']]
    for number in ('1', '2'):
        item = profile(number, config['BIMA_ACCOUNT_BASE'])
        lines.append('Akun ' + number + ': ' + ('terkonfigurasi' if item['WFM_USERNAME'] and item['WFM_PASSWORD'] else 'belum dikonfigurasi'))
    lines.extend(['Pilih: /bimaakun 1 atau /bimaakun 2', 'Login akun terpilih: /bimalogin',
                  'Sesi terpisah. Tidak ada rotasi otomatis untuk melewati kuota.'])
    await update.effective_message.reply_text('\n'.join(lines))
