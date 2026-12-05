"""Effective-dated briefing cutoffs. Existing historical scores keep their original deadlines."""
from datetime import date,datetime,time
from zoneinfo import ZoneInfo
TZ=ZoneInfo('Asia/Jakarta')
EFFECTIVE_DATE=date(2026,11,2)
def local_day(value):
    if isinstance(value,datetime):return value.astimezone(TZ).date() if value.tzinfo else value.date()
    if isinstance(value,date):return value
    return date.fromisoformat(str(value)[:10])
def presence_time(value):return time(10 if local_day(value)>=EFFECTIVE_DATE else 8)
def evidence_time(value):return time(10 if local_day(value)>=EFFECTIVE_DATE else 9)
def presence_label(value):return presence_time(value).strftime('%H:%M')+' WIB'
def evidence_label(value):return evidence_time(value).strftime('%H:%M')+' WIB'
