"""Streaming XLSX parser. No Sheets, database, browser or Telegram side effects."""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo
from collections import Counter
import hashlib
import json
import re
import zipfile
from openpyxl import load_workbook

TZ = ZoneInfo("Asia/Jakarta")
CLOUD_LIMIT = 20 * 1024 * 1024
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SA_BY_STO = {**dict.fromkeys(("PLK", "PYM", "KKN", "KRI", "KSO"), "Palangkaraya"),
             **dict.fromkeys(("PRC", "MTW", "TML", "BNT", "PPS", "KKP", "AMP"), "Muara Teweh")}


class InvalidWorkbook(ValueError):
    """Error codes intentionally contain no customer data."""


def number(value):
    if isinstance(value, bool) or value is None:
        raise InvalidWorkbook("INVALID_INTERNET_NUMBER")
    value = str(value).strip()
    if re.fullmatch(r"\d+\.0", value):
        value = value[:-2]
    if not re.fullmatch(r"\d{10,16}", value):
        raise InvalidWorkbook("INVALID_INTERNET_NUMBER")
    return value


def timestamp(value):
    if isinstance(value, datetime):
        result = value
    else:
        try:
            result = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            raise InvalidWorkbook("INVALID_SOURCE_TIMESTAMP") from None
    return result.replace(tzinfo=TZ) if result.tzinfo is None else result.astimezone(TZ)


def text(value):
    return str(value or "").strip()


def normalized(value):
    return re.sub(r"[^a-z0-9]", "", text(value).lower())


ALIASES = {
    "number": {"nointernet", "nomorinternet", "internetnumber", "serviceid", "ndinternet", "nd"},
    "call": {"hasilcall", "hasilcalling", "callresult", "statuscall"},
    "decision": {"keputusan", "decision", "keputusanpelanggan", "hasilcaring"},
    "updated": {"updatedat", "updated", "lastupdate", "tanggalupdate", "waktuupdate"},
    "contact": {"cp", "contactnumber", "nomorhp", "nohp", "nomortelepon", "msisdn", "msisdnrecommendation"},
    "address": {"alamat", "address", "alamatfa", "faaddress"},
    "reason": {"alasan", "reason"}, "note": {"keterangan", "catatan", "note"},
    "pic": {"pic"}, "agent_name": {"namaagent"}, "insera": {"ticketinsera", "tiketinsera", "insera", "notiketinsera"},
    "dsc": {"ticketdsc", "tiketdsc", "dsc", "notiketdsc"},
    "coordinates": {"latlong"}, "speed_mbps": {"speedupdatembps"},
    "ont_type": {"onttypeupdate"}, "recommended_address": {"alamatrecommendation"},
}


def calling(call, decision):
    call, decision = normalized(call), normalized(decision)
    if decision in {'pilihsalahsatu','null','none'}:decision=''
    if call == "notcontacted":
        return "Belum Berhasil Dihubungi", bool(decision)
    if call == "contacted":
        if decision == "setuju": return "Berminat", False
        if decision == "tidaksetuju": return "Tidak Berminat", False
        if not decision: return "Menunggu Keputusan", False
    return "Perlu Validasi", True


def validate_archive(path, max_bytes=64 * 1024 * 1024):
    path = Path(path)
    if path.suffix.lower() != ".xlsx" or not 0 < path.stat().st_size <= max_bytes:
        raise InvalidWorkbook("FILE_SIZE_OR_EXTENSION")
    with path.open("rb") as source:
        if source.read(4) != b"PK\x03\x04": raise InvalidWorkbook("NOT_XLSX")
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 3000 or sum(i.file_size for i in entries) > 512 * 1024 * 1024:
                raise InvalidWorkbook("ARCHIVE_LIMIT")
            names = {i.filename for i in entries}
            if len(names) != len(entries) or not {"[Content_Types].xml", "xl/workbook.xml"} <= names:
                raise InvalidWorkbook("ARCHIVE_STRUCTURE")
            for entry in entries:
                name = entry.filename
                if ".." in PurePosixPath(name).parts or name.startswith(("/", "\\")) or "\\" in name:
                    raise InvalidWorkbook("UNSAFE_ARCHIVE_PATH")
                if entry.flag_bits & 1 or "vbaproject" in name.lower() or "externallinks/" in name.lower():
                    raise InvalidWorkbook("UNSAFE_WORKBOOK_CONTENT")
                if entry.file_size > max(1024 * 1024, entry.compress_size * 1000):
                    raise InvalidWorkbook("ARCHIVE_RATIO")
                if name.endswith((".xml", ".rels")):
                    with archive.open(entry) as stream:
                        tail = b""
                        while chunk := stream.read(65536):
                            data = (tail + chunk).upper()
                            if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
                                raise InvalidWorkbook("UNSAFE_XML")
                            tail = data[-32:]
    except (zipfile.BadZipFile, RuntimeError, EOFError):
        raise InvalidWorkbook("CORRUPT_XLSX") from None


