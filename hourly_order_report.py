"""Compact hourly AO / non-AO STARTWORK reports; current SA assignments only."""
import asyncio
import re
from html import escape
from datetime import date, datetime, timezone, timedelta
from psycopg import sql

TZ=timezone(timedelta(hours=7))
HOURS=tuple(range(6,23))
REPORT_PREFIXES={'AO','MO','PDA','SC'}


def clean(value,limit=180):
    return re.sub(r'\s+',' ',str(value or '')).strip()[:limit]


def norm(value):return clean(value).upper().replace('—','-').replace('–','-')


def is_ao(row):
    return (norm(row.get('transaction_type'))=='NEW SALES'
            and norm(row.get('product'))=='INDIHOME'
            and norm(row.get('order_category'))=='AO - INDIHOME CREATE'
            and norm(row.get('crm_order_type'))=='CREATE')


def age(value,now):
    try:
        if isinstance(value,datetime):
            day=value.astimezone(TZ).date() if value.tzinfo else value.date()
        elif isinstance(value,date):day=value
        else:
            parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
            day=parsed.astimezone(TZ).date() if parsed.tzinfo else parsed.date()
        days=(now.astimezone(TZ).date()-day).days
        return days if days>=0 else None
    except (ValueError,TypeError):return None


def load_rows(store):
    from popup_assignment import assignment_join
    s=sql.Identifier(store._schema_name())
    query=sql.SQL('''WITH selected AS (
       SELECT * FROM {s}.reporting_canonical_orders
       WHERE final_status='STARTWORK'
         AND order_prefix IN ('AO','MO','PDA','SC')
         AND upper(replace(service_area,' ',''))='SAPALANGKARAYA')
       SELECT co.canonical_order_id,co.order_prefix,co.final_status,co.transaction_type,co.product,
          co.order_category,co.crm_order_type,co.sto,co.re_at,w.order_date AS wo_created_at,
          web_team.web_assignment_id AS assignment_id,
          a.main_technician_id,a.partner_technician_id,a.created_at AS assigned_at,
          a.main_technician_name,a.partner_technician_name,
          main_tech.telegram_username AS main_technician_username,
          main_tech.telegram_user_id AS main_technician_user_id,
          main_tech.telegram_chat_id AS main_technician_telegram_chat_id,
          main_tech.chat_id AS main_technician_chat_id,
          partner_tech.telegram_username AS partner_technician_username,
          partner_tech.telegram_user_id AS partner_technician_user_id,
          partner_tech.telegram_chat_id AS partner_technician_telegram_chat_id,
          partner_tech.chat_id AS partner_technician_chat_id,
          web_team.web_field_status AS field_status,
          web_team.web_field_status_at AS technician_update_at
       FROM selected co {team}
       LEFT JOIN {s}.work_orders w ON w.id=web_team.web_work_order_id
       LEFT JOIN {s}.work_order_assignments a ON a.id=web_team.web_assignment_id AND a.active IS TRUE
       LEFT JOIN {s}.technicians main_tech ON main_tech.id=a.main_technician_id AND main_tech.active IS TRUE
       LEFT JOIN {s}.technicians partner_tech ON partner_tech.id=a.partner_technician_id AND partner_tech.active IS TRUE
       ORDER BY co.canonical_order_id
    ''').format(s=s,team=assignment_join(store._schema_name(),sql.SQL('co.canonical_order_id'),sql.SQL('co.work_order_no')))
    with store._connect() as conn,conn.cursor() as cur:
        cur.execute('SET LOCAL statement_timeout=15000')
        cur.execute(query)
        result=[dict(zip([d.name for d in cur.description],r)) for r in cur.fetchall()]
    for r in result:
        # Keep timestamp types intact; do not cast a naive BIMA Date Created
        # through the database session timezone in a SQL coalesce.
        r['re_at']=r.pop('wo_created_at') or r['re_at']
        status,_,note=str(r.get('field_status') or '').partition(': ')
        r['technician_status']=status
        r['technician_note']=note
    return result


def has_field_update(row):
    # The popup's current assignment state is authoritative for every input channel.
    return norm(row.get('technician_status')) not in {'','ASSIGNED','ACCEPTED','REASSIGNED','UNASSIGNED','RELEASED'}


def technician_mention(row,role):
    """Resolve only the current master's Telegram identity, never by name."""
    prefix=role+'_technician_'
    username=clean(row.get(prefix+'username'),64).lstrip('@')
    if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{3,31}',username):
        return '@'+username
    label=clean(row.get(prefix+'name'),90) or 'Teknisi'
    for field in ('user_id','telegram_chat_id','chat_id'):
        uid=str(row.get(prefix+field) or '').strip()
        if re.fullmatch(r'[1-9][0-9]{0,15}',uid) and int(uid)<2**52:
            return f'<a href="tg://user?id={uid}">{escape(label)}</a>'
    return escape(label+' (Telegram belum terdaftar)')


