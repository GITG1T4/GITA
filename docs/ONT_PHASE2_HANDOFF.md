# ONT Mission Control — tahap 2, 18–19 November 2026

## Status yang benar-benar diuji

Worktree tetap terpisah dari checkout bot live. Tidak ada SSH/deployment/restart Aren,
migrasi produksi, login Tactical, pengiriman Telegram, perubahan izin/sheet/data Google,
atau koneksi/aktivasi n8n. Semua flag runtime ONT di `.env.example` tetap false.

### 1. Excel Telkomsel asli

File lokal `Monitoring ONT Replacement P3.xlsx`, 48.418.124 byte,
SHA256 `bb6b7b911e0643f562b6839f3ab98c87b5c9f6cf2f444cc65c4a6fa449f1d857`.
Parser menggunakan openpyxl read_only dan ZIP/XML preflight; file asli tidak diedit/disalin ke Git.
Master Branch dibaca read-only dari DATA BRANCH A6:D5005 menggunakan akun Google existing
dengan scope spreadsheets.readonly, bukan koneksi bot/Tactical/database produksi.

Hasil: 956 master, 952 referensi cocok, 75 event calling, 2 anomali; 18.087 referensi dan
14.805 event di luar Branch dikecualikan. Calling: 19 Berminat, 6 Tidak Berminat,
21 Menunggu Keputusan, 29 Belum Berhasil Dihubungi. Parse sekitar 8,05 detik pada mesin ini.
Angka adalah hasil file ini, bukan baseline hardcoded atau janji waktu server Aren.

Perubahan dari audit file nyata:
- Header `nd`, `hasil_caring`, `msisdn_recommendation`, `fa_address`, tiket DSC/INSERA didukung.
- PIC dan nama agent dipisahkan agar bukan duplicate header.
- Formula helper yang bukan field import diabaikan, tidak dievaluasi. Formula dalam field
  import tetap ditolak. `kal` tetap wilayah regional, bukan dianggap Branch.
- Output operasi setelah koreksi dibatasi ke header/agregat/hash/kode error. Pemeriksaan awal
  sempat mencetak sampel row ke keluaran alat; itu dihentikan dan tidak diulang. Tidak ada
  data pelanggan ditambahkan ke repository, laporan tes atau log aplikasi baru.

### 2. Portal upload privat

Blueprint `/ont/upload` dibuat tetapi tidak diregistrasikan ketika flag OFF. Untuk runtime
nanti, memakai autentikasi web existing DAN mapping username→actor allowlist terpisah,
gate akses PII, HTTPS wajib, CSRF berttl, pengecekan Origin, rate limit per actor,
batas 64 MiB file dan multipart, MIME/extension/ZIP/XML validation. Storage harus di luar
public_html/static/templates. Nama file pengguna tidak dipakai sebagai path.

Temporary file diproses terisolasi, dibatasi dan dibersihkan, audit hanya actor/action/code/hash.
Receipt tidak mengandung data pelanggan. Bot `/ontportal`/`/ontupload` menampilkan tombol
portal jika URL HTTPS sudah dikonfigurasi. Browser tetap harus login web; tidak ada token di URL.
Belum dapat digunakan di website Aren karena deployment/flag OFF sesuai instruksi.

Portal diuji browser lokal desktop dan 390px mobile dengan file sintetis: unggah, receipt
COMMITTED, tidak ada horizontal overflow. Upload file ASLI 48,4 MB diuji via Flask test client
ke PostgreSQL lokal; bukan uji jaringan/reverse proxy Aren.

### 3. PostgreSQL staging lokal

Karena user menyatakan belum ada staging, dibuat cluster PostgreSQL portable 17.11 khusus
loopback 127.0.0.1:55438, database disposable berprefix ont_test_. Tidak menggunakan
DATABASE_URL produksi. Biner dari distribusi EDB resmi; file/runtime hanya di artifacts yang di-ignore.
SSL dinonaktifkan HANYA pada proses tes loopback ini; tidak mengubah konfigurasi aplikasi/hosting.

Migrasi 032 dan 033 diuji nyata dan idempotent. Pengujian mencakup atomic rollback pada FK,
duplikasi dua proses bersamaan, source timestamp lama, konflik waktu sama, soft rollback,
rate limit bersamaan dan index partial untuk audit upload. Ditemukan/diperbaiki bug:
konflik pada timestamp lama terlewat ketika sudah ada event lebih baru.

Uji end-to-end file ASLI:
1. Clone 956 master/status ke database lokal baru (timestamp clone adalah test-copy time,
   BUKAN waktu event Tactical).
2. Tambah alokasi TL sintetis, fingerprint current Tactical dan dispatch.
3. Unggah file asli dua kali melalui route portal privat: 75 event, job sama, duplicate benar.
4. Fingerprint status Tactical dan input TL identik sebelum–sesudah; file temp terhapus.
5. Enam audit events tercatat. Dua unggahan sekitar 26,5 detik total pada mesin ini.

