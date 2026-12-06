from gita.web import layout
import web_security
import hashlib,hmac,json,time,unittest,uuid
from urllib.parse import urlencode
from types import SimpleNamespace
from unittest.mock import Mock,patch
from flask import Flask
from pathlib import Path
import mapping_review as rules
import mapping_review_web as web

TOKEN='fixture-token-not-real'
def signed(uid=42,age=0):
    data={'auth_date':str(int(time.time())-age),'user':json.dumps({'id':uid},separators=(',',':'))}
    key=hmac.new(b'WebAppData',TOKEN.encode(),hashlib.sha256).digest()
    data['hash']=hmac.new(key,'\n'.join(k+'='+data[k] for k in sorted(data)).encode(),hashlib.sha256).hexdigest()
    return urlencode(data)

class MappingWebTests(unittest.TestCase):
    def setUp(self):
        self.store=Mock();self.store.get_technician_by_telegram_identity.return_value=[]
        self.api=SimpleNamespace(TOKEN=TOKEN,get_primary_owner_chat_id=lambda:42)
        self.app=Flask('mapping-test',template_folder=str(Path('templates').resolve()),static_folder=str(Path('static').resolve()));self.app.secret_key='fixture-only';self.app.jinja_env.globals.update(csrf_token=web_security.csrf_token,csp_nonce=web_security.csp_nonce);layout.install(self.app)
        self.repo=Mock();self.repo.listing.return_value=dict(rows=[],has_next=False,page=1);self.repo.create.return_value=dict(id=1,replayed=False);self.repo.decide.return_value=dict(id=1,status='APPLIED',replayed=False)
        with patch.object(web,'Repository',return_value=self.repo):self.public=web.register(self.app,self.api,self.store)
        self.client=self.app.test_client()
    def headers(self,uid=42,**extra):return {'X-Telegram-Init-Data':signed(uid),**extra}
    def test_signed_hsa_can_propose_and_approve(self):
        data=dict(technician_id=1,request_id=str(uuid.uuid4()))
        self.assertEqual(self.client.post('/api/mapping-review',json=data,headers=self.headers()).status_code,200)
        self.assertEqual(self.repo.create.call_args.args[0].role,'HSA')
        self.assertEqual(self.client.post('/api/mapping-review/1/decision',json={},headers=self.headers()).status_code,200)
        self.repo.decide.assert_called_once()
    def test_shared_session_is_not_approval_identity(self):
        with self.client.session_transaction() as session:session['web_authenticated']=True
        for url in ['/api/mapping-review','/api/mapping-review/1/decision']:
            self.assertEqual(self.client.post(url,json={}).status_code,403)
        self.repo.create.assert_not_called();self.repo.decide.assert_not_called()
    def test_forged_expired_and_outsider_identity_denied(self):
        for raw in ['forged',signed(42,age=1000),signed(99)]:
            response=self.client.post('/api/mapping-review',json={'technician_id':1},headers={'X-Telegram-Init-Data':raw});self.assertEqual(response.status_code,403)
        self.repo.create.assert_not_called()
    def test_cross_origin_and_form_post_denied(self):
        self.assertEqual(self.client.post('/api/mapping-review',json={},headers=self.headers(Origin='https://other.invalid')).status_code,403)
        self.assertEqual(self.client.post('/api/mapping-review',data={'technician_id':1},headers=self.headers()).status_code,400)
        self.repo.create.assert_not_called()
    def test_read_filters_preserve_verified_korlap_scope(self):
        self.store.get_technician_by_telegram_identity.return_value=[dict(active=True,archived_at=None,job_id_real='KORLAP',service_area='PALANGKARAYA',sto='PLK/PYM')]
        response=self.client.get('/api/mapping-review?page=2',headers=self.headers(99));self.assertEqual(response.status_code,200)
        actor,page=self.repo.listing.call_args.args;self.assertEqual(actor.allowed_stos,frozenset({'PLK','PYM'}));self.assertEqual(page,2)
        self.assertIn('no-store',response.headers['Cache-Control'])
    def test_unverified_or_ambiguous_scope_denied(self):
        for people in [[dict(active=True,job_id_real='KORLAP',service_area='PALANGKARAYA',sto='')],[dict(active=True,job_id_real='KORLAP',service_area='PALANGKARAYA',sto='KKP')],[dict(active=True),dict(active=True)]]:
            self.store.get_technician_by_telegram_identity.return_value=people
            self.assertEqual(self.client.get('/api/mapping-review',headers=self.headers(99)).status_code,403)
        self.repo.listing.assert_not_called()
    def test_conflict_and_missing_migration_fail_cleanly(self):
        from psycopg.errors import UndefinedTable
        self.repo.decide.side_effect=rules.Conflict('fixture')
        self.assertEqual(self.client.post('/api/mapping-review/1/decision',json={},headers=self.headers()).status_code,409)
        self.repo.listing.side_effect=UndefinedTable('fixture')
        response=self.client.get('/api/mapping-review',headers=self.headers());self.assertEqual(response.status_code,503);self.assertNotIn('fixture',response.get_data(as_text=True))
    def test_search_requires_identity_and_passes_verified_scope(self):
        self.repo.search.return_value=[dict(id=1,full_name='TEST',sto='PLK')]
        self.assertEqual(self.client.get('/api/mapping-review/technicians?q=TEST').status_code,403)
        result=self.client.get('/api/mapping-review/technicians?q=TEST',headers=self.headers())
        self.assertEqual(result.status_code,200)
        actor,query=self.repo.search.call_args.args
        self.assertEqual(actor.role,'HSA');self.assertEqual(query,'TEST')

    def test_master_response_whitelists_fields(self):
        self.store.get_technician_by_id.return_value=dict(id=1,active=True,full_name='TEST',service_area='SA PALANGKARAYA',sto='PLK',job_id_real='TEKNISI_B2C',raw={'secret':'not-returned'},telegram_chat_id='not-returned')
        response=self.client.get('/api/mapping-review/master/1',headers=self.headers());self.assertEqual(response.status_code,200)
        self.assertNotIn('not-returned',response.get_data(as_text=True));self.assertEqual(len(response.json['revision']),64)
    def test_miniapp_renders_without_database_or_writes(self):
        self.assertEqual(self.client.get('/miniapp/mapping-review').status_code,200)
        self.repo.create.assert_not_called();self.store.get_technician_by_id.assert_not_called()

if __name__=='__main__':unittest.main()
