from __future__ import annotations

from datetime import date, datetime
from typing import Any

from gita.technician_progress import model
from gita.technician_progress.request_sheet import column_letter

WORKBOOK = "1Pl_vPfurdev38I6gOey251DQrbkuGHoJSrNSIKIjBw8"
BOARD = "PROGRES TEKNISI"
CARRIED = "ORDER DIBAWA"
DATA = "DATA PROGRES"
ALL_AREAS = "Semua SA"
DAYS = 14
BOARD_ROWS, BOARD_COLUMNS = 1000, 42
CARRIED_ROWS = 2000
DATA_ROWS, DATA_COLUMNS = 4000, 22
AREA_CELL = "$M$1"
SHARED_FILL = "#fbf6f2"
TREND_ROW, HEAT_ROW, SIDE_ROW = 10, 31, 9
NAME, FIRST_DAY, TOTAL, LOAD, LISTED, SIDE, PICK = 1, 2, 16, 17, 18, 20, 33
FLAG, CHOICE_ROW = SIDE + 9, 7
INK, MUTED, BLUE, GREY, LINE = "#10233a", "#55677a", "#1f6fd1", "#aab7c5", "#dde4ec"
SIDE_HEADERS = ["ODC", "ODP", "Nomor internet", "External Ticket ID", "Incident", "Kategori", "HVC", f"Teknisi di {model.LIST_NAME}", "Di Tactical", "Flag lokasi", "Saran teknisi"]
CARRIED_HEADERS = ["Teknisi", "Nomor internet", "STO", "External Ticket ID", "Incident", "ODP", "Aktivitas terakhir", "Sumber", "Di Tactical", "Tanda", "Service Area"]
CARRIED_WIDTH, NAMES_COLUMN = len(CARRIED_HEADERS), len(CARRIED_HEADERS) + 1
MONTHS = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")


def color(value: str) -> dict[str, float]:
    return dict(zip(("red", "green", "blue"), (int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))))


def area(sheet_id: int, top: int, left: int, bottom: int, right: int) -> dict[str, int]:
    return {"sheetId": sheet_id, "startRowIndex": top - 1, "endRowIndex": bottom, "startColumnIndex": left, "endColumnIndex": right}


def paint(where: dict[str, int], fill: str = "", ink: str = "", size: int = 0, bold: bool | None = None, align: str = "", wrap: bool = False) -> dict[str, Any]:
    text = {key: value for key, value in (("foregroundColor", color(ink) if ink else None), ("fontSize", size or None), ("bold", bold)) if value is not None}
    style: dict[str, Any] = {}
    if fill:
        style["backgroundColor"] = color(fill)
    if text:
        style["textFormat"] = text
    if align:
        style["horizontalAlignment"] = align
    if wrap:
        style["wrapStrategy"] = "WRAP"
    fields = [f"userEnteredFormat.{key}" for key in style if key != "textFormat"] + [f"userEnteredFormat.textFormat.{key}" for key in text]
    return {"repeatCell": {"range": where, "cell": {"userEnteredFormat": style}, "fields": ",".join(fields)}}


def cell(value: Any) -> dict[str, Any]:
    if value is None or value == "":
        return {}
    if isinstance(value, (int, float)):
        return {"userEnteredValue": {"numberValue": value}}
    return {"userEnteredValue": {"stringValue": str(value)}}


def fill_block(sheet_id: int, top: int, left: int, rows: list[list[Any]], height: int, width: int) -> dict[str, Any]:
    padded = [list(row) + [None] * (width - len(row)) for row in rows[:height]] + [[None] * width] * max(0, height - len(rows))
    return {"updateCells": {"range": area(sheet_id, top, left, top + height - 1, left + width),
                            "rows": [{"values": [cell(value) for value in row]} for row in padded], "fields": "userEnteredValue"}}


def technician_label(name: str, nik: str) -> str:
    return f"{name} ({nik})" if nik else name


def short_day(value: str) -> str:
    day = date.fromisoformat(value)
    return f"{day.day} {MONTHS[day.month - 1]}"


def short_time(value: str) -> str:
    moment = datetime.fromisoformat(value)
    return f"{moment.day} {MONTHS[moment.month - 1]} {moment:%Y, %H:%M} WIB"


