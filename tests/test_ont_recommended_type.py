import pytest

from ont_mission import technician_bot
from ont_mission.technician_bot import order_block, read_open_orders, recommended_ont

HEADER = [''] * 17 + ['Paket Mbps']


def branch_row(key, speed=None, status='open'):
    row = [key, 'Palangkaraya', 'PLK', status] + [''] * 13
    return row + ([speed] if speed is not None else [])


def read(monkeypatch, header, rows, snapshot=(), required=(), **options):
    class Book:
        def values_batch_get(self, ranges, params):
            blocks = ([header, *rows], list(snapshot), [[key] for key, _ in required], [[kind] if kind else [] for _, kind in required])
            assert len(ranges) == len(blocks)
            return {'valueRanges': [{'values': block} for block in blocks]}

    class Client:
        def set_timeout(self, seconds):
            pass

        def open_by_key(self, key):
            return Book()

    monkeypatch.setattr(technician_bot.gspread, 'service_account', lambda **kwargs: Client())
    return {order.no_internet: order for order in read_open_orders('unused.json', **options)}


@pytest.mark.parametrize('required,speed,expected', [
    ('Premium', '150', 'Premium (data Telkomsel)'),
    ('Dual Band', '300', 'Dual Band (data Telkomsel)'),
    ('', '199', 'Dual Band (perkiraan dari paket)'),
    ('', '200', 'Premium (perkiraan dari paket)'),
    ('Premium', '', 'Premium (data Telkomsel)'),
    ('', '', ''),
])
def test_same_rule_as_dispatch_center(required, speed, expected):
    assert recommended_ont(required, speed) == expected


def test_reads_speed_and_type_by_internet_number(monkeypatch):
    orders = read(monkeypatch, HEADER, [branch_row('100000000001', '150'), branch_row('100000000002', '200'), branch_row('100000000003')],
                  required=[('100000000002', ''), ('100000000001', 'Premium')])
    assert (orders['100000000001'].speed_mbps, orders['100000000001'].replacement_type) == ('150', 'Premium (data Telkomsel)')
    assert (orders['100000000002'].speed_mbps, orders['100000000002'].replacement_type) == ('200', 'Premium (perkiraan dari paket)')
    assert (orders['100000000003'].speed_mbps, orders['100000000003'].replacement_type) == ('', '')
    assert '200 Mbps' in order_block(orders['100000000002'])


def test_falls_back_to_telkomsel_speed_when_column_moves(monkeypatch):
    snapshot = ['100000000001'] + [''] * 8 + ['300'] + [''] * 13
    orders = read(monkeypatch, [''] * 17 + ['Kolom lain'], [branch_row('100000000001', '100')], snapshot=[snapshot])
    assert orders['100000000001'].speed_mbps == '300'
    assert orders['100000000001'].replacement_type == 'Premium (perkiraan dari paket)'


@pytest.mark.parametrize('speed', ['0', '-', '1,5', 'abc'])
def test_invalid_speed_gives_no_recommendation(monkeypatch, speed):
    orders = read(monkeypatch, HEADER, [branch_row('100000000001', speed)])
    assert (orders['100000000001'].speed_mbps, orders['100000000001'].replacement_type) == ('', '')


def test_closed_orders_stay_filtered(monkeypatch):
    rows = [branch_row('100000000001', '100'), branch_row('100000000002', '100', 'close')]
    assert set(read(monkeypatch, HEADER, rows)) == {'100000000001'}
    assert len(read(monkeypatch, HEADER, rows, include_closed=True)) == 2
