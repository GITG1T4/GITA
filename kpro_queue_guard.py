"""Expire abandoned n8n jobs without retrying exports or affecting other workers."""
from psycopg import sql


def expire_abandoned_jobs(store, job_type):
    if not store.is_write_enabled():
        return 0
    with store.get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql.SQL("""
            UPDATE {}.integration_job_queue
            SET status='ERROR', completed_at=now(), updated_at=now(),
                last_error='KPRO n8n melewati batas 30 menit; proses lama ditutup tanpa retry otomatis.'
            WHERE job_type=%s AND worker_id='bot-kpro-n8n' AND status='RUNNING'
              AND coalesce(heartbeat_at,claimed_at,updated_at) < now()-interval '30 minutes'
        """).format(sql.Identifier(store._schema_name())), (job_type,))
        return cur.rowcount
