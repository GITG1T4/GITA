from __future__ import annotations

import logging

from flask import Flask, Response, g, request

from gita.web.data_guard import AccountRateLimiter, requesting_account
from gita.web.local_store import default_store_path

audit_logger = logging.getLogger("audit")

EXPORT_ENDPOINTS = frozenset({"bima_kpro_report_details_excel", "ffg_warranty_details_excel", "bima_hybrid_raw_export", "ajax.schedule_workbook"})
EXPORTS_PER_HOUR = 30


def install(app: Flask) -> None:
    limiter = AccountRateLimiter(EXPORTS_PER_HOUR, default_store_path().with_name("gita_web_export_limit.sqlite3"), 3600)

    @app.before_request
    def limit_exports():
        if request.endpoint in EXPORT_ENDPOINTS and not limiter.allow("export:" + requesting_account()):
            audit_logger.warning("Unduhan ditahan karena kuota: akun=%s laporan=%s", requesting_account(), request.endpoint)
            return Response("Batas 30 unduhan per jam tercapai. Coba lagi nanti.", status=429, mimetype="text/plain")
        return None

    @app.after_request
    def record_export(response):
        if request.endpoint in EXPORT_ENDPOINTS and response.status_code == 200:
            filters = g.get("export_filter") or request.query_string.decode("utf-8", "replace")
            audit_logger.info("Unduhan laporan: akun=%s laporan=%s filter=%r", requesting_account(), request.endpoint, filters[:400])
        return response
