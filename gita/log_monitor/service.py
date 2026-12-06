from __future__ import annotations

import json
from typing import Any

LOG_STATUS_OPTIONS = frozenset({"SUCCESS", "ERROR", "TIMEOUT", "HIT"})
MAX_REMEMBERED_RUNS = 64

remembered_columns: dict[int, list[str]] = {}


def integration_columns_from_rows(rows: list[dict[str, Any]]) -> list[str]:
    columns: dict[str, None] = {}
    for row in rows:
        raw_object = row.get("raw_object")
        if isinstance(raw_object, dict) and raw_object:
            columns.update(dict.fromkeys(str(key) for key in raw_object))
        elif isinstance(row.get("raw_values"), list):
            columns.update(dict.fromkeys(f"Kolom {index + 1}" for index in range(len(row["raw_values"]))))
    return list(columns)


def integration_row_cells(row: dict[str, Any], columns: list[str]) -> list[str]:
    raw_object = row.get("raw_object") if isinstance(row.get("raw_object"), dict) else {}
    raw_values = row.get("raw_values") if isinstance(row.get("raw_values"), list) else []
    cells: list[str] = [str(row.get("row_number") or "")]
    for index, column in enumerate(columns):
        value = raw_object.get(column, "") if raw_object else (raw_values[index] if index < len(raw_values) else "")
        cells.append(json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value or ""))
    return cells


def remember_integration_columns(run_id: int, first_rows: list[dict[str, Any]]) -> list[str]:
    if run_id not in remembered_columns:
        if len(remembered_columns) >= MAX_REMEMBERED_RUNS:
            remembered_columns.clear()
        remembered_columns[run_id] = integration_columns_from_rows(first_rows)
    return remembered_columns[run_id]
