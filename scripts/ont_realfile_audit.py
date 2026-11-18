"""Explicit local read-only audit. Prints aggregate QA only, never source rows/PII."""
import argparse
import json
import time
from pathlib import Path
from collections import Counter
from dotenv import dotenv_values
from ont_mission.tsel import parse,InvalidWorkbook


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('file');parser.add_argument('--google-config-root',required=True)
    args=parser.parse_args();started=time.monotonic()
    root=Path(args.google_config_root);cfg=dotenv_values(root/'.env')
    key=Path(cfg.get('CREDENTIALS_FILE') or 'credentials.json');key=key if key.is_absolute() else root/key
    import gspread
    # Read-only scope; do not import bot.py or load any database/Tactical configuration.
    client=gspread.service_account(filename=str(key),scopes=['https://www.googleapis.com/auth/spreadsheets.readonly'])
    sheet=client.open_by_key('1Pl_vPfurdev38I6gOey251DQrbkuGHoJSrNSIKIjBw8')
    rows=sheet.worksheet('DATA BRANCH').get('A6:C5005')
    master={}
    for row in rows:
        if len(row)<3 or not str(row[0]).strip():continue
        key=str(row[0]).strip();sto=str(row[2]).strip().upper()
        if key in master and master[key]['sto']!=sto:raise ValueError('CONFLICTING_MASTER_STO')
        master[key]={'sto':sto}
    try:
        result=parse(Path(args.file),master)
        output={'mode':'LOCAL_READ_ONLY','bytes':Path(args.file).stat().st_size,
                'master_count':len(master),'master_sto_counts':dict(Counter(r['sto'] for r in master.values())),
                'file_sha256':result.file_sha256,'stats':result.stats,
                'event_result_counts':dict(Counter(e['result'] for e in result.events)),
                'elapsed_seconds':round(time.monotonic()-started,2)}
    except InvalidWorkbook as exc:
        output={'mode':'LOCAL_READ_ONLY','error':str(exc),'elapsed_seconds':round(time.monotonic()-started,2)}
    print(json.dumps(output))
    return 0 if 'error' not in output else 2


if __name__=='__main__':raise SystemExit(main())
