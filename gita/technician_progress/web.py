from __future__ import annotations

import logging
from datetime import datetime

from flask import Blueprint, jsonify, render_template

from gita.shared.timezone import LOCAL_TIMEZONE
from gita.technician_progress import model, store
from gita.web.data_guard import InvalidTableRequest, ajax, bounded_int, read_filter

logger = logging.getLogger(__name__)
pages = Blueprint("technician_progress", __name__)
PERIODS = (7, 14, 30)
MAX_CARRIED = 100
AREAS = frozenset(model.SERVICE_AREAS)
NOT_READY = "Data Tactical belum dikirim dari laptop. Jalankan SINKRON lalu muat ulang."


@pages.route("/progres-teknisi")
def page():
    return render_template("technician_progress.html", periods=PERIODS, areas=list(model.SERVICE_AREAS))


@ajax.route("/progres-teknisi/ringkas", methods=["POST"])
def technician_progress_summary():
    days = bounded_int("hari", min(PERIODS), max(PERIODS))
    if days not in PERIODS:
        raise InvalidTableRequest("hari")
    sto, area = read_filter("sto"), read_filter("sa", AREAS)
    try:
        snapshot = store.load_snapshot()
    except FileNotFoundError:
        return jsonify(ok=False, error=NOT_READY), 503
    except (ValueError, KeyError, TypeError):
        logger.exception("Data progres teknisi tidak bisa dibaca")
        return jsonify(ok=False, error="Data progres teknisi rusak. Jalankan SINKRON untuk mengirim ulang."), 503
    today = datetime.now(LOCAL_TIMEZONE).date()
    return jsonify(ok=True, waktu=snapshot.orders_time, waktu_sheet=snapshot.requests_time, waktu_tiket=snapshot.tickets_time,
                   **model.build(snapshot.orders, snapshot.requests, today, days, sto, area, snapshot.tickets))


@ajax.route("/progres-teknisi/dibawa", methods=["POST"])
def technician_progress_carried():
    nik, name = read_filter("nik"), model.name_key(read_filter("nama"))
    if (nik and not nik.isdigit()) or not (nik or name):
        raise InvalidTableRequest("nik")
    try:
        snapshot = store.load_snapshot()
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        return jsonify(ok=False, error=NOT_READY), 503
    rows = model.carried_orders(snapshot.orders, snapshot.requests, (nik, name), read_filter("sto"), read_filter("sa", AREAS), snapshot.tickets)
    return jsonify(ok=True, total=len(rows), baris=rows[:MAX_CARRIED])