def side_rows(cabinets: list[dict[str, Any]]) -> list[list[Any]]:
    rows = []
    for cabinet in cabinets:
        for group in cabinet["odp"]:
            advice = group["saran"]
            note = f"{advice['nama']}: {advice['jumlah']} order di {advice['lokasi']} ini, membawa {advice['dibawa']}" if advice else "Belum ada teknisi di lokasi ini"
            note = "" if all(order["teknisi"] or order["dibawa"] for order in group["order"]) else note
            for order in group["order"]:
                flags = [f"{name} SAMA {count}" for name, count in (("ODP", group["jumlah"]), ("ODC", cabinet["jumlah"])) if count > 1]
                rows.append([cabinet["odc"], group["odp"], order["internet"], order["external"], order["incident"], model.CATEGORIES["req_mati" if order["req_mati"] else "belum"], order["hvc"],
                             order["teknisi"] or "Belum ditentukan", order["tactical"], " | ".join(flags) or "Sendiri", "" if order["teknisi"] or order["dibawa"] else note])
    return rows


def carried_rows(rows: list[dict[str, Any]]) -> list[list[Any]]:
    result = []
    for row in rows:
        marks = ["Request Mati"] * row["request_mati"] + [f"ODP sama {row['odp_sama']}"] * (row["odp_sama"] > 1)
        result.append([technician_label(row["nama"], row["nik"]), row["internet"], row["sto"], row["external"], row["incident"], row["odp"], row["aktivitas"][:16], row["sumber"], row["tactical"], " | ".join(marks), row["sa"]])
    return result


def chosen(kind: str, width: int) -> str:
    column = lambda first, last: f"'{DATA}'!${first}$2:${last}${DATA_ROWS}"
    return f"FILTER({column('C', chr(66 + width))};{column('A', 'A')}={AREA_CELL};{column('B', 'B')}=\"{kind}\")"


def ticket_choice() -> str:
    category = f"'{DATA}'!${column_letter(2 + SIDE_HEADERS.index('Kategori'))}$2:${column_letter(2 + SIDE_HEADERS.index('Kategori'))}${DATA_ROWS}"
    cell_name = f"${column_letter(SIDE + 2)}${CHOICE_ROW}"
    return chosen("REKOMENDASI", len(SIDE_HEADERS))[:-1] + f";({cell_name}=\"{model.CATEGORIES['total']}\")+({category}={cell_name}))"


def formula(sheet_id: int, row: int, column: int, text: str) -> dict[str, Any]:
    return {"updateCells": {"range": area(sheet_id, row, column, row, column + 1), "fields": "userEnteredValue",
                            "rows": [{"values": [{"userEnteredValue": {"formulaValue": text}}]}]}}


def board_formulas(board: int) -> list[dict[str, Any]]:
    cells = [(2, 1, f"=INDEX({chosen('KPI', KPI_WIDTH)};1;{KPI_WIDTH - 1})"), (8, SIDE, f"=INDEX({chosen('KPI', KPI_WIDTH)};1;{KPI_WIDTH})")]
    for index, (left, _, _) in enumerate(KPI_AREAS):
        cells += [(5, left, f"=INDEX({chosen('KPI', KPI_WIDTH)};1;{index + 1})"), (6, left, f"=INDEX({chosen('KPI', KPI_WIDTH)};1;{index + 1 + len(KPI_AREAS)})")]
    cells += [(TREND_ROW, FIRST_DAY, f"={chosen('HARI', DAYS)}"), (TREND_ROW + 1, FIRST_DAY, f"={chosen('TREN', DAYS)}"),
              (HEAT_ROW, FIRST_DAY, f"={chosen('HARI', DAYS)}"), (HEAT_ROW + 1, NAME, f"=IFERROR({chosen('TEKNISI', DAYS + 4)};\"Tidak ada teknisi\")"),
              (SIDE_ROW + 1, SIDE, f"=IFERROR({ticket_choice()};\"Tidak ada order\")")]
    labels = [(1, 1, [["Progres Teknisi Replacement ONT"]]), (1, 8, [["Pilih SA:"]]), (1, 12, [[ALL_AREAS]]), (TREND_ROW - 2, NAME, [["Tren closed harian"]]),
              (TREND_ROW, NAME, [["Tanggal"], ["Ditutup teknisi"], ["ACS atau tanpa keterangan"], ["Total"]]),
              (HEAT_ROW - 1, NAME, [[f"Closed per teknisi dan order yang dibawa: Tactical dan {model.LIST_NAME}"], ["Teknisi"]]), (HEAT_ROW, TOTAL, [["Total", "Tactical", model.LIST_NAME]]),
              (SIDE_ROW, SIDE, [SIDE_HEADERS]), (CHOICE_ROW, SIDE, [["Pilih kategori:"]]), (CHOICE_ROW, SIDE + 2, [[model.CATEGORIES["req_mati"]]]), (8, PICK, [["Order per teknisi"]]), (SIDE_ROW + 1, PICK, [CARRIED_HEADERS[1:CARRIED_WIDTH - 1]])]
    labels += [(4, left, [[label]]) for (left, _, _), label in zip(KPI_AREAS, KPI_LABELS)]
    return [formula(board, *item) for item in cells] + [fill_block(board, row, left, rows, len(rows), len(rows[0])) for row, left, rows in labels]


