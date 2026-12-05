"""Read-only schedule technician order history, matched by NIK and active assignment."""
from flask import jsonify, request
from psycopg import sql
import postgres_store as store


def fetch_orders(technician_id, status='ALL', search='', page=1):
    with store.get_connection() as conn:
        with conn.cursor() as cur:
            schema=sql.Identifier(store._schema_name())
            cur.execute(sql.SQL('SELECT id,nik,full_name FROM {}.technicians WHERE id=%s').format(schema),(technician_id,))
            tech=cur.fetchone()
            if not tech:return None
            nik=store.normalize_nik(tech[1]);page=max(1,page);size=50
            base=sql.SQL('''WITH orders AS (
                SELECT co.canonical_order_id AS order_code,co.work_order_no AS wonum,
                    co.customer,co.sto,co.final_status AS status,co.re_at,co.ps_at,co.product,wo.id AS work_order_id,
                    CASE WHEN co.technician_nik=%s THEN 'NIK aktual' ELSE 'Assignment' END AS relation
                FROM {s}.reporting_canonical_orders co
                LEFT JOIN {s}.work_orders wo ON wo.order_key=co.work_order_no
                WHERE (%s<>'' AND trim(co.technician_nik)=%s) OR EXISTS (
                    SELECT 1 FROM {s}.work_order_assignments a WHERE a.work_order_id=wo.id AND a.active IS TRUE
                    AND (a.main_technician_id=%s OR a.partner_technician_id=%s))
                UNION ALL
                SELECT wo.order_code,wo.wonum,wo.customer_name,wo.sto2,coalesce(wo.kpro_status,'STARTWORK'),
                    wo.order_date,NULL::timestamp,wo.product,wo.id,'Assignment'
                FROM {s}.work_orders wo
                WHERE EXISTS(SELECT 1 FROM {s}.work_order_assignments a WHERE a.work_order_id=wo.id AND a.active IS TRUE
                    AND (a.main_technician_id=%s OR a.partner_technician_id=%s))
                AND NOT EXISTS(SELECT 1 FROM {s}.reporting_canonical_orders co WHERE co.work_order_no=wo.order_key)
            ) ''').format(s=schema)
            params=[nik,nik,nik,technician_id,technician_id,technician_id,technician_id]
            cur.execute(base+sql.SQL("SELECT count(*),count(*) FILTER(WHERE status='STARTWORK'),count(*) FILTER(WHERE status='COMPWORK') FROM orders"),params)
            total,startwork,ps=cur.fetchone()
            where=sql.SQL(' WHERE 1=1');extra=[]
            if status in {'STARTWORK','COMPWORK','OTHER'}:
                if status=='OTHER':where+=sql.SQL(" AND status NOT IN ('STARTWORK','COMPWORK')")
                else:where+=sql.SQL(' AND status=%s');extra.append(status)
            if search:
                where+=sql.SQL(" AND (order_code ILIKE %s OR wonum ILIKE %s OR customer ILIKE %s)")
                extra.extend(['%'+search+'%']*3)
            cur.execute(base+sql.SQL('SELECT count(*) FROM orders')+where,params+extra)
            filtered=cur.fetchone()[0]
            cur.execute(base+sql.SQL('SELECT * FROM orders')+where+sql.SQL(' ORDER BY coalesce(ps_at,re_at) DESC NULLS LAST,wonum LIMIT %s OFFSET %s'),params+extra+[size,(page-1)*size])
            rows=[dict(zip([d.name for d in cur.description],r)) for r in cur.fetchall()]
            for r in rows:
                r['relation']=r['relation'].replace('NIK aktual','NIK aktual')
                for key in ['re_at','ps_at']:r[key]=r[key].strftime('%d/%m/%Y %H:%M') if r[key] else '-'
            return dict(technician={'id':tech[0],'nik':nik,'name':tech[2]},rows=rows,total=total,startwork=startwork,ps=ps,filtered=filtered,page=page,page_size=size)


