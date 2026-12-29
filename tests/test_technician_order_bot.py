import asyncio
import re
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from telegram.error import BadRequest, Forbidden
from telegram.ext import ApplicationHandlerStop

from gita.shared.timezone import LOCAL_TIMEZONE
from gita.technician_progress import bot_menu, bot_text, fieldwork, model, store

NOW = datetime(2026, 12, 29, 16, 30, tzinfo=LOCAL_TIMEZONE)
OWNER, LEADER, ONE, TWO, STRANGER = "90001", "90002", "10001", "10002", "77777"
ODP = "ODP-PLK-FAA/01"
PLK, MTW = "SA PALANGKARAYA", "SA MUARA TEWEH"


def order(number, status="open", nik="", name="", sto="PLK", day="2026-12-20"):
    return model.Order(str(number), sto, status, "", nik, name, f"{day} 08:00:00", "TECHNICIAN")


ORDERS = [order(10001, "assign", "11", "Teknisi Satu"), order(10002), order(10003, "assign", "12", "Teknisi Dua"), order(10004), order(10005, "assign", "11", "Teknisi Satu"),
          order(10006, "close", "11", "Teknisi Satu", day="2026-12-29"), order(10007, "assign", "12", "Teknisi Dua", "MTW"), order(10008, "assign", "19", "Tanpa <Akun>")]
REQUESTS = [model.Request(3, "10001", "PLK", ODP, "Request Mati", "HVC_GOLD"), model.Request(4, "10002", "PLK", ODP, "Request Mati", "HVC_GOLD", "TEKNISI SATU"),
            model.Request(5, "10003", "PLK", ODP, "Request Mati", "HVC_SILVER", "Teknisi Satu"), model.Request(6, "10004", "PLK", "ODP-PLK-FAB/02", "LOS", "", "Teknisi Satu")]
TICKETS = {str(number): model.Ticket(str(number), f"1-{number}", f"INC{number}", ODP, "BACKEND") for number in (10001, 10002, 10003, 10004)}
TECHNICIANS = [{"id": 1, "full_name": "Teknisi Satu", "nik": "11", "telegram_chat_id": ONE}, {"id": 2, "full_name": "Teknisi Dua", "nik": "12", "chat_id": TWO}, {"id": 3, "full_name": "Belum Chat", "nik": "13"}]


PLACES = {"10001": {"address": "Jalan <b> Contoh 5", "coordinates": (-2.21, 113.92), "device": "F609V5.3"}, "10002": {"address": "Jalan Contoh 7", "coordinates": None, "device": "Singleband"},
          "10003": {"address": "PAHANDUT", "coordinates": None, "device": ""}}


class FakeBot:
    def __init__(self, blocked=()):
        self.sent, self.blocked = [], blocked

    async def send_message(self, chat_id, text, **options):
        if str(chat_id) in self.blocked:
            raise Forbidden("blocked")
        self.sent.append((str(chat_id), text, options))


@pytest.fixture
def build(tmp_path):
    def make(mode=bot_menu.LIVE, orders=ORDERS, time=NOW - timedelta(hours=1), now=NOW, **changes):
        snapshot = store.Snapshot({item.internet: item for item in orders}, time.isoformat(), REQUESTS, time.isoformat(), TICKETS, time.isoformat())
        master = {"10001": SimpleNamespace(speed_mbps="100", replacement_type="Dual Band", old_serial="SN1", address="Jalan <b>", coordinates=(-2.2, 113.9), note="", contact="")}
        options = {"technicians": lambda: TECHNICIANS, "customers": lambda: {"10001": {"phone": "0800RAHASIA", "name": "Pelanggan", "serial": ""}}, "master": lambda: master, "places": lambda: PLACES, **changes}
        return bot_menu.OrderMenu(mode=mode, owner=OWNER, leaders={LEADER: MTW}, ledger=fieldwork.Ledger(tmp_path / f"{mode}.sqlite3"), snapshot=lambda: snapshot, now=lambda: now, **options)
    return make


def data_of(view):
    return [item.callback_data for row in view[1].inline_keyboard for item in row if item.callback_data]


def test_summary_counts_only_own_orders(build):
    body, _ = build().start(ONE, False)
    assert "🔴 <b>3</b>" in body and "🟠 <b>1</b>" in body and "⚪ <b>1</b>" in body and "Total <b>5</b>" in body
    assert f"1. {ODP} · 3 order" in body and "Data Tactical 15.30" in body


