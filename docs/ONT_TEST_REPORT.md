# Bukti uji lokal — 18 November 2026

> Arsip tahap 1. Bukti terbaru: ONT_PHASE2_HANDOFF.md dan ONT_PHASE3_READINESS.md
> (299 passed, 380 subtests). Pernyataan belum diuji di bawah hanya checkpoint tahap 1.

- 71 test executions: 70 passed, 1 skipped (DB PostgreSQL disposable belum disediakan).
  Subset regresi existing: new_order_notifications, order_dispatch_validation,
  reporting_canonical_refresh. Tidak menjalankan seluruh test suite aplikasi.
- Parser: genuine ZIP/XML, traversal/external link/macro/XML entity rejection,
  valid header, leading-zero IDs, mixed region filtering, KKP→MTW,
  call normalization, duplicate/conflict, future/old timestamps, empty source/master.
- Bot mock: disabled side effects zero, group/unauthorized denied, 47 MB rejected before
  Telegram get_file, valid upload commits receipt, partial upload never commits, temp removed.
- Repository contract mocks: unique-job idempotency, no Tactical/manual writes from TSEL,
  failed transaction rollback contract, soft rollback, outbox dedupe.
- Worker: disabled zero I/O, no adapter/no approval no browser, expiry stops and cooldown,
  no login method call. No live browser/session/account used for Tactical.
- Native patch plan: exact gid/formula and source-grid bounds guards; manual TL fields protected.
- SQL migration: 14 PostgreSQL statements parsed with pglast installed only in ignored
  artifacts/ont_test_deps. No migration executed. Constraint/concurrency/query plan
  effectiveness remain unverified until local/staging PostgreSQL test runs.
- Browser: local synthetic companion, 3 tabs functional, SA filter MTW gives 2 rows,
  mobile viewport 390×844 has no page overflow. Desktop/mobile screenshots artifacts local.
  Initial favicon 404 fixed by data favicon. No authenticated native Sheets render QA performed.
- `git diff --check` and compileall pass. Limited history secret-marker scan: no matching
  marker in bounded scan; not comprehensive secret-history audit.

Not tested: real ~47 MB XLSX parse/performance, all header variants, actual DB readback,
real Telegram send, antivirus scanner, source storage retention/archive, n8n triggers,
native formula recalculation/global-filter interaction after edit, real Tactical download.
None of those is represented as production ready.
