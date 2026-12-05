import asyncio
import os
import unittest
from unittest.mock import MagicMock, patch

from flask import Flask
import ffg_worker
from ffg_worker_api import init_ffg_worker_api


class ImmediateLosTests(unittest.IsolatedAsyncioTestCase):
    async def test_los_persisted_before_slow_peer_finishes(self):
        detected = asyncio.Event()

        async def measure(page, number):
            if number == "100002":
                await asyncio.wait_for(detected.wait(), timeout=1)
                return None, "timeout", False
            return {"status_cpe": "LOS"}, "", False

        async def notify(result):
            self.assertEqual(result["measurement_status"], "LOS")
            detected.set()

        with patch.object(ffg_worker, "measure_once", side_effect=measure):
            rows = await ffg_worker.process_chunk(None, [
                {"service_number": "100001"}, {"service_number": "100002"},
            ], on_los=notify)
        self.assertTrue(detected.is_set())
        self.assertEqual(len(rows), 2)


class ClaimSchedulingTests(unittest.TestCase):
    def test_empty_claim_schedules_then_claims_without_poll_delay(self):
        store = MagicMock()
        store.claim_integration_job.side_effect = [None, {"id": 123}]
        app = Flask(__name__)
        init_ffg_worker_api(app, store)
        with patch.dict(os.environ, {"FFG_WORKER_API_TOKEN": "test"}):
            response = app.test_client().post("/api/internal/ffg-worker/claim",
                json={"worker_id": "test"}, headers={"Authorization": "Bearer test"})
        self.assertEqual(response.json["job"]["id"], 123)
        store.schedule_ffg_continuous_cycle.assert_called_once()

    def test_existing_batch_is_not_rescheduled(self):
        store = MagicMock()
        store.claim_integration_job.return_value = {"id": 123}
        app = Flask(__name__)
        init_ffg_worker_api(app, store)
        with patch.dict(os.environ, {"FFG_WORKER_API_TOKEN": "test"}):
            app.test_client().post("/api/internal/ffg-worker/claim",
                json={"worker_id": "test"}, headers={"Authorization": "Bearer test"})
        store.schedule_ffg_continuous_cycle.assert_not_called()