def records(sheet, required):
    iterator = sheet.iter_rows(values_only=True)
    columns = None
    for _ in range(30):
        row = next(iterator, ())
        found = {}
        for i, value in enumerate(row):
            for key, aliases in ALIASES.items():
                if normalized(value) in aliases:
                    if key in found: raise InvalidWorkbook("DUPLICATE_HEADER")
                    found[key] = i
        if required <= found.keys():
            columns = found
            break
    if columns is None: raise InvalidWorkbook("REQUIRED_HEADERS_MISSING")
    for index, row in enumerate(iterator, 1):
        if index > 300000: raise InvalidWorkbook("ROW_LIMIT")
        if not any(x is not None and x != "" for x in row): continue
        # The real regional workbook contains helper formulas outside import columns.
        # Never evaluate those; formulas in imported fields remain forbidden.
        if any(i<len(row) and isinstance(row[i], str) and row[i].lstrip().startswith("=") for i in columns.values()):
            raise InvalidWorkbook("FORMULA_IN_SOURCE")
        yield {key: row[i] if i < len(row) else None for key, i in columns.items()}


@dataclass
class Parsed:
    file_sha256: str
    events: list[dict]
    stats: dict


def parse(path, master, now=None):
    validate_archive(path)
    now = now or datetime.now(TZ)
    # Explicit Branch membership, never the regional sheet name "kal".
    master = {number(key): value for key, value in master.items()}
    if not master: raise InvalidWorkbook("EMPTY_BRANCH_MASTER")
    with Path(path).open('rb') as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    counts = Counter(); references = {}; events = {}; seen = set()
    workbook = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    try:
        if not {"kal", "data_caring"} <= set(workbook.sheetnames): raise InvalidWorkbook("REQUIRED_SHEETS_MISSING")
        for row in records(workbook["kal"], {"number"}):
            key = number(row["number"])
            if key not in master: counts["outside_branch_reference"] += 1; continue
            clean = {k: text(v) for k, v in row.items() if k != "number"}
            if key in references and references[key] != clean: raise InvalidWorkbook("CONFLICTING_REFERENCE")
            references[key] = clean
        for row in records(workbook["data_caring"], {"number", "call", "decision", "updated"}):
            key = number(row["number"])
            if key not in master: counts["outside_branch_call"] += 1; continue
            source_at = timestamp(row["updated"])
            if source_at > now: raise InvalidWorkbook("FUTURE_SOURCE_TIMESTAMP")
            sto = master[key]["sto"].upper()
            if sto not in SA_BY_STO: raise InvalidWorkbook("UNKNOWN_MASTER_STO")
            result, anomaly = calling(row.get("call"), row.get("decision"))
            payload = {k: text(v) for k, v in row.items() if k not in {"number", "updated"}}
            payload["reference"] = references.get(key, {})
            event = dict(no_internet=key, sto=sto, service_area=SA_BY_STO[sto],
                         source_updated_at=source_at.isoformat(), result=result, anomaly=anomaly,
                         payload=payload, source="TSEL")
            event_key = hashlib.sha256(json.dumps(event, sort_keys=True).encode()).hexdigest()
            if event_key in seen: counts["duplicate_events"] += 1; continue
            seen.add(event_key)
            version = (key, source_at.isoformat())
            if version in events: raise InvalidWorkbook("CONFLICTING_CALL_EVENT")
            event["event_key"] = event_key; events[version] = event
            counts["anomalies"] += int(anomaly)
        if not events: raise InvalidWorkbook("NO_MATCHED_CALL_EVENTS")
        counts["matched_references"] = len(references); counts["matched_events"] = len(events)
        return Parsed(digest, list(events.values()), dict(counts))
    finally:
        workbook.close()
