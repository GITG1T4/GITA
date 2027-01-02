from __future__ import annotations

import argparse
import re
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bot
from gita.assistant import provider
from gita.assistant.agent import AssistantTool
from gita.shared.timezone import LOCAL_TIMEZONE
from gita.work_orders import assistant_tools
from gita.work_orders.capacity import Technician

CONVERSATION = "uji-tanya-ai"
SYNTHETIC_TOOLS = {"ringkasan_order", "daftar_order", "beban_teknisi", "cari_order", "kapasitas_order", "hadir_per_sto"}


class Question(NamedTuple):
    text: str
    required: tuple[str, ...]
    forbidden: tuple[str, ...] = ()


QUESTIONS = (
    Question(
        "dengan total team yang masuk hari ini coba di hitung apakah sanggup menghabiskan order hari ini.. khusus ao indihome, sa palangkaraya",
        (r"kurang|tidak sanggup|belum sanggup|tidak cukup", r"\b25\b", r"\b18\b"),
        (r"sangat sanggup", r"\b21 (orang|teknisi)"),
    ),
    Question(
        "coba hitung untuk sa palangkaraya saja total team yang masuk di setiap sto, semua grup",
        (r"\b16\b", r"PLK\W+PYM|PLK dan PYM|(dua|2|lebih dari satu) STO", r"KRI\W+(\w+\W+){0,3}?6\b", r"KKN\W+(\w+\W+){0,3}?(0\b|tidak ada|belum ada|nihil)"),
        (r"tidak memisahkan", r"asumsi"),
    ),
    Question("sa palangkaraya sto nya apa saja", ("PLK", "PYM", "KRI", "KSO", "KKN"), ("MTW", r"pangkalan bun")),
    Question(
        "apakah kamu bisa membedakan apa itu branch palangkaraya, sa palangkaraya, sa muara teweh",
        ("MTW", "PLK", "PPS"),
        (r"tidak memiliki akses", r"berikan daftar", r"tidak bisa (secara otomatis )?(mem|menebak)"),
    ),
    Question("untuk sa palangkaraya sto mana yang paling kurang tenaga untuk ao indihome", (r"PLK", r"\b4\b"), (r"asumsi",)),
    Question(
        "hari ini ada berapa ps di branch palangkaraya",
        (r"\b11\b", r"selesai|sudah"),
        (r"harus dikerjakan", r"dijadwalkan", r"target penyelesaian"),
    ),
    Question(
        "kalau sa palangkaraya saja berapa ps hari ini, rinci per jenis",
        (r"\b3\b", r"INDIHOME\W+(\w+\W+){0,3}?2\b|\b2\W+(\w+\W+){0,3}?INDIHOME", r"MO\W+(\w+\W+){0,3}?1\b|\b1\W+(\w+\W+){0,3}?MO"),
        (r"INDIBIZ\W+(\w+\W+){0,3}?[1-9]",),
    ),
    Question("berapa order yang belum dibagi di plk", (r"\b15\b",)),
    Question("kalau muara teweh berapa teknisi yang masuk", (r"\b5\b",), (r"\b16\b",)),
    Question("saldo mo di plk berapa", (r"\b9\b",)),
)


def make_technicians() -> list[Technician]:
    places = [
        ("PROVISIONING", "MASUK", "PLK", "PALANGKARAYA", 3),
        ("PROVISIONING", "MASUK", "PLK, PYM", "PALANGKARAYA", 1),
        ("PROVISIONING", "MASUK", "KRI", "PALANGKARAYA", 2),
        ("PROVISIONING", "MASUK", "KSO", "PALANGKARAYA", 1),
        ("PROVISIONING", "LIBUR", "KKN", "PALANGKARAYA", 1),
        ("PROVISIONING", "BELUM ADA STATUS", "PYM", "PALANGKARAYA", 1),
        ("B2C", "MASUK", "PLK", "PALANGKARAYA", 5),
        ("B2C", "MASUK", "KRI", "PALANGKARAYA", 4),
        ("PROVISIONING", "MASUK", "MTW", "MUARA TEWEH", 2),
        ("B2C", "MASUK", "PPS", "MUARA TEWEH", 3),
    ]
    people = [(group, status, sto, area) for group, status, sto, area, total in places for _ in range(total)]
    return [Technician(str(900001 + number), *person) for number, person in enumerate(people)]


