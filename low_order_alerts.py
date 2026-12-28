import asyncio
import json
import logging
import os
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from html import escape
from collections import defaultdict
import postgres_store as store

TZ=ZoneInfo('Asia/Jakarta')
CHAT_ID=-1003936924358
THREAD_ID=193
STATE_PATH=Path(__file__).resolve().parent/'run'/'low_order_alert_state.json'
CHECK_INTERVAL_MINUTES=30
LOCK=asyncio.Lock()
logger=logging.getLogger(__name__)


def in_window(now):
    return 7 <= now.hour < 18 or now.hour==18 and now.minute==0


def already_checked(state,now):
    if not state.get('checked_at'):return False
    previous=datetime.fromisoformat(state['checked_at']).astimezone(TZ)
    slot=lambda moment:(moment.date(),moment.hour,moment.minute//CHECK_INTERVAL_MINUTES)
    return slot(previous)==slot(now)


def build_snapshot(day,technicians,schedules,orders,ps_rows):
    latest={}
    for row in schedules:
        if str(row.get('schedule_date'))[:10]!=day.isoformat():continue
        nik=store.normalize_nik(row.get('nik'))
        version=lambda r:(str(r.get('updated_at') or r.get('input_timestamp') or ''),int(r.get('id') or 0))
        if nik and (nik not in latest or version(row)>version(latest[nik])):latest[nik]=row
    counts=defaultdict(set);blocked=defaultdict(set)
    for row in orders:
        if str(row.get('kpro_status') or '').upper()!='STARTWORK':continue
        if str(row.get('assignment_status') or 'UNASSIGNED').upper()=='UNASSIGNED':continue
        identity=str(row.get('canonical_order_id') or row.get('order_key') or row.get('wonum') or row.get('id') or '')
        if not identity:raise ValueError('WO aktif tanpa identitas')
        for nik in {store.normalize_nik(row.get('main_technician_nik')),store.normalize_nik(row.get('partner_technician_nik'))}-{''}:
            counts[nik].add(identity)
            if str(row.get('assignment_status') or '').upper() in {'BLOCKED','QUEUE','REJECTED'}:blocked[nik].add(identity)
    ps=defaultdict(int)
    for row in ps_rows:ps[store.normalize_nik(row.get('technician_nik'))]+=int(row.get('ps') or 0)
    result=[]
    for tech in technicians:
        nik=store.normalize_nik(tech.get('nik'))
        if not nik or tech.get('active') is False or tech.get('archived_at'):continue
        scheduled=latest.get(nik,{})
        if str(scheduled.get('status') or '').strip().upper() not in {'M','MASUK','H','HADIR','PRESENT'}:continue
        result.append(dict(nik=nik,name=tech.get('full_name') or nik,sto=tech.get('sto') or scheduled.get('sto') or '-',
            username=str(tech.get('telegram_username') or '').lstrip('@'),active=len(counts[nik]),blocked=len(blocked[nik]),ps=ps[nik]))
    return sorted(result,key=lambda r:(r['active'],r['sto'],r['name'],r['nik']))


def load_snapshot(day):
    if not store.is_read_enabled():raise RuntimeError('Database belum tersedia; alert tidak dihitung sebagai nol')
    return build_snapshot(day,store.fetch_active_technicians(),store.fetch_jadwal_kehadiran_for_month(day.year,day.month),
        store.fetch_work_orders(limit=None)['rows'],store.fetch_work_order_ps_by_technician(day))


def choose(rows,state,now):
    previous=state.get('levels',{}) if state.get('date')==now.date().isoformat() else {}
    hourly=now.minute<5 and (state.get('date')!=now.date().isoformat() or state.get('last_hour')!=now.hour)
    eligible=[r for r in rows if r['active']<=1]
    new=[r for r in eligible if str(r['nik']) not in previous or int(previous[str(r['nik'])])>=2 or int(previous[str(r['nik'])])==1 and r['active']==0]
    return (eligible if hourly else new),hourly


def pages(rows,now,hourly):
    title='📋 Rekap Teknisi Siap Tambahan WO' if hourly else '⚠️ Teknisi Siap Tambahan WO'
    header='<b>'+title+'</b>\n'+now.strftime('%d/%m/%Y · %H:%M WIB')+'\nHanya jadwal MASUK hari H · WO utama/partner\n\n'
    chunks=[];text=header
    for row in rows:
        name='@'+escape(row['username']) if row['username'] else escape(row['name'])
        line=('🔴 ' if row['active']==0 else '🟡 ')+name+' · '+escape(str(row['sto']))+'\n'
        line+='<b>'+str(row['active'])+' WO aktif</b> · '+str(row['ps'])+' PS hari ini'
        if row['blocked']:line+=' · '+str(row['blocked'])+' kendala'
        line+='\n\n'
        if len(text)+len(line)>3700:chunks.append(text.rstrip());text=header
        text+=line
    if text!=header:chunks.append(text.rstrip())
    return chunks


def read_state():
    if not STATE_PATH.exists():return {}
    return json.loads(STATE_PATH.read_text(encoding='utf-8'))


def write_state(data):
    STATE_PATH.parent.mkdir(parents=True,exist_ok=True)
    temp=STATE_PATH.with_suffix('.tmp')
    temp.write_text(json.dumps(data),encoding='utf-8');os.replace(temp,STATE_PATH)


async def tick(context,now=None):
    now=(now or datetime.now(TZ)).astimezone(TZ)
    if not in_window(now) or LOCK.locked():return
    async with LOCK:
        try:
            state=await asyncio.to_thread(read_state)
            if already_checked(state,now):return
            rows=await asyncio.to_thread(load_snapshot,now.date())
            selected,hourly=choose(rows,state,now)
            for text in pages(selected,now,hourly):
                await context.bot.send_message(chat_id=CHAT_ID,message_thread_id=THREAD_ID,text=text,parse_mode='HTML',disable_web_page_preview=True)
            last_hour=now.hour if hourly else state.get('last_hour') if state.get('date')==now.date().isoformat() else None
            await asyncio.to_thread(write_state,{'date':now.date().isoformat(),'levels':{str(r['nik']):r['active'] for r in rows},'last_hour':last_hour,'checked_at':now.isoformat()})
            logger.info('Low-order alert checked scheduled=%s eligible=%s sent=%s hourly=%s',len(rows),sum(r['active']<=1 for r in rows),len(selected),hourly)
        except Exception:
            logger.exception('Low-order alert gagal; status sebelumnya dipertahankan')