def progress_rows(rows):
    from datetime import datetime, date
    from zoneinfo import ZoneInfo
    from work_order_reporting import classify_order
    tz=ZoneInfo('Asia/Jakarta');now=datetime.now(tz)
    ids=[r['work_order_id'] for r in rows if r.get('work_order_id')]
    lookup={}
    if ids:
        with store.get_connection() as conn:
            cur=conn.execute(sql.SQL("""SELECT wo.*,a.id AS assignment_id,a.status AS assignment_status,
                a.priority,a.target_date,a.note AS assignment_note,a.updated_at AS status_updated_at,
                a.partner_technician_name,
                (SELECT u.status_label||coalesce(': '||nullif(u.note,''),'') FROM {s}.work_order_updates u
                    WHERE u.work_order_id=wo.id ORDER BY u.created_at DESC,u.id DESC LIMIT 1) AS latest_update
                FROM {s}.work_orders wo LEFT JOIN {s}.work_order_assignments a
                    ON a.id=wo.latest_assignment_id AND a.active IS TRUE WHERE wo.id=ANY(%s)
                """).format(s=sql.Identifier(store._schema_name())),(ids,))
            lookup={r['id']:r for r in [dict(zip([d.name for d in cur.description],v)) for v in cur.fetchall()]}
    def fmt(value):
        return value.astimezone(tz).strftime('%d/%m/%Y %H:%M') if isinstance(value,datetime) and value.tzinfo else value.strftime('%d/%m/%Y %H:%M') if isinstance(value,datetime) else value.strftime('%d/%m/%Y') if isinstance(value,date) else '-'
    for row in rows:
        order=lookup.get(row.get('work_order_id'),{})
        row['flag']=classify_order({**order,'product':row.get('product') or order.get('product')}) or 'PERLU VALIDASI'
        row['area']=order.get('area') or '-'
        row['date_created']=fmt(order.get('order_date')) if order.get('order_date') else row.get('re_at','-')
        manja=order.get('booking_date') or order.get('tgl_manja') or order.get('target_date')
        row['manja']=fmt(manja);row['manja_label']=''
        if isinstance(manja,(datetime,date)):
            day=manja.astimezone(tz).date() if isinstance(manja,datetime) and manja.tzinfo else manja.date() if isinstance(manja,datetime) else manja
            diff=(day-now.date()).days;row['manja_label']='H-' if diff<0 else 'HI' if diff==0 else 'H+'+str(diff)
        row['real_status']='PS' if row.get('status')=='COMPWORK' else order.get('assignment_status') or 'UNASSIGNED'
        row['priority']=order.get('priority') or 'NORMAL'
        row['partner']=order.get('partner_technician_name') or '-'
        row['latest_update']=order.get('latest_update') or order.get('assignment_note') or ''
        updated=order.get('status_updated_at');row['update_display']=fmt(updated);row['duration']='-'
        if isinstance(updated,datetime):
            updated=updated.replace(tzinfo=tz) if updated.tzinfo is None else updated.astimezone(tz)
            minutes=max(0,int((now-updated).total_seconds()/60));row['duration']=f'{minutes//60:02d}:{minutes%60:02d}'
    return rows


# Reuse the dispatch page's actual individual rows, rather than a second history query.
_WORKLOAD_CACHE = {}
from threading import Lock
_WORKLOAD_LOCK = Lock()

