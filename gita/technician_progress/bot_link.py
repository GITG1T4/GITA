from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from html import escape
from pathlib import Path
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, TelegramError
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler

from gita.owner_topics.routes import is_personal
from gita.owner_topics.telegram_bot import PERSONAL
from gita.technician_progress import fieldwork as work
from gita.technician_progress import model

logger = logging.getLogger(__name__)
CALLBACK = r"^oh:(?:n|x:\d{1,9}|u:\d{1,9}|p:\d{1,9}:\d{1,4}|[cmo]:\d{1,9}:[0-9a-f]{10})$"
WAITING, LINKED, REFUSED = "tunggu", "terhubung", "tolak"
PAGE_SIZE = 6
REQUESTS_PER_ACCOUNT, REQUESTS_PER_DAY = 3, 100
DENIED = "Tidak ada akses untuk tampilan ini."
GONE = "Permintaan ini sudah tidak berlaku. Buka lagi dari rekap."
RECEIVED = "Permintaan terhubung sudah diterima. Anda akan diberi tahu setelah disetujui.\n\nKalau nama Telegram Anda bukan nama asli, kirim:\n/start Nama Lengkap"
View = tuple[str, InlineKeyboardMarkup]


@dataclass(frozen=True)
class Request:
    id: int
    chat: str
    shown: str
    claimed: str
    status: str
    username: str


class Master:
    def __init__(self, database: Any):
        self.database = database

    def tactical(self) -> dict[str, dict[str, Any]]:
        return {self.database.normalize_nik(row["nik"]): row for row in self.database.fetch_latest_tactical_master_rows()[1] if row.get("nik")}

    FILL = ("update {}.technicians set telegram_username=coalesce(nullif(%s,''),telegram_username), telegram_user_id=%s, telegram_chat_id=%s, chat_id=%s, updated_at=now() "
            "where id=%s and archived_at is null and coalesce(nullif(telegram_chat_id,''),nullif(chat_id,''),nullif(telegram_user_id,'')) is null")
    CLEAR = ("update {}.technicians set telegram_username=nullif(telegram_username,%s), telegram_user_id=null, telegram_chat_id=null, chat_id=null, updated_at=now() "
             "where id=%s and telegram_chat_id=%s")

    def _run(self, statement: str, values: tuple[Any, ...]) -> bool:
        from psycopg import sql

        with self.database._connect() as conn, conn.cursor() as cursor:
            cursor.execute(sql.SQL(statement).format(sql.Identifier(self.database._schema_name())), values)
            return cursor.rowcount == 1

    def fill(self, technician: int, request: Request) -> bool:
        if not self.database.is_write_enabled() or self.database.get_technician_by_chat_id(request.chat):
            return False
        return self._run(self.FILL, (request.username, request.chat, request.chat, request.chat, technician))

    def create(self, row: dict[str, Any], request: Request) -> int | None:
        if self.database.get_technician_by_chat_id(request.chat):
            return None
        craft = str(row.get("craft") or "")
        return self.database.upsert_technician({"nik": row["nik"], "full_name": row["full_name"], "service_area": row.get("service_area") or "", "job_tactical": craft, "craft": craft,
                                                "unit": row.get("unit") or "", "telegram_username": request.username, "telegram_chat_id": request.chat, "active": True, "source": "BOT_START"})

    def clear(self, technician: int, request: Request) -> bool:
        return self._run(self.CLEAR, (request.username, technician, request.chat))


