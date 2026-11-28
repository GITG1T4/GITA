-- LOCAL/STAGING ONLY until deployment approval. Existing ONT table only.
begin;
create index if not exists ont_upload_attempt_actor_time_idx
 on bot_sa.ont_audit_events(actor_id,created_at desc)
 where action='UPLOAD_ATTEMPT';
commit;
