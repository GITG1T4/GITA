# MASTER PROMPT CODEX — INTEGRASI ONT MISSION CONTROL x BOT SA PALANGKARAYA x TACTICALPRO x TELKOMSEL x n8n x AREN

## Peran dan mandat

Bertindak sebagai Senior Solution Architect, Python/Flask Engineer, Telegram Bot Architect, PostgreSQL Engineer, n8n Automation Engineer, Google Sheets/Apps Script Engineer, Security Engineer, QA Lead, dan UI/UX Designer. **Kerjakan perubahan nyata pada project existing** secara inkremental dengan branch/PR, audit kode dan data sebelum menulis, migrasi terukur, pengujian regression, serta rencana rollback. Jangan sekadar membuat rencana atau menjawab dengan teori. Jangan menghentikan atau memodifikasi perilaku bot lama yang tidak berkaitan. Jangan menyalin rahasia, password, OTP, token, cookies, atau data pelanggan ke log/repository/chat.

## Konteks teknis TERKONFIRMASI

- GitHub repository private terhubung: `GITG1T4/GITA`, default `main`. Audit dulu branch produksi/runtime yang benar. Jangan commit langsung ke main.
- Source saat audit: `bot.py` (Python `python-telegram-bot`), `web_app.py` (Flask), `postgres_store.py` (PostgreSQL), `tactical_client.py` (Playwright + captcha/OTP manual), `kpro_worker.py`, `kpro_worker_api.py`, `requirements-cpanel.txt`, `.env.example`, `migrations/supabase/001...029_*.sql`, `tests/`, `scripts/` deployment. Cek seluruh pemanggil/modul dan registrasi handler di bagian akhir `bot.py` sebelum perubahan.
- Hosting/deployment **Aren**; aplikasi web `https://sa-palangkaraya.telkomakses-borneo.id/`, n8n `https://n8n.telkomakses-borneo.id/`. PostgreSQL operasional existing memakai schema `bot_sa` dan source of truth utama di Aren. **Jangan membuat koneksi/database baru** tanpa alasan teruji; tambahkan tabel terisolasi dengan migrasi idempotent. Jangan mengakses secret dari riwayat percakapan; gunakan environment/secret store sah yang sudah disiapkan administrator.
- Ada workflow n8n KPRO lama/draft, dan TacticalPro lama yang dipakai Bot SA. **Jangan jalankan, reset session, login berulang, mengubah workflow, atau memakai user Tactical lama.** Buat worker ONT terpisah.
- Workbook utama: `https://docs.google.com/spreadsheets/d/1Pl_vPfurdev38I6gOey251DQrbkuGHoJSrNSIKIjBw8/edit`, tab yang sudah ada dan wajib dipertahankan, termasuk:
  - `DASHBOARD VISUAL V2` gid `1114568305`
  - `DAPROS CALLING TELKOMSEL` gid `393527810`
  - `ALOKASI TL` gid `1317093745`
  - `TSEL SYNC CONTROL` gid `321725762`
  - `TSEL IMPORT SNAPSHOT` gid `393833916`
  - `TSEL CALLING HISTORY` gid `1532032734`
  - `DATA BRANCH` gid `1680831339`
  - `MONITORING SA`, `MONITORING STO`, `DORONG CLOSED`, `FOLLOW UP`, `KONTROL DATA`, `DATA GRAFIK V2`, `LEDGER WO`, `LAPORAN OTOMATIS`, dan sheet lain.
- **TIGA DASHBOARD BARU SUDAH DIBUAT**, jangan membuat ulang nama/gid atau menghapus:
  1. `01 COMMAND CENTER 360` gid `1468886799` (global SA filter D5, STO filter L5)
  2. `02 ACTION CENTER` gid `1500417163` (monitor hasil calling dan antrean TL)
  3. `03 QUALITY INTELLIGENCE` gid `633040944` (KPI kualitas/data health/STO)
  Ketiganya sudah berformula dan bergaya dashboard navy/teal. Pertahankan dan tingkatkan secara non-destruktif; audit link, filter, rumus, range, chart, date semantics, mobile, serta pengalaman drilldown. Mockup referensi telah disimpan di Library folder `/ONT Mission Control - Desain 18 Nov 2026` (3 PNG).
