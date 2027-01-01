from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from typing import Any

from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    ContextTypes,
    MessageHandler,
    filters,
)

from gita.owner_topics.routes import ASK_AI, active_routes
from gita.owner_topics.telegram_bot import OwnerTopicBot

HANDLER_GROUP = -15
MAX_QUESTION_CHARS = 1500
TYPING_INTERVAL_SECONDS = 4
CODE_ONLY = re.compile(r"(?=.*\d)[A-Za-z0-9]{4,8}")
SECRET_WORDS = re.compile(r"\b(otp|password|passwd|sandi|token|pin|captcha)\b", re.IGNORECASE)
SECRET_NOTICE = "🔒 Pesan ini tampak seperti kode atau password, jadi tidak diteruskan ke AI. Hapus pesannya bila memang rahasia."
LENGTH_NOTICE = f"Pesan terlalu panjang. Maksimal {MAX_QUESTION_CHARS} karakter."
CROWDED_NOTICE = "🔒 Grup ini berisi orang lain, jadi AI tidak menjawab di sini. Sisakan Anda dan bot saja."
FAILURE_NOTICE = "❌ AI belum bisa menjawab sekarang. Silakan coba lagi."

logger = logging.getLogger(__name__)


def looks_secret(text: str) -> bool:
    return bool(CODE_ONLY.fullmatch(text) or (SECRET_WORDS.search(text) and any(character.isdigit() for character in text)))


async def keep_typing(message: Any) -> None:
    while True:
        try:
            await message.reply_chat_action(ChatAction.TYPING)
        except Exception:
            logger.debug("Status mengetik gagal dikirim")
        await asyncio.sleep(TYPING_INTERVAL_SECONDS)


def register_owner_chat(app: Application, owner_id: str, answer: Callable[[Update, str], str]) -> bool:
    if not owner_id.isdigit():
        logger.warning("Obrolan bebas tidak aktif: owner belum diatur")
        return False
    one_at_a_time = asyncio.Lock()

    async def reply(update: Update, bot: OwnerTopicBot) -> None:
        message = update.message
        question = message.text.strip()
        if looks_secret(question):
            await message.reply_text(SECRET_NOTICE)
            return
        if len(question) > MAX_QUESTION_CHARS:
            await message.reply_text(LENGTH_NOTICE)
            return
        typing = asyncio.create_task(keep_typing(message))
        try:
            if not await bot.owner_group_is_private(message.chat_id):
                await message.reply_text(CROWDED_NOTICE)
                return
            async with one_at_a_time:
                text = await asyncio.to_thread(answer, update, question)
            await message.reply_text(text, parse_mode="HTML")
        except Exception:
            logger.exception("Obrolan bebas gagal dijawab")
            await message.reply_text(FAILURE_NOTICE)
        finally:
            typing.cancel()

    async def receive(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        routes = active_routes()
        message = update.message
        if not routes or message.chat_id != routes.group or message.message_thread_id != routes.topics.get(ASK_AI):
            return
        context.application.create_task(reply(update, context.bot), update=update)
        raise ApplicationHandlerStop

    accepted = (filters.User(int(owner_id)) & filters.UpdateType.MESSAGE
                & filters.TEXT & ~filters.COMMAND & ~filters.FORWARDED)
    app.add_handler(MessageHandler(accepted, receive), group=HANDLER_GROUP)
    return True
