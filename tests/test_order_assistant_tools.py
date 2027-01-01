import unittest
from datetime import datetime, timedelta
from unittest import mock

from gita.assistant.agent import execute_tool
from gita.shared.timezone import LOCAL_TIMEZONE
from gita.work_orders import assistant_tools as tools


def make_order(number, status="UNASSIGNED", sto="PLK", days=0, **extra):
    order = {
        "canonical_order_id": number, "order_code": f"AO-TEST{number:04d}", "sto2": sto, "assignment_status": status,
        "service_area": "SA PALANGKARAYA", "product": "INDIHOME", "order_prefix": "AO", "kpro_status": "STARTWORK",
        "booking_date": datetime.now(LOCAL_TIMEZONE).replace(tzinfo=None) + timedelta(days=days),
        "customer_name": "PELANGGAN RAHASIA", "contact_phone": "08000000000", "customer_address": "ALAMAT RAHASIA",
        "latest_update": "CATATAN RAHASIA",
    }
    return {**order, **extra}


ACTIVE = [
    make_order(1, days=-2), make_order(2, days=3, sto="PYM"),
    make_order(3, "PROGRESS", main_technician_name="TEKNISI SATU", main_technician_nik="T1", priority="URGENT"),
    make_order(4, "BLOCKED", main_technician_name="TEKNISI SATU", main_technician_nik="T1"),
    make_order(5, "AHR_DONE", main_technician_name="TEKNISI DUA", main_technician_nik="T2"),
]
COMPLETED = [
    make_order(6, "PS", canonical_technician_name="TEKNISI DUA", canonical_technician_nik="T2", kpro_status="COMPWORK"),
    make_order(7, "PS", service_area="SA LAIN", kpro_status="COMPWORK"),
]


class OrderAssistantToolsTest(unittest.TestCase):
    def setUp(self):
        tools.snapshot_cache.update(expires_at=0.0, day=None, rows=[])
        self.active, self.completed = list(ACTIVE), list(COMPLETED)
        patcher = mock.patch.object(tools.postgres_store, "fetch_work_orders", side_effect=self.fetch)
        self.fetch_mock = patcher.start()
        self.addCleanup(patcher.stop)
        self.tools = {tool.name: tool for tool in tools.build_order_tools()}

    def fetch(self, **filters):
        return {"rows": [dict(row) for row in (self.completed if filters.get("date_basis") == "PS" else self.active)]}

    def ask(self, name, **arguments):
        return execute_tool(self.tools[name], arguments)

    def test_summary_counts_and_cache(self):
        text = self.ask("ringkasan_order")
        for expected in ("Saldo order aktif: 5", "Belum dibagi: 2", "berjalan: 2 (termasuk selesai menunggu PS: 1)", "Terkendala: 1",
                         "Mendesak: 1", "sudah lewat: 1", "PS hari ini: 1", "PLK 4 (belum dibagi 1), PYM 1 (belum dibagi 1)", "INDIHOME 5"):
            self.assertIn(expected, text)
        self.ask("ringkasan_order")
        self.assertEqual(self.fetch_mock.call_count, 2)

    def test_list_filters_by_kind_and_sto(self):
        text = self.ask("daftar_order", jenis="belum dibagi", sto="plk")
        self.assertIn("1 order", text)
        self.assertIn("lewat 2 hari", text)
        self.assertNotIn("AO-TEST0002", text)
        self.assertIn("MENDESAK", self.ask("daftar_order", jenis="mendesak", sto="SEMUA"))
        self.assertIn("Pilihan", self.ask("daftar_order", jenis="apa saja", sto="SEMUA"))

    def test_long_list_states_what_is_left_out(self):
        self.active, self.completed = [make_order(number) for number in range(1, 41)], []
        text = self.ask("daftar_order", jenis="belum_dibagi", sto="SEMUA")
        self.assertIn("40 order", text)
        self.assertIn("Hanya 15 order pertama", text)
        self.assertEqual(text.count("AO-TEST"), 15)

    def test_technician_load(self):
        self.assertIn("TEKNISI SATU: 2 order aktif, 1 terkendala, 0 PS", self.ask("beban_teknisi", nama="satu"))
        self.assertIn("TEKNISI DUA: 1 order aktif, 0 terkendala, 1 PS", self.ask("beban_teknisi", nama="SEMUA"))
        self.assertIn("Tidak ada order", self.ask("beban_teknisi", nama="TIDAK ADA"))

    def test_search_accepts_order_numbers_only(self):
        self.assertIn("Ditemukan 1 order", self.ask("cari_order", nomor="ao-test0003"))
        self.assertIn("tidak ada", self.ask("cari_order", nomor="AO-TEST9999"))
        for value in ("PELANGGAN RAHASIA", "%", "RAHASIA"):
            self.assertIn("tidak valid", self.ask("cari_order", nomor=value))

    def test_customer_data_never_leaves_the_tools(self):
        results = [self.ask("ringkasan_order"), self.ask("beban_teknisi", nama="SEMUA"), self.ask("cari_order", nomor="AO-TEST")]
        results += [self.ask("daftar_order", jenis=kind, sto="SEMUA") for kind in tools.ORDER_LISTS]
        combined = "\n".join(results) + repr(tools.snapshot_cache["rows"])
        self.assertNotIn("RAHASIA", combined)
        self.assertNotIn("08000000000", combined)

    def test_order_tools_are_off_by_default(self):
        import bot
        default_names = {tool.name for tool in bot.build_ai_tools()}
        self.assertFalse(default_names & set(self.tools))
        self.assertTrue(set(self.tools) <= {tool.name for tool in bot.build_ai_tools(True)})


if __name__ == "__main__":
    unittest.main()
