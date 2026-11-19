"""Authenticated aggregate staging health; no identifiers, payloads or credentials."""
def snapshot(repository):
    with repository.transaction() as cur:
        cur.execute('select state,count(*) from bot_sa.ont_job_queue group by state')
        queue=dict(cur.fetchall())
        cur.execute('select state,count(*) from bot_sa.ont_notification_outbox group by state')
        outbox=dict(cur.fetchall())
        cur.execute("select count(*) from bot_sa.ont_job_queue where state='RUNNING' and claimed_at<now()-interval '20 minutes'")
        stale=cur.fetchone()[0]
    return {'queue':queue,'outbox':outbox,'stale_running':stale,
            'needs_review':bool(stale or queue.get('UNCERTAIN',0) or outbox.get('UNCERTAIN',0))}
