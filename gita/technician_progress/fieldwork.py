from __future__ import annotations

import os
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from gita.shared.timezone import LOCAL_TIMEZONE
from gita.technician_progress import model
from gita.technician_progress.store import Snapshot

ACCOUNT_BASE = 1_000_000
DONE = "selesai"
NOT_MINE = "bukan"
CANCEL = "batal"
OBSTACLES = {"tdkada": "Pelanggan tidak di rumah", "tolak": "Pelanggan menolak", "stok": "Stok ONT kosong", "alamat": "Alamat tidak ditemukan", "jaringan": "Gangguan jaringan"}
REPORTS = {DONE: "Sudah diganti", NOT_MINE: "Bukan order saya", **{code: f"Kendala: {label}" for code, label in OBSTACLES.items()}}
URGENT, TICKETED, PLAIN = "mati", "tiket", "tanpa"
CATEGORIES = {URGENT: ("🔴", "ada tiket & sudah Request Mati"), TICKETED: ("🟠", "ada tiket, belum Request Mati"), PLAIN: ("⚪", "belum ada tiket open")}


@dataclass(frozen=True)
class Technician:
    id: int
    name: str
    nik: str
    chat: str


@dataclass(frozen=True)
class Account:
    id: int
    chat: str
    nik: str
    name: str


@dataclass(frozen=True)
class Report:
    internet: str
    technician: int
    code: str
    time: datetime


@dataclass(frozen=True)
class Task:
    internet: str
    external: str
    incident: str
    sto: str
    area: str
    odp: str
    tier: str
    category: str
    tactical: str
    held_by_other: bool
    report: Report | None = None


@dataclass
class Person:
    name: str
    technician: Technician | None
    tasks: list[Task] = field(default_factory=list)
    closed_today: Counter = field(default_factory=Counter)

    def pending(self, category: str = "") -> list[Task]:
        return [task for task in self.tasks if task.report is None and (not category or task.category == category)]

    def priority(self) -> tuple[str, list[Task]]:
        for category in (URGENT, TICKETED):
            tasks = self.pending(category)
            if tasks:
                return category, arrange(tasks)
        return "", []


