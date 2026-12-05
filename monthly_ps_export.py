"""Monthly PS export with source-only BIMA/KPRO assignment and provenance."""
from datetime import date,datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import json,os,re,gzip,asyncio
from psycopg import sql
import postgres_store as store
from bima_kpro_analysis import _parse_operational_datetime
TZ=ZoneInfo('Asia/Jakarta')
STOS={'PLK','PYM','KRI','KSO','KKN','AMP','BNT','PPS','MTW','KKP','PRC','TML'}
BIMA_HEADERS=['Date Created', 'Date Modified', 'Workorder', 'SC Order No/Track ID/CSRM No', 'OSS Order ID', 'Service No.', 'Description', 'CRM Order Type', 'Owner Group', 'Status', 'Product Name', 'Address', 'Customer Name', 'Workzone', 'Region/Site ID', 'Status Date', 'Sched Start', 'Contact Number', 'Measurement', 'Measurement Date', 'Measurement Result', 'WO Class', 'No. Kontrak(KB/KL/P8)', 'Product Type', 'Booking Date', 'Booking ID', 'Area TIF', 'District TIF', 'Regional TIF', 'Channel ID TSEL', 'Order ID TSEL']
KPRO_HEADERS=['NO', 'WONUM', 'CRMORDERTYPE', 'REGIONAL BARU', 'DISTRICT BARU', 'DATEL BARU', 'STO', 'REGIONAL LAMA', 'DISTRICT LAMA', 'DATEL LAMA', 'SCORDERNO', 'PACKAGE_NAME', 'SERVICENUM', 'NCLI', 'FLAG_ORDER', 'CUSTOMER_NAME', 'CUSTOMER_ADDRESS', 'NO_HP', 'LATITUDE_INS', 'LONGITUDE_INS', 'DATECREATED', 'TGL_MANJA', 'STATUS_SURVEY', 'DESC_TASK', 'STATUS_TASK', 'ACTSTART', 'SCHEDULE_LABOR', 'AMCREW', 'LABORCODE', 'LABORNAME', 'CHIEF_CODE', 'CHIEF_NAME', 'STATUS', 'STATUSDATE', 'ERRORCODE', 'SUBERRORCODE', 'ENGINEERMEMO', 'OWNERGROUP', 'MEASUREMENT', 'ODP_NAME', 'CATATAN_TEKNISI', 'TIKET_ID', 'PRODUCT', 'JENIS_PRODUCT', 'STATUS_APPROVAL', 'STATUS_ODP', 'NEW_RESERVATIONID', 'TANGGAL_APPROVAL', 'FLAG_WSA', 'TGL_PI_AWAL', 'TGL_PI_AKHIR', 'TGL_FALLOUT_AKHIR', 'TERRITORY_TIF', 'REGIONAL_TIF', 'DISTRICT_TIF', 'KETERANGAN_PI', 'ERRORCODE_AKHIR', 'SUBERRORCODE_AKHIR', 'ENGINEERMEMO_AKHIR', 'FLAG_PDA', 'HOMEPASSID', 'TGL_FALLOUT_AWAL', 'LONG_INST_UT', 'LAT_INST_UT', 'LONG_RETAG_UT', 'LAT_RETAG_UT', 'START_DATE_PULL_DROPCORE_AKHIR', 'COMP_DATE_TESTING_BROADBAND', 'DURASI_INSTALASI', 'DURASI_TTI']
EXPORT_VERSION='source-assignment-v2'
DETAIL_HEADERS=['WO','SC Order Asli','STO','Service Area','Tanggal PS BIMA','Tanggal PS KPRO','Status Akhir Sumber','Status BIMA','Status KPRO','Teknisi Asli','NIK Asli','Sumber Assignment','Owner Group','Teknisi Pivot','C_DESCRIPTION','BIMA Tersedia','KPRO Tersedia','Sumber C_DESCRIPTION','PRODUCT','Sumber PRODUCT','Product Type BIMA','Owner Group BIMA','Owner Group KPRO','Sumber Status Akhir','CHIEF_CODE BIMA Inject']
def present(value):
 value=str(value or '').strip()
 return '' if value.lower() in {'','-','null','none','nan'} else value