- Sumber SA Palangkaraya: `1NIRKGD_cOhWCPZd5zeZNQlXF8NIWJhCqMtWQGxMVTXA`; SA Muara Teweh: `107h81h3H3t7yhG3o4lfbY30LCti2U5PcipPgOBdC6wo`. `DATA TACTICAL!AH` = status, `AI` = worklog (JANGAN tertukar). `DATA BRANCH!D` menyajikan status normalisasi. STO SA Palangkaraya: PLK, PYM, KKN, KRI, KSO. STO KKP dan PPS sudah pindah ke SA Muara Teweh; beberapa STO MTW: PRC, MTW, TML, BNT, PPS, KKP, AMP.
- Saat baseline 18 Nov 2026: Branch 956 WO unik; open 743, assign 87, kendala 47, complete 77, close 2; aktif 830; ditangani 126; berhasil 79. PLK SA sumber timestamp 18 Nov 2026 05:55 WIB; MTW sumber terakhir 23 Oct 2026 18:20 WIB (STALE). Jangan hardcode angka ini; hanya fixture QA. `TSEL IMPORT SNAPSHOT` memiliki 952 referensi cocok dan 75 catatan calling, 19 berminat total, 8 berminat saat WO open/assign, 2 anomaly keputusan vs not contacted, 4 ID tanpa referensi. 19 tiket INSERA dan 19 tiket DSC dari Excel. **Belum ada otomasi import Excel aktif**; jangan mengaku real-time apabila belum berjalan.
- Sumber Telkomsel Excel: `Monitoring ONT Replacement P3.xlsx`; tab `kal` bermakna **Kalimantan**, bukan SA Palangkaraya. Cocokkan No Internet terhadap 956 master Branch, JANGAN anggap semua record kal adalah Branch. Tab `data_caring` berisi calling; `kal` referensi kontak/alamat/lokasi/speed/type. Ukuran file regional historis sekitar **47 MB**: perhatikan batas Bot API Telegram cloud `getFile` **20 MB untuk unduhan**.
- Snapshot staging `TSEL IMPORT SNAPSHOT` kolom A:Z: A No Internet, B SA, C STO, D status WO, E CP rekomendasi, F CP hasil calling, G alamat FA, H alamat rekomendasi, I koordinat, J speed Mbps, K ONT lama, L Hasil Call raw, M Keputusan raw, N alasan, O keterangan, P PIC, Q updated_at dari sumber, R created_at, S Ticket Insera, T Ticket DSC, U flag referensi, V flag anomali, W hasil normalisasi, X next action, Y validasi CP, Z nama sumber.
- `DAPROS CALLING TELKOMSEL!F` = tiket INSERA, `G` = tiket DSC, `H` = nomor kontak referensi (bukan bukti aktif), `I` = hasil calling normalisasi, `J` = alamat, `K` = waktu update TSEL (BUKAN tanggal calling aktual), `L` = peta, `N` = PIC TSEL, `O` = catatan. Helper kolom P:X tetap dibutuhkan dan sekarang tersembunyi. `ALOKASI TL!L:O` berisi input manual jadwal/teknisi/konfirmasi/catatan. Jangan timpa input ini ketika sync.
- Struktur DAPROS sekarang memakai **956 ID statis terkait No Internet**. ID baru/hilang jangan langsung menggeser baris atau mengganti nomor lama; desain sync append-or-upsert key-based dan pengamanan baris manual.
- Folder Google Drive sumber: INBOX `1PXoZVhbhGPl16OqHUKMuNT_RwRkkO6D5`, ARSIP `1mIP4fnzXNaLUoJGlxofb5C1BrPpTsu7U`, REJECTED `1y7AgC87BeiKu6SSF15nGjj3ICAyVLe1L`; root `1wz4RSTPXeCSCDZnqX0jKjIGS9Zj5_YHs`.
- **GATE KEAMANAN KRITIS:** pada audit terakhir Google Sheets Branch memiliki izin `anyone:writer`. Sebelum memproses/menambah PII, audit akses dan minta admin membuatnya Restricted, akses grup/role yang berhak. Folder INBOX terpisah restricted. Jangan menambah public link/signed URL long-lived. Pastikan service account/akun otomasi hanya dapat melihat resource yang diizinkan. Lakukan scan secret repo dan usulkan rotasi bila ada indikasi kebocoran.

## Target bisnis end-to-end

