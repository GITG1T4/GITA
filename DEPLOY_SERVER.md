# Pasang di Server

Panduan ini berlaku untuk **server Linux mana pun** (VPS, cloud, server kantor).
Ikuti urut dari atas ke bawah. Tinggal salin-tempel perintahnya.

## Yang dibutuhkan

- Server Linux (Ubuntu/Debian paling mudah) dan akses `sudo`
- PostgreSQL 13+ (boleh di server yang sama)
- Nama domain (untuk web pakai HTTPS)

## Langkah 1 — Ambil kode

```bash
sudo mkdir -p /srv/htdocs
sudo git clone git@github.com:GITG1T4/GITA.git /srv/htdocs/sa-palangkaraya
cd /srv/htdocs/sa-palangkaraya
```

Mau folder lain? Ganti `/srv/htdocs/sa-palangkaraya` di semua perintah.

## Langkah 2 — Pasang semuanya otomatis

```bash
sudo SA_APP_DIR=/srv/htdocs/sa-palangkaraya bash scripts/install_vps.sh
```

Skrip ini memasang Python, browser untuk otomasi, dan 3 layanan: `sa-bot`, `sa-web`, `sa-otp-relay`.
Layanan **belum dinyalakan**. Itu disengaja.

## Langkah 3 — Isi pengaturan

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

Wajib diisi:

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

Database di server yang sama? Pakai `DB_SSLMODE=disable`.

## Langkah 4 — Siapkan database

**Server baru, tanpa data lama:**

```bash
.venv/bin/python scripts/apply_database_migrations.py
```

**Pindah dari server lama** (salin data dulu):

```bash
ssh user@server-lama "pg_dump --format=custom --no-owner --schema=bot_sa -d nama_db_lama" > bot_sa.dump
pg_restore --no-owner --dbname="$DATABASE_URL" bot_sa.dump
.venv/bin/python scripts/apply_database_migrations.py
```

Aman dijalankan berkali-kali.

## Langkah 5 — Salin file rahasia

File ini **tidak ada di GitHub**. Salin manual dari server/laptop lama (pakai `scp` atau `rsync`):

- `credentials.json`
- folder `sessions/`
- `run/bima_account.json` (kalau ada)
- `report_font.ttf` (font gambar laporan Daily PS)
- folder `uploads/` dan `exports/` (file kiriman pengguna)
- folder ONT (kalau ONT dipakai)

Login WFM/BIMA **harus diulang sekali** di server baru.

## Langkah 6 — Cek dulu

```bash
bash scripts/verify_vps.sh
.venv/bin/python scripts/health_check.py
```

Semua harus OK sebelum lanjut.

## Langkah 7 — Nyalakan

> **Aturan emas:** satu token bot = satu tempat. Matikan dulu bot di server/laptop lama.

```bash
sudo systemctl enable --now sa-bot sa-otp-relay sa-web
sudo systemctl status sa-bot --no-pager
```

Lalu:

1. Pasang Nginx (contoh: `deploy/nginx/absen-lensa.conf`, ganti `server_name`) dan HTTPS.
2. Arahkan domain ke IP server baru.
3. Tes: ketik `/ping` ke bot, buka `https://domain-anda/health`.

## Update nanti

```bash
cd /srv/htdocs/sa-palangkaraya
SA_APP_DIR=/srv/htdocs/sa-palangkaraya bash scripts/update_vps.sh
```

Otomatis: ambil kode terbaru, pasang paket, update database, restart layanan.

Dari laptop Windows: isi `AREN_SSH_TARGET`, `AREN_SSH_KEY_PATH`, `AREN_APP_DIR` di `.env`, lalu jalankan `scripts/push_to_aren.ps1`.

## Kalau ada masalah

| Mau apa | Perintah |
|---|---|
| Lihat log bot | `sudo journalctl -u sa-bot -f` |
| Lihat log web | `sudo journalctl -u sa-web -f` |
| Lihat log OTP | `sudo journalctl -u sa-otp-relay -f` |
| Restart semua | `sudo systemctl restart sa-bot sa-web sa-otp-relay` |
| Web hidup? | `curl http://127.0.0.1:5000/health` |

## Pakai cPanel (hosting biasa)?

Bisa, tapi kurang stabil untuk bot (hosting bisa mematikan proses kapan saja). VPS lebih disarankan.

- Web: startup file `passenger_wsgi.py`, entry point `application`.
- Bot + OTP: `scripts/cpanel_service.sh start all`.
- Penjaga otomatis: pasang `scripts/cpanel_watchdog.sh` di cron tiap 5 menit.
