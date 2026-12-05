#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "Jalankan dengan sudo: sudo bash scripts/install_vps.sh" >&2
    exit 1
fi

APP_DIR="${SA_APP_DIR:-/srv/htdocs/sa-palangkaraya}"
SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_USER="${SA_APP_USER:-${SUDO_USER:-ubuntu}}"

if ! id "${APP_USER}" >/dev/null 2>&1; then
    echo "User Linux tidak ditemukan: ${APP_USER}" >&2
    exit 1
fi

echo "[1/7] Install paket dasar..."
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y \
    python3 python3-venv python3-pip git curl ca-certificates rsync \
    tesseract-ocr libgl1 libglib2.0-0

echo "[2/7] Siapkan application directory..."
mkdir -p "${APP_DIR}"
if [[ "${SOURCE_DIR}" != "${APP_DIR}" ]]; then
    rsync -a --delete \
        --exclude ".git/" \
        --exclude ".env" \
        --exclude "venv/" \
        --exclude ".venv/" \
        --exclude "downloads/" \
        --exclude "uploads/" \
        --exclude "sessions/" \
        --exclude "cache/" \
        --exclude "logs/" \
        "${SOURCE_DIR}/" "${APP_DIR}/"
fi

mkdir -p \
    "${APP_DIR}/downloads/kpro" \
    "${APP_DIR}/downloads/wfm" \
    "${APP_DIR}/downloads/wfm_login" \
    "${APP_DIR}/downloads/kpro_reports" \
    "${APP_DIR}/downloads/tactical" \
    "${APP_DIR}/uploads/wfm" \
    "${APP_DIR}/sessions" \
    "${APP_DIR}/cache" \
    "${APP_DIR}/logs"

chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}"

echo "[3/7] Buat virtualenv dan install Python dependencies..."
sudo -H -u "${APP_USER}" python3 -m venv "${APP_DIR}/.venv"
sudo -H -u "${APP_USER}" "${APP_DIR}/.venv/bin/python" -m pip install --upgrade pip wheel
sudo -H -u "${APP_USER}" "${APP_DIR}/.venv/bin/python" -m pip install -r "${APP_DIR}/requirements.txt"

echo "[4/7] Install Chromium untuk Playwright..."
sudo -H -u "${APP_USER}" "${APP_DIR}/.venv/bin/python" -m playwright install chromium
"${APP_DIR}/.venv/bin/python" -m playwright install-deps chromium

echo "[5/7] Pasang systemd service..."
for service in sa-bot sa-otp-relay sa-web; do
    sed -e "s/__APP_USER__/${APP_USER}/g" -e "s#__APP_DIR__#${APP_DIR}#g" \
        "${APP_DIR}/deploy/systemd/${service}.service" \
        > "/etc/systemd/system/${service}.service"
done

cat > /etc/sudoers.d/sa-palangkaraya-restart <<EOF
${APP_USER} ALL=(root) NOPASSWD: /bin/systemctl restart sa-bot.service
${APP_USER} ALL=(root) NOPASSWD: /bin/systemctl restart sa-web.service
${APP_USER} ALL=(root) NOPASSWD: /bin/systemctl restart sa-otp-relay.service
${APP_USER} ALL=(root) NOPASSWD: /bin/systemctl restart sa-bot.service sa-web.service sa-otp-relay.service
EOF
chmod 440 /etc/sudoers.d/sa-palangkaraya-restart

systemctl daemon-reload

echo "[6/7] Validasi kode..."
sudo -H -u "${APP_USER}" "${APP_DIR}/.venv/bin/python" -m py_compile \
    "${APP_DIR}/bot.py" \
    "${APP_DIR}/web_app.py" \
    "${APP_DIR}/postgres_store.py" \
    "${APP_DIR}/otp_relay.py"

echo "[7/7] Selesai."
echo
echo "Service sengaja BELUM dijalankan agar tidak bentrok dengan bot laptop."
echo "Berikutnya:"
echo "1. Buat ${APP_DIR}/.env"
echo "2. Salin credential dan session secara aman"
echo "3. Jalankan scripts/verify_vps.sh"
echo "4. Hentikan bot laptop"
echo "5. Enable dan start service VPS"
