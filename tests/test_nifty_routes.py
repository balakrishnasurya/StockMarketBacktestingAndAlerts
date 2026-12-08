"""Nifty desk JSON routes (the heavy computation lives in test_nifty_desk.py)."""
from __future__ import annotations

import logging
import sys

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


def test_nifty_replay_route_forwards_the_desk_knobs(client, monkeypatch):
    captured: dict = {}

    def fake_replay(**kwargs):
        captured.update(kwargs)
        return {"ok": True, "bars": [], "steps": [], "session": None}

    monkeypatch.setattr(nifty_desk, "replay_payload", fake_replay)
    response = client.get(
        "/api/nifty/replay?session=2026-11-20&character=trend_up"
        "&scenario=shock&trigger=intrabar&oi_threshold=15&tracks=auto,curated"
    )
    assert response.status_code == 200
    assert captured == {
        "session_date": "2026-11-20",
        "character": "trend_up",
        "scenario": "shock",
        "trigger_basis": "intrabar",
        "oi_threshold": "15",
        "tracks": "auto,curated",
    }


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


def test_nifty_reload_route_reports_reload_failure(client, fake_nifty, monkeypatch, caplog):
    def boom():
        raise RuntimeError("secret cache detail")

    monkeypatch.setattr(nifty_desk, "reload_caches", boom)
    with caplog.at_level(logging.ERROR):
        response = client.post("/api/nifty/reload")
    assert response.status_code == 500
    body = response.get_json()
    assert body["ok"] is False
    assert body["reload"] is False
    assert "secret cache detail" not in body["error"]
    assert "RuntimeError" not in body["error"]
    assert any("nifty cache reload failed" in r.getMessage() for r in caplog.records)


def test_nifty_live_route_hides_internal_error(client, fake_nifty, monkeypatch, caplog):
    def boom(**kwargs):
        raise RuntimeError("secret live detail /srv/app.py")

    monkeypatch.setattr(nifty_desk, "live_payload", boom)
    with caplog.at_level(logging.ERROR):
        response = client.get("/api/nifty/live")
    assert response.status_code == 500
    body = response.get_json()
    assert body["ok"] is False
    assert "secret live detail" not in body["error"]
    assert "RuntimeError" not in body["error"]
    assert any("nifty live payload failed" in r.getMessage() for r in caplog.records)


def test_api_500_handler_returns_fixed_json_message(client, monkeypatch):
    import app as flask_app

    def boom():
        raise RuntimeError("secret handler detail /srv/app.py")

    monkeypatch.setitem(flask_app.app.config, "PROPAGATE_EXCEPTIONS", False)
    monkeypatch.setattr(flask_app, "market_state", boom)
    response = client.get("/api/health")
    assert response.status_code == 500
    body = response.get_json()
    assert body["ok"] is False
    assert body["error"] == flask_app._INTERNAL_ERROR
    assert "Internal error:" not in body["error"]
    assert "Internal Server Error" not in body["error"]
    assert "secret handler detail" not in body["error"]


def test_as_bool_is_strict():
    from app import _as_bool

    assert _as_bool(True) is True
    assert _as_bool(False) is False
    for value in ("true", "TRUE", "1", "on", " on "):
        assert _as_bool(value) is True
    for value in ("false", "0", "no", "", None, 1, 0, [], {}):
        assert _as_bool(value) is False


def test_nifty_backend_import_failure_logged_once(client, caplog, monkeypatch):
    import app as flask_app
    import services

    monkeypatch.setattr(flask_app, "_NIFTY_IMPORT_FAILED", False)
    monkeypatch.delattr(services, "nifty_desk")
    monkeypatch.setitem(sys.modules, "services.nifty_desk", None)
    with caplog.at_level(logging.ERROR):
        first = client.get("/api/nifty/live")
        second = client.get("/api/nifty/replay/options")
    assert first.status_code == 503
    assert second.status_code == 503
    assert first.get_json()["error"] == "Nifty desk backend is not available yet."
    assert second.get_json()["error"] == "Nifty desk backend is not available yet."
    logged = [r for r in caplog.records if "nifty desk backend import failed" in r.getMessage()]
    assert len(logged) == 1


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

    def fake_context(session_date=None, spot=None, force=False, source="live"):
        return {
            "ok": True,
            "session": "2026-11-30",
            "ladder": ladder,
            "spot": 25_600.0 if spot is None else spot,
            "source": "cache",
        }

    monkeypatch.setattr(nifty_desk, "levels_context", fake_context)
    return ladder


