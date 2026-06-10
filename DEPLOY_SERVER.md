# Deploy Server dengan MobaXterm + GitHub

## Deploy Web ke cPanel Python Application (ArenHost)

Mode ini khusus untuk dashboard Flask. Bot Telegram, OTP relay, scheduler,
Playwright KPRO/WFM/Tactical, dan proses otomatis jangka panjang tetap harus
dijalankan pada VPS atau komputer yang selalu hidup. Shared hosting dapat
mematikan proses background kapan saja.

### Konfigurasi Python Selector

Isi aplikasi cPanel:

```text
Python version: 3.11
Application root: public_html/apps_ta_palangkaraya
Application URL: sa-palangkaraya.telkomakses-borneo.id
Application startup file: passenger_wsgi.py
Application Entry point: application
```

Jangan menggunakan `web_app.py` sebagai startup file langsung. Passenger akan
memuat objek Flask bernama `application` dari `passenger_wsgi.py`.

### Buat paket upload

Di PowerShell laptop:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_cpanel_package.ps1
```

Upload ZIP terbaru dari folder `artifacts`, lalu extract langsung ke:

```text
/home/telkomak/public_html/apps_ta_palangkaraya
```

Pastikan hasil extract tidak membentuk folder tambahan di dalam application
root. File berikut harus langsung terlihat di application root:

```text
passenger_wsgi.py
web_app.py
requirements-cpanel.txt
templates/
static/
```

### Install dependency

Buka Terminal cPanel dan jalankan:

```bash
source /home/telkomak/virtualenv/public_html/apps_ta_palangkaraya/3.11/bin/activate
cd /home/telkomak/public_html/apps_ta_palangkaraya
python -m pip install --upgrade pip
python -m pip install -r requirements-cpanel.txt
```

### Environment

Salin `.env.cpanel.example` menjadi `.env`, lalu isi secret melalui File
Manager atau Environment Variables pada Python Selector. Jangan upload `.env`
dari laptop karena berisi konfigurasi lokal dan credential lain.

Minimal yang wajib:

```env
WEB_SECRET_KEY=nilai-acak-yang-panjang
DATABASE_URL=postgresql://...
DB_SCHEMA=bot_sa
DB_READ_ENABLED=true
DB_WRITE_ENABLED=true
TELEGRAM_BOT_TOKEN=...
TELEGRAM_OWNER_CHAT_ID=...
```

Untuk shared hosting, nonaktifkan automation browser dan Google Sheets write
sesuai `.env.cpanel.example`.

### Restart dan test

Klik `RESTART` pada Python Selector, lalu buka:

```text
https://sa-palangkaraya.telkomakses-borneo.id/health
```

Status berhasil jika HTTP 200 dan JSON menunjukkan:

```json
{"app":"ok","database":{"ok":true},"status":"ok"}
```

Jika muncul HTTP 500, periksa:

```text
/home/telkomak/public_html/apps_ta_palangkaraya/stderr.log
```

atau menu Metrics > Errors di cPanel.

Panduan ini untuk menjalankan:

- `bot.py` sebagai Telegram bot 24 jam
- `web_app.py` sebagai dashboard web
- server Linux Ubuntu/Debian
- akses SSH melalui MobaXterm

## 1. Persiapan GitHub

Di laptop project:

```powershell
cd /d C:\Users\ASUS\OneDrive\Documents\amie
git init
git add .
git commit -m "Initial bot + web setup"
git branch -M main
git remote add origin https://github.com/USERNAME/NAMA-REPO.git
git push -u origin main
```

Catatan:

- Pastikan `credentials.json` **tidak** ikut masuk GitHub
- Pastikan `.env` **tidak** ikut masuk GitHub
- Yang aman di-push adalah `.env.example`
- Kalau GitHub minta login, gunakan `Personal Access Token` atau SSH key

### Opsi yang lebih aman: SSH GitHub

Di laptop/server:

```bash
ssh-keygen -t ed25519 -C "email-kamu@example.com"
cat ~/.ssh/id_ed25519.pub
```

Lalu salin public key itu ke GitHub:

- `GitHub > Settings > SSH and GPG keys > New SSH key`

Setelah itu remote repo bisa dibuat seperti ini:

```bash
git remote add origin git@github.com:USERNAME/NAMA-REPO.git
```

## 2. Login ke Server dengan MobaXterm

1. Buka MobaXterm
2. Klik `Session`
3. Pilih `SSH`
4. Isi:
   - `Remote host`: IP server
   - `Specify username`: `root` atau user server
5. Klik `OK`

Catatan:

- MobaXterm hanya alat untuk masuk ke server
- Bot tetap jalan di server Linux, bukan di dalam MobaXterm

## Cutover Laptop ke VPS Tanpa Bot Ganda

Arsitektur production:

```text
ArenHost cPanel  -> web dashboard publik
Supabase         -> database utama
VPS              -> bot Telegram, scheduler, OTP relay, KPRO/WFM/Tactical
Laptop           -> development dan cadangan saja
```

### 1. Clone repository ke VPS

```bash
sudo mkdir -p /opt/sa-palangkaraya
sudo chown -R "$USER:$USER" /opt/sa-palangkaraya
git clone git@github.com:mnoor88150034/SA-PALANGKARAYA.git /opt/sa-palangkaraya
cd /opt/sa-palangkaraya
```

### 2. Install tetapi jangan start service

```bash
sudo bash scripts/install_vps.sh
```

Installer sengaja tidak menyalakan service supaya token bot belum dipakai dua mesin.

### 3. Buat environment VPS

```bash
sudo -u "$USER" cp .env.vps.example .env
nano .env
chmod 600 .env
```

Isi credential asli langsung di VPS. Jangan kirim `.env` melalui GitHub.

### 4. Salin credential dan session dari laptop

Jalankan dari PowerShell laptop, ganti `IP_VPS` dan `ubuntu` sesuai server:

```powershell
scp credentials.json ubuntu@IP_VPS:/opt/sa-palangkaraya/credentials.json
scp sessions/otp_relay.session ubuntu@IP_VPS:/opt/sa-palangkaraya/sessions/
scp sessions/kpro_storage_state.json ubuntu@IP_VPS:/opt/sa-palangkaraya/sessions/
scp sessions/tactical_storage_state.json ubuntu@IP_VPS:/opt/sa-palangkaraya/sessions/
```

Session WFM berbasis profil browser Windows biasanya tidak portabel ke Linux. Login WFM/BIMA perlu dilakukan ulang satu kali di VPS. OTP relay dan storage state JSON biasanya dapat dipindahkan, tetapi tetap perlu dites.

### 5. Validasi sebelum cutover

```bash
cd /opt/sa-palangkaraya
bash scripts/verify_vps.sh
```

Jangan start `sa-bot` jika bot laptop masih aktif.

### 6. Cutover

Di laptop, hentikan bot dan OTP relay. Web lokal boleh tetap hidup untuk development.

Di VPS:

```bash
sudo systemctl enable sa-bot sa-otp-relay
sudo systemctl start sa-bot sa-otp-relay
sudo systemctl status sa-bot --no-pager
sudo systemctl status sa-otp-relay --no-pager
```

Tes `/ping`, `/sessionstatus`, dan penerimaan OTP dari Telegram.

### 7. Update VPS berikutnya

Setelah push GitHub:

```bash
cd /opt/sa-palangkaraya
bash scripts/update_vps.sh
```

Pantau log:

```bash
sudo journalctl -u sa-bot -f
sudo journalctl -u sa-otp-relay -f
```

## 3. Install Paket Dasar di Server

```bash
sudo apt update
sudo apt install -y python3 python3-pip python3-venv git nginx
```

## 4. Clone Project dari GitHub

```bash
cd /opt
sudo git clone https://github.com/USERNAME/NAMA-REPO.git absen-lensa
sudo chown -R $USER:$USER /opt/absen-lensa
cd /opt/absen-lensa
```

## 5. Buat Virtual Environment

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## 6. Siapkan File Rahasia

### `.env`

```bash
cp .env.example .env
nano .env
```

Isi nilai asli:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_GROUP_CHAT_ID`
- `TELEGRAM_OWNER_CHAT_ID`
- `DATABASE_URL` dari Supabase project aktif
- `GOOGLE_SERVICE_ACCOUNT_FILE`
- `WEB_SECRET_KEY`
- provider AI yang dipakai

