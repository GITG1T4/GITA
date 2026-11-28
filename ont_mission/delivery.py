"""Existing Bot SA transport only; no bot token, poller, scheduler or implicit retry."""
from dataclasses import dataclass,field
import asyncio,json


@dataclass(frozen=True)
class DeliverySettings:
    enabled: bool=False
    approved: bool=False
    targets: dict=field(default_factory=dict)  # approved scope -> (chat_id, topic_id or None)


async def deliver_one(repository,bot,settings):
    if not settings.enabled or not settings.approved:return {'state':'DISABLED'}
    if not settings.targets or any(scope not in {'Branch','Palangkaraya','Muara Teweh'}
       or not isinstance(dest,tuple) or len(dest)!=2 or type(dest[0]) is not int or dest[0]==0
       or (dest[1] is not None and (type(dest[1]) is not int or dest[1]<=0)) for scope,dest in settings.targets.items()):
        raise ValueError('APPROVED_DELIVERY_TARGETS_REQUIRED')
    with repository.transaction() as cur:
        cur.execute("""update bot_sa.ont_notification_outbox set state='SENDING',attempts=attempts+1,next_attempt_at=now()
            where id=(select id from bot_sa.ont_notification_outbox where state='PENDING'
            and payload->>'scope'=any(%s) order by id for update skip locked limit 1)
            returning id,payload""",(list(settings.targets),))
        row=cur.fetchone()
        if row is None:return {'state':'IDLE'}
        item,payload=row
        cur.execute("insert into bot_sa.ont_audit_events(actor_id,action,metadata) values(0,'REPORT_SEND_CLAIMED',%s::jsonb)",
                    (json.dumps({'outbox_id':item}),))
    chat,topic=settings.targets[payload['scope']]
    try:
        # The caller supplies application.bot from the existing Bot SA Application.
        # Tests use a fake transport only. No production caller is wired in this stage.
        kwargs={'chat_id':chat,'text':payload['text'],'parse_mode':None}
        if topic is not None:kwargs['message_thread_id']=topic
        message=await asyncio.wait_for(bot.send_message(**kwargs),timeout=45)
        message_id=message.message_id
        if type(message_id) is not int:raise ValueError('INVALID_SEND_RECEIPT')
    except BaseException as exc:
        with repository.transaction() as cur:
            cur.execute("update bot_sa.ont_notification_outbox set state='UNCERTAIN' where id=%s and state='SENDING'",(item,))
            cur.execute("insert into bot_sa.ont_audit_events(actor_id,action,metadata) values(0,'REPORT_SEND_UNCERTAIN',%s::jsonb)",(json.dumps({'outbox_id':item}),))
        if isinstance(exc,(asyncio.CancelledError,KeyboardInterrupt,SystemExit)):raise
        return {'state':'UNCERTAIN','outbox_id':item}
    with repository.transaction() as cur:
        cur.execute("update bot_sa.ont_notification_outbox set state='SENT',sent_at=now(),telegram_message_id=%s where id=%s and state='SENDING'",(message_id,item))
        cur.execute("insert into bot_sa.ont_audit_events(actor_id,action,metadata) values(0,'REPORT_SENT',%s::jsonb)",(json.dumps({'outbox_id':item,'message_id':message_id}),))
    return {'state':'SENT','outbox_id':item}


def hold_abandoned_sends(repository):
    # Never auto-resend a SENDING row after a crash or a missing DB acknowledgement.
    with repository.transaction() as cur:
        cur.execute("""update bot_sa.ont_notification_outbox set state='UNCERTAIN'
            where state='SENDING' and next_attempt_at<now()-interval '20 minutes' returning id""")
        rows=cur.fetchall()
        for row in rows:
            cur.execute("insert into bot_sa.ont_audit_events(actor_id,action,metadata) values(0,'REPORT_ABANDONED_UNCERTAIN',%s::jsonb)",
                        (json.dumps({'outbox_id':row[0]}),))
        return len(rows)
