create table if not exists bot_sa.schedule_changes (
 id bigserial primary key, technician_id bigint not null references bot_sa.technicians(id),
 schedule_date date not null, old_status text, new_status text not null,
 replacement_date date, reason text not null, actor text not null,
 created_at timestamptz not null default now()
);
create table if not exists bot_sa.activity_checkins (
 activity_date date not null, technician_id bigint not null references bot_sa.technicians(id),
 checked_in_at timestamptz, absence_reason text,
 primary key(activity_date, technician_id)
);
create table if not exists bot_sa.attendance_notifications (
 id bigserial primary key, event_key text not null unique, chat_id text not null,
 thread_id bigint, message text not null, sent_at timestamptz,
 created_at timestamptz not null default now()
);
create index if not exists attendance_notifications_pending on bot_sa.attendance_notifications(id) where sent_at is null;
