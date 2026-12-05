from datetime import datetime, date
from collections import Counter

def day(value):
    return value.date() if isinstance(value, datetime) else value if isinstance(value, date) else None

def enrich_saldo(report):
    target = day(report['date'])
    counts = Counter()
    for rec in report.get('saldo_wo_records', []):
        sa, sto, area = rec.get('service_area') or '-', rec.get('sto') or 'UNKNOWN', rec.get('area') or '-'
        re = day(rec.get('re_at')); manja = day(rec.get('schedule_at'))
        re_key = 're_old' if re and re < target else 're_today' if re == target else 're_unknown'
        manja_key = 'manja_future' if manja and manja > target else 'manja_missing' if not manja else None
        for key in [re_key,manja_key]:
            if key: counts[(sa,sto,area,key)] += 1
    keys = ['re_old','re_today','re_unknown','manja_future','manja_missing']
    for row in report.get('saldo_area_rows', []):
        for key in keys:row[key] = counts[(row['service_area'],row['sto'],row['area'],key)]
    for section in report.get('saldo_area_sections', []):
        for group in section['sto_groups']:
            for key in keys:group[key] = sum(r.get(key,0) for r in group['rows'])
        for key in keys:section[key] = sum(r.get(key,0) for r in section['rows'])
    order = {'SA PALANGKARAYA':0,'SA MUARA TEWEH':1}
    report['saldo_area_sections'].sort(key=lambda s:(order.get(s['service_area'],2),s['service_area']))
    for key in keys:report['saldo_mapping_audit'][key] = sum(r.get(key,0) for r in report.get('saldo_area_rows', []))
    return report

def attach_work_order_ids(rows):
    from popup_assignment import attach_assignments
    return attach_assignments(rows)
