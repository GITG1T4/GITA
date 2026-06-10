create schema if not exists bot_sa;

create table if not exists bot_sa.schema_migrations (
    version text primary key,
    applied_at timestamptz not null default now()
);

update bot_sa.attendance
set chat_id = coalesce(
        nullif(chat_id, ''),
        nullif(raw_payload #>> '{form_data,telegram_id}', ''),
        nullif(raw_payload #>> '{raw_row,CHAT ID}', '')
    ),
    telegram_user_id = coalesce(
        nullif(telegram_user_id, ''),
        nullif(raw_payload #>> '{form_data,telegram_id}', ''),
        nullif(raw_payload #>> '{raw_row,CHAT ID}', '')
    ),
    telegram_username = coalesce(
        nullif(telegram_username, ''),
        nullif(raw_payload #>> '{form_data,telegram_user}', ''),
        nullif(raw_payload #>> '{raw_row,TELEGRAM USER}', '')
    )
where nullif(coalesce(chat_id, telegram_user_id, ''), '') is null
   or nullif(coalesce(telegram_username, ''), '') is null;

with latest_contact as (
    select distinct on (normalized_name)
           normalized_name,
           nullif(coalesce(chat_id, telegram_user_id, raw_payload #>> '{form_data,telegram_id}', raw_payload #>> '{raw_row,CHAT ID}', ''), '') as chat_id,
           nullif(coalesce(telegram_username, raw_payload #>> '{form_data,telegram_user}', raw_payload #>> '{raw_row,TELEGRAM USER}', ''), '') as username
    from bot_sa.attendance
    where normalized_name is not null
    order by normalized_name, input_timestamp desc nulls last, input_time desc nulls last, id desc
)
update bot_sa.technicians t
set telegram_chat_id = coalesce(nullif(t.telegram_chat_id, ''), latest_contact.chat_id),
    telegram_user_id = coalesce(nullif(t.telegram_user_id, ''), latest_contact.chat_id),
    chat_id = coalesce(nullif(t.chat_id, ''), latest_contact.chat_id),
    telegram_username = coalesce(nullif(t.telegram_username, ''), latest_contact.username),
    updated_at = now()
from latest_contact
where t.normalized_name = latest_contact.normalized_name
  and (latest_contact.chat_id is not null or latest_contact.username is not null);

insert into bot_sa.schema_migrations (version)
values ('003_backfill_contacts_from_attendance')
on conflict (version) do nothing;
