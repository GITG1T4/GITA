# ONT dashboard aktif untuk owner

Release ont_owner_20261119T094040Z,19November2026 sekitar16:40WIB.
Izin user mencakup aktivasi ONT pada website existing dan pekerjaan lanjutan dalam scope
yang sama. Tidak mengartikan izin tersebut sebagai login Tactical, aktivasi n8n, Telegram
send atau perubahan permission Google; batas khusus tersebut tetap dipertahankan.

## Status aktual

- Menu ONT Mission Control tersedia bagi akun login owner existing saja.
- /ont-control-center aktif, ONT_ENABLED/DASHBOARD/HISTORY/PII_ACCESS_REVIEWED=true.
- Pemetaan web username ke actor memakai WEB_LOGIN_USERNAME dan TELEGRAM_OWNER_CHAT_ID
  existing. Tidak membuat/mengubah password atau membocorkan nilai credential.
- Portal/upload,worker,queue API,Tactical,n8n,report/send dan native Sheets sync tetapOFF.
- Master terkini sudah diimpor dari `DATA BRANCH` setelah validasi read-only. Tabel master
  berisi 956 WO dan snapshots 956; calling/manual/progress history masih 0. Lihat
  `ONT_MASTER_SOURCE_VALIDATION_20261119.md` untuk provenance, backup, dan agregat.
- Source time yang tersimpan adalah waktu modifikasi snapshot Google, bukan waktu update
  individual WO. Per-area export MTW sebelumnya stale; perubahan statusnya tidak dipakai.
- Audit OWNER_DASHBOARD_ACTIVATED tercatat satu kali saat aktivasi awal; saat itu tidak ada
  data bisnis yang ditulis. Impor master pertama dilakukan kemudian dan dicatat di laporan
  validasi sumber.

## Bukti pengujian

Full suite335passed,380subtests passed,0failed/skipped, satu warning pytest anyio.
Tambahan tes: empty master tidak dipresentasikan sebagai angka operasional, pemetaan owner
harus valid/positif, konfigurasi auth wajib, hanya dashboard yang diaktifkan, Python3.11 syntax.

Verifikasi langsung menggunakan tab Edge dengan sesi owner yang sudah login, bukan
cookie/session buatan atau bypass login:

1. Halaman ONT berubah dari404 menjadi dashboard ONT.
2. Command Center360,Action Center,Quality Intelligence dapat diklik dan panel berubah.
3. Filter Palangkaraya/PLK diterapkan dan tampil sesuai URL; kembali Semua SA/STO berhasil.
4. Menu ONT terlihat pada website existing dan dapat membuka dashboard tersebut.
5. Screenshot asli tersimpan privat di artifacts/ont_owner_live.png; tidak ada data pelanggan.
6. Guest tanpa cookie mendapat302 ke login, /health200. Mapping hanya satu owner.

Pemeriksaan awal aktivasi sempat mendapat403 dari probe HTTP tanpa User-Agent eksplisit;
belum ada perubahan saat itu. Probe diperbaiki memakai agent monitoring yang sama dengan
release sebelumnya, lalu /health200 dan aktivasi berhasil. Tidak mengubah proteksi situs.

## Perubahan produksi dan rollback

Backup privat: /home/telkomak/ont_release_backups/ont_owner_20261119T094040Z.
Hanya ont_mission/web.py,templates/ont_mission.html dan blok konfigurasi ONT yang diperbarui.
Bytes konfigurasi existing tetap menjadi prefix .env; password/token/sesi tidak diubah.
Reload Passenger website saja; proses Bot SA tetap sama selama transaksi aktivasi.

Jika perlu rollback aktivasi: kembalikan dua file dari backup setelah cek hash/drift,
nonaktifkan master/dashboard/history ONT dan hapus hanya blok aktivasi terkait. Jangan
menimpa credential/config pihak lain atau menghapus audit/data. Tidak menjalankan DROP.

## Batas berikutnya

Halaman kini membaca master 956 WO dari PostgreSQL. Calling, dispatch manual, QC,
upload/worker dan histori progres belum berisi data. Langkah berikutnya adalah verifikasi
tampilan dengan sesi owner, lalu uji upload/worker secara terpisah. Jangan memakai waktu
copy atau snapshot workbook sebagai tanggal update individual WO Tactical.
Login Tactical tetap belum dilakukan; Google sharing/permission tidak berubah.
