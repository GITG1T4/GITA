from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date
from typing import Any


TACTICAL_MONTHLY_STATUS_MAP = {
    "M": "MASUK",
    "MASUK": "MASUK",
    "L": "LIBUR",
    "LIBUR": "LIBUR",
    "S": "SAKIT",
    "SAKIT": "SAKIT",
    "C": "CUTI",
    "CUTI": "CUTI",
    "I": "IZIN",
    "IZIN": "IZIN",
}


@dataclass(frozen=True)
class TacticalMonthlyParseResult:
    period_start: date
    rows: list[dict[str, Any]]
    technician_count: int
    status_cell_count: int
    known_status_count: int
    unknown_status_count: int
    unknown_codes: tuple[str, ...]
    available_dates: tuple[date, ...]


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return re.sub(r"\s+", " ", str(value)).strip()


def _normalized_header(value: Any) -> str:
    return _cell_text(value).upper().replace("_", " ")


def _clean_nik(value: Any) -> str:
    return re.sub(r"\D+", "", _cell_text(value))


def _month_start(value: date) -> date:
    return date(value.year, value.month, 1)


def _find_header(rows: list[list[Any]]) -> tuple[int, list[str]]:
    for index, row in enumerate(rows):
        headers = [_normalized_header(cell) for cell in row]
        has_unit = any(header in {"UNIT", "CRAFT ASAL"} for header in headers)
        if "NIK" in headers and has_unit and "CRAFT" in headers and any(
            header in {"NAMA", "NAMA TEKNISI"} for header in headers
        ):
            return index, headers
    raise ValueError(
        "Header rekap bulanan Tactical (NIK/NAMA/UNIT atau CRAFT_ASAL/CRAFT) tidak ditemukan"
    )


def _find_position(headers: list[str], *aliases: str) -> int | None:
    for alias in aliases:
        if alias in headers:
            return headers.index(alias)
    return None


def _find_day_positions(
    rows: list[list[Any]],
    header_index: int,
    craft_position: int,
    days_in_month: int,
) -> dict[int, int]:
    best: dict[int, int] = {}
    for candidate in rows[header_index : header_index + 4]:
        positions: dict[int, int] = {}
        for column, value in enumerate(candidate):
            if column <= craft_position:
                continue
            text = _cell_text(value)
            if not re.fullmatch(r"\d{1,2}", text):
                continue
            day = int(text)
            if 1 <= day <= days_in_month and day not in positions:
                positions[day] = column
        if len(positions) > len(best):
            best = positions
    if not best:
        raise ValueError("Kolom tanggal 1-31 pada rekap bulanan Tactical tidak ditemukan")
    return best


def parse_tactical_monthly_presence(
    values: list[list[Any]] | None,
    period_start: date,
    *,
    source: str = "TACTICAL_MONTHLY_XLS",
) -> TacticalMonthlyParseResult:
    rows = [list(row) for row in (values or []) if isinstance(row, (list, tuple))]
    if not rows:
        raise ValueError("File rekap bulanan Tactical kosong")

    period = _month_start(period_start)
    days_in_month = calendar.monthrange(period.year, period.month)[1]
    header_index, headers = _find_header(rows)
    positions = {
        "reg": _find_position(headers, "REG", "REGIONAL"),
        "witel": _find_position(headers, "WITEL"),
        "sektor": _find_position(headers, "SEKTOR", "SECTOR"),
        "sto": _find_position(headers, "STO"),
        "nik": _find_position(headers, "NIK"),
        "full_name": _find_position(headers, "NAMA TEKNISI", "NAMA"),
        # XLSX Tactical currently exports the visible UNIT column as CRAFT_ASAL.
        # Keep UNIT as the primary alias for compatibility with older exports.
        "unit": _find_position(headers, "UNIT", "CRAFT ASAL"),
        "craft": _find_position(headers, "CRAFT"),
    }
    required_missing = [key for key in ("nik", "full_name", "unit", "craft") if positions[key] is None]
    if required_missing:
        raise ValueError(f"Kolom wajib rekap Tactical tidak ditemukan: {', '.join(required_missing)}")

    day_positions = _find_day_positions(
        rows,
        header_index,
        int(positions["craft"]),
        days_in_month,
    )
    parsed: list[dict[str, Any]] = []
    technicians: set[str] = set()
    available_dates: set[date] = set()
    unknown_codes: set[str] = set()
    known_count = 0
    unknown_count = 0

    def value_at(row: list[Any], key: str) -> str:
        position = positions.get(key)
        return _cell_text(row[position]) if position is not None and position < len(row) else ""

    for raw_row in rows[header_index + 1 :]:
        nik = _clean_nik(value_at(raw_row, "nik"))
        if not nik:
            continue
        technicians.add(nik)
        profile = {
            "period_start": period,
            "nik": nik,
            "full_name": value_at(raw_row, "full_name"),
            "reg": value_at(raw_row, "reg"),
            "witel": value_at(raw_row, "witel"),
            "sektor": value_at(raw_row, "sektor"),
            "sto": value_at(raw_row, "sto"),
            "unit": value_at(raw_row, "unit"),
            "craft": value_at(raw_row, "craft"),
            "source": source,
        }
        for day, column in sorted(day_positions.items()):
            if column >= len(raw_row):
                continue
            raw_code = _normalized_header(raw_row[column])
            if not raw_code:
                continue
            status_date = date(period.year, period.month, day)
            normalized = TACTICAL_MONTHLY_STATUS_MAP.get(raw_code)
            if normalized:
                known_count += 1
                available_dates.add(status_date)
            else:
                unknown_count += 1
                unknown_codes.add(raw_code)
            parsed.append(
                {
                    **profile,
                    "status_date": status_date,
                    "raw_code": raw_code,
                    "normalized_status": normalized,
                    "raw": {
                        "raw_code": raw_code,
                        "day": day,
                        "period": period.isoformat(),
                    },
                }
            )

    if not technicians:
        raise ValueError("Tidak ada NIK valid pada rekap bulanan Tactical")
    if not parsed:
        raise ValueError("Tidak ada status tanggal yang dapat dibaca dari rekap bulanan Tactical")

    return TacticalMonthlyParseResult(
        period_start=period,
        rows=parsed,
        technician_count=len(technicians),
        status_cell_count=len(parsed),
        known_status_count=known_count,
        unknown_status_count=unknown_count,
        unknown_codes=tuple(sorted(unknown_codes)),
        available_dates=tuple(sorted(available_dates)),
    )
