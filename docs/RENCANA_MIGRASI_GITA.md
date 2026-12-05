# Rencana Migrasi Struktur GITA

Target struktur: `docs/STRUKTUR_GITA.md`. Pemetaan fungsi: `docs/STRUKTUR_GITA_PEMETAAN.md`.

## Prinsip

1. Satu tahap = satu perubahan yang bisa dideploy sendiri. Perilaku bot dan web tidak berubah.
2. `bot.py` tetap mengekspor ulang nama yang dipindah (`from gita.x import ...`) sampai Tahap 6, agar `web_app.py`, worker, `scripts/`, dan test yang memakai `bot.xxx` tetap jalan.
3. Variabel yang diubah saat runtime (`global`, `globals()`) tidak dipindah sebagai konstanta. Ia pindah bersama fiturnya sebagai objek status.
4. Commit, push, dan deploy dilakukan oleh pemilik proyek. Satu tahap = satu commit.

## Gerbang lolos setiap tahap

| Cek | Cara | Syarat |
|---|---|---|
| Test penuh | `.\venv\Scripts\python.exe -m pytest tests -q` | Jumlah lulus sama dengan baseline, 0 gagal |
| Lint | `pyflakes` pada file yang diubah | Tidak ada nama tak terdefinisi baru |
| Kompilasi | `py_compile` semua file yang diubah | Lolos |
| Impor | `import bot, web_app` dalam proses terpisah | Tanpa error |
| Kesetaraan nilai | Dump semua konstanta `bot.*` sebelum vs sesudah | Identik |
| Server (setelah deploy) | `systemctl is-active`, `/health` 200, NRestarts tetap | Aktif semua |
| Uji manual | 2–3 command Telegram fitur yang dipindah | Respons sama |

## Tahapan

| Tahap | Isi | Risiko utama | Antisipasi |
|---|---|---|---|
| 0 | Paket `gita/`, `gita/shared/` | Nama paket bentrok dengan modul lain | Cek `import gita` tidak menutupi modul yang ada |
| 1 | Konstanta env → `gita/config.py` | Urutan dependensi antar konstanta; `.env` belum termuat; nilai berbasis `__file__` | Pemindahan otomatis berbasis AST hanya untuk pernyataan yang semua dependensinya ikut pindah; `load_dotenv` di `config.py`; path dihitung dari root proyek; dump nilai sebelum/sesudah |
| 2 | `assistant/` (AI) | Riwayat percakapan & error terakhir disimpan di global | Pindahkan sebagai objek status modul; patch test diarahkan ke modul baru |
| 3 | `shared/` (text, cache, google, images, telegram_ui, locks, access) dan `clients/` | `global google_credentials` dsb.; subprocess `wfm_downloader.py` lewat path | Status klien Google dibungkus satu objek; subprocess tetap memakai file di root sampai Tahap 6 |
| 4 | `postgres_store.py` → `shared/database.py` + `repository.py` per fitur | 19 modul memanggil `postgres_store.xxx` | `postgres_store.py` tetap ada sebagai pengekspor ulang sampai Tahap 6 |
| 5 | Fitur per fitur, kecil → besar: counseling, mapping_review, manual_productivity, activities, admin, integrations, bima, kpro, tactical, ffg, reporting, technicians, work_orders, attendance, ops | Alur ConversationHandler & job tidak tercakup test | Daftar handler & job dibandingkan sebelum/sesudah (nama command, state, jadwal); uji manual command fitur itu setelah deploy |
| 6 | Bersih-bersih: hapus ekspor ulang di `bot.py` & `postgres_store.py`, alihkan `web_app.py`, worker, `scripts/`, test ke `gita.*`; perbarui skrip deploy | Pemanggil tersembunyi yang terlewat | `pyflakes` + pencarian `bot\.` / `postgres_store\.` harus nol sebelum menghapus |

## Rollback

- Tiap tahap satu commit → batal dengan `git revert <commit>` lalu deploy ulang.
- Server: `git log -1` dicatat sebelum `git pull`; kembali dengan `git checkout <commit-sebelumnya>` + restart 3 layanan.
- Tidak ada perubahan skema database di seluruh migrasi ini.

## Status

| Tahap | Status |
|---|---|
| 0 | selesai lokal: `gita/`, `gita/shared/` |
| 1 | selesai lokal: 308 konstanta + `parse_env_*` → `gita/config.py`; 36 nama tetap di `bot.py` (status runtime, berbasis `__file__`, atau bergantung fungsi bot) |
| 2 | selesai sebagian (urutan dibalik: utilitas bersama dulu): `gita/shared/text.py` (10 fungsi), `gita/shared/timezone.py`, `gita/assistant/provider.py` (19 fungsi + status percakapan AI). `build_ai_response`, `build_local_ai_response`, perintah `/ai*` tetap di `bot.py` sampai fitur absensi/teknisi/Drive pindah |
| 3 | selesai sebagian: `gita/shared/cache.py` (6 fungsi + `sheet_cache`), `images.py` (3), `telegram_ui.py` (3), `google.py` (5 helper + kunci tulis), `locks.py` (6 kunci); `gita/clients/` = `kpro.py`, `tactical.py`, `captcha_ocr.py`, `wfm_downloader.py` (file lama dihapus, import diperbarui; subprocess memanggil `gita/clients/wfm_downloader.py` dengan cwd root, `BASE_DIR` tetap root). Tetap di `bot.py`: klien/worksheet Google (status `global`), fungsi owner/akses dan `BOT_ROOT`/`UPLOAD_DIR` (test mengganti nilainya lewat `bot`) |
| 4–6 | belum |

Catatan urutan: fitur hanya boleh pindah setelah semua fungsi yang dipanggilnya pindah. Modul di `gita/` tidak boleh `import bot` (saat bot berjalan sebagai `__main__`, itu memuat `bot.py` kedua kalinya dengan status terpisah). Alat analisis dependensi menentukan himpunan fungsi yang tertutup sebelum dipindah.

Verifikasi Tahap 0–1: 403 nilai `bot.*` identik sebelum/sesudah (kecuali stempel waktu `LOG_HEADERS_LAST_CHECK_AT`); test 672 lulus; `import bot, web_app` OK; pyflakes tanpa nama tak terdefinisi baru. Belum di-commit/deploy.
