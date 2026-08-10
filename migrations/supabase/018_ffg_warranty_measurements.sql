CREATE TABLE IF NOT EXISTS bot_sa.ffg_service_measurements (
    canonical_order_id text PRIMARY KEY,
    service_number text NOT NULL DEFAULT '',
    measurement_status text NOT NULL DEFAULT 'BELUM_DIUKUR'
        CHECK (measurement_status IN ('BELUM_DIUKUR', 'ONLINE_SPEC', 'ONLINE_UNDERSPEC', 'LOS', 'ERROR')),
    measured_at timestamptz,
    rx_power numeric,
    speed_mbps numeric,
    source text NOT NULL DEFAULT '',
    raw_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ffg_measurements_service_number
    ON bot_sa.ffg_service_measurements (service_number);
CREATE INDEX IF NOT EXISTS idx_ffg_measurements_status
    ON bot_sa.ffg_service_measurements (measurement_status, measured_at DESC);
