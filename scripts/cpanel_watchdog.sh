#!/usr/bin/env bash
set -u

APP_DIR="${SA_APP_DIR:-/home/telkomak/public_html/apps_ta_palangkaraya}"
SERVICE_SCRIPT="${APP_DIR}/scripts/cpanel_service.sh"
ENV_FILE="${APP_DIR}/.env"

if [[ ! -f "${SERVICE_SCRIPT}" ]]; then
    exit 1
fi

/bin/bash "${SERVICE_SCRIPT}" start bot >/dev/null 2>&1 || true

otp_enabled="false"
if [[ -f "${ENV_FILE}" ]]; then
    otp_enabled="$(
        grep -E '^[[:space:]]*OTP_RELAY_ENABLED=' "${ENV_FILE}" \
            | tail -n 1 \
            | cut -d= -f2- \
            | tr -d '[:space:]' \
            | tr '[:upper:]' '[:lower:]'
    )"
fi

if [[ "${otp_enabled}" == "true" || "${otp_enabled}" == "1" || "${otp_enabled}" == "yes" ]]; then
    /bin/bash "${SERVICE_SCRIPT}" start otp >/dev/null 2>&1 || true
fi
