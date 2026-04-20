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

- `/` : dashboard
- `/teknisi` : daftar teknisi
- `/teknisi/<nama>` : detail teknisi
- `/ai` : AI Center
- `/logs` : log monitor
- `/health` : health check

## Saran Pengembangan Berikutnya

1. Form input absen versi web
2. Login admin/owner
3. Halaman reminder dan broadcast
4. Halaman produktivitas order harian
5. Export PDF/Excel untuk rekap
