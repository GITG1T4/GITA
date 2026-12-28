import argparse
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any

SUMMARY_PATH = Path(__file__).resolve().parent / "run" / "tactical_absen_ringkasan.json"
MAX_FILE_BYTES = 10_000_000
STATUS_ORDER = ("MASUK", "HADIR", "LIBUR", "CUTI", "IZIN", "SAKIT", "STATUS LAINNYA", "BELUM ADA STATUS")
STATUS_LABELS = {"BELUM ADA STATUS": "Belum absen", "STATUS LAINNYA": "Lainnya"}


class ImportRejected(ValueError):
    pass


def save_upload(raw: bytes, expected_sha256: str, folder: Path) -> Path:
    if not raw or len(raw) > MAX_FILE_BYTES:
        raise ImportRejected("UKURAN_FILE_DITOLAK")
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ImportRejected("FILE_BERUBAH_DI_JALAN")
    prefix = raw[:4096].lower()
    if raw.startswith(b"PK\x03\x04"):
        suffix = ".xlsx"
    elif b"<table" in prefix or b"<html" in prefix:
        suffix = ".xls"
    else:
        raise ImportRejected("FORMAT_FILE_DITOLAK")
    path = folder / f"tactical{suffix}"
    path.write_bytes(raw)
    return path


def build_summary(rows: list[dict[str, Any]], target_date: date, updated_at: datetime, categorize) -> dict[str, Any]:
    counts: dict[tuple[str, str, str], Counter] = {}
    for row in rows:
        key = tuple(str(row.get(name) or "").strip().upper() for name in ("unit", "craft", "service_area"))
        counts.setdefault(key, Counter())[categorize(row, target_date)] += 1
    return {
        "tanggal": target_date.isoformat(),
        "diperbarui": updated_at.isoformat(timespec="seconds"),
        "kelompok": [
            {"unit": unit, "craft": craft, "service_area": area, "status": dict(sorted(value.items()))}
            for (unit, craft, area), value in sorted(counts.items())
        ],
    }


def write_summary(summary: dict[str, Any], path: Path = SUMMARY_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(summary), encoding="utf-8")
    os.replace(temporary, path)


def read_summary(path: Path = SUMMARY_PATH) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def describe_status(counts: Counter) -> str:
    return " · ".join(f"{STATUS_LABELS.get(name, name.capitalize())} {counts[name]}" for name in STATUS_ORDER if counts[name])


def summary_text(summary: dict[str, Any] | None, title: str, unit: str, craft: str, today: date) -> str | None:
    if not summary or summary.get("tanggal") != today.isoformat():
        return None
    crafts = {value.strip().upper() for value in craft.split(",") if value.strip()}
    total, areas = Counter(), {}
    for group in summary["kelompok"]:
        if group["unit"] != unit.strip().upper() or (crafts and group["craft"] not in crafts):
            continue
        total.update(group["status"])
        areas.setdefault(group["service_area"] or "SA BELUM DIISI", Counter()).update(group["status"])
    updated = datetime.fromisoformat(summary["diperbarui"])
    lines = [
        f"📊 ABSEN TACTICAL {title.upper()}",
        f"Data {today:%d/%m/%Y} pukul {updated:%H:%M} WIB",
        "",
        f"Total {sum(total.values())} teknisi",
        describe_status(total) or "Tidak ada teknisi pada kelompok ini",
    ]
    for area, counts in sorted(areas.items()):
        lines += ["", f"{area} ({sum(counts.values())})", describe_status(counts)]
    return "\n".join(lines)


def import_attendance(bot, path: Path, target_date: date, write: bool) -> dict[str, Any]:
    now = datetime.now(bot.LOCAL_TIMEZONE)
    if target_date != now.date():
        raise ImportRejected("TANGGAL_BUKAN_HARI_INI")
    values = bot.load_wfm_xlsx_values(path)
    rows = bot.parse_tactical_technician_table(values)
    if not rows:
        raise ImportRejected("TABEL_ABSEN_TIDAK_DIKENALI")
    valid = sum(bot.postgres_store.tactical_row_is_submitted(row, target_date) for row in rows)
    result = {"jenis": "absen", "baris": len(rows), "sah": valid, "tersimpan": 0}
    if write:
        if valid:
            result["tersimpan"], message = bot.store_tactical_attendance_values(values, target_date, "TACTICAL_EXCEL")
            result["gsheet_gagal"] = "WARNING Google Sheets" in message
            if result["tersimpan"] != valid:
                raise ImportRejected("ABSEN_TIDAK_TERSIMPAN_LENGKAP")
        write_summary(build_summary(rows, target_date, now, bot.postgres_store.tactical_row_status_category))
    return result


def import_monthly(bot, path: Path, target_date: date, write: bool) -> dict[str, Any]:
    period = target_date.replace(day=1)
    parsed = bot.parse_tactical_monthly_presence(bot.load_wfm_xlsx_values(path), period)
    if not parsed.rows:
        raise ImportRejected("TABEL_BULANAN_TIDAK_DIKENALI")
    result = {"jenis": "bulanan", "teknisi": parsed.technician_count, "sel": parsed.status_cell_count,
              "kode_belum_dikenal": len(parsed.unknown_codes), "tersimpan": 0}
    if write:
        result["tersimpan"], _ = bot.store_tactical_monthly_file(path, period, imported_by="LAPTOP", detail="File dari laptop")
    return result


def import_master(bot, path: Path, target_date: date, write: bool) -> dict[str, Any]:
    rows = bot.parse_tactical_master_table(bot.load_wfm_xlsx_values(path))
    if not rows:
        raise ImportRejected("TABEL_MASTER_TIDAK_DIKENALI")
    result = {"jenis": "master", "baris": len(rows), "tersimpan": 0}
    if write:
        result["tersimpan"] = bot.postgres_store.upsert_tactical_master_rows(rows)
    return result


IMPORTERS = {"absen": import_attendance, "bulanan": import_monthly, "master": import_master}


def main() -> int:
    parser = argparse.ArgumentParser(description="Menyimpan file Tactical yang dikirim dari laptop.")
    parser.add_argument("jenis", choices=sorted(IMPORTERS))
    parser.add_argument("--tanggal", type=date.fromisoformat, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--tulis", action="store_true")
    args = parser.parse_args()
    raw = sys.stdin.buffer.read(MAX_FILE_BYTES + 1)
    try:
        import bot

        with tempfile.TemporaryDirectory(prefix="tactical-laptop-") as folder:
            path = save_upload(raw, args.sha256, Path(folder))
            result = IMPORTERS[args.jenis](bot, path, args.tanggal, args.tulis)
    except ImportRejected as error:
        print(json.dumps({"ok": False, "alasan": str(error)}))
        return 2
    except Exception as error:
        print(json.dumps({"ok": False, "alasan": type(error).__name__}))
        return 1
    print(json.dumps({"ok": True, "ditulis": args.tulis, **result}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
