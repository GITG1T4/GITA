# GITA — SA Palangkaraya

Aplikasi bantu kerja tim SA: **bot Telegram** + **website dashboard**, satu database.

## GITA itu apa? (versi paling gampang)

Bayangkan GITA sebagai **kantor kecil** yang buka 24 jam:

- **Bot Telegram** = *resepsionis*. Teknisi kirim absen, minta OPS, lapor order lewat chat. Bot membalas, mengingatkan, dan mengirim laporan.
- **Website** = *papan pengumuman + meja admin*. Atasan melihat angka, peta order, dan menyetujui permintaan.
- **Database** = *lemari arsip*. Semua catatan disimpan di sini, rapi per laci (tabel).
- **Worker** = *kurir*. Pergi ke sistem lain (BIMA, KPRO, Tactical, FFG), ambil data, bawa pulang ke lemari arsip.
- **AI (Ollama)** = *asisten pintar di ruang belakang*. Menjawab `/ai` dan memeriksa foto OPS. Jalan di server sendiri, gratis, data tidak keluar.

Alurnya: **teknisi chat → bot catat ke lemari → web tampilkan → kurir tambah data dari sistem lain → laporan otomatis terkirim.**

## Bagian utama

| Bagian | File | Gunanya |
|---|---|---|
| Bot | `bot.py` | Terima chat, kirim order, laporan, pengingat |
| Web | `web_app.py` | Dashboard di browser |
| OTP relay | `otp_relay.py` | Meneruskan kode OTP saat login otomatis |
| Pengaturan | `.env` | Semua kunci & alamat (rahasia, tidak masuk Git) |
| Database | PostgreSQL, skema `bot_sa` | 88 tabel |

Di server, ketiganya jalan sebagai layanan `sa-bot`, `sa-web`, `sa-otp-relay`.

## Struktur folder

Kode sedang **dipindah bertahap** dari beberapa file raksasa ke folder `gita/` yang rapi per fitur.
Rencana: [docs/RENCANA_MIGRASI_GITA.md](docs/RENCANA_MIGRASI_GITA.md) · Target akhir: [docs/STRUKTUR_GITA.md](docs/STRUKTUR_GITA.md).

Aturan gampangnya: **satu fitur = satu folder**, isinya selalu file yang sama:

| File | Ibaratnya | Isinya |
|---|---|---|
| `repository.py` | Petugas arsip | Ambil / simpan data ke database |
| `service.py` | Otak | Hitung, cek, putuskan |
| `telegram.py` | Mulut di Telegram | Command dan tombol bot |
| `jobs.py` | Alarm | Tugas yang jalan sendiri per jadwal |
| `web.py` | Etalase | Halaman web fitur itu |

### Sekarang (Desember 2026)

```
GITA/
├── bot.py                  bot Telegram (masih besar, sedang dipecah)
├── web_app.py              website (masih besar, sedang dipecah)
├── postgres_store.py       semua query database (akan dipecah per fitur)
├── otp_relay.py            penerus OTP
├── kpro_worker.py          kurir KPRO (jalan di laptop ber-VPN)
├── ffg_worker.py           kurir ukur massal FFG
├── *.py                    modul fitur lain (bima_*, tactical_*, kpro_*, wo_*, ...)
├── gita/                   ← rumah baru, rapi per fitur
│   ├── config.py           semua pengaturan dari .env, satu tempat
│   ├── shared/
│   │   ├── text.py         rapikan teks, judul laporan, format rupiah
│   │   ├── timezone.py     zona waktu WIB
│   │   ├── cache.py        ingatan sementara supaya data tidak diambil ulang
│   │   ├── google.py       aturan antre & coba-ulang Google Sheets
│   │   ├── images.py       potong, kecilkan, ubah PDF jadi gambar
│   │   ├── telegram_ui.py  susun tombol keyboard Telegram
│   │   └── locks.py        "kunci pintu" agar tugas berat tidak jalan dobel
│   ├── clients/            "telepon" ke sistem luar
│   │   ├── kpro.py         ambil data KPRO
│   │   ├── tactical.py     ambil data Tactical
│   │   ├── wfm_downloader.py  unduh laporan WFM/BIMA lewat browser
│   │   └── captcha_ocr.py  baca captcha pakai AI lokal
│   └── assistant/
│       └── provider.py     sambungan ke AI (Ollama), riwayat obrolan /ai
├── ont_mission/            fitur ONT (sudah rapi per fitur)
├── templates/              tampilan halaman web (HTML)
├── static/                 CSS, JavaScript, gambar
├── migrations/             perubahan struktur database, berurutan
├── scripts/                alat bantu: deploy, impor, cek kesehatan
├── deploy/                 skrip pasang di server
├── docs/                   dokumen rencana & panduan
└── tests/                  pemeriksa otomatis (672 test)
```

