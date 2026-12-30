from __future__ import annotations

from collections import Counter
from datetime import datetime
from html import escape
from typing import Any
from urllib.parse import urlencode

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from gita.technician_progress import fieldwork as work
from gita.technician_progress import model

PAGE_SIZE = 5
ACTION_PAGE = 10
PEOPLE_PAGE = 12
TEAM_TOP, TEAM_ROWS, NAME_WIDTH = 10, 20, 15
CLOSE_TARGET = 5
NO_POINT = "ODP belum tercatat"
BRANDS = {"ZTEG": "ZTE", "FHTT": "FiberHome", "HWTC": "Huawei", "ALCL": "Nokia"}
View = tuple[str, InlineKeyboardMarkup]


def button(label: str, *parts: Any) -> InlineKeyboardButton:
    return InlineKeyboardButton(label, callback_data=":".join(("oo", *map(str, parts))))


def stamp(moment: datetime | None, now: datetime) -> str:
    if moment is None:
        return "belum ada"
    return moment.strftime("%H.%M" if moment.date() == now.date() else "%d/%m %H.%M")


def freshness(board: work.Board) -> str:
    return f"Data Tactical {stamp(board.orders_time, board.now)}, tiket {stamp(board.tickets_time, board.now)}"


def cut(items: list[Any], page: int, size: int) -> tuple[list[Any], int, int]:
    pages = max(1, (len(items) + size - 1) // size)
    page = min(max(page, 1), pages)
    return items[(page - 1) * size:page * size], page, pages


def summary(board: work.Board, technician: work.Technician, owner: int) -> View:
    person = board.of(technician)
    lines = ["<b>Order replacement Anda hari ini</b>" if not owner else "<b>Order replacement teknisi</b>", escape(technician.name), ""]
    counts = Counter(task.category for task in person.pending())
    lines += [f"{icon} <b>{counts[name]}</b> {escape(label)}" for name, (icon, label) in work.CATEGORIES.items()]
    reported = [task for task in person.tasks if task.report]
    done = sum(task.report.code == work.DONE for task in reported)
    if done:
        lines.append(f"✅ <b>{done}</b> dilaporkan diganti, menunggu Tactical close")
    if len(reported) > done:
        lines.append(f"📝 <b>{len(reported) - done}</b> dilaporkan kendala atau bukan order Anda")
    lines.append(f"Total <b>{len(person.tasks)}</b> order")
    category, priority = person.priority()
    if priority:
        places = Counter(task.odp or NO_POINT for task in priority)
        lines += ["", "<b>Kerjakan dulu</b>", *[f"{index}. {escape(place)} · {count} order" for index, (place, count) in enumerate(places.most_common(3), 1)]]
    lines += ["", freshness(board)]
    rows = []
    if priority:
        rows.append([button(f"Kerjakan dulu ({len(priority)})", "l", owner, "p", 1)])
    if person.tasks:
        rows.append([button(f"Semua order ({len(person.tasks)})", "l", owner, "a", 1)])
    rows.append([button("Muat ulang", "s", owner)])
    if owner:
        rows.append([button("‹ Pilih teknisi lain", "w", 1)])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


def chosen(person: work.Person, kind: str) -> list[work.Task]:
    if kind == "p":
        return person.priority()[1]
    return work.arrange(person.pending()) + work.arrange([task for task in person.tasks if task.report])


def order_list(board: work.Board, technician: work.Technician, owner: int, kind: str, page: int) -> View:
    tasks = chosen(board.of(technician), kind)
    if not tasks:
        return summary(board, technician, owner)
    size = Counter(task.odp for task in tasks)
    part, page, pages = cut(tasks, page, PAGE_SIZE)
    lines = [f"<b>{'Kerjakan dulu' if kind == 'p' else 'Semua order'}</b> · {len(tasks)} order · {page}/{pages}"]
    previous, conflicts, buttons = None, [], []
    for number, task in enumerate(part, (page - 1) * PAGE_SIZE + 1):
        if task.odp != previous:
            lines += ["", f"📍 <b>{escape(task.odp or NO_POINT)}</b>" + (f" · ODP sama {size[task.odp]}" if task.odp and size[task.odp] > 1 else "")]
            previous = task.odp
        mark = "" if task.report is None else " · ✅ dilaporkan" if task.report.code == work.DONE else " · 📝 " + escape(work.REPORTS[task.report.code])
        lines.append(f"{number}. {work.CATEGORIES[task.category][0]} <code>{task.internet}</code>" + (f" · {escape(task.tier)}" if task.tier else "") + mark)
        if task.held_by_other:
            conflicts.append(str(number))
        buttons.append(button(f"Buka no. {number}", "d", owner, kind, task.internet))
    if conflicts:
        lines += ["", f"⚠️ No. {', '.join(conflicts)} di Tactical masih atas nama teknisi lain. Pastikan ke TL sebelum berangkat."]
    rows = [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
    moves = [button("‹ Sebelumnya", "l", owner, kind, page - 1)] * (page > 1) + [button("Berikutnya ›", "l", owner, kind, page + 1)] * (page < pages)
    rows += [moves] if moves else []
    return "\n".join(lines), InlineKeyboardMarkup([*rows, [button("‹ Kembali ke ringkasan", "s", owner)]])


def old_device(contact: dict[str, Any]) -> str:
    name, brand = str(contact.get("device") or ""), BRANDS.get(str(contact.get("serial") or "")[:4].upper(), "")
    if not name or name.lower() in ("singleband", "dualband"):
        return ", ".join(filter(None, (brand, name, "tipe belum tercatat")))
    return f"{name} · {brand}" if brand else name


def map_link(label: str, target: str) -> str:
    query = urlencode({"api": 1, "query": target})
    return f'<a href="{escape(f"https://www.google.com/maps/search/?{query}")}">{escape(label)}</a>'


def location(contact: dict[str, Any]) -> list[str]:
    address, point = " ".join(str(contact.get("address") or "").split())[:250], ",".join(map(str, contact.get("coordinates") or ()))
    if not address:
        first = "🏠 Alamat belum tercatat"
    elif point or len(address.split()) >= 3:
        first = "🏠 " + map_link(address, point or address)
    else:
        first = "🏠 " + escape(address)
    return [first, "🧭 " + map_link(point.replace(",", ", "), point) if point else "🧭 Koordinat belum tercatat"]


def order_detail(board: work.Board, task: work.Task, contact: dict[str, Any], owner: int, kind: str, may_report: bool) -> View:
    icon, label = work.CATEGORIES[task.category]
    fields = [("Tiket External", task.external), ("Tiket Incident", task.incident)] if task.category != work.PLAIN else []
    lines = [f"{icon} <b>{escape(label[0].upper() + label[1:])}</b>", "", f"No. internet <code>{task.internet}</code>"]
    lines += [f"{name} <code>{escape(value)}</code>" if value else f"{name} belum ada" for name, value in fields]
    lines += ["", f"📍 {escape(task.odp or NO_POINT)} · STO {escape(task.sto)}" + (f" · {escape(task.tier)}" if task.tier else "")]
    details = (("📦 Paket", f"{contact['speed']} Mbps" if contact.get("speed") else ""), ("📟 ONT lama:", old_device(contact)), ("🔢 SN lama:", contact.get("serial")), ("🔧 ONT pengganti:", contact.get("replacement")),
               ("👤", contact.get("name")), ("📞", contact.get("phone")), ("🗒", contact.get("note")))
    lines += [f"{name} {escape(str(value)[:250])}" for name, value in details if value]
    if contact.get("incomplete"):
        lines.append("Kontak pelanggan belum bisa dibaca. Coba buka lagi sebentar.")
    elif not contact.get("phone"):
        lines.append("📞 Nomor pelanggan belum tercatat")
    lines += ["", *location(contact)] if contact.get("address") or not contact.get("incomplete") else []
    lines += ["", f"Tactical: {escape(task.tactical)}"]
    if task.held_by_other:
        lines.append("⚠️ Order ini masih atas nama teknisi lain. Pastikan ke TL sebelum berangkat.")
    if task.report:
        lines += ["", f"📝 <b>{escape(work.REPORTS[task.report.code])}</b>, dilaporkan {stamp(task.report.time, board.now)}",
                  "Status akhir menunggu Tactical close." if task.report.code == work.DONE else "Laporan ini masuk rekap TL."]
    rows = []
    if contact.get("coordinates"):
        query = urlencode({"api": 1, "destination": ",".join(map(str, contact["coordinates"]))})
        rows.append([InlineKeyboardButton("Buka rute", url=f"https://www.google.com/maps/dir/?{query}")])
    if may_report and task.report:
        rows.append([button("Batalkan laporan", "r", owner, kind, task.internet, work.CANCEL)])
    elif may_report:
        rows += [[button("Sudah diganti", "r", owner, kind, task.internet, work.DONE), button("Ada kendala", "k", owner, kind, task.internet)],
                 [button("Bukan order saya", "r", owner, kind, task.internet, work.NOT_MINE)]]
    return "\n".join(lines), InlineKeyboardMarkup([*rows, [button("‹ Kembali ke daftar", "l", owner, kind, 1)]])


def obstacles(task: work.Task, owner: int, kind: str) -> View:
    rows = [[button(label, "r", owner, kind, task.internet, code)] for code, label in work.OBSTACLES.items()]
    return (f"<b>Apa kendalanya?</b>\nNo. internet <code>{task.internet}</code>", InlineKeyboardMarkup([*rows, [button("‹ Kembali ke rincian", "d", owner, kind, task.internet)]]))


def short_name(name: str, width: int) -> str:
    words = [word.capitalize() for word in name.split()]
    if len(words) > 1 and words[0] in ("Muhammad", "Mohammad", "Muhamad", "Mohamad"):
        words[0] = "M."
    for index in range(len(words) - 1, 1, -1):
        if len(" ".join(words)) <= width:
            break
        words[index] = words[index][0] + "."
    return " ".join(words)[:width].rstrip()


def short_names(names: list[str], width: int) -> list[str]:
    short = [short_name(name, width) for name in names]
    return [value if short.count(value) == 1 else name.title() for name, value in zip(names, short)]


def table(rows: list[dict[str, Any]]) -> str:
    names = short_names([row["nama"] for row in rows], NAME_WIDTH)
    lines = [f"{'Nama':<{NAME_WIDTH}} Sisa Prio Close"]
    lines += [f"{name:<{NAME_WIDTH}} {row['sisa']:>4} {row['prioritas'] or '-':>4} {row['close'] or '-':>5}" for name, row in zip(names, rows)]
    return "<pre>" + escape("\n".join(lines)) + "</pre>"


def recap(board: work.Board, area: str, requests: int = 0) -> View:
    team, actions = work.team_progress(board, area), work.follow_ups(board, area)
    tasks = [task for person in board.in_area(area) for task in person.tasks]
    orders, urgent = {task.internet for task in tasks}, {task.internet for task in tasks if task.category == work.URGENT}
    chosen = [row for index, row in enumerate(team) if index < TEAM_TOP or row["prioritas"] or row["close"] or row["lapor"]][:TEAM_ROWS]
    rest = [row for row in team if row not in chosen]
    reported = [row for row in team if row["lapor"]]
    lines = ["<b>Rekap replacement ONT</b>", f"{escape(area.title().replace('Sa ', 'SA ') if area else 'Semua SA')} · {board.now.strftime('%d/%m %H.%M')}", "",
             f"📦 Sisa: <b>{len(orders)}</b> order", f"🔴 Prioritas: <b>{len(urgent)}</b> order", f"✅ Close hari ini: <b>{sum(row['close'] for row in team)}</b> order",
             f"📝 Dilaporkan diganti: <b>{sum(row['lapor'] for row in team)}</b> order"]
    if reported:
        lines.append(escape(", ".join(f"{name} {row['lapor']}" for name, row in zip(short_names([row["nama"] for row in reported], NAME_WIDTH), reported[:TEAM_ROWS]))))
    best = sorted((row for row in team if row["close"] >= CLOSE_TARGET), key=lambda row: (-row["close"], row["nama"]))
    lines += ["", f"🏆 <b>Close {CLOSE_TARGET} atau lebih hari ini</b>"]
    lines += [f"{index}. {escape(row['nama'].title())} · <b>{row['close']}</b> order" for index, row in enumerate(best, 1)] or ["Belum ada."]
    if chosen:
        lines += ["", table(chosen)]
    if rest:
        lines.append(f"{len(rest)} teknisi lain: sisa {sum(row['sisa'] for row in rest)}, prioritas {sum(row['prioritas'] for row in rest)}, close {sum(row['close'] for row in rest)}")
    problems = [f"• {count} {escape(reason[0].lower() + reason[1:])}" for reason, count in Counter(action.reason for action in actions).items()]
    if len(tasks) > len(orders):
        problems.append(f"• {len(tasks) - len(orders)} order tercatat pada dua teknisi (Tactical dan {model.LIST_NAME}), dihitung di keduanya")
    offline = [row for row in team if row["sisa"] and not row["terhubung"]]
    if offline:
        problems.append(f"• {len(offline)} teknisi belum terhubung ke bot ({sum(row['sisa'] for row in offline)} order)")
    if problems:
        lines += ["", "⚠️ <b>Perlu ditindak</b>", *problems]
    lines += ["", f"<i>Sisa = order di Tactical dan {model.LIST_NAME} yang belum close", "Prio = sisa yang ada tiket dan sudah Request Mati", freshness(board) + "</i>"]
    rows = [[button(f"Lihat yang perlu ditindak ({len(actions)})", "x", 1)]] if actions else []
    if requests:
        rows.append([InlineKeyboardButton(f"Permintaan terhubung ({requests})", callback_data="oh:n")])
    rows += [[button("Belum terhubung", "u", 1), button("Lihat per teknisi", "w", 1)], [button("Muat ulang", "t")]]
    return "\n".join(lines), InlineKeyboardMarkup(rows)


def pager(verb: str, page: int, pages: int) -> list[list[InlineKeyboardButton]]:
    moves = [button("‹ Sebelumnya", verb, page - 1)] * (page > 1) + [button("Berikutnya ›", verb, page + 1)] * (page < pages)
    return ([moves] if moves else []) + [[button("‹ Kembali ke rekap", "t")]]


def action_list(board: work.Board, area: str, page: int) -> View:
    part, page, pages = cut(work.follow_ups(board, area), page, ACTION_PAGE)
    lines, previous = [f"<b>Perlu ditindak</b> · {page}/{pages}"], None
    for action in part:
        if action.reason != previous:
            lines += ["", f"<b>{escape(action.reason)}</b>"]
            previous = action.reason
        note = f"\n   Tactical: {escape(action.task.tactical)}" if action.task.held_by_other else ""
        lines.append(f"<code>{action.task.internet}</code> · {escape(action.name)}{note}")
    return "\n".join(lines if part else [*lines, "Tidak ada."]), InlineKeyboardMarkup(pager("x", page, pages))


def offline_list(board: work.Board, area: str, page: int) -> View:
    people = sorted((person for person in board.in_area(area) if person.tasks and not (person.technician and person.technician.chat)), key=lambda person: (-len(person.tasks), person.name))
    part, page, pages = cut(people, page, ACTION_PAGE)
    lines = [f"<b>Belum terhubung ke bot</b> · {len(people)} teknisi · {page}/{pages}", ""]
    lines += [f"{escape(person.name)} · {len(person.tasks)} order · " + ("belum punya chat" if person.technician else "nama tidak ditemukan di GITA") for person in part]
    lines += ["", "Minta teknisi membuka bot lalu menekan Start. Permintaannya masuk ke pemilik bot untuk dipilihkan namanya."]
    return "\n".join(lines), InlineKeyboardMarkup(pager("u", page, pages))


def people_list(board: work.Board, area: str, page: int) -> View:
    people = sorted((person for person in board.in_area(area) if person.technician and person.tasks), key=lambda person: person.name)
    part, page, pages = cut(people, page, PEOPLE_PAGE)
    rows = [[button(f"{person.name[:32]} ({len(person.tasks)})", "s", person.technician.id)] for person in part]
    return f"<b>Pilih teknisi</b> · {len(people)} orang · {page}/{pages}", InlineKeyboardMarkup(rows + pager("w", page, pages))