def create_requests(board: int, carried: int) -> list[dict[str, Any]]:
    widths = [(0, 1, 16), (NAME, 2, 210), (FIRST_DAY, 16, 46), (TOTAL, LISTED, 64), (LISTED, SIDE - 1, 130), (SIDE - 1, SIDE, 24), *((SIDE + index, SIDE + index + 1, size) for index, size in enumerate((120, 140, 130, 130, 130, 220, 80, 230, 200, 180, 330, 24))),
              (PICK, PICK + 1, 130), (PICK + 1, PICK + 6, 130), (PICK + 6, PICK + 8, 190), (PICK + 8, BOARD_COLUMNS, 180)]
    everything, heat = area(board, 1, 0, BOARD_ROWS, BOARD_COLUMNS), area(board, HEAT_ROW + 1, FIRST_DAY, BOARD_ROWS, TOTAL)
    requests = [
        {"repeatCell": {"range": everything, "cell": {"userEnteredFormat": {"backgroundColor": color("#ffffff"), "verticalAlignment": "MIDDLE", "textFormat": {
            "fontFamily": "Roboto", "fontSize": 10, "foregroundColor": color("#1b2b3d")}}}, "fields": "userEnteredFormat(backgroundColor,verticalAlignment,textFormat)"}},
        *({"updateDimensionProperties": {"range": {"sheetId": board, "dimension": "COLUMNS", "startIndex": left, "endIndex": right},
                                         "properties": {"pixelSize": size}, "fields": "pixelSize"}} for left, right, size in widths),
        {"updateDimensionProperties": {"range": {"sheetId": board, "dimension": "ROWS", "startIndex": 0, "endIndex": 1}, "properties": {"pixelSize": 44}, "fields": "pixelSize"}},
        {"updateDimensionProperties": {"range": {"sheetId": board, "dimension": "ROWS", "startIndex": 4, "endIndex": 5}, "properties": {"pixelSize": 48}, "fields": "pixelSize"}},
        paint(area(board, 1, 0, 2, BOARD_COLUMNS), INK, "#ffffff"), paint(area(board, 1, 1, 1, 2), size=18, bold=True),
    ]
    for left, right, fill in KPI_AREAS:
        for row, size, bold in ((4, 10, True), (5, 26, True), (6, 9, False)):
            where = area(board, row, left, row, right)
            if right - left > 1:
                requests.append({"mergeCells": {"range": where, "mergeType": "MERGE_ALL"}})
            requests.append(paint(where, BLUE if fill else "#f3f6f9", "#ffffff" if fill else INK if row < 6 else MUTED, size, bold, "LEFT"))
    for row, left in ((8, NAME), (8, SIDE), (8, PICK), (HEAT_ROW - 1, NAME)):
        requests.append(paint(area(board, row, left, row, left + 1), ink=INK, size=14, bold=True))
    for where in (area(board, TREND_ROW, NAME, TREND_ROW, TOTAL), area(board, HEAT_ROW, NAME, HEAT_ROW, LISTED + 1),
                  area(board, SIDE_ROW, SIDE, SIDE_ROW, SIDE + len(SIDE_HEADERS)), area(board, SIDE_ROW + 1, PICK, SIDE_ROW + 1, PICK + CARRIED_WIDTH - 2)):
        requests.append(paint(where, "#e9eef3", "#43566a", 9, True))
    requests += [
        paint(area(board, TREND_ROW, FIRST_DAY, TREND_ROW + 3, TOTAL), align="CENTER"),
        paint(area(board, HEAT_ROW, FIRST_DAY, BOARD_ROWS, LISTED + 1), align="CENTER"),
        paint(area(board, HEAT_ROW + 1, TOTAL, BOARD_ROWS, LISTED + 1), bold=True),
        paint(area(board, SIDE_ROW, PICK, SIDE_ROW, PICK + 3), "#fff4cc", INK, 11, True),
        {"mergeCells": {"range": area(board, SIDE_ROW, PICK, SIDE_ROW, PICK + 3), "mergeType": "MERGE_ALL"}},
        {"setDataValidation": {"range": area(board, SIDE_ROW, PICK, SIDE_ROW, PICK + 1), "rule": {"condition": {
            "type": "ONE_OF_RANGE", "values": [{"userEnteredValue": f"='{CARRIED}'!${column_letter(NAMES_COLUMN)}$5:${column_letter(NAMES_COLUMN)}$500"}]}, "showCustomUi": True, "strict": True}}},
        formula(board, SIDE_ROW + 2, PICK, f"=IFERROR(FILTER('{CARRIED}'!$B$5:${column_letter(CARRIED_WIDTH - 2)}${CARRIED_ROWS};'{CARRIED}'!$A$5:$A${CARRIED_ROWS}=${column_letter(PICK)}${SIDE_ROW});\"Pilih nama teknisi di sel kuning\")"),
        formula(carried, 5, NAMES_COLUMN, f"=IFERROR(SORT(UNIQUE(FILTER($A$5:$A${CARRIED_ROWS};$A$5:$A${CARRIED_ROWS}<>\"\";('{BOARD}'!{AREA_CELL}=\"{ALL_AREAS}\")+(${column_letter(CARRIED_WIDTH - 1)}$5:${column_letter(CARRIED_WIDTH - 1)}${CARRIED_ROWS}='{BOARD}'!{AREA_CELL})))))"),
        {"mergeCells": {"range": area(board, 1, 8, 1, 12), "mergeType": "MERGE_ALL"}},
        {"mergeCells": {"range": area(board, 1, 12, 1, 18), "mergeType": "MERGE_ALL"}},
        paint(area(board, 1, 8, 1, 12), size=11, bold=True, align="RIGHT"),
        paint(area(board, 1, 12, 1, 18), "#fff4cc", INK, 12, True, "CENTER"),
        {"setDataValidation": {"range": area(board, 1, 12, 1, 13), "rule": {"condition": {
            "type": "ONE_OF_LIST", "values": [{"userEnteredValue": name} for name in (ALL_AREAS, *model.SERVICE_AREAS)]}, "showCustomUi": True, "strict": True}}},
        {"mergeCells": {"range": area(board, CHOICE_ROW, SIDE, CHOICE_ROW, SIDE + 2), "mergeType": "MERGE_ALL"}},
        {"mergeCells": {"range": area(board, CHOICE_ROW, SIDE + 2, CHOICE_ROW, SIDE + 5), "mergeType": "MERGE_ALL"}},
        paint(area(board, CHOICE_ROW, SIDE, CHOICE_ROW, SIDE + 2), ink=INK, size=11, bold=True, align="RIGHT"),
        paint(area(board, CHOICE_ROW, SIDE + 2, CHOICE_ROW, SIDE + 5), "#fff4cc", INK, 11, True, "CENTER"),
        {"setDataValidation": {"range": area(board, CHOICE_ROW, SIDE + 2, CHOICE_ROW, SIDE + 3), "rule": {"condition": {
            "type": "ONE_OF_LIST", "values": [{"userEnteredValue": name} for name in model.CATEGORIES.values()]}, "showCustomUi": True, "strict": True}}},
        {"addConditionalFormatRule": {"index": 0, "rule": {"ranges": [area(board, SIDE_ROW + 1, SIDE, BOARD_ROWS, FLAG)], "booleanRule": {
            "condition": {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": f"=REGEXMATCH(${column_letter(FLAG)}{SIDE_ROW + 1};\"ODP SAMA\")"}]}, "format": {"backgroundColor": color(SHARED_FILL)}}}}},
        {"addConditionalFormatRule": {"index": 0, "rule": {"ranges": [heat], "gradientRule": {
            "minpoint": {"color": color("#ffffff"), "type": "NUMBER", "value": "0"}, "maxpoint": {"color": color("#6aabf1"), "type": "NUMBER", "value": "8"}}}}},
        *({"addConditionalFormatRule": {"index": 1, "rule": {"ranges": [where], "booleanRule": {"condition": {"type": "TEXT_CONTAINS", "values": [{"userEnteredValue": text}]},
            "format": {"backgroundColor": color("#fdebdd"), "textFormat": {"foregroundColor": color("#8a3608"), "bold": True}}}}}}
          for where, text in ((area(board, SIDE_ROW + 1, FLAG, BOARD_ROWS, FLAG + 1), "ODP SAMA"), (area(board, SIDE_ROW + 2, PICK + CARRIED_WIDTH - 3, BOARD_ROWS, PICK + CARRIED_WIDTH - 2), "ODP sama"))),
        {"addChart": {"chart": {"spec": {"title": "Tren closed harian", "fontName": "Roboto", "titleTextFormat": {"fontSize": 12, "bold": True}, "basicChart": {
            "chartType": "COLUMN", "legendPosition": "TOP_LEGEND", "stackedType": "STACKED", "headerCount": 1,
            "domains": [{"domain": {"sourceRange": {"sources": [area(board, TREND_ROW, NAME, TREND_ROW, TOTAL)]}}}],
            "series": [{"series": {"sourceRange": {"sources": [area(board, TREND_ROW + offset, NAME, TREND_ROW + offset, TOTAL)]}}, "targetAxis": "LEFT_AXIS",
                        "color": color(shade), "dataLabel": {"type": "DATA", "placement": "CENTER", "textFormat": {"foregroundColor": color(ink), "fontSize": 9}}}
                       for offset, shade, ink in ((1, BLUE, "#ffffff"), (2, GREY, INK))]}},
            "position": {"overlayPosition": {"anchorCell": {"sheetId": board, "rowIndex": TREND_ROW + 4, "columnIndex": NAME}, "widthPixels": 980, "heightPixels": 300}}}}},
        {"addProtectedRange": {"protectedRange": {"range": {"sheetId": board}, "warningOnly": True, "description": "Diisi otomatis dari Tactical",
                                                  "unprotectedRanges": [area(board, SIDE_ROW, PICK, SIDE_ROW, PICK + 3), area(board, 1, 12, 1, 18), area(board, CHOICE_ROW, SIDE + 2, CHOICE_ROW, SIDE + 5)]}}},
        {"addProtectedRange": {"protectedRange": {"range": {"sheetId": carried}, "warningOnly": True, "description": "Diisi otomatis dari Tactical"}}},
        paint(area(carried, 1, 0, 2, CARRIED_WIDTH), INK, "#ffffff"), paint(area(carried, 1, 0, 1, 1), size=16, bold=True), paint(area(carried, 4, 0, 4, CARRIED_WIDTH), "#e9eef3", "#43566a", bold=True),
        *({"updateDimensionProperties": {"range": {"sheetId": carried, "dimension": "COLUMNS", "startIndex": left, "endIndex": left + 1},
                                         "properties": {"pixelSize": size}, "fields": "pixelSize"}} for left, size in enumerate((260, 130, 60, 130, 130, 150, 140, 160, 300, 200, 160))),
        {"updateDimensionProperties": {"range": {"sheetId": carried, "dimension": "COLUMNS", "startIndex": CARRIED_WIDTH, "endIndex": NAMES_COLUMN + 1}, "properties": {"hiddenByUser": True}, "fields": "hiddenByUser"}},
        {"setBasicFilter": {"filter": {"range": area(carried, 4, 0, CARRIED_ROWS, CARRIED_WIDTH)}}},
    ]
    return requests


