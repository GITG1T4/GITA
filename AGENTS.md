# SA 1: efficient, evidence-based work

Terapkan standar eksekusi operasional global Codex. Untuk SA Palangkaraya, gunakan aturan dan petunjuk proyek berikut sebagai pelengkap.

- Communicate in concise, natural Indonesian. Lead with the result, then verification and any blocker. Expand when requested or needed for safety; do not use cryptic shorthand.
- Search narrowly: find tracked filenames first (`git ls-files`), then use `rg -n` for relevant symbols. Read only needed code ranges plus dependencies. Broaden only when evidence requires it.
- Exclude temporary files, backups, generated outputs and logs from initial discovery. Inspect a bounded log tail when diagnosing runtime failures. Never print secrets or whole environment files.
- Reuse observations within the current task. Repeat reads/tests only when state changed or new evidence is needed. Keep tool output bounded; summarize results rather than dumping files.
- Batch independent read-only checks. Avoid repeated unchanged status narration and polling. If work stalls, state the exact checkpoint, evidence and next missing step.
- Token savings must not weaken correctness: preserve user edits, inspect affected callers, and run risk-appropriate checks. Distinguish local changes, tested behavior and production deployment. Never claim a measured saving without measurement.

## Starting points (verify before relying on them)

- Telegram order delivery: `bot.py`; search `build_work_order_personal_destinations` or `evaluate_work_order_dispatch_completeness`.
- Canonical reporting: `postgres_store.py`; search `refresh_bima_kpro_reporting_canonical` or `fetch_bima_kpro_reporting_details`.
- Web endpoints: `web_app.py`; FFG interface: `templates/ffg_warranty.html`.
- KPRO runtime: `kpro_worker.py`, `kpro_client.py`, `kpro_local_login.py`.

Use these as navigation hints, not proof of current runtime ownership or data freshness. Do not start a second Telegram poller to diagnose an existing bot.