def line(row,now):
    days=age(row.get('re_at'),now)
    umur=f'{days} hari' if days is not None else 'Umur belum tersedia'
    if not row.get('assignment_id'):
        name=status='Belum di-assign'
    else:
        people=[technician_mention(row,'main')]
        if any(row.get('partner_technician_'+key) for key in ('name','username','user_id')):
            people.append(technician_mention(row,'partner'))
        name=' / '.join(dict.fromkeys(people))
        status=clean(row.get('technician_status'),40) if has_field_update(row) else 'Teknisi belum Update'
        if has_field_update(row) and clean(row.get('technician_note')):
            status+=' — '+clean(row['technician_note'],180)
    return f"• {escape(clean(row['canonical_order_id'],128))} | {umur} | {name} | {escape(status)}"


def units(text):return len(text.encode('utf-16-le'))//2


def team_key(row):
    if not row.get('assignment_id'):return ('unassigned',)
    def identity(role):
        prefix=role+'_technician_'
        if row.get(prefix+'id'):return 'id:'+str(row[prefix+'id'])
        for field in ('user_id','username','name'):
            if clean(row.get(prefix+field)):return field+':'+clean(row[prefix+field]).casefold()
        return ''
    main,partner=identity('main'),identity('partner')
    return ('assigned',main or 'unknown:'+str(row['canonical_order_id']),partner)


def team_label(row):
    if not row.get('assignment_id'):return '⚪ BELUM DI-ASSIGN'
    people=[technician_mention(row,'main')]
    if any(row.get('partner_technician_'+key) for key in ('id','name','username','user_id')):
        people.append(technician_mention(row,'partner'))
    return '👷 '+' / '.join(dict.fromkeys(people))