KPI_AREAS = ((1, 2, False), (2, 7, False), (7, 12, False), (12, 18, False), (SIDE, SIDE + 2, True), (SIDE + 2, SIDE + 4, False), (SIDE + 4, SIDE + 6, False), (SIDE + 6, SIDE + 9, False), (PICK, PICK + 4, False))


KPI_LABELS = ("Closed hari ini", f"Closed {DAYS} hari", "Order dibawa (Tactical)", "Request Mati sudah dibawa", *model.CATEGORIES.values(), "Request Mati selesai", f"{model.LIST_NAME} belum tutup")
KPI_WIDTH = 2 * len(KPI_AREAS) + 2


def area_rows(name: str, summary: dict[str, Any], header: str, changed: int) -> list[list[Any]]:
    numbers, request, tickets, trend = summary["ringkas"], summary["request_mati"], summary["tiket"], summary["tren"]
    listed = summary["daftar"]
    figures = [numbers["closed_hari_ini"], numbers["closed_periode"], numbers["dibawa"], request["dibawa"], tickets["req_mati"], tickets["belum"], tickets["total"], changed, listed["total"]]
    notes = [f"Kemarin {numbers['closed_kemarin']}", f"Rata-rata {numbers['closed_periode'] / DAYS:.1f} per hari".replace(".", ","), f"Oleh {numbers['teknisi_membawa']} teknisi",
             f"Oleh {request['teknisi']} teknisi", f"{summary['rekomendasi']['req_mati']['berteknisi']} sudah ada teknisi di list", f"{summary['rekomendasi']['belum']['berteknisi']} sudah ada teknisi di list",
             f"{tickets['external']} External, {tickets['incident']} Incident", "Kolom L diubah menjadi Done Replace pada pembaruan ini",
             f"Di Tactical: {listed['belum']} belum dibawa, {listed['beda']} teknisi lain, {listed['sama']} sama"]
    title = "Rekomendasi order yang ada tiket"
    rows = [["KPI", *figures, *notes, header, title], ["HARI", *map(short_day, summary["hari"])],
            ["TREN", *(day["teknisi"] for day in trend)], ["TREN", *(day["lain"] for day in trend)], ["TREN", *(day["teknisi"] + day["lain"] for day in trend)]]
    rows += [["TEKNISI", person["nama"], *person["harian"], person["total"], person["dibawa"], person["daftar"]] for person in summary["teknisi"]]
    rows += [["REKOMENDASI", *row] for row in side_rows(summary["rekomendasi"]["total"]["odc"])]
    return [[name, *row] for row in rows]


