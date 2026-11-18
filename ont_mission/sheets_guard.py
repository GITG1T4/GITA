"""Read/plan only: no write credentials or network methods in phase one."""
import re

DASHBOARDS = {'01 COMMAND CENTER 360':1468886799,'02 ACTION CENTER':1500417163,'03 QUALITY INTELLIGENCE':633040944}


def access_gate(permissions):
    return bool(permissions) and not any(p.get('type')=='anyone' for p in permissions)


def audit_formulas(formulas):
    findings=[]
    for cell,formula in formulas.items():
        if not isinstance(formula,str) or not formula.startswith('='):continue
        if re.search(r'(?:10:[A-Z]+\$?965|6:\$?[A-Z]+\$?961)',formula):
            findings.append({'cell':cell,'issue':'BASELINE_BOUND_RANGE'})
        if 'last_activity' in formula.lower():findings.append({'cell':cell,'issue':'NOT_FINAL_TRANSACTION_HISTORY'})
    return findings


def validate_patch(patch, current, sheet_ids, grid_sizes):
    if set(sheet_ids)<set(DASHBOARDS) or any(sheet_ids.get(name)!=gid for name,gid in DASHBOARDS.items()):
        raise ValueError('DASHBOARD_ID_MISMATCH')
    for change in patch:
        key=(change['sheet'],change['row'],change['column'])
        if change['sheet'] not in DASHBOARDS or current.get(key)!=change['expected']:
            raise ValueError('FORMULA_DRIFT')
        # Source ranges may not exceed the real source grid; never resize blindly.
        for sheet,end in re.findall(r"'([^']+)'!\$?[A-Z]+\$?\d+:\$?[A-Z]+\$?(\d+)",change['replacement']):
            if sheet not in grid_sizes or int(end)>grid_sizes[sheet]:raise ValueError('SOURCE_GRID_TOO_SMALL')
    return True


def safe_read_model_range(sheet, first_col, last_col):
    # No connector can overwrite TL's manual allocation input L:O.
    if sheet=='ALOKASI TL' and first_col<=15 and last_col>=12:
        raise ValueError('MANUAL_TL_FIELDS_PROTECTED')
    if sheet in DASHBOARDS:raise ValueError('DASHBOARD_FORMULAS_PROTECTED')
    return True
