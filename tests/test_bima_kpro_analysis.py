from datetime import date, datetime
import unittest
from zoneinfo import ZoneInfo

from bima_kpro_analysis import (
    _merge_source_records,
    _order_record,
    _source_freshness,
    build_bima_kpro_report,
    build_reporting_month_snapshot,
    select_bima_kpro_detail_rows,
)


def _row(**raw):
    return {"raw_object": raw}


class DailyReportTests(unittest.TestCase):
    def test_bima_area_tif_is_used_instead_of_sto_fallback(self):
        record = _order_record(
            _row(WONUM="WO-AREA-TIF", STO="PLK", **{"Area TIF": "PAMASUKA"}),
            source="BIMA",
            fallback_index=0,
        )

        self.assertEqual(record["sto"], "PLK")
        self.assertEqual(record["area"], "PAMASUKA")

    def test_bima_owns_status_when_both_sources_are_usable(self):
        bima = _order_record(_row(WONUM="WO-B", SCORDERNO="X-AO-SAME_1", FINAL_STATUS="STARTWORK"), source="BIMA", fallback_index=0)
        kpro = _order_record(_row(WONUM="WO-K", SCORDERNO="X-AO-SAME_2", FINAL_STATUS="COMPWORK"), source="KPRO", fallback_index=0)

        merged = _merge_source_records(
            [bima], [kpro],
            bima_freshness={"status": "NORMAL"},
            kpro_freshness={"status": "NORMAL"},
        )[0]

        self.assertEqual(merged["status"], "STARTWORK")
        self.assertEqual(merged["operational_source"], "BIMA")
        self.assertEqual(merged["kpro_status"], "COMPWORK")

    def test_kpro_is_fallback_only_when_bima_is_stale(self):
        bima = _order_record(_row(WONUM="WO-B", SCORDERNO="X-AO-SAME_1", FINAL_STATUS="STARTWORK"), source="BIMA", fallback_index=0)
        kpro = _order_record(_row(WONUM="WO-K", SCORDERNO="X-AO-SAME_2", FINAL_STATUS="COMPWORK"), source="KPRO", fallback_index=0)

        merged = _merge_source_records(
            [bima], [kpro],
            bima_freshness={"status": "STALE"},
            kpro_freshness={"status": "NORMAL"},
        )[0]

        self.assertEqual(merged["status"], "COMPWORK")
        self.assertEqual(merged["operational_source"], "KPRO")

    def test_compwork_uses_raw_status_event_time(self):
        record = _order_record(
            {
                "imported_at": "08/08/2026 18:00",
                "raw_object": {
                    "WONUM": "WO-PS",
                    "FINAL_STATUS": "COMPWORK",
                    "STATUSDATE": "08/08/2026 14:25",
                    "DATE MODIFIED": "08/08/2026 15:00",
                },
            },
            source="KPRO",
            fallback_index=0,
        )

        self.assertEqual(record["ps_at"].strftime("%d/%m/%Y %H:%M"), "08/08/2026 14:25")

    def test_stale_kpro_only_is_quarantined_while_bima_is_active(self):
        now_text = datetime.now(ZoneInfo("Asia/Jakarta")).strftime("%d/%m/%Y %H:%M")
        bima = [{
            "imported_at": now_text,
            "raw_object": {
                "WONUM": "WO-BIMA", "SCORDERNO": "X-AO-BIMA_1",
                "FINAL_STATUS": "STARTWORK", "CRMORDERTYPE": "CREATE",
                "PRODUCT": "INDIHOME", "STO": "PLK",
            },
        }]
        kpro = [{
            "imported_at": "01/01/2026 00:00",
            "raw_object": {
                "WONUM": "WO-STALE", "SCORDERNO": "X-AO-STALE_1",
                "FINAL_STATUS": "STARTWORK", "CRMORDERTYPE": "CREATE",
                "PRODUCT": "INDIHOME", "STO": "PLK",
            },
        }]

        report = build_bima_kpro_report(bima, kpro, product="ALL", transaction="ALL")

        self.assertEqual(len(report["quarantine_records"]), 1)
        self.assertEqual(report["quarantine_records"][0]["work_order_no"], "WO-STALE")
        self.assertNotIn("WO-STALE", {row["work_order_no"] for row in report["detail_records"]})

    def test_source_freshness_displays_database_timestamp_in_wib(self):
        freshness = _source_freshness(
            [
                {
                    "imported_at": datetime(
                        2026,
                        7,
                        30,
                        10,
                        6,
                        tzinfo=ZoneInfo("Asia/Kolkata"),
                    )
                }
            ],
            now=datetime(2026, 7, 30, 11, 54, tzinfo=ZoneInfo("Asia/Jakarta")),
        )

        self.assertEqual(freshness["latest_text"], "30/07/2026 11:36")
        self.assertEqual(freshness["latest_at"].tzinfo, ZoneInfo("Asia/Jakarta"))
        self.assertEqual(freshness["age_minutes"], 18)

    def test_merges_sources_and_calculates_business_metrics(self):
        bima = [
            _row(
                WONUM="WO-1",
                TRANSAKSI="NEW SALES",
                PRODUCT="INDIHOME",
                FINAL_STATUS="STARTWORK",
                STO="PLK",
                **{"Date Created": "13/07/2026 08:00", "Booking Date": "14/07/2026"},
            ),
            _row(
                WONUM="WO-2",
                TRANSAKSI="NEW SALES",
                PRODUCT="INDIHOME",
                FINAL_STATUS="COMPWORK",
                STO="KKN",
                **{
                    "Date Created": "13/07/2026 09:00",
                    "Date Modified": "13/07/2026 11:00",
                    "Booking Date": "13/07/2026",
                },
            ),
        ]
        kpro = [
            # Same order as BIMA: BIMA remains authoritative and the order is
            # counted only once.
            _row(
                WONUM="WO-1",
                FINAL_STATUS="INSTCOMP",
                STO="PLK",
                DATECREATED="13/07/2026 08:00",
                TGL_MANJA="15/07/2026",
            ),
            _row(WONUM="WO-3", FINAL_STATUS="WORKFAIL", STO="MTW", DATECREATED="13/07/2026 10:00", STATUSDATE="13/07/2026 14:00", TGL_MANJA="10/07/2026"),
            _row(WONUM="WO-4", FINAL_STATUS="CANCLWORK", STO="AMP", DATECREATED="13/07/2026 12:00", STATUSDATE="13/07/2026 15:00", TGL_MANJA="05/07/2026"),
            _row(WONUM="WO-5", FINAL_STATUS="ACTCOMP", STO="MTW", DATECREATED="13/07/2026 13:00", TGL_MANJA="16/07/2026"),
            _row(
                WONUM="WO-6", FINAL_STATUS="VALSTART", STO="PRC",
                DATECREATED="12/07/2026 13:00", STATUSDATE="13/07/2026 13:30",
                TGL_MANJA="16/07/2026",
            ),
        ]

        report = build_bima_kpro_report(bima, kpro, report_date=date(2026, 7, 13))
        totals = report["dashboard_totals"]

        self.assertEqual(totals["re_total"], 5)
        self.assertEqual(totals["ps"], 1)
        self.assertEqual(totals["wfm"], 2)
        self.assertEqual(totals["potensi_total"], 1)
        self.assertEqual(totals["estimasi"], 2)
        self.assertAlmostEqual(totals["ps_re_pct"], 20.0)
        self.assertAlmostEqual(totals["estimasi_pct"], 40.0)

        self.assertEqual(totals["manja_hminus"], 2)
        self.assertEqual(totals["manja_hi"], 1)
        self.assertEqual(totals["manja_plus"], 1)
        self.assertEqual(totals["manja_plusplus"], 0)
        self.assertEqual(totals["manja_plusplusplus"], 1)
        self.assertEqual(report["manja_age"], {"1-3 hari": 0, "4-7 hari": 0, ">7 hari": 0})

        labels = [row["label"] for row in report["dashboard_rows"]]
        self.assertIn("SA PALANGKARAYA", labels)
        self.assertIn("TOTAL SA PALANGKARAYA", labels)
        self.assertIn("SA MUARA TEWEH", labels)
        self.assertIn("TOTAL SA MUARA TEWEH", labels)
        self.assertEqual(labels[-1], "BRANCH PALANGKARAYA")

        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="RE_HI")), 5)
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="WFM")), 2)
        potential_rows = select_bima_kpro_detail_rows(report, metric="POTENSI")
        self.assertEqual(len(potential_rows), 1)
        self.assertEqual(potential_rows[0]["work_order_no"], "WO-6")
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="PS_HI")), 1)
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="ESTIMASI")), 2)
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="RE_HI", sto="PLK")), 1)

    def test_all_filters_do_not_exclude_real_values(self):
        rows = [_row(WONUM="WO-1", TRANSAKSI="NEW SALES", PRODUCT="INDIHOME", FINAL_STATUS="STARTWORK", STO="PLK", DATECREATED="13/07/2026")]
        report = build_bima_kpro_report(rows, [], report_date="13/07/2026", transaction="ALL", product="ALL")
        self.assertEqual(report["dashboard_totals"]["re_total"], 1)

    def test_status_activity_distributions_and_detail_context(self):
        rows = [
            _row(
                WONUM="WO-1", FINAL_STATUS="STARTWORK", STO="MTW",
                DATECREATED="13/07/2026 08:00", DESCRIPTION="Install ONT",
                MEASUREMENT="-19 dBm", **{"Engineer Memo": "ONT ready", "Evidence URL": "https://evidence.invalid/1"},
            ),
            _row(
                WONUM="WO-2", FINAL_STATUS="WORKFAIL", STO="PLK",
                DATECREATED="13/07/2026 09:00", DESCRIPTION="ODP Validation",
            ),
        ]
        report = build_bima_kpro_report(rows, [], report_date="13/07/2026")

        self.assertEqual(report["final_status_totals"]["STARTWORK"], 1)
        self.assertEqual(report["final_status_totals"]["WORKFAIL"], 1)
        self.assertEqual(report["activity_totals"]["INSTALL ONT"], 1)
        self.assertEqual(report["activity_totals"]["ODP VALIDATION"], 1)
        mtw = select_bima_kpro_detail_rows(
            report, metric="FINAL_STATUS_STARTWORK", service_area="SA MUARA TEWEH", sto="MTW"
        )
        self.assertEqual(len(mtw), 1)
        self.assertEqual(mtw[0]["measurement"], "-19 dBm")
        self.assertEqual(mtw[0]["engineer_memo"], "ONT ready")
        self.assertEqual(mtw[0]["evidence"], "https://evidence.invalid/1")
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="ACTIVITY_INSTALL_ONT")), 1)

    def test_operational_target_gap_and_24_hour_re_distribution(self):
        rows = [
            _row(WONUM="MTW-1", STO="MTW", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026 02:30"),
            _row(WONUM="MTW-2", STO="MTW", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026 09:59"),
            _row(WONUM="KKP-1", STO="KKP", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026 10:00"),
            _row(WONUM="PLK-1", STO="PLK", FINAL_STATUS="COMPWORK", DATECREATED="13/07/2026 14:59", **{"Date Modified": "13/07/2026 16:00"}),
            _row(WONUM="KRI-1", STO="KRI", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026 15:00"),
            _row(WONUM="KSO-1", STO="KSO", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026 17:00"),
        ]
        report = build_bima_kpro_report(rows, [], report_date="13/07/2026", target_rate=0.85)

        plk = next(row for row in report["dashboard_rows"] if row.get("sto") == "PLK")
        self.assertEqual((plk["re_total"], plk["ps"], plk["target_ps"], plk["gap_ps"]), (1, 1, 1, 0))
        self.assertEqual(
            (report["dashboard_totals"]["target_ps"], report["dashboard_totals"]["gap_ps"]),
            (6, 5),
        )

        muara, palangka = report["trend_sections"]
        self.assertEqual(muara["service_area"], "SA MUARA TEWEH")
        self.assertEqual([row["total"] for row in muara["rows"]], [1, 1, 1, 0, 0])
        self.assertEqual([row["total"] for row in palangka["rows"]], [0, 0, 1, 1, 1])
        self.assertEqual([row["total"] for row in report["trend_branch"]], [1, 1, 2, 1, 1])
        self.assertEqual(
            (
                report["dashboard_totals"]["re_dini_hari"],
                report["dashboard_totals"]["re_pagi"],
                report["dashboard_totals"]["re_siang"],
                report["dashboard_totals"]["re_sore"],
                report["dashboard_totals"]["re_malam"],
            ),
            (1, 1, 2, 1, 1),
        )
        self.assertEqual(
            [(part["label"], part["value"]) for part in report["dashboard_cards"][0]["parts"]],
            [("Dini hari", 1), ("Pagi", 1), ("Siang", 2), ("Sore", 1), ("Malam", 1)],
        )
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="RE_DINI_HARI")), 1)
        self.assertEqual(
            len(select_bima_kpro_detail_rows(report, metric="RE_HI", service_area="SA PALANGKARAYA", re_period="MALAM")),
            1,
        )

    def test_rows_without_order_number_are_not_collapsed(self):
        rows = [
            _row(FINAL_STATUS="STARTWORK", STO="PLK", DATECREATED="13/07/2026"),
            _row(FINAL_STATUS="STARTWORK", STO="PLK", DATECREATED="13/07/2026"),
        ]
        report = build_bima_kpro_report(rows, [], report_date="13/07/2026")
        self.assertEqual(report["dashboard_totals"]["re_total"], 2)

    def test_duplicate_canonical_order_preserves_all_related_workorders(self):
        rows = [
            _row(
                Workorder="WO061032194",
                **{"SC Order No/Track ID/CSRM No": "X-AOs3260805095527692074540_1"},
                Status="COMPWORK",
                Workzone="MTW",
                **{"Date Created": "2026-08-05 22:12:42", "Status Date": "2026-08-06 12:33:20"},
            ),
            _row(
                Workorder="WO061032195",
                **{"SC Order No/Track ID/CSRM No": "X-AOs3260805095527692074540_2"},
                Status="COMPLETE",
                Workzone="MTW",
                **{"Date Created": "2026-08-05 22:12:44", "Status Date": "2026-08-06 12:06:17"},
            ),
        ]

        report = build_bima_kpro_report(rows, [], report_date="06/08/2026", product="ALL")
        self.assertEqual(len(report["detail_records"]), 1)
        self.assertEqual(
            set(report["detail_records"][0]["related_work_orders"]),
            {"WO061032194", "WO061032195"},
        )

    def test_customer_prefers_bima_when_sources_match_by_sc_order(self):
        bima = [_row(WONUM="BIMA-1", SCORDERNO="SC-SHARED", CUSTOMER_NAME="NAMA PELANGGAN LENGKAP", CRM_ORDER_TYPE="CREATE", STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026")]
        kpro = [_row(WONUM="KPRO-9", SCORDERNO="SC-SHARED", CUSTOMER_NAME="N*** P********", CRMORDERTYPE="MODIFY", STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026")]
        report = build_bima_kpro_report(bima, kpro, report_date="13/07/2026", product="ALL")
        details = select_bima_kpro_detail_rows(report, metric="RE_HI")
        self.assertEqual(len(details), 1)
        self.assertEqual(details[0]["source"], "BIMA+KPRO")
        self.assertEqual(details[0]["customer"], "NAMA PELANGGAN LENGKAP")
        self.assertEqual(details[0]["crm_order_type"], "CREATE")
        self.assertEqual(build_bima_kpro_report(bima, kpro, report_date="13/07/2026", product="ALL", crm_order_type="MODIFY")["dashboard_totals"]["re_total"], 0)

    def test_crm_order_type_uses_kpro_when_bima_is_empty(self):
        rows = [_row(WONUM="KPRO-1", CRMORDERTYPE="MODIFY", STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026")]
        report = build_bima_kpro_report([], rows, report_date="13/07/2026", crm_order_type="MODIFY")
        self.assertEqual(report["dashboard_totals"]["re_total"], 1)
        self.assertIn("MODIFY", report["crm_order_type_options"])

    def test_canonical_id_uses_value_between_dash_and_underscore_for_any_prefix(self):
        bima = [_row(WONUM="BIMA-1", **{"SC Order No/Track ID/CSRM No": "DGPS123-PDAK4260102012594475657bd5ab0_6182"}, STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026")]
        kpro = [_row(WONUM="KPRO-9", SCORDERNO="OTHER-PDAK4260102012594475657bd5ab0_9999", STO="PLK", FINAL_STATUS="WORKFAIL", DATECREATED="13/07/2026")]
        report = build_bima_kpro_report(bima, kpro, report_date="13/07/2026", product="ALL")
        details = select_bima_kpro_detail_rows(report, metric="RE_HI")
        self.assertEqual(len(details), 1)
        self.assertEqual(details[0]["order_no"], "PDAK4260102012594475657BD5AB0")
        self.assertEqual(details[0]["final_status"], "STARTWORK")
        self.assertEqual(details[0]["source"], "BIMA+KPRO")

    def test_sc_order_is_flagged_as_indibiz_and_has_indibiz_saldo_only(self):
        rows = [
            _row(
                WONUM="SC-ORDER",
                SCORDERNO="DGPS123-SC4260727000001_9999",
                CRMORDERTYPE="CREATE",
                FINAL_STATUS="STARTWORK",
                PRODUCT="INDIHOME",
                STO="PLK",
                DATECREATED="27/07/2026",
            )
        ]
        indibiz_report = build_bima_kpro_report([], rows, report_date="27/07/2026", product="INDIBIZ")
        details = select_bima_kpro_detail_rows(indibiz_report, metric="RE_HI")
        self.assertEqual(indibiz_report["dashboard_totals"]["re_total"], 1)
        self.assertEqual(details[0]["product"], "INDIBIZ")
        self.assertEqual(details[0]["order_category"], "SC — INDIBIZ")
        self.assertEqual(details[0]["crm_order_type"], "CREATE")
        self.assertEqual(
            build_bima_kpro_report([], rows, report_date="27/07/2026", product="INDIHOME")["dashboard_totals"]["re_total"],
            0,
        )
        self.assertEqual(
            next(card for card in indibiz_report["dashboard_cards"] if card["title"] == "SALDO WO")["value"],
            1,
        )
        indihome_report = build_bima_kpro_report([], rows, report_date="27/07/2026", product="INDIHOME")
        self.assertEqual(next(card for card in indihome_report["dashboard_cards"] if card["title"] == "SALDO WO")["value"], 0)

    def test_dynamic_prefix_product_and_order_category_filters(self):
        rows = [
            _row(WONUM="AO-ORBIT", SCORDERNO="X-AO4260727000001_1", CRMORDERTYPE="CREATE", PRODUCT="ORBIT", STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="27/07/2026"),
            _row(WONUM="MO", SCORDERNO="X-MO4260727000002_1", CRMORDERTYPE="", PRODUCT="", STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="27/07/2026"),
            _row(WONUM="PDA", SCORDERNO="X-PDA4260727000003_1", CRMORDERTYPE="MIGRATE", PRODUCT="INDIHOME", STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="27/07/2026"),
            _row(WONUM="SC", SCORDERNO="X-SC4260727000004_1", CRMORDERTYPE="DISCONNECT", PRODUCT="", STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="27/07/2026"),
        ]
        report = build_bima_kpro_report([], rows, report_date="27/07/2026", product="ALL", transaction="ALL")
        self.assertEqual(report["product_options"], ["INDIBIZ", "INDIHOME", "ORBIT"])
        self.assertIn("AO — ORBIT CREATE", report["order_category_options"])
        self.assertIn("MO — INDIHOME MODIFY", report["order_category_options"])
        self.assertIn("PDA — INDIHOME MIGRATE", report["order_category_options"])
        self.assertIn("SC — INDIBIZ", report["order_category_options"])
        self.assertEqual(
            build_bima_kpro_report([], rows, report_date="27/07/2026", product="ALL", transaction="ALL", order_category="AO — ORBIT CREATE")["dashboard_totals"]["re_total"],
            1,
        )
        self.assertEqual(
            build_bima_kpro_report([], rows, report_date="27/07/2026", product="INDIBIZ", transaction="ALL", crm_order_type="DISCONNECT")["dashboard_totals"]["re_total"],
            1,
        )
        multi_report = build_bima_kpro_report(
            [],
            rows,
            report_date="27/07/2026",
            transaction=["ALL"],
            product=["ORBIT", "INDIBIZ"],
            crm_order_type=["CREATE", "DISCONNECT"],
            order_category=["AO — ORBIT CREATE", "SC — INDIBIZ"],
        )
        self.assertEqual(multi_report["dashboard_totals"]["re_total"], 2)
        self.assertEqual(multi_report["product"], ["INDIBIZ", "ORBIT"])

    def test_saldo_cards_breakdown_and_age_follow_filters_but_ignore_date(self):
        rows = [
            _row(WONUM="AO", SCORDERNO="X-AO4260728000001_1", TRANSAKSI="NEW SALES", CRMORDERTYPE="CREATE", PRODUCT="INDIHOME", STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="20/07/2026", TGL_MANJA="20/07/2026"),
            _row(WONUM="SC-ACTIVE", SCORDERNO="X-SC4260728000002_1", TRANSAKSI="NEW SALES", CRMORDERTYPE="CREATE", PRODUCT="", STO="KRI", FINAL_STATUS="STARTWORK", DATECREATED="20/07/2026", TGL_MANJA="26/07/2026"),
            _row(WONUM="SC-DONE", SCORDERNO="X-SC4260728000003_1", TRANSAKSI="NEW SALES", CRMORDERTYPE="CREATE", PRODUCT="", STO="KRI", FINAL_STATUS="COMPWORK", DATECREATED="28/07/2026", TGL_MANJA="26/07/2026"),
        ]
        report = build_bima_kpro_report(
            [],
            rows,
            report_date="28/07/2026",
            product="INDIBIZ",
            crm_order_type="CREATE",
            order_category="SC — INDIBIZ",
        )
        saldo_card = next(card for card in report["dashboard_cards"] if card["title"] == "SALDO WO")
        self.assertEqual(report["dashboard_totals"]["re_total"], 1)
        self.assertEqual(saldo_card["value"], 1)
        self.assertEqual([(part["sto"], part["value"]) for part in saldo_card["parts"]], [("KRI", 1)])
        self.assertEqual(report["saldo_mapping_audit"]["total"], 1)
        self.assertEqual(report["manja_age"], {"1-3 hari": 1, "4-7 hari": 0, ">7 hari": 0})
        self.assertEqual([row["work_order_no"] for row in select_bima_kpro_detail_rows(report, metric="SALDO_WO")], ["SC-ACTIVE"])

    def test_latest_bima_snapshot_wins_before_cross_source_merge(self):
        composite = "DGPS123-MOK4260101095555611717a80c0_1234"
        bima = [
            _row(WONUM="OLD", **{"SC Order No/Track ID/CSRM No": composite, "Date Modified": "13/07/2026 08:00"}, STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026"),
            _row(WONUM="NEW", **{"SC Order No/Track ID/CSRM No": composite, "Date Modified": "13/07/2026 10:00"}, STO="PLK", FINAL_STATUS="COMPWORK", DATECREATED="13/07/2026"),
        ]
        report = build_bima_kpro_report(bima, [], report_date="13/07/2026")
        details = select_bima_kpro_detail_rows(report, metric="PS_HI")
        self.assertEqual(len(details), 1)
        self.assertEqual(details[0]["work_order_no"], "NEW")
        self.assertEqual(report["dedupe_audit"]["bima_duplicates_removed"], 1)

    def test_month_can_only_be_fixed_after_manual_validation_has_no_active_status(self):
        bima = [
            _row(WONUM="DONE", SCORDERNO="X-AO1_1", FINAL_STATUS="COMPWORK", DATECREATED="13/01/2026"),
            _row(WONUM="REVIEW", SCORDERNO="X-MOK2_1", FINAL_STATUS="WORKFAIL", DATECREATED="14/01/2026"),
        ]
        snapshot = build_reporting_month_snapshot(bima, [], period_month=date(2026, 1, 1))
        self.assertFalse(snapshot["validation"]["eligible"])
        self.assertEqual(snapshot["validation"]["review_count"], 1)
        self.assertEqual(snapshot["validation"]["status_counts"], {"COMPWORK": 1, "WORKFAIL": 1})
        self.assertEqual(len(snapshot["rows"]), 2)

    def test_month_snapshot_is_eligible_when_all_orders_are_compwork(self):
        rows = [_row(WONUM="DONE", SCORDERNO="X-PDAK1_1", FINAL_STATUS="COMPWORK", DATECREATED="31/01/2026")]
        snapshot = build_reporting_month_snapshot(rows, [], period_month=date(2026, 1, 1))
        self.assertTrue(snapshot["validation"]["eligible"])
        self.assertEqual(snapshot["validation"]["row_counts"]["canonical"], 1)

    def test_saldo_wo_uses_kpro_product_and_is_not_bound_to_report_date(self):
        kpro = [
            _row(WONUM="SALDO", SCORDERNO="X-AO-SALDO_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", STO="PLK", DATECREATED="01/01/2026"),
            _row(WONUM="WRONG-PRODUCT", SCORDERNO="X-AO-WRONG_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="DATIN", STO="PLK", DATECREATED="01/01/2026"),
            _row(WONUM="WRONG-STATUS", SCORDERNO="X-AO-DONE_1", CRMORDERTYPE="CREATE", FINAL_STATUS="COMPWORK", PRODUCT="INDIHOME", STO="PLK", DATECREATED="01/01/2026"),
        ]
        report = build_bima_kpro_report([], kpro, report_date="15/07/2026")
        saldo_card = next(card for card in report["dashboard_cards"] if card["title"] == "SALDO WO")
        self.assertEqual(saldo_card["value"], 1)
        details = select_bima_kpro_detail_rows(report, metric="SALDO_WO")
        self.assertEqual([row["work_order_no"] for row in details], ["SALDO"])

    def test_saldo_wo_uses_bima_product_name_when_kpro_order_is_missing(self):
        bima = [
            _row(
                WONUM="BIMA-ONLY",
                **{
                    "SC Order No/Track ID/CSRM No": "X-AO-BIMA-ONLY_1",
                    "CRM Order Type": "CREATE",
                    "Product Name": "INDIHOME",
                    "Status": "STARTWORK",
                    "Workzone": "MTW",
                    "Date Created": "13/07/2026 09:00",
                },
            )
        ]
        report = build_bima_kpro_report(bima, [], report_date="15/07/2026")
        details = select_bima_kpro_detail_rows(report, metric="SALDO_WO")

        self.assertEqual(len(details), 1)
        self.assertEqual(details[0]["work_order_no"], "BIMA-ONLY")
        self.assertEqual(details[0]["source"], "BIMA")
        self.assertEqual(report["saldo_wo_records"][0]["effective_product"], "INDIHOME")

    def test_saldo_wo_infers_indihome_from_bima_fbb_ffm_owner_group_when_product_is_blank(self):
        bima = [
            _row(
                WONUM="BIMA-FBB-FFM",
                **{
                    "SC Order No/Track ID/CSRM No": "X-AO-BIMA-FBB-FFM_1",
                    "CRM Order Type": "CREATE",
                    "Product Name": "",
                    "Owner Group": "TIF FBB FFM DISTRICT PALANGKARAYA",
                    "Status": "STARTWORK",
                    "Workzone": "PLK",
                    "Date Created": "13/07/2026 09:00",
                },
            )
        ]

        report = build_bima_kpro_report(bima, [], report_date="15/07/2026")

        self.assertEqual(len(report["saldo_wo_records"]), 1)
        self.assertEqual(report["saldo_wo_records"][0]["effective_product"], "INDIHOME")
        self.assertTrue(report["saldo_wo_records"][0]["effective_product_inferred"])

    def test_saldo_wo_does_not_infer_blank_bima_product_for_unrelated_owner_group(self):
        bima = [
            _row(
                WONUM="BIMA-NON-FBB",
                **{
                    "SC Order No/Track ID/CSRM No": "X-AO-BIMA-NON-FBB_1",
                    "CRM Order Type": "CREATE",
                    "Product Name": "",
                    "Owner Group": "ENTERPRISE ASSURANCE",
                    "Status": "STARTWORK",
                    "Workzone": "PLK",
                },
            )
        ]

        report = build_bima_kpro_report(bima, [], report_date="15/07/2026")

        self.assertEqual(report["saldo_wo_records"], [])

    def test_saldo_wo_counts_managed_prefixes_and_excludes_unknown_prefix(self):
        prefixes = ["AOI", "AOS", "PDA", "MO", "DO", "SC"]
        kpro = [
            _row(
                WONUM=f"{prefix}-WO",
                SCORDERNO=f"X-{prefix}426072500000{index}_1",
                CRMORDERTYPE="CREATE",
                FINAL_STATUS="STARTWORK",
                PRODUCT="INDIHOME",
                STO="PLK",
            )
            for index, prefix in enumerate(prefixes, start=1)
        ]

        report = build_bima_kpro_report([], kpro, report_date="25/07/2026", transaction="ALL", product="ALL")

        self.assertEqual(
            [record["canonical_id"] for record in report["saldo_wo_records"]],
            ["AOI4260725000001", "AOS4260725000002", "PDA4260725000003", "MO4260725000004", "SC4260725000006"],
        )

    def test_manja_age_uses_all_cross_date_ao_saldo_orders_not_only_selected_date_re(self):
        kpro = [
            _row(
                WONUM="OLD-SALDO",
                SCORDERNO="X-AOI4260722000001_1",
                CRMORDERTYPE="CREATE",
                FINAL_STATUS="STARTWORK",
                PRODUCT="INDIHOME",
                STO="PLK",
                DATECREATED="01/07/2026",
                TGL_MANJA="22/07/2026",
            ),
            _row(
                WONUM="PDA-NOT-INDIHOME",
                SCORDERNO="X-PDA4260722000002_1",
                CRMORDERTYPE="CREATE",
                FINAL_STATUS="STARTWORK",
                PRODUCT="INDIHOME",
                STO="PLK",
                DATECREATED="25/07/2026",
                TGL_MANJA="10/07/2026",
            ),
            _row(
                WONUM="AO-NOT-SALDO",
                SCORDERNO="X-AOI4260722000003_1",
                CRMORDERTYPE="CREATE",
                FINAL_STATUS="COMPWORK",
                PRODUCT="INDIHOME",
                STO="PLK",
                DATECREATED="25/07/2026",
                TGL_MANJA="10/07/2026",
            ),
        ]

        report = build_bima_kpro_report([], kpro, report_date="25/07/2026")

        self.assertEqual(report["manja_age"], {"1-3 hari": 1, "4-7 hari": 0, ">7 hari": 1})
        self.assertEqual(
            len(select_bima_kpro_detail_rows(report, metric="SALDO_WO_AGE_1_3")),
            1,
        )
        self.assertEqual(
            len(select_bima_kpro_detail_rows(report, metric="SALDO_WO_AGE_4_7")),
            0,
        )
        self.assertEqual(
            len(select_bima_kpro_detail_rows(report, metric="SALDO_WO_AGE_GT_7")),
            1,
        )

    def test_explicit_newer_kpro_product_overrides_bima_owner_group_inference(self):
        sc_order = "X-AO-FBB-EXPLICIT-KPRO_1"
        bima = [{
            "imported_at": "13/07/2026 08:00",
            "raw_object": {
                "WONUM": "BIMA-FBB",
                "SC Order No/Track ID/CSRM No": sc_order,
                "CRM Order Type": "CREATE",
                "Product Name": "",
                "Owner Group": "TIF FBB FFM DISTRICT PALANGKARAYA",
                "Status": "STARTWORK",
                "Workzone": "PLK",
            },
        }]
        kpro = [{
            "imported_at": "13/07/2026 12:00",
            "raw_object": {
                "WONUM": "KPRO-ORBIT",
                "SCORDERNO": sc_order,
                "CRMORDERTYPE": "CREATE",
                "PRODUCT": "ORBIT",
                "FINAL_STATUS": "STARTWORK",
                "STO": "PLK",
            },
        }]

        report = build_bima_kpro_report(bima, kpro, report_date="15/07/2026")

        self.assertEqual(report["saldo_wo_records"], [])

    def test_saldo_wo_prefers_bima_product_when_bima_is_operational_authority(self):
        sc_order = "X-AO-SHARED-PRODUCT_1"
        bima = [
            {
                "imported_at": "13/07/2026 08:00",
                "raw_object": {
                    "WONUM": "BIMA",
                    "SC Order No/Track ID/CSRM No": sc_order,
                    "CRM Order Type": "CREATE",
                    "Product Name": "INDIHOME",
                    "Status": "STARTWORK",
                    "Workzone": "PLK",
                    "Date Created": "13/07/2026",
                },
            }
        ]
        kpro = [
            {
                "imported_at": "13/07/2026 12:00",
                "raw_object": {
                    "WONUM": "KPRO",
                    "SCORDERNO": sc_order,
                    "CRMORDERTYPE": "CREATE",
                    "PRODUCT": "ORBIT",
                    "FINAL_STATUS": "STARTWORK",
                    "STO": "PLK",
                    "DATECREATED": "13/07/2026",
                },
            }
        ]
        report = build_bima_kpro_report(bima, kpro, report_date="15/07/2026")

        details = select_bima_kpro_detail_rows(report, metric="SALDO_WO")
        self.assertEqual(len(details), 1)
        self.assertEqual(details[0]["product"], "INDIHOME")

    def test_import_time_does_not_override_bima_operational_status(self):
        sc_order = "X-AO-FRESH-KPRO_1"
        bima = {
            "imported_at": "13/07/2026 08:00",
            "raw_object": {
                "Workorder": "BIMA-WO",
                "SC Order No/Track ID/CSRM No": sc_order,
                "CRM Order Type": "CREATE",
                "Product Name": "INDIHOME",
                "Status": "STARTWORK",
                "Workzone": "PLK",
                "Customer Name": "PELANGGAN LENGKAP",
                "Date Created": "13/07/2026 07:00",
                "Date Modified": "13/07/2026 08:00",
            },
        }
        kpro = {
            "imported_at": "13/07/2026 12:00",
            "raw_object": {
                "WONUM": "KPRO-WO",
                "SCORDERNO": sc_order,
                "CRMORDERTYPE": "CREATE",
                "PRODUCT": "INDIHOME",
                "FINAL_STATUS": "COMPWORK",
                "STO": "PLK",
                "CUSTOMER_NAME": "P********",
                "DATECREATED": "13/07/2026 07:00",
                "DATE MODIFIED": "13/07/2026 11:30",
            },
        }

        report = build_bima_kpro_report([bima], [kpro], report_date="13/07/2026")
        ps_details = select_bima_kpro_detail_rows(report, metric="PS_HI")
        saldo_details = select_bima_kpro_detail_rows(report, metric="SALDO_WO")

        self.assertEqual(ps_details, [])
        self.assertEqual(len(saldo_details), 1)
        self.assertEqual(saldo_details[0]["final_status"], "STARTWORK")
        self.assertEqual(saldo_details[0]["customer"], "PELANGGAN LENGKAP")

    def test_newer_bima_snapshot_keeps_operational_authority_when_kpro_is_stale(self):
        sc_order = "X-AO-FRESH-BIMA_1"
        bima = {
            "imported_at": "13/07/2026 12:00",
            "raw_object": {
                "Workorder": "BIMA-WO",
                "SC Order No/Track ID/CSRM No": sc_order,
                "CRM Order Type": "CREATE",
                "Product Name": "INDIHOME",
                "Status": "STARTWORK",
                "Workzone": "KRI",
                "Date Created": "13/07/2026 11:00",
            },
        }
        kpro = {
            "imported_at": "13/07/2026 08:00",
            "raw_object": {
                "WONUM": "KPRO-WO",
                "SCORDERNO": sc_order,
                "CRMORDERTYPE": "CREATE",
                "PRODUCT": "INDIHOME",
                "FINAL_STATUS": "COMPWORK",
                "STO": "KRI",
                "DATECREATED": "13/07/2026 07:00",
                "DATE MODIFIED": "13/07/2026 07:30",
            },
        }

        report = build_bima_kpro_report([bima], [kpro], report_date="13/07/2026")
        saldo = select_bima_kpro_detail_rows(report, metric="SALDO_WO")

        self.assertEqual(len(saldo), 1)
        self.assertEqual(saldo[0]["final_status"], "STARTWORK")
        self.assertIn("BIMA terbaru", saldo[0]["source"])

    def test_kpro_only_order_remains_available_when_bima_has_no_snapshot(self):
        kpro = {
            "imported_at": "13/07/2026 12:00",
            "raw_object": {
                "WONUM": "KPRO-ONLY",
                "SCORDERNO": "X-AO-KPRO-ONLY_1",
                "CRMORDERTYPE": "CREATE",
                "PRODUCT": "INDIHOME",
                "FINAL_STATUS": "STARTWORK",
                "STO": "AMP",
                "DATECREATED": "13/07/2026 11:00",
            },
        }
        report = build_bima_kpro_report([], [kpro], report_date="13/07/2026")
        details = select_bima_kpro_detail_rows(report, metric="SALDO_WO")

        self.assertEqual(len(details), 1)
        self.assertTrue(details[0]["source"].startswith("KPRO"))

    def test_kpi_scope_only_changes_cards_and_keeps_branch_detail_rows(self):
        rows = [
            _row(WONUM="WO-PLK", SCORDERNO="X-AO-PLK_1", CRMORDERTYPE="CREATE", FINAL_STATUS="COMPWORK", PRODUCT="INDIHOME", STO="PLK", DATECREATED="15/07/2026", STATUSDATE="15/07/2026", NIK="PLK-1", TEKNISI="TEKNISI PLK"),
            _row(WONUM="WO-MTW", SCORDERNO="X-AO-MTW_1", CRMORDERTYPE="CREATE", FINAL_STATUS="COMPWORK", PRODUCT="INDIHOME", STO="MTW", DATECREATED="15/07/2026", STATUSDATE="15/07/2026", NIK="MTW-1", TEKNISI="TEKNISI MTW"),
            _row(WONUM="WO-SALDO-PLK", SCORDERNO="X-AO-SALDO-PLK_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", STO="PLK", DATECREATED="15/07/2026"),
            _row(WONUM="WO-SALDO-MTW", SCORDERNO="X-AO-SALDO-MTW_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", STO="MTW", DATECREATED="15/07/2026"),
        ]
        report = build_bima_kpro_report([], rows, report_date="15/07/2026", kpi_scope="SA PALANGKARAYA")
        cards = {card["title"]: card for card in report["dashboard_cards"]}

        self.assertEqual(report["kpi_scope"], "SA PALANGKARAYA")
        self.assertEqual(cards["PS HI"]["value"], 1)
        self.assertEqual(cards["SALDO WO"]["value"], 1)
        self.assertEqual(len(report["detail_records"]), 4)

    def test_manja_card_is_replaced_by_top_three_productivity_and_saldo_keeps_top_sto(self):
        kpro = [
            _row(WONUM=f"WO-{index}", SCORDERNO=f"X-AO-{index}_{index}", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", STO=sto, DATECREATED="01/01/2026")
            for index, sto in enumerate(["PLK", "PLK", "PYM", "KSO", "KSO", "KSO", "KKN"], start=1)
        ]
        report = build_bima_kpro_report([], kpro, report_date="15/07/2026")
        titles = [card["title"] for card in report["dashboard_cards"]]
        self.assertNotIn("MANJA", titles)
        top_card = next(card for card in report["dashboard_cards"] if card["title"] == "TOP 3 PRODUKTIVITAS TEKNISI")
        saldo_card = next(card for card in report["dashboard_cards"] if card["title"] == "SALDO WO")
        self.assertEqual(top_card["value"], 0)
        self.assertEqual([(part["sto"], part["value"]) for part in saldo_card["parts"]], [("KSO", 3), ("PLK", 2), ("PYM", 1)])
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="SALDO_WO", sto="KSO")), 3)

    def test_productivity_groups_compwork_by_nik_and_supports_drilldown(self):
        kpro = [
            _row(WONUM=f"WO-{index}", SCORDERNO=f"X-{prefix}{index}_{index}", CRMORDERTYPE=crm, FINAL_STATUS="COMPWORK", PRODUCT=product, STO="PLK", DATECREATED="28/07/2026", DATEMODIFIED="28/07/2026", NIK=nik, TEKNISI=name)
            for index, (prefix, crm, product, nik, name) in enumerate(
                [
                    ("AO", "CREATE", "INDIHOME", "111", "TEKNISI SATU"),
                    ("MO", "MODIFY", "INDIHOME", "111", "TEKNISI SATU"),
                    ("SC", "CREATE", "", "222", "TEKNISI DUA"),
                ],
                start=1,
            )
        ]
        report = build_bima_kpro_report([], kpro, report_date="28/07/2026", transaction="ALL", product="ALL")
        card = next(card for card in report["dashboard_cards"] if card["title"] == "TOP 3 PRODUKTIVITAS TEKNISI")
        self.assertEqual(card["value"], 3)
        self.assertEqual(card["parts"][0]["technician_nik"], "111")
        self.assertEqual(card["parts"][0]["value"], 2)
        details = select_bima_kpro_detail_rows(report, metric="TECHNICIAN_PRODUCTIVITY", technician_nik="111")
        self.assertEqual(len(details), 2)

    def test_saldo_wo_uses_endstated_branch_sto_and_area_mapping(self):
        kpro = [
            _row(WONUM="WO-1", SCORDERNO="X-AO1_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", STO="MTW", DATECREATED="01/01/2026"),
            _row(WONUM="WO-2", SCORDERNO="X-AO2_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", STO="MTW", DATECREATED="01/01/2026"),
            _row(WONUM="WO-3", SCORDERNO="X-AO3_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", STO="PLK", DATECREATED="01/01/2026"),
        ]
        mapping = [
            {"wonum": "WO-1", "sc_order": "X-AO1_1", "transaksi": "NEW SALES", "status": "STARTWORK", "sub_branch": "PALANGKARAYA", "service_area": "SA PALANGKARAYA", "sto2": "KRI", "area": "SAMBA DANUM"},
            {"wonum": "WO-2", "sc_order": "X-AO2_1", "transaksi": "NEW SALES", "status": "STARTWORK", "sub_branch": "PALANGKARAYA", "service_area": "SA PALANGKARAYA", "sto2": "KRI", "area": "KERENG PANGI"},
            {"wonum": "WO-3", "sc_order": "X-AO3_1", "transaksi": "NEW SALES", "status": "STARTWORK", "sub_branch": "BARITO KAPUAS", "service_area": "SA MUARA TEWEH", "sto2": "MTW", "area": "MUARA TEWEH"},
        ]
        report = build_bima_kpro_report([], kpro, kpro_mapping_rows=mapping, report_date="15/07/2026")
        saldo_card = next(card for card in report["dashboard_cards"] if card["title"] == "SALDO WO")
        self.assertEqual(saldo_card["value"], 3)
        self.assertEqual([(row["sto"], row["area"], row["total"]) for row in report["saldo_area_rows"]], [("KRI", "KERENG PANGI", 1), ("KRI", "SAMBA DANUM", 1), ("MTW", "MUARA TEWEH", 1)])
        self.assertEqual(
            [(section["service_area"], section["total"]) for section in report["saldo_area_sections"]],
            [("SA MUARA TEWEH", 1), ("SA PALANGKARAYA", 2)],
        )
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="SALDO_WO", sto="KRI", area="SAMBA DANUM")), 1)

    def test_saldo_wo_filter_uses_bima_values_first_when_sources_differ(self):
        sc_order = "X-AO-SAME_1"
        bima = [_row(WONUM="BIMA", **{"SC Order No/Track ID/CSRM No": sc_order, "CRM Order Type": "MODIFY"}, FINAL_STATUS="COMPWORK", PRODUCT="DATIN", STO="PLK", DATECREATED="01/01/2026")]
        kpro = [_row(WONUM="KPRO", SCORDERNO=sc_order, CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", STO="PLK", DATECREATED="01/01/2026")]
        mapping = [{"wonum": "KPRO", "sc_order": sc_order, "transaksi": "NEW SALES", "status": "STARTWORK", "sub_branch": "PALANGKARAYA", "service_area": "SA PALANGKARAYA", "sto2": "PLK", "area": "PALANGKARAYA"}]
        report = build_bima_kpro_report(bima, kpro, kpro_mapping_rows=mapping, report_date="15/07/2026")
        details = select_bima_kpro_detail_rows(report, metric="SALDO_WO")
        self.assertEqual(details, [])

    def test_saldo_wo_keeps_unmapped_order_and_derives_sto_from_odp(self):
        kpro = [_row(WONUM="LIVE-1", SCORDERNO="X-AO-LIVE_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", ODP_NAME="ODP-KRI-FBI/001", STO="", DATECREATED="15/07/2026")]
        report = build_bima_kpro_report([], kpro, kpro_mapping_rows=[], report_date="15/07/2026")
        details = select_bima_kpro_detail_rows(report, metric="SALDO_WO")
        self.assertEqual(len(details), 1)
        self.assertEqual(details[0]["sto"], "KRI")
        self.assertEqual(details[0]["area"], "KRI")
        self.assertEqual(details[0]["mapping_status"], "TERMAPPING_FALLBACK_STO")
        self.assertEqual(
            {key: report["saldo_mapping_audit"][key] for key in ("total", "mapped", "unmapped")},
            {"total": 1, "mapped": 1, "unmapped": 0},
        )

    def test_odc_master_maps_full_odp_with_port_suffix_for_all_metrics(self):
        kpro = [_row(WONUM="LIVE-2", SCORDERNO="X-AO-LIVE2_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", ODP_NAME="ODP-KRI-FB/013", STO="KRI", DATECREATED="15/07/2026")]
        mapping = [{"odp": "KRI-FB", "sto2": "KRI", "area": "SAMBA", "service_area": "SA PALANGKARAYA"}]
        report = build_bima_kpro_report([], kpro, kpro_mapping_rows=mapping, report_date="15/07/2026")
        saldo = select_bima_kpro_detail_rows(report, metric="SALDO_WO")
        re_hi = select_bima_kpro_detail_rows(report, metric="RE_HI")
        self.assertEqual(saldo[0]["area"], "SAMBA")
        self.assertEqual(re_hi[0]["area"], "SAMBA")
        self.assertEqual(report["saldo_mapping_audit"]["unmapped"], 0)

    def test_odc_master_with_placeholder_area_falls_back_to_valid_sto(self):
        kpro = [_row(WONUM="LIVE-3", SCORDERNO="X-AO-LIVE3_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", ODP_NAME="ODP-KSO-FC/017", STO="KSO", DATECREATED="15/07/2026")]
        mapping = [{"odp": "KSO-FC", "sto2": "KSO", "area": "-", "service_area": "SA PALANGKARAYA"}]
        report = build_bima_kpro_report([], kpro, kpro_mapping_rows=mapping, report_date="15/07/2026")
        saldo = select_bima_kpro_detail_rows(report, metric="SALDO_WO")
        re_hi = select_bima_kpro_detail_rows(report, metric="RE_HI")
        self.assertEqual(saldo[0]["area"], "KSO")
        self.assertEqual(re_hi[0]["area"], "KSO")
        self.assertEqual(saldo[0]["mapping_status"], "TERMAPPING_FALLBACK_STO")
        self.assertEqual(report["saldo_mapping_audit"]["unmapped"], 0)

    def test_pamasuka_area_tif_falls_back_to_sto(self):
        bima = [_row(
            WONUM="LIVE-PAMASUKA",
            STO="PLK",
            FINAL_STATUS="STARTWORK",
            PRODUCT="INDIHOME",
            CRMORDERTYPE="CREATE",
            SCORDERNO="X-AO-PAMASUKA_1",
            **{"Area TIF": "PAMASUKA"},
        )]

        report = build_bima_kpro_report(bima, [], kpro_mapping_rows=[], report_date="15/07/2026")
        saldo = select_bima_kpro_detail_rows(report, metric="SALDO_WO")

        self.assertEqual(saldo[0]["area"], "PLK")
        self.assertEqual(saldo[0]["mapping_status"], "TERMAPPING_FALLBACK_STO")

    def test_numbered_territory_area_falls_back_to_sto(self):
        bima = [_row(WONUM="LIVE-AREA4", STO="PLK", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", CRMORDERTYPE="CREATE", SCORDERNO="X-AO-AREA4_1", AREA="AREA 4")]

        report = build_bima_kpro_report(bima, [], kpro_mapping_rows=[], report_date="15/07/2026")
        saldo = select_bima_kpro_detail_rows(report, metric="SALDO_WO")

        self.assertEqual(saldo[0]["area"], "PLK")

    def test_saldo_wo_breakdown_counts_manja_and_filters_detail(self):
        kpro = [
            _row(WONUM="LATE", SCORDERNO="X-AO-LATE_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", STO="PLK", TGL_MANJA="14/07/2026"),
            _row(WONUM="TODAY", SCORDERNO="X-AO-TODAY_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", STO="PLK", TGL_MANJA="15/07/2026"),
            _row(WONUM="PLUS", SCORDERNO="X-AO-PLUS_1", CRMORDERTYPE="CREATE", FINAL_STATUS="STARTWORK", PRODUCT="INDIHOME", STO="PLK", TGL_MANJA="16/07/2026"),
        ]
        report = build_bima_kpro_report([], kpro, report_date="15/07/2026")
        audit = report["saldo_mapping_audit"]
        self.assertEqual((audit["manja_hminus"], audit["manja_hi"], audit["manja_plus"]), (1, 1, 1))
        details = select_bima_kpro_detail_rows(report, metric="SALDO_WO", manja="H-")
        self.assertEqual([row["work_order_no"] for row in details], ["LATE"])

    def test_kendala_wfm_exposes_kpro_suberror_and_technician_note(self):
        kpro = [_row(
            WONUM="FAIL-1", SCORDERNO="X-AO-FAIL_1", TRANSAKSI="NEW SALES", PRODUCT="INDIHOME",
            FINAL_STATUS="WORKFAIL", STO="PLK", DATECREATED="15/07/2026 10:00", STATUSDATE="15/07/2026 13:00",
            ERRORCODE="KENDALA TEKNIK", SUBERRORCODE="ODP PENUH", CATATAN_TEKNISI="Perlu tambah splitter",
        )]
        report = build_bima_kpro_report([], kpro, report_date="15/07/2026")
        self.assertEqual(len(report["kendala_rows"]), 1)
        row = report["kendala_rows"][0]
        self.assertEqual(row["canonical_id"], "AOFAIL")
        self.assertEqual(row["suberrorcode"], "ODP PENUH")
        self.assertEqual(row["catatan_teknisi"], "Perlu tambah splitter")
        detail = select_bima_kpro_detail_rows(report, metric="WFM")[0]
        self.assertEqual(detail["suberrorcode"], "ODP PENUH")
        self.assertEqual(detail["catatan_teknisi"], "Perlu tambah splitter")

    def test_wfm_hi_uses_status_date_not_date_created(self):
        kpro = [
            _row(
                WONUM="FAIL-TODAY", SCORDERNO="X-AO-FAIL-TODAY_1",
                TRANSAKSI="NEW SALES", PRODUCT="INDIHOME", CRMORDERTYPE="CREATE",
                FINAL_STATUS="WORKFAIL", STO="PLK",
                DATECREATED="07/08/2026 09:00", STATUSDATE="08/08/2026 10:30",
            ),
            _row(
                WONUM="FAIL-YESTERDAY", SCORDERNO="X-AO-FAIL-YESTERDAY_1",
                TRANSAKSI="NEW SALES", PRODUCT="INDIHOME", CRMORDERTYPE="CREATE",
                FINAL_STATUS="CANCLWORK", STO="KKN",
                DATECREATED="08/08/2026 08:00", STATUSDATE="07/08/2026 16:00",
            ),
        ]

        report = build_bima_kpro_report(
            [], kpro, report_date="08/08/2026", transaction="NEW SALES",
            product="INDIHOME", crm_order_type="CREATE",
        )

        self.assertEqual(report["dashboard_totals"]["wfm"], 1)
        self.assertEqual(len(report["kendala_rows"]), 1)
        detail = select_bima_kpro_detail_rows(report, metric="WFM")
        self.assertEqual([row["work_order_no"] for row in detail], ["FAIL-TODAY"])
        self.assertEqual(detail[0]["date_created"], "07/08/2026 09:00:00")

    def test_bima_wall_clock_created_time_and_blank_transaction_enter_daily_re(self):
        bima = [{
            "integration": "WFM",
            "raw_object": {
                "Workorder": "WO-BIMA-ONLY-UTC",
                "SC Order No/Track ID/CSRM No": "X-AOI42608061234567890_1",
                "CRM Order Type": "CREATE",
                "Product Name": "",
                "Owner Group": "TIF FBB FFM DISTRICT PALANGKARAYA",
                "Status": "STARTWORK",
                "Workzone": "PLK",
                "Date Created": "2026-08-07 08:05:00",
            },
            "imported_at": "2026-08-07 12:00:00",
        }]

        report = build_bima_kpro_report(
            bima,
            [],
            report_date="07/08/2026",
            transaction="NEW SALES",
            product="INDIHOME",
            crm_order_type="CREATE",
            order_category="AO — INDIHOME CREATE",
        )

        self.assertEqual(report["dashboard_totals"]["re_total"], 1)
        detail = select_bima_kpro_detail_rows(report, metric="RE_HI")[0]
        self.assertTrue(detail["source"].startswith("BIMA"))
        self.assertEqual(detail["date_created"], "07/08/2026 08:05:00")
        self.assertEqual(detail["transaction"], "NEW SALES")

    def test_bima_wall_clock_re_uses_operational_time_buckets_without_utc_shift(self):
        bima = []
        for suffix, created_at in (
            ("01", "2026-08-07 07:52:00"),
            ("02", "2026-08-07 10:20:00"),
            ("03", "2026-08-07 15:28:00"),
        ):
            bima.append({
                "integration": "WFM",
                "raw_object": {
                    "Workorder": f"WO-{suffix}",
                    "SC Order No/Track ID/CSRM No": f"X-AOI426080700000000000{suffix}_1",
                    "CRM Order Type": "CREATE",
                    "Product Name": "INDIHOME",
                    "Status": "STARTWORK",
                    "Workzone": "PLK",
                    "Date Created": created_at,
                },
            })

        report = build_bima_kpro_report(
            bima,
            [],
            report_date="07/08/2026",
            transaction="NEW SALES",
            product="INDIHOME",
            crm_order_type="CREATE",
        )

        self.assertEqual(report["dashboard_totals"]["re_total"], 3)
        self.assertEqual(report["dashboard_totals"]["re_pagi"], 1)
        self.assertEqual(report["dashboard_totals"]["re_siang"], 1)
        self.assertEqual(report["dashboard_totals"]["re_sore"], 1)
        self.assertEqual(report["dashboard_totals"]["re_dini_hari"], 0)


if __name__ == "__main__":
    unittest.main()
