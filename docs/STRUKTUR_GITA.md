# Struktur Target GITA (per fitur)

Status: usulan, belum diterapkan. Angka `±baris` adalah estimasi dari kode sekarang (5 Des 2026).
Pemetaan fungsi → file ada di `docs/STRUKTUR_GITA_PEMETAAN.md` (dibuat otomatis, perlu ditinjau).

## Aturan

1. Satu fitur = satu folder dengan nama file yang sama: `repository.py` (query DB), `service.py` (logika), `telegram.py` (command/callback), `jobs.py` (terjadwal), `web.py` (Blueprint Flask).
2. Arah impor satu jalur: `telegram.py` / `web.py` / `jobs.py` → `service.py` → `repository.py`.
3. Antar fitur hanya memanggil `service.py` fitur lain.
4. `shared/` hanya untuk kode yang dipakai ≥ 3 fitur. `clients/` hanya pembungkus sistem luar.
5. File > ±800 baris dipecah menjadi subfile bertema di dalam folder fiturnya.
6. Nama folder/file bahasa Inggris; teks ke pengguna tetap bahasa Indonesia.

## Pohon lengkap

```
GITA/
├── bot.py                              ±20   entrypoint sa-bot      → gita.telegram_app.run()
├── web_app.py                          ±10   entrypoint sa-web      → gita.web_app.create_app()
├── otp_relay.py                        ±10   entrypoint sa-otp-relay → gita.otp.relay.run()
├── kpro_worker.py                      ±10   entrypoint worker laptop → gita.kpro.worker.run()
├── ffg_worker.py                       ±10   entrypoint worker laptop → gita.ffg.worker.run()
├── ont_existing_worker.py              ±10   entrypoint            → gita.ont_mission.existing_worker
├── passenger_wsgi.py                   11    tetap (cPanel)
├── local_account_manager.py            360   tetap (alat lokal laptop)
│
├── gita/
│   ├── __init__.py
│   ├── config.py                       ±900  semua os.getenv dari bot.py + parse_env_*
│   ├── telegram_app.py                 ±450  build_application, daftar handler & job semua fitur, main
│   ├── web_app.py                      ±150  create_app, daftar Blueprint semua fitur
│   │
│   ├── shared/
│   │   ├── __init__.py
│   │   ├── database.py                 ±210  koneksi, read/write flag, migrasi, health_check
│   │   ├── cache.py                    ±220  build_cache_key, get/set/invalidate cache
│   │   ├── google.py                   ±380  kredensial, client, retry, sheet_call umum
│   │   ├── text.py                     ±440  normalize_text, format_rupiah, parse_*, safe_parse_json_object
│   │   ├── images.py                   ±60   resize, crop, render PDF ke gambar
│   │   ├── telegram_ui.py              ±65   make_keyboard, chunk_buttons, split_telegram_text
│   │   ├── files.py                    ±20   resolve_bot_path, slugify_file_part
│   │   ├── locks.py                    ±20   BROWSER_AUTOMATION_LOCK, WFM_SYNC_LOCK, SESSION_WATCHDOG_LOCK
│   │   └── access.py                   ±60   is_owner_user, is_primary_owner_user, owner chat ids
│   │
│   ├── web/                            inti web (≈ Middleware + layout)
│   │   ├── __init__.py
│   │   ├── security.py                 141   ← web_security.py (CSRF, CSP, header, throttle login)
│   │   ├── auth.py                     ±120  login/logout, sesi, verify_web_credentials
│   │   ├── core.py                     ±330  build_page_context, run_async_task, upload, health
│   │   └── control_center.py           34    ← control_center_contracts.py
│   │
│   ├── clients/                        pembungkus sistem luar (tanpa logika bisnis)
│   │   ├── __init__.py
│   │   ├── kpro.py                     951   ← kpro_client.py (KproEndstateClient)
│   │   ├── tactical.py                 1291  ← tactical_client.py
│   │   ├── wfm_downloader.py           1562  ← wfm_downloader.py (dijalankan: python -m gita.clients.wfm_downloader)
│   │   ├── captcha_ocr.py              66    ← captcha_ocr.py (Ollama)
│   │   └── ollama.py                   ±120  call_ollama_live_ai, analisis gambar (dari bot.py)
│   │
│   ├── otp/
│   │   ├── __init__.py
│   │   ├── relay.py                    314   ← otp_relay.py
│   │   ├── kpro_relay.py               93    ← kpro_otp_relay.py
│   │   └── hcm.py                      8     ← hcm_otp.py
│   │
│   ├── attendance/                     absensi harian
│   │   ├── __init__.py
│   │   ├── repository.py               ±665  (postgres_store)
│   │   ├── form_entry.py               ±670  kolom form, duplikat, telat, simpan evident
│   │   ├── rekap.py                    ±330  layout & sinkron rekap
│   │   ├── schedule.py                 ±170  jadwal kehadiran
│   │   ├── reminders.py                ±420  reminder grup/personal, belum absen
│   │   ├── messages.py                 ±540  pesan rekap, telat, leaderboard, status saya
│   │   ├── briefing.py                 ±105  ← briefing_rules.py + pesan briefing
│   │   ├── control.py                  315   ← attendance_control.py
│   │   ├── assignment.py               114   ← assignment_attendance.py
│   │   ├── monthly_discipline.py       93    ← monthly_discipline.py
│   │   ├── telegram.py                 ±650  /absen alur isi, status, leaderboard, riwayat
│   │   ├── jobs.py                     ±200  job reminder & sinkron
│   │   └── web.py                      ±675  halaman absensi web
│   │
│   ├── activities/                     kegiatan & kamera
│   │   ├── __init__.py
│   │   ├── web.py                      235   ← kegiatan_app.py
│   │   ├── notifications.py            15    ← kegiatan_notifications.py
│   │   └── evaluation.py               75    ← activity_evaluation.py
│   │
│   ├── work_orders/
│   │   ├── __init__.py
│   │   ├── repository.py               ±1650 → pecah: orders.py, assignments.py, notifications_repository.py
│   │   ├── service.py                  ±385
│   │   ├── dispatch_compact.py         95    ← dispatch_compact.py
│   │   ├── popup_assignment.py         92    ← popup_assignment.py
│   │   ├── popup_dispatch.py           43    ← popup_dispatch.py
│   │   ├── reassign.py                 153   ← telegram_reassign.py
│   │   ├── live_messages.py            88    ← wo_live_messages.py
│   │   ├── assignment_message.py       10    ← assignment_message.py
│   │   ├── technician_schedule.py      144   ← schedule_technician_orders.py
│   │   ├── provisioning_cycle.py       38    ← provisioning_cycle.py
│   │   ├── map.py                      243   ← wo_map.py
│   │   ├── telegram.py                 ±515
│   │   ├── jobs.py                     ±320  notifikasi WO baru, pengiriman personal
│   │   └── web.py                      ±980  → pecah: web_list.py, web_hierarchy.py
│   │
│   ├── ops/                            OPS/SBB & surat tugas
│   │   ├── __init__.py
│   │   ├── repository.py               ±445
│   │   ├── requests.py                 ±700  entri, payload, status open/selesai
│   │   ├── evidence.py                 ±1170 analisis foto plat/odo, EXIF, GPS, OCR → pecah: evidence_image.py, evidence_odometer.py
│   │   ├── messages.py                 ±540  ringkasan & pesan permintaan
│   │   ├── notifications.py            ±355  kirim ke owner/approver/peserta
│   │   ├── sheets.py                   ±210  sinkron Google Sheet SBB
│   │   ├── surat_tugas.py              ±330  logika surat tugas
│   │   ├── telegram/
│   │   │   ├── __init__.py
│   │   │   ├── request_flow.py         ±880  /ops isi permintaan
│   │   │   ├── approval.py             ±300  approve/reject
│   │   │   ├── completion.py           ±420  penyelesaian + nota
│   │   │   └── surat_tugas.py          ±335  /surattugas
│   │   ├── jobs.py                     ±60
│   │   └── web.py                      ±705
│   │
│   ├── technicians/
│   │   ├── __init__.py
│   │   ├── repository.py               ±1390 → pecah: profiles_repository.py, audit_repository.py
│   │   ├── service.py                  ±1510 → pecah: master_data.py, contacts.py, approval.py
│   │   ├── evaluation.py               249   ← technician_evaluation.py
│   │   ├── evaluation_web.py           114   ← technician_evaluation_web.py
│   │   ├── location.py                 155   ← technician_location.py
│   │   ├── telegram.py                 ±365
│   │   ├── jobs.py                     ±60
│   │   └── web.py                      ±835
│   │
│   ├── reporting/                      laporan & canonical BIMA/KPRO
│   │   ├── __init__.py
│   │   ├── repository.py               ±840
│   │   ├── canonical_repository.py     ±1500 refresh/fetch_bima_kpro_reporting_* (dari postgres_store)
│   │   ├── service.py                  ±620
│   │   ├── bima_kpro_analysis.py       1444  ← bima_kpro_analysis.py
│   │   ├── read_model.py               202   ← report_read_model.py
│   │   ├── snapshot_cache.py           131   ← report_snapshot_cache.py
│   │   ├── work_orders.py              95    ← work_order_reporting.py
│   │   ├── daily_ps.py                 135   ← daily_ps_report.py
│   │   ├── monthly_ps_export.py        212   ← monthly_ps_export.py
│   │   ├── technician_progress.py      131   ← technician_progress_report.py
│   │   ├── hourly_orders.py            242   ← hourly_order_report.py
│   │   ├── low_order_alerts.py         91    ← low_order_alerts.py
│   │   ├── performance_range.py        34    ← performance_range.py
│   │   ├── re_distribution.py          132   ← re_distribution.py
│   │   ├── saldo_layout.py             28    ← saldo_report_layout.py
│   │   ├── telegram.py                 ±35
│   │   ├── jobs.py                     ±85
│   │   └── web.py                      ±410
│   │
│   ├── bima/
│   │   ├── __init__.py
│   │   ├── service.py                  ±510  download WFM, keepalive, status
│   │   ├── accounts.py                 144   ← bima_accounts.py
│   │   ├── hybrid.py                   124   ← bima_hybrid.py
│   │   ├── hybrid_repository.py        182   ← bima_hybrid_store.py
│   │   ├── download_pause.py           52    ← bima_update_pause.py
│   │   ├── telegram.py                 ±115
│   │   ├── jobs.py                     ±275  auto download, keepalive, antrean manual
│   │   └── web.py                      ±60   ← bima_hybrid_web.py
│   │
│   ├── kpro/
│   │   ├── __init__.py
│   │   ├── repository.py               ±430  endstated rows, kendala, analisis
│   │   ├── service.py                  ±635
│   │   ├── worker.py                   548   ← kpro_worker.py
│   │   ├── worker_api.py               118   ← kpro_worker_api.py
│   │   ├── n8n_bot.py                  255   ← kpro_n8n_bot.py
│   │   ├── n8n_sync.py                 147   ← kpro_n8n_sync.py
│   │   ├── queue_guard.py              13    ← kpro_queue_guard.py
│   │   ├── telegram.py                 ±345
│   │   ├── jobs.py                     ±310
│   │   └── web.py                      ±880
│   │
│   ├── tactical/
│   │   ├── __init__.py
│   │   ├── repository.py               ±555
│   │   ├── service.py                  ±460
│   │   ├── auto_login.py               100   ← tactical_auto_login.py
│   │   ├── login_flow.py               46    ← auto_login.py
│   │   ├── otp_inbox.py                55    ← tactical_otp_inbox.py
│   │   ├── attendance_sheet.py         420   ← tactical_attendance_gsheet.py
│   │   ├── monthly.py                  177   ← tactical_monthly.py
│   │   ├── telegram.py                 ±610
│   │   ├── jobs.py                     ±105
│   │   └── web.py                      ±395
│   │
│   ├── ffg/                            ukur massal & garansi
│   │   ├── __init__.py
│   │   ├── repository.py               ±1170 → pecah: measurements_repository.py, warranty_repository.py
│   │   ├── service.py                  ±530  caption, gambar, workbook
│   │   ├── worker.py                   460   ← ffg_worker.py
│   │   ├── worker_api.py               120   ← ffg_worker_api.py
│   │   ├── local_login.py              92    ← ffg_local_login.py
│   │   ├── jobs.py                     ±200  LOS alert
│   │   └── web.py                      ±445
│   │
│   ├── assistant/                      AI (/ai, /aidiag, analisis OPS)
│   │   ├── __init__.py
│   │   ├── service.py                  ±900  konteks lokal, provider, riwayat percakapan
│   │   ├── drive.py                    ±250  cari & baca dokumen Drive
│   │   ├── telegram.py                 ±55
│   │   └── web.py                      ±65
│   │
│   ├── integrations/                   antrean job & data integrasi
│   │   ├── __init__.py
│   │   ├── repository.py               ±690  integration_runs/jobs/data_rows
│   │   ├── service.py                  ±240  simpan tabel, bersihkan penyimpanan
│   │   ├── retention.py                44    ← download_retention.py
│   │   ├── session_watchdog.py         ±130  cek sesi Tactical/BIMA/KPRO
│   │   ├── telegram.py                 ±20
│   │   └── web.py                      ±130
│   │
│   ├── admin/                          owner: restart, broadcast, log, command center
│   │   ├── __init__.py
│   │   ├── repository.py               ±90   bot_logs
│   │   ├── service.py                  ±540  log_bot_usage, log monitor
│   │   ├── menu.py                     94    ← bot_menu.py
│   │   ├── telegram.py                 ±325  /start, /menu, /ping, restart, broadcast, idgroup
│   │   └── web.py                      ±310  command center, log monitor
│   │
│   ├── counseling/
│   │   ├── __init__.py
│   │   └── service.py                  100   ← counseling.py
│   │
│   ├── mapping_review/
│   │   ├── __init__.py
│   │   ├── service.py                  56    ← mapping_review.py
│   │   ├── repository.py               97    ← mapping_review_store.py
│   │   └── web.py                      84    ← mapping_review_web.py
│   │
│   ├── manual_productivity/
│   │   ├── __init__.py
│   │   ├── service.py                  87    ← manual_productivity.py
│   │   └── web.py                      75    ← manual_productivity_web.py
│   │
│   └── ont_mission/                    pindah utuh dari ont_mission/ (34 file, sudah per fitur)
│
├── templates/                          tetap (≈ resources/views)
├── static/                             tetap (≈ public)
├── migrations/                         tetap (≈ database/migrations)
├── scripts/                            tetap; impor disesuaikan ke gita.*
├── deploy/                             tetap; daftar file compile disesuaikan
├── apps_script_project/                tetap
├── docs/
└── tests/                              dipecah mengikuti gita/
    ├── conftest.py
    ├── attendance/  work_orders/  ops/  technicians/  reporting/
    ├── bima/  kpro/  tactical/  ffg/  assistant/  integrations/
    ├── admin/  web/  shared/  ont_mission/
```

## Ringkasan perubahan

| Sekarang | Nanti |
|---|---|
| `bot.py` 19.635 baris | ±20 baris + tersebar ke 17 folder fitur |
| `postgres_store.py` 9.949 baris | `shared/database.py` + `repository.py` per fitur |
| `web_app.py` 6.321 baris | ±10 baris + `gita/web/` + `web.py` per fitur |
| 72 file `.py` di root | 8 entrypoint tipis di root |
| File terbesar 19.635 baris | Target ≤ ±900 baris per file |

## Yang ikut berubah saat migrasi

- `bot.py` menjalankan `wfm_downloader.py` sebagai subprocess lewat path file → menjadi `python -m gita.clients.wfm_downloader`.
- `bima_accounts.apply(globals(), ...)` mengubah variabel global bot → diganti objek konfigurasi di `gita/config.py`.
- Test yang membaca isi `bot.py` (mis. `test_bima_browser_queue`) dan `patch.object(bot, ...)` → target diganti ke modul baru.
- `scripts/push_to_aren.ps1`, `scripts/build_cpanel_package.ps1`, `deploy/*.sh` → daftar file compile/stage.
- Nama service systemd dan cron tidak berubah karena entrypoint di root tetap ada.
