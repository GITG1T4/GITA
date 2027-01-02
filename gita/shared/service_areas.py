from __future__ import annotations

import re
from typing import NamedTuple

BRANCH = "BRANCH PALANGKARAYA"
SERVICE_AREAS = {
    "SA PALANGKARAYA": ("KKN", "KRI", "KSO", "PLK", "PYM"),
    "SA MUARA TEWEH": ("AMP", "BNT", "KKP", "MTW", "PPS", "PRC", "TML"),
}
ALL_STO = frozenset(code for codes in SERVICE_AREAS.values() for code in codes)
WORD_SEPARATOR = re.compile(r"[^A-Z0-9]+")
WHOLE_BRANCH_WORDS = {"SEMUA", "ALL", "BRANCH"}
AREA_WORDS = {"SA", "STO", "DAN", "PALANGKA", "RAYA", "PALANGKARAYA", "MUARA", "TEWEH", "MUARATEWEH"}


class Scope(NamedTuple):
    label: str
    codes: frozenset[str]
    areas: tuple[str, ...]


def split_words(text: str) -> frozenset[str]:
    return frozenset(word for word in WORD_SEPARATOR.split(str(text or "").upper()) if word)


def find_areas(text: str) -> tuple[str, ...]:
    compact = re.sub(r"[^A-Z]", "", str(text or "").upper())
    return tuple(area for area in SERVICE_AREAS if area.removeprefix("SA ").replace(" ", "") in compact)


def resolve_scope(text: str) -> Scope | None:
    words = split_words(text)
    if words - ALL_STO - AREA_WORDS - WHOLE_BRANCH_WORDS:
        return None
    codes = words & ALL_STO
    if codes:
        return Scope("STO " + ", ".join(sorted(codes)), codes, ())
    areas = find_areas(text)
    if not words or words & WHOLE_BRANCH_WORDS or len(areas) == len(SERVICE_AREAS):
        return Scope(BRANCH, ALL_STO, tuple(SERVICE_AREAS))
    if not areas:
        return None
    return Scope(areas[0], frozenset(SERVICE_AREAS[areas[0]]), areas)


def describe_choices() -> str:
    areas = "; ".join(f"{area} ({', '.join(codes)})" for area, codes in SERVICE_AREAS.items())
    return f"Wilayah tidak dikenal. Pilihan: SEMUA; {areas}; atau kode STO."
