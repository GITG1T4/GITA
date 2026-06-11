#!/usr/bin/env bash
set -euo pipefail

MODE="${1:-all}"
DELAY_SECONDS="${2:-5}"
APP_DIR="${SA_APP_DIR:-/home/telkomak/public_html/apps_ta_palangkaraya}"
CPANEL_SERVICE_SCRIPT="${APP_DIR}/scripts/cpanel_service.sh"

sleep "${DELAY_SECONDS}"

if [[ "${RESTART_BACKEND:-}" == "cpanel" || -x "${CPANEL_SERVICE_SCRIPT}" && ! -x /bin/systemctl ]]; then
    case "${MODE}" in
        bot|otp)
            exec "${CPANEL_SERVICE_SCRIPT}" restart "${MODE}"
            ;;
        web)
            mkdir -p "${APP_DIR}/tmp"
            touch "${APP_DIR}/tmp/restart.txt"
            exit 0
            ;;
        all)
            "${CPANEL_SERVICE_SCRIPT}" restart all
            mkdir -p "${APP_DIR}/tmp"
            touch "${APP_DIR}/tmp/restart.txt"
            exit 0
            ;;
        *)
            echo "Mode tidak dikenal: ${MODE}" >&2
            exit 2
            ;;
    esac
fi

case "${MODE}" in
    bot)
        exec sudo -n /bin/systemctl restart sa-bot.service
        ;;
    web)
        exec sudo -n /bin/systemctl restart sa-web.service
        ;;
    otp)
        exec sudo -n /bin/systemctl restart sa-otp-relay.service
        ;;
    all)
        exec sudo -n /bin/systemctl restart \
            sa-bot.service sa-web.service sa-otp-relay.service
        ;;
    *)
        echo "Mode tidak dikenal: ${MODE}" >&2
        exit 2
        ;;
esac
