from __future__ import annotations

import logging

from flask import jsonify, request

import postgres_store as store
from gita.web.data_guard import MAX_SEARCH_LENGTH, ajax, bounded_int, read_date, read_filter, read_filter_list
from re_distribution import SELECTABLE_TYPES, detail_conditions, fetch_details, fetch_distribution, validate_range

logger = logging.getLogger(__name__)

MAX_DETAIL_PAGE = 2000


@ajax.route("/order-trend/summary", methods=["POST"])
def order_trend_summary():
    start, end = read_date("start"), read_date("end")
    try:
        first, last = validate_range(start, end)
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 422
    try:
        return jsonify(fetch_distribution(store, first, last))
    except Exception:
        logger.warning("Agregat tren PS dan RE gagal dimuat", exc_info=True)
        return jsonify(ok=False, error="Data tren belum tersedia. Coba lagi sebentar lagi."), 503


@ajax.route("/order-trend/details", methods=["POST"])
def order_trend_details():
    start, end = read_date("start"), read_date("end")
    page = bounded_int("page", 1, MAX_DETAIL_PAGE)
    criteria = dict(
        metric=read_filter("metric"),
        area=read_filter("sa"),
        sto=read_filter("sto"),
        flags=tuple(read_filter_list("types", len(SELECTABLE_TYPES))),
        search=request.form.get("q", "").strip()[:MAX_SEARCH_LENGTH],
    )
    try:
        first, last = validate_range(start, end)
        detail_conditions(first, last, **criteria)
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 422
    try:
        return jsonify(fetch_details(store, first, last, page=page, **criteria))
    except Exception:
        logger.warning("Rincian tren PS dan RE gagal dimuat", exc_info=True)
        return jsonify(ok=False, error="Rincian WO belum tersedia. Coba lagi sebentar lagi."), 503
