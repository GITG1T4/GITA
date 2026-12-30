from collections import OrderedDict
from datetime import date, datetime, timedelta
from threading import Lock
from time import monotonic
from zoneinfo import ZoneInfo
from psycopg import sql
from work_order_reporting import VISIT_GROUP, VISIT_MARK_SQL

_cache = OrderedDict()
_lock = Lock()
TZ = ZoneInfo('Asia/Jakarta')
SERVICE_AREAS = ('SA PALANGKARAYA', 'SA MUARA TEWEH')
ORDER_TYPES = ('INDIHOME', 'INDIBIZ', 'ORBIT', 'MO', 'PDA', 'DISCONNECT', 'LAINNYA', 'PERLU VALIDASI')
SELECTABLE_TYPES = (*ORDER_TYPES, VISIT_GROUP)
SUMMARY_COLUMNS = ('day', 'sa', 'sto', 'flag', 'visit', 'morning', 'noon', 'afternoon', 'night', 'night_same', 'ps', 'kendala', 'entered', 'left')
BALANCE_COLUMNS = ('sa', 'sto', 'flag', 'visit', 'saldo', 'other')
CLOSED_SQL = sql.SQL("('COMPWORK','COMPLETE','CANCLWORK','WORKFAIL')")
CLOSED_AT_SQL = sql.SQL("(CASE WHEN final_status='COMPWORK' THEN ps_at ELSE status_at END)")
ORDER_TYPE_SQL = sql.SQL("""(CASE WHEN product IN ('ORBIT','INDIBIZ') THEN product
               WHEN order_prefix IN ('MO','PDA') THEN order_prefix
               WHEN order_prefix='AO' AND product='INDIHOME' THEN 'INDIHOME'
               WHEN coalesce(order_prefix,'')='' AND product='INDIHOME' AND upper(crm_order_type)='DISCONNECT' THEN 'DISCONNECT'
               WHEN coalesce(order_prefix,'')='' THEN 'LAINNYA'
               ELSE 'PERLU VALIDASI' END)""")


def visit_condition(schema):
    return sql.SQL("""coalesce(order_prefix='MO' AND work_order_no IN (SELECT wo.order_key FROM {schema}.work_orders wo
        LEFT JOIN {schema}.work_order_assignments a ON a.id=wo.latest_assignment_id AND a.active IS TRUE
        WHERE """ + VISIT_MARK_SQL + '),false)').format(schema=schema)


def validate_range(start, end, today=None):
    today = today or datetime.now(TZ).date()
    try:
        first = date.fromisoformat(start) if start else today.replace(day=1)
        last = date.fromisoformat(end) if end else today
    except (TypeError, ValueError):
        raise ValueError('Tanggal tidak valid. Gunakan YYYY-MM-DD.') from None
    if first > last:
        raise ValueError('Tanggal awal harus sebelum atau sama dengan tanggal akhir.')
    if last > today:
        raise ValueError('Tanggal akhir tidak boleh melewati hari ini.')
    if (last-first).days >= 366:
        raise ValueError('Pilih rentang maksimal 366 hari.')
    return first, last


