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
   The Python verifier in ont_mission/service_auth.py is a contract, not a registered endpoint.
2. Configure separate secrets named ONT_TACTICAL_QUEUE_HMAC_KEY, ONT_TSEL_QUEUE_HMAC_KEY,
   ONT_REPORT_QUEUE_HMAC_KEY, ONT_EXCEPTION_QUEUE_HMAC_KEY. No literal secrets in the JSON.
   Review Code-node/environment access with the n8n admin, permitting only the required
   crypto module under the deployed n8n version. Do not grant broad filesystem/child-process access.
3. Configure the restricted Drive Inbox adapter; only authorized file IDs, never arbitrary URLs.
   It still needs folder-membership verification, archive-after-commit and rejected-file handling.
4. Configure the dedicated ONT worker and existing Bot SA sender/outbox. Do not reuse old
   browser storage or introduce a second Telegram Trigger with the same bot token.
5. Decide schedule, scope and recipients with the user; retain disabled state until approval.
6. Do not store XLSX binary or PII in n8n execution history. Save success/error/manual execution
   data is OFF in the exports; still review instance-level logging/retention before production.

No automatic retry around ambiguous sends: hold UNCERTAIN and reconcile Telegram receipt.
Generated draft names are proposals; no schedule, source freshness or production delivery
is claimed to exist until a real integration test succeeds.

References: [n8n import/export documentation](https://github.com/n8n-io/n8n-docs/blob/main/docs/build/manage-workflows/export-and-import.md),
[n8n Code-node module configuration](https://github.com/n8n-io/n8n-docs/blob/main/docs/integrations/builtin/core-nodes/n8n-nodes-base.code/common-issues.md).
