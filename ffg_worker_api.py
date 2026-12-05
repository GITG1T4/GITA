from __future__ import annotations

import hmac
import os
from typing import Any

from flask import Flask, jsonify, request


def init_ffg_worker_api(app: Flask, store: Any) -> set[str]:
    public_endpoints = {
        "ffg_worker_claim", "ffg_worker_heartbeat", "ffg_worker_persist",
        "ffg_worker_complete", "ffg_worker_fail", "ffg_worker_pause_auth",
        "ffg_worker_resume_auth", "ffg_worker_auth_recovery_status",
    }

    def authorized() -> bool:
        configured = (
            os.getenv("FFG_WORKER_API_TOKEN", "").strip()
            or os.getenv("KPRO_WORKER_API_TOKEN", "").strip()
        )
        supplied = request.headers.get("Authorization", "").strip()
        if supplied.lower().startswith("bearer "):
            supplied = supplied[7:].strip()
        return bool(configured and supplied and hmac.compare_digest(configured, supplied))

    def reject():
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    def payload() -> dict[str, Any]:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    @app.post("/api/internal/ffg-worker/claim")
    def ffg_worker_claim():
        if not authorized():
            return reject()
        data = payload()
        worker_id = str(data.get("worker_id") or "").strip()
        if not worker_id:
            return jsonify({"ok": False, "error": "worker_id wajib diisi"}), 400
        job = store.claim_integration_job(worker_id, job_types=["FFG_MEASURE"])
        if not job:
            # The worker claims again immediately after completing its last batch.
            # Scheduling here avoids waiting for the bot's periodic scheduler.
            store.schedule_ffg_continuous_cycle()
            job = store.claim_integration_job(worker_id, job_types=["FFG_MEASURE"])
        return jsonify({"ok": True, "job": job})

    @app.post("/api/internal/ffg-worker/heartbeat")
    def ffg_worker_heartbeat():
        if not authorized():
            return reject()
        data = payload()
        updated = store.heartbeat_integration_job(
            int(data.get("job_id") or 0), str(data.get("worker_id") or "")
        )
        return jsonify({"ok": True, "updated": bool(updated)})

    @app.post("/api/internal/ffg-worker/persist")
    def ffg_worker_persist():
        if not authorized():
            return reject()
        data = payload()
        results = data.get("results")
        if not isinstance(results, list) or len(results) > 100:
            return jsonify({"ok": False, "error": "results harus berupa maksimal 100 baris"}), 400
        result = store.persist_ffg_measurement_results(
            int(data.get("job_id") or 0),
            str(data.get("worker_id") or ""),
            [item for item in results if isinstance(item, dict)],
        )
        return jsonify({"ok": True, "result": result})

    @app.post("/api/internal/ffg-worker/complete")
    def ffg_worker_complete():
        if not authorized():
            return reject()
        data = payload()
        updated = store.complete_integration_job(
            int(data.get("job_id") or 0),
            str(data.get("worker_id") or ""),
            data.get("result") if isinstance(data.get("result"), dict) else {},
        )
        report_job = None
        report_error = ""
        if updated and hasattr(store, "enqueue_ffg_cycle_report_if_complete"):
            try:
                report_job = store.enqueue_ffg_cycle_report_if_complete(int(data.get("job_id") or 0))
            except Exception as exc:
                report_error = str(exc)[:500]
                app.logger.exception("Job FFG selesai, tetapi antrean laporan owner gagal dibuat")
        return jsonify({
            "ok": True, "updated": bool(updated), "report_job": report_job,
            "report_error": report_error,
        })

    @app.post("/api/internal/ffg-worker/fail")
    def ffg_worker_fail():
        if not authorized():
            return reject()
        data = payload()
        updated = store.fail_integration_job(
            int(data.get("job_id") or 0),
            str(data.get("worker_id") or ""),
            str(data.get("error") or "")[:2000],
            retry_delay_seconds=max(30, int(data.get("retry_delay_seconds") or 300)),
            retryable=bool(data.get("retryable", True)),
        )
        return jsonify({"ok": True, "updated": bool(updated)})

    @app.post("/api/internal/ffg-worker/pause-auth")
    def ffg_worker_pause_auth():
        if not authorized():
            return reject()
        data = payload()
        updated = store.pause_ffg_measurement_job(
            int(data.get("job_id") or 0),
            str(data.get("worker_id") or ""),
            str(data.get("error") or "Session ukur massal kedaluwarsa"),
        )
        return jsonify({"ok": True, "updated": bool(updated)})

    @app.post("/api/internal/ffg-worker/resume-auth")
    def ffg_worker_resume_auth():
        if not authorized():
            return reject()
        resumed = store.resume_ffg_measurement_jobs()
        return jsonify({"ok": True, "resumed": int(resumed or 0)})

    @app.post("/api/internal/ffg-worker/auth-recovery-status")
    def ffg_worker_auth_recovery_status():
        if not authorized():
            return reject()
        status = store.ffg_auth_recovery_status()
        return jsonify({"ok": True, **status})

    return public_endpoints
