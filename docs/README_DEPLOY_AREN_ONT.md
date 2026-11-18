# ONT deployment — DRAFT / BELUM DISETUJUI

Tidak ada deployment dalam tahap ini. Semua flag `.env.example` OFF.

Urutan setelah persetujuan:
1. Bandingkan branch dengan runtime aktual; jangan men-deploy checkout lama menimpa fitur live.
2. Tutup risiko sharing: workbook Restricted, allowlist teruji, Drive Inbox restricted.
3. Audit file asli TSEL dan Tactical, unit contract headers/status AH vs worklog AI.
4. Sediakan DB disposable lokal/staging; jalankan migrasi dua kali, transaksi rollback,
   concurrency, unknown IDs, FK failures, backup/restore. Periksa collision nomor 032.
5. Backup schema/tabel terkait, sumber Sheets dan manual L:O, simpan commit+hash+rollback plan.
6. Uji shadow minimal 3 versi file; tidak menimpa data sah pada file gagal/kosong.
7. Deploy parsial hanya dengan izin. Pertahankan ONT_ENABLED=false dan
   ONT_TACTICAL_ENABLED=false sampai penerimaan staging selesai.
8. Login akun ONT adalah persetujuan TERPISAH. OTP/captcha manual sah; jangan ambil sesi lama.
9. Jadwal Telegram/tujuan/role belum ditentukan; ONT_REPORTS_ENABLED tetap false.

Rollback aplikasi: OFF semua ONT flags, hentikan hanya worker ONT jika nanti terpasang.
Jangan stop bot lama atau hapus tabel/sheet. Commit TSEL dapat soft rollback berdasarkan
job id, audit+event tetap tersimpan. Rollback Tactical membutuhkan replay snapshot sah yang
divalidasi; belum disediakan command otomatis untuk production. Restore DB dari backup
hanya oleh operator berwenang, tidak memakai DROP/CASCADE sebagai rollback.
