"""Pure BIMA merge: full download baseline + non-destructive incremental inject."""
from datetime import datetime,date,timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo
import hashlib,json,re,os
TZ=ZoneInfo('Asia/Jakarta')
ALIASES={'BIMA','WFM','BIMA/WFM','WFM/BIMA','WFM_DOWNLOAD','BIMA_DOWNLOAD','AUTO_WFM_DOWNLOAD'}
HEADERS=['Date Created', 'Date Modified', 'Workorder', 'SC Order No/Track ID/CSRM No', 'OSS Order ID', 'Service No.', 'Description', 'CRM Order Type', 'Owner Group', 'Status', 'Product Name', 'Address', 'Customer Name', 'Workzone', 'Region/Site ID', 'Status Date', 'Sched Start', 'Contact Number', 'Measurement', 'Measurement Date', 'Measurement Result', 'WO Class', 'No. Kontrak(KB/KL/P8)', 'Product Type', 'Booking Date', 'Booking ID', 'Area TIF', 'District TIF', 'Regional TIF', 'Channel ID TSEL', 'Order ID TSEL']
MAP={'datecreated':'Date Created','datemodified':'Date Modified','wonum':'Workorder','scorderno':'SC Order No/Track ID/CSRM No','servicenum':'Service No.','status':'Status','description':'Description','ownergroup':'Owner Group','crmordertype':'CRM Order Type','productname':'Product Name','producttype':'Product Type','workzone':'Workzone','regional':'Region/Site ID','serviceaddress':'Address','customer_name':'Customer Name','contact_telephone_number':'Contact Number','no_kontrak':'No. Kontrak(KB/KL/P8)','measurement':'Measurement','measurementdate':'Measurement Date','measurementresult':'Measurement Result','woclass':'WO Class','bookingdate':'Booking Date','schedstart':'Sched Start','area_tif':'Area TIF','district_tif':'District TIF','region_tif':'Regional TIF','statusdate':'Status Date'}
DATE_FIELDS={'Date Created','Date Modified','Status Date','Measurement Date','Booking Date','Sched Start'}
DOWNLOAD_ONLY={'OSS Order ID','Booking ID','Channel ID TSEL','Order ID TSEL'}
STATUS_FIELDS={'Status','Status Date'}
REQUIRED={'id','wonum','scorderno','workzone','status','datecreated','datemodified','statusdate','updated_at'}

def inject_primary():return os.getenv('BIMA_PRIMARY_SOURCE','DOWNLOAD').upper()=='INJECT'

def enabled():return os.getenv('BIMA_HYBRID_ENABLED','false').lower() in {'true','1','yes'}
def parse_time(value):
    if not value:return None
    if isinstance(value,datetime):d=value
    elif isinstance(value,date):d=datetime.combine(value,datetime.min.time())
    else:
        try:d=datetime.fromisoformat(str(value).strip().replace('Z','+00:00'))
        except ValueError:
            for fmt in ['%d/%m/%Y %H:%M:%S','%d/%m/%Y']:
                try:d=datetime.strptime(str(value),fmt);break
                except ValueError:pass
            else:return None
    return d.replace(tzinfo=TZ) if d.tzinfo is None else d.astimezone(TZ)

def text(value):
    if value is None:return ''
    if isinstance(value,(datetime,date)):
        return parse_time(value).replace(tzinfo=None).isoformat(sep=' ')
    if isinstance(value,Decimal):return format(value,'f').rstrip('0').rstrip('.') if '.' in format(value,'f') else str(value)
    value=str(value).strip()
    return '' if value.lower() in {'nan','none','null','nat','-'} else value

def clean(raw):
    result={key:text(raw.get(key)) for key in HEADERS}
    result['Workorder']=result['Workorder'].upper()
    for key in DATE_FIELDS:
        stamp=parse_time(result[key])
        if result[key] and stamp is None:raise ValueError('INVALID_DATE')
        if stamp:result[key]=stamp.replace(tzinfo=None).isoformat(sep=' ')
    if re.fullmatch(r'[0-9]+\.0+',result['Service No.']):result['Service No.']=result['Service No.'].split('.')[0]
    if result['Service No.']=='0':result['Service No.']=''
    if not re.fullmatch(r'[A-Z0-9_-]{3,100}',result['Workorder']):raise ValueError('INVALID_WONUM')
    return result

def adapt_inject(row):
    # Candidate identifiers (jmscorrelationid/track_order) deliberately remain unmapped.
    raw={target:row.get(source) for source,target in MAP.items()}
    return clean(raw)

def checksum(raw,meta):return hashlib.sha256(json.dumps([raw,meta],sort_keys=True,separators=(',',':')).encode()).hexdigest()
def event_clock(raw,key):
    names=['Status Date','Date Modified','Date Created'] if key in STATUS_FIELDS else ['Measurement Date','Date Modified','Date Created'] if key in {'Measurement','Measurement Date','Measurement Result'} else ['Date Modified','Date Created']
    return next((t for name in names if (t:=parse_time(raw.get(name)))),None)

# Independently confirmed MYIA-to-SC association for this exact WO only.
VERIFIED_SC_ALIASES={'WO068206431':('MYIA-068138848565','SC1002674944')}