def test_levels_route_forwards_the_replay_source(client, fake_levels, monkeypatch):
    captured: dict = {}

    def fake_context(session_date=None, spot=None, force=False, source="live"):
        captured.update(session_date=session_date, source=source)
        return {
            "ok": True,
            "session": "2026-11-30",
            "ladder": fake_levels,
            "spot": 25_600.0,
            "source": "cache",
        }

    monkeypatch.setattr(nifty_desk, "levels_context", fake_context)
    response = client.get("/api/nifty/levels?session=2026-11-30&source=replay")
    assert response.status_code == 200
    assert captured == {"session_date": "2026-11-30", "source": "replay"}

    captured.clear()
    added = client.post(
        "/api/nifty/levels/add",
        json={
            "session": "2026-11-30",
            "source": "replay",
            "price": 25_650.0,
            "tag": "UI",
        },
    )
    assert added.status_code == 200, added.get_json()
    assert captured == {"session_date": "2026-11-30", "source": "replay"}
    assert added.get_json()["levels_state"]["counts"]["manual"] == 1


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


def test_levels_route_hides_internal_error(client, fake_levels, monkeypatch, caplog):
    def boom(**kwargs):
        raise RuntimeError("secret levels detail /srv/app.py")

    monkeypatch.setattr(nifty_desk, "levels_context", boom)
    with caplog.at_level(logging.ERROR):
        response = client.get("/api/nifty/levels")
    assert response.status_code == 500
    body = response.get_json()
    assert body["ok"] is False
    assert "secret levels detail" not in body["error"]
    assert any("nifty levels context failed" in r.getMessage() for r in caplog.records)


def test_levels_routes_reject_huge_json_numbers(client, fake_levels):
    state = client.get("/api/nifty/levels").get_json()
    session = state["session"]
    target = state["curated"]["items"][0]

    added = client.post(
        "/api/nifty/levels/add", json={"session": session, "price": 10**400}
    )
    assert added.status_code == 400
    assert added.get_json()["ok"] is False

    updated = client.post(
        "/api/nifty/levels/update",
        json={"session": session, "id": target["id"], "price": 10**400},
    )
    assert updated.status_code == 400
    assert updated.get_json()["ok"] is False


def test_client_spot_cannot_override_level_band(client, fake_levels):
    state = client.get("/api/nifty/levels").get_json()
    session = state["session"]

    # A matching fake spot would let 50,000 through; the trusted desk reference
    # (25,600) must still reject it via the ±10 % band.
    rejected = client.post(
        "/api/nifty/levels/add",
        json={"session": session, "price": 50_000.0, "spot": 50_000.0},
    )
    assert rejected.status_code == 400
    assert "10%" in rejected.get_json()["error"]

    accepted = client.post(
        "/api/nifty/levels/add",
        json={"session": session, "price": 25_600.0, "spot": 50_000.0},
    )
    assert accepted.status_code == 200
    assert accepted.get_json()["level"]["price"] == 25_600.0

    # A huge client spot is ignored too, so it cannot crash the route.
    huge_spot = client.post(
        "/api/nifty/levels/add",
        json={"session": session, "price": 25_620.0, "spot": 10**400},
    )
    assert huge_spot.status_code == 200


