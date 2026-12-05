# Review lokal: laporan BIMA/KPRO tetap terbaca saat sinkronisasi

Status: implementasi lokal untuk ditinjau, diperiksa kembali 4 November 2026. Tidak di-deploy. Tidak ada perubahan data operasional, skema, indeks, atau infrastruktur produksi. Pembacaan produksi hanya checksum tiga file dan enam baris log prewarm yang sudah ada; tidak ada load test.

## Penyebab yang terbukti

1. `bima_hybrid_web.register`: before_request mengembalikan 503 untuk seluruh halaman saat `generation != projected_generation` atau `projection_pending`. after_request juga mengganti respons 200 yang selesai dibuat dengan pesan 503 jika versi bergerak. Ini persis sumber pesan pada screenshot.
2. `web_app._build_bima_kpro_report_from_args`: cache miss menghitung laporan di thread request, membaca seluruh raw BIMA/KPRO dan mapping lalu menjalankan normalisasi/agregasi. Versi sumber mengubah cache key.
3. `ReportSnapshotCache.get_or_build`: seluruh filter berbagi satu `build.lock` blocking. Request pengguna lain dapat menunggu pekerjaan yang sama atau filter lain. Refresh tampilan tidak mengunduh sumber, tetapi dapat mengulang pengolahan raw pada cache miss.
4. `postgres_store.refresh_bima_kpro_reporting_canonical`: tiga TRUNCATE dilakukan di dalam transaksi publikasi bersama pengisian canonical/agregat. Transaksinya menjaga rollback tetapi TRUNCATE membutuhkan lock eksklusif yang menghalangi pembaca. Tidak terbukti bahwa data kosong sempat dipublikasikan; jangan menyebutnya kehilangan data.
5. Detail/Excel memiliki jalur canonical yang berbeda dari laporan Python; generation guard melindungi ketidaksamaan dengan menolak permintaan. Melepas guard saja akan menghilangkan jaminan konsistensi.
6. Frontend lama memakai location.reload untuk refresh berkala. API detail sudah memiliki AbortController; mekanisme ini dipertahankan.

Log produksi yang dibaca: prewarm 55.364 raw BIMA + 24.826 raw KPRO, beberapa durasi 37,57 / 46,36 / 47,43 / 50,48 / 53,85 detik dan satu hit 2,40 detik. Ini riwayat pengamatan, bukan benchmark sebelum/sesudah dengan kondisi identik.

## Implementasi

- `report_read_model.py`: snapshot privat immutable dengan token SHA-256 yang mencakup filter, tanggal, ruang otorisasi, kode dan revisi sumber. File payload ditulis dahulu, pointer aktif dipindah atomik setelah lengkap. Payload dengan warning atau sumber belum tersedia tidak dipublikasikan. Versi lama tetap dapat dibaca.
- HTTP membaca snapshot; tidak menjalankan pengambilan seluruh raw, parsing, normalisasi atau agregasi. Belum ada snapshot: halaman tunggu informatif, bukan angka nol. Cache/worker error tidak menghapus snapshot aktif.
- Satu worker lokal terpisah menggunakan lock OS, lease peluncuran 30 detik, dan budget antar-view 90 detik. Tidak membutuhkan Redis atau layanan baru. Batas ini diperiksa sebelum view berikutnya; satu build yang sedang berjalan tidak dihentikan paksa setelah 90 detik.
- Worker memeriksa kesiapan proyeksi dan revisi sumber sebelum serta sesudah build; sumber yang bergerak menggagalkan publikasi. Retry terkontrol melalui sumber berikutnya atau tombol pengguna; status pekerjaan privat mencatat jenis error saja.
- Pemicu prewarm setelah siklus sumber memakai worker yang sama. Permintaan berulang tidak membuat beberapa builder aktif. Refresh tampilan tidak memulai download BIMA/KPRO.
- Detail dan Excel dari halaman baru membawa `report_snapshot` dan membaca data order dari payload yang sama dengan kartu/tabel. Token lintas filter/akun ditolak. Assignment/status lapangan tetap di-overlay dari assignment SA terkini sesuai aturan bisnis yang sudah berlaku; ini informasi operasional live, bukan perubahan angka KPI snapshot.
- `bima_hybrid_web.py`: pengecualian guard hanya bagi halaman laporan dan detail/Excel yang membawa token snapshot tervalidasi. Guard halaman lain dan unduhan master raw tetap dipertahankan.
- Publikasi canonical lokal mengganti TRUNCATE dengan DELETE dalam transaksi yang sama sehingga pembaca MVCC dapat memakai isi yang telah commit. Tidak ada perubahan skema, definisi metrik atau penghapusan di luar transaksi. Dampak WAL/dead tuples perlu diukur pada staging PostgreSQL sebelum deployment.
- Frontend mengganti mount laporan setelah snapshot lengkap siap; filter, tab, kolom dan posisi scroll dipertahankan, pergantian ditunda saat dialog terbuka/filter belum diterapkan. Lifecycle event sebelumnya dibatalkan agar listener tidak menumpuk. Tidak memuat ulang dokumen untuk pergantian snapshot normal.
- Poll pekerjaan 20 detik, maksimal 30 pemeriksaan; berhenti pada gagal/tab tersembunyi. Sesudah READY, polling pekerjaan berhenti dan pemeriksaan ringan versi berikutnya berjarak dua menit. Tombol manual tersedia. Refresh lama halaman lain tidak diubah.
- Cache 256 MiB default (`REPORT_SNAPSHOT_MAX_BYTES`), 16 pointer view aktif setelah masa aman 30 menit. Snapshot lama dipertahankan minimal 30 menit. Jika budget penuh dan versi lama belum boleh dibuang, publikasi ditolak, snapshot aktif dipertahankan. Tidak menghapus file aplikasi atau raw master.