def source_assignment(b,k,inject):
 for source,raw,name_key,code_key in [('KPRO CHIEF',k,'CHIEF_NAME','CHIEF_CODE'),('KPRO LABOR',k,'LABORNAME','LABORCODE'),('BIMA',b,'CHIEF_NAME','CHIEF_CODE')]:
  name,code=present(raw.get(name_key)),present(raw.get(code_key))
  if name or code:return name or ('NIK '+code),code,source
 code=present(inject.get('chief_code'))
 if code:return 'NIK '+code,code,'BIMA Inject chief_code'
 return 'Assignment tidak tersedia pada sumber','','Tidak tersedia'
def source_detail(key,b,k,inject):
 name,nik,assignment=source_assignment(b,k,inject)
 desc=present(k.get('C_DESCRIPTION'));desc_source='KPRO C_DESCRIPTION' if desc else ''
 if not desc:desc=present(b.get('Description'));desc_source='BIMA Description' if desc else 'Tidak tersedia'
 product=present(k.get('PRODUCT'));product_source='KPRO PRODUCT' if product else ''
 if not product:product=present(b.get('Product Name'));product_source='BIMA Product Name' if product else 'Tidak tersedia'
 sto=present(k.get('STO')) or present(b.get('Workzone'));sa='SA PALANGKARAYA' if sto in {'PLK','PYM','KRI','KSO','KKN'} else 'SA MUARA TEWEH' if sto in STOS else ''
 status=present(k.get('STATUS')) or present(b.get('Status'));status_source='KPRO' if present(k.get('STATUS')) else 'BIMA'
 owner=present(k.get('OWNERGROUP')) or present(b.get('Owner Group'))
 team=name+(' | '+nik if nik and not name.startswith('NIK ') else '')
 return [key,present(k.get('SCORDERNO')) or present(b.get('SC Order No/Track ID/CSRM No')),sto,sa,str(ps_date(b,'BIMA') or ''),str(ps_date(k,'KPRO') or ''),status,b.get('Status',''),k.get('STATUS',''),name,nik,assignment,owner,team,desc,'Ya' if b else 'Tidak','Ya' if k else 'Tidak',desc_source,product,product_source,b.get('Product Type',''),b.get('Owner Group',''),k.get('OWNERGROUP',''),status_source,inject.get('chief_code','')]

def period(month,year):
 month=int(month);year=int(year)
 if not 1<=month<=12 or not 2020<=year<=datetime.now(TZ).year:raise ValueError('Bulan 1–12 dan tahun harus valid.')
 start=date(year,month,1);end=date(year+1,1,1) if month==12 else date(year,month+1,1)
 if start>datetime.now(TZ).date():raise ValueError('Bulan belum berlangsung.')
 return start,end
def wo(raw,source):return str(raw.get('Workorder' if source=='BIMA' else 'WONUM') or '').strip().upper()
def ps_date(raw,source):
 status=str(raw.get('Status' if source=='BIMA' else 'STATUS') or '').upper().strip()
 if status!='COMPWORK':return None
 # Do not substitute creation/import timestamps for an absent completion event.
 keys=['Status Date','Date Modified'] if source=='BIMA' else ['STATUSDATE','TGL_PS','TGL PS']
 for key in keys:
  stamp=_parse_operational_datetime(raw.get(key),source=source)
  if stamp:return stamp.date()
 return None
def branch(raw,source):
 sto=str(raw.get('Workzone' if source=='BIMA' else 'STO') or '').upper().strip()
 district=''.join(str(raw.get(k) or '') for k in ['District TIF','DISTRICT_TIF','DATEL BARU','DATEL LAMA']).replace(' ','').upper()
 return sto in STOS or 'PALANGKARAYA' in district or 'MUARATEWEH' in district