Konfigurasi database utama:

```env
DB_SCHEMA=bot_sa
DB_READ_ENABLED=true
DB_WRITE_ENABLED=true
DB_DUAL_WRITE_ENABLED=false
DB_CONNECT_TIMEOUT_SECONDS=5
DB_STATEMENT_TIMEOUT_SECONDS=15000
GSHEET_READ_FALLBACK_ENABLED=true
GSHEET_WRITE_BACKUP_ENABLED=false
GSHEET_SYNC_NON_BLOCKING=true
```

Untuk mengurangi beban Google Sheets pada production, biarkan ini mati kecuali sedang export/backfill:

```env
FORM_ABSEN_GSHEET_WRITE_ENABLED=false
LOG_SHEET_WRITE_ENABLED=false
WFM_SYNC_TO_GSHEET=false
KPRO_SYNC_TO_GSHEET=false
KPRO_COPY_ENDSTATED_SYNC_ENABLED=false
```

### `credentials.json`

Upload file `credentials.json` ke server, lalu letakkan di:

```bash
/opt/absen-lensa/credentials.json
```

Kalau path file berbeda, samakan nilainya di `.env`:

```bash
GOOGLE_SERVICE_ACCOUNT_FILE=/opt/absen-lensa/credentials.json
```

## 7. Test Manual

