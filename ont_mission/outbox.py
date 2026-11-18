"""Prepare aggregate reports atomically. Sending/scheduling remains OFF in phase one."""
import json
from .reporting import report,report_key


def enqueue(repository, data):
    with repository.transaction() as cur:
        cur.execute("""insert into bot_sa.ont_notification_outbox(dedupe_key,payload)
            values(%s,%s::jsonb) on conflict(dedupe_key) do nothing returning id""",
                    (report_key(data),json.dumps({'text':report(data),'revision':data['revision']})))
        row=cur.fetchone()
        return row[0] if row else None
