"""Prepare aggregate reports atomically. Sending/scheduling is not installed."""
import json
from .reporting import report,report_key


def enqueue(repository, data):
    with repository.transaction() as cur:
        cur.execute("""insert into bot_sa.ont_notification_outbox(dedupe_key,payload)
            values(%s,%s::jsonb) on conflict(dedupe_key) do nothing returning id""",
                    (report_key(data),json.dumps({'text':report(data),'revision':data['revision'],'scope':data['scope']})))
        row=cur.fetchone()
        if row:
            cur.execute("insert into bot_sa.ont_audit_events(actor_id,action,metadata) values(0,'REPORT_PREPARED',%s::jsonb)",
                        (json.dumps({'outbox_id':row[0],'scope':data['scope'],'revision':data['revision']}),))
        return row[0] if row else None
