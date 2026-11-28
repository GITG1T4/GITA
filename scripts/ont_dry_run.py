"""Local-only validation: python -m scripts.ont_dry_run file.xlsx --master master.json."""
import argparse
import json
from ont_mission.tsel import parse,InvalidWorkbook

def main():
    p=argparse.ArgumentParser();p.add_argument('file');p.add_argument('--master',required=True)
    args=p.parse_args()
    try:
        with open(args.master,encoding='utf-8') as source:master=json.load(source)
        result=parse(args.file,master)
        print(json.dumps({'file_sha256':result.file_sha256,'stats':result.stats,'mode':'DRY_RUN_NO_WRITES'}))
    except InvalidWorkbook as exc:
        print(json.dumps({'error':str(exc),'mode':'DRY_RUN_NO_WRITES'}));return 2
    return 0

if __name__=='__main__':raise SystemExit(main())
