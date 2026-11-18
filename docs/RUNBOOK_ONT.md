# ONT Mission Control — Runbook tahap 3

Checkpoint 19 November 2026. Semua fitur OFF. Tidak ada deploy, restart, login Tactical,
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
Laporan aggregate dari Repository.snapshot ke outbox disiapkan; sender/scheduler belum ada.
/ontreport manual juga memerlukan reports flag + private chat + otorisasi existing.
Empat draft n8n inactive, HTTP disabled, metadata HMAC, no redirects/retries, no Telegram
Trigger. Queue API/nonce persisten/consumer/Drive archive belum terhubung.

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
5. Backup lalu migrasi032/033 hanya DB staging; cek collision/idempotency/concurrency/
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
Rollback TSEL soft; event/audit dipertahankan, Tactical perlu replay snapshot sah. Jangan
DROP/CASCADE atau hapus sheet/data lama. Arsip Drive/retensi belum diimplementasikan.
