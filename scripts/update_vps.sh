#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${SA_APP_DIR:-/srv/htdocs/sa-palangkaraya}"

if [[ ! -d "${APP_DIR}/.git" ]]; then
    echo "${APP_DIR} bukan Git repository." >&2
    exit 1
fi

cd "${APP_DIR}"
git fetch origin main
git checkout main
git pull --ff-only origin main

"${APP_DIR}/.venv/bin/python" -m pip install \
    --disable-pip-version-check \
    -r requirements.txt

"${APP_DIR}/.venv/bin/python" -m py_compile \
    bot.py web_app.py postgres_store.py otp_relay.py

"${APP_DIR}/.venv/bin/python" scripts/apply_database_migrations.py

sudo -n /bin/systemctl restart \
    sa-bot.service sa-web.service sa-otp-relay.service

echo "VPS update selesai."
