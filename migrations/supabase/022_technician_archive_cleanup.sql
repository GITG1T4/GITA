create schema if not exists bot_sa;

alter table bot_sa.technicians
    add column if not exists archived_at timestamptz,
    add column if not exists archived_by text,
    add column if not exists archive_reason text;

create index if not exists technicians_archive_active_idx
    on bot_sa.technicians (archived_at, active, full_name);

create table if not exists bot_sa.technician_deletion_audit (
    id bigserial primary key,
    deleted_technician_id bigint not null,
    nik text,
    full_name text not null,
    deleted_by text not null,
    delete_reason text not null,
    deleted_data jsonb not null default '{}'::jsonb,
    deleted_at timestamptz not null default now()
);

create index if not exists technician_deletion_audit_deleted_at_idx
    on bot_sa.technician_deletion_audit (deleted_at desc);

insert into bot_sa.schema_migrations (version)
values ('022_technician_archive_cleanup')
on conflict do nothing;
