# Rencana penerimaan staging, deployment bertahap, monitoring dan rollback

## 0. Titik awal yang sudah dibuat

Branch pengembangan terpisah; standalone ont_staging_wsgi.py dan ont_staging_worker.py.
Bundle privat artifacts/ont_phase4_staging/config.json; seluruh flag OFF, tidak di-commit.
Database lokal staging dan database restore uji terpisah dari Bot SA. Cluster lokal dihentikan
setelah tes. Source Sheets/credential/sesi Tactical bot lama tidak diubah.

Reproduksi lokal (cluster loopback khusus harus sudah berjalan):

```
python -m scripts.ont_pg_tests --all
python -m scripts.ont_stage_async_realfile <xlsx> --google-config-root <read-only-config-root>
python -m scripts.ont_staging_backup_test
python ont_staging_worker.py
```

Perintah terakhir tanpa flags mengembalikan DISABLED. Provisioner ont_prepare_staging
tidak menimpa bundle yang sudah ada. Jangan mencetak config/login JSON atau memakai
legacy .env sebagai konfigurasi staging. Test memakai overrides sementara saja.

## 1. Persetujuan dan penyediaan oleh admin hosting

- Tentukan hostname/app/venv, database misalnya telkomak_ont_staging, owner role migrasi,
  runtime role dan worker role yang tidak memiliki akses DB Bot SA. Aktifkan TLS PostgreSQL
  terverifikasi bila remote. Role existing tidak dapat create database/role.
- Storage privat di luar public_html, directory0700/file0600, kuota source minimal1GiB
  sebagai kebutuhan awal untuk10file64MiB plus spool; kuota DB/backup terpisah. Ini kebutuhan
  desain, bukan kapasitas akun yang sudah terkonfirmasi.
- Maksimum satu import/browser worker ONT, batasi resource dan ukur peak RSS/CPU di staging.
  Jangan memakai socket, process supervisor, cookie/session secret atau user-data-dir bot lama.
- Uji proxy65MiB, upload timeout120s, request60s sebagai titik awal, lalu ukur. Setting hanya
  vhost staging. Pastikan WSGI mengetahui HTTPS dari proxy yang dipercaya; jangan mengaktifkan
  ProxyFix untuk header dari klien umum. Tidak mengubah timeout/global limit Bot SA.
- Tentukan pengguna web→actor Telegram yang konsisten, user/role TL, tujuan laporan dan topik.
  Izin login Tactical, permission Drive, n8n activation dan Telegram send tetap persetujuan terpisah.

## 2. Backup dan pemasangan staging setelah izin deployment

Simpan commit/hash bundle, backup lengkap DB tujuan yang baru, config privat dan daftar grants.
Jalankan hanya migrations/ont_staging/032,033,034 pada DB staging. Jangan menjalankan
apply_database_migrations dengan DATABASE_URL produksi untuk ONT. Verifikasi identitas DB,
role, katalog tabel, indeks, constraint, migrasi repeat dan rollback transaksi pada PG13.
Role runtime hanya tabel ONT yang diperlukan; tidak dapat UPDATE/DELETE event/audit mentah.
Migration owner terpisah dari runtime; uji negative grants dan backup/restore pada role nyata.

Pasang standalone WSGI/worker dalam app terpisah, semua flags masih OFF. Health publik
hanya state, tidak membocorkan DB/credential. Jangan restart app Bot SA. Verifikasi health
dan kontinuitas bot existing secara read-only. Belum ada cron/scheduler atau n8n aktif.

## 3. Penerimaan end-to-end staging (approval pengujian terkontrol)

1. OFF: tidak ada route upload/DB reads/worker/browser/sender. Salah DSN harus ditolak,
   bukan fallback ke produksi. Wrong login/actor/group/CSRF/HTTPS harus gagal.