def extract(month,year,targets=()):
 start,end=period(month,year);s=sql.Identifier(store._schema_name());raws={'BIMA':{},'KPRO':{}};source_rows={'BIMA':[],'KPRO':[]};headers={};selected=set();meta={'period_start':str(start),'period_end_exclusive':str(end),'basis':'Tanggal PS COMPWORK','scope':'Branch Palangkaraya','generated_at':datetime.now(TZ).isoformat(),'assignment_basis':'CHIEF_NAME/CHIEF_CODE, LABORNAME/LABORCODE asli KPRO; fallback CHIEF_CODE BIMA Inject. Tanpa assignment web SA','sources':{}}
 with store.get_connection() as c:
  c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY');c.execute("SET statement_timeout='45s'")
  state=c.execute(sql.SQL('SELECT ready,inject_at,download_at FROM {}.bima_hybrid_state WHERE singleton').format(s)).fetchone()
  if not state or not state[0]:raise ValueError('Sumber BIMA sedang diselaraskan. Coba lagi setelah sinkronisasi selesai.')
  run=c.execute(sql.SQL("SELECT max(run_id) FROM {}.integration_data_rows WHERE upper(integration)='KPRO'").format(s)).fetchone()[0]
  if not run:raise ValueError('Sumber KPRO belum tersedia.')
  kstamp=c.execute(sql.SQL('SELECT run_time FROM {}.integration_runs WHERE id=%s').format(s),(run,)).fetchone()[0]
  for source,query,params,stamp in [('BIMA',sql.SQL('SELECT raw_object FROM {}.bima_hybrid_orders ORDER BY wonum').format(s),(),state[1] or state[2]),('KPRO',sql.SQL('SELECT raw_object FROM {}.integration_data_rows WHERE run_id=%s ORDER BY row_number,id').format(s),(run,),kstamp)]:
   fields=[];seen=set();count=0;missing_date=0
   with c.cursor(name='monthly_'+source.lower()) as cursor:
    cursor.itersize=500;cursor.execute(query,params)
    for (raw,) in cursor:
     for key in raw:
      if key not in seen:fields.append(key);seen.add(key)
     if not branch(raw,source):continue
     key=wo(raw,source)
     if not key:continue
     count+=1;source_rows[source].append(raw);raws[source][key]=raw
     dt=ps_date(raw,source)
     if dt and start<=dt<end:selected.add(key)
     if str(raw.get('Status' if source=='BIMA' else 'STATUS') or '').upper()=='COMPWORK' and not dt:missing_date+=1
   fields=[h for h in (BIMA_HEADERS if source=='BIMA' else KPRO_HEADERS) if h in seen]+[h for h in fields if h not in (BIMA_HEADERS if source=='BIMA' else KPRO_HEADERS)]
   headers[source]=fields;meta['sources'][source]={'snapshot_at':str(stamp),'scanned_branch':count,'ps_without_event_date':missing_date,'headers':len(fields),'run_id':run if source=='KPRO' else None}
  keys=sorted(selected|set(targets))
  injected={r[0]:{'chief_code':r[1]} for r in c.execute(sql.SQL('SELECT wonum,chief_code FROM {}.work_order_fulfillment WHERE wonum=ANY(%s)').format(s),(keys,)).fetchall()}
 details=[source_detail(key,raws['BIMA'].get(key,{}),raws['KPRO'].get(key,{}),injected.get(key,{})) for key in sorted(selected)]
 data={'metadata':meta,'detail_headers':DETAIL_HEADERS,'detail_rows':details,'sources':{},'complaints':[]}
 for source in raws:
  rows=[r for r in source_rows[source] if wo(r,source) in selected]
  data['sources'][source]={'headers':headers[source],'rows':[[r.get(h,'') for h in headers[source]] for r in rows]};meta['sources'][source]['exported_rows']=len(rows);meta['sources'][source]['missing_selected_wo']=len(selected-set(raws[source]))
 for key in targets:
  b=raws['BIMA'].get(key,{});k=raws['KPRO'].get(key,{})
  data['complaints'].append([key,key in selected,b.get('Status',''),str(ps_date(b,'BIMA') or ''),bool(b),k.get('STATUS',''),str(ps_date(k,'KPRO') or ''),bool(k)])
 meta['unique_ps_wo']=len(selected);meta['kpro_description_available']='C_DESCRIPTION' in headers['KPRO']
 return data

