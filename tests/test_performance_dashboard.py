import inspect
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import postgres_store
import web_app


class PerformanceDashboardTests(unittest.TestCase):
    def setUp(self):
        manual_rows = patch('manual_productivity.load', return_value=[])
        manual_rows.start()
        self.addCleanup(manual_rows.stop)
        daily_rows = patch('daily_ps_report.load_day_rows', return_value=[])
        daily_rows.start()
        self.addCleanup(daily_rows.stop)

    def test_canonical_query_uses_separate_re_ps_and_wfm_status_dates(self):
        source = inspect.getsource(postgres_store.fetch_performance_dashboard)

        self.assertIn("count(distinct canonical_order_id)", source)
        self.assertIn("re_at::date between %s and %s", source)
        self.assertIn("ps_at::date between %s and %s", source)
        self.assertIn("status_at::date between %s and %s", source)
        self.assertIn("final_status = 'COMPWORK'", source)
        self.assertIn("final_status in ('WORKFAIL','CANCLWORK')", source)
        self.assertIn("technician_nik", source)

    def test_reporting_detail_wfm_uses_status_date(self):
        source = inspect.getsource(postgres_store.fetch_bima_kpro_reporting_details)

        self.assertIn(
            "status_at::date = %s and final_status in ('WORKFAIL','CANCLWORK')",
            source,
        )

    def test_navigation_and_template_expose_performance_dashboard(self):
        base = (Path(__file__).parents[1] / "templates" / "layouts" / "app.html").read_text(encoding="utf-8")
        template = (Path(__file__).parents[1] / "templates" / "performance_dashboard.html").read_text(encoding="utf-8")

        self.assertIn("Dashboard Performansi", base)
        self.assertIn("PS/RE", template)
        self.assertIn("Produktivitas teknisi", template)
        self.assertIn("WORKFAIL + CANCLWORK", template)
        self.assertIn("Top produktivitas teknisi", template)
        self.assertIn("Performa per Service Area", template)
        self.assertIn("performanceTrendChart", template)
        self.assertIn('class:"value-label"', template)
        self.assertIn('toLocaleString("id-ID"', template)

    def test_explicit_ranges_are_used_without_period_or_length_restrictions(self):
        for start, end, grain in [("2026-09-25", "2026-10-11", "day"), ("2024-02-29", "2026-10-11", "month"), ("2026-10-03", "2026-10-03", "two_hour")]:
            with self.subTest(start=start, end=end):
                store = MagicMock()
                store.fetch_work_order_filter_options.return_value = {}
                store.fetch_performance_dashboard.return_value = {"summary": {}, "trends": []}
                with patch.object(web_app, "postgres_store", store), patch.object(web_app, "web_db_read_enabled", return_value=True), web_app.app.test_request_context(f"/performance?period=day&start_date={start}&end_date={end}&product=ORBIT"), patch.object(web_app, "render_template", return_value="ok") as render:
                    self.assertEqual(web_app.performance_dashboard_page(), "ok")
                kwargs = store.fetch_performance_dashboard.call_args.kwargs
                self.assertEqual(kwargs["start_date"], date.fromisoformat(start))
                self.assertEqual(kwargs["end_date"], date.fromisoformat(end))
                self.assertEqual(kwargs["grain"], grain)
                self.assertEqual(kwargs["products"], ["ORBIT"])
                self.assertEqual(render.call_args.kwargs["period"], "custom")

    def test_invalid_ranges_do_not_query_database(self):
        from werkzeug.exceptions import BadRequest
        for query in ["start_date=2026-10-11&end_date=2026-10-01", "start_date=2026-02-30&end_date=2026-03-01", "start_date=2026-10-01", "period=custom"]:
            with self.subTest(query=query), patch.object(web_app, "postgres_store") as store, web_app.app.test_request_context("/performance?" + query):
                with self.assertRaises(BadRequest):
                    web_app.performance_dashboard_page()
                store.fetch_performance_dashboard.assert_not_called()

    def test_scheduled_roster_adds_zero_ps_without_changing_existing_metrics(self):
        productive = [{"technician_nik": "1", "technician_name": "A", "ps_count": 3, "ao_count": 3, "active_days": 2}]
        roster = [
            {"id": 1, "nik": "1", "status": "M", "schedule_date": date(2026,10,11)},
            {"id": 2, "nik": "2", "status": "M", "schedule_date": date(2026,10,11)},
            {"id": 3, "nik": "2", "status": "M", "schedule_date": date(2026,10,11)},
            {"id": 4, "nik": "3", "status": "L", "schedule_date": date(2026,10,11)},
            {"id": 5, "nik": "4", "status": "M", "schedule_date": date(2026,10,10)},
        ]
        result = web_app.include_scheduled_productivity_rows(productive, roster, [{"nik":"1","active":True},{"nik":"2","full_name":"B","sto":"PYM","service_area":"PALANGKARAYA","active":True}], date(2026,10,11))
        self.assertEqual(len(result), 2)
        self.assertEqual(sum(row["ps_count"] for row in result), 3)
        self.assertEqual(result[0]["active_days"], 2)
        self.assertTrue(result[0]["scheduled_on_h"])
        self.assertNotIn("scheduled_on_h", productive[0])
        self.assertEqual(result[1]["ps_count"], 0)
        self.assertEqual(result[1]["active_days"], 0)
        self.assertEqual(result[1]["sto"], "PYM")
        self.assertEqual(result[1]["service_area"], "SA PALANGKARAYA")
        self.assertEqual(web_app.include_scheduled_productivity_rows([], roster, [], date(2026,10,12)), [])

    def test_range_keeps_cumulative_ps_and_single_day_adds_scheduled_zero(self):
        for end, expected_count in [("2026-10-10", 2), ("2026-10-11", 1)]:
            store = MagicMock()
            store.normalize_nik.side_effect = lambda value: str(value or "").strip()
            store.fetch_work_order_filter_options.return_value = {}
            store.fetch_performance_dashboard.return_value = {"summary": {}, "trends": [], "technician_rows": [{"technician_nik": "1", "technician_name": "JEFRY", "ps_count": 4, "active_days": 1}]}
            store.fetch_jadwal_kehadiran_for_month.return_value = [{"nik": "2", "full_name": "ZERO", "status": "M", "schedule_date": date(2026,10,10)}]
            store.fetch_technicians.return_value = [{"nik":"2","full_name":"ZERO","active":True}]
            with patch.object(web_app,"postgres_store",store), patch.object(web_app,"web_db_read_enabled",return_value=True), web_app.app.test_request_context(f"/performance?start_date=2026-10-10&end_date={end}"), patch.object(web_app,"render_template",return_value="ok") as render:
                web_app.performance_dashboard_page()
            rows = render.call_args.kwargs["dashboard"]["technician_rows"]
            self.assertEqual(len(rows), expected_count)
            self.assertEqual(sum(row["ps_count"] for row in rows), 4)
            self.assertEqual(rows[0]["technician_nik"], "1")
            if end == "2026-10-11": store.fetch_jadwal_kehadiran_for_month.assert_not_called()
            else: self.assertEqual(rows[1]["ps_count"], 0)

    def test_cumulative_category_scales_with_calendar_days(self):
        for days, counts in [(1, [0,1,2,3,4]), (5, [0,5,10,15,20])]:
            self.assertEqual([web_app.productivity_range_category(ps, days) for ps in counts], ["Perlu konseling", "Peringatan keras", "Kurang produktif", "Sesuai target", "Mantap jiwa"])
        self.assertEqual(web_app.productivity_range_category(9,5), "Peringatan keras")
        self.assertEqual(web_app.productivity_range_category(14,5), "Kurang produktif")
        self.assertEqual(web_app.productivity_range_category(19,5), "Mantap jiwa")

    def test_working_day_month_target_and_proportional_ranges(self):
        from performance_range import working_days
        self.assertEqual(working_days(date(2026,10,1),date(2026,10,31)),22)
        self.assertEqual(working_days(date(2024,2,1),date(2024,2,29)),22)
        self.assertEqual(working_days(date(2026,10,1),date(2026,11,30)),44)
        self.assertEqual(working_days(date(2026,10,11),date(2026,10,11)),1)
        self.assertAlmostEqual(working_days(date(2026,10,1),date(2026,10,5)),22*5/31)
        self.assertEqual(web_app.productivity_range_category(66,22),"Sesuai target")
        self.assertEqual(web_app.productivity_range_category(86,22),"Mantap jiwa")
        self.assertEqual(web_app.productivity_range_category(88,22),"Mantap jiwa")
        self.assertEqual(web_app.productivity_range_category(65,22),"Kurang produktif")

    def test_ps_detail_api_preserves_dates_nik_and_filters(self):
        with web_app.app.test_request_context('/api/performance/technician-ps?start_date=2026-10-01&end_date=2026-10-31&nik=123&product=ORBIT'), patch('performance_range.fetch_details',return_value={'rows':[],'total':0}) as query:
            result=web_app.performance_technician_ps_details()
        self.assertEqual(result.get_json()['total'],0)
        self.assertEqual(query.call_args.args[:3],(date(2026,10,1),date(2026,10,31),'123'))
        self.assertEqual(query.call_args.args[3]['product'],['ORBIT'])

    def test_scheduled_switch_excludes_unscheduled_productive_technicians(self):
        store=MagicMock()
        store.normalize_nik.side_effect=lambda value:str(value or '')
        store.fetch_work_order_filter_options.return_value={}
        store.fetch_performance_dashboard.return_value={'summary':{},'trends':[], 'technician_rows':[{'technician_nik':'1','technician_name':'OFF','ps_count':4}]}
        store.fetch_jadwal_kehadiran_for_month.return_value=[{'nik':'2','full_name':'ON','status':'M','schedule_date':date(2026,10,11)}]
        store.fetch_technicians.return_value=[{"nik":"2","full_name":"ON","active":True}]
        with patch.object(web_app,'postgres_store',store),patch.object(web_app,'web_db_read_enabled',return_value=True),web_app.app.test_request_context('/performance?start_date=2026-10-10&end_date=2026-10-11&scheduled_only=1'),patch.object(web_app,'render_template',return_value='ok') as render:
            web_app.performance_dashboard_page()
        rows=render.call_args.kwargs['dashboard']['technician_rows']
        self.assertEqual([r['technician_nik'] for r in rows],['2'])
        self.assertEqual(rows[0]['ps_count'],0)
        self.assertTrue(render.call_args.kwargs['scheduled_only'])

    def test_month_route_uses_full_selected_month(self):
        payload = {
            "summary": {},
            "areas": [],
            "top_technicians": [],
            "trends": [],
            "target_rate": 0.85,
        }
        store = MagicMock()
        store.fetch_work_order_filter_options.return_value = {}
        store.fetch_performance_dashboard.return_value = payload
        with (
            patch.object(web_app, "postgres_store", store),
            patch.object(web_app, "web_db_read_enabled", return_value=True),
            web_app.app.test_request_context("/performance?period=month&date=2026-07-15"),
            patch.object(web_app, "render_template", return_value="ok"),
        ):
            result = web_app.performance_dashboard_page()

        self.assertEqual(result, "ok")
        store.fetch_performance_dashboard.assert_called_once_with(
            start_date=date(2026, 7, 1),
            end_date=date(2026, 7, 31),
            grain="day",
            target_rate=0.85,
            transactions=["ALL"],
            products=["ALL"],
            order_categories=["ALL"],
            crm_order_types=["ALL"],
        )

    def test_route_passes_multi_select_business_filters_to_every_dashboard_query(self):
        store = MagicMock()
        store.fetch_work_order_filter_options.return_value = {
            "transactions": ["NEW SALES"],
            "products": ["INDIHOME", "ORBIT"],
            "order_categories": ["AO — INDIHOME CREATE"],
            "crm_order_types": ["CREATE"],
        }
        store.fetch_performance_dashboard.return_value = {
            "summary": {}, "areas": [], "top_technicians": [], "trends": [], "target_rate": 0.85,
        }
        url = (
            "/performance?period=day&date=2026-07-31"
            "&transaction=NEW+SALES&product=INDIHOME&product=ORBIT"
            "&order_category=AO+%E2%80%94+INDIHOME+CREATE&crm_order_type=CREATE"
        )
        with (
            patch.object(web_app, "postgres_store", store),
            patch.object(web_app, "web_db_read_enabled", return_value=True),
            web_app.app.test_request_context(url),
            patch.object(web_app, "render_template", return_value="ok"),
        ):
            self.assertEqual(web_app.performance_dashboard_page(), "ok")

        kwargs = store.fetch_performance_dashboard.call_args.kwargs
        self.assertEqual(kwargs["transactions"], ["NEW SALES"])
        self.assertEqual(kwargs["products"], ["INDIHOME", "ORBIT"])
        self.assertEqual(kwargs["order_categories"], ["AO — INDIHOME CREATE"])
        self.assertEqual(kwargs["crm_order_types"], ["CREATE"])


if __name__ == "__main__":
    unittest.main()
