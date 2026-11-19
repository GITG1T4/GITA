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

## Decision

**Do not import this combined snapshot as current operational master data.** MTW's own
IMPORT LOG is approximately 27 days old. Its `updated_at` maximum is 23 October 2026,
consistent with the stale log. Importing it would present old MTW assignments/statuses as
current. PLK can pass the local checks, but importing only PLK would leave branch coverage
incomplete and produce misleading totals.

This check validates source structure, uniqueness, STO grouping, required statuses, timestamps,
and source-local import-log freshness. It does not prove the files match the current live
TacticalPro system or compare them to the current Google `DATA BRANCH` range: the read-only
Google connector is unavailable in this run and the prior service-account access to per-SA
source sheets was denied. The live ONT PostgreSQL tables are still empty; no import was made.

## Safe next step

Refresh/export MTW through the authorized source workflow, then rerun:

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
