from __future__ import annotations

import gzip
import hmac
import inspect
import json
import os
from typing import Any

from flask import Flask, jsonify, request


MAX_DECOMPRESSED_BYTES = max(
    10 * 1024 * 1024,
    int(os.getenv("KPRO_WORKER_API_MAX_DECOMPRESSED_MB", "256") or "256") * 1024 * 1024,
)


def init_kpro_worker_api(app: Flask, bot_module: Any, store: Any) -> set[str]:
    public_endpoints = {
        "kpro_worker_claim",
        "kpro_worker_complete",
        "kpro_worker_fail",
        "kpro_worker_heartbeat",
        "kpro_worker_recover",
        "kpro_worker_persist",
    }

    def authorized() -> bool:
        configured = os.getenv("KPRO_WORKER_API_TOKEN", "").strip()
        supplied = request.headers.get("Authorization", "").strip()
        if supplied.lower().startswith("bearer "):
            supplied = supplied[7:].strip()
        return bool(configured and supplied and hmac.compare_digest(configured, supplied))

    def reject():
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    def payload() -> dict[str, Any]:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    @app.post("/api/internal/kpro-worker/claim")
    def kpro_worker_claim():
        if not authorized():
            return reject()
        data = payload()
        worker_id = str(data.get("worker_id") or "").strip()
        job_types = data.get("job_types")
        if not worker_id or not isinstance(job_types, list):
            return jsonify({"ok": False, "error": "invalid request"}), 400
        job = store.claim_integration_job(worker_id, job_types=job_types)
        return jsonify({"ok": True, "job": job})

    @app.post("/api/internal/kpro-worker/complete")
    def kpro_worker_complete():
        if not authorized():
            return reject()
        data = payload()
        updated = store.complete_integration_job(
            int(data.get("job_id") or 0),
            str(data.get("worker_id") or ""),
            data.get("result") if isinstance(data.get("result"), dict) else {},
        )
        return jsonify({"ok": True, "updated": bool(updated)})

    @app.post("/api/internal/kpro-worker/fail")
    def kpro_worker_fail():
        if not authorized():
            return reject()
        data = payload()
        fail_kwargs = {
            "retry_delay_seconds": max(5, int(data.get("retry_delay_seconds") or 60)),
        }
        if "retryable" in inspect.signature(store.fail_integration_job).parameters:
            fail_kwargs["retryable"] = bool(data.get("retryable", True))
        updated = store.fail_integration_job(
            int(data.get("job_id") or 0),
            str(data.get("worker_id") or ""),
            str(data.get("error") or "")[:2000],
            **fail_kwargs,
        )
        return jsonify({"ok": True, "updated": bool(updated)})

    @app.post("/api/internal/kpro-worker/recover")
    def kpro_worker_recover():
        if not authorized():
            return reject()
        data = payload()
        recovered = store.recover_stale_integration_jobs(
            stale_minutes=max(5, int(data.get("stale_minutes") or 45))
        )
        return jsonify({"ok": True, "recovered": int(recovered or 0)})

    @app.post("/api/internal/kpro-worker/heartbeat")
    def kpro_worker_heartbeat():
        if not authorized():
            return reject()
        data = payload()
        updated = store.heartbeat_integration_job(
            int(data.get("job_id") or 0),
            str(data.get("worker_id") or ""),
        )
        return jsonify({"ok": True, "updated": bool(updated)})

    @app.post("/api/internal/kpro-worker/persist")
    def kpro_worker_persist():
        if not authorized():
            return reject()
        raw = request.get_data(cache=False)
        if request.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        if len(raw) > MAX_DECOMPRESSED_BYTES:
            return jsonify({"ok": False, "error": "payload too large"}), 413
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return jsonify({"ok": False, "error": "invalid payload"}), 400
        if not isinstance(data, dict) or not isinstance(data.get("values"), list):
            return jsonify({"ok": False, "error": "invalid values"}), 400

        result = bot_module.persist_integration_values_to_db(
            integration="KPRO",
            command="KPRO_ENDSTATE",
            values=data["values"],
            filters=data.get("filters") if isinstance(data.get("filters"), dict) else {},
            source="kpro_worker_api",
            status="SUCCESS",
            detail=str(data.get("detail") or "KPRO worker VPN")[:500],
        )
        if result.get("error"):
            return jsonify({"ok": False, "error": str(result["error"])[:500]}), 500
        return jsonify({"ok": True, "result": result})

    return public_endpoints