`TACTICALPRO (akun ONT baru) + FILE CALLING TSEL -> VALIDASI/REKONSILIASI -> PostgreSQL Aren -> Google Sheets 3 dashboard + web -> rekomendasi next action -> Team Leader konfirmasi & alokasi -> teknisi replacement -> QC perangkat -> CLOSE/COMPLETE -> laporan Telegram Bot SA`

Keberhasilan berarti pimpinan memahami status dalam <30 detik, Team Leader menemukan order prioritas dalam <60 detik, dan tiap angka bisa ditelusuri sampai sumber tanpa mencampur data historis dengan status terkini.

### W1. TacticalPro downloader terisolasi (P0/P1)

- Audit mekanisme `TacticalLoginSession`, `TacticalSummaryClient`, sesi Telegram bot lama dan apakah halaman ekspor DPMIGNTE dapat diakses dengan akun khusus ONT. **Jangan mengarang path unduh**; temukan path/menu/selector sesungguhnya lewat sesi sah. Tidak boleh mem-bypass CAPTCHA/OTP; alirkan prompt ke pemilik akun berwenang secara privat bila diperlukan, kemudian simpan session state terpisah secara aman.
- Buat `ont_tactical_worker.py` atau service sepadan dengan `.env` prefix `ONT_TACTICAL_*`: username/password terpisah, storage state `sessions/ont_tactical_storage_state.json` terpisah, browser user-data-dir terpisah, lock file terpisah, logs terpisah, timeout/cooldown/heartbeat terpisah. Jangan pernah berbagi cookie atau file session dari modul Tactical lama. Implementasi worker harus restart-safe, single-flight, max 1 login attempt per window dengan cooldown yang bisa dikonfigurasi, health status, audit. Prioritas gunakan sesi yang masih aktif; jika tidak valid tampilkan `NEEDS_INTERACTIVE_AUTH`, jangan loop login.
- Antara n8n dan worker gunakan HTTPS internal/API dengan auth HMAC/JWT scoped, tidak memanggil browser langsung di node n8n. Jika Aren shared-hosting tidak mendukung persistent Chromium/VPN, jalankan worker di host lokal/VPN yang sudah tersedia; Aren tetap API/DB. Pekerjaan lain Bot SA tidak boleh terblokir.
- Validasi `.xlsx` sebagai file sebenarnya (MIME, magic bytes, zip safety), tanggal/wilayah, sheet/header/kolom wajib, 956/noInternet model, metadata source time, No Internet string, duplicate status, dan isi. Download/parse dilakukan read-only untuk dry-run; reject jika anomali berat dan jangan timpa snapshot sah.

### W2. Import Excel Telkomsel melalui Bot SA / Drive (P0/P1)

- User TSEL tidak perlu login ke GSheet. Admin/TL dapat mengunggah Excel ke Bot SA atau folder restricted. **Kendala penting**: workbook regional ~47 MB > `getFile` 20 MB Telegram cloud bot; jangan membuat handler seolah bisa download tanpa batas. Rancang dua jalur:
  1. Excel <=20 MB: private chat `/ontupload` / `/ontimport` lalu file dokumen, cek Telegram user ID whitelist, MIME, size, signature, owner/role; download streaming temp terisolasi, scan, upload private storage, enqueue import; hapus temp sesuai retensi.
  2. Excel >20 MB: bot memberikan tombol menuju **private authenticated upload portal** pada Flask web di Aren atau meminta ID file dari folder Drive restricted yang hanya pemilik berwenang bisa upload. Link harus bukan public `anyone`, API sideload memakai limited token. Alternatif lokal Bot API Server hanya bila infrastruktur mendukung dan diuji; jangan jadikan default.
- Jangan membuat Telegram Trigger kedua untuk token Bot SA yang sama karena dapat bentrok dengan polling/webhook existing. Implementasi handler pada aplikasi bot mevcut, teruskan job ke service/API internal; n8n menerima event HTTP yang sudah terautentikasi.
- Bangun parser `ont_tsel_import.py` memproses `data_caring` dan `kal` secara streaming (`openpyxl.read_only=True`), normalisasi nomor internet ke str, hash sha256 file, mapping varian header, key-based upsert, event log immutable, idempotency by `(file_hash,event_key)`, reject row konflik. `Contacted + Setuju => Berminat`, `Contacted + Tidak Setuju => Tidak Berminat`, `Contacted + blank => Menunggu Keputusan`, `Not Contacted => Belum Berhasil Dihubungi`; `Not Contacted + keputusan` harus di-flag anomali dan **tidak diperlakukan sebagai penolakan valid**.
- Timestamp `updated_at` bukan otomatis waktu calling sebenarnya. Jangan menimpa event baru dengan snapshot lebih lama. Jangan otomatis memindahkan kasus `Berminat` menjadi Ready Dispatch tanpa konfirmasi pelanggan/jadwal/tim. Arsipkan file ke folder ARSIP hanya setelah import commit dan verifikasi berhasil; REJECTED simpan alasan dan retry policy.

