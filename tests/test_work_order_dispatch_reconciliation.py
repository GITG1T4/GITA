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

    def test_dispatch_template_exposes_flags_and_progress_roadmap(self):
        template = (Path(__file__).parents[1] / "templates" / "work_orders.html").read_text(encoding="utf-8")

        self.assertIn("Roadmap Progress per Flag Order", template)
        self.assertIn('name="order_prefix"', template)
        self.assertIn('name="product"', template)
        self.assertIn('name="order_category"', template)
        self.assertIn('name="crm_order_type"', template)
        self.assertIn("PS Hari Ini", template)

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
