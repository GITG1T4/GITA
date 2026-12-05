#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${SA_APP_DIR:-/srv/htdocs/sa-palangkaraya}"
PYTHON="${APP_DIR}/.venv/bin/python"

if [[ ! -f "${APP_DIR}/.env" ]]; then
    echo "ERROR: ${APP_DIR}/.env belum tersedia." >&2
    exit 1
fi

echo "Compile check..."
"${PYTHON}" -m py_compile \
    "${APP_DIR}/bot.py" \
    "${APP_DIR}/web_app.py" \
    "${APP_DIR}/postgres_store.py" \
    "${APP_DIR}/otp_relay.py"

echo "Database and web health..."
cd "${APP_DIR}"
"${PYTHON}" scripts/health_check.py

echo "Session files..."
for file in \
    "sessions/otp_relay.session" \
    "sessions/kpro_storage_state.json" \
    "sessions/tactical_storage_state.json"; do
    if [[ -f "${APP_DIR}/${file}" ]]; then
        echo "OK: ${file}"
    else
        echo "OPTIONAL/MISSING: ${file}"
    fi
done

echo "VPS verification selesai. Service belum diubah."
