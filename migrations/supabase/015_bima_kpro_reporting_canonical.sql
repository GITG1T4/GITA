CREATE TABLE IF NOT EXISTS bot_sa.reporting_canonical_orders (
    canonical_order_id text PRIMARY KEY,
    work_order_no text NOT NULL DEFAULT '',
    sc_order text NOT NULL DEFAULT '',
    track_order text NOT NULL DEFAULT '',
    source text NOT NULL DEFAULT '',
    source_status text NOT NULL DEFAULT '',
    service_area text NOT NULL DEFAULT '',
    sto text NOT NULL DEFAULT '',
    area text NOT NULL DEFAULT '',
    final_status text NOT NULL DEFAULT '',
    transaction_type text NOT NULL DEFAULT '',
    product text NOT NULL DEFAULT '',
    crm_order_type text NOT NULL DEFAULT '',
    order_prefix text NOT NULL DEFAULT '',
    order_category text NOT NULL DEFAULT '',
    re_at timestamp,
    ps_at timestamp,
    schedule_at timestamp,
    technician_nik text NOT NULL DEFAULT '',
    technician_name text NOT NULL DEFAULT '',
    customer text NOT NULL DEFAULT '',
    kendala text NOT NULL DEFAULT '',
    suberrorcode text NOT NULL DEFAULT '',
    technician_note text NOT NULL DEFAULT '',
    measurement text NOT NULL DEFAULT '',
    activity text NOT NULL DEFAULT '',
    engineer_memo text NOT NULL DEFAULT '',
    evidence text NOT NULL DEFAULT '',
    data_conflicts text[] NOT NULL DEFAULT '{}',
    raw_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    refreshed_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_reporting_canonical_re_status
    ON bot_sa.reporting_canonical_orders (re_at, final_status);
CREATE INDEX IF NOT EXISTS idx_reporting_canonical_ps_status
    ON bot_sa.reporting_canonical_orders (ps_at, final_status);
CREATE INDEX IF NOT EXISTS idx_reporting_canonical_saldo
    ON bot_sa.reporting_canonical_orders (final_status, order_prefix, product);
CREATE INDEX IF NOT EXISTS idx_reporting_canonical_location
    ON bot_sa.reporting_canonical_orders (service_area, sto, area);
CREATE INDEX IF NOT EXISTS idx_reporting_canonical_technician
    ON bot_sa.reporting_canonical_orders (technician_nik, ps_at)
    WHERE technician_nik <> '';
CREATE INDEX IF NOT EXISTS idx_reporting_canonical_filters
    ON bot_sa.reporting_canonical_orders (transaction_type, product, crm_order_type, order_category);

CREATE TABLE IF NOT EXISTS bot_sa.reporting_canonical_source_rows (
    canonical_order_id text NOT NULL,
    source text NOT NULL,
    imported_at timestamptz,
    raw_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    refreshed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (canonical_order_id, source)
);

CREATE TABLE IF NOT EXISTS bot_sa.reporting_daily_aggregates (
    report_date date NOT NULL,
    service_area text NOT NULL DEFAULT '',
    sto text NOT NULL DEFAULT '',
    transaction_type text NOT NULL DEFAULT '',
    product text NOT NULL DEFAULT '',
    crm_order_type text NOT NULL DEFAULT '',
    order_category text NOT NULL DEFAULT '',
    re_count integer NOT NULL DEFAULT 0,
    ps_count integer NOT NULL DEFAULT 0,
    wfm_count integer NOT NULL DEFAULT 0,
    potential_count integer NOT NULL DEFAULT 0,
    refreshed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (
        report_date, service_area, sto, transaction_type,
        product, crm_order_type, order_category
    )
);

CREATE INDEX IF NOT EXISTS idx_reporting_daily_aggregates_filters
    ON bot_sa.reporting_daily_aggregates
    (report_date, transaction_type, product, crm_order_type, order_category);

CREATE TABLE IF NOT EXISTS bot_sa.reporting_technician_productivity_daily (
    report_date date NOT NULL,
    technician_nik text NOT NULL,
    technician_name text NOT NULL DEFAULT '',
    order_category text NOT NULL DEFAULT '',
    transaction_type text NOT NULL DEFAULT '',
    product text NOT NULL DEFAULT '',
    crm_order_type text NOT NULL DEFAULT '',
    service_area text NOT NULL DEFAULT '',
    sto text NOT NULL DEFAULT '',
    compwork_count integer NOT NULL DEFAULT 0,
    refreshed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (
        report_date, technician_nik, order_category, transaction_type,
        product, crm_order_type, service_area, sto
    )
);

CREATE INDEX IF NOT EXISTS idx_reporting_productivity_ranking
    ON bot_sa.reporting_technician_productivity_daily
    (report_date, compwork_count DESC, technician_nik);
