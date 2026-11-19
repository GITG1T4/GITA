# ONT Master Source Validation — 19 November 2026

## Result

Read-only audit of the private PLK and MTW Excel exports. The validator emits aggregate
results only; it did not write to Google Sheets, PostgreSQL, the ONT dashboard, Telegram,
TacticalPro, or n8n.

| Source | Rows / unique IDs | Duplicate / invalid STO / missing required status | Latest successful source import | Age at audit | Import ready |
| --- | ---: | ---: | --- | ---: | --- |
| Palangkaraya | 619 / 619 | 0 / 0 / 0 | 19 Nov 2026 17:23 WIB | 1.1 hours | Yes, source-local checks only |
| Muara Teweh | 337 / 337 | 0 / 0 / 0 | 23 Oct 2026 18:23 WIB | 648.1 hours (~27 days) | No, stale |

Combined exports contain 956 unique IDs, with no duplicate ID across the two source files.
All IDs map to an expected STO group and both files have parseable `updated_at` values.
PLK status totals: open 420, assign 88, kendala 41, complete 68, close 2. MTW: open 317,
assign 1, kendala 9, complete 10, close 0. Empty `status_ticket` is optional in the source
and is not treated as a missing required status.

## Decision at the 18:30 WIB audit

**Do not import this combined snapshot as current operational master data.** MTW's own
IMPORT LOG is approximately 27 days old. Its `updated_at` maximum is 23 October 2026,
consistent with the stale log. Importing it would present old MTW assignments/statuses as
current. PLK can pass the local checks, but importing only PLK would leave branch coverage
incomplete and produce misleading totals.

At 18:30 WIB, the read-only Google connector was unavailable, per-SA sheet access was denied,
the current Google `DATA BRANCH` range had not yet been compared, and no import had been made.

## Follow-up: current Branch master and controlled import

At 18:48 WIB the existing Google `DATA BRANCH` workbook was successfully read using
read-only access. Its Drive `modifiedTime` was 19 Nov 2026 18:48:25 WIB. The live master
contains 956 unique IDs; every ID and STO matches the two local exports. PLK status values
match; **76 MTW status values differ** from the stale 23 October export. Therefore the
current Branch master, rather than the old per-SA exports, was used as the authoritative
source for this initial import.

The master passed checks for IDs, duplicate IDs, STO-to-SA ownership, and the allowed status
set. Its aggregates were 956 rows, 12 STOs; open 661, assign 154, kendala 52, complete 87,
close 2. No customer identifiers were emitted in the audit output.

The exact snapshot passed import through the isolated local PostgreSQL test database first.
Production was then backed up and populated at 19 Nov 2026 19:14 WIB using the existing
`bot_sa.ont_*` tables and the repository's `commit_tactical` transaction. No migration,
code deployment, or service restart was performed.

- `ont_wo_current`: 956; `ont_wo_snapshots`: 956; `ont_import_jobs`: 1.
- `ont_dispatch`, calling events, manual TL records, and progress history remained 0.
- Website `/health`: 200 before and after; Bot SA process identity unchanged.
- Dashboard stayed owner-only. Upload, worker, Tactical login, n8n, Telegram send, and
  Google writes/permission changes remained off/not performed.
- Private table-data backup: `/home/telkomak/ont_release_backups/ont_master_import_20261119T121447Z/ont_tables_before.dump`
  (5,981 bytes; SHA-256 `183af7b32547597fe64f577ffb6acee9e5f79dd999aadd80deadda0698e1909a`).

The database uses the current workbook modification time for every row's source timestamp;
it is a **snapshot timestamp**, not an individual WO's Tactical update time. The import
contains only No Internet, STO, and status from `DATA BRANCH`; it does not import assignment,
coordinates, customer detail, calling results, or technician dispatch. The three panels now
read the 956-row PostgreSQL snapshot. No prior ONT business rows were replaced or removed.

The deployed repository read model returned: total 956, active 815, handled 141, successful
89, kendala 52, with zero calling/interested/scheduled/ready observations. Historical
progress remains empty until real observations are recorded. Owner-browser visual review
could not be completed in this session; DB readback and `/health` were verified.

## Safe next step

For a fuller import (per-WO source timestamps, assignments, coordinates, and detailed
operational fields), refresh/export both per-SA sources through the authorized workflow,
then compare them to the current Branch master. The initial dashboard master is now present;
the old MTW export is still stale and should not be reimported as current.

To recheck the archived per-SA exports:

```powershell
python -m scripts.ont_master_snapshot_audit `
  --palangkaraya artifacts/ont_master_sources/plk.xlsx `
  --muara-teweh artifacts/ont_master_sources/mtw.xlsx
```

Before import, compare the refreshed exports with the current authoritative Branch `DATA
BRANCH` data using read-only access, then review the aggregate delta and source timestamps.
Do not use a copied-file timestamp as the business update time. Do not log or publish customer
identifiers. Any later live import must remain separately backed up, audited, and reversible.

## Reproducible local checks

- Validator tests: 4 passed with `python -m unittest tests.test_ont_master_snapshot_audit -v`.
- Regression suite: 312 passed, 27 skipped, 380 subtests passed with `pytest tests -q`.
- Running bare `pytest -q` also collected vendored dependency tests under `artifacts/` and
  hit duplicate-module collection errors; the repository's `tests/` suite passed cleanly.
- The 24-hour threshold is configurable; audit run fixed at 19 Nov 2026 18:30 WIB.
- Sanitized aggregate output is in ignored local artifact `artifacts/ont_master_snapshot_validation.json`.
