# Tahap 4 — Staging Preparation & Integration Finalization

Status: **staging lokal terpisah sudah dibuat dan diuji; staging Aren belum tersedia**.
Semua konfigurasi tersimpan tetap OFF. Tes memakai override sementara dalam proses tes,
bukan aktivasi layanan. Tidak merge ke main atau deploy.

## Implementasi yang selesai

- Tahap3 commit808c045 telah di-push; remote hash dikonfirmasi sama. Tahap4 berada pada
  branch pengembangan yang sama. Tidak ada perubahan layanan produksi.
- Database lokal ont_staging_* dan bundle privat artifacts/ont_phase4_staging dibuat,
  dengan kredensial lokal/session/HMAC sendiri, tanpa token Bot SA atau sesi Tactical.
- Standalone WSGI dan worker tidak mengimpor bot.py/web_app.py atau .env lama. OFF tidak
  membuka koneksi DB atau menjalankan worker. Staging wajib DSN sendiri; tidak fallback
  ke DATABASE_URL produksi. PostgreSQL remote wajib TLS verify-full.
- Migrasi032/033/034 dipisahkan ke migrations/ont_staging, di luar discovery migrasi umum
  Bot SA. Runner legacy tidak diubah. Tidak ada migrasi dijalankan pada Aren.
- Portal64MiB menjadi async: private source/hash,202/receipt owner-only, polling status,
  worker terpisah. HTTPS/auth/CSRF/rate-limit, multipart65MiB dan backlog10 disiapkan.
  File corrupt ditolak worker; sumber commit sukses dibersihkan. Sumber FAILED/UNCERTAIN
  atau hasil commit ambigu tetap privat untuk rekonsiliasi, bukan dihapus otomatis.
- Bot upload kecil mempunyai jalur async opsional tanpa parse di handler; file besar
  tetap diarahkan ke portal. Semua command/flag tetap tidak diaktifkan pada bot live.
- API n8n metadata memakai scoped HMAC, window120s, nonce PostgreSQL unique, dedupe
  request-id/scope/payload, lease/SKIP LOCKED dan audit. Stale/ambigu masuk UNCERTAIN.
- Empat export n8n tetap inactive, HTTP disabled, no Telegram Trigger. JS aktual diuji
  ke Flask API dan consumer lokal; tidak di-import/diaktifkan pada server n8n.
- Adapter laporan menerima Application.bot existing: target allowlist, atomic outbox claim,
  dedupe, timeout45s, receipt dan audit. Tidak dipasang ke scheduler/handler produksi.
  Seluruh pengujian send memakai AsyncMock; tidak memanggil Telegram API.
- Drive adapter menguji membership folder, akses privat, size, version dan archive setelah
  commit. Gateway tiruan saja; belum ada koneksi Google nyata melalui adapter runtime.
- Tactical adapter tetap tidak wired; selector/menu/akun/MFA/izin export/parser asli belum
  diverifikasi melalui login. Tidak menggunakan sesi/browser/proses bot Tactical lama.

## Bukti pengujian

- Full suite: **320 passed,380subtests passed**,0failed/skipped; satu warning pytest anyio.
  PostgreSQL17.11 lokal, seluruh SQL regression di loopback, bukan DB Aren.
- Auth/HTTPS/CSRF/job ownership, migration repeat, nonce/replay, queue race/lease, invalid
  source, private retention, Bot async, report dedupe/ambiguity dan manual conflict diuji.
- Actual JS empat n8n export ke API/consumer diuji. report.progress/exceptions.scan
  COMMITTED; source tanpa adapter sah BLOCKED sesuai desain, tidak mencoba login/download.
- Excel asli48.418.124byte: master956,952referensi,75event,2anomali. Dua upload satu job;
  transfer dua kali0,63s lokal, worker proses terpisah7,41s, total8,10s. Bukan SLA Aren.
  Tidak parse dalam request; status Tactical/input TL tetap sama. Replay tidak parse ulang.
- Backup pg_dump/restore ke DB lokal baru: fingerprint **11 tabel ONT identik**, termasuk
  master/snapshot/calling/manual/antrean/audit. Backup privat tidak masuk GitHub.
- Audit ulang22sheet/33.619formula:0temuan batas lama,0effective error dashboard,
  15scope aritmetika valid. Tidak ada Google write/delete/permission change tahap4.
- Tiga panel web memakai read model PostgreSQL sama. Filter SA/STO bertentangan ditolak;
  histori hanya observasi tersimpan. TL edit version-checked; TSEL tidak menulis Tactical/TL.
- Native Sheets projection A:D key-based diuji dengan gateway tiruan, mempertahankan ID
  hilang dan manual L:O. Gateway Google nyata dan read model calling native belum dipasang.
- compileall, node --check dan git diff --check lulus. Perbaikan encoding dokumentasi
  tidak memengaruhi kode/data; readiness report ini ditulis ulang dalam UTF-8.

## Audit Aren read-only dan hambatan

PostgreSQL13.23 terjangkau; transaksi read-only terverifikasi. Role existing tidak mempunyai
createdb/createrole/superuser; database staging belum ada. Python3.11/package utama tersedia.
Disk sekitar97,7% terpakai, sekitar43GB free pada probe; bukan jaminan kuota akun.
Kuota akun, CPU/memory worker, proxy/body limit, timeout dan HTTPS upstream belum terbukti.
Tidak membuat DB/schema/direktori/app dan tidak me-restart apa pun pada Aren.

Yang masih diperlukan:

1. Admin hosting menyediakan DB/role/app/vhost/storage staging dan kuota terpisah.
   Deployment staging tetap memerlukan izin; belum ada endpoint Aren staging berjalan.
2. Uji pada PostgreSQL13.23 setara Aren; lokal17.11 belum membuktikan runtime13 end-to-end.
3. Akun khusus Tactical serta persetujuan login, selector/export dan parser asli.
4. Runtime n8n/crypto policy, gateway Drive restricted, tujuan/jadwal/topik laporan dan
   persetujuan kirim Telegram. Tidak ada workflow/sender yang diaktifkan.
5. Native workbook masih berisiko sharing publik menurut audit sebelumnya. Tidak ada
   penambahan PII/write sync. Restriction/role dan writer ownership perlu persetujuan.
   Read-check Sheets bukan server-side compare-and-swap; petakan Apps Script lama dahulu.
6. Tetapkan kuota/retensi/monitoring sumber FAILED/UNCERTAIN sebelum aktivasi. Jangan
   menghapus sumber ambigu hanya karena HTTP gagal. Periksa receipt/hash terlebih dahulu.

Tidak mengklaim tes branch lokal sebagai bukti seluruh runtime Bot SA live tervalidasi.
Tidak ada produksi yang perlu di-rollback karena tidak ada deployment/migrasi produksi.

## Operasional

ONT_STAGING_E2E_PLAN.md berisi tahapan penerimaan, backup, monitoring dan rollback.
RUNBOOK_ONT.md membedakan queue job_id dengan import result.job_id.
deploy/ont-staging.env.example dan nginx.conf.example adalah usulan OFF, belum dipasang;
Aren mungkin memerlukan ekuivalen Passenger/Apache. Evidence agregat tanpa pelanggan,
password atau URL berkredensial disimpan di ont_phase4_evidence.json.