### Nanti (target)

```
gita/
├── config.py  telegram_app.py  web_app.py
├── shared/        alat bersama: database, cache, Google, teks, gambar
├── web/           keamanan web, login, kerangka halaman
├── clients/       sambungan ke sistem luar: KPRO, Tactical, WFM, Ollama
├── otp/           penerus OTP
├── attendance/    absensi harian
├── activities/    kegiatan & kamera
├── work_orders/   order kerja, dispatch, peta
├── ops/           permintaan OPS/BBM & surat tugas
├── technicians/   data teknisi, evaluasi, lokasi
├── reporting/     laporan & angka BIMA/KPRO
├── bima/  kpro/  tactical/  ffg/
├── assistant/     AI
├── integrations/  antrean job & data dari sistem luar
├── admin/         menu owner: restart, broadcast, log
├── counseling/  mapping_review/  manual_productivity/
└── ont_mission/
```

Daftar file lengkap tiap folder ada di [docs/STRUKTUR_GITA.md](docs/STRUKTUR_GITA.md).

## Tabel database (skema `bot_sa`, 88 tabel)

Ibaratnya lemari arsip dengan 88 laci. Angka baris = perkiraan isi per 5 Des 2026.

### Absensi & kehadiran

| Tabel | Isinya (bahasa gampang) | ±Baris |
|---|---|---|
| `attendance` | Catatan absen harian teknisi | 763 |
| `attendance_files` | Foto / bukti absen | 764 |
| `attendance_notifications` | Pengingat absen yang sudah dikirim | 6.575 |
| `briefing_attendance` | Kehadiran briefing pagi | 125 |
| `jadwal_kehadiran_entries` | Jadwal masuk / libur teknisi | 2.330 |
| `schedule_changes` | Riwayat perubahan jadwal | 3.114 |
| `rekap_daily_snapshots` | Foto rekap absen per hari | 191 |
| `activity_checkins` | Check-in kegiatan | 128 |
| `activity_absence_reviews` | Pemeriksaan alasan tidak hadir kegiatan | 0 |
| `activity_absence_review_audit` | Jejak siapa mengubah pemeriksaan itu | 0 |
| `kegiatan_camera_sessions` | Sesi kamera saat kegiatan | 146 |
| `kegiatan_camera_audit` | Jejak pemakaian kamera kegiatan | 125 |
| `counseling_sessions` | Sesi konseling | 3 |
| `counseling_participants` | Peserta konseling | 36 |

### Teknisi

| Tabel | Isinya | ±Baris |
|---|---|---|
| `technicians` | Daftar induk teknisi | 158 |
| `technician_profile_audit` | Jejak perubahan profil teknisi | 310 |
| `technician_identity_aliases` | Nama lain / alias teknisi | 1 |
| `technician_location_prompts` | Permintaan kirim lokasi ke teknisi | 354 |
| `technician_live_locations` | Lokasi langsung teknisi | 0 |
| `technician_assets` | Aset yang dipegang teknisi | 0 |
| `technician_evaluations` | Penilaian teknisi | 0 |
| `technician_evaluation_audit` | Jejak perubahan penilaian | 0 |
| `technician_deletion_audit` | Jejak teknisi yang dihapus | 0 |
| `pending_account_approvals` | Akun baru yang menunggu disetujui | 0 |
| `mapping_review_cases` | Kasus pengecekan mapping STO / job | 0 |
| `mapping_review_events` | Riwayat tiap kasus itu | 0 |
| `manual_productivity_jobs` | Pekerjaan manual yang dihitung produktivitas | 7 |

### Order kerja (WO)

