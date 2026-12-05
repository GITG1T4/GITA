"""Immutable group counseling sessions with individual participant histories."""
from datetime import date,datetime
from uuid import UUID
from zoneinfo import ZoneInfo
import json,hashlib
from psycopg import sql
import postgres_store as store
TZ=ZoneInfo('Asia/Jakarta')
def migrate(c,schema):
 s=sql.Identifier(schema)
 c.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.counseling_sessions(id bigserial PRIMARY KEY,request_id uuid UNIQUE NOT NULL,request_hash text NOT NULL,period date NOT NULL,session_date date NOT NULL,place text NOT NULL,counselor text NOT NULL,counselor_nik text NOT NULL DEFAULT '',topic text NOT NULL,observations text NOT NULL,suggestions text NOT NULL,recommendations text NOT NULL,state text NOT NULL CHECK(state IN ('DRAFT','DILAKSANAKAN')),actor text NOT NULL,role text NOT NULL CHECK(role IN ('HSA','KORLAP')),created_at timestamptz NOT NULL DEFAULT now())''').format(s))
 c.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.counseling_participants(id bigserial PRIMARY KEY,session_id bigint NOT NULL REFERENCES {}.counseling_sessions(id),technician_id bigint REFERENCES {}.technicians(id) ON DELETE SET NULL,technician_nik text NOT NULL,technician_name text NOT NULL,sto text NOT NULL,service_area text NOT NULL,session_no integer NOT NULL,facts jsonb NOT NULL,explanation text NOT NULL,observation text NOT NULL,commitment text NOT NULL,follow_up text NOT NULL,target_date date,UNIQUE(session_id,technician_nik))''').format(s,s,s))
 c.execute(sql.SQL('CREATE INDEX IF NOT EXISTS counseling_person_history ON {}.counseling_participants(technician_nik,session_id DESC)').format(s))
def dictionaries(cur):return [dict(zip([d.name for d in cur.description],row)) for row in cur.fetchall()]
def get_case(ident):
 s=sql.Identifier(store._schema_name())
 with store.get_connection() as c:
  cur=c.execute(sql.SQL('SELECT * FROM {}.counseling_sessions WHERE id=%s').format(s),(int(ident),));rows=dictionaries(cur)
  if not rows:raise ValueError('Sesi konseling tidak ditemukan.')
  case=rows[0];cur=c.execute(sql.SQL('SELECT * FROM {}.counseling_participants WHERE session_id=%s ORDER BY technician_name,technician_nik').format(s),(int(ident),));case['participants']=dictionaries(cur)
 return case

def history(nik):
 s=sql.Identifier(store._schema_name())
 with store.get_connection() as c:
  cur=c.execute(sql.SQL('''SELECT p.technician_nik,p.technician_name,p.session_no,p.commitment,p.follow_up,p.target_date,s.id,s.session_date,s.topic,s.counselor,s.state FROM {}.counseling_participants p JOIN {}.counseling_sessions s ON s.id=p.session_id WHERE p.technician_nik=%s ORDER BY s.session_date DESC,s.id DESC LIMIT 100''').format(s,s),(str(nik),));return dictionaries(cur)
def validated(body):
 if not isinstance(body,dict):raise ValueError('Data konseling tidak valid.')
 try:request_id=str(UUID(str(body.get('request_id',''))));period=date.fromisoformat(str(body.get('month',''))+'-01');meeting=date.fromisoformat(str(body.get('session_date','')))
 except (ValueError,TypeError):raise ValueError('Bulan, tanggal dan identitas pengiriman wajib valid.')
 if period>datetime.now(TZ).date():raise ValueError('Periode evaluasi belum berlangsung.')
 state=body.get('state','DRAFT')
 if state not in {'DRAFT','DILAKSANAKAN'}:raise ValueError('Status sesi tidak valid.')
 if state=='DILAKSANAKAN' and meeting>datetime.now(TZ).date():raise ValueError('Sesi mendatang harus berstatus Draft.')
 result={'request_id':request_id,'period':period,'session_date':meeting,'state':state}
 for key,minimum,maximum in [('place',3,200),('counselor',3,200),('counselor_nik',0,50),('topic',3,200),('observations',0,4000),('suggestions',0,4000),('recommendations',0,4000)]:
  value=str(body.get(key,'')).strip()
  if not minimum<=len(value)<=maximum:raise ValueError('Lengkapi konselor, tempat dan topik; periksa panjang keterangan.')
  result[key]=value
 people=body.get('participants')
 if not isinstance(people,list) or not 1<=len(people)<=50:raise ValueError('Pilih 1–50 teknisi untuk satu sesi.')
 participants=[];seen=set()
 for person in people:
  if not isinstance(person,dict):raise ValueError('Peserta tidak valid.')
  ident=int(person.get('id',0))
  if ident<=0 or ident in seen:raise ValueError('Peserta tidak valid atau dipilih dua kali.')
  seen.add(ident);entry={'id':ident}
  for key in ['explanation','observation','commitment','follow_up']:
   entry[key]=str(person.get(key,'')).strip()
   if len(entry[key])>4000:raise ValueError('Keterangan peserta maksimal 4000 karakter.')
  target=person.get('target_date') or None
  entry['target_date']=date.fromisoformat(str(target)) if target else None
  if entry['target_date'] and entry['target_date']<meeting:raise ValueError('Target perbaikan tidak boleh sebelum tanggal konseling.')
  participants.append(entry)
 result['participants']=sorted(participants,key=lambda p:p['id'])
 return result

