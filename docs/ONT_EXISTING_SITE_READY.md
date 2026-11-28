# ONT pada website Aren existing — checkpoint implementasi

> Update: pemasangan OFF sudah dijalankan dan diverifikasi. Lihat ONT_LIVE_OFF_RELEASE.md.
> Isi di bawah merekam tahap persiapan sebelum pemasangan tersebut.

Keputusan terbaru: gunakan website, login dan PostgreSQL Bot SA yang sudah ada.
Tidak mensyaratkan website/subdomain/database staging Aren baru. Persyaratan pemisahan
website/database pada laporan tahap4 adalah rencana lama yang digantikan keputusan ini.
Pengujian tetap memakai PostgreSQL lokal terisolasi, bukan database produksi.

## Hasil konkret

- Integrasi /ont-control-center dan /ont/upload memakai koneksi store existing dan
  login existing + allowlist actor. Menu ONT muncul hanya untuk akun yang berhak,
  dan tidak muncul sama sekali ketika flag OFF. Tidak membuat login/user database baru.
- Upload pada mode existing WAJIB async; konfigurasi portal ON/async OFF ditolak sebelum
  route didaftarkan. Worker terpisah memakai koneksi existing dan hanya tabel ONT.
- Tiga panel dashboard dapat membaca histori observasi dari DB yang sama. Kombinasi
  filter salah ditolak. Tabel belum siap/DB gagal memberi503 generik tanpa angka palsu
  atau detail koneksi. Ada tautan kembali ke website SA dan halaman upload.
- n8n disiapkan melalui satu endpoint HMAC. Hanya endpoint itu dapat dikecualikan dari
  login browser; semua halaman tetap diautentikasi. Keys invalid ditolak sebelum portal
  dipasang, sehingga tidak ada konfigurasi ONT setengah terpasang.
- Hook optional melindungi website lama dari konfigurasi/import ONT yang gagal. Tidak
  mengubah global session, batas upload atau auth website existing.
- Entry worker baru ont_existing_worker.py OFF tidak mengimpor store lama atau membuka DB.
  Tidak menjalankan scheduler, bot poller, browser Tactical atau pengiriman Telegram.

## Bukti audit dan uji

- **327 passed,380subtests passed**,0failed/skipped; satu warning plugin pytest anyio.
- Alur dengan koneksi existing diuji di DB lokal: upload202, workercommit, histori,
  dashboard3panel, akses akun/menu dan data sentinel fitur lama tetap sama.
- Excel asli48.418.124byte diuji ulang pada mode existing dengan DB lokal baru:
  master956,952referensi,75event,2anomali. Dua upload satujob; worker proses terpisah5,92s
  lokal, total6,60s. Tactical dan input manualTL tetap sama. Bukan SLA hosting Aren.
- Kegagalan tes awal disebabkan fixture baru memakai ID yang sama dengan suite historis;
  fixture dipisahkan, lalu seluruh suite lulus. Tidak mengubah rumus bisnis untuk meloloskan tes.
- Audit Aren READ-ONLY: schema bot_sa tersedia dan role existing memiliki CREATE pada
  schema tersebut. createdb/createrole tidak diperlukan untuk rancangan ini.
  Belum menjalankan CREATE TABLE atau migrasi apa pun pada produksi.
- Disk masih97,7% terpakai; kuota/per-vhost upload65MiB/timeout/worker resources belum
  diuji di Aren. Jangan mengklaim kesiapan upload hosting dari kecepatan testclient lokal.

## Paket siap ditinjau, belum dipasang

scripts/ont_existing_bundle.py mengambil hanya web_app.py dan templates/base.html live
secara read-only, lalu menambahkan hook/menu pada salinan lokal. Tidak mengganti kode
live dengan versi lama dari branch. Original code dilestarikan; tested overlay menolak
double-install/anchor ambigu. Snapshot server tidak di-commit ke GitHub.

Paket review lokal: artifacts/ont_existing_overlay_final/ont_existing_review_bundle.zip.
Manifest merekam hash dua file live dan37file overlay. Jika hash live berubah sebelum
pemasangan, hentikan dan bangun ulang paket. SQL032/033/034 berada di folder manual
terpisah, bukan bagian yang dijalankan otomatis ketika website dimulai.
Contoh konfigurasi: deploy/ont-existing.env.example, semua feature flag OFF.

## Langkah pemasangan setelah persetujuan

1. Recheck hash live, backup file dan DB terkait. Pertahankan Bot SA/layanan existing.
2. Dengan persetujuan migrasi produksi, jalankan hanya032/033/034 dari migrations/ont_staging
   untuk menambah tabel/index ONT di bot_sa. Tidak menjalankan migration runner umum,
   tidak mengubah data order/absen/gaji existing, tidak DROP atau menghapus sheet.
3. Buat private root di luar public_html; salin modul/template/static ONT lebih dahulu,
   verifikasi checksum; pasang hook web_app dan satu include menu terakhir. Flags tetapOFF.
   Pemasangan/reload website sendiri masih memerlukan persetujuan deployment.
4. Uji kontinuitas website/bot lama. Baru setelah izin aktivasi, isi allowlist dan nyalakan
   portal/dashboard/async/worker secara bertahap. Laporan, Tactical, n8n tetapOFF.
5. Uji upload nyata melalui HTTPS Aren dan resource worker; cocokkan hash/KPI/manualTL.
   Jika gagal: OFF fitur ONT, restore dua file dari backup yang tepat; jangan stop bot lama.
   Data/audit ONT dipertahankan untuk rekonsiliasi. Jangan menghapus source ambigu.

Tactical login, perubahan permission Google, n8n activation dan Telegram send tetap
memerlukan persetujuan terpisah. Tidak satu pun dilakukan pada checkpoint ini.
