from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from datetime import datetime
from typing import Any

from gita.shared.timezone import LOCAL_TIMEZONE
from gita.technician_progress import dashboard_sheet, model, request_sheet, store

logger = logging.getLogger(__name__)
MAX_BYTES = 10_000_000


def refresh_requests(client: Any, orders: dict[str, model.Order], now: datetime, change_status: bool) -> tuple[dict[str, Any], list[model.Request]]:
    sheet = request_sheet.open_sheet(client)
    letters = request_sheet.locate_columns(sheet)
    requests = request_sheet.read_requests(sheet, letters)
    targets = model.requests_to_close(requests, orders)
    changed = request_sheet.mark_done(sheet, letters, targets) if change_status else 0
    if changed:
        done = {item.internet for item in targets}
        requests = [item._replace(status=model.DONE_LABEL) if item.internet in done else item for item in requests]
    store.save_requests(requests, now.isoformat(timespec="seconds"))
    return {"request_mati": sum(model.is_request(item.status) for item in requests), "selesai": len(targets), "status_diubah": changed}, targets if changed else []


def process(raw: bytes, digest: str, write: bool, change_status: bool, connect: Any, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(LOCAL_TIMEZONE)
    if not raw or len(raw) > MAX_BYTES or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("FILE_BERUBAH_DI_JALAN")
    payload = json.loads(raw)
    orders = model.read_orders(payload)
    result: dict[str, Any] = {"jenis": "progres", "baris": len(orders), "tersimpan": 0, "gagal": []}
    if not write:
        return result
    store.save_orders(payload)
    result["tersimpan"] = len(orders)
    done: list[model.Request] = []
    try:
        client = connect()
        counts, done = refresh_requests(client, orders, now, change_status)
        result.update(counts)
    except Exception as error:
        logger.exception("Sheet Request Mati belum bisa diperbarui")
        result["gagal"].append(["request_mati", str(error) if isinstance(error, request_sheet.SheetRejected) else type(error).__name__])
        client = None
    try:
        requests, _ = store.load_requests()
        areas = {dashboard_sheet.ALL_AREAS: "", **{name: name for name in model.SERVICE_AREAS}}
        summaries = {name: model.build(orders, requests, now.date(), dashboard_sheet.DAYS, area=area) for name, area in areas.items()}
        changed = {name: sum(model.in_scope(orders[item.internet].sto, area=area) for item in done) for name, area in areas.items()}
        result["tab_baru"] = dashboard_sheet.publish(client or connect(), summaries, model.carried_orders(orders, requests), payload["waktu"], changed)
    except Exception as error:
        logger.exception("Tab progres teknisi belum bisa diperbarui")
        result["gagal"].append(["tab_dashboard", type(error).__name__])
    return result


def google_client() -> Any:
    import bot

    return bot.get_google_client()


def main() -> int:
    parser = argparse.ArgumentParser(description="Menerima data progres teknisi dari laptop.")
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--tulis", action="store_true")
    parser.add_argument("--ubah-status", action="store_true")
    args = parser.parse_args()
    try:
        result = process(sys.stdin.buffer.read(MAX_BYTES + 1), args.sha256, args.tulis, args.ubah_status, google_client)
    except ValueError as error:
        print(json.dumps({"ok": False, "alasan": str(error)[:80]}))
        return 2
    print(json.dumps({"ok": True, "ditulis": args.tulis, **result}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
