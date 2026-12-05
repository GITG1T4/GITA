# Deploy ke Server Mana Pun

Aplikasi terdiri dari tiga proses yang membaca satu file `.env` dan satu database PostgreSQL:

| Proses | File | Fungsi |
|---|---|---|
| Bot Telegram | `bot.py` | bot, scheduler, otomasi BIMA/KPRO/Tactical, ONT |
| Web | `web_app.py` (gunicorn) atau `passenger_wsgi.py` (cPanel) | dashboard |
| OTP relay | `otp_relay.py` | meneruskan OTP login |

Tidak ada path server yang tertulis di kode. Semua lokasi diatur lewat `.env` atau dideteksi otomatis dari folder aplikasi.

## 1. Kebutuhan

- Linux (Ubuntu/Debian disarankan), Python 3.11+, Git
- PostgreSQL 13+ (di server yang sama atau terpisah)
- Nginx untuk HTTPS di depan web
- Akses SSH ke server lama untuk memindahkan data

## 2. Pasang aplikasi

```bash
sudo mkdir -p /srv/htdocs
sudo git clone git@github.com:GITG1T4/GITA.git /srv/htdocs/sa-palangkaraya
cd /srv/htdocs/sa-palangkaraya
sudo SA_APP_DIR=/srv/htdocs/sa-palangkaraya bash scripts/install_vps.sh
```

`install_vps.sh` memasang paket sistem, virtualenv `.venv`, dependensi Python, Chromium Playwright, dan service systemd `sa-bot`, `sa-web`, `sa-otp-relay`. Service sengaja belum dinyalakan. Folder lain bisa dipakai dengan mengganti `SA_APP_DIR`.

OCR Tactical (opsional):

```bash
.venv/bin/python -m pip install -r requirements-tactical-ocr.txt
```

## 3. Isi `.env`

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

Minimal yang wajib:

```env
TELEGRAM_BOT_TOKEN=
TELEGRAM_OWNER_CHAT_ID=
WEB_SECRET_KEY=
WEB_PUBLIC_BASE_URL=https://domain-anda
DATABASE_URL=postgresql://user:password@host:5432/nama_db
DB_SCHEMA=bot_sa
DB_SSLMODE=require
DB_READ_ENABLED=true
DB_WRITE_ENABLED=true
```

Pakai `DB_SSLMODE=disable` hanya bila database berada di server yang sama atau diakses lewat SSH tunnel. Fitur ONT tetap mati sampai `ONT_ENABLED=true` dan variabel `ONT_*` lainnya diisi.

## 4. Pindahkan database

Di server baru, buat database dan user kosong, lalu salin data dari server lama melalui SSH:

```bash
ssh user@server-lama "pg_dump --format=custom --no-owner --schema=bot_sa -d nama_db_lama" > bot_sa.dump
pg_restore --no-owner --dbname="$DATABASE_URL" bot_sa.dump
.venv/bin/python scripts/apply_database_migrations.py
```

Untuk instalasi tanpa data lama, cukup jalankan `apply_database_migrations.py`. Migrasi tercatat di `bot_sa.schema_migrations`, jadi aman dijalankan berulang.

## 5. Salin file yang tidak ada di Git

Salin dari server lama ke folder aplikasi baru dengan `scp` atau `rsync`:

- `credentials.json` (service account Google)
- `sessions/` (OTP relay, storage state KPRO/Tactical)
- `run/bima_account.json` bila memakai dua akun BIMA
- folder privat ONT bila ONT aktif (`ONT_PRIVATE_ROOT`, `ONT_ADMIN_CC_UPLOAD_DIR`)

Profil browser WFM/BIMA tidak portabel antar mesin. Login ulang satu kali di server baru.

## 6. Validasi

```bash
bash scripts/verify_vps.sh
.venv/bin/python scripts/health_check.py
```

## 7. Pindah tanpa bot ganda

Satu token Telegram hanya boleh dipakai satu server.

1. Matikan bot dan OTP relay di server lama.
2. Di server baru:

   ```bash
   sudo systemctl enable --now sa-bot sa-otp-relay sa-web
   sudo systemctl status sa-bot --no-pager
   ```

3. Pasang Nginx dari `deploy/nginx/absen-lensa.conf` (ganti `server_name`), aktifkan HTTPS, lalu arahkan DNS domain ke server baru.
4. Tes `/ping` di bot dan `https://domain-anda/health`.

## 8. Update berikutnya

```bash
cd /srv/htdocs/sa-palangkaraya
SA_APP_DIR=/srv/htdocs/sa-palangkaraya bash scripts/update_vps.sh
```

Skrip menarik `main`, memasang dependensi, mengecek compile, menjalankan migrasi, lalu me-restart ketiga service.

Dari laptop, deploy bisa dijalankan dengan `scripts/push_to_aren.ps1` setelah `.env` laptop berisi `AREN_SSH_TARGET`, `AREN_SSH_KEY_PATH`, dan `AREN_APP_DIR`.

## Alternatif: cPanel (Passenger)

- Startup file `passenger_wsgi.py`, entry point `application`.
- Bot dan OTP relay dijalankan `scripts/cpanel_service.sh start all` dan dijaga `scripts/cpanel_watchdog.sh` lewat cron.
- Skrip mendeteksi folder aplikasi dari lokasinya sendiri, dan virtualenv dari `SA_VENV_DIR`, `venv/`, `.venv/`, atau `~/virtualenv/<folder-aplikasi>/<versi>`.
- Shared hosting dapat menghentikan proses latar belakang kapan saja, jadi VPS lebih disarankan untuk bot.

## Monitoring

```bash
sudo journalctl -u sa-bot -f
sudo journalctl -u sa-web -f
sudo journalctl -u sa-otp-relay -f
curl http://127.0.0.1:5000/health
```