def sc_identity(value):
    # WFM appends transport metadata after the complete SC identifier.
    # Only the observed numeric metadata structure is equivalent; never ignore
    # a changed order prefix, transaction ID or an unrecognized suffix.
    base,separator,suffix=text(value).partition('~')
    if separator and re.fullmatch(r'[0-9]+~[0-9]+~[0-9]+~[0-9]+~[A-Za-z0-9_-]+',suffix):
        return base
    value=text(value)
    match=re.fullmatch(r'(SC[0-9]+)_3-[0-9]+',value,re.IGNORECASE)
    return match.group(1).upper() if match else value

def merge(current,meta,incoming,provider,now=None):
    if provider not in {'DOWNLOAD','INJECT'}:raise ValueError('INVALID_PROVIDER')
    now=now or datetime.now(TZ);incoming=clean(incoming);current=clean(current) if current else {h:'' for h in HEADERS};meta=dict(meta or {});issues=[]
    if current['Workorder'] and current['Workorder']!=incoming['Workorder']:raise ValueError('WONUM_CONFLICT')
    a,b=current['SC Order No/Track ID/CSRM No'],incoming['SC Order No/Track ID/CSRM No']
    alias=VERIFIED_SC_ALIASES.get(incoming['Workorder'])
    field='SC Order No/Track ID/CSRM No'
    prior_identity=text(meta.get(field,{}).get('previous_identity'))
    verified_promotion=bool(alias and a==alias[0] and sc_identity(b)==alias[1])
    download_promotion=bool(
        provider=='DOWNLOAD'
        and re.fullmatch(r'(?:MYIA-[0-9]+|MYDB[A-Za-z0-9_-]+)',a,re.IGNORECASE)
        and re.fullmatch(r'SC[0-9]+_3-[0-9]+',b,re.IGNORECASE)
    )
    promotion=verified_promotion or download_promotion
    reverse_alias=bool(
        alias and b==alias[0] and sc_identity(a)==alias[1]
        or prior_identity and b==prior_identity and re.fullmatch(r'SC[0-9]+',a,re.IGNORECASE)
    )
    if a and b and sc_identity(a)!=sc_identity(b) and not (promotion or reverse_alias):return current,meta,['SC_IDENTITY_CONFLICT']
    for key in ['Date Created','Date Modified','Status Date','Measurement Date']:
        stamp=parse_time(incoming.get(key))
        if stamp and stamp>now+timedelta(minutes=5):return current,meta,['FUTURE_BUSINESS_CLOCK']
    out=dict(current)
    if promotion:
        out[field]=sc_identity(b)
        meta[field]={
            'source':'VERIFIED_ALIAS' if verified_promotion else 'DOWNLOAD_IDENTITY_PROMOTION',
            'previous_identity':a,
            'event_at':event_clock(incoming,field).isoformat() if event_clock(incoming,field) else None,
        }
    previous_status_clock=parse_time(meta.get('Status',{}).get('event_at')) or event_clock(current,'Status')
    next_status_clock=event_clock(incoming,'Status')
    before=previous_status_clock.replace(microsecond=0) if previous_status_clock else None
    after=next_status_clock.replace(microsecond=0) if next_status_clock else None
    status_newer=bool(after and (not before or after>before))
    status_tie=bool(after and before and after==before)
    take_status=bool(incoming.get('Status')) and (not current['Status'] or status_newer or status_tie and provider=='DOWNLOAD')
    if take_status:
        out['Status']=incoming['Status']
        chosen_date=incoming['Status Date'] or incoming['Date Modified'] or incoming['Date Created']
        if out['Status']!=current['Status'] or status_newer or not current['Status Date']:
            out['Status Date']=chosen_date
            for field in STATUS_FIELDS:meta[field]={'source':provider,'event_at':next_status_clock.isoformat() if next_status_clock else None}
    elif incoming.get('Status') and current['Status']!=incoming['Status']:issues.append('STATUS_CLOCK_NOT_NEWER')
    for key,value in incoming.items():
        if key in STATUS_FIELDS:continue
        if not value or (provider=='INJECT' and key in DOWNLOAD_ONLY):continue
        if key=='SC Order No/Track ID/CSRM No' and (promotion or reverse_alias):continue
        old=out.get(key,'');prior=meta.get(key,{})
        new_clock=event_clock(incoming,key);old_clock=parse_time(prior.get('event_at')) or event_clock(current,key)
        new_sec=new_clock.replace(microsecond=0) if new_clock else None
        old_sec=old_clock.replace(microsecond=0) if old_clock else None
        newer=bool(new_sec and (not old_sec or new_sec>old_sec))
        tie=bool(new_sec and old_sec and new_sec==old_sec)
        # Download owns conflicting contract/identifiers; inject can fill blanks only.
        protected=key in DOWNLOAD_ONLY or key in {'No. Kontrak(KB/KL/P8)','Date Created','SC Order No/Track ID/CSRM No'}
        choose=not old or newer and not (protected and provider=='INJECT') or tie and provider=='DOWNLOAD'
        if old and '*' not in old and '*' in value:choose=False
        if old and '*' in old and '*' not in value and key in {'Customer Name','Address','Contact Number'}:choose=True
        if protected and provider=='DOWNLOAD' and prior.get('source')=='INJECT':choose=True
        if key in STATUS_FIELDS and not newer and old and value!=old and not (tie and provider=='DOWNLOAD' and prior.get('source')!='DOWNLOAD'):
            issues.append('STATUS_CLOCK_NOT_NEWER');choose=False
        if choose and (old!=value or newer or prior.get('source')!=provider):
            out[key]=value;meta[key]={'source':provider,'event_at':new_clock.isoformat() if new_clock else None}
    return out,meta,sorted(set(issues))
