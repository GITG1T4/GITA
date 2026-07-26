from datetime import date

from tactical_attendance_gsheet import (
    build_reconciliation_values,
    build_schedule_values,
    build_tactical_values,
)


def test_tactical_snapshot_uses_requested_date() -> None:
    values = build_tactical_values(
        [
            {
                "nik": "123",
                "full_name": "Teknisi Satu",
                "attendance_code": "H",
                "is_present": True,
            }
        ],
        date(2026, 7, 26),
    )

    assert values[1][0] == "123"
    assert values[1][1] == "2026-07-26"
    assert values[1][13] == "H"


def test_schedule_preserves_korlap_inputs() -> None:
    existing = [
        ["TANGGAL", "SHIFT", "CRAFT KORLAP", "NAMA KORLAP", "MATCH KEY"],
        ["2026-07-26", "PAGI", "B2C", "Korlap", "123"],
    ]
    values = build_schedule_values(
        [{"nik": "123", "full_name": "Teknisi Satu", "active": True}],
        [{"nik": "123", "full_name": "Teknisi Satu", "craft": "B2C"}],
        existing,
    )

    assert values[1][0:5] == ["2026-07-26", "PAGI", "B2C", "Korlap", "123"]


def test_reconciliation_includes_schedule_match_key_not_schedule_date() -> None:
    database = [["MATCH KEY"], ["123"]]
    tactical = [["MATCH KEY"], ["456"]]
    schedule = [
        ["TANGGAL", "SHIFT", "CRAFT KORLAP", "NAMA KORLAP", "MATCH KEY"],
        ["2026-07-26", "", "", "", "789"],
    ]

    values = build_reconciliation_values(database, tactical, schedule)

    assert [row[0] for row in values[1:]] == ["123", "456", "789"]
