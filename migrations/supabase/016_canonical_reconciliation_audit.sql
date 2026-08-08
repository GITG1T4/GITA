ALTER TABLE IF EXISTS bot_sa.reporting_canonical_orders
    ADD COLUMN IF NOT EXISTS status_at timestamp,
    ADD COLUMN IF NOT EXISTS operational_source text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS reconciliation_state text NOT NULL DEFAULT 'VALID';

CREATE INDEX IF NOT EXISTS idx_reporting_canonical_reconciliation
    ON bot_sa.reporting_canonical_orders (reconciliation_state, final_status);

CREATE TABLE IF NOT EXISTS bot_sa.reporting_snapshot_audits (
    id bigserial PRIMARY KEY,
    source text NOT NULL,
    run_id bigint,
    imported_at timestamptz,
    row_count integer NOT NULL DEFAULT 0,
    unique_order_count integer NOT NULL DEFAULT 0,
    previous_unique_order_count integer NOT NULL DEFAULT 0,
    completeness_ratio numeric(8,5),
    validation_status text NOT NULL DEFAULT 'VALID',
    validation_detail text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_reporting_snapshot_audits_source_time
    ON bot_sa.reporting_snapshot_audits (source, created_at DESC);

CREATE TABLE IF NOT EXISTS bot_sa.reporting_canonical_quarantine (
    canonical_order_id text PRIMARY KEY,
    work_order_no text NOT NULL DEFAULT '',
    previous_status text NOT NULL DEFAULT '',
    previous_source text NOT NULL DEFAULT '',
    reason text NOT NULL DEFAULT '',
    missing_cycles integer NOT NULL DEFAULT 1,
    first_missing_at timestamptz NOT NULL DEFAULT now(),
    last_missing_at timestamptz NOT NULL DEFAULT now(),
    previous_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    resolved_at timestamptz
);

CREATE INDEX IF NOT EXISTS idx_reporting_canonical_quarantine_open
    ON bot_sa.reporting_canonical_quarantine (last_missing_at DESC)
    WHERE resolved_at IS NULL;

CREATE TABLE IF NOT EXISTS bot_sa.reporting_reconciliation_audits (
    id bigserial PRIMARY KEY,
    canonical_order_id text NOT NULL,
    work_order_no text NOT NULL DEFAULT '',
    event_type text NOT NULL,
    previous_status text NOT NULL DEFAULT '',
    current_status text NOT NULL DEFAULT '',
    bima_status text NOT NULL DEFAULT '',
    kpro_status text NOT NULL DEFAULT '',
    status_source text NOT NULL DEFAULT '',
    status_at timestamp,
    detail jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_reporting_reconciliation_order_time
    ON bot_sa.reporting_reconciliation_audits (canonical_order_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reporting_reconciliation_event_time
    ON bot_sa.reporting_reconciliation_audits (event_type, created_at DESC);
