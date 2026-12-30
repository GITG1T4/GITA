import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch
import re_distribution as r


class RangeTests(unittest.TestCase):
    def test_details_validate_metric_and_keep_search_parameterized(self):
        first,last=date(2026,11,1),date(2026,11,13)
        for metric,area,flag in [('DROP TABLE','',''),('RE','OTHER',''),('RE','','UNKNOWN')]:
            with self.assertRaises(ValueError):r.detail_conditions(first,last,metric,area,flags=(flag,) if flag else ())
        where,params,column=r.detail_conditions(first,last,'PS','SA PALANGKARAYA','KRI',('INDIHOME','MO'),"WO_%' OR TRUE")
        self.assertEqual(column,'ps_at');self.assertNotIn("OR TRUE",str(where))
        self.assertIn(['INDIHOME','MO'],params)
        self.assertEqual(params[-1],"%WO\\_\\%' OR TRUE%")
        where,_,column=r.detail_conditions(first,last,'NIGHT_NOT_SAME')
        self.assertEqual(column,'re_at');self.assertIn('ps_at IS NULL',str(where))

    def test_defaults_and_bounds(self):
        self.assertEqual(r.validate_range('', '', date(2026,11,13)),(date(2026,11,1),date(2026,11,13)))
        for first,last in [('2026-11-14','2026-11-14'),('2026-11-13','2026-11-12'),('bad','2026-11-13'),('2025-01-01','2026-11-13')]:
            with self.assertRaises(ValueError):r.validate_range(first,last,date(2026,11,13))

    def test_aggregate_query_and_cache(self):
        r._cache.clear();store=MagicMock();store._schema_name.return_value='bot_sa'
        cur=store.get_connection.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchall.side_effect=[[('2026-11-12','SA PALANGKARAYA','PLK','INDIHOME',False,1,2,3,4,1,8,3,9,8)],[('SA PALANGKARAYA','PLK','INDIHOME',False,12,2)]]
        first,last=r.validate_range('2026-11-01','2026-11-13',date(2026,11,13))
        a=r.fetch_distribution(store,first,last);b=r.fetch_distribution(store,first,last)
        self.assertIs(a,b);self.assertEqual(store.get_connection.call_count,1)
        row=dict(zip(a['columns'],a['rows'][0]));self.assertEqual(sum(row[k] for k in ['morning','noon','afternoon','night']),10)
        self.assertEqual(row['kendala'],3);self.assertEqual(row['night_same'],1);self.assertEqual(row['ps'],8)
        self.assertEqual(dict(zip(a['balance_columns'],a['balances'][0]))['saldo'],12)
        (query,params),(_,balance_params)=[call.args for call in cur.execute.call_args_list[-2:]]
        self.assertEqual(params,(first,date(2026,11,14))*3)
        self.assertEqual(balance_params,(date(2026,11,14),)*2)
        text=str(query)
        self.assertNotIn("AND order_prefix IN",text)
        self.assertNotIn('customer',text);self.assertNotIn('assigned_technician',text)

    def test_balance_details_use_the_closing_position(self):
        first,last=date(2026,12,1),date(2026,12,17)
        where,params,column=r.detail_conditions(first,last,'SALDO')
        self.assertEqual((params,column),([date(2026,12,18)]*2,'re_at'))
        self.assertIn('STARTWORK',where.as_string(None));self.assertNotIn('re_at >=',where.as_string(None))
        self.assertIn('NOT IN',r.detail_conditions(first,last,'OPEN')[0].as_string(None))

    def test_visit_choice_reads_marks_and_korlap_notes(self):
        first,last=date(2026,12,1),date(2026,12,29)
        where,params,_=r.detail_conditions(first,last,'OPEN',flags=('PDA','MO VISIT'),schema='contoh')
        text=where.as_string(None)
        self.assertIn(['PDA'],params);self.assertIn('VISIT_REQUIRED',text);self.assertIn('"contoh".work_order_events',text)
        self.assertNotIn('VISIT_REQUIRED',r.detail_conditions(first,last,'OPEN',flags=('MO',))[0].as_string(None))

    def test_every_order_without_prefix_has_a_type(self):
        text=r.ORDER_TYPE_SQL.as_string(None)
        for order_type in r.ORDER_TYPES:
            if order_type not in ('INDIBIZ','ORBIT','MO','PDA'):
                self.assertIn(f"THEN '{order_type}'" if order_type!='PERLU VALIDASI' else "ELSE 'PERLU VALIDASI'",text)
        self.assertLess(text.index("'DISCONNECT' THEN"),text.index("'LAINNYA'"))


