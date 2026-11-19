# ONT Mission Control — Runbook website existing

Checkpoint terbaru: `ONT_OWNER_ACTIVE.md` dan `ONT_MASTER_SOURCE_VALIDATION_20261119.md`.
Dashboard owner-only aktif; master 956 WO telah diimpor ke ONT PostgreSQL dari Branch
`DATA BRANCH` yang terakhir dimodifikasi 19 Nov 2026 pukul 18:48 WIB. Per-area MTW export
masih stale (23 Okt) dan memiliki 76 perbedaan status terhadap Branch master; jangan
reimport file lama sebagai sumber terkini. Source timestamp di ONT adalah modifiedTime
snapshot, bukan update time per WO.

Upload/worker/Tactical login/n8n/Telegram tetap OFF. Import memakai tabel ONT yang sudah
ada, backup data ONT dahulu, tidak menjalankan migrasi/deploy/restart, serta meninggalkan
dispatch manual, calling, QC, dan histori progres tanpa perubahan. Backup path, hash,
agregat dan readback tercatat pada `ONT_MASTER_SOURCE_VALIDATION_20261119.md`.

Checkpoint pemasangan OFF di bawah tetap disimpan sebagai riwayat release sebelumnya.

Checkpoint terbaru: ONT_LIVE_OFF_RELEASE.md. Paket sudah dipasang pada19November2026
dengan seluruh flag OFF;11tabel ONT kosong,website sehat,Bot SA tidak direstart.
Pernyataan belum deploy pada laporan tahap sebelumnya adalah catatan historis.

Keputusan terbaru: ONT_EXISTING_SITE_READY.md — gunakan website/login/database existing.
Website/database Aren baru tidak lagi menjadi prasyarat. Dokumen tahap4 di bawah adalah
catatan rencana staging sebelumnya; pengujian lokal terisolasi tetap dipertahankan.
Semua fitur OFF. Tidak ada deploy, restart, login Tactical,
migrasi produksi, aktivasi n8n, pengiriman Telegram atau perubahan permission Drive.

## Status yang benar

Portal privat 64 MiB telah dibuat dan diuji lokal, termasuk Excel asli 48.418.124 byte
pada tahap 2. Batas multipart file+1 MiB. Batas proxy/timeout Aren belum terbukti.
Bot memakai Application existing, file kecil maksimal20MB; file besar melalui HTTPS portal.
Flask integration.install memasang portal/dashboard hanya jika master/fitur flag ON,
review PII dan mapping username web ke actor sah. OFF tidak mendaftarkan route/akses DB.
Dashboard mensyaratkan HTTPS, auth existing, allowlist. Script tab eksternal sesuai CSP.

Adapter Tactical khusus tersedia tetapi BELUM wired atau dijalankan: selector/account
review wajib, proses browser baru, hanya storage state ONT; tanpa login/save sesi/attach
browser lama. CLI masih health-only. Export asli dan parser Tactical masih harus diuji.
Laporan aggregate dari Repository.snapshot ke outbox disiapkan. Adapter sender menggunakan
Application.bot existing sudah diuji dengan transport tiruan; tidak dipasang/dijadwalkan.
/ontreport manual juga memerlukan reports flag + private chat + otorisasi existing.
Empat draft n8n inactive, HTTP disabled, metadata HMAC, no redirects/retries, no Telegram
Trigger. Queue API/nonce persisten/consumer sudah diimplementasikan dan diuji lokal.
Drive adapter memverifikasi metadata/archive setelah commit melalui gateway tiruan;
gateway Google nyata dan n8n runtime belum terhubung.

## Uji lokal

python -m scripts.ont_pg_tests --all
python -m unittest tests.test_ont_phase3 tests.test_ont_workflows -q
node --check static/ont_mission.js
git diff --check

Cluster khusus127.0.0.1:55438/user ont_staging/database baru ont_test_*. Konfigurasi privat
artifacts/pg_local (ignored). Jangan mengganti dengan DB produksi. Mulai/hentikan hanya
cluster lokal melalui pg_ctl, bukan service/bot kedua. Audit hosting: python -m
scripts.ont_host_readiness; read-only, connect8s/statement5s, metadata tanpa PII/secrets.

## Syarat staging Aren (belum dibuat atau diizinkan deploy)

1. App/hostname/database/role khusus staging, terpisah produksi.
2. Storage di luar public_html, directory0700/file0600, quota/retensi. Disk server98%
   terpakai; free space bukan jaminan quota akun. Uji worker CPU/memory/single-flight.
3. Proxy minimal65MiB multipart untuk file64MiB; uji upload HTTPS dan timeout request/worker.
   Jangan mengubah limit/timeout global Bot SA hanya untuk ONT.
4. Role/allowlist web dan Telegram serta secret/session staging sendiri.
5. Backup lalu migrasi032/033/034 dari migrations/ont_staging hanya DB staging;
   folder ini tidak dipindai migration runner Bot SA. Cek collision/idempotency/concurrency/
   transaksi/restore. PG lokal17.11 berbeda dari Aren13.23, perlu uji versi setara.
6. Akun Tactical khusus, selector export dan identitas; login perlu persetujuan terpisah.
7. Tujuan/scope/jadwal laporan dan sender existing, rekonsiliasi UNCERTAIN tanpa auto-retry.
8. Runtime n8n/crypto/env policy, queue nonce+dedupe, Inbox membership dan archive-after-commit.
   Permission Drive tidak boleh diubah tanpa izin.

## Sheets dan rollback

22 sheet dipertahankan. Backup native lengkap owner-only sebelum tujuh formula diubah:
Action G9/M9/S9/Y9/AG18 dari965 ke1100; Quality S9/Y9 dari961 ke1000 sesuai grid.
7/7 readback sesuai; L:O ALOKASI TL dan semua gid sama. Tiga dashboard tetap hidden.
33.619 formula diaudit; temuan batas lama7→0, error dashboard0,15 scope aritmetika valid.
Tidak menjalankan Apps Script atau mengklaim filter/chart runtime sepenuhnya tervalidasi.
Sharing file asli tetap perlu review sebelum sinkronisasi PII baru.

Rollback kode: revert patch tahap3/pertahankan semua flags false. Produksi belum diubah.
Rollback Sheets: ont_dashboard_formula_rollback.json, compare current dengan expected
sebelum menulis hanya tujuh sel/userEnteredValue. Jangan restore seluruh workbook di atas
input TL terbaru. Backup ID tercatat dalam ont_phase3_evidence.json.
Queue receipt job_id berbeda dari import job_id (ada pada receipt.result.job_id).
Rollback TSEL memakai import job_id, bukan nomor antrean. Rollback bersifat soft;
event/audit dipertahankan, Tactical perlu replay snapshot sah. Jangan
DROP/CASCADE atau hapus sheet/data lama. Sumber FAILED/UNCERTAIN dan sumber dengan
hasil commit ambigu tetap privat untuk rekonsiliasi; tidak dihapus otomatis.
Role/quota/retensi dan gateway arsip Drive nyata masih harus disiapkan sebelum aktif.