def test_priority_falls_back_to_ticketed_orders(build):
    menu = build()
    for number in ("10001", "10002", "10003"):
        menu.show(ONE, f"oo:r:0:p:{number}:selesai")
    body, _ = menu.show(ONE, "oo:l:0:p:1")
    assert "1 order" in body and "10004" in body and "10001" not in body


def test_list_marks_order_held_by_another_technician(build):
    body, _ = build().show(ONE, "oo:l:0:p:1")
    assert "ODP sama 3" in body and "⚠️ No. 3 di Tactical masih atas nama teknisi lain" in body


def test_detail_shows_contact_escaped_with_route(build):
    body, markup = build().show(ONE, "oo:d:0:p:10001")
    assert "0800RAHASIA" in body and "Jalan &lt;b&gt;" in body and "Tiket External <code>1-10001</code>" in body and "Tiket Incident <code>INC10001</code>" in body
    assert markup.inline_keyboard[0][0].url.endswith("destination=-2.21%2C113.92")
    assert body.count("query=-2.21%2C113.92") == 2 and "ONT lama: F609V5.3" in body


def test_detail_without_coordinates_or_type(build):
    menu = build()
    street, markup = menu.show(ONE, "oo:d:0:p:10002")
    assert "query=Jalan+Contoh+7" in street and "Koordinat belum tercatat" in street and "ONT lama: Singleband, tipe belum tercatat" in street
    assert not any(item.url for row in markup.inline_keyboard for item in row)
    assert "🏠 PAHANDUT\n" in menu.show(ONE, "oo:d:0:a:10003")[0]


def test_old_device_and_missing_external():
    assert bot_text.old_device({"serial": "ZTEG123"}) == "ZTE, tipe belum tercatat"
    assert bot_text.old_device({"serial": "FHTT123", "device": "931"}) == "931 · FiberHome"
    task = fieldwork.Task("1", "", "INC1", "PLK", PLK, ODP, "", fieldwork.URGENT, "Masih open", False)
    board = SimpleNamespace(now=NOW)
    body, _ = bot_text.order_detail(board, task, {}, 0, "p", True)
    assert "Tiket External belum ada" in body and "Tiket Incident <code>INC1</code>" in body and "Alamat belum tercatat" in body


def test_ticket_device_wins_and_bad_values_are_dropped(tmp_path, build):
    tickets = {"waktu": NOW.isoformat(), "jumlah": 1, "baris": [["10001", "", "INC1", "", "BACKEND"]]}
    store.save_tickets(tickets, tmp_path)
    assert store.load_devices(tmp_path) == {}
    store.save_tickets({**tickets, "tipe_ont": {"10001": "ZTEG-F609", "x": "A", "10002": 5, "10003": "A" * 61}}, tmp_path)
    assert store.load_devices(tmp_path) == {"10001": "ZTEG-F609"} and len(store.load_tickets(tmp_path)[0]) == 1
    menu = build()
    menu.snapshot = lambda snapshot=menu.snapshot(): replace(snapshot, devices={"10001": "ZTEG-F609"})
    assert "ONT lama: ZTEG-F609" in menu.show(ONE, "oo:d:0:p:10001")[0]


def test_contact_never_leaves_the_detail(build):
    menu = build()
    views = [menu.start(ONE, False), menu.show(ONE, "oo:l:0:a:1"), menu.start(OWNER, True), menu.show(OWNER, "oo:x:1"), menu.show(OWNER, "oo:u:1"), menu.show(OWNER, "oo:w:1")]
    assert not any("RAHASIA" in view[0] or "Pelanggan" in view[0] for view in views)


@pytest.mark.parametrize("chat,data", [(TWO, "oo:d:0:p:10001"), (TWO, "oo:s:1"), (TWO, "oo:d:1:p:10001"), (TWO, "oo:r:1:p:10001:selesai"), (ONE, "oo:t"), (ONE, "oo:x:1"), (ONE, "oo:w:1"),
                                       (STRANGER, "oo:s:0"), (STRANGER, "oo:t"), (LEADER, "oo:s:1"), (LEADER, "oo:d:2:a:10003"), (OWNER, "oo:r:1:p:10001:selesai"), (ONE, "oo:r:0:p:10001:ngawur")])
