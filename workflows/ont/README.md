# ONT n8n drafts — do not activate

Four workflow JSON exports are prepared for **new** ONT workflows only. No workflow IDs
from existing BIMA/KPRO/OTP/Tactical flows are included. They have NOT been imported into
or run on the existing n8n instance. JSON structure and the actual exported Code-node
signatures were tested locally, not against an n8n runtime.

All `active=false`; HTTP nodes are additionally disabled. There is no Schedule Trigger
because no operating/report schedule has been approved. Manual runs also stop at
`ONT_RUNTIME_NOT_APPROVED` unless an operator intentionally supplies approval and scoped keys.

Before any later runtime test:
1. Supply a staging ONT queue API with persistent unique nonce and job-id deduplication,
   120-second timestamp window, HTTPS, scoped HMAC keys and bounded metadata-only requests.
   This endpoint is implemented in the standalone staging app behind ONT_QUEUE_API_ENABLED.
   PostgreSQL nonce uniqueness, request-id/payload conflict checks, backlog limits and
   single-flight queue consumers are tested locally. It has NOT been deployed to Aren.
2. Configure separate secrets named ONT_TACTICAL_QUEUE_HMAC_KEY, ONT_TSEL_QUEUE_HMAC_KEY,
   ONT_REPORT_QUEUE_HMAC_KEY, ONT_EXCEPTION_QUEUE_HMAC_KEY. No literal secrets in the JSON.
   Review Code-node/environment access with the n8n admin, permitting only the required
   crypto module under the deployed n8n version. Do not grant broad filesystem/child-process access.
3. Configure the restricted Drive Inbox adapter; only authorized file IDs, never arbitrary URLs.
   DriveSourceAdapter checks folder membership, permissions, size, version and archive-after-commit.
   Its gateway is tested with synthetic fixtures only; a dedicated reviewed Drive API gateway
   still needs to be configured. No Google reads/writes originate from n8n in this stage.
4. Configure the dedicated ONT worker and existing Bot SA sender/outbox. Do not reuse old
   browser storage or introduce a second Telegram Trigger with the same bot token.
5. Decide schedule, scope and recipients with the user; retain disabled state until approval.
6. Do not store XLSX binary or PII in n8n execution history. Save success/error/manual execution
   data is OFF in the exports; still review instance-level logging/retention before production.

Stage 4 adds two independent gates: ONT_ENVIRONMENT=staging and
ONT_STAGING_RUNTIME_APPROVED=true (currently OFF). HTTP nodes remain disabled even with
those variables. Actual exported JS was exercised against the staging Flask API and local
PostgreSQL consumer in tests, without importing into n8n. report.progress/exceptions.scan
complete locally; source jobs intentionally BLOCK without approved Tactical/Drive adapters.
The Telegram delivery adapter takes the existing Application.bot, uses outbox claims/audit
and holds ambiguous outcomes UNCERTAIN. Tests use fake transport; no sender is registered.

No automatic retry around ambiguous sends: hold UNCERTAIN and reconcile Telegram receipt.
Generated draft names are proposals; no schedule, source freshness or production delivery
is claimed to exist until a real integration test succeeds.

References: [n8n import/export documentation](https://github.com/n8n-io/n8n-docs/blob/main/docs/build/manage-workflows/export-and-import.md),
[n8n Code-node module configuration](https://github.com/n8n-io/n8n-docs/blob/main/docs/integrations/builtin/core-nodes/n8n-nodes-base.code/common-issues.md).