def add_native_pivot(workbook,details):
 from collections import Counter
 from openpyxl.pivot.cache import CacheDefinition,CacheSource,WorksheetSource,CacheField,SharedItems
 from openpyxl.pivot.record import RecordList,Record
 from openpyxl.pivot.fields import Text,Index
 from openpyxl.pivot.table import TableDefinition,Location,PivotField,FieldItem,RowColField,DataField,RowColItem
 source=workbook['Detail Sumber'];sheet=workbook['Pivot Teknisi'];teams=sorted({str(r[13]) for r in details});statuses=sorted({str(r[6]) for r in details});counts=Counter((str(r[13]),str(r[6])) for r in details)
 sheet.append(['Pivot teknisi • assignment asli BIMA/KPRO']);sheet.append(['Satu WO dihitung sekali menurut CHIEF/LABOR sumber; tanpa assignment web SA.']);sheet.append([]);sheet.append(['Teknisi Asli / NIK',*statuses,'Total WO'])
 for team in teams:sheet.append([team,*[counts[team,status] for status in statuses],sum(counts[team,status] for status in statuses)])
 sheet.append(['Total WO',*[sum(counts[team,status] for team in teams) for status in statuses],len(details)])
 if not details:return
 # Native PivotTable is a missing/reliability-limited artifact-tool export capability.
 uniques=[list(dict.fromkeys(str(row[i] or '') for row in details)) for i in range(len(DETAIL_HEADERS))];indices=[{v:i for i,v in enumerate(items)} for items in uniques]
 fields=[CacheField(name=name,sharedItems=SharedItems(_fields=[Text(v=v) for v in uniques[i]],containsString=True,containsNonDate=True,containsBlank=False)) for i,name in enumerate(DETAIL_HEADERS)]
 cache=CacheDefinition(cacheSource=CacheSource(type='worksheet',worksheetSource=WorksheetSource(ref=f'A1:{__import__("openpyxl").utils.get_column_letter(len(DETAIL_HEADERS))}{len(details)+1}',sheet=source.title)),cacheFields=fields,recordCount=len(details),refreshOnLoad=False,enableRefresh=True,createdVersion=6,refreshedVersion=6,minRefreshableVersion=3)
 cache.records=RecordList(r=[Record(_fields=[Index(v=indices[i][str(v or '')]) for i,v in enumerate(row)]) for row in details])
 pivfields=[PivotField(defaultSubtotal=False) for _ in DETAIL_HEADERS];pivfields[13]=PivotField(axis='axisRow',defaultSubtotal=False,items=[FieldItem(x=indices[13][t]) for t in teams]);pivfields[6]=PivotField(axis='axisCol',defaultSubtotal=False,items=[FieldItem(x=indices[6][s]) for s in statuses]);pivfields[0]=PivotField(dataField=True,defaultSubtotal=False)
 from openpyxl.utils import get_column_letter
 pivot=TableDefinition(name='PivotTeknisiPS',cacheId=1,dataCaption='Jumlah WO',grandTotalCaption='Total WO',location=Location(ref=f'A4:{get_column_letter(len(statuses)+2)}{len(teams)+5}',firstHeaderRow=0,firstDataRow=1,firstDataCol=1),pivotFields=pivfields,rowFields=[RowColField(x=13)],colFields=[RowColField(x=6)],dataFields=[DataField(name='Jumlah WO',fld=0,subtotal='count')],rowItems=[RowColItem(x=[Index(v=i)]) for i in range(len(teams))]+[RowColItem(t='grand',x=[Index(v=0)])],colItems=[RowColItem(x=[Index(v=i)]) for i in range(len(statuses))]+[RowColItem(t='grand',x=[Index(v=0)])],rowGrandTotals=True,colGrandTotals=True)
 pivot.cache=cache;sheet.add_pivot(pivot)

