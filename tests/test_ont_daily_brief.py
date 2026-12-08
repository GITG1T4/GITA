from ont_mission.daily_brief import format_brief


def sample_values():
    return {
        'verdict': '✓  DATA VALID — angka dashboard boleh dipakai untuk keputusan',
        'tiles': [
            ['16,028', '', '', '7.1 /hari', '', '', '365', '', '', 'JAN 2033'],
            [],
            ['dari 16,536 WO', '', '', 'target 142/hari', '', '', 'teknisi 7 • sistem ACS 358', '', '', '✗ lewat batas <31 Mar 2027>'],
        ],
        'sto_table': [
            ['KSO', 'Palangkaraya', '524', '513', '0', '0.0', '4.6', '0%', '3', '1', '● TERTINGGAL', 'Jadwalkan 1 pelanggan berminat'],
            ['TML', 'Muara Teweh', '1,012', '1,001', '1', '0.1', '8.9', '2%', '2', '1', '● TERTINGGAL', 'Jadwalkan 1 pelanggan berminat'],
            ['MTW', 'Muara Teweh', '2,031', '1,989', '2', '0.3', '17.6', '2%', '3', '2', '● TERTINGGAL', 'Jadwalkan 2 pelanggan berminat'],
            ['KKN', 'Palangkaraya', '832', '819', '2', '0.3', '7.3', '4%', '7', '0', '● TERTINGGAL', 'Selesaikan 7 WO kendala'],
        ],
        'actions': [
            ['1', 'Jadwalkan 18 pelanggan BERMINAT', '', '', '', '', '', '', 'TL', '', 'Buka ALOKASI TL →'],
            ['2', '', '', '', '', '', '', '', '', '', ''],
        ],
    }


def test_brief_lists_kpis_three_lagging_stos_and_filled_actions():
    text = format_brief(sample_values(), '09 Dec 2026 07:00 WIB')

    assert '<b>Sisa backlog:</b> 16,028 — dari 16,536 WO' in text
    assert '<b>Proyeksi selesai:</b> JAN 2033' in text
    assert '• KSO: 0% dari target — Jadwalkan 1 pelanggan berminat' in text
    assert 'MTW' in text and 'KKN' not in text
    assert '1. Jadwalkan 18 pelanggan BERMINAT <i>(TL)</i>' in text
    assert '\n2. ' not in text


def test_brief_escapes_sheet_text_for_telegram_html():
    text = format_brief(sample_values(), '09 Dec 2026 07:00 WIB')

    assert '&lt;31 Mar 2027&gt;' in text
    assert '<31 Mar 2027>' not in text


def test_brief_survives_empty_sheet_blocks():
    text = format_brief({'verdict': '', 'tiles': [], 'sto_table': [], 'actions': []}, 'now')

    assert 'STO paling tertinggal' not in text
    assert 'Aksi hari ini' not in text