### W3. PostgreSQL Aren sebagai operational source of truth

- Tambah migrasi baru setelah `029_...` dalam `migrations/supabase/` sesuai konvensi repo dan environment `bot_sa` (judul folder legacy `supabase` bukan berarti memindahkan DB). Tabel usulan: `ont_import_jobs`, `ont_wo_snapshots`, `ont_wo_current`, `ont_tsel_call_events` (append-only), `ont_dispatch` (upsert by No Internet, manual fields protected), `ont_qc_reviews`, `ont_notification_outbox`, `ont_audit_events`. Tinjau schema existing, naming, indexes dan deployment script untuk menghindari duplikasi.
- Unique `(source, file_sha256)`, per-wo key `no_internet` normalized, optimistic update `updated_at` / version, transitions allowed, outbox send status/retries, per-SA source freshness, JSONB raw payload seperlunya dengan retensi/PII policy; encryption/role-limited views.
- `ont_wo_current.status` hanya boleh diperbarui dari Tactical authoritative, bukan Telkomsel. Terminal/handled KPI: `open+assign = aktif`, `kendala+close+complete = ditangani`, `close+complete = berhasil`. QC ONT: speed <200 => dual band, >=200 => premium, tetapi verifikasi SN/type fisik wajib; jangan auto-close.
- Tambahkan query layer transaksi dan summary konsisten; **DB untuk state**, Google Sheets sebagai read model + fallback diagnostik. Transaksi harus atomic (stage, validate, commit) dan dapat di-rollback ke snapshot sebelumnya. Jangan rename/drop tabel produksi lama.

### W4. Workflow n8n terisolasi

Buat 4 workflow BARU berprefix `ONT -` pada n8n yang tersedia, jangan mengedit/menjalankan flow KPRO, BIMA, OTP, Tactical lama:

1. `ONT - 01 Tactical Scheduled Fetch`: Schedule Trigger (konfigurabel, jam operasional aman) -> HTTP POST signed ke queue Aren -> dedupe advisory lock -> worker VPN Playwright baru -> validate spreadsheet & source timestamp -> `ont_import_jobs` -> update status source -> event `ont.data.updated`. Bila sesi habis, alert admin `NEEDS_INTERACTIVE_AUTH`, berhenti sampai auth manual. Jangan login otomatis tanpa kontrol.
2. `ONT - 02 TSEL Drive Inbox`: Google Drive Trigger untuk folder INBOX (poll) **atau** scheduled delta list (bila trigger memiliki keterbatasan) -> validate file ID + role + hash -> download authorized -> enqueue parser -> status result -> move to ARSIP/REJECTED -> idempotent Telegram receipt. Gunakan OAuth limited/akun otomasi terisolasi (jangan beri akses ke seluruh Drive pribadi).
3. `ONT - 03 Telegram Progress Reporter`: Schedule Trigger untuk report configurable (contoh 08:00 dan 17:00 WIB hanya usulan, bukan SOP) + Manual event -> ambil KPI dari DB summary snapshot ber-tag source freshness -> format laporan grup tanpa PII -> cek idempotency key `(date,scope,report_type,data_revision)` -> send via **existing Bot SA** service/secure endpoint, bukan credential Telegram tak terkelola; send receipt/outbox/retry with backoff.
4. `ONT - 04 Exceptions & Escalation`: Trigger error/import drift/stale MTW/ont QA/calling contradictions -> severity routing -> admin/TL role-based -> no repeated ping; audit resolution.

Deliver workflow export JSON yang dapat di-import, credential references sebagai placeholder tanpa token, konfigurasi env, sample payload, diagram node, dry-run scenario, errors/retries and backoff. Pastikan n8n tidak menahan workbook 47 MB dalam execution history; pindahkan binary ke private storage segera, simpan hanya file_id+hash+status dan redaksi payload.

### W5. Telegram Bot SA Palangka: tidak boleh bentrok

