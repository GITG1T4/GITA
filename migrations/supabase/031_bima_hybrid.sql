BEGIN;
CREATE TABLE IF NOT EXISTS bot_sa.bima_hybrid_orders (
 wonum text PRIMARY KEY,raw_object jsonb NOT NULL,field_meta jsonb NOT NULL,
 row_hash text NOT NULL,last_changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS bot_sa.bima_hybrid_state (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 ready boolean NOT NULL DEFAULT false,generation bigint NOT NULL DEFAULT 0,
 projected_generation bigint NOT NULL DEFAULT 0,order_count bigint NOT NULL DEFAULT 0,
 download_run_id bigint,download_at timestamptz,
 inject_at timestamptz,inject_id bigint NOT NULL DEFAULT 0,
 last_success_at timestamptz,last_projection_at timestamptz,
 projection_pending boolean NOT NULL DEFAULT false,projected_revision text,
 last_error text,stats jsonb NOT NULL DEFAULT '{}'::jsonb
);
INSERT INTO bot_sa.bima_hybrid_state(singleton) VALUES(true) ON CONFLICT DO NOTHING;
COMMIT;
