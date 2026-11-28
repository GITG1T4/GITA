"""Read-only full formula/dependency audit; outputs coordinates/findings, never cell PII."""
import argparse,json,re
from collections import Counter
from pathlib import Path
from dotenv import dotenv_values


def connect(root):
    cfg=dotenv_values(Path(root)/'.env');path=Path(cfg.get('CREDENTIALS_FILE') or 'credentials.json')
    if not path.is_absolute():path=Path(root)/path
    import gspread
    client=gspread.service_account(filename=str(path),scopes=['https://www.googleapis.com/auth/spreadsheets.readonly'])
    return client.open_by_key('1Pl_vPfurdev38I6gOey251DQrbkuGHoJSrNSIKIjBw8')


def col(n):
    value=''
    while n:n,r=divmod(n-1,26);value=chr(65+r)+value
    return value


def main():
    p=argparse.ArgumentParser();p.add_argument('--google-config-root',required=True);p.add_argument('--output',default='artifacts/ont_dashboard_audit_20261118.json');args=p.parse_args()
    book=connect(args.google_config_root)
    metadata=book.fetch_sheet_metadata(params={'fields':'spreadsheetId,properties,sheets(properties,merges,basicFilter,filterViews,charts,conditionalFormats),namedRanges'})
    sheets={s['properties']['title']:s for s in metadata['sheets']}
    dashboards=['01 COMMAND CENTER 360','02 ACTION CENTER','03 QUALITY INTELLIGENCE']
    # Batch reads all existing grids. Raw data stays in memory; only formulas are analyzed.
    formulas={};dependencies={};findings=[];formula_counts={};error_cells=[]
    for name,info in sheets.items():
        grid=info['properties']['gridProperties'];end=f"{col(grid['columnCount'])}{grid['rowCount']}"
        values=book.worksheet(name).get('A1:'+end,value_render_option='FORMULA')
        count=0;deps=set()
        for r,row in enumerate(values,1):
            for c,value in enumerate(row,1):
                if not isinstance(value,str) or not value.startswith('='):continue
                cell=f'{col(c)}{r}';count+=1
                refs=re.findall(r"'([^']+)'!",value);deps.update(refs)
                if '#REF!' in value:findings.append({'sheet':name,'cell':cell,'code':'BROKEN_REFERENCE'})
                for ref in refs:
                    if ref not in sheets:findings.append({'sheet':name,'cell':cell,'code':'MISSING_SOURCE_SHEET','source':ref})
                if name in dashboards:
                    formulas[(name,cell)]=value
                    if re.search(r'(?:965|961)\b',value):findings.append({'sheet':name,'cell':cell,'code':'FIXED_BASELINE_ROW_BOUND'})
        formula_counts[name]=count;dependencies[name]=sorted(deps)
    grids=book.fetch_sheet_metadata(params={'ranges':[f"'{name}'!A1:AN100" for name in dashboards],
        'includeGridData':True,'fields':'sheets(properties(title),data(startRow,startColumn,rowData(values(effectiveValue(errorValue),dataValidation))))'})
    validation_count=0
    for sheet in grids['sheets']:
        for grid in sheet.get('data',[]):
            for ri,row in enumerate(grid.get('rowData',[]),grid.get('startRow',0)+1):
                for ci,cell in enumerate(row.get('values',[]),grid.get('startColumn',0)+1):
                    validation_count+=int('dataValidation' in cell)
                    error=cell.get('effectiveValue',{}).get('errorValue')
                    if error:error_cells.append({'sheet':sheet['properties']['title'],'cell':col(ci)+str(ri),'type':error.get('type')})
    scope_checks={}
    master=book.worksheet('DATA BRANCH').get('A6:D5005')
    rows=[r for r in master if len(r)>=4 and r[0]]
    for scope in ['Branch','Palangkaraya','Muara Teweh']+sorted({r[2] for r in rows}):
        selected=[r for r in rows if scope=='Branch' or r[1]==scope or r[2]==scope]
        counts=Counter(str(r[3]).lower().strip() for r in selected)
        total=sum(counts.get(s,0) for s in ['open','assign','kendala','complete','close'])
        active=counts['open']+counts['assign'];handled=counts['kendala']+counts['complete']+counts['close']
        scope_checks[scope]={'total':total,'active':active,'handled':handled,'invariant_ok':total==active+handled}
    output={'mode':'READ_ONLY_NO_SHEET_WRITES','sheet_count':len(sheets),'formulas_scanned':sum(formula_counts.values()),
            'formula_counts':formula_counts,'dependencies':dependencies,'findings':findings,'effective_errors':error_cells,
            'dashboard_validation_rules':validation_count,'scope_arithmetic':scope_checks,
            'dashboards':{name:{'id':sheets[name]['properties']['sheetId'],'hidden':sheets[name]['properties'].get('hidden',False),
                                'charts':len(sheets[name].get('charts',[])),
                                'conditional_formats':len(sheets[name].get('conditionalFormats',[]))} for name in dashboards},
            'limitations':['Filter scenarios calculated read-only against master; live filter cells not changed.',
                           'Apps Script runtime/triggers and n8n not executed; chart visual rendering not proven by formula audit.']}
    Path(args.output).parent.mkdir(parents=True,exist_ok=True);Path(args.output).write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'sheets':len(sheets),'formulas_scanned':output['formulas_scanned'],'findings':len(findings),
                      'dashboard_effective_errors':len(error_cells),'scopes_checked':len(scope_checks),'output':args.output}))

if __name__=='__main__':main()
