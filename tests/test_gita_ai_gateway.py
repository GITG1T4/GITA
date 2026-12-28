import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from flask import Flask, render_template_string, session

from gita.web import ai_gateway, data_guard

TOKEN = "g" * 48
AJAX = {"X-Requested-With": "XMLHttpRequest"}


class FakeReply:
    def __init__(self, payload, status=200, content_type="application/json"):
        self.status = status
        self.body = json.dumps(payload).encode()
        self.headers = {"Content-Type": content_type}

    def read(self, limit):
        return self.body[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class GitaAiGatewayTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        token_file = Path(self.folder.name) / "gateway.token"
        token_file.write_text(TOKEN, encoding="utf-8")
        self.environment = patch.dict(os.environ, {"GITA_AI_GATEWAY_TOKEN_FILE": str(token_file),
                                                   "WEB_LOGIN_USERNAME": "noe",
                                                   "GITA_AI_ROLES": "leader.plk:LEADER:SA-PALANGKARAYA|SA-BORNEO|bad"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        for limiter in (data_guard.rate_limiter, ai_gateway.chat_limiter):
            allow = patch.object(limiter, "allow", return_value=True)
            allow.start()
            self.addCleanup(allow.stop)
        app = Flask(__name__)
        app.secret_key = "test"
        app.register_blueprint(data_guard.ajax)
        ai_gateway.install(app)
        self.client = app.test_client()
        self.sent = []
        self.reply = FakeReply({"job": "CHAT-0123456789AB"})
        opener = patch.object(ai_gateway.service_opener, "open", side_effect=self.fake_open)
        opener.start()
        self.addCleanup(opener.stop)

    def tearDown(self):
        self.folder.cleanup()

    def fake_open(self, outgoing, timeout):
        self.sent.append(outgoing)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def sign_in(self, username):
        with self.client.session_transaction() as session:
            session["web_authenticated"] = True
            session["web_username"] = username

    def ask(self, message="Halaman ini untuk apa?"):
        return self.client.post("/ajax/gita-ai/chat", json=dict(message=message, page=dict(endpoint="dashboard")),
                                headers=AJAX)

    def test_requires_signed_in_mapped_account(self):
        self.assertEqual(self.ask().status_code, 403)
        self.sign_in("tamu")
        self.assertEqual(self.ask().status_code, 403)
        self.assertEqual(self.sent, [])

    def test_hsa_question_is_relayed_with_gateway_identity(self):
        self.sign_in("noe")
        response = self.ask("  Analisis PS/RE hari ini  ")
        self.assertEqual(response.get_json(), {"job": "CHAT-0123456789AB"})
        outgoing = self.sent[0]
        self.assertEqual(outgoing.full_url, "http://127.0.0.1:8775/gateway/chat")
        self.assertEqual(outgoing.get_header("X-aihq-gateway"), TOKEN)
        self.assertEqual((outgoing.get_header("X-gita-user"), outgoing.get_header("X-gita-role")), ("noe", "HSA"))
        self.assertEqual(json.loads(outgoing.data)["message"], "Analisis PS/RE hari ini")

    def test_leader_scope_comes_from_server_configuration_only(self):
        self.sign_in("leader.plk")
        self.ask()
        self.assertEqual(self.sent[0].get_header("X-gita-role"), "LEADER")
        self.assertEqual(self.sent[0].get_header("X-gita-scopes"), "SA-PALANGKARAYA,SA-BORNEO")
        for path in ("/ajax/gita-ai/office/state", "/ajax/gita-ai/office/events?after=0"):
            self.assertEqual(self.client.get(path, headers=AJAX).status_code, 403)
        command = dict(action="approve", id="approve-0001", task="TASK-0123456789", generation="1")
        self.assertEqual(self.client.post("/ajax/gita-ai/office/command", json=command, headers=AJAX).status_code, 403)
        self.assertEqual(self.client.get("/virtual-office/report/TASK-0123456789.md").status_code, 404)
        self.assertEqual(len(self.sent), 1)

    def test_invalid_requests_never_reach_the_service(self):
        self.sign_in("noe")
        self.assertEqual(self.ask("x" * 601).status_code, 400)
        self.assertEqual(self.client.get("/ajax/gita-ai/chat/../../etc", headers=AJAX).status_code, 404)
        self.assertEqual(self.client.get("/ajax/gita-ai/chat/CHAT-123", headers=AJAX).status_code, 404)
        self.assertEqual(self.client.post("/ajax/gita-ai/office/command", json=dict(action="reset"),
                                          headers=AJAX).status_code, 400)
        self.assertEqual(self.client.post("/ajax/gita-ai/chat", json=dict(message="Halo")).status_code, 400)
        self.assertEqual(self.sent, [])

    def test_missing_token_or_service_down_fails_soft(self):
        self.sign_in("noe")
        self.reply = URLError("down")
        response = self.ask()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("8775", response.get_data(as_text=True))
        with patch.dict(os.environ, {"GITA_AI_GATEWAY_TOKEN_FILE": str(Path(self.folder.name) / "missing")}):
            self.assertEqual(self.ask().status_code, 503)

    def test_service_errors_are_translated(self):
        self.sign_in("noe")
        self.reply = HTTPError("http://127.0.0.1:8775/gateway/office/command", 409, "Conflict", {}, None)
        response = self.client.post("/ajax/gita-ai/office/command", headers=AJAX,
                                    json=dict(action="approve", id="approve-0001", task="TASK-0123456789", generation="1"))
        self.assertEqual(response.status_code, 409)
        self.assertIn("status tugas", response.get_json()["error"])

    def test_office_approval_is_audited(self):
        self.sign_in("noe")
        self.reply = FakeReply({"task": "TASK-0123456789"})
        with self.assertLogs("audit", level="INFO") as logs:
            response = self.client.post("/ajax/gita-ai/office/command", headers=AJAX,
                                        json=dict(action="approve", id="approve-0001", task="TASK-0123456789",
                                                  generation="1"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("action=approve", logs.output[0])

    def test_assistant_is_hidden_without_gateway_token(self):
        self.sign_in("noe")
        render = "{{ gita_ai_enabled }}/{{ gita_ai_office }}"
        with self.client.application.test_request_context():
            session["web_authenticated"] = True
            session["web_username"] = "noe"
            with patch.object(ai_gateway, "service_is_reachable", return_value=True):
                self.assertEqual(render_template_string(render), "True/True")
            with patch.object(ai_gateway, "service_is_reachable", return_value=False):
                self.assertEqual(render_template_string(render), "False/True")
            with patch.dict(os.environ, {"GITA_AI_GATEWAY_TOKEN_FILE": str(Path(self.folder.name) / "missing")}):
                self.assertEqual(render_template_string(render), "False/False")

    def test_virtual_office_page_is_hsa_only(self):
        self.sign_in("leader.plk")
        self.assertEqual(self.client.get("/virtual-office").status_code, 403)
        self.sign_in("noe")
        with patch.object(ai_gateway, "render_template", return_value="office"):
            self.assertEqual(self.client.get("/virtual-office").get_data(as_text=True), "office")
        self.assertEqual(self.client.get("/virtual-office/report/..%2Fx.md").status_code, 404)


if __name__ == "__main__":
    unittest.main()
