# Tahap 3 — Integration Readiness, 19 November 2026

Status: persiapan lokal teruji; kesiapan staging Aren BERSYARAT. Semua fitur tetap OFF.
Tidak deploy/restart, login Tactical, mengubah credential/sesi lama, migrasi produksi,
mengaktifkan n8n, mengirim Telegram atau mengubah permission Drive. Perubahan live hanya
7 formula Sheets yang diminta setelah backup lengkap.

## Audit Aren read-only

Python3.11.18; Flask3.1.3, Werkzeug3.1.8, psycopg3.3.4, openpyxl3.1.5,
Playwright1.60.0, python-telegram-bot22.8 tersedia. PostgreSQL13.23 terjangkau;
transaction_read_only=on. Tidak ada DDL/DML atau query pelanggan.
ONT flags belum terpasang (efektifOFF), kode ONT belum ada di runtime live.
Dedicated private root belum ada dan tidak dibuat. Disk98% digunakan (~44,97GB tersedia
saat probe, bukan quota akun); open-files1024. Auth/session secure terdapat pada sumber,
namun batas proxy upload, timeout dan isolasi kapasitas worker BELUM terverifikasi.

## Perubahan lokal

- Flask portal/dashboard terisolasi dengan flag, PII review, username→actor allowlist.
  OFF tanpa route/DB startup. HTTPS/auth, masked number, no-store/CSP; script tab eksternal.
- Adapter export Tactical terpisah, belum wired: review selector/account wajib, browser
  baru, hanya ONT storage state, identitas cocok, tanpa login/save sesi/attach legacy.
  Guard path/extension/size; export asli masih pending validation dan parser Tactical asli.
- prepare() laporan memakai read model PostgreSQL tervalidasi, aggregate-only/outbox
  idempotent. OFF/empty snapshot tidak antre. Tidak ada sender/scheduler aktif.
- Empat draft n8n inactive, HTTP disabled, no Telegram node/trigger, HMAC expiry/replay,
  HTTPS origin, redirectsOFF/retryOFF, ID draft stabil. Tidak import ke runtime n8n.

## Sheets

Backup native seluruh22sheet, metadata backup hanya owner. Izin asli tidak diubah.
Expected formula7/7 cocok sebelum batch. Hanya userEnteredValue berubah:
Action G9/M9/S9/Y9/AG18 sampai1100; Quality S9/Y9 sampai1000.
Readback7/7 sesuai. ManualL:O fingerprint dan seluruhgid sama. Audit33619formula,
temuan7→0, effectiveerror dashboard0→0;15scope aritmetika valid.
Audit dependensi statis bukan bukti seluruh AppsScript deployed/filter/chart runtime.
Format diverifikasi melalui CellData; tidak unhide atau merender GoogleUI.
Satu pembacaan connector sempat mengembalikan identifier pelanggan ke keluaran alat.
Verifikasi selanjutnya hanya mengeluarkan hash/agregat; identifier tidak disimpan dalam
kode, dokumentasi atau evidence. Keluaran awal itu tidak dapat dianggap bebas PII.

## Hasil uji

Full branch suite: 299 passed,380subtests passed,0failed/skipped; PostgreSQL17.11 lokal
terisolasi. Seluruh SQL regression diarahkan ke loopback, tidak menggunakan Aren.
Uji baru: flagOFF tanpa efek, review/auth/HTTPS, antre laporan aggregate/empty snapshot,
larangan path/session lama, plan unreviewed tidak launch, download sintetik+browsercleanup,
HMACJS-Python/expiry/replay, URLunsafe/redirect/trigger dan IDstabil.
node --check dan git diff --check lulus. Satu warning deprecation plugin pytest anyio.
File asli48MB teruji tahap2; parser tidak diubah tahap3, tidak diulang.
Setup ACL cluster lokal sempat gagal; diperbaiki hanya folder test privat. Regression
previewHTTP awal ditolak HTTPSguard, diperbaiki opt-in loopback-only. Runtime tetapHTTPS.

## Sisa pekerjaan sebelum penerimaan staging

Staging Aren belum tersedia. Perlu app/DB/role/storage terpisah, quota/proxy65MiB/timeout/
workerresource test dan uji PG13.23 (lokal17.11). Akun Tactical khusus+selector export+
persetujuan login. Tujuan/scope/jadwal laporan, sender existing/receipt ambiguity.
QueueAPI+nonce persisten, Drive membership/archive dan runtime n8n belum terhubung.
Sharing file asli masih blocker sinkronisasiPIIbaru. Tidak ada klaim produksi lebih cepat
atau seluruh BotSA runtime live telah tervalidasi dari tes lokal branch ini.

Rollback: RUNBOOK_ONT.md; inverseformula+backupID dalam evidence. Tidak ada produksi
yang perlu di-rollback karena tidak ada deployment.
