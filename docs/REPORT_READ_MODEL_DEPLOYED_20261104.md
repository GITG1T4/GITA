# Deployment laporan PostgreSQL — 4 November 2026

Perbaikan sudah dipasang di ArenHost. File aplikasi dipromosikan pada 07:50 WIB; setelah pemeriksaan tambahan, dua tampilan utama berhasil menerbitkan snapshot sumber generasi 208 secara otomatis pada sekitar 07:59 dan 08:00 WIB. Bot aktif sebagai satu proses. Tidak ada perubahan kredensial, assignment teknisi, definisi KPI, skema tabel operasional, maupun indeks produksi.

## Perubahan yang dipasang

- Halaman `/bima-kpro-report` membaca snapshot lengkap; parsing dan agregasi sumber tidak dikerjakan dalam request pengguna.
- Satu worker memproses perubahan. Revisi diverifikasi sebelum/sesudah build; sumber bergerak menjadi WAITING dan menjaga snapshot lama. Retry pekerjaan tetap terbatas.
- Kartu/tabel serta detail/Excel membawa identitas snapshot yang sama. Status assignment lapangan tetap informasi live yang terpisah dari angka KPI.
- Pemeriksaan revisi sumber dibagi antar-request selama 10 detik. Validasi worker selalu membaca revisi langsung, sehingga cache status tidak melemahkan validasi publikasi.
- Snapshot privat dikompresi: tampilan default 89.675.080 → 12.680.860 byte; AO 59.808.429 → 8.140.823 byte pada data staging yang sama. Pembaca juga kompatibel dengan snapshot JSON sebelumnya.
- Publikasi canonical/agregat memakai DELETE + INSERT dalam satu transaksi, menggantikan TRUNCATE. Ini mempertahankan pembacaan MVCC atas data lama; tidak menghapus data di luar transaksi.
- Refresh tampilan mengganti komponen, bukan memuat ulang dokumen. Filter/dialog/scroll dipertahankan sesuai uji browser lokal. Belum dilakukan pemeriksaan visual browser produksi yang terautentikasi; endpoint produksi diperiksa melalui HTTP terautentikasi.
- Paket dibuat dari baseline server dan hanya perubahan terkait laporan yang dipromosikan. Perubahan lokal pada kehadiran/logging/fitur lain tidak ikut terbawa.

## PostgreSQL dan staging server

Pemeriksaan read-only dengan statement timeout, tanpa load test:

| Query produksi sebelum perubahan | Waktu | Rencana |
|---|---:|---|
| Hitungan status canonical | 12,982 ms | Index Only Scan + Aggregate |
| Versi raw integration | 273,540 ms | Seq Scan + Aggregate, sekitar 80 ribu data |

Indeks yang sudah ada memadai untuk query ringkasan yang diperiksa; tidak ditambahkan indeks berdasarkan perkiraan. Pemeriksaan versi mahal tersebut kini dibagi antar-tab melalui metadata singkat. Belum ada pengukuran CPU/WAL jangka panjang.

Fixture PostgreSQL terisolasi, 100 data sintetis:

- Saat writer mengganti seluruh isi dalam transaksi, reader tetap membaca 100 data lama, sekitar 1,696 ms.
- Rollback writer mengembalikan isi awal.
- Schema fixture dihapus setelah pengujian; tabel WO asli tidak menjadi target fixture.

Staging menggunakan source DB aktual 55.371 BIMA dan 24.833 KPRO. Build awal 56–60 detik. Pembacaan HTML setelah snapshot tersedia 1,8–4,3 detik tergantung view/format dan kondisi server. Ini membandingkan tahapan berbeda pada snapshot yang sama, bukan klaim persentase percepatan seluruh server. Pemeriksaan status dari metadata 2,5–10,8 ms di test client server; pemeriksaan pertama yang membaca revisi langsung 0,7–0,85 detik.

## Validasi produksi

- HTTP terautentikasi pada alamat publik: `/health`, halaman, detail, dan Excel semuanya 200.
- Halaman/detail/Excel mengembalikan identitas snapshot yang sama.
- Endpoint status anonim 302 ke login.
- Staging mensimulasikan projection PROCESSING: halaman tetap 200 menggunakan snapshot lengkap.
- Generasi sumber 208 READY, dua request view aktif berstatus READY dan cocok dengan revisi sumber saat probe akhir. Ini membuktikan publikasi setelah deployment, bukan hanya hasil seed awal.
- Cache versi yang tersimpan pada probe tersebut: 62.466.188 byte; batas default 256 MiB. Kegagalan publikasi karena storage budget mempertahankan pointer lama.
- 89 tes terarah lulus setelah perbaikan kompresi/status; Python compile dan JavaScript syntax check lulus. Browser localhost sebelumnya membuktikan tiga pergantian snapshot dengan satu dokumen dan tanpa sidebar/KPI ganda.

Hasil HTTP akhir setelah publikasi generasi 208: halaman 3,72 detik, detail 3,80 detik (47 WO), Excel 3,47 detik, health 0,27 detik. Endpoint status READY; akses anonim 302. Angka jaringan ini bukan jaminan waktu pada setiap perangkat pengguna. Bukti akhir HTTP disimpan di server `artifacts/report_read_live_verify_20261104.json` dan disalin ke folder lokal `artifacts/report_deploy_20261104`.

## Operasi dan rollback

- Backup: `/home/telkomak/sa_backups/report_read_20261104_075010`.
- Tidak membutuhkan Redis, upgrade hosting, instalasi library baru atau perubahan konfigurasi database untuk aktivasi ini. Menggunakan Python/subprocess/lock file yang sudah diuji pada server ini. Tidak berarti seluruh kapasitas hosting sudah diaudit.
- Snapshot dan metadata di `run/report_read_snapshots` privat. Proses sinkronisasi bot tetap aktif; tidak menjalankan poller Telegram kedua.
- Autovacuum/dead tuples perlu dipantau pada siklus berikutnya karena DELETE menghasilkan versi baris lama. Tidak dilakukan perubahan parameter PostgreSQL global atau VACUUM FULL.
- Rollback: pulihkan file lama yang tercantum pada manifest backup, hapus hanya file tambahan dengan `before: null`, lalu restart web dan bot secara terkendali. File cache privat boleh ditinggalkan dan tidak dibaca oleh kode lama. Jangan menghapus master raw atau database.
- Backup awal mencatat SHA model versi awal deployment; `report_read_model.py` kemudian mendapat perbaikan transisi WAITING. Manifest lokal final mencatat checksum final. Tidak ada perubahan aturan data dalam perbaikan transisi ini.
