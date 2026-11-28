import io,secrets,tempfile,time,unittest
from pathlib import Path
from unittest.mock import MagicMock
from flask import Flask
from ont_mission.upload_portal import blueprint,PortalSettings,existing_web_authorizer,install
from ont_mission.tsel import XLSX_MIME,parse
from tests.test_ont_mission import xlsx,MASTER,NOW


class PortalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'ont_mission';self.repo=MagicMock();self.repo.reserve_upload_attempt.return_value=True
        self.repo.master.return_value=MASTER;self.repo.commit_tsel.return_value={'job_id':9,'state':'COMMITTED','duplicate':False}
        self.app=Flask(__name__,template_folder=str(Path('templates').resolve()));self.app.secret_key='test-only'
        self.app.register_blueprint(blueprint(self.repo,PortalSettings(True,True,self.root,allow_insecure_local=True),existing_web_authorizer({'hsa':7})))
        self.client=self.app.test_client()
        with self.client.session_transaction() as s:s.update(web_authenticated=True,web_username='hsa')
        self.client.get('/ont/upload')
        with self.client.session_transaction() as s:self.csrf=s['ont_upload_csrf']
    def send(self,data,**kwargs):return self.client.post('/ont/upload',data=data,headers={'X-ONT-CSRF':self.csrf},**kwargs)
    def file(self):
        path=Path(self.temp.name)/'test.xlsx';xlsx(path);return (io.BytesIO(path.read_bytes()),'test.xlsx',XLSX_MIME)
    def test_unauthorized_user_not_allowed(self):
        with self.client.session_transaction() as s:s['web_username']='viewer'
        self.assertEqual(self.client.get('/ont/upload').status_code,403);self.repo.master.assert_not_called()
    def test_expired_csrf_rejected_before_parser(self):
        with self.client.session_transaction() as s:s['ont_upload_csrf_at']=0
        self.assertEqual(self.send({'file':self.file()}).status_code,403);self.repo.master.assert_not_called()
    def test_rate_limit_does_not_read_file(self):
        self.repo.reserve_upload_attempt.return_value=False
        self.assertEqual(self.send({'file':self.file()}).status_code,429);self.repo.master.assert_not_called()
    def test_multiple_files_rejected(self):
        self.assertEqual(self.send({'file':[self.file(),self.file()]}).status_code,400);self.repo.commit_tsel.assert_not_called()
    def test_wrong_mime_and_corrupt_file_rejected(self):
        self.assertEqual(self.send({'file':(io.BytesIO(b'PKbad'),'test.xlsx','text/plain')}).status_code,400)
        self.assertEqual(self.send({'file':(io.BytesIO(b'PKbad'),'test.xlsx',XLSX_MIME)}).status_code,422)
        self.repo.commit_tsel.assert_not_called()
    def test_public_storage_rejected(self):
        # A separate blueprint configured below public_html must fail closed.
        app=Flask(__name__);app.secret_key='test';app.register_blueprint(blueprint(self.repo,PortalSettings(True,True,Path(self.temp.name)/'public_html'/'ont_mission',allow_insecure_local=True),lambda _:7))
        c=app.test_client()
        with c.session_transaction() as s:s.update(ont_upload_csrf='csrf',ont_upload_csrf_at=int(time.time()))
        self.assertEqual(c.post('/ont/upload',data={},headers={'X-ONT-CSRF':'csrf'}).status_code,503)
    def test_private_upload_does_not_echo_customer_payload(self):
        response=self.send({'file':self.file()});self.assertEqual(response.status_code,200)
        self.assertNotIn('001234567890',response.text);self.assertNotIn('Synthetic',response.text)
        self.assertEqual(response.headers['Cache-Control'],'private, no-store')
        self.assertFalse(list(self.root.glob('portal-*')))
    def test_https_required_by_default(self):
        app=Flask(__name__);app.secret_key='test';app.register_blueprint(blueprint(self.repo,PortalSettings(True,True,self.root),lambda _:7))
        self.assertEqual(app.test_client().get('/ont/upload').status_code,400)
    def test_disabled_install_does_not_touch_db(self):
        app=Flask(__name__);store=MagicMock();self.assertFalse(install(app,store,{}));store._connect.assert_not_called()
        self.assertFalse(any(r.rule=='/ont/upload' for r in app.url_map.iter_rules()))


class RealHeadersTests(unittest.TestCase):
    def test_real_header_variants_ignore_unmapped_helper_formulas(self):
        from openpyxl import load_workbook
        # Modify synthetic XML directly; no customer workbook is copied or edited.
        from zipfile import ZipFile,ZIP_DEFLATED
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'fixture.xlsx';xlsx(path)
            with ZipFile(path) as z:entries={n:z.read(n) for n in z.namelist()}
            entries['xl/worksheets/sheet1.xml']=entries['xl/worksheets/sheet1.xml'].replace(b'No Internet',b'nd').replace(b'CP',b'msisdn_recommendation').replace(b'Alamat',b'fa_address')
            entries['xl/worksheets/sheet2.xml']=entries['xl/worksheets/sheet2.xml'].replace(b'Keputusan',b'Hasil Caring')
            with ZipFile(path,'w',ZIP_DEFLATED) as z:
                for name,data in entries.items():z.writestr(name,data)
            data=parse(path,MASTER,NOW);self.assertEqual(len(data.events),1);self.assertEqual(data.events[0]['result'],'Berminat')
