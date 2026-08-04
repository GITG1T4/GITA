#!/usr/bin/env bash
set -u

APP_DIR="${SA_APP_DIR:-/home/telkomak/public_html/apps_ta_palangkaraya}"
VENV_DIR="${SA_VENV_DIR:-/home/telkomak/virtualenv/public_html/apps_ta_palangkaraya/3.11}"
PYTHON="${VENV_DIR}/bin/python"
RUN_DIR="${APP_DIR}/run"
LOG_DIR="${APP_DIR}/logs"
ENV_FILE="${APP_DIR}/.env"
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-/home/telkomak/.cache/ms-playwright}"

mkdir -p "${RUN_DIR}" "${LOG_DIR}"

service_script() {
    case "$1" in
        bot) echo "bot.py" ;;
        otp) echo "otp_relay.py" ;;
        *) return 1 ;;
    esac
}

pid_file() {
    echo "${RUN_DIR}/$1.pid"
}

lock_file() {
    echo "${RUN_DIR}/$1.lock"
}

log_file() {
    echo "${LOG_DIR}/$1.log"
}

read_pid() {
    local file
    file="$(pid_file "$1")"
    [[ -f "${file}" ]] && tr -dc '0-9' < "${file}"
}

is_running() {
    local name="$1"
    local pid
    pid="$(read_pid "${name}")"
    [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null
}

rotate_log() {
    local file
    file="$(log_file "$1")"
    if [[ -f "${file}" ]] && [[ "$(stat -c %s "${file}" 2>/dev/null || echo 0)" -gt 10485760 ]]; then
        mv -f "${file}" "${file}.1"
    fi
}

start_service() {
    local name="$1"
    local script
    script="$(service_script "${name}")" || {
        echo "Service tidak dikenal: ${name}" >&2
        return 2
    }

    if [[ "${name}" == "otp" ]] && [[ -f "${ENV_FILE}" ]]; then
        local otp_enabled
        otp_enabled="$(
            grep -E '^[[:space:]]*OTP_RELAY_ENABLED=' "${ENV_FILE}" \
                | tail -n 1 \
                | cut -d= -f2- \
                | tr -d '[:space:]' \
                | tr '[:upper:]' '[:lower:]'
        )"
        if [[ "${otp_enabled}" != "true" && "${otp_enabled}" != "1" && "${otp_enabled}" != "yes" ]]; then
            echo "otp disabled by OTP_RELAY_ENABLED"
            return 0
        fi
    fi

    if is_running "${name}"; then
        echo "${name} already running pid=$(read_pid "${name}")"
        return 0
    fi

    rm -f "$(pid_file "${name}")"
    rotate_log "${name}"
    cd "${APP_DIR}" || return 1

    nohup setsid flock -n "$(lock_file "${name}")" \
        "${PYTHON}" "${APP_DIR}/${script}" \
        >> "$(log_file "${name}")" 2>&1 < /dev/null &
    # setsid membuat wrapper flock sebagai pemimpin process group. Simpan PID
    # wrapper, bukan PID child Python, supaya stop/restart dapat menghentikan
    # seluruh tree (Python, Playwright, dan Chromium) secara konsisten.
    local pid=$!
    echo "${pid}" > "$(pid_file "${name}")"
    sleep 2

    if kill -0 "${pid}" 2>/dev/null; then
        echo "${name} started pid=${pid}"
        return 0
    fi

    rm -f "$(pid_file "${name}")"
    echo "${name} failed to start; check $(log_file "${name}")" >&2
    return 1
}

stop_service() {
    local name="$1"
    local pid
    local pgid
    pid="$(read_pid "${name}")"
    if [[ -z "${pid}" ]]; then
        echo "${name} not running"
        return 0
    fi

    if kill -0 "${pid}" 2>/dev/null; then
        # Kompatibel dengan PID file lama yang pernah menyimpan PID child:
        # ambil process-group aktual, lalu hentikan seluruh tree sekaligus.
        pgid="$(ps -o pgid= -p "${pid}" 2>/dev/null | tr -d '[:space:]')"
        if [[ -n "${pgid}" ]]; then
            kill -TERM -- "-${pgid}" 2>/dev/null || true
        else
            kill -TERM "${pid}" 2>/dev/null || true
        fi
        for _ in 1 2 3 4 5 6 7 8 9 10; do
            kill -0 "${pid}" 2>/dev/null || break
            sleep 1
        done
        if kill -0 "${pid}" 2>/dev/null; then
            if [[ -n "${pgid}" ]]; then
                kill -KILL -- "-${pgid}" 2>/dev/null || true
            else
                kill -KILL "${pid}" 2>/dev/null || true
            fi
        fi
    fi
    rm -f "$(pid_file "${name}")"
    echo "${name} stopped"
}

status_service() {
    local name="$1"
    if is_running "${name}"; then
        echo "${name} running pid=$(read_pid "${name}")"
        return 0
    fi
    rm -f "$(pid_file "${name}")"
    echo "${name} stopped"
    return 1
}

action="${1:-status}"
name="${2:-all}"

case "${action}" in
    start)
        if [[ "${name}" == "all" ]]; then
            start_service bot
            start_service otp
        else
            start_service "${name}"
        fi
        ;;
    stop)
        if [[ "${name}" == "all" ]]; then
            stop_service otp
            stop_service bot
        else
            stop_service "${name}"
        fi
        ;;
    restart)
        if [[ "${name}" == "all" ]]; then
            stop_service otp
            stop_service bot
            start_service bot
            start_service otp
        else
            stop_service "${name}"
            start_service "${name}"
        fi
        ;;
    status)
        if [[ "${name}" == "all" ]]; then
            status_service bot || true
            status_service otp || true
        else
            status_service "${name}"
        fi
        ;;
    *)
        echo "Usage: $0 {start|stop|restart|status} {bot|otp|all}" >&2
        exit 2
        ;;
esac
