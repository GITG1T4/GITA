"""Opt-in SQL smoke test: only connection-local pg_temp tables, always rolled back."""
import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import postgres_store as store


@unittest.skipUnless(os.getenv("RUN_RELEASE_SQL_TEST") == "1", "requires PostgreSQL")
class ReleaseSQLTest(unittest.TestCase):
    def test_release_and_stale_callback_on_temporary_tables(self):
        conn = store._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("create temporary table work_orders (id bigint, latest_assignment_id bigint, wonum text, sc_order text, order_code text, kpro_status text, updated_at timestamptz)")
                cur.execute("create temporary table work_order_assignments (id bigint, work_order_id bigint, active boolean, status text, closed_at timestamptz, updated_at timestamptz)")
                cur.execute("create temporary table reporting_canonical_orders (canonical_order_id text, work_order_no text, final_status text, ps_at timestamptz)")
                cur.execute("create temporary table work_order_events (work_order_id bigint, assignment_id bigint, event_type text, actor text, detail text, raw_payload jsonb)")
                cur.execute("insert into pg_temp.work_orders values (1,2,'TEST-WO','TEST-AO','TEST-AO','STARTWORK',now())")
                cur.execute("insert into pg_temp.work_order_assignments values (2,1,true,'OTW',null,now())")
                cur.execute("insert into pg_temp.reporting_canonical_orders values ('TEST-AO','TEST-WO','STARTWORK','2026-08-08 11:43:32')")

            @contextmanager
            def borrowed():
                yield conn

            with patch.object(store, "_schema_name", return_value="pg_temp"), patch.object(store, "_connect", borrowed), patch.object(store, "is_write_enabled", return_value=True):
                with conn.cursor() as cur:
                    cur.execute("update pg_temp.reporting_canonical_orders set final_status='COMPWORK'")
                with self.assertRaises(ValueError):
                    store.release_work_order_assignment(1, assignment_id=2, reason="MUST REJECT PS", actor="TEST")
                with conn.cursor() as cur:
                    cur.execute("update pg_temp.reporting_canonical_orders set final_status='STARTWORK'")
                result = store.release_work_order_assignment(1, assignment_id=2, reason="SQL TEST", actor="TEST")
                self.assertFalse(result["active"])
                with self.assertRaises(ValueError):
                    store.insert_work_order_update(2, status_code="OTW")
                with self.assertRaises(ValueError):
                    store.release_work_order_assignment(1, assignment_id=2, reason="DOUBLE", actor="TEST")
            with conn.cursor() as cur:
                cur.execute("select latest_assignment_id, kpro_status from pg_temp.work_orders")
                self.assertEqual(cur.fetchone(), (None, "STARTWORK"))
                cur.execute("select status, active from pg_temp.work_order_assignments")
                self.assertEqual(cur.fetchone(), ("RELEASED", False))
                cur.execute("select event_type, detail from pg_temp.work_order_events")
                self.assertEqual(cur.fetchone(), ("RELEASED", "SQL TEST"))
        finally:
            conn.rollback()
            conn.close()


if __name__ == "__main__":
    unittest.main()
