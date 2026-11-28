# Arsitektur bertahap dan kontrak ONT

```mermaid
flowchart LR
 T[Tactical akun ONT khusus] --> W[Worker browser terisolasi / belum aktif]
 B[Bot SA existing / private upload] --> V[XLSX validate + branch-key filter]
 D[Drive INBOX restricted / belum tersambung] --> V
 W --> V
 V --> J[PostgreSQL ont_import_jobs]
 J --> C[Tactical current + snapshots]
 J --> E[TSEL append events]
 M[Alokasi TL manual L:O] -. connector guarded belum aktif .-> A[ont_dispatch]
 C --> Q[Satu query summary]
 E --> Q
 A --> Q
 Q -. connector belum tersambung .-> S[3 dashboard native / 7 formula diperbaiki tahap 3]
 Q --> U[Web companion lokal]
 Q --> O[Notification outbox]
 O -. sender belum aktif .-> B
```

```mermaid
sequenceDiagram
 actor Admin
 participant Bot as Bot SA existing
 participant Parser
 participant DB as PostgreSQL ONT
 Admin->>Bot: /ontupload (private, allowlist, admin)
 Bot->>Bot: feature/access review gates
 alt File >20 MB
 Bot-->>Admin: Portal privat 64MiB teruji lokal / hosting belum aktif
 else XLSX <=20 MB
 Bot->>Parser: temporary private file, SHA256, validation
 Parser->>DB: master ONT key membership
 Parser-->>Bot: events + anomaly counts (not Tactical status)
 Bot->>DB: one transaction, unique hash, append events, commit audit
 DB-->>Bot: job id/status
 Bot-->>Admin: receipt without PII
 end
```

## Kontrak yang tersedia lokal

- `Repository.commit_tactical(sha256, rows, actor)` menerima hanya record terverifikasi:
  no_internet, sto, status, source_updated_at. Dipanggil adapter Tactical khusus, bukan TSEL.
- `parse(file, master)` mengembalikan immutable source event candidates+stats tanpa write.
- `Repository.commit_tsel(parsed, actor)` hanya menyimpan calling; transaksi menggagalkan
  keseluruhan file pada konflik timestamp atau FK master. Idempotency source+hash.
- `Repository.snapshot()` latest COMMITTED events+authoritative current+manual dispatch.
- `summary()` dipakai web/report, scopes Branch/SA/STO. Tidak membuat histori palsu.
- `outbox.enqueue()` menyiapkan pesan agregat; tidak mengirim, tidak menjadwalkan.

## API staging tahap 4 (implementasi OFF, belum deploy)

`POST /api/ont/jobs`: metadata kind/scope/request_id dan file_id privat untuk Drive.
HMAC atas method/path/timestamp/nonce/bodyhash, window 120 detik, nonce PostgreSQL unique,
TLS, body maksimal4096byte. Hanya ada di standalone staging bila flag queue ON.
Signature menggunakan scoped key terpisah untuk empat kind. Tidak ada webhook Telegram baru.

`report.progress` masuk endpoint antrean yang sama; tidak ada /api/ont/reports terpisah.
Sender disiapkan dengan injection Application.bot existing, tidak ada token dalam n8n.

Portal64MiB async, receipt owner-only, queue worker dan adapter sender sudah diuji lokal.
Tidak ada sender/scheduler yang dipasang. Native Sheets projection hanya gateway contract
teruji dengan fixture: DATA BRANCH A:D key-based, tidak menghapus ID hilang atau menulis L:O.
Gateway Google nyata, role/hosting Aren staging dan source Tactical asli belum terhubung.
Histori web berasal dari ont_progress_history observasi nyata; bukan rekonstruksi masa lalu.

Migrasi ONT032/033/034 dipisahkan ke migrations/ont_staging, di luar discovery migrasi
umum Bot SA. ONT_ENVIRONMENT=staging wajib memakai ONT_STAGING_DATABASE_URL tersendiri;
tidak ada fallback koneksi produksi. Semua feature flag pada konfigurasi tersimpan tetap OFF.
