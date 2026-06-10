from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv


APP_ROOT = Path(__file__).resolve().parent
os.chdir(APP_ROOT)

if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

load_dotenv(APP_ROOT / ".env", encoding="utf-8-sig")

from web_app import app as application

