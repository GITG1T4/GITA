import asyncio
import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
from telegram.ext import ApplicationHandlerStop

from gita.technician_progress import bot_link, bot_menu, fieldwork, model
from tests.test_technician_order_bot import NOW, ONE, OWNER, STRANGER, TECHNICIANS, FakeApp, build, data_of, order  # noqa: F401

NEW = "55555"


class FakeMaster:
    def __init__(self, records, tactical):
        self.records, self.rows = records, tactical

    def tactical(self):
        return self.rows

    def fill(self, technician, request):
        row = next(item for item in self.records if item["id"] == technician)
        if row.get("telegram_chat_id") or any(item.get("telegram_chat_id") == request.chat for item in self.records):
            return False
        row.update(telegram_chat_id=request.chat, telegram_username=request.username)
        return True

    def create(self, row, request):
        self.records.append({"id": 50, "full_name": row["full_name"], "nik": row["nik"], "telegram_chat_id": request.chat, "telegram_username": request.username})
        return 50

    def clear(self, technician, request):
        row = next(item for item in self.records if item["id"] == technician)
        if row.get("telegram_chat_id") != request.chat:
            return False
        row["telegram_chat_id"] = ""
        return True


@pytest.fixture
def linker(build, tmp_path):
    def make(mode=bot_menu.TRIAL, tactical=None, **changes):
        records = [dict(item) for item in TECHNICIANS]
        accounts = bot_link.Accounts(tmp_path / "akun.sqlite3")
        return bot_link.Linker(build(mode, accounts=accounts, technicians=lambda: [dict(item) for item in records], **changes), accounts, FakeMaster(records, tactical or {}))
    return make


def pick(view, label):
    return next(item.callback_data for row in view[1].inline_keyboard for item in row if label in item.text)


def test_start_then_one_tap_connects_a_name_unknown_to_gita(linker):
    link = linker(bot_menu.LIVE)
    reply, view = link.start(NEW, "tanpa akun @x", "")
    assert reply == bot_link.RECEIVED and "Tanpa <Akun>" in view[1].inline_keyboard[0][0].text
    assert "belum terhubung" in link.menu.start(NEW, False)
    done, note = link.press(OWNER, pick(view, "Tanpa <Akun>"))
    assert "Terhubung" in done[0] and note[0] == NEW and "Tanpa <Akun>" in note[1]
    body, _ = link.menu.start(NEW, False)
    assert "Total <b>1</b>" in body and "10008" in link.menu.show(NEW, "oo:d:0:a:10008")[0]
    assert isinstance(link.menu.show(NEW, "oo:d:0:p:10001"), str) and isinstance(link.menu.start(NEW, True), str)
    link.menu.show(NEW, "oo:r:0:a:10008:selesai")
    assert "Teknisi Satu" not in link.menu.start(NEW, False)[0] and len(link.menu.ledger.reports()) == 1


def test_undo_removes_access(linker):
    link = linker(bot_menu.LIVE)
    done, _ = link.press(OWNER, pick(link.start(NEW, "Tanpa Akun", "")[1], "Tanpa <Akun>"))
    view, _ = link.press(OWNER, pick(done, "Batalkan"))
    assert "Permintaan terhubung" in view[0] and isinstance(link.menu.show(NEW, "oo:s:0"), str) and link.accounts.linked() == []


def test_registered_technician_without_chat_keeps_its_identity(linker):
    link = linker(bot_menu.LIVE)
    link.press(OWNER, pick(link.start(NEW, "Belum Chat", "")[1], "Belum Chat"))
    assert link.menu.board().directory.by_chat[NEW].id == 3 and link.accounts.linked() == []
    assert link.master.records[2]["telegram_chat_id"] == NEW


TACTICAL = {"19": {"nik": "19", "full_name": "Tanpa <Akun>", "service_area": "MUARA TEWEH", "unit": "B2C", "craft": "TEKNISI_B2C"}}


def test_tactical_technician_can_become_master_or_order_only(linker):
    link = linker(bot_menu.LIVE, tactical=TACTICAL)
    offer, note = link.press(OWNER, pick(link.start(NEW, "Tanpa Akun", "", "tanpa")[1], "Tanpa <Akun>"))
    assert "MUARA TEWEH" in offer[0] and note is None and len(link.master.records) == 3
    for data in data_of(offer):
        assert re.match(bot_link.CALLBACK, data) and link.press(ONE, data)[0] == bot_link.DENIED
    done, note = link.press(OWNER, pick(offer, "Jadikan Master"))
    assert "Master Teknisi" in done[0] and link.master.records[3]["telegram_username"] == "tanpa" and link.menu.board().directory.by_chat[NEW].id == 50
    link.press(OWNER, pick(done, "Batalkan"))
    assert isinstance(link.menu.show(NEW, "oo:s:0"), str) and link.master.records[3]["telegram_chat_id"] == ""