Sebelum coding, audit `bot.py` registration `ConversationHandler`, `MessageHandler(filters.Document.ALL)`, `CommandHandler` dan use existing dispatcher/owner authorization. Command yang diusulkan:
- `/ont` atau `/ontmenu`: inline menu status/rekap/upload/ready/QC (owner, HSA, TL)
- `/ontreport [branch|plk|mtw|STO]`: 1 pesan ringkas dengan total, ditangani, berhasil, kendala, backlog, calling, berminat, scheduled, ready, source freshness, ATBT. Dedupe automated notifications.
- `/ontupload`: owner/admin only, private chat, menerima Excel <=20MB, untuk >20MB arahkan ke private upload portal atau Drive inbox; tampilkan hash/status job dan tombol hasil.
- `/ontstatus`: health worker n8n/Tactical/Bot/DB/GSheet terakhir tanpa data sensitif.
- `/ontready`, `/ontkendala`, `/ontqc`, `/ontdetail <no_internet>`: role-based, PII hanya dalam private chat; grup hanya agregat dan masked ID jika memang perlu.
- Jangan menghilangkan command lama atau menangkap dokumen umum yang ditujukan untuk `/briefing`, `/isi`, `/sbb`, `/surattugas`. Conversation handler khusus `/ontupload` harus pendek, scoped, dan cancelable.
- Pisahkan sender report dari handler bot, antrean/outbox idempotent, data DB query async to_thread (hindari blocking event loop), rate limit, timezone Asia/Jakarta / WIB. Jangan hardcode chat_id di source.

### W6. Google Sheets dan 3 dashboard (sudah ada)

- Audit seluruh formula, filter, hidden helpers, dependensi dan akses. **Pertahankan semua sheet existing; jangan membangun ulang workbook, jangan delete/rename.** Dashboard yang sudah dibuat harus ditingkatkan, bukan digandakan.
- `01 COMMAND CENTER 360`: KPI Branch/SA/STO, trend harian dan kumulatif **hanya jika histori yang valid**; bandingkan target usulan vs realisasi jangan sebut target resmi; kesegaran sumber per-SA, prioritas 3–5 tindakan, progress SA dan STO. Filter global D5 SA dan L5 STO yang diperhatikan 3 dashboard. Jangan visualisasikan trend historis yang sebenarnya hasil rekonstruksi status kini sebagai transaksi final; beri label `SEMENTARA`.
- `02 ACTION CENTER`: funnel DAPROS -> contacted -> berminat -> scheduled -> assigned -> ready -> done; antrean prioritas WO dengan link ke ALOKASI TL; master input alokasi tetap di `ALOKASI TL!L:O`, bukan di formula dashboard. Implementasikan panel detail/modal berupa Flask authenticated `/ont/detail/<id>` atau Apps Script sidebar bila layak, dengan otorisasi field. Button/links fungsional, bukan mockup visual.
- `03 QUALITY INTELLIGENCE`: per-STO heatmap kualitas, kategori kendala dari source dengan precedence tunggal agar Pareto mutually exclusive, monitoring ONT compliance, audit SN/evidence, data quality exceptions, source freshness, ATBT beralasan. Jangan klaim QC selesai jika tidak ada evidence. Perbaiki kontradiksi data customer jika ditemukan.
- Jika dibuat chart Google Sheets native, wajib tahu bahwa slicer tidak otomatis memfilter KPI rumus; uji sinkronisasi global filter ke cards, chart dan detail. Kinerja baik di laptop dan ponsel; gunakan chart efisien, hide technical helper, tidak memperbanyak sheet input.
- Jika mengembangkan UI web, gunakan route `ont-control-center` dalam Flask existing, dashboard cards/charts, detail drawer/modal, mobile-responsive, dark navy/teal visual seperti desain. Namun jangan mengubah landing/website lain atau login existing. Host Aren web, gunakan akses per role dan parameterized DB queries, audit trails. Semua chart dan angka harus berasal dari satu KPI query layer.

### W7. Security, privilege, QA, rollback — wajib