Database uji lokal bukan bukti performa/concurrency/backup/reverse proxy hosting Aren.
Cluster lokal dihentikan setelah pengujian; data uji tidak dijalankan sebagai layanan tetap.
Biner portable berasal dari [distribusi EDB](https://www.enterprisedb.com/download-postgresql-binaries)
yang ditautkan pada [halaman Windows PostgreSQL](https://www.postgresql.org/download/windows/).

### 4. Audit dashboard dan Apps Script (READ ONLY)

Seluruh grid/formula pada 22 sheet dibaca: 33.619 formula; dashboard berisi 94, 85, 100 formula.
Semua referensi sheet bernama ditemukan; tidak terdeteksi #REF pada formula yang dipindai.
Effective errorValue pada tiga dashboard: 0. Validasi aritmetika 15 scope Branch/dua SA/12 STO lulus.
Filter skenario dihitung read-only terhadap master; sel D5/L5 tidak diubah untuk menjalankan skenario.
Hal ini belum membuktikan semua perilaku visual interaktif di aplikasi Google Sheets.

Temuan:
- Tiga dashboard masih hidden=true; permission workbook masih anyone:writer.
- Tujuh formula Action/Quality masih berhenti pada 965/961; patch exact-formula/grid disiapkan
  pada tahap 1 tetapi TIDAK diterapkan. Input ALOKASI TL L:O dan seluruh data lama tetap utuh.
- Tidak ada native chart pada tiga tab (Command menggunakan SPARKLINE formula), Quality
  memiliki tiga conditional-format rule. Dua data-validation rule ditemukan pada dashboard.
- Freshness/baseline manual masih perlu diganti heartbeat sumber yang benar. Jangan menganggap
  timestamp bisnis customer sebagai timestamp sync.
- Enam file Apps Script dari salinan lokal diperiksa. Tidak ada panggilan deleteSheet/deleteRows;
  ada 15 panggilan clearContent/clearContents pada salinan berbagai versi/backup. Script tidak
  dijalankan/diedit dan belum dibuktikan sama dengan runtime deployed. Perlu audit target range
  sebelum memilih satu versi, terutama ledger dan salin ulang source.

### 5. n8n

Empat export JSON ada di workflows/ont, semua active=false dan HTTP node disabled.
Tidak ada Schedule Trigger karena jadwal belum disetujui. Manual trigger pun berhenti
kecuali runtime-approved flag dan scoped key sengaja disediakan.

Job hanya metadata, bukan workbook binary/PII. Code node menyusun body + timestamp + nonce
+ SHA256 + HMAC. Tanda tangan kode export diuji terhadap verifier Python: scope, perubahan
isi, expiry dan replay. Workflow tidak membawa credential literal/token bot dan tidak memakai
Telegram Trigger kedua. Pengiriman kelak melalui antrean Bot SA existing.

JSON ini DRAFT: belum di-import/divalidasi pada runtime n8n, endpoint queue/nonce persistence
dan consumer/sender belum deployed, credential/crypto allowlist belum dikonfigurasi, Drive
poller/arsip belum aktif. Jangan menganggap ada sinkronisasi/laporan otomatis yang berjalan.

### 6. Regresi

`python -m scripts.ont_pg_tests --all`: **288 passed, 380 subtests passed**, 0 skip/fail.
Satu warning berasal dari plugin pytest anyio di mesin pengujian; tidak mengubah dependency produksi.
Seluruh suite branch dijalankan termasuk tes SQL notifikasi, release assignment, FFG daily
yang sebelumnya dilewati; semuanya diarahkan ke PostgreSQL lokal baru. Tidak ada API live dipanggil.

## Masih memerlukan tindakan/persetujuan user

1. Atur cutover workbook/Drive ke Restricted dan daftar akun/role sah (jangan kirim password).
2. Tentukan staging hosting/host worker, akses web ONT, pemetaan username→audit actor,
   storage privat di luar public_html, kapasitas upload proxy, dan timeout request.
3. Sediakan akun ONT Tactical terpisah serta persetujuan login saat siap. Belum login/adapter export.
4. Tentukan grup/topik, scope dan jadwal laporan Telegram serta akses n8n khusus ONT.
5. Tinjau PR draft; deploy/migrasi/aktivasi tetap memerlukan izin terpisah.

## Reproduksi aman

```
python -m scripts.ont_realfile_audit <xlsx> --google-config-root <existing-config-root>
python -m scripts.ont_pg_tests --all
python -m scripts.ont_stage_realfile <xlsx> --google-config-root <existing-config-root>
python -m scripts.ont_dashboard_audit --google-config-root <existing-config-root>
```

File koneksi LOCAL khusus tersimpan di artifacts/pg_local/test_connection.json (ignored),
tidak dicetak/dikirim. Jangan menggantinya dengan URL database produksi.
Untuk mengulang tes pada mesin yang sama, mulai kembali hanya cluster `artifacts/pg_local/data`
melalui pg_ctl dari `artifacts/pg_local/pgsql/bin`, host 127.0.0.1 dan port 55438. Jangan mendaftarkan
service Windows/hosting dan hentikan cluster setelah tes. Tools tes opsional terpisah dalam
`requirements-ont-test.txt`; dependency runtime lama tidak diubah.

## Rollback

Tidak ada rollback produksi yang diperlukan karena tidak ada deploy. Pertahankan semua flag OFF.
Untuk tahap staging: soft rollback job TSEL mengeluarkan event dari read model tanpa menghapus
histori. Untuk file source tak valid, transaksi batal dan snapshot sah tetap dipakai.
Migrasi hanya menambah tabel/index ONT; tidak ada destructive down migration. Jangan menghapus
sheet/data lama sebagai bagian rollback. Pilih revert commit branch bila perubahan kode ditolak.