2. Nyalakan hanya fitur staging yang disetujui sementara; uji file asli48MB, batas64MiB,
   >64MiB, corrupt/macro/formula/key unknown, duplicate/concurrent upload, quota dan backlog.
   Request mengembalikan202; workerproses terpisah. Pemilik lain tidak bisa membaca receipt.
3. Cocokkan hash source, master Branch, event counts, status Tactical dan fingerprint manual
   sebelum/sesudah. Receipt antrean job_id berbeda dari import result.job_id.
4. Empat workflow baru di staging n8n saja. Actual Code node crypto/env/version audit,
   no second Telegram Trigger. Uji signature/expiry/replay, request-id conflict, queue saturation,
   worker crash/lease expiry. Tidak mengubah workflow existing. Source belum sah harus BLOCKED.
5. Setelah persetujuan login Tactical TERPISAH: akun khusus, MFA/OTP manual, export DPMIGNTE
   sah, selector/identitas/session baru. Tidak berbagi browser lama. Verifikasi status AH vs
   worklog AI dan headers export asli sebelum parser/upsert. Expiry harus berhenti, tanpa auto-login.
6. Native Sheets: gunakan clone staging Restricted yang disetujui; audit22sheet dan writers.
   Backup, compare expected, key-based A:D plan, manual L:O fingerprint. Jangan menghapus
   baris/sheet atau menimpa formula. Calling projection native lengkap tetap perlu wiring/review.
7. Web tiga panel: Branch/SA/STO/invalid combination, KPI invariants, real observation history,
   optimistic TL conflict, masked drilldown dan mobile/browser. Tidak membuat histori palsu.
8. Telegram tetap fake/capture transport. Setelah izin SEND yang terpisah baru uji satu pesan
   ke target yang disetujui melalui Application.bot existing: duplicate=no second message,
   timeout/receipt DB failure=UNCERTAIN, bukan retry otomatis. Jangan memasang bot token di n8n.
9. Matikan kembali test flags. Catat bukti, resource peak, latency p95, deny tests dan daftar
   persetujuan. Tidak naik ke produksi sebelum seluruh gate penerimaan dan izin deployment.

## 4. Monitoring

Endpoint privat /ont/staging/health: queue/outbox states, stale RUNNING, needs_review.
Pantau disk/quota, pending bytes, queue oldest age, parser duration/RSS, failed hashes,
UNCERTAIN, unexpected source delta, freshness sumber perSA dan endpoint latency.
Timestamp bisnis/source update bukan sync heartbeat; jangan menyebut data segar tanpa
heartbeat sumber nyata. Audit tanpa pelanggan, nama file, CP, alamat, password atau cookie.
Alarm terlebih dahulu melalui log/monitor staging; tidak mengirim Telegram tanpa approval.

## 5. Rollback dan rekonsiliasi

- Hentikan hanya worker/app ONT staging yang kelak dipasang; pertahankan fitur OFF.
  Jangan menghentikan Bot SA, n8n existing atau Tactical lama.
- Queue RUNNING yang kehilangan lease dan outbox SENDING ambigu masuk UNCERTAIN.
  Jangan mengubah kembali ke PENDING sebelum membandingkan import hash/receipt/sumber.
- TSEL rollback import job secara soft mempertahankan event/audit; status Tactical dan
  input TL tidak ikut diubah. Tactical rollback perlu snapshot replay sah, bukan auto-close.
- Native Sheets rollback hanya perubahan sel dari backup/expected yang diverifikasi;
  jangan restore seluruh workbook di atas input manual terbaru. Jangan hapus sheet.
- Restore backup hanya ke DB staging baru terlebih dahulu dan bandingkan fingerprint11tabel.
  Uji lokal sudah dilakukan; restore produksi/permission change selalu tindakan terpisah.
- Source FAILED/UNCERTAIN dan orphan setelah commit ambigu disimpan privat untuk ditinjau;
  jangan hapus massal. Retensi/quota harus disetujui sebelum jadwal berjalan.