def test_level_lock_parses_form_false_as_unlock(client, fake_levels):
    state = client.get("/api/nifty/levels").get_json()
    session = state["session"]
    target = state["curated"]["items"][0]

    locked = client.post(
        "/api/nifty/levels/lock",
        json={"session": session, "id": target["id"], "locked": True},
    )
    assert locked.get_json()["level"]["locked"] is True

    unlocked = client.post(
        "/api/nifty/levels/lock",
        data={"session": session, "id": target["id"], "locked": "false"},
    )
    assert unlocked.status_code == 200
    assert unlocked.get_json()["level"]["locked"] is False


def test_level_seed_parses_form_force_strictly(client, fake_levels):
    state = client.get("/api/nifty/levels").get_json()
    session = state["session"]
    target = state["curated"]["items"][0]
    edited = client.post(
        "/api/nifty/levels/update",
        json={"session": session, "id": target["id"], "price": 25_520.0},
    )
    assert edited.status_code == 200

    # Form "false" must not force-reseed (that would discard the edit).
    kept = client.post(
        "/api/nifty/levels/seed", data={"session": session, "force": "false"}
    )
    assert kept.status_code == 200
    assert kept.get_json()["levels_state"]["counts"]["edited"] == 1

    # Strict parsing: a JSON number 1 is not a boolean True.
    numeric = client.post(
        "/api/nifty/levels/seed", json={"session": session, "force": 1}
    )
    assert numeric.get_json()["levels_state"]["counts"]["edited"] == 1

    # Form "true" does force-reseed.
    reseeded = client.post(
        "/api/nifty/levels/seed", data={"session": session, "force": "true"}
    )
    assert reseeded.status_code == 200
    assert reseeded.get_json()["levels_state"]["counts"]["edited"] == 0


def test_oversized_api_body_returns_json_413(client):
    import app as flask_app

    assert flask_app.app.config["MAX_CONTENT_LENGTH"] == 64 * 1024
    response = client.post("/api/settings", json={"note": "x" * 70_000})
    assert response.status_code == 413
    body = response.get_json()
    assert body["ok"] is False
    assert "too large" in body["error"].lower()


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


def test_levels_carry_route_toggles_and_is_idempotent(client, fake_levels):
    state = client.get("/api/nifty/levels").get_json()
    session = state["session"]
    target = state["curated"]["items"][0]
    assert target["carry"] is False

    enabled = client.post(
        "/api/nifty/levels/carry",
        json={"session": session, "id": target["id"], "carry": True},
    )
    assert enabled.status_code == 200
    payload = enabled.get_json()
    assert payload["level"]["carry"] is True
    assert payload["levels_state"]["counts"]["carried"] == 1
    revision = payload["levels_state"]["revision"]

    again = client.post(
        "/api/nifty/levels/carry",
        json={"session": session, "id": target["id"], "carry": True},
    )
    assert again.status_code == 200
    assert again.get_json()["levels_state"]["revision"] == revision

    # A lock protects the price, not the carry choice.
    locked = client.post(
        "/api/nifty/levels/lock",
        json={"session": session, "id": target["id"], "locked": True},
    )
    assert locked.status_code == 200
    changed = client.post(
        "/api/nifty/levels/carry",
        json={"session": session, "id": target["id"], "carry": False},
    )
    assert changed.status_code == 200
    assert changed.get_json()["level"]["carry"] is False

    missing = client.post(
        "/api/nifty/levels/carry",
        json={"session": session, "id": "nope", "carry": True},
    )
    assert missing.status_code == 400


def test_levels_add_records_the_carry_choice(client, fake_levels):
    state = client.get("/api/nifty/levels").get_json()
    session = state["session"]

    one_off = client.post(
        "/api/nifty/levels/add",
        json={"session": session, "price": 25_600.0, "tag": "ONE", "carry": False},
    )
    assert one_off.status_code == 200
    assert one_off.get_json()["level"]["carry"] is False

    kept = client.post(
        "/api/nifty/levels/add",
        json={"session": session, "price": 25_620.0, "tag": "KEEP"},
    )
    assert kept.status_code == 200
    assert kept.get_json()["level"]["carry"] is True
    assert kept.get_json()["levels_state"]["counts"]["carried"] == 1
