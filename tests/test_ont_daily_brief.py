import pytest

from ont_mission.daily_brief import format_brief, parse_brief


def sheet_rows():
    return [
        ['Ringkasan penggantian ONT'],
        ['● DATA TACTICAL 26 DEC 17:28 WIB  •  QA ✓ VALID'],
        ['Area', 'Palangkaraya'],
        ['Jika laju tetap, selesai 19 Feb 2029 <lewat batas>'],
        [],
        ['Laju dan kebutuhan'],
        ['Berhasil per hari, 7 hari', '11.3', '12% dari kebutuhan'],
        ['Kebutuhan per hari', '94'],
        ['Perkiraan selesai', '19 Feb 2029'],
        ['Batas program', '31 Mar 2027'],
        ['Sudah berhasil', '404', '4.4%'],
        ['Belum berhasil', '8,860'],
        [],
        ['Tindakan hari ini', 'Jumlah', '', '', '', 'STO terberat', 'Belum ditangani', 'Berhasil', '% berhasil', 'Butuh per hari'],
        ['ONT mati (LOS), WO masih aktif', '37', 'Buka', '', '', 'PLK', '5,792', '294', '4.8%', '62'],
        ['Jadwal terlewat', '0', 'Buka', '', '', 'PYM', '1,289', '84', '6.0%', '14'],
        ['Perlu ditelepon ulang', '301', 'Buka', '', '', 'KKN', '809', '7', '0.8%', '9'],
        ['Kendala belum ditindaklanjuti', '152', 'Buka', '', '', 'KSO', '505', '9', '1.7%', '6'],
        ['Tanggal berhasil memakai tanggal aktivitas terakhir WO.'],
    ]


def brief(rows):
    return format_brief(parse_brief(rows), '27 Dec 2026 07:00 WIB')


def test_brief_shows_area_figures_actions_and_three_stos():
    text = brief(sheet_rows())

    assert 'Area: Palangkaraya' in text
    assert 'DATA TACTICAL 26 DEC 17:28 WIB' in text
    assert '<b>Sisa WO:</b> 8,860' in text
    assert '<b>Laju 7 hari:</b> 11.3 (12% dari kebutuhan)' in text
    assert '• PLK: 5,792 belum ditangani, 4.8% berhasil' in text
    assert 'KKN' in text and 'KSO' not in text
    assert '• Perlu ditelepon ulang: 301' in text
    assert 'Jadwal terlewat' not in text and 'Tanggal berhasil' not in text


def test_brief_follows_labels_when_rows_move():
    rows = sheet_rows()
    rows.insert(5, ['Baris baru'])

    assert brief(rows) == brief(sheet_rows())


def test_brief_escapes_sheet_text_for_telegram_html():
    text = brief(sheet_rows())

    assert '&lt;lewat batas&gt;' in text
    assert '<lewat batas>' not in text


@pytest.mark.parametrize('label', ['Area', 'Belum berhasil', 'Tindakan hari ini'])
def test_changed_layout_is_reported_instead_of_wrong_numbers(label):
    rows = [row for row in sheet_rows() if not row or row[0] != label]

    with pytest.raises(ValueError, match='ONT_BRIEF_LAYOUT_CHANGED'):
        parse_brief(rows)
