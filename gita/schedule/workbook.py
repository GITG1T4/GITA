from __future__ import annotations

import re
from collections import Counter
from copy import copy
from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.formatting.rule import CellIsRule, DataBarRule
from openpyxl.drawing.line import LineProperties
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from gita.schedule.publishing import MONTH_NAMES, STATUS_NAMES

WEEKDAY_NAMES = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
STATUS_COLORS = {
    "M": ("F3F5F8", "5B6675"),
    "L": ("3F4E66", "FFFFFF"),
    "C": ("DDEBFA", "123F73"),
    "I": ("FFE9B0", "6E4A00"),
    "S": ("FFE9B0", "6E4A00"),
    "A": ("F9D5D7", "7E1219"),
}
INK, MUTED, LINE, PANEL, HEADER, ACCENT = "1F2733", "5B6675", "D5DBE3", "F3F5F8", "26334A", "C8202A"
MATCH, MISMATCH, WAITING, BAR = "1B8459", "C8202A", "A87400", "9DB4CF"
EDGES = {"PLAIN": Side("thin", LINE), "MATCH": Side("thin", MATCH), "UNVERIFIED": Side("dashed", WAITING), "MISMATCH": Side("medium", MISMATCH), "GROUP": Side("medium", HEADER)}
EDGE_STRENGTH = {"PLAIN": 0, "MATCH": 1, "UNVERIFIED": 2, "MISMATCH": 3}
ROW_LINES = (("top", "PLAIN"), ("bottom", "PLAIN"))
UNDERLINE = (("bottom", "PLAIN"),)
HEADER_ROW, FIRST_ROW, FIRST_DAY_COLUMN = 7, 8, 4
PLAN_CODES = ("M", "L", "C", "I", "S", "A")
SUMMARY_LABELS = (*PLAN_CODES, "% Masuk", "Hadir", "Mangkir", "% Kehadiran", "Lurus", "Tidak lurus", "% Lurus")
DAY_LABELS = ("Masuk, orang", "% Masuk", "Hadir di Tactical", "Mangkir di Tactical", "% Kehadiran")
ATTENTION_LIMIT = 10
COUNT_FORMAT = '0;-0;"–"'
OVERVIEW_COLUMNS = 24
FORMULA_CELL = re.compile(r'<c r="([A-Z]+[0-9]+)"([^>]*)><f>(.*?)</f><v\s*(?:/>|></v>)</c>', re.DOTALL)
RULES = (
    "Hari wajib masuk adalah jadwal Masuk dan Mangkir. Libur, cuti, izin, dan sakit tidak ikut dihitung.",
    "% Kehadiran = hadir ÷ (hadir + mangkir) pada hari wajib masuk yang sudah terbaca di Tactical.",
    "% Lurus = tanggal yang cocok dengan Tactical ÷ seluruh tanggal yang sudah terbaca.",
    "Jadwal libur dan Tactical mangkir dihitung lurus, karena libur tidak wajib absen.",
    "Persentase kosong berarti belum ada data Tactical, bukan 0%.",
)


@dataclass
class Tally:
    plan: Counter = field(default_factory=Counter)
    present: int = 0
    absent: int = 0
    matched: int = 0
    mismatched: int = 0

    def add(self, planned: str, actual: str, comparison: str) -> None:
        if planned:
            self.plan[planned] += 1
        if planned in {"M", "A"}:
            self.present += actual == "M"
            self.absent += actual == "A"
        self.matched += comparison == "MATCH"
        self.mismatched += comparison == "MISMATCH"

    def include(self, other: Tally) -> None:
        self.plan.update(other.plan)
        self.present += other.present
        self.absent += other.absent
        self.matched += other.matched
        self.mismatched += other.mismatched

    def summary(self) -> list[float | str]:
        return [
            *(self.plan[code] for code in PLAN_CODES), ratio(self.plan["M"], self.plan.total()),
            self.present, self.absent, ratio(self.present, self.present + self.absent),
            self.matched, self.mismatched, ratio(self.matched, self.matched + self.mismatched),
        ]


