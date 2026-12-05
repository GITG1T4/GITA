#!/usr/bin/env bash

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${SA_APP_DIR:-$(dirname "${SCRIPT_DIR}")}"

resolve_venv_dir()
{
    local relative_app_dir="${APP_DIR#"${HOME}"/}"
    local candidate
    for candidate in "${SA_VENV_DIR:-}" "${APP_DIR}/venv" "${APP_DIR}/.venv" "${HOME}/virtualenv/${relative_app_dir}"/*
    do
        if [[ -n "${candidate}" && -x "${candidate}/bin/python" ]]
        then
            echo "${candidate}"
            return 0
        fi
    done
    echo "${SA_VENV_DIR:-${APP_DIR}/venv}"
}

VENV_DIR="$(resolve_venv_dir)"
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-${HOME}/.cache/ms-playwright}"
