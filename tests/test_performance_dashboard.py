import inspect
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import postgres_store
import web_app


class PerformanceDashboardTests(unittest.TestCase):
    def test_canonical_query_uses_separate_re_and_ps_dates(self):
        source = inspect.getsource(postgres_store.fetch_performance_dashboard)

        self.assertIn("count(distinct canonical_order_id)", source)
        self.assertIn("re_at::date between %s and %s", source)
        self.assertIn("ps_at::date between %s and %s", source)
        self.assertIn("final_status = 'COMPWORK'", source)
        self.assertIn("final_status in ('WORKFAIL','CANCLWORK')", source)
        self.assertIn("technician_nik", source)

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
        )


if __name__ == "__main__":
    unittest.main()
