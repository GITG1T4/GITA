from gita.web import layout
import unittest
from datetime import date,datetime
from types import SimpleNamespace
from unittest.mock import patch
from flask import Flask
import technician_evaluation as e
import technician_evaluation_web as web
import web_security


class FormulaTests(unittest.TestCase):
    def setup_data(self):
        self.start=date(2026,10,1);self.end=date(2026,10,31)
        self.now=datetime(2026,11,1,12,tzinfo=e.TZ)
        self.days=[date(2026,10,20),date(2026,10,21)]
        self.tech=dict(id=1,nik='N1',full_name='Test',job_id_real='TEKNISI_PROVISIONING')
        self.schedules={day:dict(status='M') for day in self.days}
        self.actual={day:dict(is_present=True,presence_at=datetime.combine(day,datetime.min.time(),e.TZ).replace(hour=7)) for day in self.days}
        self.activities={day:dict(checked_in_at=datetime.combine(day,datetime.min.time(),e.TZ).replace(hour=7)) for day in self.days}
        self.evidence={day:dict(submitted_at=datetime.combine(day,datetime.min.time(),e.TZ).replace(hour=8),validation_status='VALID') for day in self.days}
    def setUp(self):self.setup_data()
    def calculate(self,ps=66,adjustments=None):
        return e.calculate(self.tech,self.start,self.end,ps,self.schedules,self.actual,{},self.activities,self.evidence,adjustments or [],self.now)
    def test_perfect_and_monthly_target(self):
        r=self.calculate();self.assertEqual(r['target'],66);self.assertEqual(r['final'],100);self.assertFalse(r['incomplete'])
    def test_ps_half_target_gives_70_total(self):self.assertEqual(self.calculate(33)['final'],70)
    def test_manual_points_and_clamping(self):
        adjustments=[dict(role='KORLAP',points=5,voided=False),dict(role='HSA',points=-3,voided=False)]
        self.assertEqual(self.calculate(33,adjustments)['final'],72)
        self.assertEqual(self.calculate(66,[dict(role='HSA',points=10,voided=False)])['final'],100)
        self.assertEqual(self.calculate(33,[dict(role='HSA',points=-10,voided=True)])['final'],70)
    def test_missing_tactical_not_a_violation(self):
        self.actual.clear();r=self.calculate();self.assertIsNone(r['attendance_score']);self.assertTrue(r['incomplete'])
    def test_missing_timestamp_is_not_a_late(self):
        self.actual[self.days[0]]['presence_at']=None;r=self.calculate();self.assertIsNone(r['punctuality_score']);self.assertEqual(r['late'],0);self.assertTrue(r['incomplete'])
    def test_late_attendance_only_punctuality(self):
        self.actual[self.days[0]]['presence_at']=self.actual[self.days[0]]['presence_at'].replace(hour=7,minute=1)
        r=self.calculate();self.assertEqual(r['attendance_score'],100);self.assertEqual(r['punctuality_score'],50)
    def test_late_evidence_half_credit(self):
        for row in self.evidence.values():row['submitted_at']=row['submitted_at'].replace(hour=9)
        self.assertEqual(self.calculate()['activity_score'],80)
    def test_absent_photo_does_not_earn_activity_points(self):
        self.activities.clear();self.assertEqual(self.calculate()['activity_score'],0)
    def test_activity_before_launch_not_penalized(self):
        self.schedules={date(2026,10,19):dict(status='M')};self.actual={date(2026,10,19):dict(is_present=True,presence_at=datetime(2026,10,19,7,tzinfo=e.TZ))}
        r=self.calculate();self.assertIsNone(r['activity_score']);self.assertEqual(r['final'],100)
    def test_no_schedule_is_incomplete(self):
        self.schedules.clear();self.assertTrue(self.calculate()['incomplete'])
    def test_partial_month_target(self):
        self.end=date(2026,10,22);self.assertAlmostEqual(self.calculate()['target'],46.84,places=2)
    def test_month_validation(self):
        for value in ['2026-99','invalid','2030-01']:
            with self.assertRaises(ValueError):e.month_bounds(value,self.now)
    def test_highest_score_first_even_when_incomplete(self):
        rows=[dict(final=67,attainment=60,punctuality_score=100,incomplete=False,name='A'),
              dict(final=79,attainment=80,punctuality_score=None,incomplete=True,name='B')]
        result=e.rank_rows(rows)
        self.assertEqual([r['name'] for r in result],['B','A'])
        self.assertEqual([r['rank'] for r in result],[1,2])
    def test_rank_ties_stay_equal(self):
        rows=[dict(final=80,attainment=60,punctuality_score=100,name=name) for name in ['B','A']]
        rows.append(dict(final=70,attainment=60,punctuality_score=100,name='C'))
        self.assertEqual([r['rank'] for r in e.rank_rows(rows)],[1,1,3])


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.api=SimpleNamespace(TOKEN='test',get_primary_owner_chat_id=lambda:'147679171')
        self.app=Flask(__name__,template_folder='../templates');self.app.secret_key='test';web_security.install(self.app);layout.install(self.app);web.register(self.app,self.api);self.client=self.app.test_client()
    def test_anonymous_cannot_read(self):self.assertEqual(self.client.get('/api/ranking-teknisi').status_code,403)
    def test_web_reader_cannot_impersonate_evaluator(self):
        with self.client.session_transaction() as s:s['web_authenticated']=True
        self.assertEqual(self.client.post('/api/ranking-teknisi/penilaian',json={'role':'HSA','actor':'147679171'},headers={'Origin':'http://localhost'}).status_code,403)
    def test_signed_viewer_cannot_write(self):
        with patch.object(web,'validate_init_data',return_value=123),patch.object(web,'identity',return_value=('123','VIEWER')):
            r=self.client.post('/api/ranking-teknisi/penilaian',json={},headers={'X-Telegram-Init-Data':'signed'})
        self.assertEqual(r.status_code,403)
    def test_role_and_actor_come_from_server(self):
        with patch.object(web,'validate_init_data',return_value=147679171),patch.object(e,'save',return_value={'id':1,'revision':1}) as save:
            r=self.client.post('/api/ranking-teknisi/penilaian',json={'role':'KORLAP','actor':'someone'},headers={'X-Telegram-Init-Data':'signed'})
        self.assertEqual(r.status_code,200);self.assertEqual(save.call_args.args[1:],('147679171','HSA'))
    def test_page_contains_no_unsafe_html_injection(self):
        r=self.client.get('/miniapp/penilaian');self.assertEqual(r.status_code,200);self.assertNotIn(b'innerHTML',r.data)
    def test_invalid_signature_rejected(self):
        self.assertEqual(self.client.get('/api/ranking-teknisi',headers={'X-Telegram-Init-Data':'invalid'}).status_code,400)
    def test_outsider_role_resolution_denied(self):
        with patch.object(e.store,'get_technician_by_telegram_identity',return_value=[]):
            with self.assertRaises(PermissionError):web.identity(444,self.api)
    def test_decky_is_korlap(self):
        with patch.object(e.store,'get_technician_by_telegram_identity',return_value=[]):self.assertEqual(web.identity(178398311,self.api)[1],'KORLAP')
