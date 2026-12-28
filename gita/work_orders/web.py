from __future__ import annotations

from flask import current_app, jsonify, render_template, request

import bima_hybrid_store
import postgres_store
from gita.web.data_guard import InvalidTableRequest, ajax, bounded_int, read_filter
from gita.work_orders.listing import (
    LIST_KINDS,
    PAGE_LENGTH,
    STATUS_LABELS,
    ContextCache,
    count_kinds,
    describe_promise,
    longest_overdue,
    select_rows,
    technician_orders,
)

FILTERS_OUTSIDE_DATA = {"tampil", "page", "limit", "reset"}
UNAVAILABLE_MESSAGE = "Daftar order belum bisa dimuat. Coba lagi sebentar."
REFRESHING_MESSAGE = "Data order sedang diperbarui. Coba lagi sebentar."

contexts = ContextCache()


class OrdersUnavailable(RuntimeError):
    pass


def filter_key() -> str:
    return repr(sorted((key, value) for key, value in request.args.items(multi=True) if value and key not in FILTERS_OUTSIDE_DATA))


def current_context() -> dict:
    try:
        not_before = float(request.form.get("loaded_at", "0"))
    except ValueError as error:
        raise InvalidTableRequest("loaded_at") from error
    context = contexts.fetch(filter_key(), not_before)
    if context is None:
        if bima_hybrid_store.health(postgres_store)["status"] in {"PROCESSING", "UNAVAILABLE"}:
            raise OrdersUnavailable(REFRESHING_MESSAGE)
        context = current_app.extensions["work_order_context"]()
    if context["data_warnings"]:
        raise OrdersUnavailable(UNAVAILABLE_MESSAGE)
    return context


@ajax.errorhandler(OrdersUnavailable)
def report_unavailable_orders(error: OrdersUnavailable):
    return jsonify(ok=False, error=str(error)), 503


@ajax.route("/work-orders/rows", methods=["POST"])
def work_order_rows():
    kind = read_filter("kind", frozenset(LIST_KINDS)) or "all"
    technician = read_filter("technician")
    search = read_filter("search")
    start = bounded_int("start", 0, 100_000)
    context = current_context()
    if technician:
        source = technician_orders(context["individual_sections"], technician)
    else:
        source = context["search_rows"] if kind == "found" else context["order_rows"]
    selected = select_rows(source, kind, search)
    html = render_template(
        "work_orders/rows.html",
        rows=selected[start:start + PAGE_LENGTH],
        today=context["today"],
        promise=describe_promise,
        status_labels=STATUS_LABELS,
    )
    return jsonify(ok=True, html=html, total=len(selected), start=start, length=PAGE_LENGTH)


@ajax.route("/work-orders/<any(regions, technicians, idle):panel>", methods=["POST"])
def work_order_panel(panel: str):
    return jsonify(ok=True, html=render_template(f"work_orders/{panel}.html", **current_context()))


@ajax.route("/work-orders/summary", methods=["POST"])
def work_order_summary():
    context = current_context()
    rows = context["order_rows"]
    presence = context["technician_kpis"]
    return jsonify(
        ok=True,
        counts=count_kinds(rows),
        overdue=longest_overdue(rows, context["today"]),
        idle=len(presence["no_wo"]) if presence["available"] else None,
        scheduled=presence["scheduled"] if presence["available"] else None,
        updated=context["monitoring_last_update"],
    )
