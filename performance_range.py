from datetime import date
import calendar
import postgres_store as store

def working_days(start, end):
    if start == end: return 1.0
    total = 0.0
    cursor = start
    while cursor <= end:
        last = date(cursor.year, cursor.month, calendar.monthrange(cursor.year, cursor.month)[1])
        stop = min(last, end)
        total += 22 * ((stop - cursor).days + 1) / last.day
        if stop == end: break
        cursor = date(last.year + (last.month == 12), 1 if last.month == 12 else last.month + 1, 1)
    return max(1.0, total)

def fetch_details(start, end, nik, filters):
    sql = store.sql
    if not store.is_read_enabled(): raise RuntimeError('PostgreSQL belum aktif')
    conditions = [sql.SQL("final_status = 'COMPWORK' and ps_at::date between %s and %s and technician_nik = %s")]
    params = [start, end, nik]
    for column, name in [('transaction_type','transaction'),('product','product'),('order_category','order_category'),('crm_order_type','crm_order_type')]:
        values = [str(v).strip().upper() for v in filters.get(name, []) if str(v).strip().upper() not in {'ALL','SEMUA',''}]
        if values:
            field = sql.Identifier(column)
            clause = sql.SQL("upper({}) = any(%s)").format(field)
            if column == 'transaction_type': clause = sql.SQL("(coalesce({}, '') = '' or {})").format(field, clause)
            conditions.append(clause);params.append(values)
    with store._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("select distinct canonical_order_id as order_id, work_order_no, order_prefix, ps_at, service_area, sto, product from {}.reporting_canonical_orders where {} order by ps_at desc, order_id").format(sql.Identifier(store._schema_name()),sql.SQL(' and ').join(conditions)),params)
            columns = [d.name for d in cur.description]
            rows = [dict(zip(columns,row)) for row in cur.fetchall()]
    for row in rows:
        if row.get('ps_at'):row['ps_at']=row['ps_at'].isoformat()
    return {'rows':rows,'total':len(rows)}
