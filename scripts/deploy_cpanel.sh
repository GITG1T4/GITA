#!/usr/bin/env bash
set -euo pipefail

DEPLOY_PATH="/home/telkomak/public_html/apps_ta_palangkaraya"
VENV_PATH="/home/telkomak/virtualenv/public_html/apps_ta_palangkaraya/3.11"
PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-/home/telkomak/.cache/ms-playwright}"

if [[ ! -d "${DEPLOY_PATH}" ]]; then
    echo "Application root tidak ditemukan: ${DEPLOY_PATH}" >&2
    exit 1
fi

if [[ ! -x "${VENV_PATH}/bin/python" ]]; then
    echo "Python virtualenv tidak ditemukan: ${VENV_PATH}" >&2
    exit 1
fi

echo "Deploying SA Palangkaraya web..."

root_files=(
    "passenger_wsgi.py"
    "web_app.py"
    "report_snapshot_cache.py"
    "bot.py"
    "postgres_store.py"
    "bima_client.py"
    "kpro_client.py"
    "kpro_otp_relay.py"
    "kpro_n8n_bot.py"
    "kpro_n8n_sync.py"
    "tactical_client.py"
    "wfm_downloader.py"
    "otp_relay.py"
    "requirements-cpanel.txt"
    ".env.cpanel.example"
    "WEB_GUIDE.md"
    "DEPLOY_SERVER.md"
)

for file in "${root_files[@]}"; do
    if [[ -f "${file}" ]]; then
        /bin/cp -f "${file}" "${DEPLOY_PATH}/${file}"
    fi
done

for directory in static templates migrations scripts; do
    if [[ -d "${directory}" ]]; then
        /bin/rm -rf "${DEPLOY_PATH:?}/${directory}"
        /bin/cp -a "${directory}" "${DEPLOY_PATH}/${directory}"
    fi
done

"${VENV_PATH}/bin/python" -m pip install \
    --disable-pip-version-check \
    -r "${DEPLOY_PATH}/requirements-cpanel.txt"

PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH}" \
    "${VENV_PATH}/bin/python" -m playwright install chromium

"${VENV_PATH}/bin/python" -m py_compile \
    "${DEPLOY_PATH}/passenger_wsgi.py" \
    "${DEPLOY_PATH}/web_app.py" \
    "${DEPLOY_PATH}/bot.py" \
    "${DEPLOY_PATH}/kpro_otp_relay.py" \
    "${DEPLOY_PATH}/postgres_store.py"

/bin/mkdir -p "${DEPLOY_PATH}/tmp"
/bin/mkdir -p "${DEPLOY_PATH}/run" "${DEPLOY_PATH}/logs"
/bin/chmod 700 \
    "${DEPLOY_PATH}/scripts/cpanel_service.sh" \
    "${DEPLOY_PATH}/scripts/cpanel_watchdog.sh" \
    "${DEPLOY_PATH}/scripts/restart_services.sh"
/usr/bin/touch "${DEPLOY_PATH}/tmp/restart.txt"

echo "Deployment selesai. File .env production dipertahankan."