def value_requests(carried: int, data: int, summaries: dict[str, dict[str, Any]], orders: list[dict[str, Any]], updated: str, changed: dict[str, int], tickets_time: str) -> list[dict[str, Any]]:
    header = f"Branch Palangkaraya. Data Tactical {short_time(updated)}. Tiket open {short_time(tickets_time) if tickets_time else 'belum dikirim'}. Diisi otomatis."
    rows = [row for name, summary in summaries.items() for row in area_rows(name, summary, header, changed.get(name, 0))]
    if len(rows) >= DATA_ROWS or len(orders) > CARRIED_ROWS - 4:
        raise RuntimeError("DATA_PROGRES_MELEBIHI_TAB")
    return [fill_block(data, 1, 0, [["SA", "JENIS"], *rows], DATA_ROWS, DATA_COLUMNS),
            fill_block(carried, 1, 0, [[f"Order per teknisi: Tactical dan {model.LIST_NAME}"], [header], [], CARRIED_HEADERS, *carried_rows(orders)], CARRIED_ROWS, CARRIED_WIDTH)]


def publish(client: Any, summaries: dict[str, dict[str, Any]], orders: list[dict[str, Any]], updated: str, changed: dict[str, int], tickets_time: str) -> bool:
    book = client.open_by_key(WORKBOOK)
    tabs = {sheet.title: sheet.id for sheet in book.worksheets()}
    sizes = {BOARD: (BOARD_ROWS, BOARD_COLUMNS, 2), CARRIED: (CARRIED_ROWS, NAMES_COLUMN + 1, 4), DATA: (DATA_ROWS, DATA_COLUMNS, 1)}
    missing = [name for name in sizes if name not in tabs]
    if missing and len(missing) < len(sizes):
        raise RuntimeError("TAB_PROGRES_TIDAK_LENGKAP")
    before: list[dict[str, Any]] = []
    after: list[dict[str, Any]] = []
    if missing:
        free = (number for number in range(990001, 991000) if number not in tabs.values())
        tabs.update({name: next(free) for name in sizes})
        before = [{"addSheet": {"properties": {"sheetId": tabs[name], "title": name, "hidden": name == DATA, "gridProperties": {
            "rowCount": rows, "columnCount": columns, "frozenRowCount": frozen, "hideGridlines": True}, "tabColor": color(BLUE)}}} for name, (rows, columns, frozen) in sizes.items()]
        first = min(carried_rows(orders), default=[""])[0]
        after = [*create_requests(tabs[BOARD], tabs[CARRIED]), *board_formulas(tabs[BOARD]), fill_block(tabs[BOARD], SIDE_ROW, PICK, [[first]], 1, 1)]
    book.batch_update({"requests": before + value_requests(tabs[CARRIED], tabs[DATA], summaries, orders, updated, changed, tickets_time) + after})
    return bool(missing)