def fetch_distribution(store, first, last):
    key = (first, last)
    with _lock:
        cached = _cache.get(key)
        if cached and monotonic()-cached[0] < 90:
            return cached[1]
        schema = sql.Identifier(store._schema_name())
        query = sql.SQL('''WITH events AS (
          SELECT re_at::date AS day, service_area, sto, {order_type} AS flag, {visit} AS visit,
            count(*) FILTER(WHERE extract(hour FROM re_at)<10)::int AS morning,
            count(*) FILTER(WHERE extract(hour FROM re_at)>=10 AND extract(hour FROM re_at)<15)::int AS noon,
            count(*) FILTER(WHERE extract(hour FROM re_at)>=15 AND extract(hour FROM re_at)<17)::int AS afternoon,
            count(*) FILTER(WHERE extract(hour FROM re_at)>=17)::int AS night,
            count(*) FILTER(WHERE extract(hour FROM re_at)>=17 AND final_status='COMPWORK' AND ps_at::date=re_at::date)::int AS night_same,
            0::int AS ps,
            count(*) FILTER(WHERE final_status IN ('WORKFAIL','CANCLWORK'))::int AS kendala,
            count(*) FILTER(WHERE final_status='STARTWORK' OR final_status IN {closed})::int AS entered,
            0::int AS left_count
          FROM {s}.reporting_canonical_orders
          WHERE re_at >= %s AND re_at < %s
            AND service_area IN ('SA PALANGKARAYA','SA MUARA TEWEH')
          GROUP BY 1,2,3,4,5
          UNION ALL
          SELECT ps_at::date, service_area, sto, {order_type}, {visit},
            0,0,0,0,0,count(*)::int,0,0,count(*)::int
          FROM {s}.reporting_canonical_orders
          WHERE ps_at >= %s AND ps_at < %s AND final_status='COMPWORK'
            AND service_area IN ('SA PALANGKARAYA','SA MUARA TEWEH')
          GROUP BY 1,2,3,4,5
          UNION ALL
          SELECT status_at::date, service_area, sto, {order_type}, {visit},
            0,0,0,0,0,0,0,0,count(*)::int
          FROM {s}.reporting_canonical_orders
          WHERE status_at >= %s AND status_at < %s AND final_status<>'COMPWORK' AND final_status IN {closed}
            AND service_area IN ('SA PALANGKARAYA','SA MUARA TEWEH')
          GROUP BY 1,2,3,4,5
        ) SELECT day::text,service_area,coalesce(nullif(sto,''),'BELUM MAPPING'),flag,visit,
          sum(morning)::int,sum(noon)::int,sum(afternoon)::int,sum(night)::int,
          sum(night_same)::int,sum(ps)::int,sum(kendala)::int,sum(entered)::int,sum(left_count)::int
        FROM events GROUP BY 1,2,3,4,5 ORDER BY 1,2,3,4,5''').format(s=schema, order_type=ORDER_TYPE_SQL, visit=visit_condition(schema), closed=CLOSED_SQL)
        balance_query = sql.SQL('''SELECT service_area,coalesce(nullif(sto,''),'BELUM MAPPING'),{order_type},{visit},
          count(*) FILTER(WHERE final_status='STARTWORK' OR final_status IN {closed})::int,
          count(*) FILTER(WHERE final_status<>'STARTWORK' AND final_status NOT IN {closed})::int
        FROM {s}.reporting_canonical_orders
        WHERE re_at < %s AND (final_status NOT IN {closed} OR {closed_at} >= %s)
          AND service_area IN ('SA PALANGKARAYA','SA MUARA TEWEH')
        GROUP BY 1,2,3,4 ORDER BY 1,2,3,4''').format(s=schema, order_type=ORDER_TYPE_SQL, visit=visit_condition(schema),
            closed=CLOSED_SQL, closed_at=CLOSED_AT_SQL)
        after_last = last+timedelta(days=1)
        with store.get_connection() as conn, conn.cursor() as cur:
            cur.execute('SET LOCAL statement_timeout=8000')
            cur.execute("SET LOCAL TIME ZONE 'Asia/Jakarta'")
            cur.execute(query, (first, after_last)*3)
            rows = [list(row) for row in cur.fetchall()]
            cur.execute(balance_query, (after_last, after_last))
            balances = [list(row) for row in cur.fetchall()]
        result = dict(start=first.isoformat(), end=last.isoformat(),
                      observed_at=datetime.now(TZ).isoformat(), columns=SUMMARY_COLUMNS, rows=rows,
                      balance_columns=BALANCE_COLUMNS, balances=balances)
        _cache[key] = (monotonic(), result)
        _cache.move_to_end(key)
        while len(_cache)>4:
            _cache.popitem(last=False)
        return result