def test_order_only_leaves_master_untouched(linker):
    link = linker(bot_menu.LIVE, tactical=TACTICAL)
    offer, _ = link.press(OWNER, pick(link.start(NEW, "Tanpa Akun", "")[1], "Tanpa <Akun>"))
    done, _ = link.press(OWNER, pick(offer, "Order saja"))
    assert "tidak berubah" in done[0] and len(link.master.records) == 3 and "Total <b>1</b>" in link.menu.start(NEW, False)[0]


def test_twin_name_is_never_turned_into_master(linker):
    link = linker(bot_menu.LIVE, tactical={"99": {"nik": "99", "full_name": "Teknisi Satu"}}, orders=[order(1, "assign", "99", "Teknisi Satu")])
    view, _ = link.start(NEW, "Teknisi Satu", "")[1], None
    chosen = pick(view, "Teknisi Satu")
    assert isinstance(link.press(OWNER, chosen.replace("oh:c", "oh:m"))[0], str) and len(link.master.records) == 3
    assert "tidak berubah" in link.press(OWNER, chosen)[0][0]


def test_database_writes_are_narrow():
    calls = []

    class Cursor:
        rowcount = 1

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def execute(self, statement, values):
            calls.append((statement.as_string(None), values))
    cursor = Cursor()
    cursor.cursor = lambda: Cursor()
    saved = []
    database = SimpleNamespace(_connect=lambda: cursor, _schema_name=lambda: "bot_sa", is_write_enabled=lambda: True, get_technician_by_chat_id=lambda chat: None, normalize_nik=str,
                               fetch_latest_tactical_master_rows=lambda: (None, [TACTICAL["19"], {"nik": ""}]), upsert_technician=lambda payload: saved.append(payload) or 7)
    master, request = bot_link.Master(database), bot_link.Request(1, NEW, "A", "", "tunggu", "user")
    assert master.fill(3, request) and master.clear(3, request) and master.create(master.tactical()["19"], request) == 7
    assert calls[0][1] == ("user", NEW, NEW, NEW, 3) and calls[1][1] == ("user", 3, NEW) and all('"bot_sa".technicians' in text and "where id=%s" in text for text, _ in calls)
    assert saved[0]["telegram_chat_id"] == NEW and saved[0]["job_tactical"] == "TEKNISI_B2C" and saved[0]["source"] == "BOT_START"
    database.get_technician_by_chat_id = lambda chat: {"id": 9}
    assert not master.fill(3, request) and master.create(TACTICAL["19"], request) is None and len(calls) == 2


@pytest.mark.parametrize("chat", [ONE, STRANGER, NEW])
def test_only_the_owner_can_approve(linker, chat):
    link = linker(bot_menu.LIVE)
    view = link.start(NEW, "Tanpa Akun", "")[1]
    for data in [*data_of(view), "oh:n"]:
        assert re.match(bot_link.CALLBACK, data) and len(data) <= 64 and link.press(chat, data) == (bot_link.DENIED, None)
    assert link.accounts.linked() == []


def test_known_accounts_are_not_asked_again(linker):
    assert linker().start(ONE, "Teknisi Satu", "") == ("", None) and linker().start(OWNER, "Pemilik", "") == ("", None)
    assert "Teknisi Satu" in linker(bot_menu.LIVE).start(ONE, "x", "")[0]


def test_owner_is_not_flooded(linker, monkeypatch):
    link = linker()
    assert [link.start(NEW, "A", name)[1] is not None for name in ("", "", "Budi", "Budi", "Cici", "Dodi")] == [True, False, True, False, True, False]
    monkeypatch.setattr(bot_link, "REQUESTS_PER_DAY", 3)
    assert link.start("66666", "B", "")[1] is None and len(link.accounts.waiting()) == 2


def test_refused_account_stays_quiet_and_names_are_escaped(linker):
    link = linker()
    view = link.start(NEW, "<b>Palsu", "<i>Nama")[1]
    assert "&lt;b&gt;Palsu" in view[0] and "&lt;i&gt;Nama" in view[0]
    link.press(OWNER, pick(view, "Bukan teknisi"))
    assert link.start(NEW, "Lagi", "Lagi") == ("", None) and link.press(OWNER, pick(view, "Bukan teknisi")) == (bot_link.GONE, None)


