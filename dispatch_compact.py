"""Presentation data for compact dispatch, without changing assignment ownership."""
def enrich_sections(sections, technicians, schedules, day, service_areas=(), stos=(), include_idle=True):
    def nik(value):
        return str(value or '').strip()
    profiles = {nik(t.get('nik')): t for t in technicians if nik(t.get('nik'))}
    latest = {}
    for row in schedules:
        if str(row.get('schedule_date'))[:10] != day.isoformat():
            continue
        key = nik(row.get('nik'))
        version = (str(row.get('input_timestamp') or row.get('updated_at') or ''), int(row.get('id') or 0))
        if key not in latest or version > latest[key][0]:
            latest[key] = (version, str(row.get('status') or '').strip().upper())
    labels = {'M': 'MASUK', 'H': 'MASUK', 'HADIR': 'MASUK', 'PRESENT': 'MASUK',
              'L': 'LIBUR', 'OFF': 'LIBUR', 'I': 'IZIN', 'S': 'SAKIT', 'C': 'CUTI', 'A': 'TANPA KETERANGAN'}
    for section in sections:
        sa = section['service_area']
        if service_areas and sa not in service_areas:
            section['technicians'] = []
            continue
        groups = section['technicians']
        if include_idle:
            existing = {nik(g.get('nik')) for g in groups}
            for key, t in profiles.items():
                area = str(t.get('service_area') or '').upper().strip()
                if area.replace(' ', '') in {'SAMUARATEWEH', 'SAMUARATAWEH'}:
                    area = 'SA MUARA TEWEH'
                sto = str(t.get('sto') or '').strip()
                if key in existing or area != sa or (stos and sto not in stos):
                    continue
                groups.append(dict(nik=key, name=t.get('full_name') or key, orders=[], ps=0,
                                   active_count=0, partner_names=[]))
        for group in groups:
            key = nik(group.get('nik'))
            profile = profiles.get(key, {})
            code = latest.get(key, (None, ''))[1]
            group['schedule'] = labels.get(code, code or 'BELUM ADA JADWAL')
            orders = group.get('orders', [])
            active = [r for r in orders if not r.get('is_ps_order')]
            from collections import Counter
            from work_order_reporting import classify_order, CATEGORIES
            counts = Counter(classify_order(r) for r in active)
            group['order_types'] = [{'label':category,'count':counts[category]} for category in CATEGORIES if counts[category]]
            group['sto'] = profile.get('sto') or next((r.get('sto2') for r in orders if r.get('sto2')), '—')
            group['in_progress'] = sum(str(r.get('assignment_status') or '').upper() in {'PROGRESS','OTW','ON_SITE','CONFIG'} for r in active)
            group['blocked'] = sum(bool(r.get('is_kendala')) for r in active)
            group['no_update'] = sum(str(r.get('assignment_status') or '').upper() in {'ASSIGNED','ACCEPTED','REASSIGNED'} for r in active)
        groups.sort(key=lambda g: (-g.get('active_count', 0), -g.get('ps', 0), g['name']))
    return sections


def scheduled_kpis(technicians, schedules, day, active_rows, ps_rows, service_areas=(), stos=()):
    """Roster-scoped actual workload, including partner WO; PS belongs to actual NIK."""
    latest = {}
    for row in schedules:
        if str(row.get('schedule_date'))[:10] != day.isoformat():
            continue
        key=str(row.get('nik') or '').strip()
        version=(str(row.get('input_timestamp') or row.get('updated_at') or ''),int(row.get('id') or 0))
        if key not in latest or version>latest[key][0]:
            latest[key]=(version,str(row.get('status') or '').strip().upper())
    workload={};completed={};active_details={};ps_details={}
    def detail(row,role):
        return dict(id=row.get('id'),order=row.get('order_code') or row.get('canonical_order_id') or row.get('wonum') or row.get('id'),
                    wonum=row.get('wonum') or '',sto=row.get('sto2') or row.get('sto') or '',role=role,
                    status=row.get('assignment_status') or 'UNASSIGNED',final_status=row.get('kpro_status') or '',
                    note=row.get('latest_update') or '',updated=str(row.get('status_updated_at') or row.get('assigned_at') or ''))
    for row in active_rows:
        if not row.get('assignment_id') or str(row.get('assignment_status') or '').upper() in {'UNASSIGNED','RELEASED'}:
            continue
        identity=str(row.get('canonical_order_id') or row.get('wonum') or row.get('id'))
        for role in ('main','partner'):
            nik=str(row.get(role+'_technician_nik') or '').strip()
            if nik:
                workload.setdefault(nik,set()).add(identity)
                active_details.setdefault(nik,{}).setdefault(identity,detail(row,'Utama' if role=='main' else 'Pendamping'))
    for row in ps_rows:
        nik=str(row.get('canonical_technician_nik') or '').strip()
        if nik:
            identity=str(row.get('canonical_order_id') or row.get('wonum') or row.get('id'))
            completed.setdefault(nik,set()).add(identity)
            ps_details.setdefault(nik,{}).setdefault(identity,detail(row,'NIK PS aktual'))
    people={}
    for tech in technicians:
        nik=str(tech.get('nik') or '').strip()
        if not nik or latest.get(nik,(None,''))[1] not in {'M','MASUK','H','HADIR','PRESENT'}:
            continue
        area=str(tech.get('service_area') or '').strip().upper()
        if area.replace(' ','') in {'MUARATEWEH','MUARATAWEH','SAMUARATEWEH','SAMUARATAWEH'}:area='SA MUARA TEWEH'
        elif area.replace(' ','') in {'PALANGKARAYA','SAPALANGKARAYA'}:area='SA PALANGKARAYA'
        sto=str(tech.get('sto') or '').strip()
        if area not in {'SA PALANGKARAYA','SA MUARA TEWEH'} or (service_areas and area not in service_areas) or (stos and sto not in stos):
            continue
        people[nik]=dict(nik=nik,name=tech.get('full_name') or nik,service_area=area,sto=sto,
                         active_count=len(workload.get(nik,set())),ps=len(completed.get(nik,set())),schedule='MASUK',
                         active_orders=list(active_details.get(nik,{}).values()),ps_orders=list(ps_details.get(nik,{}).values()))
    rows=sorted(people.values(),key=lambda r:(r['service_area'],r['sto'],r['name']))
    return dict(available=True,date=day.isoformat(),scheduled=len(rows),
                no_wo=[r for r in rows if r['active_count']==0],no_ps=[r for r in rows if r['ps']==0])
