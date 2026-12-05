import sqlite3,tempfile,unittest,uuid
from contextlib import contextmanager
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import mapping_review as rules
from mapping_review_store import Repository

class SQLiteRepository(Repository):
    """Exercise transactions in a real local DB; PostgreSQL row locks still require staging."""
    def __init__(self,path):self.path=path;self.fail_event=False
    @contextmanager
    def transaction(self):
        conn=sqlite3.connect(self.path,timeout=10);conn.execute('PRAGMA foreign_keys=ON');conn.execute('BEGIN IMMEDIATE')
        try:
            yield conn.cursor();conn.commit()
        except Exception:conn.rollback();raise
        finally:conn.close()
    def execute(self,cur,q,args=()):
        q=q.replace('{s}.','').replace(' FOR UPDATE','').replace('::jsonb','').replace('%s','?').replace('now()','CURRENT_TIMESTAMP')
        cur.execute(q,args)
        return [dict(zip([d[0] for d in cur.description],r)) for r in cur.fetchall()] if cur.description else []
    def event(self,cur,case,actor,kind,data):
        if self.fail_event and kind=='APPLIED':raise RuntimeError('fixture audit failure')
        return super().event(cur,case,actor,kind,data)

class MappingTransactions(unittest.TestCase):
    @contextmanager
    def db(self):
        conn=sqlite3.connect(self.path)
        try:
            with conn:yield conn
        finally:conn.close()
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=str(Path(self.tmp.name)/'fixture.db');self.repo=SQLiteRepository(self.path)
        with self.db() as c:
            c.executescript('''CREATE TABLE technicians(id INTEGER PRIMARY KEY,full_name TEXT,service_area TEXT,sto TEXT,job_id_real TEXT,active BOOLEAN,archived_at TEXT,updated_at TEXT);
            CREATE TABLE mapping_review_cases(id INTEGER PRIMARY KEY,technician_id INTEGER,field_name TEXT,old_value TEXT,proposed_value TEXT,master_revision TEXT,reason TEXT,evidence TEXT,created_by TEXT,pic TEXT,request_id TEXT,request_fingerprint TEXT,status TEXT DEFAULT 'OPEN',created_at TEXT DEFAULT CURRENT_TIMESTAMP,decided_at TEXT,decided_by TEXT,decision_reason TEXT,decision_request_id TEXT,UNIQUE(created_by,request_id));
            CREATE UNIQUE INDEX one_open ON mapping_review_cases(technician_id,field_name) WHERE status='OPEN';
            CREATE TABLE mapping_review_events(id INTEGER PRIMARY KEY,case_id INTEGER,actor TEXT,actor_role TEXT,event_type TEXT,detail TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TRIGGER immutable_update BEFORE UPDATE ON mapping_review_events BEGIN SELECT RAISE(ABORT,'append only');END;
            CREATE TRIGGER immutable_delete BEFORE DELETE ON mapping_review_events BEGIN SELECT RAISE(ABORT,'append only');END;''')
            c.executemany('INSERT INTO technicians VALUES (?,?,?,?,?,1,NULL,?)',[(1,'TEST A','SA PALANGKARAYA','PLK','TEKNISI_B2C','fixture revision'),(2,'TEST B','SA PALANGKARAYA','KRI','TEKNISI_B2C','fixture revision'),(3,'TEST C','SA MUARA TEWEH','KKP','TEKNISI_B2C','fixture revision'),(4,'TEST D','SA PALANGKARAYA','','','fixture revision'),(5,'TEST E','SA PALANGKARAYA','PLK','KORLAP','fixture revision')])
        self.hsa=rules.Actor('fixture-hsa','HSA');self.korlap=rules.Actor('fixture-korlap','KORLAP','SA PALANGKARAYA',frozenset({'PLK'}))
    def read(self,query,args=()):
        with self.db() as c:c.row_factory=sqlite3.Row;return [dict(r) for r in c.execute(query,args).fetchall()]
    def data(self,ident=1,field='job_id_real',value='TEKNISI_WILSUS'):
        tech=self.read('SELECT * FROM technicians WHERE id=?',(ident,))[0]
        return dict(field=field,value=value,reason='Hasil verifikasi',evidence='Snapshot sumber terverifikasi',revision=rules.revision(tech),request_id=str(uuid.uuid4()))
    def decision(self,case,decision='approve'):
        row=self.read('SELECT * FROM mapping_review_cases WHERE id=?',(case,))[0]
        return dict(decision=decision,reason='Pemeriksaan selesai',revision=row['master_revision'],request_id=str(uuid.uuid4()))
    def test_approve_changes_master_and_audit_together(self):
        case=self.repo.create(self.hsa,1,self.data())['id'];result=self.repo.decide(self.korlap,case,self.decision(case))
        self.assertEqual(result['status'],'APPLIED');self.assertEqual(self.read('SELECT job_id_real FROM technicians WHERE id=1')[0]['job_id_real'],'TEKNISI_WILSUS');self.assertEqual(len(self.read('SELECT * FROM mapping_review_events')),2)
    def test_scope_denies_outside_and_destination_transfer(self):
        for ident in [2,3,4,5]:
            with self.assertRaises(PermissionError):self.repo.create(self.korlap,ident,self.data(ident))
        with self.assertRaises(PermissionError):self.repo.create(self.korlap,1,self.data(field='sto',value='KRI'))
        case=self.repo.create(self.hsa,2,self.data(2))['id']
        with self.assertRaises(PermissionError):self.repo.decide(self.korlap,case,self.decision(case))
    def test_hsa_can_fix_unmapped_sto_but_not_guess_service_area(self):
        case=self.repo.create(self.hsa,4,self.data(4,'sto','PLK'))['id'];self.repo.decide(self.hsa,case,self.decision(case))
        self.assertEqual(self.read('SELECT sto FROM technicians WHERE id=4')[0]['sto'],'PLK')
        with self.assertRaises(ValueError):self.repo.create(self.hsa,1,self.data(field='sto',value='KKP'))
    def test_privilege_fields_and_supervisor_role_are_not_mapping(self):
        for value in ['HSA','KORLAP','OWNER','ADMIN']:
            with self.assertRaises(ValueError):self.repo.create(self.hsa,1,self.data(value=value))
        with self.assertRaises(ValueError):self.repo.create(self.hsa,1,self.data(field='telegram_chat_id'))
        with self.assertRaises(PermissionError):self.repo.create(self.hsa,5,self.data(5))
    def test_duplicate_create_and_decision_are_idempotent(self):
        data=self.data();first=self.repo.create(self.hsa,1,data);second=self.repo.create(self.hsa,1,data);self.assertEqual(first['id'],second['id']);self.assertTrue(second['replayed'])
        bad=dict(data,reason='Different reason')
        with self.assertRaises(rules.Conflict):self.repo.create(self.hsa,1,bad)
        decision=self.decision(first['id']);self.repo.decide(self.hsa,first['id'],decision);again=self.repo.decide(self.hsa,first['id'],decision);self.assertTrue(again['replayed']);self.assertEqual(len(self.read('SELECT * FROM mapping_review_events')),2)
    def test_changed_master_conflicts_instead_of_overwrite(self):
        case=self.repo.create(self.hsa,1,self.data())['id']
        with self.db() as c:c.execute("UPDATE technicians SET updated_at='new revision' WHERE id=1")
        with self.assertRaises(rules.Conflict):self.repo.decide(self.hsa,case,self.decision(case))
        self.assertEqual(self.read('SELECT status FROM mapping_review_cases')[0]['status'],'OPEN');self.assertEqual(len(self.read('SELECT * FROM mapping_review_events')),1)
    def test_reject_records_reason_without_master_change(self):
        case=self.repo.create(self.hsa,1,self.data())['id'];self.repo.decide(self.korlap,case,self.decision(case,'reject'));self.assertEqual(self.read('SELECT job_id_real FROM technicians WHERE id=1')[0]['job_id_real'],'TEKNISI_B2C')
        self.assertEqual(self.read('SELECT status FROM mapping_review_cases')[0]['status'],'REJECTED')
    def test_audit_failure_rolls_back_master_and_queue(self):
        case=self.repo.create(self.hsa,1,self.data())['id'];self.repo.fail_event=True
        with self.assertRaises(RuntimeError):self.repo.decide(self.hsa,case,self.decision(case))
        self.assertEqual(self.read('SELECT job_id_real FROM technicians WHERE id=1')[0]['job_id_real'],'TEKNISI_B2C');self.assertEqual(self.read('SELECT status FROM mapping_review_cases')[0]['status'],'OPEN')
    def test_concurrent_submit_and_approve_apply_once(self):
        def create(_):
            try:return self.repo.create(self.hsa,1,self.data())['id']
            except rules.Conflict:return None
        with ThreadPoolExecutor(max_workers=2) as pool:ids=list(pool.map(create,[1,2]))
        self.assertEqual(sum(x is not None for x in ids),1);case=next(x for x in ids if x)
        def approve(_):
            try:return self.repo.decide(self.hsa,case,self.decision(case))['status']
            except rules.Conflict:return 'CONFLICT'
        with ThreadPoolExecutor(max_workers=2) as pool:statuses=list(pool.map(approve,[1,2]))
        self.assertEqual(sorted(statuses),['APPLIED','CONFLICT']);self.assertEqual(len(self.read('SELECT * FROM mapping_review_events')),2)
    def test_invalid_revision_missing_source_and_empty_reason_are_rejected(self):
        for update in [dict(revision='stale'),dict(reason=''),dict(evidence=''),dict(request_id='not-a-uuid')]:
            data=self.data();data.update(update)
            with self.assertRaises(ValueError):self.repo.create(self.hsa,1,data)
        self.assertEqual(self.read('SELECT * FROM mapping_review_cases'),[])
    def test_inactive_master_is_denied_at_approval(self):
        case=self.repo.create(self.hsa,1,self.data())['id']
        with self.db() as conn:conn.execute('UPDATE technicians SET active=0 WHERE id=1')
        with self.assertRaises(PermissionError):self.repo.decide(self.hsa,case,self.decision(case))
        self.assertEqual(len(self.read('SELECT * FROM mapping_review_events')),1)

    def test_audit_is_append_only(self):
        self.repo.create(self.hsa,1,self.data())
        with self.db() as c:
            with self.assertRaises(sqlite3.IntegrityError):c.execute('DELETE FROM mapping_review_events')
            with self.assertRaises(sqlite3.IntegrityError):c.execute("UPDATE mapping_review_events SET actor='other'")

if __name__=='__main__':unittest.main()
