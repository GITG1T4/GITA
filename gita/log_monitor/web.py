from __future__ import annotations

from flask import url_for

import postgres_store as store
from gita.log_monitor import repository
from gita.log_monitor.service import LOG_STATUS_OPTIONS, integration_row_cells, remember_integration_columns, remembered_columns
from gita.web.data_guard import ajax, read_filter, read_table_request


def integration_run_columns(run_id: int) -> list[str]:
    if run_id in remembered_columns:
        return remembered_columns[run_id]
    return remember_integration_columns(run_id, store.fetch_integration_data_rows(run_id, limit=25)["rows"])


@ajax.route("/log-monitor/bot-logs", methods=["POST"])
def bot_logs_table():
    table = read_table_request()
    rows, total = repository.fetch_bot_log_page(
        command=read_filter("command"),
        status=read_filter("status", LOG_STATUS_OPTIONS),
        search=table.search,
        limit=table.length,
        offset=table.start,
    )
    return table.respond(rows, total)


@ajax.route("/log-monitor/integration-runs", methods=["POST"])
def integration_runs_table():
    table = read_table_request()
    rows, total = repository.fetch_integration_run_page(
        integration=read_filter("integration"),
        status=read_filter("status", LOG_STATUS_OPTIONS),
        search=table.search,
        limit=table.length,
        offset=table.start,
    )
    for row in rows:
        run_id = row.pop("id")
        row["detail_url"] = url_for("integration_detail_page", run_id=run_id) if row.pop("has_rows") else ""
    return table.respond(rows, total)


@ajax.route("/integrations/<int:run_id>/rows", methods=["POST"])
def integration_rows_table(run_id: int):
    table = read_table_request()
    columns = integration_run_columns(run_id)
    result = store.fetch_integration_data_rows(run_id, limit=table.length, offset=table.start, search=table.search)
    return table.respond([integration_row_cells(row, columns) for row in result["rows"]], int(result.get("total") or 0))