### Jalankan migration Supabase

```bash
python scripts/apply_supabase_migrations.py
python scripts/sync_data_sheet_to_supabase.py
python scripts/health_check.py
```

Jika `sync_data_sheet_to_supabase.py` menampilkan `DATA_SHEET_TIMEOUT_USING_CACHE`, artinya Google Sheets sedang kena timeout/quota dan import memakai cache lokal terakhir. Bot dan web tetap berjalan dari Supabase.

### Test bot

```bash
cd /opt/absen-lensa
source .venv/bin/activate
python bot.py
```

Kalau bot sudah normal, hentikan dengan `Ctrl + C`.

### Test web

```bash
cd /opt/absen-lensa
source .venv/bin/activate
gunicorn web_app:app --bind 127.0.0.1:5000
```

Kalau normal, hentikan dengan `Ctrl + C`.

## 8. Jalankan Bot dengan systemd

Template service sudah tersedia di repo:

- `deploy/systemd/absen-bot.service`

Salin ke systemd:

```bash
sudo cp deploy/systemd/absen-bot.service /etc/systemd/system/absen-bot.service
sudo nano /etc/systemd/system/absen-bot.service
```

Sesuaikan minimal:

- `User=ubuntu` menjadi user Linux kamu jika berbeda
- `WorkingDirectory` jika repo tidak ada di `/opt/absen-lensa`

Lalu aktifkan:

```bash
sudo systemctl daemon-reload
sudo systemctl enable absen-bot
sudo systemctl start absen-bot
sudo systemctl status absen-bot
```

## 9. Jalankan Web dengan systemd

Template service sudah tersedia di repo:

- `deploy/systemd/absen-web.service`

Salin ke systemd:

```bash
sudo cp deploy/systemd/absen-web.service /etc/systemd/system/absen-web.service
sudo nano /etc/systemd/system/absen-web.service
```

Sesuaikan minimal:

- `User=ubuntu` menjadi user Linux kamu jika berbeda
- `WorkingDirectory` jika repo tidak ada di `/opt/absen-lensa`

Aktifkan:

```bash
sudo systemctl daemon-reload
sudo systemctl enable absen-web
sudo systemctl start absen-web
sudo systemctl status absen-web
```

## 10. Hubungkan dengan Nginx

Template Nginx sudah tersedia di repo:

- `deploy/nginx/absen-lensa.conf`

Salin:

```bash
sudo cp deploy/nginx/absen-lensa.conf /etc/nginx/sites-available/absen-lensa
sudo nano /etc/nginx/sites-available/absen-lensa
```

Jika nanti kamu punya domain, ganti:

- `server_name _;`

menjadi:

- `server_name domainkamu.com;`

Aktifkan:

```bash
sudo ln -s /etc/nginx/sites-available/absen-lensa /etc/nginx/sites-enabled/absen-lensa
sudo nginx -t
sudo systemctl restart nginx
```