## Pengukuran lokal pada input/filter yang sama

Fixture adalah ekspor raw Oktober tersimpan, 4.527 BIMA + 2.864 KPRO. Tidak ada permintaan portal/database saat benchmark. Tidak dicetak data pelanggan/NIK. Hasil ada di `artifacts/report_read_model_review/benchmark.json`.

| Tahap | Detik |
|---|---:|
| BIMA baca/dekompresi | 0,0110 |
| BIMA JSON parse | 0,0255 |
| BIMA pemetaan kolom | 0,0082 |
| KPRO baca/dekompresi | 0,0058 |
| KPRO JSON parse | 0,0132 |
| KPRO pemetaan kolom | 0,0092 |
| Normalisasi/deduplikasi/agregasi awal bersama | 0,5560 |
| Serialisasi/publikasi snapshot lengkap | 0,2682 |
| Baca snapshot, median tiga pembacaan | 0,0648 |
| Baca metadata status | 0,000724 |

Payload snapshot: 8.922.346 byte. Seluruh struktur laporan hasil pembacaan sama dengan hasil perhitungan awal, bukan hanya total KPI. Pengukuran ini tidak mengukur response endpoint produksi, query count, lock wait PostgreSQL, penulisan database, atau kecepatan render di perangkat teknisi. Angka lokal bukan klaim percepatan server produksi. Normalisasi dan deduplikasi belum dipecah dari agregasi dalam angka ini.

## Verifikasi

- 88 tes terarah lulus: snapshot valid saat sumber bergerak; gagal publikasi; warning/empty source; pemisahan akun/filter/kode; token lama; storage budget; peluncuran paralel; no initial snapshot; auth; HTTP tidak mengagregasi; pinned detail/Excel selama processing; serta regresi aturan RE/PS/potensi/saldo/deduplikasi dan Excel.
- Python compile dan JavaScript syntax check lulus.
- Playwright pada server fixture localhost, tanpa data operasional: tiga pergantian snapshot, satu dokumen/navigasi, satu mount, satu sidebar, satu hero; tidak ada error console. Preview: `artifacts/report_read_model_review/preview.png`. Fixture sengaja tidak memakai database/sumber live; screenshot angka kosong bukan hasil operasional.
- Belum dilakukan: uji transaksi/EXPLAIN ANALYZE di staging PostgreSQL, pengukuran WAL/lock sebelum-sesudah, browser authenticated produksi, dan pengukuran endpoint produksi. Tidak ada bukti yang mendasari kebutuhan penambahan indeks atau upgrade hosting saat ini.

## Prasyarat review/deployment dan rollback

1. Hosting perlu mengizinkan satu subprocess Python pendek, lock file lokal, dan direktori privat `run/report_read_snapshots` yang writable. Cron/worker bot siklus sumber yang sudah ada menjadi pemicu pemanasan; belum diverifikasi bahwa kemampuan ini lolos pada seluruh kondisi LVE produksi.
2. Uji staging PostgreSQL dengan snapshot/fixture yang sama: pembaca berjalan saat publish, rollback di tengah transaksi, EXPLAIN query nyata, durasi publish, dead tuples/WAL. Jangan melakukan load test ke produksi.
3. Sebelum cutover, cadangkan hanya file yang disentuh dan siapkan snapshot awal untuk filter aktif melalui worker, menggunakan otorisasi yang benar. Jangan menjalankan poller Telegram kedua. Kapasitas disk 256 MiB mungkin perlu disesuaikan berdasarkan payload seluruh histori; jika penuh, snapshot lama tetap tampil dan status error harus ditindaklanjuti.
4. Rollback: pulihkan versi file sebelum patch sebagai satu paket (web_app, report/cache modules, hybrid guard, template, JS, postgres_store), restart web/bot secara terkendali. Tidak ada migrasi skema yang perlu dibalik. Cache baru boleh ditinggalkan tidak terbaca oleh kode lama; jangan menghapus raw master/database. File snapshot berisi data privat, akses filesystem harus tetap dibatasi.

Perubahan pengguna sebelumnya dipertahankan. Jangan menggunakan seluruh `git diff` sebagai patch deployment karena working tree sudah memiliki banyak perubahan sebelum pekerjaan ini.
