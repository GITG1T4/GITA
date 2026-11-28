"""Key-based DATA BRANCH projection for the native dashboards. OFF; gateway injected.

Never writes dashboards, calling sheets, history sheets, or manual ALOKASI TL fields.
Missing source IDs are retained, never deleted or implicitly closed. No PII logging.
"""
import hashlib,json
from .tsel import SA_BY_STO,number


def digest(rows):return hashlib.sha256(json.dumps(rows,sort_keys=True,default=str).encode()).hexdigest()


def plan(current_rows,snapshot,*,grid_rows=5005):
    positions={};last=5
    for row,values in enumerate(current_rows,6):
        if any(v not in ('',None) for v in values):last=row
        if not values or not values[0]:continue
        key=number(values[0])
        if key in positions:raise ValueError('DUPLICATE_EXISTING_SHEET_KEY')
        positions[key]=(row,values)
    changes=[];seen=set()
    for record in snapshot:
        key=number(record['no_internet']);sto=record['sto'];status=record['status']
        if key in seen or sto not in SA_BY_STO or status not in {'open','assign','kendala','complete','close'}:
            raise ValueError('INVALID_PROJECTION_SOURCE')
        seen.add(key);values=[key,SA_BY_STO[sto],sto,status]
        if key in positions:
            row,old=positions[key]
            if any(isinstance(v,str) and v.startswith('=') for v in old):raise ValueError('FORMULA_SOURCE_REQUIRES_REVIEW')
        else:
            last+=1;row=last;old=[]
        if row>grid_rows:raise ValueError('PROJECTION_GRID_CAPACITY')
        if list(old)!=values:changes.append({'row':row,'expected':old,'values':values})
    return {'sheet':'DATA BRANCH','first_column':1,'last_column':4,'source_digest':digest(current_rows),
            'changes':changes,'retained_missing':len(set(positions)-seen)}


def apply(gateway,projection,*,enabled=False,access_reviewed=False,backup_receipt=None):
    if not enabled:return {'state':'DISABLED'}
    if not access_reviewed or not backup_receipt:raise ValueError('RESTRICTED_ACCESS_AND_BACKUP_REQUIRED')
    if projection['sheet']!='DATA BRANCH' or (projection['first_column'],projection['last_column'])!=(1,4):
        raise ValueError('PROJECTION_RANGE_FORBIDDEN')
    if any(set(c)!={'row','expected','values'} or len(c['values'])!=4 or c['row']<6 for c in projection['changes']):
        raise ValueError('PROJECTION_SHAPE')
    before=gateway.read_branch()
    if digest(before)!=projection['source_digest']:raise ValueError('SHEET_CHANGED_SINCE_PLAN')
    for change in projection['changes']:
        key,area,sto,status=change['values']
        if (number(key)!=key or SA_BY_STO.get(sto)!=area or status not in {'open','assign','kendala','complete','close'}
            or (change['expected'] and str(change['expected'][0])!=key)):
            raise ValueError('PROJECTION_VALUE_FORBIDDEN')
        current=before[change['row']-6] if change['row']-6<len(before) else []
        if current!=change['expected']:raise ValueError('PROJECTION_EXPECTED_ROW_MISMATCH')
    manual=gateway.manual_fingerprint()
    # Gateway must issue one bounded atomic batch for DATA BRANCH A:D only.
    gateway.apply_branch_changes(projection['changes'])
    after=gateway.read_branch()
    for change in projection['changes']:
        if after[change['row']-6]!=change['values']:raise ValueError('PROJECTION_READBACK_FAILED')
    if gateway.manual_fingerprint()!=manual:raise ValueError('MANUAL_TL_CHANGED_RECONCILE')
    return {'state':'VERIFIED','updated_rows':len(projection['changes']),'retained_missing':projection['retained_missing']}
