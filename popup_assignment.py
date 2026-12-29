import json
import re
from psycopg import sql

UNASSIGNED = 'Belum di-assign'
TECHNICIAN_TYPE_UNKNOWN = 'Belum terdata'
ALIGNED = 'Lurus'
REASSIGN_CANDIDATE = 'Potensi reassign'


def normalized_identity(value):
    return ' '.join(re.sub(r'[^A-Z0-9]+',' ',str(value or '').upper()).split())


def technician_alignment(row):
    source_nik=normalized_identity(row.get('source_technician_nik'))
    source_name=normalized_identity(row.get('source_technician'))
    assigned_niks={normalized_identity(nik) for nik in row.get('assigned_technician_niks') or []}-{''}
    assigned=row.get('technician') or UNASSIGNED
    assigned_names=set() if assigned==UNASSIGNED else {normalized_identity(name) for name in assigned.split(' / ')}-{''}
    if not (source_nik or source_name) or not (assigned_niks or assigned_names):return ''
    return ALIGNED if source_nik in assigned_niks or source_name in assigned_names else REASSIGN_CANDIDATE


def technician_type_label(schema, name_column, nik_column):
    return sql.SQL("""CASE WHEN nullif(trim(a.{name}),'') IS NOT NULL THEN coalesce((
        SELECT CASE upper(replace(trim(master.raw->>'JENIS TEKNISI'),' ','_'))
                   WHEN 'TEKNISI_TA' THEN 'Telkom Akses'
                   WHEN 'TEKNISI_FREELANCE' THEN 'Freelance'
                   WHEN 'TEKNISI_MITRA' THEN 'Mitra' END
        FROM {s}.tactical_master_rows master
        WHERE master.nik=trim(a.{nik})
        ORDER BY master.snapshot_date DESC LIMIT 1
    ),{unknown}) END""").format(
        s=sql.Identifier(schema),name=sql.Identifier(name_column),nik=sql.Identifier(nik_column),
        unknown=sql.Literal(TECHNICIAN_TYPE_UNKNOWN))


def assignment_join(schema, canonical, wonum):
    return sql.SQL("""
        LEFT JOIN LATERAL (
            WITH candidates AS (
                SELECT w.*,
                    (nullif(trim({wonum}),'') IS NOT NULL AND w.wonum=upper(trim({wonum}))) AS exact_match,
                    EXISTS(SELECT 1 FROM {s}.work_order_assignments own
                           WHERE own.id=w.latest_assignment_id AND own.active IS TRUE) AS has_active_team,
                    EXISTS(
                        SELECT 1 FROM {s}.reporting_canonical_orders identity
                        WHERE identity.canonical_order_id=upper(trim({canonical}))
                          AND identity.work_order_no=upper(trim({wonum}))
                          AND identity.raw_payload->'_related_work_orders' ? w.wonum
                          AND identity.raw_payload->'_related_work_orders' ? upper(trim({wonum}))
                          AND nullif(trim(w.service_no),'')=nullif(trim(identity.service_number),'')
                          AND NOT EXISTS (
                              SELECT 1 FROM {s}.work_orders exact_order
                              JOIN {s}.work_order_assignments exact_history ON exact_history.work_order_id=exact_order.id
                              WHERE exact_order.wonum=upper(trim({wonum}))
                          )
                    ) AS verified_alias
                FROM {s}.work_orders w
                WHERE (nullif(trim({wonum}),'') IS NOT NULL AND w.wonum=upper(trim({wonum})))
                   OR (nullif(trim({canonical}),'') IS NOT NULL AND upper(btrim(coalesce(w.order_code,'')))=upper(trim({canonical})))
            ), prioritized AS (
                SELECT candidates.*,CASE
                    WHEN exact_match AND has_active_team THEN 4
                    WHEN verified_alias AND has_active_team THEN 3
                    WHEN exact_match THEN 2 ELSE 1 END AS match_priority
                FROM candidates
            ), ranked AS (
                SELECT prioritized.*,max(match_priority) OVER() AS best_priority,
                    count(*) OVER(PARTITION BY match_priority) AS matches_at_priority
                FROM prioritized
            )
            SELECT w.id AS web_work_order_id, a.id AS web_assignment_id,
                   nullif(concat_ws(' / ',nullif(trim(a.main_technician_name),''),
                                           nullif(trim(a.partner_technician_name),'')),'') AS web_technician,
                   concat_ws(' / ',nullif(trim(a.main_technician_nik),''),
                                   nullif(trim(a.partner_technician_nik),'')) AS web_technician_nik,
                   array_remove(ARRAY[a.main_technician_nik,a.partner_technician_nik],NULL) AS web_technician_niks,
                   nullif(concat_ws(' / ',{main_type},{partner_type}),'') AS web_technician_type,
                   CASE WHEN a.id IS NOT NULL
                       THEN coalesce(nullif(a.status,''),'ASSIGNED') || coalesce(': ' || nullif(trim(latest.note),''),'')
                       WHEN history.status='RELEASED' THEN 'RELEASED'
                       ELSE 'UNASSIGNED' END AS web_field_status,
                   latest.created_at AS web_field_status_at
            FROM ranked w
            LEFT JOIN {s}.work_order_assignments a ON a.id=w.latest_assignment_id AND a.active IS TRUE
            LEFT JOIN LATERAL (
                SELECT h.status FROM {s}.work_order_assignments h
                WHERE h.work_order_id=w.id ORDER BY h.id DESC LIMIT 1
            ) history ON a.id IS NULL
            LEFT JOIN LATERAL (
                SELECT u.note,u.created_at FROM {s}.work_order_updates u
                WHERE u.assignment_id=a.id AND u.work_order_id=w.id
                ORDER BY u.created_at DESC,u.id DESC LIMIT 1
            ) latest ON TRUE
            WHERE w.match_priority=w.best_priority AND w.matches_at_priority=1
        ) web_team ON TRUE
    """).format(s=sql.Identifier(schema),canonical=canonical,wonum=wonum,
        main_type=technician_type_label(schema,'main_technician_name','main_technician_nik'),
        partner_type=technician_type_label(schema,'partner_technician_name','partner_technician_nik'))


