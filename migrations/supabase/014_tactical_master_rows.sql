create table if not exists bot_sa.tactical_master_rows (
    id bigserial primary key,
    snapshot_date date not null,
    nik text not null,
    full_name text,
    sto_bd text,
    craft text,
    service_area text,
    unit text,
    mitra text,
    source text not null default 'TACTICAL_MASTER_EXCEL',
    raw jsonb not null default '{}'::jsonb,
    synced_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (snapshot_date, nik)
);

create index if not exists tactical_master_rows_nik_date_idx
    on bot_sa.tactical_master_rows (nik, snapshot_date desc);