def timestamp_label(value,now):
    try:
        dt=value if isinstance(value,datetime) else datetime.fromisoformat(str(value).replace('Z','+00:00'))
        dt=dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)
        minutes=int((now.astimezone(TZ)-dt).total_seconds()//60)
        if minutes<0:return 'Waktu belum valid'
        stamp=dt.strftime('%H:%M WIB' if dt.date()==now.astimezone(TZ).date() else '%d/%m %H:%M WIB')
        elapsed=f'{minutes} menit' if minutes<60 else f'{minutes//60} jam'+(f' {minutes%60} menit' if minutes%60 else '')
        return stamp+' · '+elapsed+' lalu'
    except (ValueError,TypeError):return 'Belum tersedia'


def order_block(row,now,last=False):
    days=age(row.get('re_at'),now)
    lines=[clean(row['canonical_order_id'],128)]
    if not is_ao(row):
        lines.append('Jenis  : '+(clean(row.get('order_category'),80) or 'Kategori belum tersedia'))
    lines.append('Umur   : '+(f'{days} hari' if days is not None else 'Belum tersedia'))
    if not row.get('assignment_id'):
        lines.append('Status : Belum di-assign')
    else:
        updated=has_field_update(row)
        status=clean(row.get('technician_status'),40) if updated else 'Teknisi belum Update'
        icon={'BLOCKED':'🔴','QUEUE':'🔴','REJECTED':'🔴','PROGRESS':'🔵','CONFIG':'🔵',
              'OTW':'🚗','ON_SITE':'📍','AHR_DONE':'✅','PS':'✅'}.get(status,'⏸')
        lines.append('Status : '+icon+' '+status)
        lines.append(('Update : ' if updated else 'Assign : ')+timestamp_label(row.get('technician_update_at') if updated else row.get('assigned_at'),now))
        if updated and clean(row.get('technician_note')):
            lines.append('Ket.   : '+clean(row['technician_note'],180))
    return '\n'.join(lines)


def build_reports(rows,now):
    unique={}
    for r in rows:
        if norm(r.get('final_status'))!='STARTWORK':continue
        if norm(r.get('order_prefix')) not in REPORT_PREFIXES:continue
        key=norm(r.get('canonical_order_id'))
        if not key:raise ValueError('Canonical order ID kosong.')
        unique.setdefault(key,r)
    result=[]
    for ao in (True,False):
        selected=[r for r in unique.values() if is_ao(r)==ao]
        groups={}
        for r in selected:
            category='AO — INDIHOME CREATE' if ao else clean(r.get('order_category'),80) or 'Kategori belum tersedia'
            groups.setdefault(clean(r.get('sto'),24) or 'Belum tersedia',[]).append(r)
        title='AO' if ao else 'NON-AO'
        header=f'📋 REKAP {title} — STARTWORK\n📅 {now.astimezone(TZ):%d/%m/%Y · %H:%M WIB}\nSA Palangkaraya · Total {len(selected)} WO\n'
        footer=f'\nTotal: {len(selected)} WO'
        header,footer=escape(header),escape(footer)
        body=''
        for sto,items in sorted(groups.items()):
            section=escape('\n📍 STO '+sto+'\n')
            teams={}
            for r in items:teams.setdefault(team_key(r),[]).append(r)
            for key,team in sorted(teams.items(),key=lambda pair:(pair[0][0]=='unassigned',team_label(pair[1][0]).casefold(),pair[0])):
                team.sort(key=lambda r:(age(r.get('re_at'),now) is None,-(age(r.get('re_at'),now) or 0),norm(r['canonical_order_id'])))
                heading='\n'+team_label(team[0])+f' · {len(team)} WO\n'
                content=[]
                for row in team:
                    detail=order_block(row,now)
                    proposed=content+[detail]
                    block=section+heading+'<pre>'+escape('\n────────────────────────────\n'.join(proposed))+'</pre>\n'
                    if units(header+block+footer)>3800:
                        if not content:raise ValueError('Detail order melampaui batas pesan.')
                        ready=section+heading+'<pre>'+escape('\n────────────────────────────\n'.join(content))+'</pre>\n'
                        if body and units(header+body+ready+footer)>3800:
                            result.append({'kind':title,'text':header+body+footer,'total':len(selected)});body=''
                        body+=ready
                        result.append({'kind':title,'text':header+body+footer,'total':len(selected)});body=''
                        heading='\n'+team_label(team[0])+f' · {len(team)} WO (lanjutan)\n'
                        content=[detail]
                    else:content=proposed
                block=section+heading+'<pre>'+escape('\n────────────────────────────\n'.join(content))+'</pre>\n'
                if body and units(header+body+block+footer)>3800:
                    result.append({'kind':title,'text':header+body+footer,'total':len(selected)});body=''
                if units(header+block+footer)>3800:raise ValueError('Detail order melampaui batas pesan.')
                body+=block
        result.append({'kind':title,'text':header+(body or '\nTidak ada WO STARTWORK sesuai filter.\n')+footer,'total':len(selected)})
    return result


def migrate(store):
    with store._connect() as conn,conn.cursor() as cur:
        cur.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.hourly_order_report_deliveries (
           slot timestamptz NOT NULL,chat_id text NOT NULL,state text NOT NULL,
           sent_count integer NOT NULL DEFAULT 0,message_ids jsonb NOT NULL DEFAULT '[]',
           updated_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(slot,chat_id))''').format(sql.Identifier(store._schema_name())))


def claim(store,slot,chat):
    with store._connect() as conn,conn.cursor() as cur:
        cur.execute(sql.SQL('''INSERT INTO {}.hourly_order_report_deliveries(slot,chat_id,state)
          VALUES(%s,%s,'SENDING') ON CONFLICT DO NOTHING RETURNING slot''').format(sql.Identifier(store._schema_name())),(slot,str(chat)))
        claimed=bool(cur.fetchone())
        cur.execute(sql.SQL("DELETE FROM {}.hourly_order_report_deliveries WHERE slot<now()-interval '14 days'").format(sql.Identifier(store._schema_name())))
        return claimed


def progress(store,slot,chat,ids,state):
    import json
    with store._connect() as conn,conn.cursor() as cur:
        cur.execute(sql.SQL('''UPDATE {}.hourly_order_report_deliveries SET state=%s,
           sent_count=%s,message_ids=%s::jsonb,updated_at=now() WHERE slot=%s AND chat_id=%s''').format(sql.Identifier(store._schema_name())),(state,len(ids),json.dumps(ids),slot,str(chat)))


async def send(client,store,chat_ids,*,now=None,thread_id=None):
    now=now or datetime.now(TZ)
    if now.astimezone(TZ).hour not in HOURS:return {'sent':0,'skipped_outside_hours':True}
    reports=build_reports(await asyncio.to_thread(load_rows,store),now)
    slot=now.astimezone(TZ).replace(minute=0,second=0,microsecond=0)
    count=0
    for chat in dict.fromkeys(str(c) for c in chat_ids if str(c).strip()):
        if not await asyncio.to_thread(claim,store,slot,chat):continue
        ids=[]
        try:
            for report in reports:
                options={'message_thread_id':int(thread_id)} if thread_id and int(thread_id)>1 else {}
                msg=await client.send_message(chat_id=chat,text=report['text'],parse_mode='HTML',**options)
                ids.append(msg.message_id);count+=1
                await asyncio.to_thread(progress,store,slot,chat,ids,'SENDING')
                await asyncio.sleep(1.1)
            await asyncio.to_thread(progress,store,slot,chat,ids,'SENT')
        except Exception:
            await asyncio.to_thread(progress,store,slot,chat,ids,'ERROR')
            raise
    totals={r['kind']:r['total'] for r in reports}
    return {'sent':count,'orders':sum(totals.values()),'parts':len(reports)}


async def scheduled(context):
    # Keep the existing progress-report target, formatter and schedule untouched.
    from bot_menu import api_module
    from attendance_control import BEST_CHAT,BEST_THREAD
    api=api_module()
    try:
        result=await send(context.bot,api.postgres_store,[BEST_CHAT],
                          now=datetime.now(TZ),thread_id=BEST_THREAD)
        api.logger.info('HOURLY_AO_NONAO_SENT orders=%s messages=%s',result.get('orders',0),result.get('sent',0))
    except Exception:
        api.logger.exception('HOURLY_AO_NONAO_FAILED')


def register_jobs(app,callback=None,tz=TZ):
    callback=callback or scheduled
    for hour in HOURS:
        from datetime import time
        app.job_queue.run_daily(callback,time=time(hour,0,tzinfo=tz),name=f'work_order_hourly_{hour:02d}00')
