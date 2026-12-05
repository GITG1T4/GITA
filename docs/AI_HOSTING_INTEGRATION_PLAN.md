# Rencana integrasi AI SA: ArenHost + VPS + n8n

Status: rancangan, belum diterapkan ke produksi. Pemeriksaan 10 September 2026.

## Bukti pemeriksaan

- SSH ArenHost berhasil memakai koneksi proyek yang ada; commit server b45c30a.
- Host melaporkan 56 CPU dan RAM sekitar 96 GB. Ini kapasitas host, bukan bukti alokasi akun cPanel. Filesystem /home yang terlihat terpakai 98%; tidak ada penghapusan dilakukan.
- `command -v ollama` dan `command -v docker` tidak menemukan executable pada PATH akun ArenHost. Bukan bukti bahwa seluruh host tidak memilikinya.
- Pencarian baris AI_PROVIDER/OLLAMA_MODEL pada .env ArenHost tidak menghasilkan kecocokan. Environment proses/Python Selector belum diperiksa, jadi provider aktif belum dapat dipastikan.
- Browser Codex berhasil membuka n8n, proyek Personal Muhammad; halaman Credentials menampilkan Add first credential. Ini hanya proyek yang terlihat, bukan seluruh kredensial server.
- Konfigurasi SSH standar lokal tidak ditemukan; konfigurasi proyek yang diperiksa menyediakan ArenHost, belum VPS n8n.

## Pembagian yang diusulkan

| Komponen | Peran |
|---|---|
| ArenHost | Web SA, bot Telegram yang sudah ada, otorisasi pengguna, pengambilan data PostgreSQL, pembuatan laporan |
| VPS AI | Ollama dan model; resource dibatasi setelah RAM/CPU/GPU serta beban VPS diperiksa |
| n8n | Alur otomatis terpilih dan pemantauan; tidak menambah Telegram Trigger dengan token bot SA yang sedang dipakai |
| VPN / koneksi privat | Jalur komunikasi jika kedua sisi dapat bergabung; keberadaan VPN di VPS saja tidak menjamin ArenHost dapat menjangkaunya |

Alur chat awal: web atau bot -> backend SA -> data terfilter sesuai hak pengguna -> endpoint AI terautentikasi -> jawaban kembali ke kanal asal. n8n tidak wajib berada di jalur setiap chat; gunakan hanya bila ada kebutuhan orkestrasi.

Ollama tetap terikat ke loopback/jaringan privat. Jika ArenHost tidak dapat memakai VPN, rancang gateway HTTPS dengan autentikasi, pembatasan sumber dan rate limit; jangan mengekspos port Ollama mentah. Pembukaan jaringan/kredensial baru memerlukan persetujuan dan pengujian tersendiri.

## Tahapan dan gerbang verifikasi

1. Dapatkan alamat/alias SSH VPS, port, user, dan lokasi key yang sudah diizinkan. Jangan menaruh password/private key di dokumen atau chat.
2. Cek OS, CPU, RAM tersedia, disk, GPU, container n8n, dan konektivitas dari ArenHost. Pilih model berdasarkan kapasitas, bukan asumsi.
3. Uji model dengan data sintetis: Bahasa Indonesia, instruksi tidak mengarang, timeout, latensi dan pemakaian memori. Jangan gunakan data pelanggan sebelum jalur akses disetujui.
4. Gunakan fungsi AI SA yang sudah ada; tambahkan autentikasi gateway bila diperlukan. Mulai read-only, konteks kecil, tanpa SQL bebas buatan model.
5. Uji web dan Telegram dengan hak pengguna berbeda: kebocoran lintas pengguna, sumber/tanggal data, model tidak tersedia, jawaban HTML berbahaya, duplikasi pesan dan batas ukuran konteks.
6. Deploy setelah hasil tes dan konfigurasi server jelas; sediakan rollback provider/config. Jangan mengubah mekanisme alert LOS atau worker ukur dalam tahap AI ini.

## Penghambat saat ini

Alamat dan akses SSH VPS n8n belum tersedia pada konfigurasi yang diperiksa. Belum ada model dipasang, workflow diaktifkan, koneksi database baru dibuka, atau layanan produksi di-restart.
