from datetime import date,datetime
from zoneinfo import ZoneInfo
from flask import request,jsonify,render_template
from psycopg import sql
import postgres_store as store
TZ=ZoneInfo('Asia/Jakarta')
STEPS=[('04.00–07.00','Pastikan tim siap','Cek absen, hubungi teknisi belum tercatat, dan pastikan pengganti.'),('07.00–08.00','Siapkan bekal kerja','Cek WO, MANJA, pelanggan, material, alat, kendaraan, dan keselamatan.'),('08.00–09.00','Briefing & saling dengar','Sepakati tugas dan bantuan. Kehadiran serta evidence paling lambat 10.00.'),('09.00–12.00','Mulai dengan prioritas','Datin/HSI → AO Indihome → MO, PDA, Replace, Dismantling untuk tim tersedia.'),('12.00–14.00','Jeda & atur ulang','Istirahat bergantian; evaluasi hasil, kapasitas, dan pembagian WO.'),('14.00–17.00','Saling bantu tuntaskan','Cek progress, selesaikan kendala, dorong konfigurasi menjadi PS.'),('17.00–21.00','Fokus penyelesaian','Evaluasi potensi PS/RE ≥85%; bantek/lembur bila perlu, aman, dan disepakati.'),('21.00–22.00','Tuplak & siapkan besok','Verifikasi hasil, catat sisa WO/PIC, cek jadwal besok dan assign ulang bila perlu.')]
def migrate(conn,schema):
 s=sql.Identifier(schema)
 conn.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.provisioning_daily_checks(work_date date NOT NULL,step smallint NOT NULL CHECK(step BETWEEN 1 AND 8),done boolean NOT NULL DEFAULT false,note text NOT NULL DEFAULT '',updated_by text NOT NULL,updated_at timestamptz NOT NULL DEFAULT now(),version integer NOT NULL DEFAULT 1,PRIMARY KEY(work_date,step))''').format(s))
 conn.execute(sql.SQL('''CREATE TABLE IF NOT EXISTS {}.provisioning_daily_check_events(id bigserial PRIMARY KEY,work_date date NOT NULL,step smallint NOT NULL,done boolean NOT NULL,note text NOT NULL,actor text NOT NULL,created_at timestamptz NOT NULL DEFAULT now())''').format(s))
def register(app,actor):
 @app.get('/siklus-provisioning')
 def provisioning_cycle_page():return render_template('provisioning_cycle.html',steps=STEPS,today=datetime.now(TZ).date().isoformat())
 @app.route('/api/siklus-provisioning',methods=['GET','POST'])
 def provisioning_cycle_api():
  try:
   who,role=actor(write=request.method=='POST')
   s=sql.Identifier(store._schema_name())
   if request.method=='GET':
    day=date.fromisoformat(request.args.get('date') or datetime.now(TZ).date().isoformat())
    with store.get_connection() as c:
     rows=c.execute(sql.SQL('SELECT step,done,note,updated_by,updated_at,version FROM {}.provisioning_daily_checks WHERE work_date=%s ORDER BY step').format(s),(day,)).fetchall()
    return jsonify(role=role,rows=[dict(zip(('step','done','note','updated_by','updated_at','version'),r)) for r in rows])
   if not store.is_write_enabled():raise ValueError('Penyimpanan belum aktif.')
   b=request.get_json(silent=True) or {};day=date.fromisoformat(str(b.get('date','')));step=int(b.get('step',0));version=int(b.get('version',0));note=str(b.get('note','')).strip();done=b.get('done')
   if not 1<=step<=8 or type(done) is not bool or len(note)>2000 or version<0:raise ValueError('Isi checklist tidak valid.')
   if day>datetime.now(TZ).date():raise ValueError('Checklist belum dapat disahkan untuk tanggal mendatang.')
   with store.get_connection() as c:
    row=c.execute(sql.SQL('''INSERT INTO {}.provisioning_daily_checks AS t(work_date,step,done,note,updated_by) SELECT %s,%s,%s,%s,%s WHERE %s=0 ON CONFLICT(work_date,step) DO UPDATE SET done=EXCLUDED.done,note=EXCLUDED.note,updated_by=EXCLUDED.updated_by,updated_at=now(),version=t.version+1 WHERE t.version=%s RETURNING version''').format(s),(day,step,done,note,who,version,version)).fetchone() if version==0 else c.execute(sql.SQL('''UPDATE {}.provisioning_daily_checks SET done=%s,note=%s,updated_by=%s,updated_at=now(),version=version+1 WHERE work_date=%s AND step=%s AND version=%s RETURNING version''').format(s),(done,note,who,day,step,version)).fetchone()
    if not row:return jsonify(error='Checklist telah diperbarui pengguna lain. Muat ulang dahulu.'),409
    c.execute(sql.SQL('INSERT INTO {}.provisioning_daily_check_events(work_date,step,done,note,actor) VALUES(%s,%s,%s,%s,%s)').format(s),(day,step,done,note,who))
   return jsonify(ok=True)
  except PermissionError as e:return jsonify(error=str(e)),403
  except (ValueError,TypeError) as e:return jsonify(error=str(e)),400
  except Exception:
   app.logger.exception('Provisioning checklist failed');return jsonify(error='Checklist belum tersedia. Coba lagi.'),503
 return {'provisioning_cycle_api'}
