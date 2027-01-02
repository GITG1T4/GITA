import time
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

import attendance_control
import web_app
from gita.work_orders import listing, live_version
from gita.work_orders.live_version import LiveVersion
from gita.work_orders.web import context_key, contexts

TODAY = date(2026, 12, 28)


def order(number, status="UNASSIGNED", promised=None, **extra):
    gap = (promised - TODAY).days if promised else None
    label = "" if gap is None else "H-" if gap < 0 else "HI" if gap == 0 else f"H+{gap}"
    return {"id": number, "order_code": f"AO-{number:03d}", "monitoring_status": status, "booking_date": promised,
            "manja_label": label, "is_kendala": status == "BLOCKED", **extra}


def context(rows, warnings=()):
    return {"live_version": "v1", "dispatch_cards": [{"category": "MO", "saldo": 7}], "visit_group": "VISIT", "open_visit_count": 2,
            "individual_sections": [{"service_area": "SA A", "technicians": [
                {"key": "0-11", "nik": "11", "name": "Contoh", "orders": rows[:2], "schedule": "MASUK", "active_count": 2, "sto": "PLK"}]}],
            "order_rows": rows, "search_rows": rows[-1:], "today": TODAY, "data_warnings": list(warnings), "monitoring_last_update": "10.00",
            "technician_kpis": {"available": True, "scheduled": 3, "no_wo": [1], "no_ps": []}}


class OrderListingTests(unittest.TestCase):
    def test_oldest_promise_comes_first_and_missing_promise_last(self):
        rows = [order(1), order(2, promised=TODAY), order(3, promised=TODAY - timedelta(days=4))]
        self.assertEqual([row["id"] for row in listing.select_rows(rows, "unassigned")], [3, 2, 1])

    def test_main_lists_never_count_an_order_twice(self):
        rows = [order(number, status) for number, status in enumerate(listing.STATUS_LABELS)]
        for row in rows:
            row["is_kendala"] = row["monitoring_status"] in {"BLOCKED", "QUEUE", "REJECTED"}
        counts = listing.count_kinds(rows)
        self.assertEqual(sum(counts[kind] for kind in ("unassigned", "working", "blocked", "done")), len(rows))

    def test_urgent_list_holds_only_open_urgent_orders(self):
        rows = [order(1, "ACCEPTED", priority="URGENT"), order(2, "BLOCKED", priority="URGENT"), order(3, "PS", priority="URGENT"),
                order(4, "ACCEPTED", priority="HIGH"), order(5, "ACCEPTED", priority="NORMAL"), order(6)]
        self.assertEqual([row["id"] for row in listing.select_rows(rows, "urgent")], [1, 2])
        self.assertEqual(listing.count_kinds(rows)["urgent"], 2)

    def test_promise_text_is_plain(self):
        self.assertEqual(listing.describe_promise(order(1, promised=TODAY - timedelta(days=2)), TODAY), ("Lewat 2 hari", "late"))
        self.assertEqual(listing.describe_promise({"booking_date": datetime(2026, 12, 28, 15), "manja_display": "28/12/2026 15:00"}, TODAY), ("Hari ini 15.00", "today"))
        self.assertEqual(listing.describe_promise({}, TODAY), ("Belum ada janji", "none"))

    def test_cache_never_serves_data_older_than_the_open_page(self):
        cache = listing.ContextCache()
        saved_at = cache.store("a", {"value": 1})
        self.assertEqual(cache.fetch("a", saved_at), {"value": 1})
        self.assertIsNone(cache.fetch("a", saved_at + 1))
        self.assertIsNone(cache.fetch("b", 0))