def runtime_workbook(data,path):
 # Production ArenHost has no artifact-tool runtime; use the installed XLSX library.
 from openpyxl import Workbook
 from openpyxl.styles import Font,PatternFill,Alignment
 from openpyxl.worksheet.table import Table,TableStyleInfo
 from openpyxl.utils import get_column_letter
 from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
 wb=Workbook();wb.remove(wb.active)
 def safe(v):
  if v is None:return ''
  if isinstance(v,(dict,list)):v=json.dumps(v,ensure_ascii=False,default=str)
  if isinstance(v,str) and (len(v)>32767 or ILLEGAL_CHARACTERS_RE.search(v)):raise ValueError('Ada nilai sumber yang melampaui batas Excel; ekspor dihentikan agar data tidak terpotong.')
  return v
 def sheet(name,headers,rows):
  ws=wb.create_sheet(name);ws.append(headers)
  for rindex,row in enumerate(rows,2):
   for cindex,value in enumerate(row,1):
    if name in {'BIMA Asli','KPRO Asli'} and value is not None:value=str(value)
    cell=ws.cell(rindex,cindex,safe(value))
    if isinstance(cell.value,str):cell.data_type='s'
  ws.freeze_panes='A2';ws.auto_filter.ref=ws.dimensions
  return ws
 summary=wb.create_sheet('Ringkasan');summary.append(['REKAP PS BULANAN','Keterangan']);m=data['metadata']
 for row in [('Periode',m['period_start']+' s.d. sebelum '+m['period_end_exclusive']),('Dasar','COMPWORK berdasarkan tanggal PS; tidak difilter tanggal create'),('Cakupan',m['scope']),('WO PS unik',m['unique_ps_wo']),('Assignment',m['assignment_basis']),('Snapshot BIMA',m['sources']['BIMA']['snapshot_at']),('Snapshot KPRO',m['sources']['KPRO']['snapshot_at']),('WO tanpa sumber BIMA',m['sources']['BIMA']['missing_selected_wo']),('WO tanpa sumber KPRO',m['sources']['KPRO']['missing_selected_wo']),('C_DESCRIPTION','KPRO C_DESCRIPTION; jika kosong gunakan BIMA Description di Detail Sumber dengan label asal'),('Kelengkapan','Lihat Selisih Sumber. Keanggotaan WO memakai PS di salah satu sumber; status lain dipertahankan asli.')]:summary.append(row)
 wb.create_sheet('Pivot Teknisi');sheet('Detail Sumber',DETAIL_HEADERS,data['detail_rows'])
 missing=[[r[0],r[15],r[16],r[12],r[18],r[19],r[21],r[22],r[20],'Data sumber tidak tersedia'] for r in data['detail_rows'] if r[15]=='Tidak' or r[16]=='Tidak'];sheet('Selisih Sumber',['WO','BIMA Tersedia','KPRO Tersedia','Owner Group','PRODUCT','Sumber PRODUCT','Owner Group BIMA','Owner Group KPRO','Product Type BIMA','Keterangan'],missing)
 for source,d in data['sources'].items():sheet(source+' Asli',d['headers'],d['rows'])
 if data.get('complaints'):sheet('Validasi 38 WO',['WO','PS dalam periode','Status BIMA','Tanggal PS BIMA','Ada BIMA','Status KPRO','Tanggal PS KPRO','Ada KPRO'],data['complaints'])
 add_native_pivot(wb,data['detail_rows'])
 for ws in wb:
  ws.sheet_view.showGridLines=False
  for col in range(1,ws.max_column+1):ws.column_dimensions[get_column_letter(col)].width=24
  ws.column_dimensions['A'].width=34
  if ws.title=='Detail Sumber':
   for col in ['B','J','L','N','R','T']:ws.column_dimensions[col].width=45
   ws.column_dimensions['O'].width=60
  if ws.title=='Selisih Sumber':
   for col in ['D','G','H','J']:ws.column_dimensions[col].width=55
  if ws.title in {'Ringkasan','Pivot Teknisi'}:ws.column_dimensions['A'].width=62
  if ws.title=='Ringkasan':ws.column_dimensions['B'].width=90
  head=4 if ws.title=='Pivot Teknisi' else 1
  for cell in ws[head]:cell.font=Font(bold=True,color='FFFFFF');cell.fill=PatternFill('solid',fgColor='163B43');cell.alignment=Alignment(wrap_text=True,vertical='center')
  ws.row_dimensions[head].height=34
  ws.freeze_panes='B5' if ws.title=='Pivot Teknisi' else 'A2'
 wb.save(path)

