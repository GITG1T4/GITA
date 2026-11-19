-- Additive ONT-only migration. Staging database only; never executed on production here.
begin;
create table if not exists bot_sa.ont_job_queue (
 id bigint generated always as identity primary key,
 kind text not null check(kind in ('tsel.local','tsel.import','tactical.fetch','report.progress','exceptions.scan')),
 request_id text not null check(length(request_id) between 1 and 100),
 scope text not null check(scope in ('Branch','Palangkaraya','Muara Teweh')),
 actor_id bigint not null, payload jsonb not null default '{}'::jsonb,
 state text not null default 'PENDING' check(state in ('PENDING','RUNNING','COMMITTED','FAILED','BLOCKED','UNCERTAIN')),
 created_at timestamptz not null default now(), claimed_at timestamptz, finished_at timestamptz,
 lease_id text, result jsonb, unique(kind,request_id)
);
create index if not exists ont_job_pending_idx on bot_sa.ont_job_queue(id) where state='PENDING';
create table if not exists bot_sa.ont_service_nonces (
 nonce text primary key, stamp bigint not null, kind text not null, created_at timestamptz not null default now()
);
create table if not exists bot_sa.ont_progress_history (
 id bigint generated always as identity primary key, scope text not null,
 revision text not null, observed_at timestamptz not null, metrics jsonb not null,
 unique(scope,revision,observed_at)
);
revoke all on bot_sa.ont_job_queue,bot_sa.ont_service_nonces,bot_sa.ont_progress_history from public;
commit;
