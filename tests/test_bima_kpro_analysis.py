from datetime import date
import unittest

from bima_kpro_analysis import build_bima_kpro_report, select_bima_kpro_detail_rows


def _row(**raw):
    return {"raw_object": raw}


class DailyReportTests(unittest.TestCase):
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
            # Same order as BIMA: KPRO final status and TGL_MANJA must win, but
            # the order must still be counted only once.
            _row(
                WONUM="WO-1",
                FINAL_STATUS="INSTCOMP",
                STO="PLK",
                DATECREATED="13/07/2026 08:00",
                TGL_MANJA="15/07/2026",
            ),
            _row(WONUM="WO-3", FINAL_STATUS="WORKFAIL", STO="MTW", DATECREATED="13/07/2026 10:00", TGL_MANJA="10/07/2026"),
            _row(WONUM="WO-4", FINAL_STATUS="CANCLWORK", STO="AMP", DATECREATED="13/07/2026 12:00", TGL_MANJA="05/07/2026"),
            _row(WONUM="WO-5", FINAL_STATUS="ACTCOMP", STO="MTW", DATECREATED="13/07/2026 13:00", TGL_MANJA="16/07/2026"),
        ]

        report = build_bima_kpro_report(bima, kpro, report_date=date(2026, 7, 13))
        totals = report["dashboard_totals"]

        self.assertEqual(totals["re_total"], 5)
        self.assertEqual(totals["ps"], 1)
        self.assertEqual(totals["wfm"], 2)
        self.assertEqual(totals["potensi_total"], 2)
        self.assertEqual(totals["estimasi"], 3)
        self.assertAlmostEqual(totals["ps_re_pct"], 20.0)
        self.assertAlmostEqual(totals["estimasi_pct"], 60.0)

        self.assertEqual(totals["manja_hminus"], 2)
        self.assertEqual(totals["manja_hi"], 1)
        self.assertEqual(totals["manja_plusplus"], 1)
        self.assertEqual(totals["manja_plusplusplus"], 1)
        self.assertEqual(report["manja_age"], {"1-3 hari": 1, "4-7 hari": 0, ">7 hari": 1})

        labels = [row["label"] for row in report["dashboard_rows"]]
        self.assertIn("SA PALANGKARAYA", labels)
        self.assertIn("TOTAL SA PALANGKARAYA", labels)
        self.assertIn("SA MUARA TEWEH", labels)
        self.assertIn("TOTAL SA MUARA TEWEH", labels)
        self.assertEqual(labels[-1], "BRANCH PALANGKARAYA")

        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="RE_HI")), 5)
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="WFM")), 2)
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="POTENSI")), 2)
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="PS_HI")), 1)
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="ESTIMASI")), 3)
        self.assertEqual(len(select_bima_kpro_detail_rows(report, metric="RE_HI", sto="PLK")), 1)

    def test_all_filters_do_not_exclude_real_values(self):
        rows = [_row(WONUM="WO-1", TRANSAKSI="NEW SALES", PRODUCT="INDIHOME", FINAL_STATUS="STARTWORK", STO="PLK", DATECREATED="13/07/2026")]
        report = build_bima_kpro_report(rows, [], report_date="13/07/2026", transaction="ALL", product="ALL")
        self.assertEqual(report["dashboard_totals"]["re_total"], 1)

    def test_rows_without_order_number_are_not_collapsed(self):
        rows = [
            _row(FINAL_STATUS="STARTWORK", STO="PLK", DATECREATED="13/07/2026"),
            _row(FINAL_STATUS="STARTWORK", STO="PLK", DATECREATED="13/07/2026"),
        ]
        report = build_bima_kpro_report(rows, [], report_date="13/07/2026")
        self.assertEqual(report["dashboard_totals"]["re_total"], 2)

    def test_customer_prefers_bima_when_sources_match_by_sc_order(self):
        bima = [_row(WONUM="BIMA-1", SCORDERNO="SC-SHARED", CUSTOMER_NAME="NAMA PELANGGAN LENGKAP", CRM_ORDER_TYPE="CREATE", STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026")]
        kpro = [_row(WONUM="KPRO-9", SCORDERNO="SC-SHARED", CUSTOMER_NAME="N*** P********", CRMORDERTYPE="MODIFY", STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026")]
        report = build_bima_kpro_report(bima, kpro, report_date="13/07/2026")
        details = select_bima_kpro_detail_rows(report, metric="RE_HI")
        self.assertEqual(len(details), 1)
        self.assertEqual(details[0]["source"], "BIMA+KPRO")
        self.assertEqual(details[0]["customer"], "NAMA PELANGGAN LENGKAP")
        self.assertEqual(details[0]["crm_order_type"], "CREATE")
        self.assertEqual(build_bima_kpro_report(bima, kpro, report_date="13/07/2026", crm_order_type="MODIFY")["dashboard_totals"]["re_total"], 0)

    def test_crm_order_type_uses_kpro_when_bima_is_empty(self):
        rows = [_row(WONUM="KPRO-1", CRMORDERTYPE="MODIFY", STO="PLK", FINAL_STATUS="STARTWORK", DATECREATED="13/07/2026")]
        report = build_bima_kpro_report([], rows, report_date="13/07/2026", crm_order_type="MODIFY")
        self.assertEqual(report["dashboard_totals"]["re_total"], 1)
        self.assertIn("MODIFY", report["crm_order_type_options"])


if __name__ == "__main__":
    unittest.main()