class OrderEndpointTests(unittest.TestCase):
    def setUp(self):
        contexts.entries.clear()
        self.addCleanup(contexts.entries.clear)
        self.client = web_app.app.test_client()
        with self.client.session_transaction() as session:
            session.update(web_authenticated=True, web_username="uji-order", csrf_token="uji")
        guard = patch.object(web_app, "web_session_is_valid", return_value=True)
        guard.start()
        self.addCleanup(guard.stop)
        version = patch("gita.work_orders.web.read_live_version", return_value=LiveVersion("v1", False))
        self.read_version = version.start()
        self.addCleanup(version.stop)

    def post(self, path, data, prepared):
        with patch.dict(web_app.app.extensions, {"work_order_context": lambda: prepared}):
            return self.client.post("/ajax/work-orders/" + path, data=data, headers={"X-Requested-With": "XMLHttpRequest", "X-CSRF-Token": "uji"})

    def test_rows_are_sent_in_pages_of_twenty_five(self):
        rows = [order(number) for number in range(60)]
        response = self.post("rows", {"kind": "unassigned", "start": 50}, context(rows))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["total"], 60)
        self.assertEqual(response.json["html"].count("assign-trigger"), 10)

    def test_urgent_button_loads_the_urgent_rows(self):
        rows = [order(1, "ACCEPTED", priority="URGENT"), order(2, "ACCEPTED", priority="NORMAL")]
        response = self.post("rows", {"kind": "urgent", "start": 0}, context(rows))
        self.assertEqual((response.status_code, response.json["total"]), (200, 1))
        self.assertIn("Prioritas mendesak", response.json["html"])

    def test_technician_filter_and_customer_text_are_safe(self):
        rows = [order(1, customer_name="<script>x</script>"), order(2), order(3)]
        response = self.post("rows", {"technician": "0-11", "start": 0}, context(rows))
        self.assertEqual(response.json["total"], 2)
        self.assertNotIn("<script>", response.json["html"])

    def test_work_description_is_shown_safely_in_the_technician_list(self):
        rows = [order(1, description="Cabut ONT"), order(2, description="<b>Pasang ONT</b>")]
        html = self.post("rows", {"technician": "0-11", "start": 0}, context(rows)).json["html"]
        self.assertIn("Deskripsi: <strong>Cabut ONT</strong>", html)
        self.assertIn("&lt;b&gt;Pasang ONT&lt;/b&gt;", html)

    def test_missing_work_description_is_shown_as_a_dash(self):
        html = self.post("rows", {"technician": "0-11", "start": 0}, context([order(1)])).json["html"]
        self.assertIn("Deskripsi: <strong>-</strong>", html)

    def test_unknown_list_is_rejected_and_missing_data_is_not_zero(self):
        self.assertEqual(self.post("rows", {"kind": "drop", "start": 0}, context([])).status_code, 400)
        response = self.post("summary", {}, context([], warnings=["gagal"]))
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("counts", response.json)

    def test_summary_reports_the_longest_overdue_order(self):
        rows = [order(1, promised=TODAY - timedelta(days=3), sto2="PLK"), order(2, "BLOCKED")]
        summary = self.post("summary", {}, context(rows)).json
        self.assertEqual((summary["counts"]["due"], summary["counts"]["blocked"], summary["overdue"]), (1, 1, {"days": 3, "sto": "PLK"}))

    def test_orders_stay_readable_while_data_is_recalculated(self):
        self.read_version.return_value = LiveVersion("v2", True)
        self.assertEqual(self.post("summary", {}, context([order(1)])).status_code, 200)
        self.assertEqual(self.post("version", {}, None).json, {"ok": True, "version": "v2", "refreshing": True})

    def test_unreadable_source_is_reported_not_shown_as_zero(self):
        self.read_version.side_effect = live_version.VersionUnavailable("putus")
        for path in ("summary", "version"):
            response = self.post(path, {}, context([order(1)]))
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("counts", response.json)

    def test_rows_bring_every_figure_shown_on_the_page(self):
        page = self.post("rows", {"kind": "all", "start": 0}, context([order(1), order(2, "BLOCKED")])).json["page"]
        self.assertEqual((page["version"], page["updated"], page["idle"]), ("v1", "10.00", 1))
        self.assertEqual((page["counts"]["unassigned"], page["counts"]["blocked"], page["counts"]["found"]), (1, 1, 1))
        self.assertIn("MO (7 aktif)", page["groups_html"])
        self.assertIn("2 order", page["free_html"])

    def test_saved_rows_are_reused_only_for_the_same_data_version(self):
        with web_app.app.test_request_context("/ajax/work-orders/rows"):
            contexts.store(context_key("v1"), context([order(1)]))
        fresh = context([order(1), order(2)])
        self.assertEqual(self.post("rows", {"start": 0, "version": "v1"}, fresh).json["total"], 1)
        self.read_version.return_value = LiveVersion("v2", False)
        self.assertEqual(self.post("rows", {"start": 0}, fresh).json["total"], 2)

    def test_visitors_cannot_read_the_data_version(self):
        response = web_app.app.test_client().post("/ajax/work-orders/version", headers={"X-Requested-With": "XMLHttpRequest"})
        self.assertNotEqual(response.status_code, 200)

    def test_visitors_cannot_read_orders(self):
        response = web_app.app.test_client().post("/ajax/work-orders/rows", data={"start": 0}, headers={"X-Requested-With": "XMLHttpRequest"})
        self.assertNotEqual(response.status_code, 200)


