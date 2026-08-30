create table if not exists bot_sa.ffg_monitoring_settings (
    id smallint primary key default 1 check (id = 1),
    enabled boolean not null default false,
    interval_minutes integer not null default 30 check (interval_minutes in (15, 30, 60)),
    full_refresh_hours integer not null default 6 check (full_refresh_hours between 1 and 24),
    confirmation_count integer not null default 2 check (confirmation_count between 1 and 5),
    reminder_minutes integer not null default 60 check (reminder_minutes between 15 and 1440),
    categories jsonb not null default '["AO","MO","PDA","INDIBIZ"]'::jsonb,
    service_area text not null default '',
    sto text not null default '',
    next_run_at timestamptz,
    last_enqueued_at timestamptz,
    last_full_at timestamptz,
    last_cycle_id text not null default '',
    updated_by text not null default 'SYSTEM',
    updated_at timestamptz not null default now()
);

insert into bot_sa.ffg_monitoring_settings (id)
values (1)
on conflict (id) do nothing;

create table if not exists bot_sa.ffg_los_alert_state (
    service_number text primary key,
    active boolean not null default false,
    consecutive_los integer not null default 0,
    first_detected_at timestamptz,
    last_detected_at timestamptz,
    last_alert_at timestamptz,
    resolved_at timestamptz,
    latest_measurement_id bigint,
    updated_at timestamptz not null default now()
);

create index if not exists idx_ffg_los_alert_active
    on bot_sa.ffg_los_alert_state (active, last_alert_at);