def ratio(part: int, whole: int) -> float | str:
    return part / whole if whole else ""


def ratio_formula(part: str, whole: str) -> str:
    return f'=IF({whole}=0,"",{part}/({whole}))'


def number_format(label: str) -> str:
    return "0%" if label.startswith("% ") else COUNT_FORMAT


def fill(color: str) -> PatternFill:
    return PatternFill("solid", fgColor=color)


def long_date(value: date) -> str:
    return f"{value.day} {MONTH_NAMES[value.month - 1]} {value.year}"


class ScheduleWorkbook:
    def __init__(self, board: dict[str, Any], month: date, now: datetime, scope_label: str):
        self.month, self.now, self.scope_label = month, now, scope_label
        self.downloaded_at = board["downloaded_at"]
        self.days = [item["date"] for item in board["days"]]
        self.rows = sorted(board["rows"], key=lambda row: (row["sto"], str(row["name"]).casefold()))
        self.last_row = FIRST_ROW + max(len(self.rows), 1) - 1
        self.last_day_column = FIRST_DAY_COLUMN + len(self.days) - 1
        self.summary_column = self.last_day_column + 2
        self.identity_column = self.summary_column + len(SUMMARY_LABELS) + 1
        self.row_tallies, self.day_tallies = self.count()
        self.total = Tally()
        for tally in self.row_tallies:
            self.total.include(tally)
        self.cached: dict[str, dict[str, float | str]] = {}
        self.styles: dict[tuple, Any] = {}
        self.book = Workbook()
        self.book.properties.creator = "GITA"
        self.book.properties.title = f"Jadwal teknisi {self.month_label}"

    @property
    def month_label(self) -> str:
        return f"{MONTH_NAMES[self.month.month - 1]} {self.month.year}"

    def count(self) -> tuple[list[Tally], list[Tally]]:
        by_row, by_day = [Tally() for _ in self.rows], [Tally() for _ in self.days]
        for row, row_tally in zip(self.rows, by_row):
            for cell, day_tally in zip(row["cells"], by_day):
                for tally in (row_tally, day_tally):
                    tally.add(cell["code"], self.actual_code(cell), cell["comparison"])
        return by_row, by_day

    @staticmethod
    def actual_code(cell: dict[str, Any]) -> str:
        return "" if cell["comparison"] == "FUTURE" else cell["actual_code"]

    def put(self, sheet, row: int, column: int, value, *, size=10, bold=False, color=INK, background=None, align="left", number=None, border=()):
        cell = sheet.cell(row, column)
        if isinstance(value, str):
            cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
            cell.data_type = "s"
        else:
            cell.value = value
        style = (size, bold, color, background, align, number, border)
        if style not in self.styles:
            self.styles[style] = self.register_style(cell, *style)
        cell._style = copy(self.styles[style])
        return cell

    @staticmethod
    def register_style(cell, size, bold, color, background, align, number, border):
        cell.font = Font(name="Calibri", size=size, bold=bold, color=color)
        cell.alignment = Alignment(horizontal=align, vertical="center")
        cell.fill = fill(background) if background else PatternFill()
        cell.number_format = number or "General"
        cell.border = Border(**{edge: EDGES[name] for edge, name in border})
        return copy(cell._style)

    def put_formula(self, sheet, row: int, column: int, formula: str, result: float | str, **style) -> None:
        cell = self.put(sheet, row, column, None, **style)
        cell.value = formula
        self.cached.setdefault(sheet.title, {})[cell.coordinate] = result

    def put_heading(self, sheet, title: str, subtitle: str, last_column: int) -> None:
        for column in range(1, last_column + 1):
            sheet.cell(1, column).fill = fill(ACCENT)
        sheet.row_dimensions[1].height = 5
        sheet.row_dimensions[2].height = 34
        sheet.row_dimensions[3].height = 18
        self.put(sheet, 2, 2, title, size=20, bold=True)
        self.put(sheet, 3, 2, subtitle, color=MUTED)
        sheet.sheet_view.showGridLines = False

    def prepare_print(self, sheet, repeated_rows: str | None = None) -> None:
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
        sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_margins.left = sheet.page_margins.right = 0.3
        sheet.page_margins.top, sheet.page_margins.bottom = 0.45, 0.75
        sheet.oddFooter.left.text = f"GITA, jadwal teknisi {self.month_label}"
        sheet.oddFooter.right.text = "Halaman &P dari &N"
        if repeated_rows:
            sheet.print_title_rows = repeated_rows

    def subtitle(self) -> str:
        downloaded = f"Tactical diunduh {long_date(self.downloaded_at)} {self.downloaded_at:%H.%M}" if self.downloaded_at else "Tactical belum diunduh"
        return f"{len(self.rows)} teknisi {self.scope_label}. {downloaded}. Dibuat {long_date(self.now)} {self.now:%H.%M} WIB."

    def comparison_at(self, row: int, day: int) -> str:
        if not (0 <= row < len(self.rows) and 0 <= day < len(self.days)):
            return "PLAIN"
        comparison = self.rows[row]["cells"][day]["comparison"]
        return comparison if comparison in EDGE_STRENGTH else "PLAIN"

    def comparison_border(self, row: int, day: int) -> tuple[tuple[str, str], ...]:
        own = self.comparison_at(row, day)
        neighbours = {"left": (row, day - 1), "right": (row, day + 1), "top": (row - 1, day), "bottom": (row + 1, day)}
        return tuple((edge, max(own, self.comparison_at(*place), key=EDGE_STRENGTH.get)) for edge, place in neighbours.items())

    def put_calendar_header(self, sheet) -> None:
        for column, label in ((1, "No"), (2, "Nama"), (3, "STO")):
            self.put_header_cell(sheet, column, label, "left" if column == 2 else "center")
        for index, current in enumerate(self.days):
            column = FIRST_DAY_COLUMN + index
            background = ACCENT if current == self.now.date() else HEADER
            color = "FFC9CC" if current.weekday() >= 5 and background == HEADER else "FFFFFF"
            self.put(sheet, HEADER_ROW - 1, column, WEEKDAY_NAMES[current.weekday()][:3], size=8, color=color, background=background, align="center")
            self.put(sheet, HEADER_ROW, column, current.day, size=11, bold=True, color=color, background=background, align="center")
            sheet.column_dimensions[get_column_letter(column)].width = 4.6
        sheet.row_dimensions[HEADER_ROW - 1].height = 16
        sheet.row_dimensions[HEADER_ROW].height = 20
        sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width, sheet.column_dimensions["C"].width = 5, 32, 8
        sheet.freeze_panes = sheet.cell(FIRST_ROW, FIRST_DAY_COLUMN)

    def put_header_cell(self, sheet, column: int, label: str, align="center") -> None:
        self.put(sheet, HEADER_ROW - 1, column, None, background=HEADER)
        self.put(sheet, HEADER_ROW, column, label, bold=True, color="FFFFFF", background=HEADER, align=align)

    def put_people(self, sheet) -> None:
        for index, row in enumerate(self.rows):
            line = FIRST_ROW + index
            starts_group = index > 0 and row["sto"] != self.rows[index - 1]["sto"]
            border = (("top", "GROUP" if starts_group else "PLAIN"), ("bottom", "PLAIN"))
            self.put(sheet, line, 1, index + 1, color=MUTED, align="center", border=border)
            self.put(sheet, line, 2, str(row["name"] or ""), bold=True, border=border)
            self.put(sheet, line, 3, str(row["sto"] or ""), color=MUTED, align="center", border=border)
            sheet.row_dimensions[line].height = 19

    def put_legend(self, sheet) -> None:
        self.put(sheet, 4, 2, "Isi sel: jadwal. Warna border: hasil cek Tactical.", size=9, color=MUTED)
        sheet.row_dimensions[4].height = 20
        column = FIRST_DAY_COLUMN
        for code in PLAN_CODES:
            background, color = STATUS_COLORS[code]
            self.put(sheet, 4, column, code, bold=True, color=color, background=background, align="center")
            self.put(sheet, 4, column + 1, STATUS_NAMES[code], size=9, color=MUTED)
            column += 3
        for comparison, label in (("MATCH", "Lurus"), ("MISMATCH", "Tidak lurus"), ("UNVERIFIED", "Belum ada absen")):
            self.put(sheet, 4, column, None, border=tuple((edge, comparison) for edge in ("left", "right", "top", "bottom")))
            self.put(sheet, 4, column + 1, label, size=9, color=MUTED)
            column += 4

    def build_schedule(self) -> None:
        sheet = self.book.active
        sheet.title = "Jadwal"
        sheet.sheet_properties.tabColor = ACCENT
        self.put_heading(sheet, f"Jadwal teknisi {self.month_label}", self.subtitle(), self.identity_column + 1)
        self.put_legend(sheet)
        self.put_calendar_header(sheet)
        self.put_people(sheet)
        for row_index, row in enumerate(self.rows):
            for day_index, cell in enumerate(row["cells"]):
                background, color = STATUS_COLORS.get(cell["code"], ("FFFFFF", INK))
                self.put(sheet, FIRST_ROW + row_index, FIRST_DAY_COLUMN + day_index, cell["code"] or None, bold=cell["code"] != "M", color=color, background=background,
                         align="center", border=self.comparison_border(row_index, day_index))
        self.put_row_summaries(sheet)
        self.put_day_summaries(sheet)
        grid = f"{get_column_letter(FIRST_DAY_COLUMN)}{FIRST_ROW}:{get_column_letter(self.last_day_column)}{self.last_row}"
        for code, (background, color) in STATUS_COLORS.items():
            sheet.conditional_formatting.add(grid, CellIsRule(operator="equal", formula=[f'"{code}"'], fill=PatternFill("solid", bgColor=background), font=Font(color=color)))
        choices = DataValidation(type="list", formula1=f'"{",".join(PLAN_CODES)}"', allow_blank=True, showErrorMessage=True, errorTitle="Status tidak dikenal", error="Pakai M, L, C, I, S, atau A.")
        choices.add(grid)
        sheet.add_data_validation(choices)
        self.prepare_print(sheet, f"{HEADER_ROW - 1}:{HEADER_ROW}")

    def put_row_summaries(self, sheet) -> None:
        start = self.summary_column
        for column, label in ((start, "Jadwal, jumlah hari"), (start + 7, "Tactical")):
            self.put(sheet, HEADER_ROW - 1, column, label, size=8, color="FFFFFF", background=HEADER)
        for offset, label in enumerate(SUMMARY_LABELS):
            self.put(sheet, HEADER_ROW, start + offset, label, size=9, bold=True, color="FFFFFF", background=HEADER, align="center")
            sheet.cell(HEADER_ROW - 1, start + offset).fill = fill(HEADER)
            sheet.column_dimensions[get_column_letter(start + offset)].width = 5 if offset < len(PLAN_CODES) else 12 if label.startswith("% ") else 10
        for column, label, width in ((self.identity_column, "NIK", 13), (self.identity_column + 1, "Real Job", 28)):
            self.put_header_cell(sheet, column, label, "left")
            sheet.column_dimensions[get_column_letter(column)].width = width
        for spacer in (self.last_day_column + 1, self.identity_column - 1):
            sheet.column_dimensions[get_column_letter(spacer)].width = 1.5
        letters = [get_column_letter(start + offset) for offset in range(len(SUMMARY_LABELS))]
        for index, (row, tally) in enumerate(zip(self.rows, self.row_tallies)):
            line = FIRST_ROW + index
            plan = f"{get_column_letter(FIRST_DAY_COLUMN)}{line}:{get_column_letter(self.last_day_column)}{line}"
            for offset, (formula, result) in enumerate(zip(self.summary_formulas(plan, [f"{letter}{line}" for letter in letters]), tally.summary())):
                self.put_formula(sheet, line, start + offset, formula, result, align="center", border=ROW_LINES, number=number_format(SUMMARY_LABELS[offset]),
                                 bold=SUMMARY_LABELS[offset].startswith("% "), color=MISMATCH if SUMMARY_LABELS[offset] == "Mangkir" and result else INK)
            self.put(sheet, line, self.identity_column, str(row["nik"] or ""), color=MUTED, border=ROW_LINES)
            self.put(sheet, line, self.identity_column + 1, str(row["job"] or ""), color=MUTED, border=ROW_LINES)
        for label, color in (("% Masuk", BAR), ("% Kehadiran", "8CCBB0"), ("% Lurus", "8CCBB0")):
            letter = letters[SUMMARY_LABELS.index(label)]
            sheet.conditional_formatting.add(f"{letter}{FIRST_ROW}:{letter}{self.last_row}", DataBarRule("num", 0, "num", 1, color=color))

    @staticmethod
    def summary_formulas(plan: str, cells: list[str]) -> list[str]:
        actual = f"Tactical!{plan}"
        duty = f'(({plan}="M")+({plan}="A"))'
        straight = f'(({plan}={actual})+({plan}="L")*({actual}="A"))'
        read = f'({plan}<>"")*({actual}<>"")'
        present, absent, matched, mismatched = cells[7], cells[8], cells[10], cells[11]
        return [
            *(f'=COUNTIF({plan},"{code}")' for code in PLAN_CODES),
            ratio_formula(cells[0], f"SUM({cells[0]}:{cells[5]})"),
            f'=SUMPRODUCT({duty}*({actual}="M"))', f'=SUMPRODUCT({duty}*({actual}="A"))', ratio_formula(present, f"{present}+{absent}"),
            f"=SUMPRODUCT({read}*{straight})", f"=SUMPRODUCT({read}*(1-{straight}))", ratio_formula(matched, f"{matched}+{mismatched}"),
        ]

    def put_day_summaries(self, sheet) -> None:
        for offset, label in enumerate(DAY_LABELS):
            line = self.last_row + 2 + offset
            self.put(sheet, line, 1, None, background=PANEL, border=ROW_LINES)
            self.put(sheet, line, 2, label, bold=True, background=PANEL, border=ROW_LINES)
            self.put(sheet, line, 3, None, background=PANEL, border=ROW_LINES)
            sheet.row_dimensions[line].height = 18
        for index, tally in enumerate(self.day_tallies):
            column = FIRST_DAY_COLUMN + index
            letter, top = get_column_letter(column), self.last_row + 2
            plan = f"{letter}{FIRST_ROW}:{letter}{self.last_row}"
            duty = f'(({plan}="M")+({plan}="A"))'
            formulas = (
                f'=COUNTIF({plan},"M")', ratio_formula(f"{letter}{top}", f"COUNTA({plan})"),
                f'=SUMPRODUCT({duty}*(Tactical!{plan}="M"))', f'=SUMPRODUCT({duty}*(Tactical!{plan}="A"))',
                ratio_formula(f"{letter}{top + 2}", f"{letter}{top + 2}+{letter}{top + 3}"),
            )
            results = (tally.plan["M"], ratio(tally.plan["M"], tally.plan.total()), tally.present, tally.absent, ratio(tally.present, tally.present + tally.absent))
            for offset, (formula, result) in enumerate(zip(formulas, results)):
                percent = DAY_LABELS[offset].startswith("% ")
                self.put_formula(sheet, top + offset, column, formula, result, size=8 if percent else 10, bold=percent, align="center", background=PANEL, border=ROW_LINES, number=number_format(DAY_LABELS[offset]))

    def build_tactical(self) -> None:
        sheet = self.book.create_sheet("Tactical")
        self.put_heading(sheet, f"Status Tactical {self.month_label}", "Posisi baris dan tanggal sama dengan lembar Jadwal. Sel kosong berarti belum ada absen atau tanggalnya belum tiba.", self.last_day_column)
        self.put_calendar_header(sheet)
        self.put_people(sheet)
        shades = {"MATCH": ("E3F3EB", "14613F"), "MISMATCH": ("F9D5D7", "7E1219")}
        for row_index, row in enumerate(self.rows):
            for day_index, cell in enumerate(row["cells"]):
                actual = self.actual_code(cell)
                background, color = shades.get(cell["comparison"], ("FFFFFF", MUTED))
                self.put(sheet, FIRST_ROW + row_index, FIRST_DAY_COLUMN + day_index, actual or None, color=color, background=background, align="center", border=self.comparison_border(row_index, day_index))
        self.prepare_print(sheet, f"{HEADER_ROW - 1}:{HEADER_ROW}")

    def build_mismatches(self) -> None:
        sheet = self.book.create_sheet("Tidak lurus")
        found = [(current, row, cell) for row in self.rows for current, cell in zip(self.days, row["cells"]) if cell["comparison"] == "MISMATCH"]
        found.sort(key=lambda item: (item[0], str(item[1]["name"]).casefold()))
        columns = (("No", 5), ("Tanggal", 14), ("Hari", 10), ("Nama", 34), ("STO", 10), ("Jadwal", 12), ("Tactical", 12), ("Jam absen", 12), ("Catatan jadwal", 48))
        note = f"{len(found)} tanggal perlu dicek korlap atau admin." if found else "Semua tanggal yang sudah terbaca lurus dengan Tactical."
        self.put_heading(sheet, f"Jadwal tidak lurus {self.month_label}", note, len(columns))
        for column, (label, width) in enumerate(columns, 1):
            self.put(sheet, 5, column, label, bold=True, color="FFFFFF", background=HEADER)
            sheet.column_dimensions[get_column_letter(column)].width = width
        sheet.row_dimensions[5].height = 22
        for index, (current, row, cell) in enumerate(found):
            time_text = cell["presence_time"].replace("—", "")
            values = (index + 1, current, WEEKDAY_NAMES[current.weekday()], str(row["name"] or ""), str(row["sto"] or ""), STATUS_NAMES[cell["code"]], STATUS_NAMES[cell["actual_code"]], time_text, str(cell["note"] or ""))
            for column, value in enumerate(values, 1):
                self.put(sheet, 6 + index, column, value, border=UNDERLINE, number="dd/mm/yyyy" if column == 2 else None, color=MISMATCH if column == 7 else INK, bold=column in {4, 7})
        sheet.freeze_panes = "A6"
        if found:
            sheet.auto_filter.ref = f"A5:{get_column_letter(len(columns))}{5 + len(found)}"
        self.prepare_print(sheet, "5:5")

    def build_overview(self) -> None:
        sheet = self.book.create_sheet("Ringkasan", 1)
        self.put_heading(sheet, f"Ringkasan {self.month_label}", self.subtitle(), OVERVIEW_COLUMNS)
        for column, width in enumerate((2, 30, 11, 11, 11, 11, 11, 13, 13, 3), 1):
            sheet.column_dimensions[get_column_letter(column)].width = width
        self.put_headline(sheet)
        line = self.put_group_table(sheet, 9, "Per STO", "sto", 3)
        line = self.put_group_table(sheet, line + 2, "Per Real Job", "job", self.identity_column + 1)
        line = self.put_attention(sheet, line + 2)
        self.put(sheet, line + 2, 2, "Cara hitung", size=12, bold=True)
        for offset, rule in enumerate(RULES, 1):
            self.put(sheet, line + 2 + offset, 2, rule, color=MUTED)
        top = self.last_row + 2
        self.put_chart(sheet, "K5", "Masuk menurut jadwal dan hadir di Tactical, orang per tanggal", {top: BAR, top + 2: MATCH}, "0")
        self.put_chart(sheet, "K23", "Kehadiran per tanggal, persen", {top + 4: MATCH}, "0%")
        self.prepare_print(sheet)

    def summary_range(self, label: str) -> str:
        letter = get_column_letter(self.summary_column + SUMMARY_LABELS.index(label))
        return f"Jadwal!${letter}${FIRST_ROW}:${letter}${self.last_row}"

    def put_headline(self, sheet) -> None:
        total = dict(zip(SUMMARY_LABELS, self.total.summary()))
        summed = {label: f"SUM({self.summary_range(label)})" for label in SUMMARY_LABELS}
        planned = "+".join(summed[code] for code in PLAN_CODES)
        cards = (
            (2, 2, "Teknisi", f"=COUNTA(Jadwal!$B${FIRST_ROW}:$B${self.last_row})", len(self.rows), "0", INK),
            (3, 4, "Hari masuk di jadwal", ratio_formula(summed["M"], planned), total["% Masuk"], "0.0%", INK),
            (5, 6, "Kehadiran", ratio_formula(summed["Hadir"], f'{summed["Hadir"]}+{summed["Mangkir"]}'), total["% Kehadiran"], "0.0%", MATCH),
            (7, 8, "Lurus dengan Tactical", ratio_formula(summed["Lurus"], f'{summed["Lurus"]}+{summed["Tidak lurus"]}'), total["% Lurus"], "0.0%", MATCH),
            (9, 9, "Mangkir, hari", "=" + summed["Mangkir"], total["Mangkir"], "0", MISMATCH),
        )
        for first, last, label, formula, result, number, color in cards:
            for column in range(first, last + 1):
                for line in (5, 6):
                    self.put(sheet, line, column, None, background=PANEL)
            self.put_formula(sheet, 5, first, formula, result, size=22, bold=True, color=color, background=PANEL, number=number)
            self.put(sheet, 6, first, label, size=9, color=MUTED, background=PANEL)
            if last > first:
                sheet.merge_cells(start_row=5, start_column=first, end_row=5, end_column=last)
                sheet.merge_cells(start_row=6, start_column=first, end_row=6, end_column=last)
        sheet.row_dimensions[5].height, sheet.row_dimensions[6].height = 36, 18

    def put_group_table(self, sheet, line: int, title: str, key: str, source_column: int) -> int:
        groups: dict[str, Tally] = {}
        sizes: Counter = Counter()
        for row, tally in zip(self.rows, self.row_tallies):
            name = str(row[key] or "")
            groups.setdefault(name, Tally()).include(tally)
            sizes[name] += 1
        letter = get_column_letter(source_column)
        source = f"Jadwal!${letter}${FIRST_ROW}:${letter}${self.last_row}"
        self.put(sheet, line, 2, title, size=12, bold=True)
        labels = (title.removeprefix("Per "), "Teknisi", "Masuk", "Libur", "Hadir", "Mangkir", "% Kehadiran", "% Lurus")
        for offset, label in enumerate(labels):
            self.put(sheet, line + 1, 2 + offset, label, bold=True, color="FFFFFF", background=HEADER, align="left" if offset == 0 else "center")
        sheet.row_dimensions[line + 1].height = 20
        first = line + 2
        for index, name in enumerate(sorted(groups)):
            current, tally = first + index, groups[name]
            summed = lambda label: f"SUMIFS({self.summary_range(label)},{source},$B{current})"
            values = (
                (f"=COUNTIF({source},$B{current})", sizes[name]), ("=" + summed("M"), tally.plan["M"]), ("=" + summed("L"), tally.plan["L"]),
                ("=" + summed("Hadir"), tally.present), ("=" + summed("Mangkir"), tally.absent),
                (ratio_formula(f"F{current}", f"F{current}+G{current}"), ratio(tally.present, tally.present + tally.absent)),
                (ratio_formula(summed("Lurus"), f'{summed("Lurus")}+{summed("Tidak lurus")}'), ratio(tally.matched, tally.matched + tally.mismatched)),
            )
            self.put(sheet, current, 2, name, bold=True, border=UNDERLINE)
            for label, column, (formula, result) in zip(labels[1:], range(3, 10), values):
                self.put_formula(sheet, current, column, formula, result, align="center", border=UNDERLINE, number=number_format(label), bold=label.startswith("% "))
        last = first + len(groups) - 1
        if groups:
            sheet.conditional_formatting.add(f"H{first}:I{last}", DataBarRule("num", 0, "num", 1, color="8CCBB0"))
        return max(last, line + 1)

    def put_attention(self, sheet, line: int) -> int:
        people = [(row, tally) for row, tally in zip(self.rows, self.row_tallies) if tally.absent or tally.mismatched]
        people.sort(key=lambda item: (-item[1].absent, -item[1].mismatched, str(item[0]["name"]).casefold()))
        self.put(sheet, line, 2, "Perlu perhatian, saat berkas dibuat", size=12, bold=True)
        if not people:
            self.put(sheet, line + 1, 2, "Belum ada mangkir atau jadwal yang tidak lurus.", color=MUTED)
            return line + 1
        labels = ("Nama", "STO", "Mangkir", "Tidak lurus", "Hadir", "% Kehadiran")
        for offset, label in enumerate(labels):
            self.put(sheet, line + 1, 2 + offset, label, bold=True, color="FFFFFF", background=HEADER, align="left" if offset == 0 else "center")
        sheet.row_dimensions[line + 1].height = 20
        for index, (row, tally) in enumerate(people[:ATTENTION_LIMIT]):
            values = (str(row["name"] or ""), str(row["sto"] or ""), tally.absent, tally.mismatched, tally.present, ratio(tally.present, tally.present + tally.absent))
            for offset, value in enumerate(values):
                self.put(sheet, line + 2 + index, 2 + offset, value, bold=offset in {0, 2}, color=MISMATCH if offset == 2 and value else INK, align="left" if offset == 0 else "center", border=UNDERLINE, number=None if offset < 2 else number_format(labels[offset]))
        return line + 1 + len(people[:ATTENTION_LIMIT])

    def put_chart(self, sheet, place: str, title: str, series_colors: dict[int, str], axis_format: str) -> None:
        source = self.book["Jadwal"]
        chart = BarChart()
        chart.type, chart.gapWidth, chart.overlap, chart.roundedCorners = "col", 40, 0, False
        chart.title = title
        chart.title.overlay = False
        chart.height, chart.width = 9, 24
        chart.legend.position, chart.legend.overlay = "b", False
        for line, color in series_colors.items():
            chart.add_data(Reference(source, min_col=2, max_col=self.last_day_column, min_row=line), from_rows=True, titles_from_data=True)
            series = chart.series[-1]
            series.val.numRef.f = series.val.numRef.f.replace("$C$", f"${get_column_letter(FIRST_DAY_COLUMN)}$")
            series.graphicalProperties.solidFill = color
        chart.set_categories(Reference(source, min_col=FIRST_DAY_COLUMN, max_col=self.last_day_column, min_row=HEADER_ROW))
        chart.x_axis.delete = chart.y_axis.delete = False
        chart.y_axis.scaling.min = 0
        chart.y_axis.scaling.max = 1 if axis_format == "0%" else None
        chart.y_axis.number_format = axis_format
        chart.y_axis.majorGridlines.spPr = GraphicalProperties(ln=LineProperties(solidFill=LINE))
        if len(series_colors) == 1:
            chart.legend = None
        sheet.add_chart(chart, place)

    def save(self) -> bytes:
        self.build_schedule()
        self.build_tactical()
        self.build_mismatches()
        self.build_overview()
        content = BytesIO()
        self.book.save(content)
        return store_results(content, [self.cached.get(title, {}) for title in self.book.sheetnames])


def store_results(content: BytesIO, results: list[dict[str, float | str]]) -> bytes:
    finished = BytesIO()
    with ZipFile(content) as source, ZipFile(finished, "w", ZIP_DEFLATED) as target:
        for name in source.namelist():
            part = source.read(name)
            sheet = re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", name)
            if sheet and results[int(sheet[1]) - 1]:
                part = FORMULA_CELL.sub(lambda match: with_result(match, results[int(sheet[1]) - 1]), part.decode("utf-8")).encode("utf-8")
            target.writestr(name, part)
    return finished.getvalue()


def with_result(match: re.Match, results: dict[str, float | str]) -> str:
    place, attributes, formula = match.groups()
    value = results[place]
    kind = ' t="str"' if isinstance(value, str) else ""
    return f'<c r="{place}"{attributes}{kind}><f>{formula}</f><v>{value}</v></c>'


def build_workbook(board: dict[str, Any], month: date, now: datetime, scope_label: str) -> bytes:
    return ScheduleWorkbook(board, month, now, scope_label).save()
