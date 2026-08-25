create table if not exists bot_sa.briefing_attendance (
    id bigserial primary key,
    briefing_date date not null,
    technician_id bigint not null references bot_sa.technicians(id),
    submitted_at timestamptz,
    evidence_file_name text,
    evidence_file_path text,
    evidence_unique_id text,
    evidence_sha256 text,
    mime_type text,
    metadata jsonb not null default '{}'::jsonb,
    validation_status text not null default 'NOT_SUBMITTED',
    validation_reason text,
    absence_reason text,
    absence_note text,
    source text not null default 'BOT',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (briefing_date, technician_id)
);

create unique index if not exists briefing_evidence_sha256_unique
    on bot_sa.briefing_attendance (evidence_sha256)
    where evidence_sha256 is not null and btrim(evidence_sha256) <> '';

create unique index if not exists briefing_evidence_unique_id_unique
    on bot_sa.briefing_attendance (evidence_unique_id)
    where evidence_unique_id is not null and btrim(evidence_unique_id) <> '';

create index if not exists briefing_attendance_date_status_idx
    on bot_sa.briefing_attendance (briefing_date, validation_status);