Kalau server pakai firewall UFW:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw enable
```

Setelah itu dashboard bisa diakses lewat:

```text
http://IP_SERVER
```

## 11. Update Project dari GitHub

Saat ada perubahan baru:

```bash
cd /opt/absen-lensa
git pull origin main
source .venv/bin/activate
pip install -r requirements.txt
sudo systemctl restart absen-bot
sudo systemctl restart absen-web
```

## Deployment GitHub ke ArenHost cPanel

Project memakai pull deployment:

1. Perubahan dibuat dan dites di laptop.
2. Commit dan push ke repository GitHub `SA-PALANGKARAYA`.
3. Di cPanel buka **Git Version Control**.
4. Pilih repository lalu buka **Manage > Pull or Deploy**.
5. Klik **Update from Remote**.
6. Klik **Deploy HEAD Commit**.

File `.cpanel.yml` menjalankan `scripts/deploy_cpanel.sh`. Skrip tersebut:

- menyalin kode web ke `/home/telkomak/public_html/apps_ta_palangkaraya`;
- tidak menyalin atau menghapus `.env` production;
- menginstal `requirements-cpanel.txt`;
- menjalankan compile check Python;
- menyentuh `tmp/restart.txt` agar Passenger restart otomatis.

### Setup repository cPanel pertama kali

Untuk repository private, buat deploy key dari Terminal cPanel:

```bash
mkdir -p ~/.ssh
chmod 700 ~/.ssh
ssh-keygen -t ed25519 -f ~/.ssh/sa_palangkaraya_github -C "arenhost-sa-palangkaraya"
cat ~/.ssh/sa_palangkaraya_github.pub
```

Tambahkan public key tersebut di GitHub:

```text
Repository > Settings > Deploy keys > Add deploy key
```

Deploy key cukup read-only. Kemudian buat `~/.ssh/config`:

```text
Host github-sa-palangkaraya
    HostName github.com
    User git
    IdentityFile ~/.ssh/sa_palangkaraya_github
    IdentitiesOnly yes
```

Atur permission dan tes:

```bash
chmod 600 ~/.ssh/config
ssh -T git@github-sa-palangkaraya
```

Di **Git Version Control > Create**, gunakan:

```text
Clone URL: git@github-sa-palangkaraya:mnoor88150034/SA-PALANGKARAYA.git
Repository Path: repositories/sa-palangkaraya
Repository Name: SA PALANGKARAYA
```

## 12. Perintah Monitoring Penting

### Status service

```bash
sudo systemctl status absen-bot
sudo systemctl status absen-web
```

### Lihat log live

```bash
sudo journalctl -u absen-bot -f
sudo journalctl -u absen-web -f
```

### Restart cepat

```bash
sudo systemctl restart absen-bot
sudo systemctl restart absen-web
```

### Health check aplikasi

```bash
curl http://127.0.0.1:5000/health
```

Gunakan `http://127.0.0.1:5000/health?check_google=1` hanya untuk tes manual Google Sheets. Jangan jadikan health check otomatis karena bisa menghabiskan quota Sheets.

### Aktifkan login web

Buat hash password:

```bash
python -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('GANTI_PASSWORD_KUAT'))"
```

Isi `.env`:

```env
WEB_AUTH_ENABLED=true
WEB_LOGIN_USERNAME=operator
WEB_LOGIN_PASSWORD=
WEB_LOGIN_PASSWORD_HASH=HASIL_HASH_DARI_PERINTAH_DI_ATAS
WEB_SESSION_HOURS=12
WEB_SESSION_COOKIE_SECURE=true
```

Gunakan `WEB_SESSION_COOKIE_SECURE=true` hanya jika web sudah dibuka melalui HTTPS. Restart service web setelah mengubah `.env`.

### Recovery jika Google Sheets timeout

```bash
python scripts/health_check.py
sudo systemctl restart absen-bot
sudo systemctl restart absen-web
```

Pastikan Supabase tetap `ok`; Google Sheets cukup fallback/export.

### Recovery jika Supabase down

1. Cek status project Supabase dari dashboard.
2. Jalankan ulang `python scripts/apply_supabase_migrations.py` setelah DB pulih.
3. Jalankan `python scripts/health_check.py`.
4. Restart service bot dan web.

## 13. Rekomendasi Jujur

- Untuk testing awal, `screen` atau `tmux` boleh
- Untuk production, lebih baik pakai `systemd`, bukan `screen`
- Untuk web, lebih baik `gunicorn + nginx`, bukan `python web_app.py`
- Sebelum push ke GitHub, rotate token Telegram kalau sebelumnya pernah bocor