def fetch_workload(technician_id, target_date):
    from datetime import date
    from time import monotonic
    import web_app as web
    selected=date.fromisoformat(target_date)
    with store.get_connection() as conn:
        cur=conn.execute(sql.SQL('SELECT id,nik,full_name FROM {}.technicians WHERE id=%s').format(sql.Identifier(store._schema_name())),(technician_id,))
        person=cur.fetchone()
    if not person:return None
    with _WORKLOAD_LOCK:
        entry=_WORKLOAD_CACHE.get(target_date)
        if not entry or monotonic()-entry[0]>30:
            with web.app.test_request_context('/dispatch?date='+target_date):
                context=web.work_orders_page(_context_only=True)
            if context['data_warnings']:raise RuntimeError('Snapshot dispatch belum dapat dibaca')
            _WORKLOAD_CACHE.clear();_WORKLOAD_CACHE[target_date]=(monotonic(),context)
        else:context=entry[1]
    nik=store.normalize_nik(person[1]);groups=[g for section in context['individual_sections'] for g in section['technicians'] if nik and store.normalize_nik(g['nik'])==nik]
    rows=[row for group in groups for row in group['orders']]
    # Deduplicate the same order if an integration returned more than one section.
    unique={str(r.get('id') or r.get('canonical_order_id')):r for r in rows};rows=list(unique.values())
    active=[r for r in rows if not r.get('is_ps_order')];completed=[r for r in rows if r.get('is_ps_order')]
    serialized=[]
    for r in rows:
        serialized.append(dict(work_order_id=r.get('id'),wonum=r.get('wonum'),order_code=r.get('order_code') or r.get('sc_order'),
            customer=r.get('customer_name'),sto=r.get('sto2'),area=r.get('area'),product=r.get('product'),
            status=r.get('kpro_status'),flag=r.get('dispatch_category') or 'PERLU VALIDASI',date_created=r.get('order_date_display') or '-',
            manja=r.get('manja_display') or '-',manja_label=r.get('manja_label'),real_status=r.get('monitoring_status') or 'UNASSIGNED',
            update_display=r.get('update_display'),duration=r.get('duration_display'),priority=r.get('priority') or 'NORMAL',latest_update=r.get('kendala_note') or r.get('latest_update') or '',partner=r.get('partner_technician_name') or '-'))
    return dict(technician={'id':person[0],'nik':nik,'name':person[2]},rows=serialized,total=len(rows),startwork=len(active),ps=len(completed),
        filtered=len(rows),page=1,page_size=max(1,len(rows)),date=target_date,source='dispatch_individual',
        workload={'active':len(active),'kendala':sum(bool(r.get('is_kendala')) for r in active),
            'due':sum(r.get('manja_label') in {'H-','HI'} for r in active),'overdue':sum(r.get('manja_label')=='H-' for r in active),
            'idle':not active,'partners':sorted({str(r.get('partner_technician_name')) for r in active if r.get('partner_technician_name')})})


def register(app):
    @app.get('/api/jadwal/technician/<int:technician_id>/orders')
    def schedule_technician_orders(technician_id):
        try:
            page=max(1,min(int(request.args.get('page','1')),100000))
        except ValueError:return jsonify(ok=False,error='Halaman tidak valid'),400
        try:
            if request.args.get('view','workload')=='workload':
                from datetime import datetime
                from zoneinfo import ZoneInfo
                try:
                    selected=request.args.get('date') or datetime.now(ZoneInfo('Asia/Jakarta')).date().isoformat()
                    data=fetch_workload(technician_id,selected)
                except ValueError:return jsonify(ok=False,error='Tanggal tidak valid'),400
                if data is None:return jsonify(ok=False,error='Teknisi tidak ditemukan'),404
                return jsonify(ok=True,**data)
            data=fetch_orders(technician_id,request.args.get('status','ALL'),request.args.get('search','').strip()[:100],page)
            if data is None:return jsonify(ok=False,error='Teknisi tidak ditemukan'),404
            if request.args.get('view')=='progress':data['rows']=progress_rows(data['rows'])
            return jsonify(ok=True,**data)
        except Exception:
            app.logger.exception('Gagal membaca order teknisi jadwal %s',technician_id)
            return jsonify(ok=False,error='Order belum dapat dibaca. Silakan coba kembali.'),503
