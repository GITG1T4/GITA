import unittest
from datetime import date,datetime,timedelta
from uuid import uuid4
from unittest.mock import patch,Mock
from flask import Flask
import manual_productivity as m
import manual_productivity_web as w

class ManualTests(unittest.TestCase):
    def payload(self,**kw):
        data=dict(technician_id=1,work_date=date.today().isoformat(),kind='Perbaikan',reference='MAN-001',description='Selesai perbaikan',request_id=str(uuid4()))
        data.update(kw);return data
    def test_validation_rejects_future_and_missing_details(self):
        for values in [dict(work_date=(datetime.now(m.TZ).date()+timedelta(days=1)).isoformat()),dict(reference=''),dict(request_id='bad'),dict(technician_id=0)]:
            with self.assertRaises(ValueError):m.validate(self.payload(**values))
    def test_point_cannot_be_overridden_by_client(self):
        data=m.validate(self.payload(points=100))
        self.assertNotIn('points',data)
    def test_only_completed_approved_non_duplicate_entries_influence_ranking(self):
        rows=[dict(technician_nik='A',ps_count=2),dict(technician_nik='B',ps_count=3)]
        job=dict(technician_nik='A',technician_name='A',service_area='SA PALANGKARAYA',sto='PLK')
        merged=m.merge(rows,[job,dict(job,voided_at='now'),dict(job,already_ps=True),job])
        self.assertEqual(merged[0]['technician_nik'],'A');self.assertEqual(merged[0]['total_productivity'],4)
        self.assertEqual(merged[0]['ps_count'],2);self.assertEqual(rows[0]['ps_count'],2)
    def test_manual_only_technician_is_included(self):
        rows=m.merge([],[dict(technician_nik='A',technician_name='A',service_area='SA PALANGKARAYA',sto='PLK')])
        self.assertEqual(rows[0]['ps_count'],0);self.assertEqual(rows[0]['manual_count'],1)
    def test_viewer_cannot_write_or_void(self):
        with patch.object(m.store,'get_connection') as db:
            with self.assertRaises(PermissionError):m.save(self.payload(),'1','VIEWER')
            with self.assertRaises(PermissionError):m.void(1,'alasan','1','VIEWER')
            db.assert_not_called()
    def test_web_login_is_not_approval_identity(self):
        app=Flask(__name__);app.secret_key='test';w.register(app,Mock());client=app.test_client()
        with client.session_transaction() as s:s['web_authenticated']=True
        with patch.object(m,'save') as save:
            self.assertEqual(client.post('/api/pekerjaan-manual',json=self.payload()).status_code,403)
            save.assert_not_called()
    def test_owner_web_can_write_with_same_origin_and_forgery_is_rejected(self):
        app=Flask(__name__);app.secret_key='test';w.register(app,Mock());client=app.test_client()
        with client.session_transaction() as session:
            session['web_authenticated']=True;session['web_username']='owner-test'
        with patch.dict('os.environ',{'WEB_LOGIN_USERNAME':'owner-test'}),patch.object(m,'save',return_value={'id':1}) as save:
            self.assertEqual(client.post('/api/pekerjaan-manual',json=self.payload(),headers={'Origin':'http://localhost'}).status_code,200)
            self.assertEqual(save.call_args.args[1:],('WEB:owner-test','HSA'))
            save.reset_mock()
            for origin in ['https://outside.example','']:
                self.assertEqual(client.post('/api/pekerjaan-manual',json=self.payload(),headers={'Origin':origin}).status_code,403)
            save.assert_not_called()

    def test_signed_authorized_actor_can_save_and_outsider_cannot(self):
        app=Flask(__name__);app.secret_key='test';w.register(app,Mock());client=app.test_client()
        with patch.object(w,'validate_init_data',return_value=1),patch.object(w,'identity',return_value=('1','HSA')),patch.object(m,'save',return_value={'id':3,'repeated':False}) as save:
            self.assertEqual(client.post('/api/pekerjaan-manual',json=self.payload(),headers={'X-Telegram-Init-Data':'signed'}).status_code,200)
            self.assertEqual(save.call_args.args[1:],('1','HSA'))
        with patch.object(w,'validate_init_data',return_value=2),patch.object(w,'identity',return_value=('2','VIEWER')),patch.object(m,'save') as save:
            self.assertEqual(client.post('/api/pekerjaan-manual',json=self.payload(),headers={'X-Telegram-Init-Data':'signed'}).status_code,403)
            save.assert_not_called()

if __name__=='__main__':unittest.main()
