create schema if not exists bot_sa;

create table if not exists bot_sa.schema_migrations (
    version text primary key,
    applied_at timestamptz not null default now()
);

alter table if exists bot_sa.technicians
    add column if not exists telegram_chat_id text,
    add column if not exists job_tactical text,
    add column if not exists mitra text;

update bot_sa.technicians
set telegram_chat_id = coalesce(nullif(telegram_chat_id, ''), nullif(chat_id, ''), nullif(telegram_user_id, ''))
where nullif(coalesce(telegram_chat_id, ''), '') is null;

alter table if exists bot_sa.attendance
    add column if not exists input_timestamp timestamptz,
    add column if not exists is_late boolean not null default false,
    add column if not exists evident_filename text,
    add column if not exists evident_path text,
    add column if not exists raw_payload jsonb not null default '{}'::jsonb;

update bot_sa.attendance
set input_timestamp = coalesce(input_timestamp, input_time),
    evident_filename = coalesce(nullif(evident_filename, ''), nullif(evident_file_name, '')),
    raw_payload = case
        when raw_payload = '{}'::jsonb then raw
        else raw_payload
    end,
    is_late = case
        when is_late then true
        when upper(coalesce(status_waktu, '')) like '%TELAT%' then true
        when upper(coalesce(status_waktu, '')) like '%TERLAMBAT%' then true
        when upper(coalesce(status_absen, '')) like '%TELAT%' then true
        else false
    end
where input_timestamp is null
   or evident_filename is null
   or raw_payload = '{}'::jsonb
   or is_late is false;

alter table if exists bot_sa.ops_requests
    add column if not exists request_id text,
    add column if not exists nominal numeric,
    add column if not exists completed_at timestamptz,
    add column if not exists rejected_by_user_id text,
    add column if not exists rejected_at timestamptz;

create unique index if not exists technicians_nik_unique
    on bot_sa.technicians (nik)
    where nik is not null and btrim(nik) <> '';

create unique index if not exists technicians_normalized_name_unique
    on bot_sa.technicians (normalized_name)
    where normalized_name is not null and btrim(normalized_name) <> '';

create index if not exists technicians_normalized_name_idx
    on bot_sa.technicians (normalized_name);

create index if not exists technicians_nik_idx
    on bot_sa.technicians (nik);

create index if not exists technicians_active_idx
    on bot_sa.technicians (active);

create index if not exists technicians_telegram_chat_id_idx
    on bot_sa.technicians (telegram_chat_id);

create index if not exists technicians_chat_id_idx
    on bot_sa.technicians (chat_id);

create index if not exists technicians_job_id_real_idx
    on bot_sa.technicians (job_id_real);

create index if not exists attendance_date_idx
    on bot_sa.attendance (attendance_date);

create index if not exists attendance_normalized_name_idx
    on bot_sa.attendance (normalized_name);

create index if not exists attendance_date_normalized_name_idx
    on bot_sa.attendance (attendance_date, normalized_name);

create index if not exists attendance_is_late_idx
    on bot_sa.attendance (is_late);

do $$
begin
    if not exists (
        select 1
        from bot_sa.attendance
        where normalized_name is not null and btrim(normalized_name) <> ''
        group by attendance_date, normalized_name
        having count(*) > 1
    ) then
        create unique index if not exists attendance_unique_date_name_idx
            on bot_sa.attendance (attendance_date, normalized_name)
            where normalized_name is not null and btrim(normalized_name) <> '';
    end if;
end $$;

create index if not exists bot_logs_created_at_idx
    on bot_sa.bot_logs (created_at desc);

create index if not exists bot_logs_log_time_idx
    on bot_sa.bot_logs (log_time desc);

create index if not exists integration_runs_created_at_idx
    on bot_sa.integration_runs (created_at desc);

create index if not exists integration_runs_integration_idx
    on bot_sa.integration_runs (integration, created_at desc);

create unique index if not exists ops_requests_request_id_unique
    on bot_sa.ops_requests (request_id)
    where request_id is not null and btrim(request_id) <> '';

create index if not exists ops_requests_status_idx
    on bot_sa.ops_requests (status);

create index if not exists ops_requests_request_time_idx
    on bot_sa.ops_requests (request_time desc);

insert into bot_sa.schema_migrations (version)
values ('002_operational_hardening')
on conflict (version) do nothing;
