import pytest

import bot
from gita.assistant import agent, provider
from gita.shared.service_areas import ALL_STO, SERVICE_AREAS, resolve_scope
from gita.work_orders import capacity
from scripts import uji_tanya_ai as trial

PALANGKARAYA = frozenset(SERVICE_AREAS["SA PALANGKARAYA"])


@pytest.fixture
def ask():
    with trial.synthetic_tools() as tools:
        registry = {tool.name: tool for tool in tools}
        yield lambda name, **arguments: agent.execute_tool(registry[name], arguments)


@pytest.mark.parametrize(("text", "codes"), [
    ("SA PALANGKARAYA", PALANGKARAYA),
    ("sa palangka raya", PALANGKARAYA),
    ("SA Muara Teweh", frozenset(SERVICE_AREAS["SA MUARA TEWEH"])),
    ("Branch Palangkaraya", ALL_STO),
    ("SA Palangkaraya dan SA Muara Teweh", ALL_STO),
    ("SEMUA", ALL_STO),
    ("-", ALL_STO),
    ("plk, pym", frozenset({"PLK", "PYM"})),
    ("PLK (Palangkaraya)", frozenset({"PLK"})),
])
def test_scope_understands_area_names_and_codes(text, codes):
    assert resolve_scope(text).codes == codes


@pytest.mark.parametrize("text", ["XYZ", "PLK, XYZ", "SA", "Pangkalan Bun"])
def test_unknown_scope_is_rejected_instead_of_counted_as_zero(ask, text):
    assert resolve_scope(text) is None
    assert "Wilayah tidak dikenal" in ask("daftar_order", jenis="semua_aktif", sto=text)
    assert "Wilayah tidak dikenal" in ask("kapasitas_order", wilayah=text, jenis="INDIHOME", grup="-")


def test_capacity_counts_only_the_right_team_and_area(ask):
    text = ask("kapasitas_order", wilayah="SA PALANGKARAYA", jenis="INDIHOME", grup="-")
    assert "SA PALANGKARAYA: KESIMPULAN KURANG 7 order." in text
    assert "7 teknisi PROVISIONING masuk dan sudah 3 PS hari ini. Sisa kapasitas 18, order INDIHOME perlu dikerjakan 25." in text
    assert "1 terkendala, 1 selesai menunggu PS" in text
    assert "memegang 2 order jenis lain" in text
    assert "1 teknisi PROVISIONING belum ada status absen" in text
    assert "Urutan kekurangan per STO: PLK + PYM 4, KRI 3, KKN 1." in text
    assert "MUARA TEWEH" not in text


def test_shared_technician_is_counted_once(ask):
    text = ask("kapasitas_order", wilayah="SA PALANGKARAYA", jenis="INDIHOME", grup="-")
    assert "- PLK + PYM: 4 teknisi masuk, sisa kapasitas 10, perlu dikerjakan 14" in text
    assert sum(int(line.split(": ")[1].split()[0]) for line in text.splitlines() if line.startswith("- ")) == 7


@pytest.mark.parametrize("sto", ["PLK", "PYM"])
def test_asking_one_sto_gives_the_same_result_as_the_whole_area(ask, sto):
    whole = ask("kapasitas_order", wilayah="SA PALANGKARAYA", jenis="INDIHOME", grup="-")
    single = ask("kapasitas_order", wilayah=sto, jenis="INDIHOME", grup="-")
    rows = [line for line in single.splitlines() if line.startswith("- ")]
    assert len(rows) == 1 and rows[0] in whole
    assert "SA PALANGKARAYA: KESIMPULAN KURANG 4 order." in single


def test_branch_keeps_each_service_area_separate(ask):
    text = ask("kapasitas_order", wilayah="SEMUA", jenis="INDIHOME", grup="B2C")
    assert "dikerjakan grup PROVISIONING" in text
    assert "SA PALANGKARAYA: KESIMPULAN KURANG 7 order." in text
    assert "SA MUARA TEWEH: KESIMPULAN KURANG 2 order." in text


def test_total_enough_still_reports_the_short_sto(ask):
    text = ask("kapasitas_order", wilayah="KSO, KKN", jenis="INDIHOME", grup="-")
    assert "CUKUP secara total hanya bila teknisi pindah STO." in text
    assert "Urutan kekurangan per STO: KKN 1." in text


def test_group_is_asked_when_no_rule_exists(ask):
    assert "belum ditetapkan" in ask("kapasitas_order", wilayah="PLK", jenis="MO", grup="-")
    assert "dikerjakan grup PROVISIONING" in ask("kapasitas_order", wilayah="PLK", jenis="MO", grup="provisioning")
    assert "Grup tidak dikenal" in ask("kapasitas_order", wilayah="PLK", jenis="MO", grup="SATPAM")
    assert "Jenis order tidak dikenal" in ask("kapasitas_order", wilayah="PLK", jenis="LAIN", grup="-")


def test_attendance_per_sto_matches_the_total(ask):
    text = ask("hadir_per_sto", wilayah="SA PALANGKARAYA", grup="SEMUA")
    assert "16 dari 18 teknisi" in text
    assert "- KRI: 6 masuk (B2C 4, PROVISIONING 2)" in text
    assert "- KKN: 0 masuk" in text
    assert sum(int(line.split(": ")[1].split()[0]) for line in text.splitlines() if line.startswith("- ")) == 16


