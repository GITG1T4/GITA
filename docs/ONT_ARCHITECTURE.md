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

## Kontrak API tahap berikut (BELUM ADA endpoint)

`POST /api/ont/jobs` scope `ont:import:enqueue`: job metadata+private storage ref+hash,
request-id, timestamp, HMAC atas method/path/timestamp/bodyhash. Nonce persistent unique,
TTL 5 menit, TLS, body kecil tanpa binary/PII. Ditolak sebelum auth bila feature OFF.

`POST /api/ont/reports` scope `ont:report:enqueue`: scope+date+revision. Sender menggunakan
Bot SA existing. Tidak memasukkan token Telegram ke n8n.

Belum ada portal file besar, HTTP auth/replay verifier, endpoint n8n, sender retry atau
Google Sheets write connector. Semua merupakan prasyarat tahap berikut, bukan endpoint siap pakai.
