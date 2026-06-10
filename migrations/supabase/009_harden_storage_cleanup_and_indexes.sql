create index if not exists attendance_technician_id_fk_idx
    on bot_sa.attendance (technician_id);

create index if not exists attendance_files_attendance_id_fk_idx
    on bot_sa.attendance_files (attendance_id);

create index if not exists kpro_endstated_branch_rows_run_id_fk_idx
    on bot_sa.kpro_endstated_branch_rows (run_id);

create index if not exists sheet_raw_rows_batch_id_fk_idx
    on bot_sa.sheet_raw_rows (batch_id);

drop index if exists bot_sa.bot_logs_time_idx;

alter function bot_sa.set_updated_at() set search_path = bot_sa, public;