def make_orders() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    now = datetime.now(LOCAL_TIMEZONE).replace(tzinfo=None)
    first, second, kri, mtw = "900001", "900002", "900005", "900019"
    plan = [
        ("PLK", "AO", "UNASSIGNED", "", 8), ("PLK", "AO", "PROGRESS", second, 2), ("PLK", "AO", "BLOCKED", second, 1),
        ("PLK", "AO", "AHR_DONE", first, 1), ("PLK", "MO", "ASSIGNED", second, 2), ("PLK", "MO", "UNASSIGNED", "", 7),
        ("PYM", "AO", "UNASSIGNED", "", 4), ("KRI", "AO", "ASSIGNED", kri, 8), ("KSO", "AO", "UNASSIGNED", "", 2),
        ("KKN", "AO", "UNASSIGNED", "", 1), ("MTW", "AO", "ASSIGNED", mtw, 5),
        ("PLK", "AO", "PS", first, 2), ("KRI", "MO", "PS", kri, 1), ("MTW", "AO", "PS", mtw, 8),
    ]
    rows = []
    for sto, prefix, status, nik, total in plan:
        for _ in range(total):
            number = len(rows) + 1
            person = {"main_technician_nik": nik, "main_technician_name": f"TEKNISI {nik[-2:]}"} if nik else {}
            rows.append({
                "canonical_order_id": number, "order_code": f"{prefix}-UJI{number:04d}", "order_prefix": prefix,
                "product": "INDIHOME", "sto2": sto, "assignment_status": status, "booking_date": now + timedelta(days=number % 3),
                "service_area": "SA MUARA TEWEH" if sto == "MTW" else "SA PALANGKARAYA",
                "canonical_technician_nik": nik, "canonical_technician_name": person.get("main_technician_name"), **person,
            })
    return [row for row in rows if row["assignment_status"] != "PS"], [row for row in rows if row["assignment_status"] == "PS"]


@contextmanager
def synthetic_tools() -> Iterator[list[AssistantTool]]:
    active, completed = make_orders()

    def fetch(**filters: Any) -> dict[str, Any]:
        return {"rows": [dict(row) for row in (completed if filters.get("date_basis") == "PS" else active)]}

    assistant_tools.snapshot_cache.update(expires_at=0.0, day=None, rows=[])
    with mock.patch.object(assistant_tools.postgres_store, "fetch_work_orders", side_effect=fetch), \
            mock.patch.object(bot, "load_branch_attendance", make_technicians):
        yield [tool if tool.name in SYNTHETIC_TOOLS else replace(tool, run=lambda **_: "Tidak ada data.") for tool in bot.build_ai_tools(True)]
    assistant_tools.snapshot_cache.update(expires_at=0.0, day=None, rows=[])


def record_calls(tools: list[AssistantTool], calls: list[str]) -> list[AssistantTool]:
    def wrap(tool: AssistantTool) -> AssistantTool:
        def run(**arguments: str) -> str:
            calls.append(f"{tool.name}({', '.join(arguments.values())})")
            return tool.run(**arguments)
        return replace(tool, run=run)
    return [wrap(tool) for tool in tools]


def find_problems(question: Question, answer: str) -> list[str]:
    missing = [f"tidak menyebut {pattern}" for pattern in question.required if not re.search(pattern, answer, re.IGNORECASE)]
    return missing + [f"memuat {pattern}" for pattern in question.forbidden if re.search(pattern, answer, re.IGNORECASE)]


def main() -> int:
    parser = argparse.ArgumentParser(description="Menguji jawaban TANYA AI memakai model sungguhan dan data buatan.")
    parser.add_argument("--model", help="Nama model Ollama; kosong berarti memakai pengaturan GITA.")
    parser.add_argument("--ulang", type=int, default=1, help="Berapa putaran obrolan dari awal.")
    options = parser.parse_args()
    if options.model:
        provider.OLLAMA_MODEL, provider.OLLAMA_FALLBACK_MODEL = options.model, ""
    failed = 0
    with synthetic_tools() as tools:
        for turn in range(1, options.ulang + 1):
            provider.clear_ai_conversation(CONVERSATION)
            for question in QUESTIONS:
                calls: list[str] = []
                started = time.monotonic()
                answer = provider.call_ollama_agent(question.text, record_calls(tools, calls), CONVERSATION)
                problems = find_problems(question, answer)
                failed += bool(problems)
                verdict = "GAGAL" if problems else "LOLOS"
                print(f"{verdict} putaran {turn}, {time.monotonic() - started:.0f} dtk | {question.text}\nAlat: {'; '.join(calls) or 'tidak ada'}")
                print(f"{answer}\n{'; '.join(problems)}\n")
    total = len(QUESTIONS) * options.ulang
    print(f"Hasil: {total - failed} dari {total} lolos.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
