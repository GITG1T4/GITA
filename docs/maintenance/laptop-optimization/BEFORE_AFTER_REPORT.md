# Pengukuran sebelum dan sesudah

Windows Performance CIM dan daftar proses/port, empat sampel per tahap pada 2 Desember 2026. Sebelum 20.39.47–20.39.59 WIB, sesudah 20.40.47–20.40.59 WIB. Inventarisasi metadata disk berjalan pada kedua jendela. RAM digunakan = 15.482 MiB terlihat dikurangi RAM tersedia.

| Parameter | Sebelum | Sesudah langsung | Perubahan |
|---|---:|---:|---:|
| RAM digunakan, rata-rata MiB | 14.703 | 14.918 | +215 |
| RAM tersedia, rata-rata MiB | 779 | 564 | −215 |
| RAM digunakan | 95,0% | 96,4% | +1,4 poin |
| CPU, rata-rata | 38,3% | 26,3% | −12 poin |
| Proses aktif, rentang | 422–429 | 415–420 | Beban lain juga berubah |
| Python termasuk pythonw | 19 | 13 | −6 |
| Browser/Edge WebView | 88–89 | 83–88 | Beban bervariasi |
| Sandbox listening | 7 | 4 | −3 |
| C kosong, GiB | 31,31 | 31,31 | 0,00 |
| D kosong, GiB | 47,04 | 47,04 | 0,00 |

Sampel RAM tersedia sebelum 785/741/876/715 MiB. Sesudah 617/586/552/500 MiB. Cek susulan 20.41.27–31 WIB 1.008/1.130/1.110/1.093 MiB. Penghematan RAM sistem dan peningkatan performa berkelanjutan belum terbukti.

Sebelum: commit 31.376–31.639 MiB dari 40.234 MiB, cache counter 144–167 MiB, standby 713–860 MiB, working set proses Memory Compression 222–360 MiB, engine GPU teratas 26% pada snapshot, disk aktif 100% selama pengukuran, uptime 187,31 jam. Working set proses kompresi tidak menyatakan jumlah RAM yang dihemat. Pagefile otomatis, alokasi 24.752 MiB, pemakaian 4.125 MiB dan puncak 6.008 MiB pada snapshot. Balanced aktif. Storage Sense bernilai aktif pada profil pengguna, tugas ScheduledDefrag Ready. Tidak menjalankan optimalisasi SSD manual.

## Pengukuran ulang 2 Desember 2026, 20.54 WIB

Empat sampel RAM tersedia 3.713/3.734/3.747/3.721 MiB, rata-rata 3.729 MiB (3,64 GiB), dibanding cek susulan sebelumnya 1.085 MiB (1,06 GiB). RAM terpakai 75,9%, CPU rata-rata 8%, disk aktif rata-rata 5,5%, dan commit sekitar 22.546 dari 40.190 MiB. Proses aktif 332, Python 12, browser/WebView 24. C kosong 31,99 GiB dan D 47,04 GiB.

Port 8766, 8767, 8768, 8772 tetap aktif; 8769–8771 tidak mendengarkan. Port 8772 merespons HTTP 200. Keempat PID lokal KPRO/FFG dan waktu mulai tetap sama. Pemeriksaan ini memverifikasi keberadaan proses, sedangkan fungsi worker di Aren belum diuji. Kenaikan RAM terukur bersamaan dengan berkurangnya proses browser dan perubahan beban sistem. Tidak ada perubahan sistem saat pengukuran ulang.

## Pengukuran ulang 2 Desember 2026, 21.09 WIB

Empat sampel 21.09.47–21.09.56 WIB setelah worker lokal dihentikan. RAM tersedia 2.591/2.580/2.549/2.525 MiB, rata-rata 2.561 MiB (2,50 GiB), turun 1,14 GiB dari 20.54 WIB. RAM terpakai sekitar 83,5%. CPU rata-rata 9,5%, disk aktif rata-rata 2,75%, commit rata-rata 22.105 MiB. Proses aktif 326, Python 8, browser/WebView 24. C kosong 52,59 GiB (+20,60 GiB), D kosong 47,04 GiB (tetap).

KPRO dan FFG Task Scheduler berstatus Ready dengan 0 proses worker lokal. AI-LAB-03C port 8772 HTTP 200. Port 8766–8768 masih aktif. Port 8769–8771 tetap tutup. Fungsi integrasi di Aren belum diuji.

Keenam kandidat video tidak ditemukan di enam path C maupun D pada rencana migrasi. Pencarian nama yang sama pada berkas MP4 yang terindeks oleh pemindaian D tidak menemukan kecocokan. Ruang kosong C bertambah, tetapi lokasi salinan dan integritas file belum terverifikasi. Pengukuran ulang tidak memindahkan atau menghapus file maupun mengubah sistem.

## Pengukuran ulang 2 Desember 2026, 22.21 WIB

Empat sampel 22.21.17–22.21.25 WIB. RAM tersedia 3.312/3.325/3.376/3.376 MiB, rata-rata 3,27 GiB dari 15,12 GiB terlihat oleh Windows. Pemakaian sekitar 78,4%. CPU rata-rata 9,5% dan disk aktif 3,0%. Proses aktif 277–278, Python 4, browser/WebView 14. C kosong 53,68 GiB (+1,09 GiB sejak 21.09 WIB), D tetap 47,04 GiB.

KPRO dan FFG lokal kembali berjalan. Task Scheduler mencatat keduanya mulai pukul 22.12.19 WIB. Masing-masing memiliki pemicu logon dan dua PID aktif. Pemeriksaan ini tidak menetapkan peristiwa pemicu aktual ataupun keberhasilan sinkronisasi. Tidak ada listener lokal pada port 8766–8772 dan port 8772 tidak merespons HTTP. Enam kandidat file tetap tidak ditemukan pada path asal dan tujuan yang direncanakan. Lokasi salinan belum terverifikasi. Audit ini hanya mengukur dan memeriksa kondisi.