def test_summary_separates_areas_and_explains_finished_orders(ask):
    text = ask("ringkasan_order")
    assert "PS hari ini: 11 order sudah selesai, semua jenis (INDIHOME 10, MO 1)" in text
    assert "SA PALANGKARAYA: saldo 36 (INDIHOME 27, MO 9), belum dibagi 22, PS hari ini 3 (INDIHOME 2, MO 1)" in text
    assert "- PLK: saldo 21 (INDIHOME 12, MO 9), PS hari ini 2 (INDIHOME 2)" in text
    assert "- KSO: saldo 2 (INDIHOME 2), PS hari ini 0 (tidak ada)" in text
    assert "SA MUARA TEWEH: saldo 5 (INDIHOME 5), belum dibagi 0, PS hari ini 8 (INDIHOME 8)" in text


def test_no_person_is_named_in_capacity_and_attendance(ask):
    text = ask("kapasitas_order", wilayah="SEMUA", jenis="INDIHOME", grup="-") + ask("hadir_per_sto", wilayah="SEMUA", grup="SEMUA")
    assert "90000" not in text and "TEKNISI 0" not in text


def technician_record(nik, sto, job="TEKNISI_PROVISIONING", area="PALANGKARAYA"):
    return {"nik": nik, "full_name": f"ORANG {nik}", "sto": sto, "job_id_real": job, "service_area": area, "active": True}


def test_branch_attendance_reads_both_areas(monkeypatch):
    records = [technician_record("1001", "PLK, PYM"), technician_record("1002", "MTW", area="SA MUARA TEWEH"),
               technician_record("1003", "KRI", job="RESIGN"), technician_record("1004", "XXX", area="SA LAIN")]
    monkeypatch.setattr(bot, "db_read_available", lambda: True)
    monkeypatch.setattr(bot.postgres_store, "fetch_active_technicians", lambda: records)
    monkeypatch.setattr(bot.postgres_store, "fetch_tactical_status_for_date", lambda day: [{"nik": "1001"}])
    monkeypatch.setattr(bot.postgres_store, "tactical_row_status_category", lambda row, day: "MASUK")
    technicians = bot.load_branch_attendance()
    assert [(item.nik, item.group, item.status) for item in technicians] == [
        ("1001", "PROVISIONING", "MASUK"), ("1002", "PROVISIONING", "BELUM ADA STATUS")]
    assert technicians[0].codes == {"PLK", "PYM"}


def test_unreadable_attendance_is_not_reported_as_zero(monkeypatch):
    monkeypatch.setattr(bot, "db_read_available", lambda: False)
    tool = capacity.build_capacity_tools(bot.load_branch_attendance)[0]
    assert agent.execute_tool(tool, {"wilayah": "SEMUA", "jenis": "INDIHOME", "grup": "-"}) == "Data tidak dapat dibaca saat ini."


def test_sto_members_accept_several_codes_and_area_names(monkeypatch):
    records = [{"_display_nama": name, "sto": sto} for name, sto in
               (("SATU", "PLK"), ("DUA", "PYM"), ("TIGA", "PLK/PYM"), ("EMPAT", "MTW"), ("LIMA", "LUAR"))]
    monkeypatch.setattr(bot, "get_teknisi_master_records", lambda: records)
    monkeypatch.setattr(bot, "get_teknisi_profile", lambda name: {"real_job": "-"})
    assert "Total teknisi: 3" in bot.build_ai_sto_members_message("PLK, PYM")
    assert "Total teknisi: 3" in bot.build_ai_sto_members_message("SA Palangkaraya")
    assert "Total teknisi: 1" in bot.build_ai_sto_members_message("luar")
    assert "Tidak ada teknisi" in bot.build_ai_sto_members_message("XYZ")


def test_local_model_knows_the_area_but_cloud_provider_does_not_receive_it():
    instructions = provider.get_ai_agent_instructions()
    assert "SA PALANGKARAYA terdiri dari 5 STO: KKN, KRI, KSO, PLK, PYM." in instructions
    assert "SA MUARA TEWEH terdiri dari 7 STO" in instructions
    assert "bukan target" in instructions
    assert "MTW" not in provider.get_ai_system_instructions()


def test_trial_rejects_the_answers_that_were_wrong():
    wrong = {
        0: "Total Teknisi Masuk: 57 orang. Saldo 51 order. Ya, tim sangat sanggup.",
        1: "Data absen tidak memisahkan per STO, jadi kita asumsikan tersebar.",
        2: "PLK, MTW (Muara Teweh), dan PYM (Pangkalan Bun).",
        3: "Maaf, saya tidak memiliki akses ke struktur organisasi internal. Silakan berikan daftar STO.",
        5: "Hari ini ada 13 PS yang harus dikerjakan.",
    }
    for number, answer in wrong.items():
        assert trial.find_problems(trial.QUESTIONS[number], answer)
    good = "SA Palangkaraya kurang 7 order. Sisa kapasitas 18, order IndiHome perlu dikerjakan 25."
    assert trial.find_problems(trial.QUESTIONS[0], good) == []
