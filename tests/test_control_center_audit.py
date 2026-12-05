import unittest
from pathlib import Path
from datetime import datetime,date
from types import SimpleNamespace
from unittest.mock import patch,MagicMock
import web_app as web
import postgres_store as store

class SafeLocalAuditTests(unittest.TestCase):
    def test_briefing_roster_and_region_contract(self):
        techs=[dict(id=i,nik=str(i),full_name='TEST'+str(i),service_area='SA PALANGKARAYA' if i<4 else 'SA MUARA TEWEH',sto='PLK' if i<4 else 'KKP',job_id_real='TEKNISI_B2C') for i in range(1,6)]
        day=date(2026,10,30);roster=[dict(nik=str(i),schedule_date=day,status='L' if i==2 else 'M') for i in [1,2,4,5]]
        stats=dict(status_terisi_set={'TEST1','TEST2','TEST4','TEST5'},masuk_set={'TEST1','TEST5'},status_by_name={'TEST1':'MASUK','TEST2':'LIBUR','TEST4':'LIBUR','TEST5':'MASUK'})
        with patch.object(web.bot,'fetch_valid_db_tacc_technicians',return_value=techs),patch.object(store,'fetch_latest_tactical_master_rows',return_value=(day,[])),patch.object(web,'build_web_absen_stats',return_value=stats),patch.object(store,'fetch_briefing_attendance_for_date',return_value=[dict(technician_id=1,validation_status='VALID')]),patch.object(store,'fetch_jadwal_kehadiran_for_month',return_value=roster),patch('attendance_control.activity_rows',return_value=[]):
            result=web.build_briefing_real_job_overview(datetime(2026,10,30))
        self.assertEqual(result['totals']['scheduled'],5)
        self.assertEqual(result['totals']['briefing_required'],2)
        self.assertEqual(result['totals']['briefing_valid'],1)
        self.assertEqual(result['totals']['no_briefing'],1)
        self.assertEqual(result['totals']['briefing_unknown'],2)
        self.assertTrue(all(r['has_data'] for r in result['areas']))
    def test_unique_personnel_and_multi_sto_are_distinct(self):
        techs=[dict(id=1,nik='001',full_name='TEST',service_area='SA PALANGKARAYA',sto='PLK/PYM',job_id_real='TEKNISI_B2C')]
        data=web.build_partner_personnel_hierarchy(techs,[])
        self.assertEqual(data['unique_total'],1)
        self.assertEqual(data['placement_total'],2)
    def test_unauthenticated_writes_are_denied_without_execution(self):
        client=web.app.test_client()
        with patch.object(web,'WEB_AUTH_ENABLED',True),patch.object(web,'web_auth_is_configured',return_value=True),patch.object(store,'create_work_order_assignment') as write:
            for path in ['/api/bima-kpro-report/1/assign','/api/bima-kpro-report/1/field-update','/approval/account/fixture/approve','/master-teknisi/new','/api/bima-kpro-report/sync']:
                self.assertEqual(client.post(path).status_code,302)
            write.assert_not_called()
    def test_private_response_is_not_cacheable(self):
        with web.app.test_request_context('/master-teknisi'):
            web.session['web_authenticated']=True
            response=web.private_page_cache_policy(web.app.make_response('fixture'))
            self.assertEqual(response.headers['Cache-Control'],'private, no-store')
            self.assertIn('Cookie',response.headers['Vary'])
    def test_ps_categories_share_summary_filters(self):
        class Cursor:
            description=[]; rows=[]; calls=[]
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def execute(self,query,params=None):
                q=query.as_string(None) if hasattr(query,'as_string') else query
                self.calls.append((q,params))
                if 'as re_count' in q and 'group by 1' not in q.lower():
                    self.description=[SimpleNamespace(name=k) for k in ['re_count','ps_count','issue_count','workfail_count','canclwork_count','productive_technicians','refreshed_at']];self.rows=[(0,2,0,0,0,1,None)]
                elif 'AS category' in q:
                    self.description=[SimpleNamespace(name=k) for k in ['category','product','ps_count']];self.rows=[('AO','ORBIT',2)]
                else:self.description=[];self.rows=[]
            def fetchone(self):return self.rows[0]
            def fetchall(self):return self.rows
        cursor=Cursor();connection=MagicMock();connection.__enter__.return_value.cursor.return_value=cursor
        with patch.object(store,'is_read_enabled',return_value=True),patch.object(store,'_connect',return_value=connection):
            result=store.fetch_performance_dashboard(start_date=date(2026,10,1),end_date=date(2026,10,30),products=['ORBIT'])
        self.assertEqual(sum(r['ps_count'] for r in result['ps_by_category']),result['summary']['ps_count'])
        category_query,params=next((q,p) for q,p in cursor.calls if 'AS category' in q)
        self.assertIn('product',category_query)
        self.assertIn(['ORBIT'],params)
    def test_zero_denominator_is_explicit_in_report(self):
        text=Path('templates/bima_kpro_report.html').read_text(encoding='utf-8')
        macro=text[text.index('{% macro pct'):text.index('{% macro multi_select')]
        with web.app.test_request_context('/'):
            rendered=web.app.jinja_env.from_string(macro+'{{ pct(none) }}').render()
        self.assertIn('RE 0',rendered)
        self.assertNotIn('0,0%',rendered)

    def test_sql_log_pagination_uses_bound_offset(self):
        connection=MagicMock();cur=connection.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.description=[];cur.fetchall.return_value=[]
        with patch.object(store,'is_read_enabled',return_value=True),patch.object(store,'_connect',return_value=connection):
            store.fetch_bot_logs(limit=26,offset=50,command='fixture')
            query,params=cur.execute.call_args.args
            self.assertIn('offset %s',query.as_string(None))
            self.assertEqual(params[-2:],[26,50])
            store.fetch_integration_runs(limit=26,offset=75,status='ERROR')
            query,params=cur.execute.call_args.args
            self.assertIn('offset %s',query.as_string(None))
            self.assertEqual(params[-2:],[26,75])

    def test_paged_master_filters_before_slicing(self):
        rows=[dict(id=i,nama='TEST',nik=str(i),service_area_db='SA PALANGKARAYA',sto_db='PLK',tactical={},status='COCOK',active=True,archived=False) for i in range(60)]
        with patch.object(web,'web_db_read_enabled',return_value=True),patch.object(web,'_master_tactical_comparison',return_value=(rows,{},None,['X'])),patch.object(web,'render_template',return_value='ok') as render,web.app.test_request_context('/master-teknisi?page=2&per_page=25&q=TEST'):
            self.assertEqual(web.master_teknisi_page(),'ok')
        kwargs=render.call_args.kwargs
        self.assertEqual([r['id'] for r in kwargs['rows']],list(range(25,50)))
        self.assertEqual(kwargs['tacc_columns'],[])
        self.assertEqual(kwargs['pagination']['total'],60)

if __name__=='__main__':unittest.main()