def test_foreign_access_is_refused(build, chat, data):
    menu = build()
    assert isinstance(menu.show(chat, data), str)
    assert menu.ledger.reports() == {}


def test_leader_sees_only_own_area(build):
    menu = build()
    body, _ = menu.start(LEADER, True)
    assert "SA Muara Teweh" in body and "Teknisi Satu" not in body
    assert "10007" in menu.show(LEADER, "oo:d:2:a:10007")[0]


def test_unlinked_account_gets_its_id_and_no_data(build):
    reply = build().start(STRANGER, False)
    assert isinstance(reply, str) and STRANGER in reply


def test_report_cancel_and_obstacle(build):
    menu = build()
    body, _ = menu.show(ONE, "oo:r:0:p:10001:selesai")
    assert "Sudah diganti" in body and "menunggu Tactical close" in body
    assert "✅ <b>1</b>" in menu.start(ONE, False)[0]
    menu.show(ONE, "oo:r:0:p:10001:batal")
    assert menu.ledger.reports() == {}
    codes = [value.rsplit(":", 1)[1] for value in data_of(menu.show(ONE, "oo:k:0:p:10001"))[:-1]]
    assert codes == list(fieldwork.OBSTACLES)
    assert "Kendala: Stok ONT kosong" in menu.show(ONE, "oo:r:0:p:10001:stok")[0]


def test_recap_compares_reports_with_tactical(build):
    early = build(now=NOW - timedelta(hours=3))
    early.show(ONE, "oo:r:0:p:10001:selesai")
    early.show(ONE, "oo:r:0:p:10002:tdkada")
    menu = build()
    body, _ = menu.start(OWNER, True)
    assert re.search(r"Teknisi Satu +5 +3 +1", body) and "Prioritas: <b>3</b>" in body and "Dilaporkan diganti: <b>1</b> order\nTeknisi Satu 1" in body
    assert "1 dilaporkan diganti, belum close di Tactical" in body and "1 kendala: Pelanggan tidak di rumah" in body and "1 dibawa teknisi lain di Tactical" in body
    assert "1 teknisi belum terhubung ke bot (1 order)" in body
    assert "Tanpa &lt;Akun&gt;" in menu.show(OWNER, "oo:u:1")[0]


def test_report_newer_than_tactical_is_not_flagged(build):
    menu = build()
    menu.show(ONE, "oo:r:0:p:10001:selesai")
    assert "belum close di Tactical" not in menu.start(OWNER, True)[0]


def test_closed_order_leaves_follow_up_but_stays_in_today_count(build):
    build().show(ONE, "oo:r:0:p:10001:selesai")
    closed = [item._replace(status="close", activity="2026-12-29 16:00:00") if item.internet == "10001" else item for item in ORDERS]
    body, _ = build(orders=closed, now=NOW + timedelta(hours=1), time=NOW + timedelta(minutes=30)).start(OWNER, True)
    assert re.search(r"Teknisi Satu +4 +2 +2", body) and "Close hari ini: <b>2</b>" in body and "belum close di Tactical" not in body


def test_recap_table_fits_a_phone():
    names = ["MUHAMMAD CONTOH PANJANG SEKALI", "MUHAMMAD CONTOH PANJANG SEKARANG", "Budi", "SITI <CONTOH> NAMA"]
    assert bot_text.short_name(names[0], 15) == "M. Contoh P. S." and bot_text.short_name("Budi", 15) == "Budi"
    assert len(set(bot_text.short_names(names, 15))) == 4
    body = bot_text.table([{"nama": name, "sisa": 140, "prioritas": 14, "close": 0} for name in names[1:]])
    assert "&lt;" in body and {len(line) for line in body[5:-6].replace("&lt;", "<").replace("&gt;", ">").split("\n")} == {31}


def test_recap_remaining_matches_the_dashboard(build):
    menu = build()
    board = menu.board()
    table = {row["nama"]: row["dibawa"] + row["daftar"] for row in model.build(board.snapshot.orders, REQUESTS, NOW.date(), tickets=TICKETS)["teknisi"]}
    same = Counter(row["nama"] for row in model.carried_orders(board.snapshot.orders, REQUESTS, tickets=TICKETS) if row["sumber"] == model.BOTH)
    assert {row["nama"]: row["sisa"] for row in fieldwork.team_progress(board)} == {name: count - same[name] for name, count in table.items()}
    body, _ = menu.start(OWNER, True)
    assert "Sisa: <b>7</b>" in body and "1 order tercatat pada dua teknisi" in body