class OrderTrendRouteTests(unittest.TestCase):
    def setUp(self):
        import web_app
        from gita.order_trend import web
        from gita.web import data_guard
        self.web=web
        self.web_app=web_app
        folder=tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        limiter=data_guard.AccountRateLimiter(50,Path(folder.name)/'rate.sqlite3')
        for guard in (patch.object(data_guard,'rate_limiter',limiter),patch.object(web_app,'WEB_AUTH_ENABLED',False)):
            guard.start();self.addCleanup(guard.stop)
        self.client=web_app.app.test_client()
        with self.client.session_transaction() as session:
            session['csrf_token']='valid-token'
        self.headers={'X-Requested-With':'XMLHttpRequest','X-CSRF-Token':'valid-token'}
        self.period={'start':'2026-12-01','end':'2026-12-16'}

    def post(self,path,**form):
        return self.client.post('/ajax/order-trend/'+path,data={**self.period,**form},headers=self.headers)

    def test_guard_rejects_requests_without_ajax_marker_and_get(self):
        with patch.object(self.web,'fetch_distribution') as fetch:
            self.assertEqual(self.client.post('/ajax/order-trend/summary',data=self.period,headers={'X-CSRF-Token':'valid-token'}).status_code,400)
            self.assertEqual(self.client.get('/ajax/order-trend/summary',headers=self.headers).status_code,405)
            without_token=self.client.post('/ajax/order-trend/summary',data=self.period,headers={'X-Requested-With':'XMLHttpRequest'})
            self.assertNotEqual(without_token.status_code,200)
            with patch.object(self.web_app,'WEB_AUTH_ENABLED',True),patch.object(self.web_app,'web_auth_is_configured',return_value=True):
                self.assertEqual(self.post('summary').status_code,401)
        fetch.assert_not_called()

    def test_summary_returns_data_and_explains_invalid_range(self):
        with patch.object(self.web,'fetch_distribution',return_value={'rows':[]}) as fetch:
            self.assertEqual(self.post('summary').get_json(),{'rows':[]})
            self.assertEqual(fetch.call_args.args[1:],(date(2026,12,1),date(2026,12,16)))
            response=self.post('summary',start='2026-12-17')
            self.assertEqual(response.status_code,422);self.assertIn('Tanggal awal',response.get_json()['error'])
            self.assertEqual(self.post('summary',start="2026-12-01' OR 1").status_code,400)

    def test_details_accept_several_types_and_reject_bad_input(self):
        with patch.object(self.web,'fetch_details',return_value={'rows':[],'total':0}) as fetch:
            self.assertEqual(self.post('details',metric='PS',types=['MO','LAINNYA'],page='2',q='x'*300).status_code,200)
            self.assertEqual(fetch.call_args.kwargs['flags'],('MO','LAINNYA'));self.assertEqual(fetch.call_args.kwargs['page'],2)
            self.assertEqual(len(fetch.call_args.kwargs['search']),100)
            fetch.reset_mock()
            for form in ({'types':'APA SAJA'},{'metric':'DROP'},{'sa':'SA LAIN'}):
                self.assertEqual(self.post('details',**{'metric':'RE','page':'1',**form}).status_code,422)
            for page in ('0','2001','abc',''):
                self.assertEqual(self.post('details',metric='RE',page=page).status_code,400)
            fetch.assert_not_called()

    def test_failure_hides_internal_message(self):
        with patch.object(self.web,'fetch_distribution',side_effect=RuntimeError('host=rahasia')),self.assertLogs('gita.order_trend.web','WARNING'):
            response=self.post('summary')
        self.assertEqual(response.status_code,503);self.assertNotIn('rahasia',response.get_data(as_text=True))
