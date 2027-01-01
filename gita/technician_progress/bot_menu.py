from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, time as clock, timedelta
from pathlib import Path
from typing import Any, Callable

import gspread
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler

from gita.owner_topics.routes import is_personal
from gita.owner_topics.telegram_bot import PERSONAL
from gita.shared.timezone import LOCAL_TIMEZONE
from gita.technician_progress import bot_link
from gita.technician_progress import bot_text as text
from gita.technician_progress import fieldwork as work
from gita.technician_progress import model, request_sheet, store
from ont_mission.technician_orders import coordinates

logger = logging.getLogger(__name__)
OFF, TRIAL, LIVE = "mati", "uji", "aktif"
MORNING, EVENING = clock(7, 30, tzinfo=LOCAL_TIMEZONE), clock(16, 30, tzinfo=LOCAL_TIMEZONE)
MAX_AGE = timedelta(hours=24)
CACHE_SECONDS = 600
DETAILS_PER_HOUR = 60
CALLBACK = r"^oo:(?:s:\d{1,9}|l:\d{1,9}:[ap]:\d{1,4}|[dk]:\d{1,9}:[ap]:\d{5,20}|r:\d{1,9}:[ap]:\d{5,20}:[a-z]{4,8}|t|[xuw]:\d{1,4})$"
PLACE_COLUMNS = {"advised": "alamat rekomendasi", "address": "alamat fa", "point": "koordinat", "device": "ont tipe lama", "model": "ont type"}
BANDS = {"singleband", "dualband"}
DENIED = "Tidak ada akses untuk tampilan ini."


@dataclass(frozen=True)
class Viewer:
    technician: work.Technician | None
    leader: bool = False
    area: str = ""


class Cached:
    def __init__(self, load: Callable[[], Any], seconds: int = CACHE_SECONDS):
        self.load, self.seconds = load, seconds
        self.lock, self.value, self.until = threading.Lock(), None, 0.0

    def get(self) -> Any:
        with self.lock:
            if time.monotonic() >= self.until:
                self.value, self.until = self.load(), time.monotonic() + self.seconds
            return self.value

    def forget(self) -> None:
        with self.lock:
            self.until = 0.0


def leader_areas(value: str) -> dict[str, str]:
    areas = {}
    for part in filter(None, (item.strip() for item in value.split(","))):
        chat, _, area = (piece.strip() for piece in part.partition("="))
        area = area.upper()
        if not re.fullmatch(r"[1-9]\d{4,}", chat) or (area and area not in model.SERVICE_AREAS):
            raise ValueError("ONT_TL_CHAT_IDS_TIDAK_VALID")
        areas[chat] = area
    return areas


