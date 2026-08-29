import io
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from flask import Flask

from bot import build_ffg_completion_caption, render_ffg_completion_image
from ffg_worker_api import init_ffg_worker_api


def sample_report():
    branch = {
        "service_area": "BRANCH PALANGKARAYA", "total": 2786,
        "online_spec": 2073, "underspec": 185, "los": 0, "offline": 0,
        "dying_gasp": 0, "invalid": 375, "error": 103, "belum_diukur": 0,
    }
    return {
        "cycle_id": "2026-08-29-test", "as_of": "2026-08-29",
        "scope": {"categories": ["AO"], "service_area": "", "sto": ""},
        "batch_count": 3, "total": 2786, "completed": 2786,
        "remaining": 0, "progress": 100.0, "duration_seconds": 732,
        "completed_at": datetime(2026, 8, 29, 10, 25, tzinfo=timezone.utc),
        "summary": branch,
        "per_sa": [
            {**branch, "service_area": "SA MUARA TEWEH", "total": 1347, "online_spec": 940,
             "underspec": 86, "invalid": 255, "error": 48},
            {**branch, "service_area": "SA PALANGKARAYA", "total": 1439, "online_spec": 1133,
             "underspec": 99, "invalid": 120, "error": 55},
        ],
    }


class FfgCompletionReportTests(unittest.TestCase):
    def test_caption_and_capture_show_exact_completed_cycle(self):
        report = sample_report()
        caption = build_ffg_completion_caption(report)
        self.assertIn("PENGUKURAN FFG SELESAI", caption)
        self.assertIn("2,786", caption)
        self.assertIn("AO · SEMUA SA · SEMUA STO", caption)
        image = render_ffg_completion_image(report)
        output = io.BytesIO()
        image.save(output, format="PNG")
        self.assertGreater(len(output.getvalue()), 10_000)
        self.assertEqual(image.width, 1600)

    def test_worker_complete_queues_report_only_after_successful_update(self):
        class Store:
            def __init__(self):
                self.report_calls = []

            def complete_integration_job(self, job_id, worker_id, result):
                return True

            def enqueue_ffg_cycle_report_if_complete(self, job_id):
                self.report_calls.append(job_id)
                return {"id": 99, "status": "PENDING"}

        store = Store()
        app = Flask(__name__)
        with patch.dict(os.environ, {"FFG_WORKER_API_TOKEN": "test-token"}, clear=False):
            init_ffg_worker_api(app, store)
            response = app.test_client().post(
                "/api/internal/ffg-worker/complete",
                headers={"Authorization": "Bearer test-token"},
                json={"job_id": 42, "worker_id": "worker-1", "result": {}},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(store.report_calls, [42])
        self.assertEqual(response.get_json()["report_job"]["id"], 99)


if __name__ == "__main__":
    unittest.main()
