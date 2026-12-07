import unittest,os
from unittest.mock import Mock,MagicMock,patch
import bima_hybrid_store as hs
import postgres_store as ps

class HybridStoreTests(unittest.TestCase):
 def setUp(self):
  self.flag=patch.dict(os.environ,BIMA_HYBRID_ENABLED='true');self.flag.start();self.addCleanup(self.flag.stop)
 def test_combined_loader_retains_kpro_and_uses_hybrid_for_bima(self):
  cursor=MagicMock();cursor.description=[];cursor.fetchall.return_value=[]
  conn=MagicMock();conn.__enter__.return_value.cursor.return_value.__enter__.return_value=cursor
  row={'raw_object':{'Workorder':'WO_TEST'},'integration':'WFM'}
  with patch.object(ps,'is_read_enabled',return_value=True),patch.object(ps,'_connect',return_value=conn),patch.object(hs,'effective_rows',return_value=[row]):
   self.assertEqual(ps.fetch_latest_integration_data_rows(['WFM','BIMA','KPRO']),[row])
   self.assertEqual(cursor.execute.call_args.args[1],['KPRO'])
 def test_bima_snapshot_loader_uses_same_materialized_rows(self):
  rows=[{'integration':'WFM','raw_object':{'Workorder':'WO_TEST'}}]
  with patch.object(ps,'is_read_enabled',return_value=True),patch.object(hs,'effective_rows',return_value=rows),patch.object(ps,'_connect') as db:
   self.assertIs(ps.fetch_latest_integration_snapshot(['WFM','BIMA']),rows);db.assert_not_called()
 def test_disabled_relation_uses_original_snapshot(self):
  with patch.dict(os.environ,BIMA_HYBRID_ENABLED='false'):
   db=Mock();db._schema_name.return_value='bot_sa';cur=Mock()
   result=hs.effective_relation(db,cur).as_string()
   self.assertIn('integration_data_rows',result);cur.execute.assert_not_called()
 def test_failed_projection_never_publishes_new_generation(self):
  db=MagicMock();db.is_write_enabled.return_value=True;db._schema_name.return_value='bot_sa'
  cursor=db.get_connection.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
  cursor.fetchone.return_value=(True,)
  db.refresh_bima_kpro_reporting_canonical_isolated.side_effect=RuntimeError('fixture failure')
  with patch.object(hs.Repository,'synchronize',return_value=dict(generation=2,projected_generation=1)),patch.object(hs,'source_revision',return_value='v2'),patch.object(hs,'health',return_value={}),patch.object(hs,'installed',return_value=True):
   with self.assertRaises(RuntimeError):hs.run_sync(db)
  statements=[str(c.args[0]) for c in cursor.execute.call_args_list]
  self.assertTrue(any('projection_pending=true' in q for q in statements))
  self.assertFalse(any('SET projected_generation=' in q for q in statements))
 def test_concurrent_worker_does_not_sync_twice(self):
  db=MagicMock();db.is_write_enabled.return_value=True
  db.get_connection.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value.fetchone.return_value=(False,)
  with patch.object(hs.Repository,'synchronize') as run:
   self.assertEqual(hs.run_sync(db)['skipped'],'LOCKED');run.assert_not_called()

class PublicationRetryTests(unittest.TestCase):
 def store(self):
  db=MagicMock();db._schema_name.return_value='bot_sa';return db
 def test_kpro_change_retries_immediately_and_publishes_stable_revision(self):
  db=self.store()
  with patch.object(hs,'source_revision',side_effect=['old','new','new','new']),patch.object(hs,'health',return_value={}):
   hs.project_stable(db,dict(generation=2,projected_generation=1))
  self.assertEqual(db.sync_work_orders_from_sources.call_count,2)
  statements=db.get_connection.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value.execute.call_args_list
  published=[c for c in statements if 'SET projected_generation=' in str(c.args[0])]
  self.assertEqual(len(published),1);self.assertEqual(published[0].args[1][1],'new')
 def test_unchanged_poll_does_not_rebuild_large_report(self):
  db=self.store()
  with patch.object(hs,'source_revision',return_value='same'),patch.object(hs,'health',return_value={'projected_revision':'same','projection_pending':False}):
   hs.project_stable(db,dict(generation=2,projected_generation=2))
  db.sync_work_orders_from_sources.assert_not_called();db.refresh_bima_kpro_reporting_canonical_isolated.assert_not_called()
 def test_repeated_source_changes_remain_pending_and_do_not_publish(self):
  db=self.store()
  with patch.object(hs,'source_revision',side_effect=['a','b','c','d']),patch.object(hs,'health',return_value={}):
   with self.assertRaisesRegex(RuntimeError,'CHANGED_TWICE'):hs.project_stable(db,dict(generation=2,projected_generation=1))
  statements=db.get_connection.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value.execute.call_args_list
  self.assertFalse(any('SET projected_generation=' in str(c.args[0]) for c in statements))

class DownloadQuarantineTests(unittest.TestCase):
    def test_failed_export_rolls_back_and_inject_still_advances(self):
        from datetime import datetime, timedelta

        store = MagicMock()
        conn = store.get_connection.return_value.__enter__.return_value
        stamp = datetime.now(hs.model.TZ) - timedelta(minutes=2)
        state = dict(ready=True, download_run_id=1, download_at=stamp, generation=2,
                     projected_generation=2, inject_at=stamp, inject_id=5, stats={})
        repo = hs.Repository(store)
        statements = []

        def execute(_, query, params=()):
            statements.append((query, params))
            if "FOR UPDATE" in query:
                return [state]
            if "FROM {s}.integration_runs" in query:
                return [{"id": 2, "run_time": stamp, "rows_written": 3}]
            if "GROUP BY" in query:
                return [{"n": 0}]
            if "count(*)" in query:
                return [{"n": 3}]
            if "to_regclass" in query:
                return [{"name": "work_order_fulfillment"}]
            if "information_schema" in query:
                return [{"column_name": name} for name in hs.model.REQUIRED]
            return []

        def apply_rows(connection, query, params, provider, stats, deadline):
            if provider == "DOWNLOAD":
                stats.update(SC_IDENTITY_CONFLICT=1, changed=2)
                return None
            stats["changed"] += 1
            return stamp + timedelta(minutes=1), 6

        with patch.object(repo, "execute", side_effect=execute), patch.object(repo, "apply", side_effect=apply_rows) as apply, patch.object(hs, "installed", return_value=True):
            result = repo.synchronize()
            self.assertEqual(result["rejected_download_run_id"], 2)
            self.assertEqual(result["download_identity_conflicts"], 1)
            self.assertEqual(result["generation"], 3)
            self.assertEqual(result["changed"], 1)
            self.assertIsNone(result["inject_error"])
            self.assertEqual([call.args[3] for call in apply.call_args_list], ["DOWNLOAD", "INJECT"])
            self.assertIs(conn.transaction.return_value.__exit__.call_args.args[0], RuntimeError)
            _, published = statements[-1]
            self.assertEqual(published[3], 1)
            self.assertEqual(published[6], 6)
            state["stats"] = {"rejected_download_run_id": 2, "download_identity_conflicts": 1}
            apply.reset_mock()
            self.assertEqual(repo.synchronize()["rejected_download_run_id"], 2)
            self.assertEqual([call.args[3] for call in apply.call_args_list], ["INJECT"])


if __name__=='__main__':unittest.main()
