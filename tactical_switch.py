import json
import os
import time
from pathlib import Path

from tactical_otp_inbox import write


def switch_path():
    return Path(os.getenv('TACTICAL_AUTO_LOGIN_SWITCH', 'sessions/tactical_auto_login_switch.json'))


def is_auto_login_on():
    try:
        return json.loads(switch_path().read_text(encoding='utf-8')).get('enabled') is not False
    except (OSError, ValueError, AttributeError):
        return True


def set_auto_login(enabled, changed_by):
    write(switch_path(), {'enabled': bool(enabled), 'changed_by': str(changed_by), 'changed_at': int(time.time())})
