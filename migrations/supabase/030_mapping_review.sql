-- LOCAL ONLY: no automatic migration runner. Apply only in an authorized staging/deployment.
BEGIN;
CREATE TABLE IF NOT EXISTS bot_sa.mapping_review_cases (
 id bigserial PRIMARY KEY,
 technician_id bigint NOT NULL REFERENCES bot_sa.technicians(id),
 field_name text NOT NULL CHECK(field_name IN ('sto','job_id_real')),
 old_value text NOT NULL, proposed_value text NOT NULL,
 master_revision text NOT NULL, reason text NOT NULL CHECK(length(trim(reason)) BETWEEN 5 AND 1000),
 evidence text NOT NULL CHECK(length(trim(evidence)) BETWEEN 5 AND 2000),
 created_by text NOT NULL,pic text NOT NULL,
 request_id uuid NOT NULL, request_fingerprint text NOT NULL,
 CHECK(field_name<>'job_id_real' OR proposed_value ~ '^TEKNISI_[A-Z0-9_]{2,60}$'),
 status text NOT NULL DEFAULT 'OPEN' CHECK(status IN ('OPEN','APPLIED','REJECTED')),
 created_at timestamptz NOT NULL DEFAULT now(),
 decided_at timestamptz,decided_by text,decision_reason text,decision_request_id uuid,
 UNIQUE(created_by,request_id),
 CHECK((status='OPEN' AND decided_at IS NULL AND decided_by IS NULL AND decision_reason IS NULL AND decision_request_id IS NULL) OR
       (status<>'OPEN' AND decided_at IS NOT NULL AND decided_by IS NOT NULL AND decision_request_id IS NOT NULL AND decision_reason IS NOT NULL AND length(trim(decision_reason))>=5))
);
CREATE UNIQUE INDEX IF NOT EXISTS mapping_review_one_open ON bot_sa.mapping_review_cases(technician_id,field_name) WHERE status='OPEN';
CREATE TABLE IF NOT EXISTS bot_sa.mapping_review_events (
 id bigserial PRIMARY KEY,case_id bigint NOT NULL REFERENCES bot_sa.mapping_review_cases(id),
 actor text NOT NULL,actor_role text NOT NULL CHECK(actor_role IN ('HSA','KORLAP')),
 event_type text NOT NULL CHECK(event_type IN ('PROPOSED','APPLIED','REJECTED')),
 detail jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now()
);
CREATE OR REPLACE FUNCTION bot_sa.mapping_review_immutable_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Mapping audit events are append-only'; END; $$;
DROP TRIGGER IF EXISTS mapping_review_no_event_change ON bot_sa.mapping_review_events;
CREATE TRIGGER mapping_review_no_event_change BEFORE UPDATE OR DELETE ON bot_sa.mapping_review_events
 FOR EACH ROW EXECUTE FUNCTION bot_sa.mapping_review_immutable_event();
COMMIT;