def detail_conditions(first, last, metric, area='', sto='', flags=(), search='', schema='bot_sa'):
    after_last = last+timedelta(days=1)
    balances = {
        'SALDO': "(final_status='STARTWORK' OR (final_status IN {closed} AND {closed_at} >= %s))",
        'OPEN': '(final_status NOT IN {closed} OR {closed_at} >= %s)',
    }
    periods = {
        'RE': '', 'PS': '', 'MORNING': 'extract(hour FROM re_at)<10',
        'NOON': 'extract(hour FROM re_at)>=10 AND extract(hour FROM re_at)<15',
        'AFTERNOON': 'extract(hour FROM re_at)>=15 AND extract(hour FROM re_at)<17',
        'NIGHT': 'extract(hour FROM re_at)>=17',
        'KENDALA': "final_status IN ('WORKFAIL','CANCLWORK')",
        'NIGHT_NOT_SAME': "extract(hour FROM re_at)>=17 AND (final_status<>'COMPWORK' OR ps_at IS NULL OR ps_at::date<>re_at::date)",
    }
    if metric not in periods and metric not in balances:
        raise ValueError('Jenis rincian tidak valid.')
    if area and area not in SERVICE_AREAS:
        raise ValueError('Service Area tidak valid.')
    if any(flag not in SELECTABLE_TYPES for flag in flags):
        raise ValueError('Jenis order tidak valid.')
    column = 'ps_at' if metric=='PS' else 're_at'
    if metric in balances:
        clauses = [sql.SQL('re_at < %s'), sql.SQL(balances[metric]).format(closed=CLOSED_SQL, closed_at=CLOSED_AT_SQL)]
        params = [after_last, after_last]
    else:
        clauses = [sql.SQL(f'{column} >= %s AND {column} < %s')]
        params = [first, after_last]
    clauses.append(sql.SQL("service_area IN ('SA PALANGKARAYA','SA MUARA TEWEH')"))
    if metric=='PS':
        clauses.append(sql.SQL("final_status='COMPWORK'"))
    if periods.get(metric):
        clauses.append(sql.SQL(periods[metric]))
    if area:
        clauses.append(sql.SQL('service_area=%s'))
        params.append(area)
    if sto:
        clauses.append(sql.SQL("coalesce(nullif(sto,''),'BELUM MAPPING')=%s"))
        params.append(sto)
    if flags:
        choices = [sql.SQL('{}=ANY(%s)').format(ORDER_TYPE_SQL)]
        params.append([flag for flag in flags if flag!=VISIT_GROUP])
        if VISIT_GROUP in flags:
            choices.append(visit_condition(sql.Identifier(schema)))
        clauses.append(sql.SQL('({})').format(sql.SQL(' OR ').join(choices)))
    if search.strip():
        clauses.append(sql.SQL('(canonical_order_id ILIKE %s OR work_order_no ILIKE %s)'))
        term=search.strip()[:100].replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
        params.extend(['%'+term+'%']*2)
    return sql.SQL(' AND ').join(clauses),params,column


def fetch_details(store, first, last, metric, area='', sto='', flags=(), search='', page=1):
    from popup_assignment import assignment_join
    where,params,column=detail_conditions(first,last,metric,area,sto,flags,search,store._schema_name())
    page=max(1,min(int(page),2000));size=50;schema=sql.Identifier(store._schema_name())
    with store.get_connection() as conn,conn.cursor() as cur:
        cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        cur.execute('SET LOCAL statement_timeout=8000')
        cur.execute("SET LOCAL TIME ZONE 'Asia/Jakarta'")
        cur.execute(sql.SQL('SELECT count(*) FROM {}.reporting_canonical_orders WHERE {}').format(schema,where),params)
        total=cur.fetchone()[0]
        query=sql.SQL('''SELECT co.canonical_order_id,co.work_order_no,co.service_area,co.sto,
           coalesce(nullif(co.order_category,''),nullif(co.product,''),'Belum terdata') AS order_category,co.final_status,
           to_char(co.re_at,'DD/MM/YYYY HH24:MI') AS re_at,
           to_char(co.ps_at,'DD/MM/YYYY HH24:MI') AS ps_at,
           coalesce(web_team.web_technician,'Belum di-assign') AS technician,
           coalesce(web_team.web_field_status,'UNASSIGNED') AS field_status,
           web_team.web_work_order_id AS work_order_id
           FROM (SELECT * FROM {s}.reporting_canonical_orders WHERE {where}
                 ORDER BY {col} DESC,canonical_order_id LIMIT %s OFFSET %s) co {team}
           ORDER BY co.{col} DESC,co.canonical_order_id''').format(s=schema,where=where,
               col=sql.Identifier(column),team=assignment_join(store._schema_name(),sql.SQL('co.canonical_order_id'),sql.SQL('co.work_order_no')))
        cur.execute(query,[*params,size,(page-1)*size])
        rows=[dict(zip([d.name for d in cur.description],row)) for row in cur.fetchall()]
    return dict(rows=rows,total=total,page=page,per_page=size,observed_at=datetime.now(TZ).isoformat())
