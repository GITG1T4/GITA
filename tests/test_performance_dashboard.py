import inspect
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import postgres_store
import web_app


class PerformanceDashboardTests(unittest.TestCase):
    def test_canonical_query_uses_separate_re_ps_and_wfm_status_dates(self):
        source = inspect.getsource(postgres_store.fetch_performance_dashboard)

        self.assertIn("count(distinct canonical_order_id)", source)
        self.assertIn("re_at::date between %s and %s", source)
        self.assertIn("ps_at::date between %s and %s", source)
        self.assertIn("status_at::date between %s and %s", source)
        self.assertIn("final_status = 'COMPWORK'", source)
        self.assertIn("final_status in ('WORKFAIL','CANCLWORK')", source)
        self.assertIn("technician_nik", source)
        self.assertIn("ps_by_category", source)
        self.assertIn("technician_rows", source)
        self.assertIn("active_days", source)

    def test_reporting_detail_wfm_uses_status_date(self):
        source = inspect.getsource(postgres_store.fetch_bima_kpro_reporting_details)

        self.assertIn(
            "status_at::date = %s and final_status in ('WORKFAIL','CANCLWORK')",
            source,
        )

    def test_navigation_and_template_expose_performance_dashboard(self):
        base = (Path(__file__).parents[1] / "templates" / "base.html").read_text(encoding="utf-8")
        template = (Path(__file__).parents[1] / "templates" / "performance_dashboard.html").read_text(encoding="utf-8")

        self.assertIn("Dashboard Performansi", base)
        self.assertIn("PS/RE", template)
        self.assertIn("Produktivitas teknisi", template)
        self.assertIn("WORKFAIL + CANCLWORK", template)
        self.assertIn("Top produktivitas teknisi", template)
        self.assertIn("Performa per Service Area", template)
        self.assertIn("performanceTrendChart", template)
        self.assertIn('name="start_date"', template)
        self.assertIn("PS per kategori order", template)
        self.assertIn("Produktivitas PS per kategori", template)
        self.assertIn('id="productivitySearch"', template)
        self.assertIn('id="productivitySa"', template)
        self.assertIn('id="productivitySto"', template)
        self.assertIn('id="productivityCategory"', template)
        self.assertIn('data-sa=', template)
        self.assertIn('selectedSa', template)
        self.assertIn("filterProductivityTable", template)
        self.assertNotIn("})();\n  const productivitySearch", template)
        self.assertIn('class:"value-label"', template)
        self.assertIn('toLocaleString("id-ID"', template)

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

    def test_date_range_overrides_period_shortcut(self):
        store = MagicMock()
        store.fetch_work_order_filter_options.return_value = {}
        store.fetch_performance_dashboard.return_value = {"summary": {}, "areas": [], "top_technicians": [], "ps_by_category": [], "technician_rows": [], "trends": []}
        with (
            patch.object(web_app, "postgres_store", store),
            patch.object(web_app, "web_db_read_enabled", return_value=True),
            web_app.app.test_request_context("/performance?period=month&date=2026-07-15&start_date=2026-08-26&end_date=2026-09-25"),
            patch.object(web_app, "render_template", return_value="ok"),
        ):
            self.assertEqual(web_app.performance_dashboard_page(), "ok")
        kwargs = store.fetch_performance_dashboard.call_args.kwargs
        self.assertEqual(kwargs["start_date"], date(2026, 8, 26))
        self.assertEqual(kwargs["end_date"], date(2026, 9, 25))
        self.assertEqual(kwargs["grain"], "day")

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
