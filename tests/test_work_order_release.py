import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import postgres_store as store
import web_app as web


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.order = dict(id=1, latest_assignment_id=2, wonum="WO1", sc_order="AO1", kpro_status="STARTWORK")
        self.assignment = dict(id=2, work_order_id=1, active=True, status="ASSIGNED",
            main_technician_id=3, partner_technician_id=4, main_technician_chat_id="111",
            partner_technician_chat_id="222", main_technician_name="Main", partner_technician_name="Partner")

    def database(self, canonical=None):
        cur = MagicMock()
        rows = iter([self.order, self.assignment])
        def fetch():
            row = next(rows)
            cur.description = [SimpleNamespace(name=k) for k in row]
            return tuple(row.values())
        cur.fetchone.side_effect = fetch
        cur.fetchall.return_value = canonical or []
        connection = MagicMock()
        connection.__enter__.return_value.cursor.return_value.__enter__.return_value = cur
        return connection, cur

    def release(self, canonical=None):
        conn, cur = self.database(canonical)
        with patch.object(store, "is_write_enabled", return_value=True), patch.object(store, "_connect", return_value=conn):
            result = store.release_work_order_assignment(1, assignment_id=2, reason="Rotasi tim", actor="admin")
        return result, cur

    def test_release_preserves_history_and_source_status(self):
        result, cur = self.release()
        self.assertFalse(result["active"])
        self.assertEqual(result["partner_technician_id"], 4)
        queries = "\n".join(str(c.args[0]) for c in cur.execute.call_args_list)
        self.assertIn("'RELEASED'", queries)
        self.assertIn("latest_assignment_id = null", queries)
        self.assertIn("previous_status", str(cur.execute.call_args_list[-1]))
        self.assertNotIn("delete ", queries.lower())
        self.assertNotIn("set kpro_status", queries)
        self.assertNotIn("update {}.reporting_canonical_orders", queries)

    def test_reason_required_before_database(self):
        with self.assertRaises(ValueError):
            store.release_work_order_assignment(1, assignment_id=2, reason="  ", actor="admin")

    def test_stale_page_or_duplicate_release_rejected(self):
        for latest in (None, 9):
            self.order["latest_assignment_id"] = latest
            with self.assertRaisesRegex(ValueError, "berubah"):
                self.release()

    def test_terminal_source_or_assignment_rejected(self):
        for status in ("PS", "COMPWORK", "COMPLETE", "CANCELLED"):
            self.order["kpro_status"] = status
            with self.assertRaises(ValueError):
                self.release()
        self.order["kpro_status"] = "STARTWORK"
        self.assignment["status"] = "PS"
        with self.assertRaises(ValueError):
            self.release()

    def test_canonical_ps_rejected_even_when_local_order_stale(self):
        for row in [("COMPWORK", None), ("COMPWORK", "2026-09-02"), ("PS", None), ("CANCELLED", None), (" compwork ", None)]:
            with self.assertRaises(ValueError):
                self.release([row])

    def test_startwork_with_fallback_ps_date_can_be_released(self):
        # WO061250327: both sources STARTWORK; ps_at holds Date Modified.
        result, _ = self.release([("STARTWORK", "2026-08-08 11:43:32")])
        self.assertEqual(result["status"], "RELEASED")
        self.assertFalse(result["active"])

    def test_terminal_match_still_blocks_when_another_match_is_startwork(self):
        with self.assertRaises(ValueError):
            self.release([("STARTWORK", "2026-08-08"), ("COMPWORK", None)])

    def test_old_progress_rejected_before_insert(self):
        conn, cur = self.database()
        cur.fetchone.side_effect = None
        cur.fetchone.return_value = (None,)
        with patch.object(store, "is_write_enabled", return_value=True), patch.object(store, "_connect", return_value=conn):
            with self.assertRaisesRegex(ValueError, "dilepas/diganti"):
                store.insert_work_order_update(2, status_code="OTW")
        self.assertEqual(cur.execute.call_count, 1)

    def client(self, auth=True):
        client = web.app.test_client()
        with client.session_transaction() as session:
            if auth:
                session["web_authenticated"] = True
                session["web_username"] = web.WEB_LOGIN_USERNAME
            session["release_assignment_csrf"] = "test-token"
        return client

    def test_csrf_and_anonymous_requests_cannot_release(self):
        with patch.object(web, "WEB_AUTH_ENABLED", False), patch.object(store, "release_work_order_assignment") as release:
            self.assertEqual(self.client(False).post("/work-orders/1/release").status_code, 403)
            self.assertEqual(self.client().post("/work-orders/1/release", data={"csrf_token": "wrong"}).status_code, 403)
            release.assert_not_called()

    def test_confirmation_required(self):
        with patch.object(web, "WEB_AUTH_ENABLED", False), patch.object(store, "release_work_order_assignment") as release:
            self.client().post("/work-orders/1/release", data={"csrf_token": "test-token", "assignment_id": "2"})
            release.assert_not_called()

    def test_template_has_separate_release_form_and_audit_history(self):
        with web.app.test_request_context("/work-orders/1"):
            rendered = web.render_template("work_order_detail.html", work_order={
                **self.order, "active_assignment": self.assignment, "updates": [],
                "assignments": [self.assignment], "events": []}, technicians=[],
                release_assignment_csrf="test-token", refresh_options=[])
        self.assertIn('action="/work-orders/1/release"', rendered)
        self.assertIn('name="reason"', rendered)
        self.assertIn('name="confirm_release"', rendered)
        self.assertIn("Audit Event", rendered)
        self.assertEqual(rendered.count("<form "), rendered.count("</form>"))

    def test_both_technicians_notified_even_if_first_fails(self):
        telegram = SimpleNamespace(send_message=AsyncMock(side_effect=[RuntimeError("test failure"), None]))
        assignment = {**self.assignment, "release_reason": "<Rotasi>", "released_by": "admin"}
        with patch.object(web, "run_telegram_task", side_effect=lambda f: asyncio.run(f(telegram))):
            result = web.send_work_order_release_notification(assignment)
        self.assertEqual(result, {"sent": 1, "failed": 1, "recipients": 2})
        calls = telegram.send_message.call_args_list
        self.assertEqual([c.kwargs["chat_id"] for c in calls], ["111", "222"])
        self.assertIn("&lt;Rotasi&gt;", calls[1].kwargs["text"])

    def test_committed_release_not_reported_failed_on_telegram_error(self):
        with patch.object(web, "WEB_AUTH_ENABLED", False), patch.object(store, "release_work_order_assignment", return_value=self.assignment), patch.object(web, "send_work_order_release_notification", side_effect=RuntimeError("offline")), patch.object(web, "log_web_action"):
            client = self.client()
            response = client.post("/work-orders/1/release", data={"csrf_token": "test-token", "assignment_id": "2", "confirm_release": "1", "reason": "Rotasi"})
            self.assertEqual(response.status_code, 302)
            with client.session_transaction() as session:
                self.assertTrue(any("Assignment tim dilepas" in msg for _, msg in session["_flashes"]))

    def test_api_release_uses_existing_service_and_requires_confirmation(self):
        payload=dict(csrf_token='test-token',assignment_id='2',confirm_release='1',reason='Rotasi')
        with patch.object(web,'WEB_AUTH_ENABLED',False),patch.object(store,'release_work_order_assignment',return_value=self.assignment) as release,patch.object(web,'send_work_order_release_notification',return_value=dict(sent=2,failed=0,recipients=2)),patch.object(web,'log_web_action'):
            response=self.client().post('/api/bima-kpro-report/1/release',data=payload)
            self.assertEqual(response.status_code,200);self.assertTrue(response.json['ok'])
            release.assert_called_once_with(1,assignment_id=2,reason='Rotasi',actor=web.WEB_LOGIN_USERNAME)
        with patch.object(web,'WEB_AUTH_ENABLED',False),patch.object(store,'release_work_order_assignment') as release:
            self.assertEqual(self.client().post('/api/bima-kpro-report/1/release',data={**payload,'confirm_release':'0'}).status_code,400)
            self.assertEqual(self.client().post('/api/bima-kpro-report/1/release',data={**payload,'csrf_token':'wrong'}).status_code,403)
            self.assertEqual(self.client(False).post('/api/bima-kpro-report/1/release',data=payload).status_code,403)
            release.assert_not_called()

    def test_api_stale_or_terminal_release_is_conflict(self):
        with patch.object(web,'WEB_AUTH_ENABLED',False),patch.object(store,'release_work_order_assignment',side_effect=ValueError('Assignment berubah')),patch.object(web,'send_work_order_release_notification') as notify:
            response=self.client().post('/api/bima-kpro-report/1/release',data=dict(csrf_token='test-token',assignment_id='2',confirm_release='1',reason='Rotasi'))
            self.assertEqual(response.status_code,409);self.assertFalse(response.json['ok']);notify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