def test_recap_names_technicians_reaching_the_close_target(build):
    def closed(count, nik, name, start):
        return [order(start + index, "close", nik, name, day="2026-12-29") for index in range(count)]
    base = [item for item in ORDERS if item.status != "close"]
    body = build(orders=base + closed(5, "11", "Teknisi Satu", 20000) + closed(7, "12", "Teknisi Dua", 30000) + closed(4, "19", "Tanpa <Akun>", 40000)).start(OWNER, True)[0]
    section = body.split("🏆")[1].split("<pre>")[0]
    assert "1. Teknisi Dua · <b>7</b>" in section and "2. Teknisi Satu · <b>5</b>" in section and "Akun" not in section
    assert "Belum ada." in build().start(OWNER, True)[0]


def test_every_button_is_accepted_and_short(build):
    menu, seen, queue = build(bot_menu.TRIAL), set(), ["oo:s:1", "oo:t"]
    while queue:
        data = queue.pop()
        if data in seen:
            continue
        seen.add(data)
        assert re.match(bot_menu.CALLBACK, data) and len(data.encode()) <= 64
        menu.opened.clear()
        view = menu.show(OWNER, data)
        assert not isinstance(view, str), (data, view)
        assert len(view[0]) < 4096
        if ":r:" not in data:
            queue += data_of(view)
    assert {value.split(":")[1] for value in seen} == set("tsldkrxuw")


def test_trial_mode_only_serves_owner(build):
    menu = build(bot_menu.TRIAL)
    assert menu.start(ONE, False) == "Menu order replacement belum dibuka."
    assert menu.show(ONE, "oo:s:0") == bot_menu.DENIED and menu.show(LEADER, "oo:t") == bot_menu.DENIED
    bot = FakeBot()
    asyncio.run(bot_menu.send_morning(menu, bot))
    asyncio.run(bot_menu.send_evening(menu, bot))
    assert {chat for chat, _, _ in bot.sent} == {OWNER}
    assert "2 teknisi akan menerimanya" in bot.sent[1][1]


def test_morning_is_sent_once_and_blocked_chat_is_reported(build):
    menu, bot = build(), FakeBot(blocked={TWO})
    assert asyncio.run(bot_menu.send_morning(menu, bot)) == Counter(TERKIRIM=1, DIBLOKIR=1)
    assert [chat for chat, _, _ in bot.sent] == [ONE, OWNER] and "1 gagal (1 memblokir bot)" in bot.sent[1][1]
    asyncio.run(bot_menu.send_morning(build(), bot))
    assert [chat for chat, _, _ in bot.sent].count(ONE) == 1


def test_stale_data_is_not_sent_to_technicians(build):
    bot = FakeBot()
    asyncio.run(bot_menu.send_morning(build(time=NOW - timedelta(hours=25)), bot))
    assert [chat for chat, _, _ in bot.sent] == [OWNER] and "SINKRON" in bot.sent[0][1]


def test_evening_recap_respects_area(build):
    bot = FakeBot()
    asyncio.run(bot_menu.send_evening(build(), bot))
    sent = {chat: body for chat, body, _ in bot.sent}
    assert set(sent) == {OWNER, LEADER} and "Teknisi Satu" in sent[OWNER] and "Teknisi Satu" not in sent[LEADER]


def test_detail_survives_unreadable_sheet_and_is_limited(build):
    def broken():
        raise RuntimeError("rahasia")
    menu = build(customers=broken, master=broken, places=broken)
    body, _ = menu.show(ONE, "oo:d:0:p:10001")
    assert "Kontak pelanggan belum bisa dibaca" in body and "rahasia" not in body and "Alamat belum tercatat" not in body
    for _ in range(bot_menu.DETAILS_PER_HOUR - 1):
        menu.show(ONE, "oo:d:0:p:10001")
    assert "dibatasi" in menu.show(ONE, "oo:d:0:p:10001")


