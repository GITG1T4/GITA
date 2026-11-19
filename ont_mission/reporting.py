from collections import Counter
from datetime import datetime
import hashlib
import json
from .tsel import SA_BY_STO, TZ


def summary(rows, sa=None, sto=None, now=None):
    now=now or datetime.now(TZ)
    if sa and sa not in {'Palangkaraya','Muara Teweh'}: raise ValueError('INVALID_SA')
    if sto and sto not in SA_BY_STO: raise ValueError('INVALID_STO')
    if sa and sto and SA_BY_STO[sto]!=sa:raise ValueError('SA_STO_MISMATCH')
    rows=[r for r in rows if (not sa or SA_BY_STO.get(r['sto'])==sa) and (not sto or r['sto']==sto)]
    if any(r['status'] not in {'open','assign','kendala','complete','close'} for r in rows):
        raise ValueError('UNKNOWN_TACTICAL_STATUS')
    counts=Counter(r['status'] for r in rows)
    interested=[r for r in rows if r.get('result')=='Berminat' and not r.get('anomaly') and r['status'] in {'open','assign'}]
    scheduled=[r for r in interested if r.get('scheduled_at')]
    ready=[r for r in scheduled if r.get('confirmed') and r.get('technician')]
    freshness={}
    for area in ('Palangkaraya','Muara Teweh'):
        stamps=[r['source_updated_at'] for r in rows if SA_BY_STO.get(r['sto'])==area]
        # Oldest record age is not source-sync age. Label this as a business timestamp range.
        freshness[area]={'oldest_record_at':min(stamps).isoformat() if stamps else None,
                         'newest_record_at':max(stamps).isoformat() if stamps else None}
    revision=hashlib.sha256(json.dumps(sorted(rows,key=lambda r:r['no_internet']),sort_keys=True,default=str).encode()).hexdigest()
    return dict(total=len(rows),active=counts['open']+counts['assign'],handled=counts['kendala']+counts['complete']+counts['close'],
                success=counts['complete']+counts['close'],kendala=counts['kendala'],interested=len(interested),
                scheduled=len(scheduled),ready=len(ready),anomalies=sum(bool(r.get('anomaly')) for r in rows),
                freshness=freshness,revision=revision,generated_at=now.isoformat(),scope=sto or sa or 'Branch')


def report(data):
    # Aggregate only: no Internet numbers, contact, names, notes or serials.
    return '\n'.join(['ONT MISSION CONTROL · '+data['scope'],
        'Snapshot sementara · '+data['generated_at'],
        f"Total {data['total']} · Aktif {data['active']} · Ditangani {data['handled']}",
        f"Berhasil {data['success']} · Kendala {data['kendala']}",
        f"Berminat aktif {data['interested']} · Terjadwal {data['scheduled']} · Ready {data['ready']}",
        f"Anomali {data['anomalies']}",
        'Kesegaran sinkronisasi sumber: BELUM TERVERIFIKASI.',
        'ATBT: validasi kendala, konfirmasi pelanggan dan jadwal; QC tidak otomatis selesai.'])


def report_key(data, report_type='progress'):
    return '|'.join((data['generated_at'][:10],data['scope'],report_type,data['revision']))