def test_recap_offers_waiting_requests_only_to_owner(linker):
    link = linker(bot_menu.LIVE)
    link.start(NEW, "A", "")
    assert "oh:n" in data_of(link.menu.start(OWNER, True)) and "oh:n" not in data_of(link.menu.start("90002", True))
    assert "Permintaan terhubung" in link.press(OWNER, "oh:n")[0][0]


def test_twin_names_need_a_number_and_gita_data_wins():
    twins = [{"id": 1, "full_name": "Andi", "nik": "1"}, {"id": 2, "full_name": "Andi", "nik": "2"}, {"id": 3, "full_name": "Budi", "nik": "3", "chat_id": ONE}]
    accounts = [fieldwork.Account(1, NEW, "2", "Andi"), fieldwork.Account(2, STRANGER, "3", "Budi"), fieldwork.Account(3, ONE, "9", "Lain")]
    directory = fieldwork.Directory(fieldwork.with_accounts(twins, accounts))
    assert directory.by_chat[NEW].id == 2 and STRANGER not in directory.by_chat and directory.by_chat[ONE].id == 3


def test_same_name_with_another_number_is_never_merged(linker):
    orders = [order(1, "assign", "21", "Rahmadi"), order(2, "assign", "22", "Rahmadi"), order(3, "assign", "23", "Teknisi Satu")]
    link = linker(bot_menu.LIVE, orders=orders)
    view = link.start(NEW, "Rahmadi", "")[1]
    labels = [item.text for row in view[1].inline_keyboard for item in row]
    assert any("…21" in label for label in labels) and any("…22" in label for label in labels)
    link.press(OWNER, pick(view, "…21"))
    assert "Total <b>1</b>" in link.menu.start(NEW, False)[0] and isinstance(link.menu.show(NEW, "oo:d:0:a:2"), str)
    link.press(OWNER, pick(link.start("66666", "Rahmadi", "")[1], "Rahmadi"))
    assert isinstance(link.menu.show("66666", "oo:d:0:a:1"), str) and not isinstance(link.menu.show("66666", "oo:d:0:a:2"), str)
    assert isinstance(link.menu.show(ONE, "oo:d:0:a:3"), str)


def test_handlers_keep_the_original_start_and_tell_the_technician(linker):
    link, app, sent, replies = linker(), FakeApp(), [], []
    bot_link.register(app, link)

    async def send(chat_id, text, **options):
        sent.append((str(chat_id), text, options.get("reply_markup")))

    async def reply(text):
        replies.append(text)

    async def answer(text=None, show_alert=False):
        replies.append(text)

    async def edit(*args, **options):
        pass

    context = SimpleNamespace(args=["Tanpa", "Akun"], bot=SimpleNamespace(send_message=send))
    user = SimpleNamespace(id=int(NEW), full_name="Bang T", username=None)
    asyncio.run(app.handlers[0].callback(SimpleNamespace(effective_user=user, effective_message=SimpleNamespace(reply_text=reply)), context))
    assert replies == [bot_link.RECEIVED] and sent[0][0] == OWNER
    query = SimpleNamespace(message=SimpleNamespace(chat=SimpleNamespace(type="private")), from_user=SimpleNamespace(id=int(OWNER)), data=pick(("", sent[0][2]), "Tanpa <Akun>"), answer=answer, edit_message_text=edit)
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(app.handlers[1].callback(SimpleNamespace(callback_query=query), context))
    assert sent[1][0] == NEW and "dibuka menyusul" in sent[1][1]
    broken = SimpleNamespace(effective_user=user, effective_message=None)
    link.menu.snapshot = lambda: 1 / 0
    asyncio.run(app.handlers[0].callback(broken, context))


def test_master_requires_latest_tactical_data(linker):
    link = linker(bot_menu.LIVE, tactical={"77": {"nik": "77", "full_name": "Orang Lain"}})
    chosen = pick(link.start(NEW, "Tanpa Akun", "")[1], "Tanpa <Akun>")
    assert isinstance(link.press(OWNER, chosen.replace("oh:c", "oh:m"))[0], str) and len(link.master.records) == 3
    done, _ = link.press(OWNER, chosen)
    assert "tidak berubah" in done[0] and "Jadikan Master" not in str(done[1]) and len(link.master.records) == 3
