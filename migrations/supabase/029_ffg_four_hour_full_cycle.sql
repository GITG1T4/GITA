alter table bot_sa.ffg_monitoring_settings
    alter column full_refresh_hours set default 4;

update bot_sa.ffg_monitoring_settings
set full_refresh_hours = 4,
    last_full_at = null,
    next_run_at = now(),
    updated_at = now()
where id = 1;
