# Web Version Absen Lensa

Versi web ini memakai sumber data dan logika yang sama dengan `bot.py`, jadi dashboard web dan bot Telegram tetap sinkron.

## Fitur Awal

- Dashboard harian
- Daftar teknisi dengan status hari ini
- Detail teknisi dan riwayat absensi
- AI Center untuk query data dan Google Drive
- Log monitor

## Struktur File

- `bot.py` : logic utama bot Telegram dan data helper
- `web_app.py` : backend web Flask
- `templates/` : halaman HTML
- `static/web.css` : tampilan web
- `requirements.txt` : dependency Python

## Langkah Menjalankan di Windows

1. Pastikan file berikut ada di folder yang sama:
   - `bot.py`
   - `web_app.py`
   - `credentials.json`

2. Install dependency:

```powershell
pip install -r requirements.txt
```

3. Jalankan web app:

```powershell
python web_app.py
```

4. Buka browser:

```text
http://127.0.0.1:5000
```

## Langkah Menjalankan di HP Termux

1. Masuk ke folder project
2. Install dependency:

```bash
pip install -r requirements.txt
```

3. Jalankan:

```bash
python web_app.py
```

4. Buka dari browser HP:

```text
http://127.0.0.1:5000
```

## Halaman yang Sudah Ada

- `/login` : login operator
- `/` : dashboard
- `/teknisi` : daftar teknisi
- `/teknisi/<nama>` : detail teknisi
- `/ai` : AI Center
- `/logs` : log monitor
- `/health` : health check

## Login Web

Aktifkan login melalui `.env`:

```env
WEB_AUTH_ENABLED=true
WEB_LOGIN_USERNAME=operator
WEB_LOGIN_PASSWORD=
WEB_LOGIN_PASSWORD_HASH=
WEB_SESSION_HOURS=12
WEB_SESSION_COOKIE_SECURE=false
```

Untuk membuat hash password tanpa menyimpan password biasa di `.env`:

```powershell
python -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('GANTI_PASSWORD_KUAT'))"
```

Salin hasilnya ke `WEB_LOGIN_PASSWORD_HASH`. Pada server HTTPS production, gunakan:

```env
WEB_SESSION_COOKIE_SECURE=true
```

Endpoint `/health` dan file statis tetap publik. Semua halaman dashboard lain akan diarahkan ke `/login`.

## Mode Database Supabase

Web sekarang membaca Supabase/PostgreSQL terlebih dahulu jika konfigurasi ini aktif:

```env
DATABASE_URL=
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

Google Sheets tetap boleh dipakai sebagai fallback baca atau export, tetapi write harian tidak lagi wajib. Jika Sheets timeout, dashboard tetap tampil dari Supabase/cache dan menampilkan warning, bukan crash.

## Setup dan Cek Supabase

Jalankan migration:

```powershell
python scripts\apply_supabase_migrations.py
```

Sinkron master teknisi dari sheet DATA. Jika Google Sheets kena quota/timeout, script otomatis memakai cache lokal terakhir:

```powershell
python scripts\sync_data_sheet_to_supabase.py
```

Cek kesehatan web + database:

```powershell
python scripts\health_check.py
```

Endpoint health:

```text
http://127.0.0.1:5000/health
```

Tambahkan `?check_google=1` hanya jika benar-benar ingin mengetes Google Sheets, karena itu memakai quota Sheets.

## Recovery Cepat

Jika Google Sheets timeout:

1. Pastikan `DB_READ_ENABLED=true` dan `DB_WRITE_ENABLED=true`.
2. Pastikan `GSHEET_WRITE_BACKUP_ENABLED=false`.
3. Jalankan `python scripts\health_check.py`.
4. Restart bot dan web dari `start_all.bat`.

Jika Supabase down:

1. Web `/health` akan mengembalikan detail database error.
2. Bot masih bisa memakai cache lokal dan fallback Google Sheets jika `GSHEET_READ_FALLBACK_ENABLED=true`.
3. Setelah Supabase pulih, jalankan migration dan health check ulang.

## Saran Pengembangan Berikutnya

1. Form input absen versi web
2. Halaman reminder dan broadcast
3. Halaman produktivitas order harian
4. Export PDF/Excel untuk rekap
