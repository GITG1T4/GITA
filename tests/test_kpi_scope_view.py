from datetime import date
from types import SimpleNamespace
from urllib.parse import parse_qs
from flask import Flask
from report_read_model import SnapshotStore, query_for_view, request_view


def test_scope_round_trip():
    app = Flask(__name__)
    web = SimpleNamespace(__file__=__file__, parse_selected_date=lambda _: date(2026, 12, 13))
    keys = set()
    for scope in ("BRANCH PALANGKARAYA", "SA PALANGKARAYA", "SA MUARA TEWEH"):
        with app.test_request_context("/", query_string={"kpi_scope": scope}):
            view = request_view(web)
            keys.add(SnapshotStore.digest(view))
            query = query_for_view(view)
            assert parse_qs(query)["kpi_scope"] == [scope]
        with app.test_request_context("/?" + query):
            assert request_view(web) == view
    assert len(keys) == 3