def test_shared_name_or_chat_is_never_guessed():
    twins = [{"id": 1, "full_name": "Andi", "nik": "1", "chat_id": ONE}, {"id": 2, "full_name": "ANDI", "nik": "2", "chat_id": ONE}]
    directory = fieldwork.Directory(twins)
    assert directory.match("", "Andi") is None and ONE not in directory.by_chat and directory.match("2", "x").id == 2


def test_leader_setting():
    assert bot_menu.leader_areas(f"12345={PLK}, 67890") == {"12345": PLK, "67890": ""}
    for value in ("abc", "12345=SA LAIN"):
        with pytest.raises(ValueError):
            bot_menu.leader_areas(value)


class FakeApp:
    def __init__(self):
        self.handlers, self.jobs = [], []
        self.job_queue = SimpleNamespace(run_daily=lambda action, time, name: self.jobs.append((name, time, action)))

    def add_handler(self, handler, group):
        self.handlers.append(handler)


def test_handlers_answer_and_ignore_unchanged_message(build):
    app = FakeApp()
    bot_menu.register(app, build())
    assert [(name, time.hour, time.minute) for name, time, _ in app.jobs] == [("order_ont_pagi", 7, 30), ("order_ont_sore", 16, 30)]
    answers = []

    async def answer(text=None, show_alert=False):
        answers.append((text, show_alert))

    async def edit(*args, **options):
        raise BadRequest("Message is not modified")

    def press(chat_type, data):
        query = SimpleNamespace(message=SimpleNamespace(chat=SimpleNamespace(type=chat_type)), from_user=SimpleNamespace(id=int(ONE)), data=data, answer=answer, edit_message_text=edit)
        with pytest.raises(ApplicationHandlerStop):
            asyncio.run(app.handlers[1].callback(SimpleNamespace(callback_query=query), None))
    press("private", "oo:s:0")
    press("group", "oo:s:0")
    press("private", "oo:t")
    press("private", "oo:r:0:p:10001:selesai")
    assert answers == [(None, False), (bot_menu.DENIED, True), (bot_menu.DENIED, True), ("Laporan tersimpan", False)]


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("ONT_ORDER_BOT_MODE", raising=False)
    app = FakeApp()
    assert bot_menu.register_from_settings(app, "x", None) is False and not app.handlers and not app.jobs


def test_customer_columns_are_found_by_name(monkeypatch):
    class Sheet:
        def row_values(self, row):
            return ["STO", "Nomor Internet", "no HP", "nama pelanggan", "SN LAMA"]

        def batch_get(self, ranges, major_dimension):
            assert ranges == ["B3:B", "C3:C", "D3:D", "E3:E"]
            return [[["'10001", "10002"]], [["0800"]], [["Nama"]], []]
    monkeypatch.setattr(bot_menu.gspread, "service_account", lambda **options: SimpleNamespace(set_timeout=lambda seconds: None))
    monkeypatch.setattr(bot_menu.request_sheet, "open_sheet", lambda client: Sheet())
    assert bot_menu.read_customers("x") == {"10001": {"phone": "0800", "name": "Nama", "serial": ""}, "10002": {"phone": "", "name": "", "serial": ""}}


def test_place_columns_are_found_by_name(monkeypatch):
    class Sheet:
        def row_values(self, row):
            return ["No", "Alamat Rekomendasi", "Alamat FA", "Koordinat", "ONT Tipe Lama", "ONT Type"]

        def batch_get(self, ranges, major_dimension):
            assert ranges == ["A2:A", "B2:B", "C2:C", "D2:D", "E2:E", "F2:F"]
            return [[["10001", "10002", "10003"]], [["Jalan A", ""]], [["", "Kota B"]], [["-2.2,113.9", "salah"]], [["Singleband", "Singleband"]], [["F609V5.3"]]]
    monkeypatch.setattr(bot_menu.gspread, "service_account", lambda **options: SimpleNamespace(set_timeout=lambda seconds: None, open_by_key=lambda key: SimpleNamespace(worksheet=lambda name: Sheet())))
    assert bot_menu.read_places("x") == {"10001": {"address": "Jalan A", "coordinates": (-2.2, 113.9), "device": "F609V5.3"},
                                         "10002": {"address": "Kota B", "coordinates": None, "device": "Singleband"}, "10003": {"address": "", "coordinates": None, "device": ""}}
