import inspect
import unittest
from pathlib import Path

import postgres_store
import web_app


class WorkOrderDispatchReconciliationTests(unittest.TestCase):
    def test_active_queue_uses_reporting_canonical_population(self):
        source = inspect.getsource(postgres_store.fetch_work_orders)

        self.assertIn("reporting_canonical_orders co", source)
        self.assertIn("co.final_status = 'STARTWORK'", source)
        self.assertIn("co.order_prefix in ('AO','MO','PDA','SC')", source)
        self.assertIn("co.order_category", source)
        self.assertIn("upper(trim(wo.area))", source)
        self.assertIn("'BELUM TERMAPPING'", source)

    def test_dispatch_template_exposes_hierarchical_progress_monitoring(self):
        template = (Path(__file__).parents[1] / "templates" / "work_orders.html").read_text(encoding="utf-8")

        self.assertIn("RINGKASAN TINDAKAN PER SA &amp; STO", template)
        self.assertIn("DETAIL PROGRESS INDIVIDUAL TEKNISI", template)
        self.assertIn("BRANCH PALANGKARAYA", template)
        self.assertIn("DONE AHR", template)
        self.assertIn("hierarchy-toggle", template)
        self.assertIn("WONUM {{ row.wonum }}", template)
        self.assertIn("STO / AREA", template)
        self.assertIn("MANJA", template)
        self.assertIn("Pendamping:", template)
        self.assertIn("Kendala:", template)
        self.assertIn("PRIORITAS", template)
        self.assertIn('name="order_prefix"', template)
        self.assertIn('name="product"', template)
        self.assertIn('name="order_category"', template)
        self.assertIn('name="crm_order_type"', template)

    def test_hierarchy_aggregates_canonical_orders_by_sa_and_sto(self):
        source = inspect.getsource(postgres_store.fetch_work_order_progress_by_sa_sto)

        self.assertIn("reporting_canonical_orders co", source)
        self.assertIn("group by 1,2", source)
        self.assertIn("co.final_status = 'STARTWORK'", source)
        self.assertIn("co.final_status = 'COMPWORK'", source)

    def test_canonical_refresh_backfills_valid_work_order_area(self):
        source = inspect.getsource(postgres_store.refresh_bima_kpro_reporting_canonical)

        self.assertIn("update {schema}.reporting_canonical_orders co", source)
        self.assertIn("area = upper(trim(wo.area))", source)
        self.assertIn("wo.order_key = co.work_order_no", source)

    def test_assignment_notification_can_be_disabled(self):
        source = inspect.getsource(web_app.work_order_assign)
        dispatch_template = (Path(__file__).parents[1] / "templates" / "work_orders.html").read_text(encoding="utf-8")
        detail_template = (Path(__file__).parents[1] / "templates" / "work_order_detail.html").read_text(encoding="utf-8")

        self.assertIn('request.form.get("notify_telegram"', source)
        self.assertIn("if notify_telegram", source)
        self.assertIn('name="notify_telegram"', dispatch_template)
        self.assertIn("Assign Tanpa Telegram", dispatch_template)
        self.assertIn('name="notify_telegram"', detail_template)


if __name__ == "__main__":
    unittest.main()
