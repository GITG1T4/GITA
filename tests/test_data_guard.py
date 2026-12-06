import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask, jsonify

from gita.web import data_guard


class SharedRateLimiterTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = Path(self.folder.name) / "rate.sqlite3"

    def tearDown(self):
        self.folder.cleanup()

    def test_two_workers_share_one_budget_per_account(self):
        first_worker = data_guard.AccountRateLimiter(3, self.store)
        second_worker = data_guard.AccountRateLimiter(3, self.store)
        decisions = [first_worker.allow("user:andi"), second_worker.allow("user:andi"), first_worker.allow("user:andi"), second_worker.allow("user:andi")]
        self.assertEqual(decisions, [True, True, True, False])
        self.assertTrue(second_worker.allow("user:budi"))

    def test_budget_resets_in_the_next_window(self):
        limiter = data_guard.AccountRateLimiter(1, self.store)
        with patch.object(data_guard.time, "time", return_value=600):
            self.assertTrue(limiter.allow("user:andi"))
            self.assertFalse(limiter.allow("user:andi"))
        with patch.object(data_guard.time, "time", return_value=660):
            self.assertTrue(limiter.allow("user:andi"))

    def test_unavailable_store_fails_open(self):
        limiter = data_guard.AccountRateLimiter(1, Path(self.folder.name) / "missing" / "rate.sqlite3")
        self.assertTrue(limiter.allow("user:andi"))


class AjaxGuardTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.limiter = data_guard.AccountRateLimiter(2, Path(self.folder.name) / "rate.sqlite3")
        blueprint = data_guard.Blueprint("ajax_probe", __name__, url_prefix="/ajax")
        blueprint.before_request(data_guard.guard_data_request)

        @blueprint.post("/rows")
        def rows():
            table = data_guard.read_table_request()
            return table.respond([], 0)

        blueprint.register_error_handler(data_guard.InvalidTableRequest, data_guard.reject_invalid_table_request)
        app = Flask(__name__)
        app.secret_key = "test"
        app.register_blueprint(blueprint)
        self.client = app.test_client()
        self.headers = {"X-Requested-With": "XMLHttpRequest"}
        self.form = {"draw": "1", "start": "0", "length": "25"}

    def tearDown(self):
        self.folder.cleanup()

    def test_request_without_ajax_marker_is_rejected(self):
        with patch.object(data_guard, "rate_limiter", self.limiter):
            self.assertEqual(self.client.post("/ajax/rows", data=self.form).status_code, 400)

    def test_unbounded_page_length_is_rejected(self):
        with patch.object(data_guard, "rate_limiter", self.limiter):
            response = self.client.post("/ajax/rows", data={**self.form, "length": "-1"}, headers=self.headers)
        self.assertEqual(response.status_code, 400)

    def test_account_over_budget_gets_429(self):
        with patch.object(data_guard, "rate_limiter", self.limiter):
            statuses = [self.client.post("/ajax/rows", data=self.form, headers=self.headers).status_code for _ in range(3)]
        self.assertEqual(statuses, [200, 200, 429])


if __name__ == "__main__":
    unittest.main()
