"""Alerts page, watchlist API and the Chartink sync/undo flow."""
from __future__ import annotations

import chartink_sync
from services import store

CANNED = {
    "ok": True,
    "reason": None,
    "fetched": 3,
    "previous": ["RELIANCE", "INFY"],
    "symbols": ["YESBANK", "VOLTAS", "INFY"],
    "dropped": ["NOTREAL"],
    "truncated": [],
    "validation_note": None,
    "written": True,
    "dry_run": False,
    "watchlist_path": "state/watchlist.json",
    "checked_at": "2026-11-22T10:15:00+05:30",
}


def test_alerts_page_and_defaults(client, isolated_state):
    response = client.get("/?page=alerts")
    assert response.status_code == 200
    html = response.data.decode("utf-8")
    assert "⇄ Chartink" in html
    assert "Scan now" in html and "Scan settings" in html

    settings = client.get("/api/settings").get_json()["settings"]
    assert settings["alerts_auto_refresh"] is True
    assert int(settings["alerts_refresh_minutes"]) == 5


def test_watchlist_add_remove_clear(client, isolated_state):
    store.save_watchlist(["RELIANCE"])
    added = client.post("/api/watchlist/add", json={"symbols": "INFY, TCS\nWIPRO"}).get_json()
    assert added["ok"] is True
    assert added["added"] == ["INFY", "TCS", "WIPRO"]
    assert store.load_watchlist() == ["RELIANCE", "INFY", "TCS", "WIPRO"]

    removed = client.post("/api/watchlist/remove", json={"symbols": ["TCS"]}).get_json()
    assert "TCS" not in removed["watchlist"]

    cleared = client.post("/api/watchlist/clear", json={}).get_json()
    assert cleared["watchlist"] == []


def test_manual_instrument_key_persists(client, isolated_state):
    response = client.post(
        "/api/watchlist/manual-key",
        json={"symbol": "XYZ", "key": "NSE_EQ|INE000A01001"},
    )
    assert response.status_code == 200
    assert store.load_manual_keys()["XYZ"] == "NSE_EQ|INE000A01001"


def test_chartink_sync_and_undo(client, isolated_state, monkeypatch):
    calls = {"write": []}
    monkeypatch.setattr(chartink_sync, "sync", lambda **kwargs: dict(CANNED))
    monkeypatch.setattr(
        chartink_sync,
        "write_watchlist_atomic",
        lambda symbols, path=None: calls["write"].append(list(symbols)),
    )
    store.save_watchlist(["RELIANCE", "INFY"])

    response = client.post("/api/watchlist/chartink", json={})
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["added"] == ["YESBANK", "VOLTAS"]  # INFY carried over
    assert payload["removed"] == ["RELIANCE"]
    assert payload["carried"] == 1
    state = store.load_chartink_state()
    assert state["status"] == "ok"
    assert state["symbols"] == CANNED["symbols"]

    undo = client.post("/api/watchlist/undo", json={})
    assert undo.status_code == 200
    assert calls["write"] == [CANNED["previous"]]
    assert store.load_chartink_state() is None


def test_chartink_failure_leaves_watchlist_untouched(client, isolated_state, monkeypatch):
    from chartink import ChartinkError

    store.save_watchlist(["RELIANCE"])

    def boom(**kwargs):
        raise ChartinkError("screener unavailable")

    monkeypatch.setattr(chartink_sync, "sync", boom)
    response = client.post("/api/watchlist/chartink", json={})
    assert response.status_code == 502
    assert store.load_watchlist() == ["RELIANCE"]
    assert store.load_chartink_state()["status"] == "error"
