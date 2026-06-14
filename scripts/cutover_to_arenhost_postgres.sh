#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${SA_APP_DIR:-/home/telkomak/public_html/apps_ta_palangkaraya}"
PYTHON="${SA_PYTHON:-/home/telkomak/virtualenv/public_html/apps_ta_palangkaraya/3.11/bin/python}"
ENV_FILE="${APP_DIR}/.env"
SERVICE_SCRIPT="${APP_DIR}/scripts/cpanel_service.sh"
MIGRATOR="${APP_DIR}/scripts/migrate_supabase_to_arenhost_postgres.py"
RUN_DIR="${APP_DIR}/run"
STAMP="$(date +%Y%m%d-%H%M%S)"
ENV_BACKUP="${RUN_DIR}/.env.before-arenhost-postgres-${STAMP}"
CRON_BACKUP="${RUN_DIR}/crontab.before-arenhost-postgres-${STAMP}"
SYNC_LOG="${APP_DIR}/logs/postgres-final-sync-${STAMP}.log"
CUTOVER_COMPLETE=0

mkdir -p "${RUN_DIR}" "${APP_DIR}/logs" "${APP_DIR}/tmp"
cp -p "${ENV_FILE}" "${ENV_BACKUP}"
(crontab -l 2>/dev/null || true) > "${CRON_BACKUP}"

rollback() {
    local exit_code=$?
    if [[ "${CUTOVER_COMPLETE}" -eq 0 ]]; then
        cp -p "${ENV_BACKUP}" "${ENV_FILE}" || true
        crontab "${CRON_BACKUP}" || true
        "${SERVICE_SCRIPT}" start bot >/dev/null 2>&1 || true
        touch "${APP_DIR}/tmp/restart.txt" || true
        echo "Cutover gagal; konfigurasi lama sudah dipulihkan." >&2
    fi
    exit "${exit_code}"
}
trap rollback ERR INT TERM

grep -v "scripts/cpanel_watchdog.sh" "${CRON_BACKUP}" | crontab -
"${SERVICE_SCRIPT}" stop bot

"${PYTHON}" "${MIGRATOR}" \
    --batch-size 500 \
    --tables attendance attendance_files bot_logs rekap_daily_snapshots \
    > "${SYNC_LOG}" 2>&1

"${PYTHON}" - "${ENV_FILE}" <<'PY'
from pathlib import Path
import sys

env_path = Path(sys.argv[1])
lines = env_path.read_text(encoding="utf-8").splitlines()
values = {}
for line in lines:
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or "=" not in line:
        continue
    key, value = line.split("=", 1)
    values[key.strip()] = value

source_url = values.get("DATABASE_URL", "").strip()
target_url = values.get("TARGET_DATABASE_URL", "").strip()
if not source_url or not target_url:
    raise RuntimeError("DATABASE_URL atau TARGET_DATABASE_URL belum tersedia")

replacements = {
    "DATABASE_URL": target_url,
    "DB_SSLMODE": "disable",
}
if not values.get("SOURCE_DATABASE_URL", "").strip():
    replacements["SOURCE_DATABASE_URL"] = source_url

written = set()
updated = []
for line in lines:
    if "=" not in line or line.lstrip().startswith("#"):
        updated.append(line)
        continue
    key = line.split("=", 1)[0].strip()
    if key in replacements:
        if key not in written:
            updated.append(f"{key}={replacements[key]}")
            written.add(key)
        continue
    updated.append(line)

for key, value in replacements.items():
    if key not in written:
        updated.append(f"{key}={value}")

env_path.write_text("\n".join(updated).rstrip() + "\n", encoding="utf-8")
PY

"${SERVICE_SCRIPT}" start bot
touch "${APP_DIR}/tmp/restart.txt"
crontab "${CRON_BACKUP}"

CUTOVER_COMPLETE=1
trap - ERR INT TERM
echo "CUTOVER_ARENHOST_POSTGRES_OK"
