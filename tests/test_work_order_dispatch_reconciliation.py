import inspect
import unittest
from datetime import datetime
from pathlib import Path

import postgres_store
import web_app


class WorkOrderDispatchReconciliationTests(unittest.TestCase):
    def test_base_template_exposes_persistent_theme_toggle(self):
        template = (Path(__file__).parents[1] / "templates" / "base.html").read_text(encoding="utf-8")
        stylesheet = (Path(__file__).parents[1] / "static" / "web.css").read_text(encoding="utf-8")

        self.assertIn('id="themeToggle"', template)
        self.assertIn('"sa-palangkaraya-theme"', template)
        self.assertIn('document.documentElement.dataset.theme', template)
        self.assertIn(':root[data-theme="light"]', stylesheet)
        for selector in (".multi-filter summary", ".hero-screen", ".hierarchy-row", ".technician-row"):
            self.assertIn(selector, stylesheet)
    def test_active_queue_uses_reporting_canonical_population(self):
        source = inspect.getsource(postgres_store.fetch_work_orders)

        self.assertIn("reporting_canonical_orders co", source)
        self.assertIn("co.final_status = 'STARTWORK'", source)
        self.assertIn("co.order_prefix in ('AO','MO','PDA','SC')", source)
        self.assertIn("co.order_category", source)
        self.assertIn("upper(trim(wo.area))", source)
        self.assertIn("upper(trim(co.area))", source)
        self.assertIn("'PAMASUKA'", source)
        self.assertLess(source.index("coalesce(co.area"), source.index("coalesce(wo.area"))
        self.assertIn("'BELUM TERMAPPING'", source)
        self.assertIn("SAMUARATEWEH','SAMUARATAWEH", source)

    def test_service_area_filter_options_normalize_muara_teweh_typo(self):
        source = inspect.getsource(postgres_store.fetch_work_order_filter_options)

        self.assertIn("SAMUARATEWEH','SAMUARATAWEH", source)
        self.assertIn("then 'SA MUARA TEWEH'", source)

    def test_dispatch_template_exposes_hierarchical_progress_monitoring(self):
        template = (Path(__file__).parents[1] / "templates" / "work_orders.html").read_text(encoding="utf-8")

        self.assertIn("RINGKASAN BRANCH CANONICAL", template)
        self.assertIn("PER SA, STO &amp; KATEGORI ORDER", template)
        self.assertIn("category.order_prefix", template)
        self.assertIn("category.order_category", template)
        self.assertIn("DETAIL PROGRESS INDIVIDUAL TEKNISI", template)
        self.assertIn("BRANCH PALANGKARAYA", template)
        self.assertIn("DONE AHR", template)
        self.assertIn("hierarchy-toggle", template)
        self.assertIn("WONUM {{ row.wonum }}", template)
        self.assertIn("STO / AREA", template)
        self.assertIn("MANJA", template)
        self.assertIn("Pendamping:", template)
        self.assertIn("Kendala:", template)
        self.assertIn("PRIORITAS", template)
        self.assertIn('name="order_prefix"', template)
        self.assertIn('name="product"', template)
        self.assertIn('name="order_category"', template)
        self.assertIn('name="crm_order_type"', template)
        self.assertIn('id="dispatchFilterForm"', template)
        self.assertIn("restoreDispatchFiltersFromUrl", template)
        self.assertIn('name="return_to" value="{{ dispatch_return_to }}"', template)
        self.assertIn('name="return_to_dispatch" value="1"', template)

    def test_work_order_action_and_return_keep_dispatch_filters(self):
        dispatch_template = (Path(__file__).parents[1] / "templates" / "work_orders.html").read_text(encoding="utf-8")
        detail_template = (Path(__file__).parents[1] / "templates" / "work_order_detail.html").read_text(encoding="utf-8")

        self.assertIn("return_to=dispatch_return_to", dispatch_template)
        self.assertIn('href="{{ dispatch_return_url }}"', detail_template)
        self.assertEqual(detail_template.count('name="return_to"'), 3)
        assign_source = inspect.getsource(web_app.work_order_assign)
        self.assertIn('request.form.get("return_to_dispatch") == "1"', assign_source)
        self.assertIn('redirect(_dispatch_return_url(request.form.get("return_to", "")))', assign_source)
        with web_app.app.test_request_context("/"):
            self.assertEqual(
                web_app._dispatch_return_url("/dispatch?sto2=KRI&start_date=2026-09-01"),
                "/dispatch?sto2=KRI&start_date=2026-09-01",
            )
            self.assertEqual(web_app._dispatch_return_url("https://example.test/dispatch"), "/dispatch")

    def test_bima_kpro_saldo_popup_supports_assignment_and_location_fields(self):
        template = (Path(__file__).parents[1] / "templates" / "bima_kpro_report.html").read_text(encoding="utf-8")
        detail_source = inspect.getsource(postgres_store.fetch_bima_kpro_reporting_details)
        api_source = inspect.getsource(web_app.bima_kpro_report_assign_api)

        self.assertIn('id="popupAssignDialog"', template)
        self.assertIn('data-column="address"', template)
        self.assertIn('data-column="odp"', template)
        self.assertIn("popup-assign-trigger", template)
        self.assertIn("customer_address", detail_source)
        self.assertIn("odp_name", detail_source)
        self.assertIn("send_work_order_assignment_group_notification", api_source)
        self.assertIn("dispatchUrlWithReportFilters", template)
        self.assertIn("window.location.assign(dispatchUrlWithReportFilters())", template)
        self.assertIn("query.set('start_date', reportDate)", template)
        self.assertIn("query.set('end_date', reportDate)", template)

    def test_every_live_final_status_has_a_distinct_dispatch_color_class(self):
        live_statuses = (
            "ACTCOMP", "CANCLWORK", "COMPLETE", "COMPWORK", "CONTWORK",
            "DEINSTCOMP", "INSTCOMP", "STARTWORK", "VALCOMP", "VALSTART",
            "WAPPR", "WORKFAIL",
        )
        classes = [web_app.dispatch_final_status_class(status) for status in live_statuses]
        self.assertEqual(len(classes), len(set(classes)))
        self.assertNotIn("status-unknown", classes)
        self.assertEqual(web_app.dispatch_final_status_class("BARU"), "status-unknown")
        template = (Path(__file__).parents[1] / "templates" / "work_orders.html").read_text(encoding="utf-8")
        for css_class in classes:
            self.assertIn(f".dispatch-status.final.{css_class}", template)
        self.assertIn("row.final_status_class", template)

    def test_dispatch_kpis_are_action_oriented_and_filtered(self):
        page_source = inspect.getsource(web_app.work_orders_page)
        template = (Path(__file__).parents[1] / "templates" / "work_orders.html").read_text(encoding="utf-8")

        self.assertIn('filtered_summary["due_unassigned"]', page_source)
        self.assertIn('filtered_summary["stale_progress"]', page_source)
        self.assertIn('filtered_summary["done_waiting_ps"]', page_source)
        self.assertIn('filtered_summary["coverage_pct"]', page_source)
        self.assertIn('service_area=service_area', page_source)
        self.assertIn("Perlu Assign HI / Terlambat", template)
        self.assertIn("Progress Tidak Bergerak", template)
        self.assertIn("Coverage Assignment", template)

    def test_dispatch_kpis_include_filtered_order_composition(self):
        source = inspect.getsource(postgres_store.fetch_work_orders)
        template = (Path(__file__).parents[1] / "templates" / "work_orders.html").read_text(encoding="utf-8")

        for summary_key in ("indihome_orders", "indibiz_orders", "ao_orders", "mo_orders", "pda_orders"):
            self.assertIn(summary_key, source)
            self.assertIn(f"summary.{summary_key}", template)
        for css_class in ("category-indihome", "category-indibiz", "category-ao", "category-mo", "category-pda"):
            self.assertIn(css_class, template)

    def test_dispatch_order_prefix_badges_have_distinct_colors(self):
        template = (Path(__file__).parents[1] / "templates" / "work_orders.html").read_text(encoding="utf-8")

        for css_class in ("flag-ao", "flag-mo", "flag-pda", "flag-sc"):
            self.assertIn(f".flag-badge.{css_class}", template)
        self.assertIn("flag-{{ (row.order_prefix or 'other')|lower }}", template)

    def test_individual_monitoring_sorts_and_hides_nonmatching_technicians(self):
        page_source = inspect.getsource(web_app.work_orders_page)
        template = (Path(__file__).parents[1] / "templates" / "work_orders.html").read_text(encoding="utf-8")

        self.assertIn("dispatch_sto_order", page_source)
        self.assertIn('"sto_groups": sto_groups', page_source)
        self.assertIn('str(item.get("name") or "").upper()', page_source)
        self.assertIn('data-tech-key="{{ tech_key }}"', template)
        self.assertIn("matchingTechKeys", template)
        self.assertIn("individual-sto-header", template)
        self.assertIn(".technician-row", template)

    def test_hierarchy_aggregates_canonical_orders_by_sa_and_sto(self):
        source = inspect.getsource(postgres_store.fetch_work_order_progress_by_sa_sto)

        self.assertIn("reporting_canonical_orders co", source)
        self.assertIn("group by 1,2", source)
        self.assertIn("co.final_status = 'STARTWORK'", source)
        self.assertIn("co.final_status = 'COMPWORK'", source)

    def test_hierarchy_aggregates_categories_below_each_sto(self):
        source = inspect.getsource(postgres_store.fetch_work_order_progress_by_sa_sto_category)

        self.assertIn("reporting_canonical_orders co", source)
        self.assertIn("co.order_prefix", source)
        self.assertIn("co.order_category", source)
        self.assertIn("group by 1,2,3,4", source)

    def test_individual_monitoring_includes_daily_ps_orders_and_sorts_by_name(self):
        fetch_source = inspect.getsource(postgres_store.fetch_work_orders)
        page_source = inspect.getsource(web_app.work_orders_page)
        template = (Path(__file__).parents[1] / "templates" / "work_orders.html").read_text(encoding="utf-8")

        self.assertIn("co.ps_at::date = %s", fetch_source)
        self.assertIn('final_status="COMPWORK"', page_source)
        self.assertIn('order_prefix=order_prefix or ["AO", "MO", "PDA", "SC"]', page_source)
        self.assertIn("ps_date=today_value", page_source)
        self.assertIn('str(item.get("name") or "").upper()', page_source)
        self.assertIn("canonical_technician_nik", page_source)
        self.assertIn("tech.active_count", template)
        self.assertIn("row.is_ps_order", template)
        self.assertIn("individual_ps_validation", template)
        self.assertIn("TEKNISI BELUM TERIDENTIFIKASI", page_source)

    def test_assignment_and_actual_technician_are_reconciled_without_overwrite(self):
        row = {
            "assignment_status": "ASSIGNED",
            "main_technician_nik": "A",
            "main_technician_name": "TEKNISI A",
            "canonical_technician_nik": "B",
            "canonical_technician_name": "TEKNISI B",
        }

        result = web_app._reconcile_dispatch_technicians(row)

        self.assertEqual(result["assigned_name"], "TEKNISI A")
        self.assertEqual(result["actual_name"], "TEKNISI B")
        self.assertEqual(result["status"], "BERBEDA TEKNISI")
        self.assertEqual(result["assignment_display_status"], "CLOSED_BY_OTHER")

    def test_ps_query_keeps_unidentified_technicians_and_normalizes_sa_typo(self):
        source = inspect.getsource(postgres_store.fetch_work_order_ps_by_technician)

        self.assertIn("TEKNISI BELUM TERIDENTIFIKASI", source)
        self.assertIn("SAMUARATAWEH", source)
        self.assertNotIn("coalesce(technician_nik, '') <> ''", source)

    def test_canonical_refresh_backfills_valid_work_order_area(self):
        source = inspect.getsource(postgres_store.refresh_bima_kpro_reporting_canonical)

        self.assertIn("update {schema}.reporting_canonical_orders co", source)
        self.assertIn("kpro_odc_area_mapping odc_map", source)
        self.assertIn("upper(trim(co.area)) = upper(trim(co.sto))", source)
        self.assertIn("wo.order_key in (co.work_order_no, co.sc_order, co.canonical_order_id)", source)
        self.assertIn("set area = resolved.area", source)
        self.assertIn("'PAMASUKA'", source)
        self.assertIn("set area = upper(trim(sto))", source)
        self.assertIn("set service_area = 'SA MUARA TEWEH'", source)

    def test_report_detail_column_picker_uses_stable_column_keys(self):
        template = (Path(__file__).parents[1] / "templates" / "bima_kpro_report.html").read_text(encoding="utf-8")

        self.assertIn('data-column-key="{{ key }}"', template)
        self.assertIn('data-column="area" data-sort="area"', template)
        self.assertIn('data-column="area">${esc(row.area || \'-\')}</td>', template)
        self.assertIn("visibleColumnKeys", template)
        self.assertNotIn("data-column-index", template)

    def test_canonical_detail_query_normalizes_datetime_to_date(self):
        source = inspect.getsource(postgres_store.fetch_bima_kpro_reporting_details)

        self.assertIn("report_date = _parse_optional_date(report_date) or date.today()", source)

    def test_assignment_notification_can_be_disabled(self):
        source = inspect.getsource(web_app.work_order_assign)
        dispatch_template = (Path(__file__).parents[1] / "templates" / "work_orders.html").read_text(encoding="utf-8")
        detail_template = (Path(__file__).parents[1] / "templates" / "work_order_detail.html").read_text(encoding="utf-8")

        self.assertIn('request.form.get("notify_telegram"', source)
        self.assertIn("if notify_telegram", source)
        self.assertIn('name="notify_telegram"', dispatch_template)
        self.assertIn("Assign Tanpa Telegram", dispatch_template)
        self.assertIn('name="notify_telegram"', detail_template)

    def test_work_order_presentation_prefers_unmasked_bima_and_formats_fields(self):
        order = postgres_store._enrich_work_order_presentation(
            {
                "customer_name": "S*****",
                "contact_phone": "6************",
                "customer_address": "J*. B******",
                "service_no": "1,62E+11",
                "order_date": datetime(2026, 7, 29, 19, 31, 57),
                "booking_date": None,
                "kpro_raw": {"SERVICENUM": "1,62E+11", "PACKAGE_NAME": "JITU 1P 30 Mbps"},
                "bima_raw": {
                    "Customer Name": "SANTOSO",
                    "Contact Number": "628123456789",
                    "Address": "JL. BADAK",
                },
            }
        )

        self.assertEqual(order["customer_name"], "SANTOSO")
        self.assertEqual(order["contact_phone"], "628123456789")
        self.assertEqual(order["customer_address"], "JL. BADAK")
        self.assertEqual(order["service_no_display"], "162000000000")
        self.assertEqual(order["order_date_display"], "29/07/2026 19:31 WIB")
        self.assertEqual(order["booking_date_display"], "-")
        self.assertEqual(order["package_name"], "JITU 1P 30 Mbps")
        self.assertEqual(order["identity_source"], "BIMA")

    def test_assignment_message_has_no_duplicate_order_code_and_contains_package(self):
        message = web_app.build_work_order_assignment_message(
            {
                "wonum": "WO1",
                "sc_order": "AO1",
                "order_code": "AO1",
                "service_no_display": "162000000000",
                "order_date_display": "29/07/2026 19:31 WIB",
                "package_name": "JITU 1P 30 Mbps",
                "main_technician_name": "TEKNISI A",
                "main_technician_nik": "123",
                "main_technician_username": "teknisi_a",
            }
        )

        self.assertIn("SC Order     : AO1", message)
        self.assertNotIn("Order          :", message)
        self.assertIn("Service No   : 162000000000", message)
        self.assertIn("Paket        : JITU 1P 30 Mbps", message)
        self.assertIn("Telegram : @teknisi_a", message)
        self.assertIn("<pre>", message)
        self.assertIn("📍 LOKASI PEKERJAAN", message)

    def test_detail_template_removes_duplicate_order_code(self):
        detail_template = (Path(__file__).parents[1] / "templates" / "work_order_detail.html").read_text(encoding="utf-8")

        self.assertNotIn("<dt>Order Code</dt>", detail_template)
        self.assertNotIn("Canonical AO", detail_template)
        self.assertIn("OSS Order ID", detail_template)
        self.assertIn("Homepass ID", detail_template)
        self.assertIn("LOKASI PEKERJAAN", detail_template)
        self.assertIn("service_no_display", detail_template)

    def test_sync_reconciles_bima_identity_package_and_odp_area(self):
        source = inspect.getsource(postgres_store.sync_work_orders_from_sources)

        self.assertIn("kpro_odc_area_mapping", source)
        self.assertIn("bima_raw->>'Customer Name'", source)
        self.assertIn("bima_raw->>'Contact Number'", source)
        self.assertIn("bima_raw->>'Address'", source)
        self.assertIn("latest_package", source)
        self.assertIn("PACKAGE_NAME", source)
        self.assertIn("length(coalesce", source)
        self.assertIn("source_rows.area, ''))) = 'PAMASUKA'", source)
        self.assertIn("set service_area = 'SA MUARA TEWEH'", source)

    def test_assignment_message_uses_canonical_order_as_short_sc_order(self):
        message = web_app.build_work_order_assignment_message(
            {"wonum": "WO1", "sc_order": "PREFIX-AOk123_SUFFIX", "order_code": "AOk123"}
        )
        duplicate = web_app.build_work_order_assignment_message(
            {"wonum": "WO1", "sc_order": "AOk123", "order_code": "AOk123"}
        )

        self.assertIn("SC Order     : AOk123", message)
        self.assertIn("SC Order     : AOk123", duplicate)
        self.assertNotIn("PREFIX-AOk123_SUFFIX", message)
        self.assertNotIn("Canonical AO", message)

    def test_work_order_enrichment_rejects_homepass_header_and_formats_coordinates(self):
        enriched = postgres_store._enrich_work_order_presentation(
            {
                "kpro_raw": {
                    "HOMEPASSID": "HOMEPASSID",
                    "LATITUDE_INS": "-2.2602224349975586",
                    "LONGITUDE_INS": "113.92061614990234",
                    "DESC_TASK": "Pull Drop Core",
                },
                "bima_raw": {
                    "OSS Order ID": "121096936_602",
                    "Description": "Testing Service Broadband",
                },
            }
        )

        self.assertEqual(enriched["homepass_id"], "-")
        self.assertEqual(enriched["oss_order_id"], "121096936_602")
        self.assertEqual(enriched["coordinates"], "-2.260222435, 113.920616150")
        self.assertEqual(enriched["description"], "Testing Service Broadband")
        self.assertEqual(enriched["activity"], "Pull Drop Core")
        self.assertTrue(enriched["maps_url"].endswith("-2.260222435,113.920616150"))

    def test_work_order_description_falls_back_to_kpro_desc_task(self):
        enriched = postgres_store._enrich_work_order_presentation(
            {"bima_raw": {}, "kpro_raw": {"DESC_TASK": "Pull Drop Core"}}
        )

        self.assertEqual(enriched["description"], "Pull Drop Core")

    def test_assignment_query_prioritizes_odc_area_mapping_and_telegram_username(self):
        source = inspect.getsource(postgres_store.get_work_order_assignment)

        self.assertIn("kpro_odc_area_mapping odc_map", source)
        self.assertIn("odc_map.area", source)
        self.assertIn("main_technician_username", source)

    def test_detail_and_assignment_use_same_odp_mapping_key(self):
        detail_source = inspect.getsource(postgres_store.get_work_order_detail)
        assignment_source = inspect.getsource(postgres_store.get_work_order_assignment)

        self.assertIn("'ODP-',\n                            ''", detail_source)
        self.assertIn("'ODP-',\n                               ''", assignment_source)
        self.assertIn('"PAMASUKA"', detail_source)
        self.assertIn("= 'PAMASUKA'", assignment_source)

    def test_dispatch_hierarchy_does_not_overwrite_service_area_filter(self):
        source = inspect.getsource(web_app.work_orders_page)

        self.assertNotIn(
            'for service_area in ("SA PALANGKARAYA", "SA MUARA TEWEH")',
            source,
        )
        self.assertIn(
            'for section_service_area in ("SA PALANGKARAYA", "SA MUARA TEWEH")',
            source,
        )
        self.assertIn('"service_area": service_area', source)


if __name__ == "__main__":
    unittest.main()