def reporting_source(schema):
    return sql.SQL("""(SELECT co.*,coalesce(web_technician,{label}) AS assigned_technician,
        coalesce(web_technician_nik,'') AS assigned_technician_nik,
        coalesce(web_technician_niks,ARRAY[]::text[]) AS assigned_technician_niks,
        coalesce(web_technician_type,'') AS assigned_technician_type,
        web_work_order_id,web_assignment_id,coalesce(web_field_status,'UNASSIGNED') AS assigned_field_status,
        web_field_status_at AS assigned_field_status_at
        FROM {s}.reporting_canonical_orders co {team}) assignment_details""").format(
        label=sql.Literal(UNASSIGNED),s=sql.Identifier(schema),
        team=assignment_join(schema,sql.SQL('co.canonical_order_id'),sql.SQL('co.work_order_no')))


def attach_assignments(rows):
    import postgres_store as store
    if not rows:return rows
    for row in rows:
        row.setdefault('source_technician',row.get('technician') or '')
        row.setdefault('source_technician_nik',row.get('technician_nik') or '')
        row.update(technician=UNASSIGNED,technician_nik='',technician_type='',assigned_technician_niks=[],field_status='UNASSIGNED',field_status_at=None)
    targets=[dict(idx=i,canonical=str(r.get('order_no') or r.get('canonical_order_id') or ''),
                  wonum=str(r.get('work_order_no') or r.get('wonum') or '')) for i,r in enumerate(rows)]
    query=sql.SQL("""SELECT target.idx,web_work_order_id,web_assignment_id,web_technician,
        web_technician_nik,web_technician_niks,web_field_status,web_field_status_at,web_technician_type FROM jsonb_to_recordset(%s::jsonb)
        AS target(idx int,canonical text,wonum text) {team}""").format(
        team=assignment_join(store._schema_name(),sql.SQL('target.canonical'),sql.SQL('target.wonum')))
    with store._connect() as conn:
      with conn.cursor() as cur:
        cur.execute(query,(json.dumps(targets),))
        for idx,work_id,assignment_id,name,nik,niks,field_status,field_status_at,technician_type in cur.fetchall():
            rows[idx].update(technician=name or UNASSIGNED,technician_nik=nik or '',technician_type=technician_type or '',
                             assigned_technician_niks=niks or [],assignment_id=assignment_id,
                             field_status=field_status or 'UNASSIGNED',field_status_at=str(field_status_at) if field_status_at else None)
            if work_id:rows[idx]['work_order_id']=work_id
    for row in rows:row['technician_alignment']=technician_alignment(row)
    return rows
