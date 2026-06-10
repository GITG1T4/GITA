#!/usr/bin/env bash
set -euo pipefail

MODE="${1:-all}"
DELAY_SECONDS="${2:-5}"

sleep "${DELAY_SECONDS}"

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
