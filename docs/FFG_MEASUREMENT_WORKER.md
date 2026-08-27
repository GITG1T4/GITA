# FFG Measurement Worker

Pengukuran IBooster tidak berjalan langsung dari ArenHost karena domain
`maintenance-bppn.treg6.my.id` mengarah ke jaringan privat. ArenHost menjadi
pengendali antrean dan penyimpan PostgreSQL; laptop yang terhubung VPN menjadi
worker pengukuran.

## Konfigurasi

1. Isi `FFG_WORKER_API_TOKEN` dengan nilai yang sama pada ArenHost dan laptop.
   Jika dikosongkan, sistem memakai `KPRO_WORKER_API_TOKEN` yang sudah ada.
2. Isi `FFG_WORKER_API_BASE_URL` di laptop dengan URL web SA Palangkaraya.
3. Pastikan Playwright Chromium/Edge tersedia di laptop.
4. Sambungkan VPN, kemudian jalankan `login_ffg_local.bat`.
5. Login pada jendela browser khusus yang terbuka. Setelah login terdeteksi,
   browser dan CMD menutup otomatis dan worker langsung berjalan tersembunyi.

Cookie dan profil browser tersimpan hanya di `sessions/ffg_browser_profile` dan
`sessions/ffg_storage_state.json` pada laptop dan tidak boleh dimasukkan ke Git
atau dipindahkan ke ArenHost.

## Operasional

- **Ukur yang belum diukur** membuat antrean hanya untuk nomor FFG yang belum
  mempunyai histori pengukuran pada tanggal terpilih.
- **Ukur ulang semua** membuat antrean untuk seluruh nomor internet valid dalam
  garansi aktif pada tanggal terpilih.
- Setiap job berisi maksimal 1.000 nomor dan worker menjalankan maksimal 40
  permintaan paralel dengan jeda antar-chunk.
- Hasil disimpan setiap chunk. Putus jaringan tidak menghapus hasil yang sudah
  berhasil.
- Jika sesi login habis, job berubah menjadi `PAUSED_AUTH`. Jalankan kembali
  `login_ffg_local.bat`; job tersebut otomatis kembali menjadi `PENDING`.

## Urutan deployment

1. Deploy kode dan jalankan migrasi `026_ffg_measurement_worker.sql` di ArenHost.
2. Isi `FFG_WORKER_API_TOKEN` ArenHost, lalu restart web.
3. Update checkout laptop ke commit yang sama dan isi konfigurasi worker.
4. Login lokal dan jalankan worker.
5. Uji pertama dengan lingkup kecil sebelum mengantrekan seluruh FFG aktif.
