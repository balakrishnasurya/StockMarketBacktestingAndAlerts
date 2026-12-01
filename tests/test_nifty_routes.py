"""Nifty desk JSON routes (the heavy computation lives in test_nifty_desk.py)."""
from __future__ import annotations

import pandas as pd
import pytest

from config import IST
from nifty_three_phase import Anchors, Ladder, Level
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
        lambda force=False, trigger_basis="close", oi_threshold=12.0, tracks=None: dict(live),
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

    def fake_live(force=False, trigger_basis="close", oi_threshold=12.0, tracks=None):
        captured["force"] = force
        captured["trigger_basis"] = trigger_basis
        captured["oi_threshold"] = oi_threshold
        captured["tracks"] = tracks
        return dict(fake_nifty["live"])

    monkeypatch.setattr(nifty_desk, "live_payload", fake_live)
    response = client.get(
        "/api/nifty/live?trigger=intrabar&oi_threshold=15&tracks=auto,curated"
    )
    assert response.status_code == 200
    assert captured["trigger_basis"] == "intrabar"
    assert captured["oi_threshold"] == "15"
    assert captured["tracks"] == "auto,curated"


def test_nifty_reload_route(client, fake_nifty):
    response = client.post("/api/nifty/reload")
    assert response.status_code == 200
    assert response.get_json()["ok"] is True


# ── Phase-1 curated level routes ────────────────────────────────────────


@pytest.fixture
def fake_levels(monkeypatch, isolated_state):
    ladder = Ladder(
        levels=[
            Level(price=25_500.0, tag="W", depth=1, touches=6, major=True),
            Level(price=25_700.0, tag="D", depth=1, touches=3, major=False),
        ],
        aux=[],
        close=25_600.0,
        built_at=pd.Timestamp("2026-11-30 09:20:00", tz=IST),
        tree_count=0,
        anchors=Anchors(
            weekly_high=26_000.0,
            weekly_low=25_000.0,
            daily_high=25_900.0,
            daily_low=25_100.0,
            micro_high=25_800.0,
            micro_low=25_400.0,
        ),
    )

    def fake_context(session_date=None, spot=None, force=False):
        return {
            "ok": True,
            "session": "2026-11-30",
            "ladder": ladder,
            "spot": 25_600.0 if spot is None else spot,
            "source": "cache",
        }

    monkeypatch.setattr(nifty_desk, "levels_context", fake_context)
    return ladder


def test_levels_routes_seed_lock_edit_add(client, fake_levels):
    response = client.get("/api/nifty/levels")
    assert response.status_code == 200
    state = response.get_json()
    assert state["ok"] is True
    assert state["auto"]["count"] == 2
    assert state["curated"]["count"] == 2
    session = state["session"]
    target = state["curated"]["items"][0]

    locked = client.post(
        "/api/nifty/levels/lock",
        json={"session": session, "id": target["id"], "locked": True},
    )
    assert locked.status_code == 200
    denied = client.post(
        "/api/nifty/levels/update",
        json={"session": session, "id": target["id"], "price": 25_520.0},
    )
    assert denied.status_code == 400
    assert "unlock" in denied.get_json()["error"].lower()

    unlocked = client.post(
        "/api/nifty/levels/lock",
        json={"session": session, "id": target["id"], "locked": False},
    )
    assert unlocked.status_code == 200
    edited = client.post(
        "/api/nifty/levels/update",
        json={"session": session, "id": target["id"], "price": 25_520.0},
    )
    assert edited.status_code == 200
    assert edited.get_json()["level"]["edited"] is True

    added = client.post(
        "/api/nifty/levels/add",
        json={"session": session, "price": 25_600.0, "tag": "sup"},
    )
    assert added.status_code == 200
    assert added.get_json()["levels_state"]["counts"]["curated"] == 3
    assert added.get_json()["levels_state"]["counts"]["manual"] == 1


def test_levels_routes_remove_restore_reset(client, fake_levels):
    state = client.get("/api/nifty/levels").get_json()
    session = state["session"]
    target = state["curated"]["items"][0]
    removed = client.post(
        "/api/nifty/levels/remove", json={"session": session, "id": target["id"]}
    )
    assert removed.status_code == 200
    state = removed.get_json()["levels_state"]
    assert state["counts"]["curated"] == 1
    assert state["counts"]["removed"] == 1

    row = state["curated"]["removed"][0]
    restored = client.post(
        "/api/nifty/levels/restore", json={"session": session, "id": row["id"]}
    )
    assert restored.status_code == 200
    assert restored.get_json()["levels_state"]["counts"]["curated"] == 2

    reset = client.post("/api/nifty/levels/reset", json={"session": session})
    assert reset.status_code == 200
    assert reset.get_json()["levels_state"]["counts"]["curated"] == 2
    assert reset.get_json()["levels_state"]["counts"]["edited"] == 0


def test_settings_accepts_level_tracks(client, isolated_state):
    response = client.post(
        "/api/settings",
        json={"nifty_level_tracks": ["curated", "auto", "bogus"]},
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["settings"]["nifty_level_tracks"] == ["curated", "auto"]

    response = client.post("/api/settings", json={"nifty_level_tracks": []})
    assert response.status_code == 200
    assert response.get_json()["settings"]["nifty_level_tracks"] == ["auto"]
