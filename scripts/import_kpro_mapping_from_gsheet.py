from __future__ import annotations

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import postgres_store  # noqa: E402


SPREADSHEET_ID = "196kPkhfsLwaaOknTACBYqjboqLBNWeT4fwFnn75M3UU"
WORKSHEET_NAME = "DATA"


def _clean(value: object) -> str:
    return str(value or "").strip()


def _odc_key(value: object) -> str:
    text = _clean(value).upper().split(" ", 1)[0]
    for prefix in ("ODP-", "ODC-"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text.split("/", 1)[0]


def _service_area(value: object) -> tuple[str, str]:
    raw = _clean(value).upper()
    compact = "".join(raw.split())
    if compact == "MUARATEWEH":
        sub_branch = "MUARA TEWEH"
    elif compact == "PALANGKARAYA":
        sub_branch = "PALANGKARAYA"
    else:
        sub_branch = raw
    return sub_branch, f"SA {sub_branch}" if sub_branch else ""


def main() -> int:
    postgres_store.run_migrations()
    worksheet = bot.get_external_google_worksheet(SPREADSHEET_ID, WORKSHEET_NAME)

    sto_rows: list[tuple[str, str, str, str]] = []
    for row in worksheet.get("B2:C1000", value_render_option="FORMATTED_VALUE"):
        values = list(row) + [""] * 2
        sto = _clean(values[0]).upper()
        if not sto:
            continue
        branch = "BRANCH PALANGKARAYA"
        sub_branch, service_area = _service_area(values[1])
        if service_area:
            sto_rows.append((sto, branch, sub_branch, service_area))

    odc_rows: list[tuple[str, str, str]] = []
    for row in worksheet.get("H2:I1000", value_render_option="FORMATTED_VALUE"):
        values = list(row) + [""] * 2
        odc = _odc_key(values[0])
        if not odc or odc == "ODC":
            continue
        lokasi = ""
        area = _clean(values[1]).upper()
        if area:
            odc_rows.append((odc, lokasi, area))

    schema = postgres_store._schema_name()
    with postgres_store._connect() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                f"""
                insert into "{schema}".kpro_sto_mapping (sto2, branch, sub_branch, service_area, updated_at)
                values (%s, %s, %s, %s, now())
                on conflict (sto2) do update set
                    branch = excluded.branch,
                    sub_branch = excluded.sub_branch,
                    service_area = excluded.service_area,
                    updated_at = now()
                """,
                sto_rows,
            )
            cur.executemany(
                f"""
                insert into "{schema}".kpro_odc_area_mapping (odc, lokasi, area, updated_at)
                values (%s, %s, %s, now())
                on conflict (odc) do update set
                    lokasi = excluded.lokasi,
                    area = excluded.area,
                    updated_at = now()
                """,
                odc_rows,
            )
        conn.commit()

    print(f"KPRO_STO_MAPPING_IMPORTED {len(sto_rows)}")
    print(f"KPRO_ODC_AREA_MAPPING_IMPORTED {len(odc_rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
