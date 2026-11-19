-- OFFLINE DRAFT. Do not execute against Aren without approval and backup.
-- bot_sa exists already. This migration does not alter legacy tables.
begin;
create table if not exists bot_sa.ont_import_jobs (
 id bigint generated always as identity primary key,
 source text not null check (source in ('TSEL','TACTICAL')),
 file_sha256 text not null check (file_sha256 ~ '^[a-f0-9]{64}$'),
 actor_id bigint not null, state text not null default 'STAGED'
   check (state in ('STAGED','COMMITTED','REJECTED','ROLLED_BACK')),
 created_at timestamptz not null default now(), committed_at timestamptz,
 stats jsonb not null default '{}'::jsonb,
 unique(source,file_sha256)
);
create table if not exists bot_sa.ont_wo_snapshots (
 job_id bigint not null references bot_sa.ont_import_jobs(id),
 no_internet text not null check (no_internet ~ '^[0-9]{10,16}$'),
 source_updated_at timestamptz not null, status text not null
   check (status in ('open','assign','kendala','complete','close')),
 sto text not null, primary key(job_id,no_internet)
);
create table if not exists bot_sa.ont_wo_current (
 no_internet text primary key check (no_internet ~ '^[0-9]{10,16}$'),
 sto text not null check (sto in ('PLK','PYM','KKN','KRI','KSO','PRC','MTW','TML','BNT','PPS','KKP','AMP')),
 status text not null check (status in ('open','assign','kendala','complete','close')),
 source text not null check (source='TACTICAL'),
 source_updated_at timestamptz not null,
 job_id bigint not null references bot_sa.ont_import_jobs(id), version bigint not null default 1
);
create table if not exists bot_sa.ont_tsel_call_events (
 id bigint generated always as identity primary key,
 job_id bigint not null references bot_sa.ont_import_jobs(id),
 event_key text not null check (event_key ~ '^[a-f0-9]{64}$'),
 no_internet text not null references bot_sa.ont_wo_current(no_internet),
 source_updated_at timestamptz not null,
 result text not null, anomaly boolean not null,
 payload jsonb not null, created_at timestamptz not null default now(),
 unique(job_id,event_key)
);
create index if not exists ont_call_latest_idx on bot_sa.ont_tsel_call_events(no_internet,source_updated_at desc,id desc);
create index if not exists ont_current_sto_status_idx on bot_sa.ont_wo_current(sto,status);
create table if not exists bot_sa.ont_dispatch (
 no_internet text primary key references bot_sa.ont_wo_current(no_internet),
 scheduled_at timestamptz, technician text, confirmed boolean not null default false,
 note text, version bigint not null default 1, updated_at timestamptz not null default now()
);
create table if not exists bot_sa.ont_qc_reviews (
 id bigint generated always as identity primary key,
 no_internet text not null references bot_sa.ont_wo_current(no_internet),
 speed_mbps numeric not null check(speed_mbps>0),
 serial_verified boolean not null default false, evidence_verified boolean not null default false,
 actor_id bigint not null, created_at timestamptz not null default now()
);
create table if not exists bot_sa.ont_notification_outbox (
 id bigint generated always as identity primary key, dedupe_key text not null unique,
 payload jsonb not null, state text not null default 'PENDING'
  check (state in ('PENDING','SENDING','SENT','UNCERTAIN','FAILED')),
 attempts integer not null default 0, next_attempt_at timestamptz not null default now(),
 sent_at timestamptz, telegram_message_id bigint
);
create index if not exists ont_outbox_pending_idx on bot_sa.ont_notification_outbox(next_attempt_at) where state='PENDING';
create table if not exists bot_sa.ont_audit_events (
 id bigint generated always as identity primary key, actor_id bigint not null,
 action text not null, job_id bigint references bot_sa.ont_import_jobs(id),
 created_at timestamptz not null default now(), metadata jsonb not null default '{}'::jsonb
);
-- Application never updates/deletes event rows; role grants must be narrowed in staging.
revoke all on bot_sa.ont_import_jobs,bot_sa.ont_wo_snapshots,bot_sa.ont_wo_current,
 bot_sa.ont_tsel_call_events,bot_sa.ont_dispatch,bot_sa.ont_qc_reviews,
 bot_sa.ont_notification_outbox,bot_sa.ont_audit_events from public;
commit;