- P0: audit dan usulkan perbaikan izin Google Sheets Branch yang terdeteksi `Anyone with the link: Editor` sebelum upload PII/otomasi. Jangan diam-diam mengubah sharing sebelum pemeriksaan dampak bagi TL; rencanakan cutover `Restricted`, allowlist akun, audit access. Akun Google n8n khusus: jangan pakai credential Google Drive pribadi dengan broad `drive` scope.
- Jangan simpan bot token/DB password/API keys di GitHub, n8n expressions/plaintext, screenshot dan Telegram group. Scan git history/CI for leaked secrets, rekomendasikan rotasi apabila exposure terbukti. `.env.example` hanya key kosong/contoh tanpa credential.
- Per-file SHA256, filesize, column schema version, created/updated timestamp, changed_rows, ignored_older_rows, conflicts, QA score, audit identity. Reproducible replay, no duplicate notifications, no duplicate WO, no source inversion SA.
- Unit tests, integration tests DB transactional and Google Sheets render checks; simulate empty, 47MB, corrupted, duplicate, older file, mixed-SA, unknown ID, failed mapping, partially uploaded, Telegram file >20MB, Tactical login timeout, CAPTCHA/OTP required, expired session, MTW stale, concurrent imports, rollback and retries. **Jalankan regression existing** (`pytest tests` subset at minimum; mention skipped reasons).
- Validation baseline fixture (JANGAN HARD-CODE sebagai live): 956 WO unik, active 830, handled 126, success 79, kendala 47; 75 TSEL calls total, 37 calls on active, 8 interested active, 0 scheduled/ready baseline, 2 ambiguous contacts, 4 source reference missing, 19 Insera/19 DSC tickets. Saat sumber berubah, audit arithmetic invariants, bukan mengharuskan angka sama.
- Deploy bertahap: (a) read-only/dry-run, (b) staging + synthetic and copy (c) shadow compare 3+ file versions, (d) approved production partial, (e) switch monitoring with feature flags. Sebelum production backup DB + Sheets export, record git commit, migrations, on/off feature toggles and rollback migration procedure; jangan aktifkan schedule, spam grup, atau login real sebelum semua prasyarat sah.

### Deliverables wajib

1. Audit teknis existing (file, function, dependencies, bot routes, n8n, environment, deployment constraints) beserta risiko & dampak. Bedakan VERIFIED dan ASSUMED.
2. Diagram arsitektur dan sequence end-to-end termasuk status, exceptions, roles, source precedence, API contracts.
3. New modular Python code, PG migrations, parsers, CLI dry-run, bot handlers, secure Flask API/routes, Google Sheets sync connector & guards, tests.
4. 4 n8n importable workflow JSON tanpa credential, *atau* sebutkan blocker jelas (akses runtime n8n belum tersedia) dan siapkan manifest/config untuk Work.
5. Implementasi visual pada **3 sheet yang sudah ada** + web companion bila layak; screenshot UI before/after, test dynamic filters, mobile, QA formula.
6. Template laporan Telegram daily/manual dan notifikasi exception dengan source age, status sementara/final, tanpa PII.
7. `README_DEPLOY_AREN.md`, `RUNBOOK_ONT.md` untuk operasi/rerun/backfill/recover, `.env.example`, TEST_REPORT.md, rollback plan, deployment checklist.
8. Satu Pull Request **DRAFT terlebih dahulu**, tidak merge/deploy otomatis. Sertakan semua changed files, test outputs, deploy risk, feature flags OFF by default, dan keputusan yang membutuhkan admin.

**Kriteria penerimaan**: Login Tactical user baru tidak menyentuh sesi akun bot lama; upload TSEL <=20 MB via bot berhasil dan >20 MB diarahkan aman; Excel tidak merusak source/commit dan TL input; validasi konflik & stale bekerja; KPI satu sumber; 3 dashboard kompak & interaktif; laporan Telegram tidak duplikat/spam; keselamatan rahasia teruji; rollback dapat dipraktekkan.

## Langkah eksekusi pertama untuk Codex

1. `git status`, baca branch/environment dan README jika ada; audit file penting. Hindari mencetak secret. Identifikasi gap tanpa menebak endpoint DPMIGNTE/Tactical.
2. Buat branch `feat/ont-mission-control-integration` dari commit terbaru, snapshot/backup sebelum migrasi.
3. Prioritaskan audit security & parser XLSX -> DB staged -> tests -> read model -> Bot -> n8n -> UI (UI Google Sheets sudah dibuat, hindari duplikasi).
4. Kerjakan P0 yang tidak memerlukan login/secret sekarang. Buat PR draft dengan test report dan bukti; beri petunjuk hanya untuk blocker yang benar-benar memerlukan admin.