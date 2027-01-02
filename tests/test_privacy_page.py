import unittest
from unittest.mock import patch

import web_app


class PrivacyPageTests(unittest.TestCase):
    def setUp(self):
        self.client = web_app.app.test_client()

    def test_public_page_opens_without_login(self):
        with patch.object(web_app, "WEB_AUTH_ENABLED", True), patch.object(web_app, "web_auth_is_configured", return_value=True):
            response = self.client.get("/privasi")
            guarded = self.client.get("/master-teknisi")
        page = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Kebijakan Privasi ONT Automation", page)
        self.assertNotIn("@gmail", page)
        self.assertNotIn("<script", page)
        self.assertEqual(guarded.status_code, 302)
        self.assertIn("/login", guarded.headers["Location"])

    def test_security_headers(self):
        response = self.client.get("/privasi")
        for name in ("Content-Security-Policy", "X-Frame-Options", "X-Content-Type-Options", "Strict-Transport-Security", "Referrer-Policy"):
            self.assertIn(name, response.headers)
        self.assertEqual(response.headers["X-Robots-Tag"], "noindex, nofollow, noai")


if __name__ == "__main__":
    unittest.main()