def read_customers(credentials: Any) -> dict[str, dict[str, str]]:
    client = gspread.service_account(filename=str(credentials), scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    client.set_timeout(20)
    sheet = request_sheet.open_sheet(client)
    header = [" ".join(str(value).lower().split()) for value in sheet.row_values(request_sheet.HEADER_ROW)]
    letters = {name: request_sheet.column_letter(header.index(label)) for name, label in (("internet", "nomor internet"), ("phone", "no hp"), ("name", "nama pelanggan"), ("serial", "sn lama"))}
    blocks = sheet.batch_get([f"{letter}{request_sheet.HEADER_ROW + 1}:{letter}" for letter in letters.values()], major_dimension="COLUMNS")
    columns = {name: [str(value).strip().lstrip("'") for value in (block[0] if block else [])] for name, block in zip(letters, blocks)}
    at = lambda name, index: columns[name][index] if index < len(columns[name]) else ""
    return {number: {name: at(name, index) for name in ("phone", "name", "serial")} for index, number in enumerate(columns["internet"]) if number}


def read_places(credentials: Any) -> dict[str, dict[str, Any]]:
    from ont_mission.technician_bot import WORKBOOK

    client = gspread.service_account(filename=str(credentials), scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    client.set_timeout(20)
    sheet = client.open_by_key(WORKBOOK).worksheet("MASTER ALL SOURCES")
    header = [" ".join(str(value).lower().split()) for value in sheet.row_values(1)]
    letters = {name: request_sheet.column_letter(header.index(label)) for name, label in PLACE_COLUMNS.items()}
    blocks = sheet.batch_get([f"{letter}2:{letter}" for letter in ("A", *letters.values())], major_dimension="COLUMNS")
    numbers, *columns = [[str(value).strip() for value in (block[0] if block else [])] for block in blocks]
    places = {}
    for index, number in enumerate(numbers):
        row = {name: column[index] if index < len(column) else "" for name, column in zip(letters, columns)}
        point = row["point"].split(",")
        places[re.sub(r"\D", "", number)] = {"address": row["advised"] or row["address"], "coordinates": coordinates(*point) if len(point) == 2 else None,
                                             "device": next((row[name] for name in ("device", "model") if row[name] and row[name].lower() not in BANDS), "") or row["device"]}
    return places


class OrderMenu:
    def __init__(self, *, mode: str, owner: str, leaders: dict[str, str], ledger: work.Ledger, technicians: Callable[[], list[dict[str, Any]]],
                 customers: Callable[[], dict[str, dict[str, str]]], master: Callable[[], dict[str, Any]], places: Callable[[], dict[str, dict[str, Any]]] = dict, snapshot: Callable[[], Any] = store.load_snapshot, accounts: bot_link.Accounts | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(LOCAL_TIMEZONE)):
        self.mode, self.owner, self.leaders, self.ledger = mode, owner, leaders, ledger
        self.technicians, self.customers, self.master = Cached(technicians, 60), Cached(customers), Cached(master)
        self.places = Cached(places)
        self.snapshot, self.now, self.accounts = snapshot, now, accounts
        self.opened: dict[str, deque] = defaultdict(deque)

    @property
    def is_open(self) -> bool:
        return self.mode == LIVE

    def recap(self, board: work.Board, chat: str, area: str) -> text.View:
        return text.recap(board, area, len(self.accounts.waiting()) if self.accounts and chat == self.owner else 0)

    def board(self) -> work.Board:
        records = work.with_accounts(self.technicians.get(), self.accounts.linked() if self.accounts else [])
        return work.Board(self.snapshot(), work.Directory(records), self.ledger.reports(), self.now())

    def viewer(self, board: work.Board, chat: str) -> Viewer | None:
        technician = board.directory.by_chat.get(chat)
        if chat == self.owner:
            return Viewer(technician, True)
        if self.mode != LIVE:
            return None
        if chat in self.leaders:
            return Viewer(technician, True, self.leaders[chat])
        return Viewer(technician) if technician else None

    def subject(self, board: work.Board, viewer: Viewer, target: int) -> work.Technician | None:
        if not target:
            return viewer.technician
        technician = board.directory.by_id.get(target)
        if not viewer.leader or technician is None:
            return None
        return technician if not viewer.area or any(task.area == viewer.area for task in board.of(technician).tasks) else None

    def may_open(self, chat: str) -> bool:
        recent, moment = self.opened[chat], time.monotonic()
        while recent and recent[0] < moment - 3600:
            recent.popleft()
        if len(recent) >= DETAILS_PER_HOUR:
            return False
        recent.append(moment)
        return True

    def contact(self, internet: str) -> dict[str, Any]:
        result: dict[str, Any] = {}
        try:
            order = self.master.get().get(internet)
            if order:
                result.update(speed=order.speed_mbps, replacement=order.replacement_type, serial=order.old_serial, address=order.address, coordinates=order.coordinates, note=order.note, phone=order.contact)
        except Exception as error:
            logger.warning("Rincian order ONT belum terbaca: %s", type(error).__name__)
            result["incomplete"] = True
        try:
            result.update({name: value for name, value in self.places.get().get(internet, {}).items() if value})
        except Exception as error:
            logger.warning("Alamat order ONT belum terbaca: %s", type(error).__name__)
            result["incomplete"] = True
        try:
            result.update({name: value for name, value in self.customers.get().get(internet, {}).items() if value})
        except Exception as error:
            logger.warning("Kontak order ONT belum terbaca: %s", type(error).__name__)
            result["incomplete"] = True
        result["device"] = self.snapshot().devices.get(internet) or result.get("device", "")
        return result

    def start(self, chat: str, recap: bool) -> text.View | str:
        board = self.board()
        viewer = self.viewer(board, chat)
        if viewer is None:
            if self.mode != LIVE:
                return "Menu order replacement belum dibuka."
            return "Akun Telegram ini belum terhubung. Kirim /start untuk meminta dihubungkan."
        if recap:
            return self.recap(board, chat, viewer.area) if viewer.leader else DENIED
        if viewer.technician and (board.of(viewer.technician).tasks or not viewer.leader):
            return text.summary(board, viewer.technician, 0)
        return text.people_list(board, viewer.area, 1)

    def show(self, chat: str, data: str) -> text.View | str:
        _, verb, *parts = data.split(":")
        board = self.board()
        viewer = self.viewer(board, chat)
        if viewer is None:
            return DENIED
        if verb in "txuw":
            if not viewer.leader:
                return DENIED
            if verb == "t":
                return self.recap(board, chat, viewer.area)
            return {"x": text.action_list, "u": text.offline_list, "w": text.people_list}[verb](board, viewer.area, int(parts[0]))
        target = int(parts[0])
        technician = self.subject(board, viewer, target)
        if technician is None:
            return DENIED
        if verb == "s":
            return text.summary(board, technician, target)
        if verb == "l":
            return text.order_list(board, technician, target, parts[1], int(parts[2]))
        kind, internet = parts[1], parts[2]
        task = next((item for item in board.of(technician).tasks if item.internet == internet), None)
        if task is None or (target and viewer.area and task.area != viewer.area):
            return "Order ini sudah tidak ada di daftar. Kembali ke ringkasan lalu muat ulang."
        may_report = not target or self.mode == TRIAL
        if verb == "k":
            return text.obstacles(task, target, kind) if may_report else DENIED
        if verb == "r":
            if not may_report or (parts[3] not in work.REPORTS and parts[3] != work.CANCEL):
                return DENIED
            self.ledger.record(internet, technician.id, parts[3], chat, self.now())
            board = self.board()
            task = next(item for item in board.of(technician).tasks if item.internet == internet)
        elif not self.may_open(chat):
            return f"Rincian dibatasi {DETAILS_PER_HOUR} kali per jam. Coba lagi nanti."
        else:
            logger.info("Rincian order ONT dibuka teknisi=%s pembuka=%s", technician.id, "atasan" if target else "sendiri")
        return text.order_detail(board, task, self.contact(internet), target, kind, may_report)


async def send(bot: Any, chat: str, view: text.View) -> str:
    for attempt in range(2):
        try:
            await bot.send_message(chat_id=int(chat), text=view[0], reply_markup=view[1], parse_mode="HTML", disable_web_page_preview=True)
            return "TERKIRIM"
        except RetryAfter as error:
            if attempt:
                return "GAGAL"
            delay = error.retry_after
            await asyncio.sleep(min(60, delay.total_seconds() if isinstance(delay, timedelta) else float(delay)) + 1)
        except Forbidden:
            return "DIBLOKIR"
        except TelegramError:
            return "GAGAL"
    return "GAGAL"


async def deliver_once(menu: OrderMenu, bot: Any, kind: str, chat: str, view: text.View) -> str:
    key = f"{kind}|{menu.now().date().isoformat()}|{chat}"
    if not await asyncio.to_thread(menu.ledger.claim, key, menu.now()):
        return "SUDAH"
    status = await send(bot, chat, view)
    await asyncio.to_thread(menu.ledger.finish, key, status)
    return status


async def send_morning(menu: OrderMenu, bot: Any) -> Counter:
    board = await asyncio.to_thread(menu.board)
    if board.now - board.orders_time > MAX_AGE:
        await bot.send_message(chat_id=int(menu.owner), text=f"Ringkasan pagi teknisi tidak dikirim: data Tactical terakhir {text.stamp(board.orders_time, board.now)}. Jalankan SINKRON dulu.")
        return Counter(basi=1)
    people = [person for person in board.people.values() if person.technician and person.technician.chat in board.directory.by_chat and person.pending()]
    if menu.mode == TRIAL:
        sample = max(people, key=lambda person: (len(person.priority()[1]), len(person.tasks)), default=None)
        if sample:
            await deliver_once(menu, bot, "pagi", menu.owner, text.summary(board, sample.technician, sample.technician.id))
        await bot.send_message(chat_id=int(menu.owner), text=f"Mode uji: ringkasan pagi hanya dikirim ke Anda. Saat dibuka, {len(people)} teknisi akan menerimanya.")
        return Counter(uji=len(people))
    result: Counter = Counter()
    for person in people:
        result[await deliver_once(menu, bot, "pagi", person.technician.chat, text.summary(board, person.technician, 0))] += 1
        await asyncio.sleep(0.05)
    failed = result["GAGAL"] + result["DIBLOKIR"]
    if failed:
        await bot.send_message(chat_id=int(menu.owner), text=f"Ringkasan pagi: {result['TERKIRIM']} terkirim, {failed} gagal ({result['DIBLOKIR']} memblokir bot).")
    return result


async def send_evening(menu: OrderMenu, bot: Any) -> Counter:
    board = await asyncio.to_thread(menu.board)
    targets = {menu.owner: "", **(menu.leaders if menu.mode == LIVE else {})}
    result: Counter = Counter()
    for chat, area in targets.items():
        result[await deliver_once(menu, bot, "sore", chat, menu.recap(board, chat, "" if chat == menu.owner else area))] += 1
    return result


def register(app: Any, menu: OrderMenu) -> None:
    async def command(update: Any, context: Any) -> None:
        recap = update.effective_message.text.split()[0].split("@")[0].lower() == "/rekapont"
        try:
            view = await asyncio.to_thread(menu.start, str(update.effective_user.id), recap)
        except Exception as error:
            logger.error("Menu order ONT gagal: %s", type(error).__name__)
            view = "Data order belum bisa dibaca. Coba lagi beberapa saat."
        if isinstance(view, str):
            await update.effective_message.reply_text(view)
        else:
            await update.effective_message.reply_text(view[0], reply_markup=view[1], parse_mode="HTML", disable_web_page_preview=True)
        raise ApplicationHandlerStop

    async def pressed(update: Any, context: Any) -> None:
        query = update.callback_query
        if query.message is None or not is_personal(query.message.chat):
            await query.answer(DENIED, show_alert=True)
            raise ApplicationHandlerStop
        try:
            view = await asyncio.to_thread(menu.show, str(query.from_user.id), query.data)
        except Exception as error:
            logger.error("Tombol order ONT gagal: %s", type(error).__name__)
            view = "Data order belum bisa dibaca. Coba lagi beberapa saat."
        if isinstance(view, str):
            await query.answer(view, show_alert=True)
            raise ApplicationHandlerStop
        await query.answer("Laporan tersimpan" if query.data.startswith("oo:r:") else None)
        try:
            await query.edit_message_text(view[0], reply_markup=view[1], parse_mode="HTML", disable_web_page_preview=True)
        except BadRequest as error:
            if "not modified" not in str(error).lower():
                raise
        raise ApplicationHandlerStop

    def scheduled(action: Callable[[OrderMenu, Any], Any]) -> Callable[[Any], Any]:
        async def job(context: Any) -> None:
            try:
                logger.info("%s: %s", action.__name__, dict(await action(menu, context.bot)))
            except Exception as error:
                logger.error("%s gagal: %s", action.__name__, type(error).__name__)
        return job

    app.add_handler(CommandHandler(["orderont", "rekapont"], command, filters=PERSONAL), group=-12)
    app.add_handler(CallbackQueryHandler(pressed, pattern=CALLBACK), group=-12)
    if app.job_queue:
        app.job_queue.run_daily(scheduled(send_morning), time=MORNING, name="order_ont_pagi")
        app.job_queue.run_daily(scheduled(send_evening), time=EVENING, name="order_ont_sore")


def register_from_settings(app: Any, credentials: Any, read_orders: Callable[..., list[Any]]) -> bool:
    mode = os.getenv("ONT_ORDER_BOT_MODE", OFF).strip().lower()
    owner = os.getenv("TELEGRAM_OWNER_CHAT_ID", "").strip()
    if mode == OFF:
        return False
    if mode not in {TRIAL, LIVE} or not re.fullmatch(r"[1-9]\d{4,}", owner):
        raise ValueError("PENGATURAN_ORDER_ONT_TIDAK_VALID")
    import postgres_store

    menu = OrderMenu(mode=mode, owner=owner, leaders=leader_areas(os.getenv("ONT_TL_CHAT_IDS", "")),
                     ledger=work.Ledger(Path(store.FOLDER) / ("order_ont.sqlite3" if mode == LIVE else "order_ont_uji.sqlite3")),
                     technicians=postgres_store.fetch_technicians, customers=lambda: read_customers(credentials),
                     master=lambda: {order.no_internet: order for order in read_orders(credentials, include_closed=True)},
                     places=lambda: read_places(credentials), accounts=bot_link.Accounts(Path(store.FOLDER) / "order_ont_akun.sqlite3"))
    register(app, menu)
    bot_link.register(app, bot_link.Linker(menu, menu.accounts, bot_link.Master(postgres_store)))
    logger.info("Menu order ONT terdaftar mode=%s", mode)
    return True
