from __future__ import annotations

from datetime import date, datetime
from typing import Any

from gspread.utils import rowcol_to_a1


DATABASE_HEADERS = [
    "MATCH KEY",
    "NIK",
    "NAMA TEKNISI",
    "AKTIF",
    "JOB ID REAL",
    "JOB TACTICAL DB",
    "STREAM",
    "SERVICE AREA DB",
    "STO DB",
    "SUB AREA",
    "SEKTOR",
    "MITRA",
    "UNIT DB",
    "CRAFT DB",
    "VEHICLE PLATE",
    "SOURCE",
    "CATATAN KUALITAS DATA",
]

TACTICAL_HEADERS = [
    "MATCH KEY",
    "TANGGAL SNAPSHOT",
    "NIK",
    "NAMA TEKNISI",
    "REG",
    "WITEL",
    "SERVICE AREA TACTICAL",
    "SEKTOR",
    "STO TACTICAL",
    "NEW TACTICAL",
    "UNIT TACTICAL",
    "CRAFT TACTICAL",
    "GRUP CRAFT AUTO",
    "KODE ABSEN",
    "IS PRESENT",
    "PRESENCE AT",
    "LAST SYNC AT",
    "SOURCE",
]

SCHEDULE_HEADERS = [
    "TANGGAL",
    "SHIFT",
    "CRAFT KORLAP",
    "NAMA KORLAP",
    "MATCH KEY",
    "NIK",
    "NAMA TEKNISI",
    "SERVICE AREA",
    "STO",
    "JOB DATABASE",
    "CRAFT TACTICAL",
    "STATUS JADWAL",
    "JAM MULAI",
    "JAM SELESAI",
    "CATATAN",
]

RECONCILIATION_HEADERS = [
    "MATCH KEY",
    "NIK",
    "NAMA DATABASE",
    "NAMA TACTICAL",
    "NAMA JADWAL",
    "SA DATABASE",
    "SA TACTICAL",
    "STO DATABASE",
    "STO TACTICAL",
    "JOB DATABASE",
    "CRAFT TACTICAL",
    "CRAFT KORLAP",
    "STATUS JADWAL",
    "STATUS IDENTITAS",
    "STATUS JOB/CRAFT",
    "STATUS AKHIR",
    "TINDAK LANJ",
]


def normalize_name(value: Any) -> str:
    return " ".join(str(value or "").strip().upper().split())


def normalize_nik(value: Any) -> str:
    return "".join(char for char in str(value or "") if char.isdigit())


def technician_match_key(row: dict[str, Any]) -> str:
    nik = normalize_nik(row.get("nik"))
    return nik or f"NAMA|{normalize_name(row.get('full_name'))}"


def tactical_craft_group(value: Any) -> str:
    text = normalize_name(value)
    if "PROVISION" in text or "PROV_" in text or "PROV " in text:
        return "PROVISIONING"
    if "B2C" in text:
        return "B2C"
    if "TSEL" in text:
        return "B2B - TSEL"
    if "BGES" in text or "CCAN" in text:
        return "B2B - CCAN"
    if "MAINT" in text:
        return "MAINTENANCE"
    return "LAINNYA"


