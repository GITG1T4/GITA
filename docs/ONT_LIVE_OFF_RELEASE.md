# ONT terpasang di website existing — fitur OFF

> Update berikutnya: dashboard owner sudah diaktifkan setelah persetujuan user.
> Lihat ONT_OWNER_ACTIVE.md. Isi di bawah adalah bukti tahap pemasangan OFF sebelumnya.

Release: ont_off_20261119T055129Z,19November2026 sekitar12:51WIB.
Target: website Aren existing dan PostgreSQL existing. Tidak membuat website/database baru.

## Yang benar-benar dijalankan

1. Memeriksa hash web_app.py dan templates/base.html live terhadap paket review.
   Baseline /health200; proses Bot SA berjalan; belum ada tabel ONT.
2. Membuat backup privat di luar public_html:
   /home/telkomak/ont_release_backups/ont_off_20261119T055129Z.
   Backup mencakup dua file hook existing, .env asli, serta schema bot_sa lengkap melalui
   pg_dump13.23. Dump208.007byte. Ini backup SCHEMA, bukan dump seluruh data pelanggan;
   sebelumnya tidak ada tabel/data ONT yang perlu dibackup. Credential tidak dicetak.
3. Menjalankan hanya migrasi032/033/034 dari migrations/ont_staging di PostgreSQL13.23.
   Migrasi diperiksa parser: hanya transaksi/CREATE TABLE/CREATE INDEX/REVOKE dengan
   target bot_sa.ont_*. Tidak ada INSERT/UPDATE/DELETE atau perubahan tabel bisnis lama.
4. Memasang37file dari overlay yang dibangun atas salinan kode live. Module/template/static
   dipasang dahulu; include menu dan hook web_app terakhir. Seluruh file diverifikasi hash.
   Tidak menimpa live dengan web_app/base versi branch yang lebih lama.
5. Membuat private root /home/telkomak/ont_private/ont_mission,mode0700.
6. Menambahkan blok ONT OFF ke akhir .env; bytes konfigurasi/credential existing dipertahankan.
   Tidak mengubah password, token, sesi Tactical atau pengaturan layanan Bot SA.
7. Meminta reload Passenger website melalui tmp/restart.txt. Bot SA tidak direstart.

## Verifikasi sesudah pemasangan

Dua pemeriksaan terpisah semuanya lulus:

- /health200.
- Hash37file sesuai manifest.
- 11tabel ONT lengkap dan semuanya kosong.
- Daftar tabel legacy tetap sama; SQL migrasi tidak menargetkan data legacy.
- PID dan start time kedua proses bot yang tercatat tetap sama.
- Seluruh feature flag ONT false; endpoint/menu ONT tidak dibuka publik.
- /ont-control-center,/ont/upload dan/api/ont/jobs menolak akses tanpa login/fitur aktif.
- Smoke test Python3.11 pada server:28module ONT dan web_app dapat dikompilasi.
  install() dengan konfigurasi live OFF mengembalikanFalse, route map tidak berubah,
  dan tidak memanggil database. Tidak mengimpor bot.py untuk smoke test tersebut.
- Full suite sebelum pemasangan:331passed,380subtests passed,0failed/skipped;
  satu warning deprecation pytest anyio. Termasuk uji default read-only, SQL allowlist,
  jalur rollback saat apply gagal dan kewajiban verifikasi.

Tidak melakukan login TacticalPro, mengaktifkan n8n, mengirim Telegram, mengubah permission
Google atau menghapus sheet. Tidak ada import pelanggan/master ke DB produksi.

## Pemeriksaan lanjutan setelah jeda

Pada pemeriksaan sekitar16:27WIB, PID bot berbeda dari dua verifikasi awal. Proses bot
saat ini mulai13:58WIB, sekitar satu jam setelah pemasangan12:51WIB. Karena itu pernyataan
PID tidak berubah di atas hanya berlaku pada pemeriksaan langsung sesudah deployment,
bukan jaminan bahwa tidak ada restart selama beberapa jam berikutnya.
bot.py masih memiliki mtime14November; release tidak menyalin/mengubah bot.py dan tidak
memanggil restart bot. Penyebab restart kemudian belum dapat dipastikan dari audit terbatas.
Website tetap /health200; file release cocok, tabel legacy tetap, seluruh flagOFF dan tabel
ONT kosong. Pemeriksaan environment proses aplikasi tidak menemukan ONT flag eksternal ON;
.htaccess juga tidak berisi override ONT. Tidak melakukan rollback layanan sehat hanya karena
PID berbeda setelah jeda. Bukti follow-up dan status layanan dicatat terpisah dari verifikasi awal.

## Status yang akan terlihat pengguna

Kode sudah terpasang, tetapi menu dan halaman ONT belum aktif. Ini sesuai tahap pemasangan
dengan semua flag OFF. Tabel kosong tidak berarti956WO sudah tersinkron; belum ada source
master produksi yang diimpor. Jangan menampilkan angka lokal sebagai angka operasional live.

## Langkah berikutnya yang memerlukan persetujuan aktivasi

Tentukan akun web/actor yang berhak dan sumber master yang disetujui. Aktifkan secara
terbatas portal/dashboard/async/worker setelah verifikasi kuota dan batas upload HTTPS.
Uji file asli melalui website Aren, bukan hanya Flask testclient lokal. Konfirmasi KPI,
status Tactical, input TL, hash/receipt dan resource worker. Native Sheets sync tetap OFF.

Tactical login, n8n activation, Telegram send dan permission Google tetap persetujuan terpisah.
Tidak ada worker/scheduler ONT yang dijalankan terus-menerus dalam release ini.

## Rollback

scripts/ont_live_off_release.py memiliki jalur rollback hook jika apply/check gagal:
pulihkan hanya web_app.py dan templates/base.html dari backup privat, reload website,
pertahankan blok OFF. Jangan restart Bot SA, DROP tabel atau menghapus histori/audit.
Migrasi additive dan module baru yang tidak aktif dipertahankan untuk audit/review.
Sebelum rollback manual, cocokkan file live dengan manifest agar perubahan pihak lain
tidak tertimpa. Rollback tidak diperlukan pada release ini karena semua check lulus.

Bukti agregat: ont_live_off_evidence.json. Backup lengkap dan snapshot kode live tetap
di lokasi privat; tidak disertakan ke GitHub.
