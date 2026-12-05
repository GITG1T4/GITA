# Rencana optimasi startup

Inventaris metadata menemukan 12 startup entry, 175 task Ready, 6 Running, 29 Disabled, dan 138 layanan Running. Sebelas task yang Ready/Running memakai entri executable umum skrip atau interpreter. Tidak cukup bukti untuk menyimpulkan task duplikat dari nama executable.

| Kelas | Entri | Keputusan |
|---|---|---|
| REQUIRED | Windows Security, komponen Windows, worker operasional KPRO/FFG | Pertahankan |
| RECOMMENDED | GlobalProtect, Cloudflare WARP, OneDrive | Pertahankan sampai kebutuhan koneksi dan sinkronisasi dikonfirmasi |
| OPTIONAL | Adobe Acrobat Synchronizer, Canva auto-launch, Microsoft Lists, Send to OneNote, browser auto-launch | Kandidat peninjauan satu per satu melalui Settings → Apps → Startup atau pengaturan aplikasi |
| UNKNOWN | WindowsMasterUI, Virtual Pet, task interpreter tanpa identitas proyek terverifikasi | Konfirmasi pemilik dan penggunaan sebelum perubahan |

Tidak ada startup yang diubah. Jika perubahan disetujui, dokumentasikan posisi awal, nonaktifkan satu per satu, uji fungsi terkait, dan pulihkan sakelar awal jika ada regresi. Data dampak startup per aplikasi belum tersedia dari pemeriksaan ini.