def _iso_or_text(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    return str(value)


def build_database_values(technicians: list[dict[str, Any]]) -> list[list[Any]]:
    rows = []
    for row in technicians:
        clean_nik = normalize_nik(row.get("nik"))
        rows.append(
            [
                technician_match_key(row),
                clean_nik,
                row.get("full_name") or "",
                "AKTIF" if row.get("active") is not False else "NONAKTIF",
                row.get("job_id_real") or "",
                row.get("job_tactical") or "",
                row.get("stream") or "",
                row.get("service_area") or "",
                row.get("sto") or "",
                row.get("sub_area") or "",
                row.get("sektor") or "",
                row.get("mitra") or "",
                row.get("unit") or "",
                row.get("craft") or "",
                row.get("vehicle_plate") or "",
                row.get("source") or "",
                "" if clean_nik else "NIK KOSONG - cocok sementara berdasarkan nama",
            ]
        )
    rows.sort(key=lambda item: normalize_name(item[2]))
    return [DATABASE_HEADERS, *rows]


def build_tactical_values(
    rows: list[dict[str, Any]],
    target_date: date,
) -> list[list[Any]]:
    output = []
    for row in rows:
        output.append(
            [
                technician_match_key(row),
                target_date.isoformat(),
                normalize_nik(row.get("nik")),
                row.get("full_name") or "",
                row.get("reg") or "",
                row.get("witel") or "",
                row.get("service_area") or "",
                row.get("sektor") or "",
                row.get("sto") or "",
                row.get("new_tactical") or "",
                row.get("unit") or "",
                row.get("craft") or "",
                tactical_craft_group(row.get("craft") or row.get("unit")),
                row.get("attendance_code") or "",
                bool(row.get("is_present")),
                _iso_or_text(row.get("presence_at")),
                _iso_or_text(row.get("last_sync_at")),
                row.get("source") or "",
            ]
        )
    output.sort(key=lambda item: normalize_name(item[3]))
    return [TACTICAL_HEADERS, *output]


def build_schedule_values(
    technicians: list[dict[str, Any]],
    tactical_rows: list[dict[str, Any]],
    existing_values: list[list[Any]] | None,
) -> list[list[Any]]:
    existing_by_key: dict[str, list[Any]] = {}
    for raw in (existing_values or [])[1:]:
        padded = list(raw) + [""] * max(0, len(SCHEDULE_HEADERS) - len(raw))
        key = str(padded[4] or "").strip()
        if key:
            existing_by_key[key] = padded[: len(SCHEDULE_HEADERS)]

    tactical_by_key = {technician_match_key(row): row for row in tactical_rows}
    output = []
    for technician in technicians:
        if technician.get("active") is False:
            continue
        key = technician_match_key(technician)
        existing = existing_by_key.get(key, [""] * len(SCHEDULE_HEADERS))
        tactical = tactical_by_key.get(key, {})
        suggested_craft = tactical_craft_group(
            tactical.get("craft") or technician.get("job_id_real") or technician.get("craft")
        )
        output.append(
            [
                existing[0],
                existing[1],
                existing[2] or suggested_craft,
                existing[3],
                key,
                normalize_nik(technician.get("nik")),
                technician.get("full_name") or tactical.get("full_name") or "",
                technician.get("service_area") or tactical.get("service_area") or "",
                technician.get("sto") or tactical.get("sto") or "",
                technician.get("job_id_real") or "",
                tactical.get("craft") or "",
                existing[11] or "BELUM DIISI",
                existing[12],
                existing[13],
                existing[14],
            ]
        )
    output.sort(key=lambda item: normalize_name(item[6]))
    return [SCHEDULE_HEADERS, *output]


def build_reconciliation_values(
    database_values: list[list[Any]],
    tactical_values: list[list[Any]],
    schedule_values: list[list[Any]],
) -> list[list[Any]]:
    keys = sorted(
        {
            str(row[key_index]).strip()
            for values, key_index in (
                (database_values[1:], 0),
                (tactical_values[1:], 0),
                (schedule_values[1:], 4),
            )
            for row in values
            if len(row) > key_index and str(row[key_index]).strip()
        }
    )
    db_end = max(len(database_values), 2)
    tactical_end = max(len(tactical_values), 2)
    schedule_end = max(len(schedule_values), 2)
    output: list[list[Any]] = [RECONCILIATION_HEADERS]
    for sheet_row, key in enumerate(keys, start=2):
        output.append(
            [
                key,
                f'=IFERROR(VLOOKUP(TO_TEXT($A{sheet_row}),\'DATABASE TEKNISI\'!$A$2:$Q${db_end},2,FALSE),IFERROR(VLOOKUP(TO_TEXT($A{sheet_row}),\'DATA TACTICAL\'!$A$2:$R${tactical_end},3,FALSE),""))',
                f'=IFERROR(VLOOKUP(TO_TEXT($A{sheet_row}),\'DATABASE TEKNISI\'!$A$2:$Q${db_end},3,FALSE),"")',
                f'=IFERROR(VLOOKUP(TO_TEXT($A{sheet_row}),\'DATA TACTICAL\'!$A$2:$R${tactical_end},4,FALSE),"")',
                f'=IFERROR(VLOOKUP(TO_TEXT($A{sheet_row}),\'JADWAL KORLAP\'!$E$2:$O${schedule_end},3,FALSE),"")',
                f'=IFERROR(VLOOKUP(TO_TEXT($A{sheet_row}),\'DATABASE TEKNISI\'!$A$2:$Q${db_end},8,FALSE),"")',
                f'=IFERROR(VLOOKUP(TO_TEXT($A{sheet_row}),\'DATA TACTICAL\'!$A$2:$R${tactical_end},7,FALSE),"")',
                f'=IFERROR(VLOOKUP(TO_TEXT($A{sheet_row}),\'DATABASE TEKNISI\'!$A$2:$Q${db_end},9,FALSE),"")',
                f'=IFERROR(VLOOKUP(TO_TEXT($A{sheet_row}),\'DATA TACTICAL\'!$A$2:$R${tactical_end},9,FALSE),"")',
                f'=IFERROR(VLOOKUP(TO_TEXT($A{sheet_row}),\'DATABASE TEKNISI\'!$A$2:$Q${db_end},5,FALSE),"")',
                f'=IFERROR(VLOOKUP(TO_TEXT($A{sheet_row}),\'DATA TACTICAL\'!$A$2:$R${tactical_end},13,FALSE),"")',
                f'=IFERROR(INDEX(\'JADWAL KORLAP\'!$C$2:$C${schedule_end},MATCH(TO_TEXT($A{sheet_row}),\'JADWAL KORLAP\'!$E$2:$E${schedule_end},0)),"")',
                f'=IFERROR(VLOOKUP(TO_TEXT($A{sheet_row}),\'JADWAL KORLAP\'!$E$2:$O${schedule_end},8,FALSE),"")',
                f'=IF(LEFT($A{sheet_row},5)="NAMA|","NIK KOSONG",IF(AND($C{sheet_row}<>"",$D{sheet_row}<>""),"NIK COCOK",IF($C{sheet_row}<>"","DATABASE ONLY","TACTICAL ONLY")))',
                f'=IF(OR($C{sheet_row}="",$D{sheet_row}=""),"BELUM DAPAT DIBANDINGKAN",IF($L{sheet_row}="","CRAFT KORLAP BELUM DIISI",IF($K{sheet_row}=$L{sheet_row},"LURUS","CRAFT BERBEDA")))',
                f'=IF($N{sheet_row}="NIK KOSONG","PERLU LENGKAPI NIK",IF($N{sheet_row}="TACTICAL ONLY","TEKNISI BARU/DI LUAR MASTER",IF($N{sheet_row}="DATABASE ONLY","TIDAK ADA DI SNAPSHOT TACTICAL",IF(OR($M{sheet_row}="",$M{sheet_row}="BELUM DIISI"),"BELUM DIJADWALKAN",IF($O{sheet_row}="CRAFT BERBEDA","PERLU VALIDASI CRAFT","LURUS")))))',
                f'=IF($P{sheet_row}="LURUS","-",IF($P{sheet_row}="BELUM DIJADWALKAN","KORLAP isi tanggal, shift, dan status",IF($P{sheet_row}="PERLU VALIDASI CRAFT","Korlap/Admin validasi craft","Admin periksa identitas/master")))',
            ]
        )
    return output


def _replace_values(
    worksheet: Any,
    values: list[list[Any]],
    *,
    value_input_option: str,
    chunk_size: int = 500,
) -> None:
    row_count = max(len(values), 2)
    col_count = max(len(values[0]) if values else 1, 1)
    if worksheet.row_count < row_count or worksheet.col_count < col_count:
        worksheet.resize(
            rows=max(row_count + 10, worksheet.row_count),
            cols=max(col_count, worksheet.col_count),
        )
    worksheet.batch_clear([f"A1:{rowcol_to_a1(worksheet.row_count, col_count)}"])
    for start in range(0, len(values), chunk_size):
        chunk = values[start : start + chunk_size]
        start_row = start + 1
        end_row = start_row + len(chunk) - 1
        worksheet.update(
            values=chunk,
            range_name=f"A{start_row}:{rowcol_to_a1(end_row, col_count)}",
            value_input_option=value_input_option,
        )


def _table_range_requests(spreadsheet: Any, row_counts: dict[str, int]) -> list[dict[str, Any]]:
    metadata = spreadsheet.fetch_sheet_metadata()
    requests = []
    for sheet in metadata.get("sheets", []):
        title = sheet.get("properties", {}).get("title")
        wanted_rows = row_counts.get(str(title))
        if wanted_rows is None:
            continue
        for table in sheet.get("tables", []):
            table_range = dict(table.get("range") or {})
            table_range["endRowIndex"] = max(wanted_rows, 2)
            requests.append(
                {
                    "updateTable": {
                        "table": {"tableId": table.get("tableId"), "range": table_range},
                        "fields": "range",
                    }
                }
            )
    return requests


def _datetime_serial(value: datetime) -> float:
    local_value = value.replace(tzinfo=None)
    return (local_value - datetime(1899, 12, 30)).total_seconds() / 86400


def _date_serial(value: date) -> int:
    return (value - date(1899, 12, 30)).days


def sync_tactical_attendance_workbook(
    *,
    google_client: Any,
    spreadsheet_id: str,
    technicians: list[dict[str, Any]],
    tactical_rows: list[dict[str, Any]],
    target_date: date,
    synced_at: datetime,
    database_sheet_name: str = "DATABASE TEKNISI",
    tactical_sheet_name: str = "DATA TACTICAL",
    schedule_sheet_name: str = "JADWAL KORLAP",
    reconciliation_sheet_name: str = "REKONSILIASI",
    dashboard_sheet_name: str = "DASHBOARD",
) -> dict[str, Any]:
    spreadsheet = google_client.open_by_key(spreadsheet_id)
    database_sheet = spreadsheet.worksheet(database_sheet_name)
    tactical_sheet = spreadsheet.worksheet(tactical_sheet_name)
    schedule_sheet = spreadsheet.worksheet(schedule_sheet_name)
    reconciliation_sheet = spreadsheet.worksheet(reconciliation_sheet_name)
    dashboard_sheet = spreadsheet.worksheet(dashboard_sheet_name)

    existing_schedule = schedule_sheet.get_all_values()
    database_values = build_database_values(technicians)
    tactical_values = build_tactical_values(tactical_rows, target_date)
    schedule_values = build_schedule_values(technicians, tactical_rows, existing_schedule)
    reconciliation_values = build_reconciliation_values(
        database_values,
        tactical_values,
        schedule_values,
    )

    _replace_values(database_sheet, database_values, value_input_option="RAW")
    _replace_values(tactical_sheet, tactical_values, value_input_option="RAW")
    _replace_values(schedule_sheet, schedule_values, value_input_option="RAW")
    _replace_values(reconciliation_sheet, reconciliation_values, value_input_option="USER_ENTERED")

    db_end = max(len(database_values), 2)
    tactical_end = max(len(tactical_values), 2)
    schedule_end = max(len(schedule_values), 2)
    reconciliation_end = max(len(reconciliation_values), 2)
    source_names = sorted({str(row.get("source") or "") for row in tactical_rows if row.get("source")})
    metadata_values = [
        [_date_serial(target_date)],
        [_datetime_serial(synced_at)],
        [max(len(tactical_values) - 1, 0)],
        [", ".join(source_names) or "TACTICAL"],
    ]
    dashboard_sheet.update(values=metadata_values, range_name="O1:O4", value_input_option="RAW")
    dashboard_sheet.update(
        values=[
            [
                (
                    '="DASHBOARD VALIDASI ABSEN TEKNISI"&CHAR(10)&'
                    '"Database + Tactical + Jadwal Korlap | Tanggal data "&TEXT($O$1,"dd/mm/yyyy")&'
                    '" | update "&TEXT($O$2,"dd/mm/yyyy HH:mm:ss")&" WIB"'
                )
            ]
        ],
        range_name="A1",
        value_input_option="USER_ENTERED",
    )
    dashboard_sheet.update(
        values=[
            [
                (
                    '="STATUS DATA TACTICAL: "&IF(NOW()-$O$2<=1,"SEGAR","KADALUWARSA")&'
                    '" | Terakhir update: "&TEXT($O$2,"dd/mm/yyyy HH:mm:ss")&" WIB"&'
                    '" | Umur data: "&INT(NOW()-$O$2)&" hari "&TEXT(NOW()-$O$2,"hh:mm")'
                )
            ]
        ],
        range_name="A5",
        value_input_option="USER_ENTERED",
    )
    dashboard_updates = {
        "A7": f'="MASTER AKTIF"&CHAR(10)&TEXT(COUNTIF(\'DATABASE TEKNISI\'!$D$2:$D${db_end},"AKTIF"),"#,##0")',
        "D7": f'="SNAPSHOT TACTICAL"&CHAR(10)&TEXT(COUNTA(\'DATA TACTICAL\'!$C$2:$C${tactical_end}),"#,##0")',
        "G7": f'="NIK COCOK"&CHAR(10)&TEXT(COUNTIF(REKONSILIASI!$N$2:$N${reconciliation_end},"NIK COCOK"),"#,##0")',
        "J7": f'="NIK KOSONG"&CHAR(10)&TEXT(COUNTIF(REKONSILIASI!$N$2:$N${reconciliation_end},"NIK KOSONG"),"#,##0")',
        "A11": f'="DATABASE ONLY"&CHAR(10)&TEXT(COUNTIF(REKONSILIASI!$N$2:$N${reconciliation_end},"DATABASE ONLY"),"#,##0")',
        "D11": f'="TACTICAL ONLY"&CHAR(10)&TEXT(COUNTIF(REKONSILIASI!$N$2:$N${reconciliation_end},"TACTICAL ONLY"),"#,##0")',
        "G11": f'="JADWAL TERISI"&CHAR(10)&TEXT(COUNTIFS(\'JADWAL KORLAP\'!$L$2:$L${schedule_end},"<>BELUM DIISI",\'JADWAL KORLAP\'!$L$2:$L${schedule_end},"<>"),"#,##0")',
        "J11": f'="PERLU VALIDASI"&CHAR(10)&TEXT(COUNTIF(REKONSILIASI!$P$2:$P${reconciliation_end},"PERLU*"),"#,##0")',
        "B18": f'=COUNTIF(REKONSILIASI!$P$2:$P${reconciliation_end},"LURUS")',
        "B19": f'=COUNTIF(REKONSILIASI!$P$2:$P${reconciliation_end},"BELUM DIJADWALKAN")',
        "B20": f'=COUNTIF(REKONSILIASI!$P$2:$P${reconciliation_end},"PERLU VALIDASI CRAFT")',
        "B21": f'=COUNTIF(REKONSILIASI!$N$2:$N${reconciliation_end},"DATABASE ONLY")',
        "B22": f'=COUNTIF(REKONSILIASI!$N$2:$N${reconciliation_end},"TACTICAL ONLY")',
    }
    for cell, formula in dashboard_updates.items():
        dashboard_sheet.update(values=[[formula]], range_name=cell, value_input_option="USER_ENTERED")

    table_requests = _table_range_requests(
        spreadsheet,
        {
            database_sheet_name: len(database_values),
            tactical_sheet_name: len(tactical_values),
            schedule_sheet_name: len(schedule_values),
            reconciliation_sheet_name: len(reconciliation_values),
        },
    )
    table_requests.append(
        {
            "updateDimensionProperties": {
                "range": {
                    "sheetId": dashboard_sheet.id,
                    "dimension": "COLUMNS",
                    "startIndex": 14,
                    "endIndex": 15,
                },
                "properties": {"hiddenByUser": True},
                "fields": "hiddenByUser",
            }
        }
    )
    if table_requests:
        spreadsheet.batch_update({"requests": table_requests})

    return {
        "spreadsheet_id": spreadsheet_id,
        "target_date": target_date.isoformat(),
        "synced_at": synced_at.isoformat(),
        "database_rows": max(len(database_values) - 1, 0),
        "tactical_rows": max(len(tactical_values) - 1, 0),
        "schedule_rows": max(len(schedule_values) - 1, 0),
        "reconciliation_rows": max(len(reconciliation_values) - 1, 0),
    }