| Tabel | Isinya | ±Baris |
|---|---|---|
| `work_orders` | Semua order kerja | 157.501 |
| `work_order_assignments` | Order diberikan ke teknisi siapa | 3.329 |
| `work_order_events` | Riwayat kejadian tiap order | 4.235 |
| `work_order_updates` | Update progres dari teknisi | 885 |
| `work_order_fulfillment` | Status penyelesaian order | 36.415 |
| `work_order_new_notifications` | Pemberitahuan order baru | 7.588 |
| `work_order_notification_deliveries` | Pemberitahuan yang sudah terkirim ke siapa | 16.697 |
| `work_order_notification_settings` | Pengaturan pemberitahuan order | 1 |
| `work_order_live_messages` | Pesan Telegram yang terus diperbarui per order | 15.923 |
| `hourly_order_report_deliveries` | Laporan order per jam yang terkirim | 236 |
| `provisioning_daily_checks` | Cek harian provisioning | 6 |
| `provisioning_daily_check_events` | Riwayat cek itu | 6 |
| `wo_map_origins` | Titik awal rute peta order | 0 |
| `wo_map_origin_audit` | Jejak perubahan titik awal | 0 |
| `wo_map_route_cache` | Simpanan rute peta agar cepat | 8 |
| `wo_map_route_gate` | Pembatas pemakaian layanan rute | 1 |

### OPS & surat tugas

| Tabel | Isinya | ±Baris |
|---|---|---|
| `ops_requests` | Permintaan OPS / BBM | 52 |
| `ops_request_events` | Riwayat tiap permintaan (setuju, tolak, selesai) | 62 |
| `surat_tugas_requests` | Permintaan surat tugas | 46 |

### Laporan & angka

| Tabel | Isinya | ±Baris |
|---|---|---|
| `reporting_canonical_orders` | Order versi "resmi" gabungan BIMA + KPRO | 36.496 |
| `reporting_canonical_quarantine` | Order yang datanya meragukan, ditahan dulu | 1.358 |
| `reporting_canonical_source_rows` | Baris asal sebelum digabung | 0 |
| `reporting_daily_aggregates` | Angka harian yang sudah dijumlah | 13.487 |
| `reporting_technician_productivity_daily` | Produktivitas teknisi per hari | 13.969 |
| `reporting_fixed_rows` | Baris laporan yang dikunci | 0 |
| `reporting_period_controls` | Kunci periode laporan | 1 |
| `reporting_reconciliation_audits` | Catatan pencocokan data antarsumber | 1.584.386 |
| `reporting_snapshot_audits` | Jejak foto laporan | 12.048 |

### BIMA / KPRO / Tactical / FFG (data dari sistem luar)

| Tabel | Isinya | ±Baris |
|---|---|---|
| `bima_hybrid_orders` | Order dari BIMA | 59.420 |
| `bima_hybrid_state` | Posisi terakhir sinkron BIMA | 1 |
| `kpro_endstated_branch_rows` | Data endstate KPRO per cabang | 27.573 |
| `kpro_odc_area_mapping` | Peta ODC ke area | 529 |
| `kpro_sto_mapping` | Peta STO KPRO | 25 |
| `tactical_master_rows` | Data induk dari Tactical | 4.928 |
| `tactical_daily_status` | Status harian dari Tactical | 12.672 |
| `tactical_monthly_presence` | Kehadiran bulanan dari Tactical | 31.340 |
| `tactical_monthly_presence_audit` | Jejak perubahan kehadiran bulanan | 17.508 |
| `tactical_monthly_import_batches` | Paket impor bulanan | 22 |
| `ffg_service_measurements` | Hasil ukur layanan terbaru | 10.780 |
| `ffg_measurement_history` | Riwayat semua pengukuran | 1.073.478 |
| `ffg_los_alert_state` | Status peringatan sinyal putus (LOS) | 7.100 |
| `ffg_monitoring_settings` | Pengaturan pemantauan FFG | 1 |

### ONT