def save(body,actor,role):
 if role not in {'HSA','KORLAP'}:raise PermissionError('Konseling hanya dapat dicatat HSA/Korlap.')
 if not store.is_write_enabled():raise ValueError('Penyimpanan belum aktif.')
 data=validated(body);digest=hashlib.sha256(json.dumps(data,default=str,sort_keys=True).encode()).hexdigest();s=sql.Identifier(store._schema_name())
 # Facts are calculated by the server, never accepted as allegations from the client.
 from technician_evaluation import dashboard
 current=dashboard(data['period'].strftime('%Y-%m'));techs={row['id']:row for row in current['rows']}
 if any(p['id'] not in techs for p in data['participants']):raise ValueError('Ada peserta yang bukan teknisi provisioning aktif.')
 with store.get_connection() as c:
  for person in data['participants']:c.execute('SELECT pg_advisory_xact_lock(%s,%s)',(9180,person['id']))
  prior=c.execute(sql.SQL('SELECT id,request_hash,actor FROM {}.counseling_sessions WHERE request_id=%s').format(s),(data['request_id'],)).fetchone()
  if prior:
   if prior[1]!=digest or prior[2]!=str(actor):raise ValueError('Permintaan sudah digunakan. Muat ulang formulir untuk sesi baru.')
   ident=prior[0]
  else:
   ident=c.execute(sql.SQL('''INSERT INTO {}.counseling_sessions(request_id,request_hash,period,session_date,place,counselor,counselor_nik,topic,observations,suggestions,recommendations,state,actor,role) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''').format(s),(data['request_id'],digest,data['period'],data['session_date'],data['place'],data['counselor'],data['counselor_nik'],data['topic'],data['observations'],data['suggestions'],data['recommendations'],data['state'],str(actor),role)).fetchone()[0]
   for person in data['participants']:
    row=techs[person['id']]
    active=c.execute(sql.SQL("SELECT nik FROM {}.technicians WHERE id=%s AND active AND archived_at IS NULL FOR SHARE").format(s),(person['id'],)).fetchone()
    if not active or store.normalize_nik(active[0])!=store.normalize_nik(row['nik']):raise ValueError('Data master peserta berubah. Muat ulang dahulu.')
    count=c.execute(sql.SQL("SELECT count(*) FROM {}.counseling_participants p JOIN {}.counseling_sessions s ON s.id=p.session_id WHERE p.technician_nik=%s AND s.state='DILAKSANAKAN'").format(s,s),(row['nik'],)).fetchone()[0]
    facts={key:row.get(key) for key in ['ps','target','scheduled','verified','present','absent_confirmed','attendance_unverified','late','activity_summary']};facts.update(period_start=current['start'],period_end=current['end'],generated_at=current['generated_at'])
    c.execute(sql.SQL('''INSERT INTO {}.counseling_participants(session_id,technician_id,technician_nik,technician_name,sto,service_area,session_no,facts,explanation,observation,commitment,follow_up,target_date) VALUES(%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s)''').format(s),(ident,person['id'],row['nik'],row['name'],row['sto'],row['sa'],count+1,json.dumps(facts,default=str,ensure_ascii=False),person['explanation'],person['observation'],person['commitment'],person['follow_up'],person['target_date']))
 return get_case(ident)

def register(app,actor):
 from flask import request,jsonify,render_template
 @app.get('/konseling')
 def counseling_page():return render_template('counseling.html')
 @app.route('/api/konseling',methods=['GET','POST'])
 def counseling_api():
  try:
   who,role=actor(write=request.method=='POST')
   if role not in {'HSA','KORLAP'}:raise PermissionError('Data konseling hanya untuk HSA/Korlap.')
   if request.method=='POST':
    if (request.content_length or 0)>300000:raise ValueError('Data terlalu besar.')
    output=save(request.get_json(silent=True),who,role)
   elif request.args.get('case_id'):output=get_case(request.args['case_id'])
   elif request.args.get('nik'):output={'history':history(request.args['nik'])}
   else:
    from technician_evaluation import dashboard
    output=dashboard(request.args.get('month') or datetime.now(TZ).strftime('%Y-%m'));output.update(role=role)
   response=app.response_class(json.dumps(output,default=str,ensure_ascii=False),mimetype='application/json');response.headers['Cache-Control']='no-store';return response
  except PermissionError as exc:return jsonify(error=str(exc)),403
  except (ValueError,TypeError) as exc:return jsonify(error=str(exc)),400
  except Exception:
   app.logger.exception('Counseling request failed');return jsonify(error='Data konseling belum tersedia. Coba lagi.'),503
 return {'counseling_api','counseling_page'}
