"""Shared PostgreSQL read model for all three panels. No Sheets writes or synthetic history."""
from .reporting import summary
from .tsel import SA_BY_STO
import json


def validate_scope(sa,sto):
    if sa and sto and SA_BY_STO.get(sto)!=sa:raise ValueError('SA_STO_MISMATCH')


def record_observation(repository,sa=None,sto=None):
    validate_scope(sa,sto)
    data=summary(repository.snapshot(),sa,sto)
    # Store real observation time, never infer past history from today's status.
    metrics={k:data[k] for k in ('total','active','handled','success','kendala','interested','scheduled','ready','anomalies')}
    with repository.transaction() as cur:
        cur.execute("""insert into bot_sa.ont_progress_history(scope,revision,observed_at,metrics)
            values(%s,%s,%s,%s::jsonb) on conflict do nothing""",(data['scope'],data['revision'],data['generated_at'],json.dumps(metrics)))
    return data


def history(repository,scope,limit=30):
    if scope not in {'Branch','Palangkaraya','Muara Teweh',*SA_BY_STO}:raise ValueError('INVALID_HISTORY_SCOPE')
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('HISTORY_LIMIT')
    with repository.transaction() as cur:
        cur.execute('select observed_at,metrics from bot_sa.ont_progress_history where scope=%s order by observed_at desc limit %s',(scope,limit))
        return [{'observed_at':r[0].isoformat(),'metrics':r[1]} for r in cur.fetchall()]


def update_manual(repository,no_internet,actor,*,expected_version,scheduled_at,technician,confirmed,note):
    """Explicit TL-only service, not a sync action; optimistic locking prevents lost edits."""
    if type(actor) is not int or actor<=0 or type(confirmed) is not bool:raise ValueError('MANUAL_ACTOR_REQUIRED')
    if len(technician or '')>200 or len(note or '')>2000:raise ValueError('MANUAL_FIELD_LIMIT')
    with repository.transaction() as cur:
        if expected_version==0:
            cur.execute("""insert into bot_sa.ont_dispatch(no_internet,scheduled_at,technician,confirmed,note)
                values(%s,%s,%s,%s,%s) on conflict do nothing returning version""",(no_internet,scheduled_at,technician,confirmed,note))
        else:
            cur.execute("""update bot_sa.ont_dispatch set scheduled_at=%s,technician=%s,confirmed=%s,note=%s,
                version=version+1,updated_at=now() where no_internet=%s and version=%s returning version""",
                (scheduled_at,technician,confirmed,note,no_internet,expected_version))
        row=cur.fetchone()
        if row is None:raise ValueError('MANUAL_VERSION_CONFLICT')
        cur.execute("insert into bot_sa.ont_audit_events(actor_id,action,metadata) values(%s,'TL_MANUAL_UPDATED',%s::jsonb)",
                    (actor,json.dumps({'version':row[0]})))
        return row[0]
