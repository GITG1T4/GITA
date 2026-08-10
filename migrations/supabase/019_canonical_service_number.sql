ALTER TABLE bot_sa.reporting_canonical_orders
    ADD COLUMN IF NOT EXISTS service_number text NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_reporting_canonical_service_number
    ON bot_sa.reporting_canonical_orders (service_number)
    WHERE service_number <> '';