| Tabel | Isinya | ±Baris |
|---|---|---|
| `ont_wo_current` | Order ONT terbaru | 956 |
| `ont_wo_snapshots` | Foto data order ONT | 956 |
| `ont_dispatch` | Pembagian order ONT | 0 |
| `ont_progress_history` | Riwayat progres ONT | 0 |
| `ont_qc_reviews` | Pemeriksaan kualitas ONT | 0 |
| `ont_import_jobs` | Tugas impor data ONT | 1 |
| `ont_job_queue` | Antrean tugas ONT | 0 |
| `ont_notification_outbox` | Pesan ONT yang menunggu dikirim | 0 |
| `ont_tsel_call_events` | Catatan panggilan Telkomsel | 0 |
| `ont_audit_events` | Jejak aktivitas ONT | 2 |
| `ont_service_nonces` | Kode sekali pakai untuk keamanan layanan ONT | 0 |

### Sistem & sinkronisasi

| Tabel | Isinya | ±Baris |
|---|---|---|
| `integration_runs` | Catatan tiap kali kurir ambil data | 4.032 |
| `integration_job_queue` | Antrean tugas kurir | 7.799 |
| `integration_data_rows` | Data mentah yang dibawa kurir | 87.254 |
| `sheet_import_batches` | Paket impor dari Google Sheet | 2 |
| `sheet_raw_rows` | Baris mentah dari Google Sheet | 35 |
| `bot_logs` | Buku catatan semua aksi bot | 64.869 |
| `bot_state` | Ingatan kecil bot | 0 |
| `schema_migrations` | Daftar perubahan database yang sudah dipasang | 33 |

Kolom lengkap tiap tabel bisa dilihat langsung dari database (read-only):

```sql
select column_name, data_type from information_schema.columns
where table_schema = 'bot_sa' and table_name = 'work_orders'
order by ordinal_position;
```

## Jalankan di laptop (Windows)

1. Pasang Python 3.11+.
2. Buka PowerShell di folder ini, lalu:

   ```powershell
   python -m venv venv
   venv\Scripts\pip install -r requirements.txt
   venv\Scripts\python -m playwright install chromium
   copy .env.example .env
   ```

3. Isi `.env` (lihat bagian di bawah).
4. Klik dua kali `start_all.bat`. Tiga jendela akan terbuka: bot, web, OTP.
5. Buka web di `http://127.0.0.1:5000`.

> **Penting:** satu token bot hanya boleh hidup di **satu** tempat. Kalau bot di server sedang jalan, jangan jalankan bot di laptop.

## Isi `.env`

| Kunci | Isi |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Token dari @BotFather |
| `TELEGRAM_OWNER_CHAT_ID` | ID Telegram pemilik |
| `WEB_SECRET_KEY` | Teks acak panjang (rahasia) |
| `WEB_PUBLIC_BASE_URL` | Alamat web, mis. `https://domain-anda` |
| `DATABASE_URL` | `postgresql://user:password@host:5432/nama_db` |
| `DB_SCHEMA` | `bot_sa` |
| `DB_READ_ENABLED` / `DB_WRITE_ENABLED` | `true` = boleh baca / tulis |
| `AI_PROVIDER`, `OLLAMA_MODEL`, `OLLAMA_BASE_URL` | AI lokal: `ollama`, `qwen3.5:4b`, alamat Ollama |

Contoh lengkap ada di `.env.example`. **Jangan pernah** upload `.env` ke GitHub.

### Database di server, dibuka dari laptop

Kalau database di server tidak bisa diakses langsung, buka "terowongan" SSH:

```powershell
ssh -N -L 127.0.0.1:15432:127.0.0.1:5432 user@ip-server -i path\ke\kunci_ssh
```

Lalu di `.env` laptop:

```env
DATABASE_URL=postgresql://user:password@127.0.0.1:15432/nama_db
DB_SSLMODE=disable
DB_WRITE_ENABLED=false
```

`DB_WRITE_ENABLED=false` = laptop hanya **melihat**, tidak bisa mengubah data asli.

## Pasang di server

Lihat **[DEPLOY_SERVER.md](DEPLOY_SERVER.md)**. Berlaku untuk server Linux mana pun.

## Cek kode sebelum kirim

```powershell
$env:DB_READ_ENABLED="false"; $env:DB_WRITE_ENABLED="false"; $env:DATABASE_URL=" "
venv\Scripts\python -m pytest tests -q
```

## Fitur opsional

- **ONT**: mati sampai `ONT_ENABLED=true` dan kunci `ONT_*` diisi.
- **OCR Tactical**: `pip install -r requirements-tactical-ocr.txt`.
- Panduan menu web: [WEB_GUIDE.md](WEB_GUIDE.md).
