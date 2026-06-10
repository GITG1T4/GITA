from __future__ import annotations

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import postgres_store  # noqa: E402


SPREADSHEET_ID = "1lDPqbegXv2nMG5ksjFrp-crxne1sEqe7YBa5YzZILoo"
WORKSHEET_NAME = "Mapping DISTRIK"


def _clean(value: object) -> str:
    return str(value or "").strip()


def main() -> int:
    postgres_store.run_migrations()
    worksheet = bot.get_external_google_worksheet(SPREADSHEET_ID, WORKSHEET_NAME)

    sto_rows: list[tuple[str, str, str, str]] = []
    for row in worksheet.get("A2:H500", value_render_option="FORMATTED_VALUE"):
        values = list(row) + [""] * 8
        sto = _clean(values[0]).upper()
        if not sto:
            continue
        branch = _clean(values[5]).upper()
        sub_branch = _clean(values[6]).upper()
        service_area = _clean(values[7]).upper()
        if service_area:
            sto_rows.append((sto, branch, sub_branch, service_area))

    odc_rows: list[tuple[str, str, str]] = []
    for row in worksheet.get("BC2:BE3000", value_render_option="FORMATTED_VALUE"):
        values = list(row) + [""] * 3
        odc = _clean(values[0]).upper()
        if not odc or odc == "ODC":
            continue
        lokasi = _clean(values[1]).upper()
        area = _clean(values[2]).upper()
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
