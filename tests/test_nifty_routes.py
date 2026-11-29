"""Nifty desk JSON routes (the heavy computation lives in test_nifty_desk.py)."""
from __future__ import annotations

import pytest

from services import nifty_desk


@pytest.fixture
def fake_nifty(monkeypatch):
    live = {
        "ok": True,
        "generated_at": "2026-11-22T10:00:00+05:30",
        "source": "cache",
        "market_open": False,
        "token_found": True,
        "ticker": {"spot": 25800.6, "change": 286.3, "change_pct": 1.12, "status": "CLOSED"},
        "chart": {"candles": [{"time": 1, "open": 1, "high": 2, "low": 0, "close": 1.5}], "levels": [], "markers": []},
        "chain": {"rows": []},
        "phases": {"phase1": {}, "phase2": {}, "phase3": {}},
        "paper": {"open_trade": None},
        "events": [],
    }
    replay = {
        "ok": True,
        "session": "2026-11-20",
        "session_label": "Fri 20 Nov 2026",
        "character": "all",
        "scenario": "mixed",
        "bars": [{"time": 1, "open": 1, "high": 2, "low": 0, "close": 1.5}],
        "steps": [{"i": 0, "time": "09:15", "price": 1.5, "levels": [], "markers": [], "chain": {}, "phases": {}, "paper": {}, "events": []}],
        "summary": {"trades": 0, "realized_r": 0.0, "bars": 1},
    }
    options = {
        "ok": True,
        "sessions": [{"date": "2026-11-20", "label": "Fri 20 Nov 2026", "character": "trend_up", "bars": 1}],
        "characters": [{"id": "all", "label": "All sessions"}],
        "scenarios": [{"id": "mixed", "label": "Mixed"}],
    }
    monkeypatch.setattr(
        nifty_desk,
        "live_payload",
        lambda force=False, trigger_basis="close", oi_threshold=12.0: dict(live),
    )
    monkeypatch.setattr(nifty_desk, "replay_payload", lambda **kwargs: dict(replay))
    monkeypatch.setattr(nifty_desk, "replay_options", lambda: dict(options))
    monkeypatch.setattr(nifty_desk, "reload_caches", lambda: None)
    return {"live": live, "replay": replay, "options": options}


def test_nifty_live_route(client, fake_nifty):
    response = client.get("/api/nifty/live")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["ticker"]["spot"] == 25800.6


def test_nifty_options_route(client, fake_nifty):
    response = client.get("/api/nifty/replay/options")
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["sessions"][0]["date"] == "2026-11-20"


def test_nifty_replay_route(client, fake_nifty):
    response = client.get("/api/nifty/replay?session=2026-11-20&scenario=mixed")
    payload = response.get_json()
    assert payload["ok"] is True
    assert len(payload["steps"]) == 1
    assert payload["session"] == "2026-11-20"


def test_nifty_live_route_passes_trigger_basis(client, fake_nifty, monkeypatch):
    captured = {}

    def fake_live(force=False, trigger_basis="close", oi_threshold=12.0):
        captured["force"] = force
        captured["trigger_basis"] = trigger_basis
        captured["oi_threshold"] = oi_threshold
        return dict(fake_nifty["live"])

    monkeypatch.setattr(nifty_desk, "live_payload", fake_live)
    response = client.get("/api/nifty/live?trigger=intrabar&oi_threshold=15")
    assert response.status_code == 200
    assert captured["trigger_basis"] == "intrabar"
    assert captured["oi_threshold"] == "15"


def test_nifty_reload_route(client, fake_nifty):
    response = client.post("/api/nifty/reload")
    assert response.status_code == 200
    assert response.get_json()["ok"] is True