class LiveVersionTests(unittest.TestCase):
    def read(self, status="READY", source="a", marks=("2027-01-02", 5)):
        with patch.object(live_version.bima_hybrid_store, "health", return_value={"status": status, "version": source}), \
                patch.object(live_version.postgres_store, "fetch_assignment_activity_marks", return_value=marks):
            return live_version.read_live_version()

    def test_version_moves_with_source_assignment_and_technician_update(self):
        labels = {self.read().label, self.read(source="b").label, self.read(marks=("2027-01-03", 5)).label, self.read(marks=("2027-01-02", 6)).label}
        self.assertEqual(len(labels), 4)
        self.assertEqual(self.read().label, self.read().label)

    def test_recalculation_is_flagged_and_lost_connection_is_an_error(self):
        self.assertTrue(self.read(status="PROCESSING").refreshing)
        self.assertFalse(self.read().refreshing)
        with self.assertRaises(live_version.VersionUnavailable):
            self.read(status="UNAVAILABLE")


class AutomaticRefreshSessionTests(unittest.TestCase):
    def last_seen_after(self, headers):
        quiet_since = int(time.time()) - 600
        with web_app.app.test_request_context("/ajax/work-orders/version", headers=headers):
            web_app.session.update(web_started_at=quiet_since, web_last_seen_at=quiet_since, web_client=web_app.client_fingerprint())
            self.assertTrue(web_app.web_session_is_valid())
            return web_app.session["web_last_seen_at"] - quiet_since

    def test_automatic_refresh_does_not_extend_an_idle_session(self):
        self.assertEqual(self.last_seen_after({"X-Automatic-Refresh": "1"}), 0)
        self.assertGreaterEqual(self.last_seen_after({}), 600)


class OrderPageTests(unittest.TestCase):
    def test_silent_assignment_is_marked_after_two_hours(self):
        now = datetime.now(web_app.bot.LOCAL_TIMEZONE)
        rows = [{"id": number, "product": "INDIHOME", "order_prefix": "AO", "service_area": "SA PALANGKARAYA", "sto2": "PLK", "assignment_status": "PROGRESS",
                 "kpro_status": "STARTWORK", "status_updated_at": now - timedelta(hours=hours)} for number, hours in ((1, 1), (2, 3))]
        with web_app.app.test_request_context("/dispatch"), \
             patch.object(web_app.postgres_store, "fetch_work_orders", side_effect=[{"rows": rows}, {"rows": []}, {"rows": []}]), \
             patch.object(web_app.postgres_store, "fetch_work_order_filter_options", return_value={}), \
             patch.object(web_app.postgres_store, "fetch_active_technicians", return_value=[]), \
             patch.object(web_app.postgres_store, "fetch_jadwal_kehadiran_for_month", return_value=[]):
            prepared = web_app.work_orders_page(_context_only=True)
        self.addCleanup(contexts.entries.clear)
        self.assertEqual([row["id"] for row in listing.select_rows(prepared["order_rows"], "stale")], [2])


class LighterPageDataTests(unittest.TestCase):
    def test_each_technician_is_sent_once_on_the_home_page(self):
        technicians = [{"id": 1, "nik": "1", "full_name": "Contoh", "service_area": "PALANGKARAYA", "sto": "PLK", "job_id_real": "TEKNISI_B2C", "mitra": "TELKOM AKSES"}]
        hierarchy = web_app.build_partner_personnel_hierarchy(technicians, [])
        branch = hierarchy["matrix_rows"][0]
        self.assertEqual([hierarchy["people"][index]["nik"] for index in branch["people"]], ["1"])
        self.assertLess(len(hierarchy["people"]), len(hierarchy["matrix_rows"]))
        self.assertNotIn("technicians", branch)

    def test_trips_cover_only_their_own_dates_and_people(self):
        trips = [
            {"nik": "11, 12", "tanggal_mulai": TODAY, "tanggal_selesai": TODAY, "lokasi": "A", "status": "APPROVED"},
            {"nik": "11", "tanggal_mulai": TODAY, "tanggal_selesai": TODAY, "lokasi": "B", "status": "REJECTED"},
        ]
        self.assertEqual(attendance_control.trips_on(TODAY, trips), {"11": ["A | 28/12–28/12/2026"], "12": ["A | 28/12–28/12/2026"]})
        self.assertEqual(attendance_control.trips_on(TODAY + timedelta(days=1), trips), {})
