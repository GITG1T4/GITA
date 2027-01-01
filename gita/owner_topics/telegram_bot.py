from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

from telegram import Message, Update
from telegram.error import (
    BadRequest,
    ChatMigrated,
    Forbidden,
    RetryAfter,
    TelegramError,
)
from telegram.ext import Application, CommandHandler, ExtBot, JobQueue, filters
from telegram.request import HTTPXRequest

from gita.owner_topics import routes

OWNER_AND_BOT = 2
MEMBER_CHECK_SECONDS = 300
LONGEST_WAIT_SECONDS = 30
NOT_DELIVERED = (BadRequest, Forbidden, ChatMigrated, RetryAfter)

logger = logging.getLogger(__name__)
_members: dict[int, tuple[float, bool]] = {}


class OwnerTopicBot(ExtBot):
    __slots__ = ()

    async def owner_group_is_private(self, group: int) -> bool:
        checked_at, alone = _members.get(group, (0.0, False))
        if checked_at and time.monotonic() - checked_at < MEMBER_CHECK_SECONDS:
            return alone
        try:
            alone = await self.get_chat_member_count(group) <= OWNER_AND_BOT
        except TelegramError as error:
            logger.warning("Anggota grup owner tidak bisa diperiksa: %s", type(error).__name__)
            return False
        _members[group] = (time.monotonic(), alone)
        if not alone:
            logger.warning("Grup owner berisi orang lain; pesan dikirim ke chat pribadi")
        return alone

    async def _deliver(self, send: Any, chat_id: Any, text: str, media: Any, options: dict[str, Any]) -> Message:
        place = None if options.get("message_thread_id") else routes.place_for(chat_id, text)
        if place is None or not await self.owner_group_is_private(place.group):
            return await send(chat_id, **options)
        moved = {**options, "message_thread_id": place.thread}
        if options.get("reply_to_message_id"):
            moved["allow_sending_without_reply"] = True
        for attempt in range(2):
            try:
                return await send(place.group, **moved)
            except NOT_DELIVERED as error:
                if hasattr(media, "seek"):
                    media.seek(0)
                delay = error.retry_after if isinstance(error, RetryAfter) else None
                seconds = delay.total_seconds() if isinstance(delay, timedelta) else delay
                if attempt or seconds is None or seconds > LONGEST_WAIT_SECONDS or not routes.ORIGIN.get().from_job:
                    logger.warning("Topik owner gagal, pesan dikirim ke chat pribadi: %s", type(error).__name__)
                    break
                await asyncio.sleep(seconds + 1)
        return await send(chat_id, **options)

    async def send_message(self, chat_id: Any, text: str, *args: Any, **options: Any) -> Message:
        parent = super().send_message
        return await self._deliver(lambda chat, **extra: parent(chat, text, *args, **extra), chat_id, text, None, options)

    async def send_photo(self, chat_id: Any, photo: Any, *args: Any, **options: Any) -> Message:
        parent = super().send_photo
        return await self._deliver(lambda chat, **extra: parent(chat, photo, *args, **extra), chat_id, options.get("caption") or "", photo, options)

    async def send_document(self, chat_id: Any, document: Any, *args: Any, **options: Any) -> Message:
        parent = super().send_document
        return await self._deliver(lambda chat, **extra: parent(chat, document, *args, **extra), chat_id, options.get("caption") or "", document, options)


class OwnerTopicApplication(Application):
    __slots__ = ()

    async def process_update(self, update: object) -> None:
        origin = routes.Origin()
        if isinstance(update, Update) and update.effective_user and update.effective_chat:
            message = update.effective_message
            thread = message.message_thread_id if isinstance(message, Message) and message.is_topic_message else None
            origin = routes.origin_of(update.effective_user.id, update.effective_chat.id, thread)
        token = routes.ORIGIN.set(origin)
        try:
            await super().process_update(update)
        finally:
            routes.ORIGIN.reset(token)


class OwnerTopicJobQueue(JobQueue):
    __slots__ = ()

    @staticmethod
    async def job_callback(job_queue: JobQueue, job: Any) -> None:
        routes.ORIGIN.set(routes.Origin(category=routes.job_category(job.name), from_job=True))
        await JobQueue.job_callback(job_queue, job)


def build_bot(token: str) -> OwnerTopicBot:
    return OwnerTopicBot(
        token,
        request=HTTPXRequest(connection_pool_size=256),
        get_updates_request=HTTPXRequest(connection_pool_size=1),
    )


class PersonalChat(filters.UpdateFilter):
    def filter(self, update: Update) -> bool:
        chat, user = update.effective_chat, update.effective_user
        if chat is None:
            return False
        return chat.type == "private" or bool(user and str(user.id) == routes.owner_id() and routes.is_owner_group(chat.id))


PERSONAL = PersonalChat()


def delivered_chat(message: Any, fallback: Any) -> str:
    chat_id = getattr(message, "chat_id", None)
    return str(chat_id) if isinstance(chat_id, int) else str(fallback)


async def set_up_topics(update: Update, context: Any) -> None:
    message, chat = update.effective_message, update.effective_chat
    saved = routes.stored_routes()
    known = dict(saved.topics) if saved and saved.group == chat.id else {}
    if context.args and context.args[0].lower() == "mati":
        if saved:
            routes.save_routes(routes.Routes(saved.group, saved.topics, False))
        await message.reply_text("Pembagian topik dimatikan. Semua pesan kembali ke chat pribadi bot.")
        return
    if not chat.is_forum or (routes.WO_PALANGKARAYA not in known and not message.is_topic_message):
        await message.reply_text("Ketik /aturtopik di dalam topik WO SA PALANGKARAYA pada grup bertopik Anda.")
        return
    _members.pop(chat.id, None)
    if not await context.bot.owner_group_is_private(chat.id):
        await message.reply_text("Grup harus berisi Anda dan bot saja, karena pesannya memuat data order dan OTP.")
        return
    known.setdefault(routes.WO_PALANGKARAYA, message.message_thread_id)
    try:
        for category, title in routes.TITLES.items():
            if category not in known:
                known[category] = (await context.bot.create_forum_topic(chat.id, title)).message_thread_id
    except TelegramError as error:
        routes.save_routes(routes.Routes(chat.id, known, False))
        logger.warning("Topik owner gagal dibuat: %s", type(error).__name__)
        await message.reply_text("Topik belum bisa dibuat. Jadikan bot admin dengan izin Kelola Topik, lalu ulangi /aturtopik.")
        return
    routes.save_routes(routes.Routes(chat.id, known, True))
    await message.reply_text(
        "✅ Pembagian topik aktif:\n" + "\n".join(f"• {title}" for title in routes.TITLES.values())
        + "\n\nKetik /aturtopik mati untuk mengembalikan semua pesan ke chat pribadi bot."
    )


def register_setup(app: Application) -> None:
    owner = routes.owner_id()
    if owner.isdigit():
        app.add_handler(CommandHandler("aturtopik", set_up_topics, filters=filters.User(int(owner)) & ~filters.ChatType.PRIVATE), group=-20)
