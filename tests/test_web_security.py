import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask, jsonify, render_template_string

import web_security
from web_security import LoginThrottle


def build_app():
    app = Flask(__name__)
    app.secret_key = "test-only"
    web_security.install(app)

    @app.post("/form")
    def form_write():
        return "saved"

    @app.post("/api/json")
    def json_write():
        return jsonify(ok=True)

    @app.get("/page")
    def page():
        return render_template_string('<script nonce="{{ csp_nonce() }}">1</script>{{ csrf_token() }}')

    @app.get("/miniapp/demo")
    def miniapp():
        return "miniapp"

    @app.get("/cached")
    def cached():
        response = app.make_response("cached")
        response.headers["Content-Security-Policy"] = "default-src 'none'"
        return response

    return app


class CsrfTests(unittest.TestCase):
    def setUp(self):
        self.client = build_app().test_client()
        with self.client.session_transaction() as session:
            session["csrf_token"] = "valid-token"

    def test_cross_origin_post_is_rejected_even_with_token(self):
        response = self.client.post("/form", data={"csrf_token": "valid-token"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(response.status_code, 403)

    def test_form_without_token_fails_soft_with_reload_redirect(self):
        response = self.client.post("/form", headers={"Referer": "http://localhost/page"})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["Location"], "/page")

    def test_stale_redirect_never_leaves_the_site(self):
        for referer in ["http://localhost//evil.example/phish", "http://localhost/\\evil.example"]:
            response = self.client.post("/form", headers={"Referer": referer})
            self.assertEqual(response.headers["Location"], "/", referer)

    def test_form_with_valid_token_passes(self):
        self.assertEqual(self.client.post("/form", data={"csrf_token": "valid-token"}).status_code, 200)
        self.assertEqual(self.client.post("/form", headers={"X-CSRF-Token": "valid-token"}).status_code, 200)

    def test_same_origin_json_passes_and_originless_json_is_refused(self):
        self.assertEqual(self.client.post("/api/json", json={}, headers={"Origin": "http://localhost"}).status_code, 200)
        self.assertEqual(self.client.post("/api/json", json={}).status_code, 400)

    def test_signed_telegram_request_skips_cookie_csrf(self):
        self.assertEqual(self.client.post("/form", headers={"X-Telegram-Init-Data": "signed"}).status_code, 200)


class HeaderTests(unittest.TestCase):
    def setUp(self):
        self.client = build_app().test_client()

    def test_security_headers_and_nonce_match_rendered_script(self):
        response = self.client.get("/page")
        policy = response.headers["Content-Security-Policy"]
        nonce = re.search(r'nonce="([^"]+)"', response.get_data(as_text=True)).group(1)
        self.assertIn(f"'nonce-{nonce}'", policy)
        for directive in ["base-uri 'self'", "form-action 'self'", "frame-ancestors 'none'", "object-src 'none'"]:
            self.assertIn(directive, policy)
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("max-age=", response.headers["Strict-Transport-Security"])
        self.assertEqual(response.headers["X-Robots-Tag"], "noindex, nofollow, noai")
        self.assertEqual(response.headers["Cross-Origin-Opener-Policy"], "same-origin")
        self.assertEqual(response.headers["Cross-Origin-Resource-Policy"], "same-origin")

    def test_miniapp_can_be_framed_only_by_telegram_web(self):
        response = self.client.get("/miniapp/demo")
        self.assertIn("frame-ancestors https://web.telegram.org", response.headers["Content-Security-Policy"])
        self.assertNotIn("X-Frame-Options", response.headers)

    def test_deliberate_headers_are_not_overwritten(self):
        self.assertEqual(self.client.get("/cached").headers["Content-Security-Policy"], "default-src 'none'")


class LoginThrottleTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = Path(self.folder.name) / "throttle.sqlite3"

    def tearDown(self):
        self.folder.cleanup()

    def test_username_locks_after_repeated_failures_and_success_resets(self):
        throttle = LoginThrottle(max_failures=3, store_path=self.store)
        for _ in range(3):
            throttle.record_failure("Admin", "10.0.0.1")
        self.assertGreater(throttle.seconds_until_unlocked("admin", "10.0.0.2"), 0)
        throttle.record_success("admin", "10.0.0.2")
        self.assertEqual(throttle.seconds_until_unlocked("admin", "10.0.0.2"), 0)

    def test_other_username_on_shared_ip_is_not_locked(self):
        throttle = LoginThrottle(max_failures=3, store_path=self.store)
        for _ in range(3):
            throttle.record_failure("admin", "10.0.0.1")
        self.assertEqual(throttle.seconds_until_unlocked("operator", "10.0.0.1"), 0)

    def test_failures_on_two_workers_add_up_to_one_lock(self):
        first_worker = LoginThrottle(max_failures=3, store_path=self.store)
        second_worker = LoginThrottle(max_failures=3, store_path=self.store)
        first_worker.record_failure("admin", "10.0.0.1")
        second_worker.record_failure("admin", "10.0.0.1")
        first_worker.record_failure("admin", "10.0.0.1")
        self.assertGreater(second_worker.seconds_until_unlocked("admin", "10.0.0.9"), 0)

    def test_old_failures_outside_window_do_not_count(self):
        throttle = LoginThrottle(max_failures=2, window_seconds=60, store_path=self.store)
        with patch("web_security.time.time", return_value=1000):
            throttle.record_failure("admin", "10.0.0.1")
        with patch("web_security.time.time", return_value=1100):
            throttle.record_failure("admin", "10.0.0.1")
            self.assertEqual(throttle.seconds_until_unlocked("admin", "10.0.0.1"), 0)


class LoginRedirectTests(unittest.TestCase):
    def test_open_redirect_variants_are_rejected(self):
        import web_app
        for target in ["//evil.example", "/\\evil.example", "https://evil.example", "/\tevil", ""]:
            self.assertFalse(web_app.is_safe_login_target(target), target)
        self.assertTrue(web_app.is_safe_login_target("/work-orders?date=2026-12-05"))


if __name__ == "__main__":
    unittest.main()
