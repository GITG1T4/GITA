from __future__ import annotations

import postgres_store as store
from gita.web.data_guard import ajax, read_date, read_filter, read_filter_list, read_table_request


@ajax.route("/kpro-analysis/rows", methods=["POST"])
def kpro_analysis_rows_table():
    table = read_table_request()
    rows, total = store.fetch_kpro_analysis_rows(
        limit=table.length,
        offset=table.start,
        search=read_filter("detail_q"),
        branch=read_filter_list("detail_branch"),
        service_area=read_filter_list("detail_service_area"),
        sto2=read_filter_list("detail_sto2"),
        validation=read_filter_list("detail_validation"),
        crm_type=read_filter_list("detail_crm_type"),
        tgl_re_start=read_date("detail_tgl_re_start"),
        tgl_re_end=read_date("detail_tgl_re_end"),
    )
    return table.respond(rows, total)
