import unittest
from work_order_reporting import classify_order, build_dispatch_report, summarize_dispatch
from unittest.mock import patch


class ReportingTests(unittest.TestCase):
    def test_snapshot_counts_unique_orders_and_ps_once(self):
        active = dict(id=1, product='INDIBIZ', order_prefix='MO', service_area='SA PALANGKARAYA', sto2='PLK', assignment_status='ASSIGNED')
        ps = dict(id=2, product='INDIHOME', order_prefix='AO', service_area='SA PALANGKARAYA', sto2='PLK', canonical_technician_nik='123')
        snapshot = summarize_dispatch([active, active], [ps, ps])
        self.assertEqual(snapshot['summary']['total_orders'], 1)
        self.assertEqual(snapshot['summary']['ps_today'], 1)
        self.assertEqual(snapshot['sto'][0]['saldo'], 1)
        self.assertEqual(snapshot['sto'][0]['ps'], 1)
        self.assertEqual(snapshot['technicians'][0]['ps'], 1)
        self.assertEqual(next(c for c in snapshot['cards'] if c['category']=='INDIBIZ')['saldo'], 1)
        self.assertEqual(next(c for c in snapshot['cards'] if c['category']=='MO')['saldo'], 0)

    def test_route_group_filter_aligns_summary_and_individual(self):
        import web_app as web
        active = [dict(id=1, product='INDIBIZ', order_prefix='MO', service_area='SA PALANGKARAYA', sto2='PLK', assignment_status='ASSIGNED', kpro_status='STARTWORK'),
                  dict(id=2, product='INDIHOME', order_prefix='AO', service_area='SA PALANGKARAYA', sto2='PLK', assignment_status='UNASSIGNED', kpro_status='STARTWORK')]
        completed = [dict(id=3, product='INDIBIZ', order_prefix='MO', service_area='SA PALANGKARAYA', sto2='PLK', kpro_status='COMPWORK')]
        with web.app.test_request_context('/work-orders?dispatch_group=INDIBIZ'), \
             patch.object(web, 'build_page_context', return_value={'selected_date_value': '2026-10-03'}), \
             patch.object(web.postgres_store, 'fetch_work_orders', side_effect=[dict(rows=active), dict(rows=completed), dict(rows=[])]) as fetch, \
             patch.object(web.postgres_store, 'fetch_work_order_filter_options', return_value={}), \
             patch.object(web.postgres_store, 'fetch_active_technicians', return_value=[]), \
             patch.object(web, 'render_template', side_effect=lambda name, **context: context):
            result = web.work_orders_page()
        self.assertEqual(result['list_counts']['active'], 1)
        self.assertEqual(result['branch_progress_total']['saldo'], 1)
        self.assertEqual(result['individual_ps_validation']['actual'], 1)
        self.assertTrue(result['individual_ps_validation']['is_aligned'])
        self.assertIsNone(fetch.call_args_list[0].kwargs['limit'])
        self.assertEqual(fetch.call_args_list[1].kwargs['ps_date'], '2026-10-03')
        self.assertEqual(fetch.call_args_list[1].kwargs['date_basis'], 'PS')

    def open_orders_page(self, address):
        import web_app as web
        active = [dict(id=1, product='INDIHOME', order_prefix='MO', service_area='SA PALANGKARAYA', sto2='PLK', kpro_status='STARTWORK'),
                  dict(id=2, product='INDIHOME', order_prefix='AO', service_area='SA PALANGKARAYA', sto2='PLK', kpro_status='STARTWORK')]
        completed = [dict(id=3, product='INDIHOME', order_prefix='MO', service_area='SA PALANGKARAYA', sto2='PLK', kpro_status='COMPWORK')]
        visits = [dict(active[0]), dict(id=4, product='INDIHOME', order_prefix='MO', service_area='SA PALANGKARAYA', sto2='KKN', kpro_status='CONTWORK')]

        def fetch(**filters):
            if filters.get('open_visits_only'):
                return dict(rows=visits)
            return dict(rows=completed if filters.get('final_status') == 'COMPWORK' else active)

        with web.app.test_request_context(address), \
             patch.object(web, 'build_page_context', return_value={'selected_date_value': '2026-12-29'}), \
             patch.object(web.postgres_store, 'fetch_work_orders', side_effect=fetch), \
             patch.object(web.postgres_store, 'fetch_work_order_filter_options', return_value={}), \
             patch.object(web.postgres_store, 'fetch_active_technicians', return_value=[]), \
             patch.object(web.postgres_store, 'fetch_jadwal_kehadiran_for_month', return_value=[]), \
             patch.object(web, 'render_template', side_effect=lambda name, **context: context):
            self.addCleanup(web.work_order_contexts.entries.clear)
            return web.work_orders_page()

    def test_visit_filter_lists_only_open_visits(self):
        result = self.open_orders_page('/work-orders?dispatch_group=MO+VISIT')
        self.assertEqual(result['dispatch_group'], 'MO VISIT')
        self.assertEqual(sorted(row['id'] for row in result['order_rows']), [1, 4])
        self.assertEqual((result['list_counts']['unassigned'], result['list_counts']['done']), (2, 0))

    def test_visit_filter_leaves_other_counts_alone(self):
        result = self.open_orders_page('/work-orders')
        self.assertEqual(result['open_visit_count'], 2)
        self.assertEqual(sorted(row['id'] for row in result['order_rows']), [1, 2, 3])
        self.assertEqual(sum(card['saldo'] for card in result['dispatch_cards']), 2)

    def test_visit_search_stays_inside_visits(self):
        result = self.open_orders_page('/work-orders?dispatch_group=MO+VISIT&q=WO')
        self.assertEqual(sorted(row['id'] for row in result['search_rows']), [1, 4])

    def test_ps_range_does_not_add_today_constraint(self):
        import web_app as web
        with web.app.test_request_context('/dispatch?date=2026-10-03&start_date=2026-10-01&end_date=2026-10-03'), \
             patch.object(web.postgres_store, 'fetch_work_orders', return_value={'rows': []}) as fetch, \
             patch.object(web.postgres_store, 'fetch_work_order_filter_options', return_value={}), \
             patch.object(web.postgres_store, 'fetch_active_technicians', return_value=[]), \
             patch.object(web, 'render_template', side_effect=lambda name, **context: context):
            web.work_orders_page()
        kwargs = fetch.call_args_list[1].kwargs
        self.assertIsNone(kwargs['ps_date'])
        self.assertEqual(kwargs['date_basis'], 'PS')
        self.assertEqual(kwargs['start_date'], '2026-10-01')
        self.assertEqual(kwargs['end_date'], '2026-10-03')
    def test_categories(self):
        for prefix, product, expected in [
            ('MO', 'INDIBIZ', 'INDIBIZ'), ('AO', 'INDIBIZ', 'INDIBIZ'),
            ('MO', 'INDIHOME', 'MO'), ('PDA', 'INDIHOME', 'PDA'),
            ('AO', 'INDIHOME', 'INDIHOME'), ('SC', '', 'PERLU VALIDASI'),
            ('AO', '', 'PERLU VALIDASI'), ('AO', 'ORBIT', 'ORBIT'),
            ('AO', ' orbit ', 'ORBIT'), ('MO', 'ORBIT', 'ORBIT'),
        ]:
            with self.subTest(prefix=prefix, product=product):
                self.assertEqual(classify_order(dict(order_prefix=prefix, product=product)), expected)

    def test_orbit_aggregates_in_own_bucket_without_changing_total(self):
        rows=[dict(id=1,order_prefix='AO',product='ORBIT',sto='KKN'),
              dict(id=2,order_prefix='AO',product='',sto='KKN')]
        snapshot=summarize_dispatch(rows,[])
        cards={c['category']:c for c in snapshot['cards']}
        self.assertEqual(snapshot['summary']['total_orders'],2)
        self.assertEqual(cards['ORBIT']['saldo'],1)
        self.assertEqual(cards['PERLU VALIDASI']['saldo'],1)
        self.assertIn('ORBIT',build_dispatch_report(rows,report_time='fixture'))

    def test_dedup_and_recorded_timeline(self):
        row = dict(id=1, order_prefix='MO', product='INDIBIZ', main_technician_nik='123',
                   main_technician_name='A < B', assignment_status='ASSIGNED')
        result = build_dispatch_report([row, row], report_time='15/09/2026',
            events_by_order={'1': [dict(at='08:00', status='ASSIGNED')]})
        self.assertIn('Total order unik: 1', result)
        self.assertIn('INDIBIZ · Jenis: MO', result)
        self.assertIn('08:00 ASSIGNED', result)
        self.assertIn('A &lt; B', result)
        self.assertNotIn('OTW', result)

    def test_missing_history_not_invented(self):
        result = build_dispatch_report([dict(id=2)], report_time='test')
        self.assertIn('BELUM ASSIGN', result)
        self.assertIn('Riwayat progres belum tersedia', result)

    def test_missing_identity_rejected(self):
        with self.assertRaises(ValueError):
            build_dispatch_report([{}], report_time='test')
