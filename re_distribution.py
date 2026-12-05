"""Bounded aggregate-only RE trend queries; never returns customer/order details."""
from collections import OrderedDict
from datetime import date, datetime, timedelta
from threading import Lock
from time import monotonic
from zoneinfo import ZoneInfo
from psycopg import sql

_cache = OrderedDict()
_lock = Lock()
TZ = ZoneInfo('Asia/Jakarta')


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
        # Half-open timestamp bounds preserve the existing timestamp indexes.
        query = sql.SQL('''WITH events AS (
          SELECT re_at::date AS day, service_area, sto, order_prefix, product,
            count(*) FILTER(WHERE extract(hour FROM re_at)<10)::int AS morning,
            count(*) FILTER(WHERE extract(hour FROM re_at)>=10 AND extract(hour FROM re_at)<15)::int AS noon,
            count(*) FILTER(WHERE extract(hour FROM re_at)>=15 AND extract(hour FROM re_at)<17)::int AS afternoon,
            count(*) FILTER(WHERE extract(hour FROM re_at)>=17)::int AS night,
            count(*) FILTER(WHERE extract(hour FROM re_at)>=17 AND final_status='COMPWORK' AND ps_at::date=re_at::date)::int AS night_same,
            0::int AS ps,
            count(*) FILTER(WHERE final_status IN ('WORKFAIL','CANCLWORK'))::int AS kendala
          FROM {s}.reporting_canonical_orders
          WHERE re_at >= %s AND re_at < %s
            AND service_area IN ('SA PALANGKARAYA','SA MUARA TEWEH')
            AND order_prefix IN ('AO','MO','PDA','SC')
          GROUP BY 1,2,3,4,5
          UNION ALL
          SELECT ps_at::date, service_area, sto, order_prefix, product,
            0,0,0,0,0,count(*)::int,0
          FROM {s}.reporting_canonical_orders
          WHERE ps_at >= %s AND ps_at < %s AND final_status='COMPWORK'
            AND service_area IN ('SA PALANGKARAYA','SA MUARA TEWEH')
            AND order_prefix IN ('AO','MO','PDA','SC')
          GROUP BY 1,2,3,4,5
        ) SELECT day::text,service_area,coalesce(sto,'BELUM MAPPING'),
          CASE WHEN product IN ('ORBIT','INDIBIZ') THEN product
               WHEN order_prefix IN ('MO','PDA') THEN order_prefix
               WHEN order_prefix='AO' AND product='INDIHOME' THEN 'INDIHOME'
               ELSE 'PERLU VALIDASI' END AS flag,
          sum(morning)::int,sum(noon)::int,sum(afternoon)::int,sum(night)::int,
          sum(night_same)::int,sum(ps)::int,sum(kendala)::int
        FROM events GROUP BY 1,2,3,4 ORDER BY 1,2,3,4''').format(s=schema)
        with store.get_connection() as conn, conn.cursor() as cur:
            cur.execute('SET LOCAL statement_timeout=8000')
            cur.execute("SET LOCAL TIME ZONE 'Asia/Jakarta'")
            cur.execute(query, (first, last+timedelta(days=1), first, last+timedelta(days=1)))
            rows = [dict(zip(('day','sa','sto','flag','morning','noon','afternoon','night','night_same','ps','kendala'), row)) for row in cur.fetchall()]
        result = dict(start=first.isoformat(), end=last.isoformat(),
                      observed_at=datetime.now(TZ).isoformat(), rows=rows)
        _cache[key] = (monotonic(), result)
        _cache.move_to_end(key)
        while len(_cache)>4:
            _cache.popitem(last=False)
        return result


def detail_conditions(first, last, metric, area='', sto='', flag='', search=''):
    periods = {
        'RE': '', 'PS': '', 'MORNING': 'extract(hour FROM re_at)<10',
        'NOON': 'extract(hour FROM re_at)>=10 AND extract(hour FROM re_at)<15',
        'AFTERNOON': 'extract(hour FROM re_at)>=15 AND extract(hour FROM re_at)<17',
        'NIGHT': 'extract(hour FROM re_at)>=17',
        'KENDALA': "final_status IN ('WORKFAIL','CANCLWORK')",
        'NIGHT_NOT_SAME': "extract(hour FROM re_at)>=17 AND (final_status<>'COMPWORK' OR ps_at IS NULL OR ps_at::date<>re_at::date)",
    }
    if metric not in periods:
        raise ValueError('Jenis rincian tidak valid.')
    if area not in ('', 'SA PALANGKARAYA', 'SA MUARA TEWEH'):
        raise ValueError('Service Area tidak valid.')
    if flag not in ('', 'INDIHOME', 'INDIBIZ', 'ORBIT', 'MO', 'PDA', 'PERLU VALIDASI'):
        raise ValueError('Flagging tidak valid.')
    column = 'ps_at' if metric=='PS' else 're_at'
    clauses = [sql.SQL(f'{column} >= %s AND {column} < %s'),
               sql.SQL("service_area IN ('SA PALANGKARAYA','SA MUARA TEWEH')"),
               sql.SQL("order_prefix IN ('AO','MO','PDA','SC')")]
    params = [first, last+timedelta(days=1)]
    if metric=='PS':
        clauses.append(sql.SQL("final_status='COMPWORK'"))
    if periods[metric]:
        clauses.append(sql.SQL(periods[metric]))
    for name,value in [('service_area',area),('sto',sto)]:
        if value:
            clauses.append(sql.SQL('{}=%s').format(sql.Identifier(name)));params.append(value)
    if flag:
        clauses.append(sql.SQL("""(CASE WHEN product IN ('ORBIT','INDIBIZ') THEN product
            WHEN order_prefix IN ('MO','PDA') THEN order_prefix
            WHEN order_prefix='AO' AND product='INDIHOME' THEN 'INDIHOME'
            ELSE 'PERLU VALIDASI' END)=%s"""));params.append(flag)
    if search.strip():
        clauses.append(sql.SQL('(canonical_order_id ILIKE %s OR work_order_no ILIKE %s)'))
        # Treat typed %/_ as literal characters, not wildcards.
        term=search.strip()[:100].replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
        params.extend(['%'+term+'%']*2)
    return sql.SQL(' AND ').join(clauses),params,column


def fetch_details(store, first, last, metric, area='', sto='', flag='', search='', page=1):
    from popup_assignment import assignment_join
    where,params,column=detail_conditions(first,last,metric,area,sto,flag,search)
    page=max(1,min(int(page),2000));size=50;schema=sql.Identifier(store._schema_name())
    with store.get_connection() as conn,conn.cursor() as cur:
        cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        cur.execute('SET LOCAL statement_timeout=8000')
        cur.execute("SET LOCAL TIME ZONE 'Asia/Jakarta'")
        cur.execute(sql.SQL('SELECT count(*) FROM {}.reporting_canonical_orders WHERE {}').format(schema,where),params)
        total=cur.fetchone()[0]
        query=sql.SQL('''SELECT co.canonical_order_id,co.work_order_no,co.service_area,co.sto,co.order_category,co.final_status,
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
