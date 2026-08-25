create table if not exists bot_sa.technician_identity_aliases (
    id bigserial primary key,
    active_technician_id bigint not null references bot_sa.technicians(id),
    legacy_technician_id bigint not null references bot_sa.technicians(id),
    legacy_nik text,
    merged_by text,
    merge_rule text not null default 'FILL_EMPTY_PRESERVE_ACTIVE',
    merge_result jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    unique (legacy_technician_id),
    check (active_technician_id <> legacy_technician_id)
);

create index if not exists technician_identity_aliases_active_idx
    on bot_sa.technician_identity_aliases (active_technician_id, created_at desc);
