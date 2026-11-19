"""Opt-in LOCAL disposable PostgreSQL only. Never consumes production DATABASE_URL."""
import os
import unittest
from pathlib import Path
from urllib.parse import urlparse

@unittest.skipUnless(os.getenv('ONT_TEST_DATABASE_URL'),'Local disposable PostgreSQL not provided; Aren prohibited')
class LocalPostgresTests(unittest.TestCase):
    def test_migration_repeat_and_rollback(self):
        import psycopg
        url=os.environ['ONT_TEST_DATABASE_URL'];parsed=urlparse(url)
        self.assertIn(parsed.hostname,{'localhost','127.0.0.1','::1'})
        self.assertTrue(parsed.path.lstrip('/').startswith('ont_test_'))
        # Deliberately do not create/drop databases. Test owner provides a disposable one.
        sql=Path('migrations/ont_staging/032_ont_mission_control.sql').read_text()
        with psycopg.connect(url) as conn:
            conn.execute('create schema if not exists bot_sa')
            conn.execute(sql);conn.execute(sql)
            from ont_mission.repository import Repository
            from ont_mission.tsel import Parsed
            repo=Repository(lambda:psycopg.connect(url))
            first=repo.commit_tsel(Parsed('a'*64,[],{}),7)
            self.assertTrue(repo.commit_tsel(Parsed('a'*64,[],{}),7)['duplicate'])
            repo.rollback_tsel(first['job_id'],7)