class Ledger:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
        with closing(self._connect()) as conn, conn:
            conn.execute("create table if not exists laporan(id integer primary key, internet text not null, teknisi integer not null, kode text not null, waktu text not null, pelapor text not null)")
            conn.execute("create index if not exists laporan_order on laporan(internet, teknisi, id)")
            conn.execute("create table if not exists kiriman(kunci text primary key, status text not null, waktu text not null)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def record(self, internet: str, technician: int, code: str, actor: str, now: datetime) -> None:
        if code not in REPORTS and code != CANCEL:
            raise ValueError("KODE_LAPORAN_TIDAK_DIKENAL")
        with closing(self._connect()) as conn, conn:
            conn.execute("insert into laporan(internet,teknisi,kode,waktu,pelapor) values(?,?,?,?,?)", (internet, technician, code, now.isoformat(timespec="seconds"), actor))

    def reports(self) -> dict[tuple[str, int], Report]:
        with closing(self._connect()) as conn:
            rows = conn.execute("select internet,teknisi,kode,waktu from laporan where id in (select max(id) from laporan group by internet,teknisi)").fetchall()
        return {(internet, technician): Report(internet, technician, code, local_time(time)) for internet, technician, code, time in rows if code != CANCEL}

    def claim(self, key: str, now: datetime) -> bool:
        with closing(self._connect()) as conn, conn:
            return conn.execute("insert or ignore into kiriman values(?,?,?)", (key, "PROSES", now.isoformat(timespec="seconds"))).rowcount == 1

    def finish(self, key: str, status: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("update kiriman set status=? where kunci=?", (status, key))


def local_time(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    return moment.astimezone(LOCAL_TIMEZONE) if moment.tzinfo else moment.replace(tzinfo=LOCAL_TIMEZONE)


def chat_of(record: dict[str, Any]) -> str:
    values = (str(record.get(name) or "").strip() for name in ("telegram_chat_id", "chat_id", "telegram_user_id"))
    return next((value for value in values if re.fullmatch(r"[1-9]\d{4,}", value)), "")


def with_accounts(records: list[dict[str, Any]], accounts: list[Account]) -> list[dict[str, Any]]:
    records = [dict(row) for row in records]
    known = Directory(records)
    by_id, used = {int(row["id"]): row for row in records}, {chat_of(row) for row in records}
    for account in accounts:
        technician = known.match(account.nik, account.name)
        if account.chat in used or (technician and technician.chat):
            continue
        used.add(account.chat)
        if technician:
            by_id[technician.id]["telegram_chat_id"] = account.chat
        else:
            records.append({"id": ACCOUNT_BASE + account.id, "full_name": account.name, "nik": account.nik, "telegram_chat_id": account.chat})
    return records


class Directory:
    def __init__(self, records: list[dict[str, Any]]):
        self.people = [Technician(int(row["id"]), str(row.get("full_name") or "").strip(), re.sub(r"\D", "", str(row.get("nik") or "")), chat_of(row)) for row in records]
        self.by_id = {person.id: person for person in self.people}
        self.by_nik = self._unique(lambda person: person.nik)
        self.by_name = self._unique(lambda person: model.name_key(person.name))
        self.by_chat = self._unique(lambda person: person.chat)

    def _unique(self, key: Any) -> dict[str, Technician]:
        groups: dict[str, list[Technician]] = defaultdict(list)
        for person in self.people:
            groups[key(person)].append(person)
        return {value: found[0] for value, found in groups.items() if value and len(found) == 1}

    def match(self, nik: str, name: str) -> Technician | None:
        if nik in self.by_nik:
            return self.by_nik[nik]
        found = self.by_name.get(model.name_key(name))
        return None if found and nik and found.nik and found.nik != nik else found


def arrange(tasks: list[Task]) -> list[Task]:
    size = Counter(task.odp for task in tasks)
    return sorted(tasks, key=lambda task: (not task.odp, -size[task.odp], task.odp, task.category != URGENT, task.internet))


class Board:
    def __init__(self, snapshot: Snapshot, directory: Directory, reports: dict[tuple[str, int], Report], now: datetime):
        self.snapshot, self.directory, self.now = snapshot, directory, now
        self.reports = reports
        self.orders_time = local_time(snapshot.orders_time)
        self.tickets_time = local_time(snapshot.tickets_time) if snapshot.tickets_time else None
        self.people: dict[str, Person] = {}
        tiers = {item.internet: item.tier.replace("HVC_", "") for item in snapshot.requests}
        seen = set()
        for row in model.carried_orders(snapshot.orders, snapshot.requests, tickets=snapshot.tickets):
            key, person = self._person(row["nik"], row["nama"])
            if (key, row["internet"]) in seen:
                continue
            seen.add((key, row["internet"]))
            ticketed = row["internet"] in snapshot.tickets
            person.tasks.append(Task(
                row["internet"], row["external"] if ticketed else "", row["incident"] if ticketed else "", row["sto"], row["sa"], row["odp"], tiers.get(row["internet"], ""),
                (URGENT if row["request_mati"] else TICKETED) if ticketed else PLAIN, row["tactical"],
                row["sumber"] == model.LIST_NAME and snapshot.orders[row["internet"]].status == model.CARRIED and bool(snapshot.orders[row["internet"]].nik),
                reports.get((row["internet"], person.technician.id)) if person.technician else None))
        today = now.date().isoformat()
        for order in snapshot.orders.values():
            if order.status in model.CLOSED and order.day == today and order.nik:
                self._person(order.nik, order.name)[1].closed_today[model.area_of(order.sto)] += 1

    def _person(self, nik: str, name: str) -> tuple[str, Person]:
        technician = self.directory.match(nik, name)
        key = str(technician.id) if technician else f"-{nik or model.name_key(name)}"
        return key, self.people.setdefault(key, Person(technician.name if technician else name, technician))

    def of(self, technician: Technician) -> Person:
        return self.people.get(str(technician.id)) or Person(technician.name, technician)

    def in_area(self, area: str) -> list[Person]:
        chosen = []
        for person in self.people.values():
            tasks = [task for task in person.tasks if not area or task.area == area]
            closed = Counter({name: count for name, count in person.closed_today.items() if not area or name == area})
            if tasks or closed:
                chosen.append(Person(person.name, person.technician, tasks, closed))
        return chosen


@dataclass(frozen=True)
class Action:
    reason: str
    task: Task
    name: str


def follow_ups(board: Board, area: str = "") -> list[Action]:
    actions = []
    for person in board.in_area(area):
        for task in person.tasks:
            if task.report is None:
                if task.held_by_other and task.category == URGENT:
                    actions.append(Action("Dibawa teknisi lain di Tactical", task, person.name))
            elif task.report.code != DONE:
                actions.append(Action(REPORTS[task.report.code], task, person.name))
            elif board.orders_time > task.report.time:
                actions.append(Action("Dilaporkan diganti, belum close di Tactical", task, person.name))
    size = Counter(action.reason for action in actions)
    return sorted(actions, key=lambda action: (-size[action.reason], action.reason, action.name, action.task.internet))


def team_progress(board: Board, area: str = "") -> list[dict[str, Any]]:
    today = board.now.date()
    done: Counter = Counter()
    for report in board.reports.values():
        order = board.snapshot.orders.get(report.internet)
        if report.code == DONE and report.time.date() == today and order and (not area or model.area_of(order.sto) == area):
            done[report.technician] += 1
    people = board.in_area(area)
    present = {person.technician.id for person in people if person.technician}
    people += [Person(board.directory.by_id[key].name, board.directory.by_id[key]) for key in done if key not in present and key in board.directory.by_id]
    rows = [{"nama": person.name, "sisa": len(person.tasks), "prioritas": sum(task.category == URGENT for task in person.tasks), "lapor": done[person.technician.id] if person.technician else 0,
             "close": sum(person.closed_today.values()), "terhubung": bool(person.technician and person.technician.chat)} for person in people]
    return sorted(rows, key=lambda row: (-row["sisa"], -row["prioritas"], -row["close"], row["nama"]))
