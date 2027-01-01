import asyncio
import time
from datetime import UTC, datetime

import pytest
from telegram import Chat, Message, MessageEntity, MessageOriginUser, Update, User
from telegram.ext import (
    Application,
    CommandHandler,
    ConversationHandler,
    MessageHandler,
    filters,
)

from gita.assistant import free_chat, provider
from gita.owner_topics import routes, telegram_bot

OWNER, STRANGER = 90001, 77777
GROUP, TOPIC = -100555, 42
NOW = datetime(2026, 12, 31, 20, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def owner_group(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_OWNER_CHAT_ID", str(OWNER))
    monkeypatch.setattr(routes, "STATE_PATH", tmp_path / "owner_topics.json")
    telegram_bot._members.clear()
    routes.save_routes(routes.Routes(GROUP, {routes.ASK_AI: TOPIC}))


class RecordingBot(telegram_bot.OwnerTopicBot):
    def __init__(self):
        super().__init__("1:TEST")
        with self._unfrozen():
            self.sent = []
            self.topics = []
            self.members = 2

    @property
    def bot(self):
        return User(1, "Bot", True, username="uji_bot")

    async def initialize(self):
        return None

    async def shutdown(self):
        return None

    async def send_message(self, chat_id, text, **options):
        self.sent.append(text)
        self.topics.append((chat_id, options.get("message_thread_id")))

    async def get_chat_member_count(self, chat_id, **options):
        return self.members

    async def send_chat_action(self, *arguments, **options):
        return True


def update_of(bot, text, user=OWNER, chat_id=GROUP, topic=TOPIC, edited=False, **extra):
    entities = [MessageEntity("bot_command", 0, len(text.split()[0]))] if text.startswith("/") else None
    chat = Chat(chat_id, "private" if chat_id > 0 else "supergroup", is_forum=chat_id < 0)
    message = Message(1, NOW, chat, from_user=User(user, "Uji", False), text=text, entities=entities,
                      message_thread_id=topic, is_topic_message=topic is not None, **extra)
    message.set_bot(bot)
    return Update(1, **{"edited_message" if edited else "message": message})


def run(messages, answer=lambda update, question: f"jawab {question}", prepare=None, owner=str(OWNER), members=2, record=None):
    async def scenario():
        bot = RecordingBot()
        with bot._unfrozen():
            bot.members = members
        app = Application.builder().bot(bot).updater(None).build()
        if prepare:
            prepare(app)
        free_chat.register_owner_chat(app, owner, answer)
        await app.initialize()
        await app.start()
        for text, options in messages:
            await app.process_update(update_of(bot, text, **options))
        await app.stop()
        await app.shutdown()
        if record is not None:
            record.extend(bot.topics)
        return bot.sent
    return asyncio.run(scenario())


def test_owner_chats_without_command():
    assert run([("berapa saldo order hari ini?", {})]) == ["jawab berapa saldo order hari ini?"]


@pytest.mark.parametrize("options", [
    {"user": STRANGER}, {"chat_id": OWNER, "topic": None}, {"chat_id": -100999}, {"topic": None}, {"topic": 43}, {"edited": True},
    {"forward_origin": MessageOriginUser(NOW, User(5, "Lain", False))},
])
def test_everything_else_stays_silent(options):
    assert run([("halo", options)]) == []


def test_commands_and_unset_owner_stay_silent():
    assert run([("/start", {})]) == []
    assert run([("halo", {})], owner="") == []
    routes.save_routes(routes.Routes(GROUP, {routes.ASK_AI: TOPIC}, False))
    assert run([("halo", {})]) == []


def test_answer_goes_back_to_the_same_topic():
    places = []
    run([("halo", {})], record=places)
    assert places == [(GROUP, TOPIC)]


def test_group_with_other_people_gets_no_data():
    def refuse(update, question):
        raise AssertionError("data terkirim ke grup ramai")
    assert run([("berapa saldo?", {})], refuse, members=3) == [free_chat.CROWDED_NOTICE]


def test_answer_without_title_keeps_the_formatting():
    assert provider.format_live_ai_message("**PLK**\n- 2 order", titled=False) == "<b>PLK</b>\n• 2 order"
    assert "AI LIVE" in provider.format_live_ai_message("halo")


@pytest.mark.parametrize("text", ["123456", "A1B2C3", "kode otp 482913", "password server Abc123"])
def test_codes_and_passwords_never_reach_the_model(text):
    def refuse(update, question):
        raise AssertionError("rahasia terkirim")
    assert run([(text, {})], refuse) == [free_chat.SECRET_NOTICE]


def test_normal_questions_are_not_treated_as_secret():
    for text in ("AO-TEST0004", "status order 1234567890", "halo", "cara reset password email"):
        assert not free_chat.looks_secret(text)


def test_running_form_does_not_swallow_the_question():
    received = []

    async def start(update, context):
        return 1

    async def fill(update, context):
        received.append(update.message.text)
        return ConversationHandler.END

    def prepare(app):
        app.add_handler(ConversationHandler([CommandHandler("form", start)], {1: [MessageHandler(filters.TEXT & ~filters.COMMAND, fill)]}, []))

    messages = [("/form", {"topic": 43}), ("halo", {}), ("isi formulir", {"topic": 43})]
    assert run(messages, prepare=prepare) == ["jawab halo"]
    assert received == ["isi formulir"]


def test_slow_answer_does_not_hold_other_messages():
    order = []

    async def ping(update, context):
        order.append("ping")

    def slow(update, question):
        time.sleep(0.3)
        order.append("jawab")
        return "ok"

    run([("pertanyaan berat", {}), ("/ping", {"user": STRANGER})], slow, lambda app: app.add_handler(CommandHandler("ping", ping)))
    assert order == ["ping", "jawab"]


def test_failure_gives_general_message():
    def broken(update, question):
        raise RuntimeError("alamat internal")
    assert run([("halo", {})], broken) == [free_chat.FAILURE_NOTICE]