class Accounts:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
        with closing(self._connect()) as conn, conn:
            conn.execute("create table if not exists permintaan(id integer primary key, chat text not null unique, tampil text not null, nama text not null, status text not null, username text not null, hari text not null, kali integer not null)")
            conn.execute("create table if not exists akun(id integer primary key, chat text not null unique, nik text not null, nama text not null, master integer not null, penyetuju text not null, waktu text not null)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def linked(self) -> list[work.Account]:
        with closing(self._connect()) as conn:
            return [work.Account(*row) for row in conn.execute("select id,chat,nik,nama from akun where master=0 order by id")]

    def ask(self, chat: str, shown: str, claimed: str, username: str, now: datetime) -> tuple[Request, bool]:
        today = now.date().isoformat()
        with closing(self._connect()) as conn, conn:
            conn.execute("begin immediate")
            row = conn.execute("select id,chat,tampil,nama,status,username,hari,kali from permintaan where chat=?", (chat,)).fetchone()
            if row and row[4] == REFUSED:
                return Request(*row[:6]), False
            used = row[7] if row and row[6] == today else 0
            total = conn.execute("select coalesce(sum(kali),0) from permintaan where hari=?", (today,)).fetchone()[0]
            repeated = row is not None and used and (not claimed or claimed == row[3])
            notify = not repeated and used < REQUESTS_PER_ACCOUNT and total < REQUESTS_PER_DAY
            conn.execute("insert into permintaan(chat,tampil,nama,status,username,hari,kali) values(?,?,?,?,?,?,?) on conflict(chat) do update set "
                         "tampil=excluded.tampil, nama=case when excluded.nama='' then nama else excluded.nama end, status=excluded.status, username=excluded.username, hari=excluded.hari, kali=excluded.kali",
                         (chat, shown, claimed, WAITING, username, today, used + notify))
            return Request(*conn.execute("select id,chat,tampil,nama,status,username from permintaan where chat=?", (chat,)).fetchone()), bool(notify)

    def request(self, number: int) -> Request | None:
        with closing(self._connect()) as conn:
            row = conn.execute("select id,chat,tampil,nama,status,username from permintaan where id=?", (number,)).fetchone()
        return Request(*row) if row else None

    def waiting(self) -> list[Request]:
        with closing(self._connect()) as conn:
            return [Request(*row) for row in conn.execute("select id,chat,tampil,nama,status,username from permintaan where status=? order by id", (WAITING,))]

    def master_of(self, chat: str) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute("select master from akun where chat=?", (chat,)).fetchone()
        return row[0] if row else 0

    def connect(self, request: Request, name: str, nik: str, master: int, actor: str, now: datetime) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("insert into akun(chat,nik,nama,master,penyetuju,waktu) values(?,?,?,?,?,?)", (request.chat, nik, name, master, actor, now.isoformat(timespec="seconds")))
            conn.execute("update permintaan set status=? where id=?", (LINKED, request.id))

    def refuse(self, request: Request) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("update permintaan set status=? where id=?", (REFUSED, request.id))

    def reopen(self, request: Request) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("delete from akun where chat=?", (request.chat,))
            conn.execute("update permintaan set status=? where id=?", (WAITING, request.id))


def button(label: str, *parts: Any) -> InlineKeyboardButton:
    return InlineKeyboardButton(label, callback_data=":".join(("oh", *map(str, parts))))


def mark(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:10]


def candidates(board: work.Board) -> dict[str, work.Person]:
    people = {key: person for key, person in board.people.items() if person.tasks and not (person.technician and person.technician.chat)}
    for technician in board.directory.people:
        if not technician.chat:
            people.setdefault(str(technician.id), work.Person(technician.name, technician))
    return people


def likeness(name: str, person: work.Person) -> float:
    wanted, found = model.name_key(name), model.name_key(person.name)
    if not wanted:
        return 0
    shared = set(wanted.split()) & set(found.split()) - {"MUHAMMAD", "MOHAMMAD", "AHMAD", "M"}
    return SequenceMatcher(None, wanted, found).ratio() + len(shared)


def picker(board: work.Board, request: Request, page: int) -> View:
    name = request.claimed or request.shown
    people = sorted(candidates(board).items(), key=lambda item: (-round(likeness(name, item[1]), 2), -len(item[1].tasks), item[1].name))
    pages = max(1, (len(people) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(page, 1), pages)
    lines = ["<b>Permintaan terhubung ke bot</b>", "", f'Akun Telegram: <a href="tg://user?id={request.chat}">{escape(request.shown or "tanpa nama")}</a>']
    if request.claimed:
        lines.append(f"Nama yang ditulis: <b>{escape(request.claimed)}</b>")
    lines += ["", "Pilih nama teknisinya. Kalau ragu, ketuk akunnya dan tanyakan dulu, karena akun ini akan bisa melihat order dan kontak pelanggan.", f"<i>Paling mirip di atas · {page}/{pages}</i>"]
    rows = []
    for key, person in people[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]:
        nik = key[1:] if key.startswith("-") and key[1:].isdigit() else ""
        twin = nik and sum(model.name_key(other.name) == model.name_key(person.name) for _, other in people) > 1
        rows.append([button(f"{person.name.title()[:32]}{' …' + nik[-3:] if twin else ''} ({len(person.tasks)} order)", "c", request.id, mark(key))])
    moves = [button("‹ Sebelumnya", "p", request.id, page - 1)] * (page > 1) + [button("Nama lain ›", "p", request.id, page + 1)] * (page < pages)
    return "\n".join(lines), InlineKeyboardMarkup([*rows, *([moves] if moves else []), [button("Bukan teknisi", "x", request.id)]])


class Linker:
    def __init__(self, menu: Any, accounts: Accounts, master: Master):
        self.menu, self.accounts, self.master = menu, accounts, master

    def start(self, chat: str, shown: str, claimed: str, username: str = "") -> tuple[str, View | None]:
        board = self.menu.board()
        technician = board.directory.by_chat.get(chat)
        if technician:
            return (f"Akun Anda terhubung sebagai {technician.name}. Kirim /orderont untuk melihat order." if self.menu.is_open else ""), None
        if chat == self.menu.owner or chat in self.menu.leaders:
            return "", None
        request, notify = self.accounts.ask(chat, shown, claimed, username, self.menu.now())
        return ("" if request.status == REFUSED else RECEIVED), (picker(board, request, 1) if notify else None)

    def following(self) -> list[list[InlineKeyboardButton]]:
        waiting = self.accounts.waiting()
        return [[button(f"Permintaan berikutnya ({len(waiting)})", "n")]] if waiting else []

    def press(self, chat: str, data: str) -> tuple[View | str, tuple[str, str] | None]:
        if chat != self.menu.owner:
            return DENIED, None
        _, verb, *parts = data.split(":")
        if verb == "n":
            waiting = self.accounts.waiting()
            return (picker(self.menu.board(), waiting[0], 1) if waiting else ("Tidak ada permintaan yang menunggu.")), None
        request = self.accounts.request(int(parts[0]))
        if request is None or request.status != (LINKED if verb == "u" else WAITING):
            return GONE, None
        if verb == "u":
            master = self.accounts.master_of(request.chat)
            if master and not self.master.clear(master, request):
                return "Akun di Master Teknisi sudah berubah. Betulkan lewat halaman Data Teknisi.", None
            self.accounts.reopen(request)
            self.menu.technicians.forget()
            return picker(self.menu.board(), request, 1), None
        if verb == "x":
            self.accounts.refuse(request)
            return ("Akun ini ditandai bukan teknisi dan tidak akan ditanyakan lagi.", InlineKeyboardMarkup(self.following())), None
        board = self.menu.board()
        if verb == "p":
            return picker(board, request, int(parts[1])), None
        chosen = next(((key, person) for key, person in candidates(board).items() if mark(key) == parts[1]), None)
        if chosen is None:
            return GONE, None
        key, person = chosen
        nik = person.technician.nik if person.technician else key[1:] if key[1:].isdigit() else ""
        if verb == "c" and person.technician:
            if not self.master.fill(person.technician.id, request):
                return "Belum bisa disimpan. Akun ini atau teknisi ini mungkin sudah terisi di Data Teknisi.", None
            return self.finish(request, person, nik, person.technician.id, chat)
        row = self.master.tactical().get(nik) if nik else None
        twin = any(model.name_key(item.name) == model.name_key(person.name) for item in board.directory.people)
        if verb == "c" and row and not twin:
            return self.choices(request, key, person, row), None
        if verb == "m":
            master = self.master.create(row, request) if row and not twin else None
            return self.finish(request, person, nik, master, chat) if master else ("Belum bisa dijadikan master. Coba lewat halaman Data Teknisi.", None)
        return self.finish(request, person, nik, 0, chat)

    def choices(self, request: Request, key: str, person: work.Person, row: dict[str, Any]) -> View:
        place = " · ".join(escape(str(row[name])) for name in ("service_area", "unit", "craft") if row.get(name))
        body = (f"<b>{escape(person.name.title())}</b> · {len(person.tasks)} order\n{place}\n\nAda di data Tactical, belum menjadi Master Teknisi.\n\n"
                "<b>Jadikan Master</b>: Chat ID dan username disimpan di Data Teknisi, dan ia ikut dihitung di absen dan laporan teknisi.\n"
                "<b>Order saja</b>: hanya bisa memakai menu order, Data Teknisi tidak berubah.")
        return body, InlineKeyboardMarkup([[button("Jadikan Master", "m", request.id, mark(key))], [button("Order saja", "o", request.id, mark(key))], [button("‹ Pilih nama lain", "p", request.id, 1)]])

    def finish(self, request: Request, person: work.Person, nik: str, master: int, actor: str) -> tuple[View | str, tuple[str, str] | None]:
        self.accounts.connect(request, person.name, nik, master, actor, self.menu.now())
        self.menu.technicians.forget()
        if request.chat not in self.menu.board().directory.by_chat:
            if not master:
                self.accounts.reopen(request)
            return "Nama atau akun ini kembar di data, jadi belum bisa dipakai. Periksa di halaman Data Teknisi.", None
        logger.info("Akun teknisi dihubungkan permintaan=%s master=%s", request.id, master)
        note = f"Akun Anda terhubung sebagai {person.name}. " + ("Kirim /orderont untuk melihat order." if self.menu.is_open else "Menu order akan dibuka menyusul.")
        body = (f"✅ <b>Terhubung</b>\n{escape(request.claimed or request.shown)} → <b>{escape(person.name.title())}</b> · {len(person.tasks)} order\n"
                + ("Chat ID dan username tersimpan di Master Teknisi." if master else "Hanya untuk menu order; Master Teknisi tidak berubah."))
        return (body, InlineKeyboardMarkup([*self.following(), [button("Batalkan, salah orang", "u", request.id)]])), (request.chat, note)


def register(app: Any, linker: Linker) -> None:
    async def started(update: Any, context: Any) -> None:
        try:
            user = update.effective_user
            shown = " ".join(filter(None, (user.full_name, f"@{user.username}" if user.username else "")))[:80]
            reply, view = await asyncio.to_thread(linker.start, str(user.id), shown, " ".join(" ".join(context.args or []).split())[:60], user.username or "")
            if reply:
                await update.effective_message.reply_text(reply)
            if view:
                await context.bot.send_message(chat_id=int(linker.menu.owner), text=view[0], reply_markup=view[1], parse_mode="HTML")
        except Exception as error:
            logger.error("Permintaan terhubung gagal: %s", type(error).__name__)

    async def pressed(update: Any, context: Any) -> None:
        query = update.callback_query
        if query.message is None or not is_personal(query.message.chat):
            await query.answer(DENIED, show_alert=True)
            raise ApplicationHandlerStop
        try:
            view, note = await asyncio.to_thread(linker.press, str(query.from_user.id), query.data)
        except Exception as error:
            logger.error("Tombol permintaan terhubung gagal: %s", type(error).__name__)
            view, note = "Belum bisa diproses. Coba lagi beberapa saat.", None
        if isinstance(view, str):
            await query.answer(view, show_alert=True)
            raise ApplicationHandlerStop
        await query.answer()
        try:
            await query.edit_message_text(view[0], reply_markup=view[1], parse_mode="HTML")
        except BadRequest as error:
            if "not modified" not in str(error).lower():
                raise
        if note:
            try:
                await context.bot.send_message(chat_id=int(note[0]), text=note[1])
            except TelegramError as error:
                logger.warning("Kabar terhubung tidak terkirim: %s", type(error).__name__)
        raise ApplicationHandlerStop

    app.add_handler(CommandHandler("start", started, filters=PERSONAL), group=-12)
    app.add_handler(CallbackQueryHandler(pressed, pattern=CALLBACK), group=-12)
