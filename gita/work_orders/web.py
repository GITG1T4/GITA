from __future__ import annotations

from flask import current_app, jsonify, render_template, request

from gita.web.data_guard import InvalidTableRequest, ajax, bounded_int, read_filter
from gita.work_orders.listing import (
    LIST_KINDS,
    PAGE_LENGTH,
    STATUS_LABELS,
    ContextCache,
    count_kinds,
    describe_promise,
    least_loaded,
    longest_overdue,
    select_rows,
    technician_orders,
)
from gita.work_orders.live_version import read_live_version

FILTERS_OUTSIDE_DATA = {"tampil", "page", "limit", "reset"}
UNAVAILABLE_MESSAGE = "Daftar order belum bisa dimuat. Coba lagi sebentar."

contexts = ContextCache()


class OrdersUnavailable(RuntimeError):
    pass


def filter_key() -> str:
    return repr(sorted((key, value) for key, value in request.args.items(multi=True) if value and key not in FILTERS_OUTSIDE_DATA))


def context_key(version: str) -> str:
    return version + filter_key()


def current_version():
    try:
        return read_live_version()
    except Exception as error:
        raise OrdersUnavailable(UNAVAILABLE_MESSAGE) from error


def current_context() -> dict:
    try:
        not_before = float(request.form.get("loaded_at", "0"))
    except ValueError as error:
        raise InvalidTableRequest("loaded_at") from error
    opened_version = read_filter("version")
    context = contexts.fetch(context_key(opened_version), not_before) if opened_version else None
    if context is None:
        context = contexts.fetch(context_key(current_version().label), not_before)
    if context is None:
        context = current_app.extensions["work_order_context"]()
    if context["data_warnings"]:
        raise OrdersUnavailable(UNAVAILABLE_MESSAGE)
    return context


def page_figures(context: dict) -> dict:
    presence = context["technician_kpis"]
    return {
        "version": context["live_version"],
        "updated": context["monitoring_last_update"],
        "counts": {**count_kinds(context["order_rows"]), "found": len(context["search_rows"])},
        "idle": len(presence["no_wo"]) if presence["available"] else None,
        "groups_html": render_template("work_orders/group_options.html", dispatch_group=request.args.get("dispatch_group", "").strip().upper(), **context),
        "free_html": render_template("work_orders/free_technicians.html", free_technicians=least_loaded(context["individual_sections"])),
    }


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
    return jsonify(ok=True, html=html, total=len(selected), start=start, length=PAGE_LENGTH, page=page_figures(context))


@ajax.route("/work-orders/version", methods=["POST"])
def work_order_version():
    version = current_version()
    return jsonify(ok=True, version=version.label, refreshing=version.refreshing)


@ajax.route("/work-orders/<any(regions, technicians, idle):panel>", methods=["POST"])
def work_order_panel(panel: str):
    context = current_context()
    return jsonify(ok=True, html=render_template(f"work_orders/{panel}.html", **context), page=page_figures(context))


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
