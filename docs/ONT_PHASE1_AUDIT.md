# ONT Mission Control — audit tahap aman, 18 November 2026

## Status dan batas kerja

Kode berada pada branch `feat/ont-mission-control-architecture-20261118`, worktree terpisah
`D:/PROJECT BOT/SA-ONT-Mission-Control`, baseline `ed98e8a`.
Checkout runtime SA 1 berada di branch berbeda dan banyak perubahan lokal. Tidak disalin,
di-checkout ulang, direstart, di-deploy, atau dihubungi lewat SSH dalam pekerjaan ini.
Tidak ada login Tactical, pengiriman Telegram, migrasi Aren, perubahan Sheets maupun n8n.

## VERIFIED

- `bot.py:main` menggunakan Application existing, `concurrent_updates(False)`, sejumlah
  ConversationHandler yang menerima dokumen. Integrasi ONT di grup -10 memakai
  ApplicationHandlerStop agar upload ONT tidak diproses lagi oleh conversation lama.
  Flag OFF tidak meregistrasikan handler, job, direktori, atau membaca DB.
- `tactical_client.py:TacticalLoginSession` menerima storage_state_path. Bot lama menggunakan
  `sessions/tactical_storage_state.json`. Worker ONT tidak mengimpor client lama: direktori,
  session, browser, lock dan state semuanya di `instance/ont_mission`. Adapter unduh nyata
  belum ada karena endpoint/menu/selector DPMIGNTE belum diaudit melalui akun ONT sah.
- Workbook Branch dibaca lewat connector pada 18 Nov 2026. Metadata: 22 sheet; ketiga
  dashboard bernama dan gid persis handoff, semuanya `hidden=true`.
- Permissions saat audit: `anyone:writer` masih ada. Tidak diubah. Gerbang akses PII harus
  dituntaskan admin sebelum enable upload/sync. Hidden sheet bukan pengamanan akses.
- Audit formula terbatas pada A1:AN45 ketiga dashboard. Global D5 SA/L5 STO memang dirujuk
  ketiganya. Action memakai sumber hingga baris 965, Quality hingga 961. Penambahan ID akan
  terlewat jika range tidak diperluas. Tersedia tujuh perubahan formula dengan expected-value
  guard, hanya sampai ukuran grid yang sudah ada: 1100/1000. Belum diterapkan.
- Command telah memberi label tren `SEMENTARA`; label ini dipertahankan. Quality masih
  menampilkan tanggal baseline/freshness manual, bukan bukti otomasi berjalan.
- `ALOKASI TL!L:O` tidak disentuh; no Internet key dipertahankan string; KKP/PPS masuk MTW.
- File regional bukan daftar Branch. Parser hanya menerima event yang ID-nya ada di master
  Tactical ONT. Tidak membaca seluruh data pelanggan ke log atau chat.

## Yang baru dibuat

| Komponen | Implementasi lokal | Batas bukti |
|---|---|---|
| TSEL | Preflight ZIP/XML, streaming read_only, header aliases, SHA256, normalisasi calling, duplicate/conflict check | Belum diuji pada file regional 47 MB asli; varian header harus disahkan |
| Bot | /ontupload, /ontimport, /ontcancel, /ontreport; private+allowlist+existing admin+access gate | Uji handler memakai Telegram mock, bukan pengiriman asli |
| DB | Migrasi tabel terisolasi; commit atomic TSEL/Tactical; event immutable secara aplikasi; rollback TSEL soft; outbox dedupe | SQL 14 statement diparse pglast; PostgreSQL transaksi riil belum diuji |
| Tactical | Worker single-flight OS lock, expiry cooldown, session path guard, explicit approval | Adapter browser/OTP/captcha dan parser export Tactical belum dibuat; tidak ada login |
| Pelaporan | Query summary satu snapshot, report agregat tanpa PII, dedupe key+outbox | Sender/retry scheduler belum diaktifkan/diintegrasikan; tidak ada jadwal disetujui |
| Dashboard | Companion lokal 3 panel dari query summary yang sama, filter SA/STO, masked IDs; 7 patch formula native disiapkan | Native Sheets tidak diedit; preview sintetis bukan data live |

## Aturan data dan rumus

- `aktif = open + assign`; `ditangani = kendala + complete + close`;
  `berhasil = complete + close`; `total = aktif + ditangani`.
- Calling Not Contacted dengan keputusan diberi anomaly, bukan penolakan valid.
- Hanya Tactical memperbarui `ont_wo_current.status`; TSEL hanya menambah calling events.
- Event lama tetap tersimpan untuk audit, tetapi read model mengambil source_updated_at
  terbesar dari job COMMITTED. Waktu pembaruan sumber tidak dinamai waktu calling.
- Ready membutuhkan Berminat aktif, jadwal, konfirmasi, teknisi. Tidak auto-ready/auto-close.
- Timestamp bisnis per-record tidak dianggap waktu sinkronisasi. Freshness sync ditulis
  BELUM TERVERIFIKASI sampai heartbeat/run source nyata tersedia.
- Dataset snapshot hilang tidak otomatis menghapus WO. Manual TL tetap terpisah.

## Risiko dan langkah berikut

1. Restricted workbook/folder dan allowlist Google/admin perlu persetujuan cutover.
2. Perlu file TSEL representatif yang diizinkan (atau salinan anonim) dan master ONT resmi.
3. Perlu PostgreSQL lokal/staging disposable untuk transaksi, constraint, concurrency dan
   repeat migration. Migration 032 harus dibandingkan dengan daftar migrasi runtime terbaru;
   folder branch hanya sampai 029. Jangan menimpa migrasi yang bernomor sama di runtime lain.
4. Akun ONT Tactical, host worker/VPN, selector export dan auth sah perlu disiapkan. Jangan
   memakai kredensial/sesi lama. Login menunggu persetujuan terpisah.
5. Belum diaudit n8n runtime/credential, Apps Script, query plan DB Aren atau 3 versi file shadow.
   Tidak ada klaim seluruh sistem production telah diaudit.
6. At-most-once Telegram tidak dapat dijamin di sekitar timeout jaringan. Outbox menyediakan
   UNCERTAIN; sender berikutnya harus menahan retry ambigu dan mengaudit receipt, bukan resend buta.
7. Scan terbatas 100 commit untuk marker private key/OpenAI token tidak menemukan marker;
   ini bukan audit semua jenis credential/history. Tidak ada rahasia dimasukkan ke patch.

## Preview

`python -m scripts.ont_preview` menjalankan demo sintetis di loopback port 8891.
Desktop tiga panel dan mobile 390px diuji Playwright; filter MTW menghasilkan 2 record
sintetis; tidak ada overflow halaman. Screenshot hanya di artifacts lokal, tidak dipush.
Companion ini belum diregistrasikan ke Flask production dan bukan pengganti tiga sheet asli.
