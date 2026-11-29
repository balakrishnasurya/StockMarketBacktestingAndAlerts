"""Today's P&L: books, gross/net basis, charts-free dossier and roles."""
from __future__ import annotations

from urllib.parse import quote


def test_books_render_all_three_rules(client, isolated_state, synthetic_journal):
    for book in ("all", "one_per_candle", "one_per_stock"):
        response = client.get(f"/?page=pnl&book={book}&charges=0")
        assert response.status_code == 200, book
        html = response.data.decode("utf-8")
        assert "Setup Book Comparison" in html
        assert "All engines" in html and "One per stock" in html
        assert "Effect of the rule" in html


def test_book_counts_and_totals_come_from_the_journal(client, isolated_state, synthetic_journal):
    response = client.get("/api/pnl?book=all&charges=0")
    assert response.status_code == 200
    pnl = response.get_json()["pnl"]
    summaries = pnl["book_summaries"]
    assert summaries["all"]["rows"] == 4
    assert summaries["all"]["stocks"] == 2
    assert summaries["one_per_candle"]["rows"] == 3
    assert summaries["one_per_stock"]["rows"] == 2
    assert summaries["all"]["total"] == 32.0
    assert summaries["one_per_candle"]["total"] == 42.0
    assert summaries["one_per_stock"]["total"] == 15.0
    assert pnl["book_effect"]["baseline"] == 32.0


def test_gross_and_net_basis_render(client, isolated_state, synthetic_journal):
    gross = client.get("/?page=pnl&charges=0").data.decode("utf-8")
    assert "before charges" in gross
    assert "Charges are excluded" in gross

    net = client.get("/?page=pnl&charges=1").data.decode("utf-8")
    assert "after charges" in net
    assert "Charges" in net and "Net" in net

    api_net = client.get("/api/pnl?charges=1").get_json()["pnl"]
    assert api_net["basis"] == "net"
    assert api_net["total"] == 26.0
    assert api_net["charges"] == 6.0


def test_trade_dossier_api(client, isolated_state, synthetic_journal):
    response = client.get(f"/api/pnl/trade/{quote('t3')}?charges=1")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["symbol"] == "AAA"
    labels = {fact["label"] for fact in payload["facts"]}
    assert {"Entry time", "Held", "Net P&L", "Journal source"} <= labels
    assert len(payload["book_roles"]) == 3
    assert {role["letter"] for role in payload["book_roles"]} == {"A", "B", "C"}
    assert payload["chart"]["ok"] is False  # patched setup_chart in the fixture


def test_missing_trade_returns_404(client, isolated_state, synthetic_journal):
    response = client.get("/api/pnl/trade/not-a-real-id")
    assert response.status_code == 404
    assert response.get_json()["ok"] is False


def test_alerts_session_strip_shows_roles(client, isolated_state, synthetic_journal):
    response = client.get("/?page=alerts")
    html = response.data.decode("utf-8")
    assert "Role" in html
    assert "ACTIVE" in html
    assert "DUPLICATE" in html
    assert "CONFIRM" in html


def test_empty_session_state(client, isolated_state, monkeypatch):
    monkeypatch.setattr("services.pnl_service.load_journal", lambda: [])
    response = client.get("/?page=pnl")
    assert response.status_code == 200
    html = response.data.decode("utf-8")
    assert "No setups logged for this session" in html
