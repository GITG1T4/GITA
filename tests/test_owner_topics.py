import asyncio
import io
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from telegram import CallbackQuery, Chat, Message, Update, User
from telegram.error import BadRequest, Forbidden, RetryAfter, TimedOut
from telegram.ext import CallbackQueryHandler, CommandHandler, ExtBot

import bot
import otp_relay
from gita.owner_topics import routes, telegram_bot

OWNER, TECHNICIAN, GROUP = 90001, 77777, -100555
TOPICS = {name: number for number, name in enumerate(routes.TITLES, 10)}
NOW = datetime(2027, 1, 1, 8, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def owner_group(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_OWNER_CHAT_ID", str(OWNER))
    monkeypatch.setattr(routes, "STATE_PATH", tmp_path / "run" / "owner_topics.json")
    telegram_bot._members.clear()
    routes.save_routes(routes.Routes(GROUP, TOPICS))


@pytest.fixture
def wire(monkeypatch):
    record = SimpleNamespace(sent=[], members=2, errors=[])

    def sender(kind):
        async def send(self, chat_id, content, *arguments, **options):
            body = content.read() if hasattr(content, "read") else content
            if record.errors and int(chat_id) == GROUP:
                raise record.errors.pop(0)
            record.sent.append((kind, int(chat_id), options.get("message_thread_id"), body, options))
            chat = Chat(int(chat_id), "private" if int(chat_id) > 0 else "supergroup")
            return Message(len(record.sent), NOW, chat, message_thread_id=options.get("message_thread_id"))
        return send

    async def members(self, chat_id, **options):
        if isinstance(record.members, Exception):
            raise record.members
        return record.members

    async def nothing(self, *arguments, **options):
        return None

    for kind in ("send_message", "send_photo", "send_document"):
        monkeypatch.setattr(ExtBot, kind, sender(kind))
    monkeypatch.setattr(ExtBot, "get_chat_member_count", members)
    monkeypatch.setattr(ExtBot, "initialize", nothing)
    monkeypatch.setattr(ExtBot, "shutdown", nothing)
    monkeypatch.setattr(ExtBot, "bot", property(lambda self: User(1, "Bot", True, username="uji_bot")))
    return record


def places(record):
    return [(chat, thread) for _, chat, thread, _, _ in record.sent]


def in_job(name, action):
    async def scenario():
        sender = telegram_bot.OwnerTopicBot("1:TEST")

        async def run(application):
            await action(sender)
        await telegram_bot.OwnerTopicJobQueue.job_callback(SimpleNamespace(application=None), SimpleNamespace(name=name, run=run))
    asyncio.run(scenario())


def application():
    return telegram_bot.OwnerTopicApplication, telegram_bot.OwnerTopicBot("1:TEST")


def process(updates, *handlers):
    async def scenario():
        kind, sender = application()
        app = bot.ApplicationBuilder().application_class(kind).bot(sender).updater(None).build()
        for handler in handlers:
            app.add_handler(handler)
        await app.initialize()
        for build in updates:
            await app.process_update(build(sender))
        await app.shutdown()
    asyncio.run(scenario())


def command(text, user=OWNER, chat=OWNER, topic=None, forum=True):
    def build(sender):
        from telegram import MessageEntity
        place = Chat(chat, "private" if chat > 0 else "supergroup", is_forum=forum and chat < 0)
        message = Message(5, NOW, place, from_user=User(user, "Uji", False), text=text, message_thread_id=topic,
                          is_topic_message=topic is not None, entities=[MessageEntity("bot_command", 0, len(text.split()[0]))])
        message.set_bot(sender)
        return Update(1, message=message)
    return build


@pytest.mark.parametrize(("job", "text", "category"), [
    ("owner_approval_reminder_0800", "menunggu", routes.APPROVAL),
    ("session_watchdog", "✅ SESSION PULIH", routes.ALERT),
    ("bima_kpro_freshness_alert", "⚠️ Data", routes.ALERT),
    ("ffg_los_alert_queue", "LOS", routes.ALERT),
    ("ffg_cycle_report_queue", "Selesai", routes.REPORT),
    ("order_ont_sore", "Ringkasan", routes.REPORT),
    ("ont_daily_brief", "Ringkasan", routes.REPORT),
    ("ont_tactical_login_0500", "CAPTCHA", routes.LOGIN),
    ("wfm_auto_download_0900", "Selesai", routes.SYSTEM),
    ("wfm_auto_download_0900", "❌ Auto WFM gagal", routes.ALERT),
    ("pekerjaan_baru", "Halo", routes.SYSTEM),
])
def test_each_job_goes_to_its_topic(wire, job, text, category):
    in_job(job, lambda sender: sender.send_message(chat_id=OWNER, text=text))
    assert places(wire) == [(GROUP, TOPICS[category])]


def test_other_people_and_explicit_topics_are_untouched(wire):
    async def action(sender):
        await sender.send_message(TECHNICIAN, "untuk teknisi")
        await sender.send_message(-100999, "grup teknisi", message_thread_id=7)
    in_job("apa_saja", action)
    assert places(wire) == [(TECHNICIAN, None), (-100999, 7)]


@pytest.mark.parametrize("change", ["mati", "tanpa_berkas", "rusak", "ada_orang_lain", "tak_bisa_dicek"])
def test_everything_returns_to_private_chat_when_topics_are_unsafe(wire, change):
    if change == "mati":
        routes.save_routes(routes.Routes(GROUP, TOPICS, False))
    elif change == "tanpa_berkas":
        routes.STATE_PATH.unlink()
    elif change == "rusak":
        routes.STATE_PATH.write_text("[]", encoding="utf-8")
    else:
        wire.members = 3 if change == "ada_orang_lain" else Forbidden("bot dikeluarkan")
    in_job("session_watchdog", lambda sender: sender.send_message(OWNER, "alert"))
    assert places(wire) == [(OWNER, None)]


def test_rejected_photo_is_resent_whole_to_private_chat(wire):
    wire.errors = [BadRequest("message thread not found")]
    in_job("wfm", lambda sender: sender.send_photo(chat_id=OWNER, photo=io.BytesIO(b"gambar"), caption="foto"))
    assert places(wire) == [(OWNER, None)]
    assert wire.sent[0][3] == b"gambar"


def test_unclear_network_result_is_not_sent_twice(wire):
    wire.errors = [TimedOut()]
    with pytest.raises(TimedOut):
        in_job("wfm", lambda sender: sender.send_message(OWNER, "sekali saja"))
    assert wire.sent == []


def test_busy_group_waits_and_stays_in_topic(wire, monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(telegram_bot.asyncio, "sleep", sleep)
    wire.errors = [RetryAfter(timedelta(seconds=4))]
    in_job("wfm", lambda sender: sender.send_message(OWNER, "antre"))
    assert waits == [5]
    assert places(wire) == [(GROUP, TOPICS[routes.SYSTEM])]


def test_reply_to_an_old_private_message_still_goes_through(wire):
    in_job("wfm", lambda sender: sender.send_message(OWNER, "balasan", reply_to_message_id=99))
    assert wire.sent[0][4]["allow_sending_without_reply"] is True


def test_answer_follows_where_the_owner_is(wire):
    async def ping(update, context):
        await update.effective_message.reply_text("pong")
        await context.bot.send_message(OWNER, "lanjutan")
    process([command("/ping"), command("/ping", chat=GROUP, topic=TOPICS[routes.SYSTEM]), command("/ping", chat=GROUP)], CommandHandler("ping", ping))
    assert places(wire) == [(OWNER, None)] * 2 + [(GROUP, TOPICS[routes.SYSTEM])] * 2 + [(GROUP, None)] * 2


def test_request_from_technician_reaches_approval_topic(wire):
    async def ask(update, context):
        await context.bot.send_message(OWNER, "Permintaan OPS")
        await update.effective_message.reply_text("Terkirim")
    process([command("/minta", user=TECHNICIAN, chat=TECHNICIAN)], CommandHandler("minta", ask))
    assert places(wire) == [(GROUP, TOPICS[routes.APPROVAL]), (TECHNICIAN, None)]


def test_button_inside_the_group_answers_in_the_same_topic(wire):
    async def pressed(update, context):
        assert routes.is_personal(update.effective_chat)
        await context.bot.send_message(update.effective_user.id, "menu progres")

    def press(sender):
        message = Message(8, NOW, Chat(GROUP, "supergroup", is_forum=True), message_thread_id=11, is_topic_message=True)
        query = CallbackQuery("1", User(OWNER, "Uji", False), "1", message=message, data="tombol")
        query.set_bot(sender)
        return Update(2, callback_query=query)
    process([press], CallbackQueryHandler(pressed))
    assert places(wire) == [(GROUP, 11)]


@pytest.mark.parametrize(("order", "category"), [
    ({"sto2": "PLK"}, routes.WO_PALANGKARAYA), ({"sto2": "MTW"}, routes.WO_MUARA_TEWEH),
    ({"service_area": "SA MUARA TEWEH", "sto2": ""}, routes.WO_MUARA_TEWEH),
])
def test_orders_are_split_by_service_area(order, category):
    assert bot.owner_work_order_topic(order) == category


def test_new_order_is_recorded_where_it_was_sent_and_not_repeated(wire, monkeypatch):
    saved = []
    store = SimpleNamespace(
        new_order_notification_delivery_eligible=lambda number: True,
        get_work_order_detail=lambda number: {"id": 3, "sto2": "MTW"},
        fetch_work_order_notification_deliveries=lambda number: list(saved),
        record_work_order_notification_delivery=lambda number, **values: saved.append(values),
        finish_work_order_new_notification=lambda number, **values: None,
    )
    monkeypatch.setattr(bot, "postgres_store", store)
    monkeypatch.setattr(bot, "OWNER_CHAT_ID", str(OWNER))
    monkeypatch.setattr(bot, "WORK_ORDER_NEW_ADMIN_CHAT_IDS", ())
    monkeypatch.setattr(bot, "build_new_order_admin_message", lambda notification, order: "ORDER BARU")
    settings = {"personal_enabled": True, "group_enabled": False}

    async def deliver(sender):
        for _ in range(2):
            await bot._deliver_new_work_order_notifications(SimpleNamespace(bot=sender), [{"id": 1, "work_order_id": 3}], settings)
    in_job("new_startwork_order_notifications", deliver)
    topic = TOPICS[routes.WO_MUARA_TEWEH]
    assert places(wire) == [(GROUP, topic)]
    assert [(row["chat_id"], row["message_thread_id"], row["telegram_message_id"]) for row in saved] == [(str(GROUP), topic, 1)]


def test_setup_creates_missing_topics_once(wire, monkeypatch):
    created = []

    async def create(self, chat_id, name, **options):
        created.append(name)
        return SimpleNamespace(message_thread_id=100 + len(created))
    monkeypatch.setattr(ExtBot, "create_forum_topic", create)
    routes.STATE_PATH.unlink()
    handler = CommandHandler("aturtopik", telegram_bot.set_up_topics)
    process([command("/aturtopik", chat=GROUP)], handler)
    assert created == [] and routes.stored_routes() is None
    process([command("/aturtopik", chat=GROUP, topic=2)] * 2, handler)
    assert created == list(routes.TITLES.values())[1:]
    assert routes.active_routes().topics[routes.WO_PALANGKARAYA] == 2
    process([command("/aturtopik mati", chat=GROUP, topic=2)], handler)
    assert routes.active_routes() is None
    process([command("/aturtopik", chat=GROUP, topic=2)], handler)
    assert routes.active_routes() and len(created) == 7


def test_setup_refuses_crowded_group_and_reports_missing_right(wire, monkeypatch):
    async def create(self, chat_id, name, **options):
        raise BadRequest("not enough rights to create a topic")
    monkeypatch.setattr(ExtBot, "create_forum_topic", create)
    routes.STATE_PATH.unlink()
    handler = CommandHandler("aturtopik", telegram_bot.set_up_topics)
    wire.members = 3
    process([command("/aturtopik", chat=GROUP, topic=2)], handler)
    assert routes.stored_routes() is None
    wire.members = 2
    process([command("/aturtopik", chat=GROUP, topic=2)], handler)
    assert routes.active_routes() is None
    assert "Kelola Topik" in wire.sent[-1][3]


@pytest.mark.parametrize(("members", "accepted", "expected"), [
    (2, True, [(GROUP, TOPICS[routes.LOGIN])]), (3, True, [(str(OWNER), None)]), (2, False, [(GROUP, TOPICS[routes.LOGIN]), (str(OWNER), None)]),
])
def test_otp_goes_to_login_topic_or_private_chat(monkeypatch, members, accepted, expected):
    sent = []

    def post(url, data, timeout):
        if url.endswith("getChatMemberCount"):
            return SimpleNamespace(ok=True, json=lambda: {"result": members})
        sent.append((data["chat_id"], data.get("message_thread_id")))
        return SimpleNamespace(ok=accepted or data["chat_id"] != GROUP, status_code=200)
    monkeypatch.setattr(otp_relay.requests, "post", post)
    config = SimpleNamespace(bot_token="1:TEST", target_thread_id=None)
    otp_relay._send_with_bot(config, str(OWNER), "contoh")
    assert sent == expected
    sent.clear()
    otp_relay._send_with_bot(config, str(TECHNICIAN), "contoh")
    assert sent == [(str(TECHNICIAN), None)]


def test_ai_commands_answer_only_the_owner(wire, monkeypatch):
    asked = []

    async def quiet(*arguments, **options):
        return None
    monkeypatch.setattr(bot, "get_primary_owner_chat_id", lambda: str(OWNER))
    monkeypatch.setattr(bot, "log_bot_usage", quiet)
    monkeypatch.setattr(bot, "build_ai_response", lambda question, **options: asked.append((question, options["include_orders"])) or "jawaban")
    handlers = [CommandHandler("ai", bot.ai_command), CommandHandler("aireset", bot.ai_reset_command), CommandHandler("aidiag", bot.ai_diag_command)]
    process([command(text, user=TECHNICIAN, chat=TECHNICIAN) for text in ("/ai saldo", "/aireset", "/aidiag")], *handlers)
    assert [body for _, _, _, body, _ in wire.sent] == [bot.AI_OWNER_ONLY_NOTICE] * 3
    assert asked == []
    process([command("/ai saldo")], *handlers)
    assert asked == [("saldo", True)]


def test_voice_from_other_people_is_ignored(monkeypatch):
    monkeypatch.setattr(bot, "get_primary_owner_chat_id", lambda: str(OWNER))
    monkeypatch.setattr(bot, "is_transcription_enabled", lambda: True)
    monkeypatch.setattr(bot, "is_real_ai_enabled", lambda: True)
    update = SimpleNamespace(message=SimpleNamespace(voice=SimpleNamespace()), effective_user=SimpleNamespace(id=TECHNICIAN))
    assert asyncio.run(bot.ai_voice_message(update, None)) is None


def test_ai_menu_is_listed_only_for_the_owner():
    import bot_menu
    hidden = {"ai", "aireset", "aidiag", "aturtopik"}
    assert hidden <= {row[0] for row in bot_menu.entries("primary")}
    for role in ("all", "operator", "owner"):
        assert not hidden & {row[0] for row in bot_menu.entries(role)}