async def notify_primary_owner(update,context,api):
 """Best-effort usage notice to the single primary owner, never owner lists/groups."""
 import logging
 try:
  user=update.effective_user
  if not user:return
  owner=str(api.get_primary_owner_chat_id() or '').strip()
  if not owner:raise ValueError('Primary owner is not configured')
  username=getattr(user,'username',None)
  identity='@'+username if username else 'Tidak memiliki username Telegram'
  name=str(getattr(user,'full_name','') or '').replace('\n',' ')[:150]
  args=getattr(context,'args',[]) or []
  requested=' '.join(str(a) for a in args[:2])
  requested=requested if requested and all(str(a).isdigit() for a in args[:2]) else 'Format belum lengkap/valid'
  text=('🔔 Penggunaan /ps_bulan\n'
        f'Telegram: {identity}\nNama: {name or "Tidak tersedia"}\nID: {user.id}\n'
        f'Bulan/tahun diminta: {requested}\n'
        f'Waktu: {datetime.now(TZ).strftime("%d/%m/%Y %H:%M:%S")} WIB')
  await context.bot.send_message(chat_id=owner,text=text,parse_mode=None)
 except Exception:
  logging.getLogger(__name__).exception('Monthly PS primary owner notice failed')

async def command(update,context):
 from bot_menu import api_module
 api=api_module()
 await notify_primary_owner(update,context,api)
 if not update.effective_chat or update.effective_chat.type!='private':
  await update.effective_message.reply_text('Buka /ps_bulan di chat pribadi bot. Contoh: /ps_bulan 10 2026');return
 if not update.effective_user:return
 if not context.user_data.get('monthly_ps_started'):
  await update.effective_message.reply_text('Klik /start terlebih dahulu, lalu gunakan /ps_bulan BULAN TAHUN. Contoh: /ps_bulan 10 2026');return
 try:
  args=context.args
  if not 1<=len(args)<=2:raise ValueError('Gunakan /ps_bulan BULAN [TAHUN]. Contoh: /ps_bulan 10 2026')
  month=int(args[0]);year=int(args[1]) if len(args)==2 else datetime.now(TZ).year;period(month,year)
 except (ValueError,TypeError) as e:
  await update.effective_message.reply_text(str(e));return
 import time
 last=context.user_data.get('monthly_ps_last_request',0)
 if time.monotonic()-last<60:
  await update.effective_message.reply_text('Tunggu 1 menit sebelum meminta ekspor berikutnya.');return
 context.user_data['monthly_ps_last_request']=time.monotonic()
 await update.effective_message.reply_text(f'Menyiapkan Excel PS {month:02d}/{year}: BIMA, KPRO, pivot assignment asli BIMA/KPRO, dan selisih sumber. Mohon tunggu.')
 try:
  result=await asyncio.to_thread(build_export,month,year)
  with open(result['path'],'rb') as f:
   await update.effective_message.reply_document(document=f,filename=Path(result['path']).name,caption=f"PS {month:02d}/{year} · {result['wo']} WO unik.\nBerdasarkan tanggal PS, bukan tanggal create.\nTanpa data sumber KPRO: {result['missing_kpro']} WO. Lihat Selisih Sumber.\nAssignment asli BIMA/KPRO; C_DESCRIPTION memakai fallback BIMA dengan label sumber.",read_timeout=180,write_timeout=180)
 except Exception:
  import logging
  logging.getLogger(__name__).exception('Monthly PS export failed')
  await update.effective_message.reply_text('File belum berhasil dibuat. Sumber mungkin sedang diselaraskan atau ekspor lain berjalan. Coba kembali sebentar lagi.')

def build_export(month,year):
 import fcntl,time
 root=Path(__file__).resolve().parent/'exports'/'monthly_ps';root.mkdir(parents=True,exist_ok=True,mode=0o700)
 with open(root/'export.lock','a') as lock:
  try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:raise ValueError('Ekspor lain sedang berjalan.')
  name=f'PS_{year}_{month:02d}_Branch_Palangkaraya';dest=root/(name+'.xlsx');meta=root/(name+'.json')
  if dest.exists() and meta.exists() and time.time()-dest.stat().st_mtime<300 and json.loads(meta.read_text()).get('version')==EXPORT_VERSION:return json.loads(meta.read_text())
  data=extract(month,year);temp=root/(name+'.tmp.xlsx');runtime_workbook(data,temp);os.chmod(temp,0o600);os.replace(temp,dest)
  result={'version':EXPORT_VERSION,'path':str(dest),'wo':data['metadata']['unique_ps_wo'],'missing_kpro':data['metadata']['sources']['KPRO']['missing_selected_wo']};meta.write_text(json.dumps(result));os.chmod(meta,0o600)
  return result
