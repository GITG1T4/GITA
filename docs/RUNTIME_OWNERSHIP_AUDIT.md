# Runtime Ownership Audit

Tujuan dokumen ini adalah mencegah perubahan kode atau konfigurasi dilakukan di tempat yang salah.
Satu fitur bisa melibatkan ArenHost, laptop VPN, database, dan Google Sheets. Jika salah satu belum update,
hasil bot dan web akan tampak tidak sinkron.

## Source of Truth

- Source code resmi: GitHub private repository, branch `codex/arenhost-postgres-migration`.
- Database operasional: PostgreSQL production yang dipakai oleh ArenHost.
- Google Sheets: fallback, backup, capture laporan, atau export. Bukan sumber utama operasional harian.

Setiap runtime wajib memakai commit dan konfigurasi yang sesuai perannya.

## Yang Berjalan di ArenHost

| Proses | File utama | Fungsi | Catatan |
| --- | --- | --- | --- |
| Web dashboard | `passenger_wsgi.py`, `web_app.py` | UI web, API internal, detail teknisi, KPRO analysis, OPS, surat tugas | Restart lewat Python Selector atau `touch tmp/restart.txt`. |
| Telegram bot utama | `bot.py` | Command Telegram, reminder, laporan, OPS, absen, scheduler | Dikelola `scripts/cpanel_service.sh restart bot`. |
| OTP relay | `otp_relay.py` | Forward OTP HCM ke owner/topik yang diizinkan | Aktif hanya jika `OTP_RELAY_ENABLED=true`. |
| Worker API KPRO | `kpro_worker_api.py` via `web_app.py` | Antrean KPRO untuk laptop worker VPN | Endpoint internal butuh `KPRO_WORKER_API_TOKEN`. |
| WFM/BIMA download | `bot.py`, `wfm_downloader.py` | Download BIMA/WFM jika browser/network server mendukung | Jika server gagal browser/network, fallback lokal perlu dikunci jelas. |
| Tactical sync | `bot.py`, `tactical_client.py` | Sync absen Tactical dan status teknisi | Session Tactical yang login di ArenHost tidak otomatis tersedia di laptop. |

## Yang Berjalan di Laptop Lokal

| Proses | File utama | Fungsi | Catatan |
| --- | --- | --- | --- |
| KPRO VPN worker | `kpro_worker.py` | Login/capture/download KPRO lewat jaringan/VPN Telkom | Ini memang lokal karena ArenHost tidak berada di jaringan Telkom. |
| KPRO browser session | `sessions/kpro_storage_state.json` | Menyimpan session login KPRO lokal | Jika expired, jalankan login KPRO lokal lagi. |

Laptop lokal tidak boleh menjalankan `bot.py` bersamaan dengan ArenHost memakai token Telegram yang sama.
Jika dua bot hidup, command bisa terproses di runtime yang berbeda.

## Titik Sinkronisasi Kritis

1. `KPRO_WORKER_API_BASE_URL` di laptop harus mengarah ke web ArenHost yang aktif.
2. `KPRO_WORKER_API_TOKEN` di laptop dan ArenHost harus sama.
3. `KPRO_WORKER_FORCE_DEFAULT_FILTERS=true` menjaga worker lokal memakai filter KPRO canonical.
4. Jika `KPRO_WORKER_API_BASE_URL` kosong, worker akan menulis langsung ke `DATABASE_URL` lokal. Mode ini rawan salah DB dan harus dihindari.
5. Commit lokal dan commit ArenHost harus sama setelah perubahan kode:
   - lokal: `git log -1 --oneline`
   - ArenHost: `git log -1 --oneline`
6. Session Tactical/KPRO bersifat per mesin. Login di Telegram yang diproses ArenHost tidak memperbarui session lokal.

## Hasil Audit Lokal 2026-06-16

- Branch lokal: `codex/arenhost-postgres-migration`.
- Commit lokal: `ae217b2 Add technician 360 and tactical attendance sync`.
- Proses lokal yang aktif: `kpro_worker.py`.
- `bot.py` tidak terlihat berjalan lokal, sesuai target.
- `KPRO_WORKER_API_BASE_URL` lokal aktif mengarah ke ArenHost.
- Log worker sempat menunjukkan DNS gagal resolve `sa-palangkaraya.telkomakses-borneo.id`; saat audit ulang DNS sudah resolve.
- Log worker juga menunjukkan beberapa job gagal karena session KPRO lokal expired.

## Urutan Update yang Benar

Untuk perubahan kode umum:

1. Edit dan test di laptop.
2. Commit dan push ke GitHub private.
3. Pull commit yang sama di ArenHost.
4. Restart web dan bot ArenHost.
5. Jika perubahan menyentuh KPRO worker, restart `kpro_worker.py` di laptop.

Untuk perubahan KPRO:

1. Update kode di laptop dan GitHub.
2. Pull di ArenHost supaya API/queue/web ikut update.
3. Pull/restart worker lokal supaya filter, parser, dan uploader sama.
4. Pastikan hanya satu worker lokal yang aktif.
5. Jalankan login KPRO lokal jika session expired.
6. Jalankan `/kproendstate`.

## Command Diagnosis Aman

Jalankan di laptop dan ArenHost untuk membandingkan commit, mode DB, dan proses aktif tanpa mencetak secret:

```bash
python scripts/diagnose_runtime_ownership.py
```

Keluaran yang harus lurus:

- `git_commit` sama antara laptop dan ArenHost.
- ArenHost menjalankan `bot.py` dan `otp_relay.py` jika OTP aktif.
- Laptop menjalankan `kpro_worker.py`.
- Worker lokal mempunyai `KPRO_WORKER_API_BASE_URL=configured/arenhost`.
- Semua runtime production membaca database yang sama atau mengirim data lewat API ArenHost.

## Larangan Operasional

- Jangan edit file kode langsung di ArenHost kecuali keadaan darurat. Gunakan GitHub sebagai jalur update.
- Jangan menjalankan `start_all.bat` di laptop jika bot utama sudah hidup di ArenHost.
- Jangan menjalankan lebih dari satu launcher KPRO worker.
- Jangan menyalin nilai secret ke chat/log/screenshot.
