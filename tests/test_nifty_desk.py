"""Offline tests for the Nifty Live Desk service (no network, no UI)."""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import numpy as np
import pandas as pd
import pytest

import services.nifty_desk as desk

# Lab-case traceability (see docs/LAB_CASE_TRACEABILITY.md): cases 15/16
# removed the Intrabar / Bar close choice; tests below cover the single path.
import services.nifty_levels as levels_mod
import services.nifty_trace as trace_mod
from config import IST
from services.common import StateReadError
from nifty_oi import parse_option_chain
from nifty_three_phase import (
    Anchors,
    Ladder,
    Level,
    Nifty3PConfig,
    OI_MODE_LADDER,
    OIRow,
    PatternResult,
    PhaseState,
    Signal,
    Trade,
    evaluate_oi_gate,
    prepare_candles,
)
from test_nifty_oi import fixture_payload

CHARACTER_IDS = [
    "all",
    "trend_up",
    "trend_down",
    "range",
    "gap_up",
    "gap_down",
    "high_vol",
]
SCENARIO_IDS = [
    "mixed",
    "put_buildup",
    "call_buildup",
    "unwind",
    "expiry_pin",
    "shock",
]

# The autouse fixture replaces ``_cached_vix_close`` with a constant; the real
# implementation is needed to test the VIX date behaviour.
_REAL_VIX_CLOSE = desk._cached_vix_close


def _session_frame(minutes_ago: int) -> pd.DataFrame:
    """One synthetic session moved so its last bar is ``minutes_ago`` old."""
    frame = _synthetic_days(days=1, seed=37)
    target = pd.Timestamp(datetime.now(IST) - timedelta(minutes=minutes_ago))
    target = target.floor("5min")
    shift = target - frame["timestamp"].iloc[-1]
    shifted = frame.copy()
    shifted["timestamp"] = shifted["timestamp"] + shift
    return prepare_candles(shifted)


def _synthetic_days(days: int = 12, seed: int = 5) -> pd.DataFrame:
    """A deterministic 5-minute OHLC frame with 75 bars per session."""
    rng = np.random.default_rng(seed)
    rows = []
    price = 25_000.0
    t0 = pd.Timestamp("2026-10-01 09:15:00", tz=IST)
    for day in range(days):
        for bar in range(75):
            price += float(rng.normal(0, 8))
            open_ = price + float(rng.normal(0, 2))
            close = price + float(rng.normal(0, 2))
            high = max(open_, close) + abs(float(rng.normal(0, 4)))
            low = min(open_, close) - abs(float(rng.normal(0, 4)))
            rows.append(
                {
                    "timestamp": t0 + pd.Timedelta(days=day) + pd.Timedelta(minutes=5 * bar),
                    "open": open_,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": 0.0,
                }
            )
    return prepare_candles(pd.DataFrame(rows))


def _assert_json_safe(payload) -> str:
    """Every public payload must survive a strict JSON round-trip."""
    text = json.dumps(payload, allow_nan=False)
    assert isinstance(text, str) and text
    return text


def test_frame_signature_changes_when_existing_candle_is_corrected():
    frame = _synthetic_days(days=1)
    before = desk._frame_signature(frame)
    corrected = frame.copy()
    corrected.loc[corrected.index[-1], "close"] += 0.5
    assert desk._frame_signature(corrected) != before


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    """No HTTP, no real cache file, deterministic market clock."""
    desk.reload_caches()
    monkeypatch.setattr(
        trace_mod, "TRACE_STORE_FILE", tmp_path / "nifty_setup_traces.json"
    )
    monkeypatch.setattr(
        levels_mod, "LEVELS_STORE_FILE", tmp_path / "nifty_levels.json"
    )
    monkeypatch.setattr(desk, "token_status", lambda: "missing")
    monkeypatch.setattr(desk, "_market_open", lambda now=None: False)
    monkeypatch.setattr(desk, "_cached_vix_close", lambda: 12.5)
    monkeypatch.setattr(desk, "_cached_5m", lambda: desk._empty_frame())

    def _no_network(*args, **kwargs):
        raise RuntimeError("network disabled in tests")

    monkeypatch.setattr(desk, "fetch_intraday", _no_network)
    monkeypatch.setattr(desk, "fetch_option_chain", _no_network)
    monkeypatch.setattr(desk, "fetch_expiries", _no_network)
    monkeypatch.setattr(desk.nifty_historical_oi, "CACHE_FILE", tmp_path / "history.sqlite3")
    monkeypatch.setattr(desk.nifty_historical_oi, "_request", _no_network)
    desk.nifty_historical_oi._FAILURES.clear()
    yield
    desk.reload_caches()


def test_live_payload_with_candles_and_chain(monkeypatch):
    frame = _synthetic_days(days=6, seed=7)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    monkeypatch.setattr(desk, "token_status", lambda: "found")
    monkeypatch.setattr(
        desk,
        "fetch_option_chain",
        lambda expiry="current_month": parse_option_chain(fixture_payload()),
    )
    today = datetime.now(IST).date()
    expiries = [
        (today + timedelta(days=7)).isoformat(),
        (today + timedelta(days=30)).isoformat(),
    ]
    monkeypatch.setattr(
        desk,
        "fetch_expiries",
        lambda *args, **kwargs: list(expiries),
    )

    payload = desk.live_payload(force=True)
    assert payload["ok"] is True, payload.get("error")
    _assert_json_safe(payload)

    assert payload["token_found"] is True
    assert payload["source"] == "live"
    assert payload["market_open"] is False
    assert payload["ticker"]["status"] == "CLOSED"
    # The fixture chain was fetched today while the candles are an older,
    # different session: the cross-session snapshot must not override the
    # candle close for the hero price (L2).
    candle_close = float(frame["close"].iloc[-1])
    assert payload["ticker"]["spot"] == pytest.approx(candle_close)
    assert payload["ticker"]["spot_source"] == "candle"
    assert payload["ticker"]["pcr"] == pytest.approx(1.267)
    assert payload["ticker"]["max_pain"] == pytest.approx(25600.0)
    assert payload["ticker"]["expiry"] == "2026-11-26"
    assert payload["ticker"]["expiries"] == expiries
    assert payload["ticker"]["vix"] == pytest.approx(12.5)
    assert "vix_as_of" in payload["ticker"]
    assert payload["ticker"]["candle_stale"] is False
    assert payload["ticker"]["as_of"].endswith(" IST")

    chart = payload["chart"]
    assert chart["meta"]["tf"] == "5m"
    assert chart["meta"]["bars"] == len(chart["candles"]) > 0
    assert len(chart["volume"]) == len(chart["candles"])
    assert all(isinstance(candle["time"], int) for candle in chart["candles"])
    assert all(
        {"price", "color", "title", "style"}.issubset(level) for level in chart["levels"]
    )
    assert all(
        level["style"] in {"solid", "dashed"} for level in chart["levels"]
    )
    assert all(
        marker["position"] in {"belowBar", "aboveBar"}
        and marker["shape"] in {"arrowUp", "arrowDown"}
        and isinstance(marker["time"], int)
        for marker in chart["markers"]
    )

    chain = payload["chain"]
    assert chain["expiry"] == "2026-11-26"
    assert chain["step"] == 100
    assert chain["atm"] == pytest.approx(25600.0)
    assert len(chain["rows"]) == 3
    assert chain["rows"][1]["atm"] is True
    assert chain["rows"][1]["max_pain"] is True
    assert chain["totals"]["call_oi"] > 0
    assert chain["totals"]["put_oi"] > 0
    assert chain["pcr"] is not None
    assert "Live chain" in chain["note"]
    assert chain["source"] == "live"
    assert chain["as_of"] is not None
    assert payload["ticker"]["candle_as_of"] is not None
    assert payload["ticker"]["oi_as_of"] == chain["as_of"]
    assert payload["oi_gate"]["usable"] is False
    assert "sessions differ" in payload["phases"]["phase3"]["ce"]["detail"]

    phases = payload["phases"]
    assert set(phases) == {"phase1", "phase2", "phase3"}
    assert phases["phase1"]["level_count"] >= 0
    assert phases["phase1"]["build_ms"] >= 0.0
    assert set(phases["phase2"]) == {"ce", "pe", "active_sides"}
    assert isinstance(phases["phase2"]["active_sides"], list)
    assert payload["oi_gate"]["threshold"] == 12.0
    assert payload["oi_gate"]["options"] == [12.0, 15.0]
    for side in ("ce", "pe"):
        assert phases["phase2"][side]["state"] in {
            "idle",
            "breakout",
            "armed",
            "triggered",
            "blocked",
            "expired",
            "invalidated",
            "wick",
        }
        assert isinstance(phases["phase2"][side]["active"], bool)
        assert phases["phase3"][side]["gate"] in {"PASS", "BLOCK", "WAITING"}
        assert phases["phase3"][side]["threshold"] == 12.0
        assert phases["phase3"][side]["scope"] in {"live", "last", "none"}

    paper = payload["paper"]
    assert paper["closed_trades"] == len(paper["trades"])
    assert isinstance(paper["realized_r"], float)
    if paper["open_trade"] is not None:
        assert paper["open_trade"]["side"] in {"CE", "PE"}
        assert isinstance(paper["open_trade"]["r"], float)

    assert isinstance(payload["events"], list)
    for event in payload["events"]:
        assert event["kind"] in {
            "levels",
            "breakout",
            "armed",
            "trigger",
            "blocked",
            "wick",
            "expired",
            "invalidated",
            "gate",
        }
        assert event["side"] in {"CE", "PE", ""}
        assert isinstance(event["text"], str) and event["text"]
        assert event["phase"] in {1, 2, 3}
        assert isinstance(event["status"], str) and event["status"]

    traces = payload["traces"]
    assert set(traces) >= {"date", "counts", "items"}
    assert traces["oi_threshold"] == 12.0
    assert traces["counts"]["total"] == len(traces["items"])
    for trace in traces["items"]:
        assert trace["side"] in {"CE", "PE"}
        assert trace["result"] in {
            "PASS",
            "BLOCK",
            "UNKNOWN",
            "EXPIRED",
            "INVALIDATED",
            "PENDING",
        }
        assert trace["phase1"]["level"] is not None
        assert trace["phase2"]["breakout"]["time"]
        assert trace["phase3"]["gate"] in {
            "PASS",
            "BLOCK",
            "UNKNOWN",
            "NOT_REACHED",
        }

    sessions = payload["sessions"]
    assert sessions and sessions[-1]["date"] == "2026-10-06"
    assert sessions[-1]["bars"] == 75
    assert sessions[-1]["character"] in CHARACTER_IDS

    # A second, non-forced poll must stay on the cached chain (no network).
    monkeypatch.setattr(
        desk,
        "fetch_option_chain",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("no network")),
    )
    cached = desk.live_payload()
    assert cached["ok"] is True
    assert cached["source"] == "cache"
    assert "Cached chain" in cached["chain"]["note"]
    assert cached["ticker"]["spot"] == pytest.approx(candle_close)
    assert cached["ticker"]["spot_source"] == "candle"
    _assert_json_safe(cached)


def _load_live(monkeypatch, tracks=None):
    frame = _synthetic_days(days=6, seed=7)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    monkeypatch.setattr(desk, "token_status", lambda: "found")
    monkeypatch.setattr(
        desk,
        "fetch_option_chain",
        lambda expiry="current_month": parse_option_chain(fixture_payload()),
    )
    monkeypatch.setattr(
        desk,
        "fetch_expiries",
        lambda *args, **kwargs: ["2026-11-26", "2026-12-31"],
    )
    return desk.live_payload(force=True, tracks=tracks)


def test_live_payload_runs_two_tracks(monkeypatch):
    payload = _load_live(monkeypatch, tracks=["auto", "curated"])
    assert payload["ok"] is True, payload.get("error")
    _assert_json_safe(payload)

    tracks = payload["tracks"]
    assert tracks["enabled"] == ["auto", "curated"]
    assert tracks["order"] == ["auto", "curated"]
    auto = tracks["auto"]
    curated = tracks["curated"]
    assert auto["variant"] == "auto"
    assert curated["variant"] == "curated"
    assert auto["levels"]["count"] > 0
    assert curated["levels"]["count"] == 0
    assert (
        payload["levels_state"]["counts"]["curated"] == 0
    )
    assert payload["phases"] == auto["phases"]
    assert payload["paper"] == auto["paper"]
    assert set(payload["traces"]["by_variant"]) == {"auto", "curated"}
    assert all(
        event["variant"] in {"auto", "curated"} for event in payload["events"]
    )
    assert all(
        item["variant"] in {"auto", "curated"}
        for item in payload["traces"]["items"]
    )
    assert all(
        level["variant"] in {"auto", "curated"}
        for level in payload["chart"]["levels"]
    )
    assert all(
        marker["variant"] in {"auto", "curated"}
        for marker in payload["chart"]["markers"]
    )


def test_curated_edit_rebuilds_only_curated_track(monkeypatch):
    first = _load_live(monkeypatch, tracks=["auto", "curated"])
    state = first["levels_state"]
    session = state["session"]
    spot = first["ticker"]["spot"]
    assert session and state["seeded"] is True

    used = {item["price"] for item in state["auto"]["items"]}
    price = round(float(spot) + 200.0, 2)
    while any(abs(price - item) < 1.5 for item in used):
        price += 5.0
    added = levels_mod.save_curated(
        session, [{"id": "m|test", "price": price, "tag": "MY", "note": "test level"}],
        expected_revision=state["saved_revision"], spot=spot,
    )
    assert added["ok"] is True, added

    second = _load_live(monkeypatch, tracks=["auto", "curated"])
    assert second["levels_state"]["revision"] > state["revision"]
    assert (
        second["tracks"]["auto"]["levels"]["count"]
        == first["tracks"]["auto"]["levels"]["count"]
    )
    assert (
        second["tracks"]["curated"]["levels"]["count"]
        == first["tracks"]["curated"]["levels"]["count"] + 1
    )
    assert second["tracks"]["auto"]["phases"] == first["tracks"]["auto"]["phases"]
    assert (
        second["tracks"]["curated"]["phases"]["phase1"]["level_count"]
        == first["tracks"]["curated"]["phases"]["phase1"]["level_count"] + 1
    )


def test_live_payload_single_curated_track(monkeypatch):
    payload = _load_live(monkeypatch, tracks=["curated"])
    assert payload["tracks"]["enabled"] == ["curated"]
    assert "auto" not in payload["tracks"]
    assert payload["phases"] == payload["tracks"]["curated"]["phases"]
    assert payload["paper"] == payload["tracks"]["curated"]["paper"]
    assert all(event["variant"] == "curated" for event in payload["events"])
    assert all(
        level["variant"] == "curated" for level in payload["chart"]["levels"]
    )


def test_live_payload_synthetic_oi_fallback(monkeypatch):
    frame = _synthetic_days(days=6, seed=11)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)

    payload = desk.live_payload()
    assert payload["ok"] is True
    assert payload["token_found"] is False
    assert payload["source"] == "cache"
    assert payload["ticker"]["status"] == "CLOSED"

    chain = payload["chain"]
    assert len(chain["rows"]) == 13
    assert "Synthetic OI" in chain["note"]
    assert chain["source"] == "synthetic"
    assert payload["ticker"]["oi_source"] == "synthetic"
    assert payload["oi_gate"]["usable"] is False
    assert all(
        payload["phases"]["phase3"][side]["gate"] == "WAITING"
        and "illustrative" in payload["phases"]["phase3"][side]["detail"]
        for side in ("ce", "pe")
    )
    assert chain["expiry"] is None
    assert chain["pcr"] is not None and chain["pcr"] > 0
    assert chain["max_pain"] is not None
    assert any(row["atm"] for row in chain["rows"])
    # The synthetic fallback derives max pain inside _chain_payload, so the
    # matching strike row must be flagged too (P1).
    assert any(row["max_pain"] for row in chain["rows"])
    assert all(row["call_iv"] is not None for row in chain["rows"])

    assert payload["ticker"]["pcr"] == pytest.approx(chain["pcr"])
    assert payload["ticker"]["max_pain"] == pytest.approx(chain["max_pain"])
    _assert_json_safe(payload)


def test_old_chain_during_market_hours_does_not_validate_phase3(monkeypatch):
    frame = _synthetic_days(days=1)
    today = datetime.now(IST).date()
    frame["timestamp"] += pd.Timedelta(days=(today - frame["timestamp"].iloc[-1].date()).days)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    monkeypatch.setattr(desk, "_market_open", lambda now=None: True)
    monkeypatch.setattr(desk, "token_status", lambda: "found")
    old_chain = parse_option_chain(fixture_payload())
    old_chain.fetched_at = datetime.now(IST) - timedelta(minutes=11)
    monkeypatch.setattr(desk, "fetch_option_chain", lambda *args, **kwargs: old_chain)

    payload = desk.live_payload(force=True)
    assert payload["ok"] is True, payload.get("error")
    assert payload["chain"]["source"] == "stale"
    assert payload["oi_gate"]["usable"] is False
    assert all(
        payload["phases"]["phase3"][side]["gate"] == "WAITING"
        and "stale" in payload["phases"]["phase3"][side]["detail"]
        for side in ("ce", "pe")
    )


def test_replay_options_lists_choices(monkeypatch):
    frame = _synthetic_days(days=12, seed=3)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)

    options = desk.replay_options()
    assert options["ok"] is True
    assert options["data_source"] == "cache"
    _assert_json_safe(options)

    assert len(options["sessions"]) == 12
    first = options["sessions"][0]
    assert set(first) == {"date", "label", "character", "bars"}
    assert first["date"] == "2026-10-01"
    assert first["label"] == "Thu 01 Oct 2026"
    assert first["bars"] == 75
    assert first["character"] in CHARACTER_IDS

    assert [item["id"] for item in options["characters"]] == CHARACTER_IDS
    assert [item["id"] for item in options["scenarios"]] == SCENARIO_IDS
    assert all(item["label"] for item in options["characters"])
    assert all(item["label"] for item in options["scenarios"])


def test_replay_uses_recorded_oi_for_gates_without_changing_phase1_or_phase2(monkeypatch):
    frame = _synthetic_days(days=6, seed=151)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    monkeypatch.setattr(desk.nifty_option_archive, "session_snapshots", lambda day: [])
    baseline = desk.replay_payload()
    assert baseline["ok"], baseline.get("error")
    assert baseline["oi_recording"]["available"] is False
    assert baseline["steps"][0]["chain"]["source"] == "synthetic"

    recorded = {
        "time": "09:16", "captured_at": "2026-10-06T09:16:02+05:30",
        "chain": {"source": "recorded", "expiry": "2026-10-08", "rows": [{"strike": 25800}]},
    }
    monkeypatch.setattr(desk.nifty_option_archive, "session_snapshots", lambda day: [recorded])
    replay = desk.replay_payload(session_date=baseline["session"])
    assert replay["ok"], replay.get("error")
    assert replay["oi_recording"]["available"] is True
    assert replay["oi_recording"]["snapshots"] == [recorded]
    assert replay["oi_source"]["selected"] == "recorded"
    assert replay["steps"][0]["chain"]["source_label"] == "Recorded Live"
    for phase in ("phase1", "phase2"):
        assert replay["steps"][0]["phases"][phase] == baseline["steps"][0]["phases"][phase]
    assert replay["steps"][0]["phases"]["phase3"]["oi_source"] == "recorded"


def test_replay_honours_the_oi_threshold(monkeypatch):
    """Lab cases 15/16 decision: no fill-basis switch; the OI knob still works."""
    frame = _synthetic_days(days=6, seed=151)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)

    close_payload = desk.replay_payload(session_date=None)
    assert close_payload["ok"] is True, close_payload.get("error")
    assert close_payload["oi_gate"]["threshold"] == 12.0
    assert close_payload["steps"][0]["phases"]["phase3"]["ce"]["threshold"] == 12.0
    assert "trigger" not in close_payload

    intrabar = desk.replay_payload(
        session_date=close_payload["session"],
        oi_threshold=15,
    )
    assert intrabar["ok"] is True, intrabar.get("error")
    assert intrabar["oi_gate"]["threshold"] == 15.0
    assert intrabar["traces"]["oi_threshold"] == 15.0
    assert intrabar["steps"][0]["phases"]["phase3"]["ce"]["threshold"] == 15.0
    assert intrabar["steps"][0]["phases"]["phase2"]["ce"]["state"] in {
        "idle",
        "breakout",
        "armed",
        "triggered",
        "blocked",
        "expired",
        "invalidated",
    }
    _assert_json_safe(intrabar)


def test_replay_curated_track_uses_the_shared_saved_ladder(monkeypatch):
    """Live saved prices replace historical Auto seeds in replay."""
    frame = _synthetic_days(days=6, seed=157)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    day = frame["timestamp"].iloc[-1].date()
    auto = desk._auto_ladder_for(frame, day)
    assert auto is not None
    before = levels_mod.levels_state(day, auto, float(auto.close), persistent=True)
    added_price = float(auto.close) + 250.0
    added = levels_mod.save_curated(
        day, [{"id": "m|shared", "price": added_price, "tag": "MY"}],
        expected_revision=before["saved_revision"], spot=float(auto.close),
    )
    assert added["ok"] is True, added.get("error")

    payload = desk.replay_payload(day.isoformat(), tracks="curated")
    assert payload["ok"] is True, payload.get("error")
    assert payload["tracks"]["enabled"] == ["curated"]
    assert payload["tracks"]["curated"]["levels"]["count"] == before["curated"]["count"] + 1
    assert payload["tracks"]["curated"]["trace_counts"] == payload["traces"]["by_variant"]["curated"]
    last = payload["steps"][-1]
    assert last["tracks"]["curated"]["level_count"] == before["curated"]["count"] + 1
    assert any(
        level["origin"] == "manual"
        and abs(level["price"] - added_price) < 0.01
        for level in last["levels"]
    )
    assert payload["levels_state"]["curated"]["items"][0]["price"] == pytest.approx(added_price, abs=0.01)
    # Every selected replay date uses the shared saved list, unchanged.
    older_day = frame["timestamp"].iloc[0].date()
    older = desk.replay_payload(older_day.isoformat(), tracks="curated", oi_source="synthetic")
    assert older["tracks"]["curated"]["levels"]["items"] == payload["tracks"]["curated"]["levels"]["items"]
    assert "auto" not in payload["tracks"]
    _assert_json_safe(payload)


def test_replay_defaults_to_auto_without_reading_the_level_settings(monkeypatch):
    """Opening replay must not seed a curated ladder just because live uses one."""
    frame = _synthetic_days(days=6, seed=167)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    monkeypatch.setattr(
        desk, "load_settings", lambda: {"nifty_level_tracks": ["curated"]}
    )
    payload = desk.replay_payload()
    assert payload["ok"] is True, payload.get("error")
    assert payload["tracks"]["enabled"] == ["auto"]
    assert "curated" not in payload["tracks"]
    assert set(payload["steps"][-1]["tracks"]) == {"auto"}
    _assert_json_safe(payload)


def test_replay_curated_track_degrades_when_the_level_store_is_corrupt(
    monkeypatch, caplog
):
    """A corrupt level store costs the replay its curated track, never the run."""
    frame = _synthetic_days(days=6, seed=173)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    levels_mod.LEVELS_STORE_FILE.parent.mkdir(parents=True, exist_ok=True)
    levels_mod.LEVELS_STORE_FILE.write_text("{ not valid json", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="services.nifty_desk"):
        payload = desk.replay_payload(tracks="auto,curated")

    assert payload["ok"] is True, payload.get("error")
    assert payload["tracks"]["enabled"] == ["auto"]
    assert "curated" not in payload["tracks"]
    assert set(payload["steps"][-1]["tracks"]) == {"auto"}
    assert payload["traces"]["by_variant"].keys() == {"auto"}
    _assert_json_safe(payload)


def test_levels_context_replay_anchors_the_band_to_that_session(monkeypatch):
    """A historical editor session validates prices against its own close."""
    frame = _synthetic_days(days=6, seed=163)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    day = frame["timestamp"].iloc[2].date()
    day_rows = frame[frame["timestamp"].dt.date == day]
    day_close = float(day_rows["close"].iloc[-1])
    live_close = float(frame["close"].iloc[-1])
    assert abs(day_close - live_close) > 5.0

    context = desk.levels_context(session_date=day.isoformat(), source="replay")
    assert context["ok"] is True, context.get("error")
    assert context["session"] == day.isoformat()
    assert context["spot"] == pytest.approx(day_close, abs=0.01)

    seeded = levels_mod.seed_session(day, context["ladder"], force=True)
    assert seeded["ok"] is True
    accepted = levels_mod.add_level(
        day, day_close + 40.0, tag="HIST", spot=context["spot"]
    )
    assert accepted["ok"] is True, accepted.get("error")
    # The level store keeps the historical session separate from today.
    state = levels_mod.levels_state(day, context["ladder"], context["spot"])
    assert state["session"] == day.isoformat()
    assert any(
        abs(item["price"] - (day_close + 40.0)) < 0.01
        for item in state["curated"]["items"]
    )



    frame = _synthetic_days(days=12, seed=13)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)

    payload = desk.replay_payload()
    assert payload["ok"] is True, payload.get("error")
    _assert_json_safe(payload)

    assert payload["session"] in {
        item["date"] for item in payload["options"]["sessions"]
    }
    assert payload["character"] == "all"
    assert payload["scenario"] == "mixed"
    assert payload["data_source"] == "cache"
    assert payload["options"]["data_source"] == "cache"
    assert payload["session_label"].endswith("2026")

    bars = payload["bars"]
    steps = payload["steps"]
    assert len(bars) == len(steps) == 75
    assert bars[0]["time"] < bars[-1]["time"]
    assert all(isinstance(bar["time"], int) for bar in bars)
    assert all(
        {"time", "open", "high", "low", "close"} == set(bar) for bar in bars
    )

    previous_time = None
    previous_marker_count = 0
    for index, step in enumerate(steps):
        assert step["i"] == index
        assert isinstance(step["time"], str) and len(step["time"]) == 5
        if previous_time is not None:
            assert step["time"] >= previous_time
        previous_time = step["time"]
        assert isinstance(step["price"], float)
        assert isinstance(step["levels"], list)
        assert isinstance(step["markers"], list)
        # Markers are cumulative for the bar.
        assert len(step["markers"]) >= previous_marker_count
        previous_marker_count = len(step["markers"])
        assert all(
            level["style"] in {"solid", "dashed"} for level in step["levels"]
        )

        chain = step["chain"]
        assert chain["rows"], f"step {index} has no chain rows"
        assert chain["step"] > 0
        assert any(row["atm"] for row in chain["rows"])
        assert "Synthetic OI" in chain["note"]
        assert set(chain["totals"]) == {"call_oi", "put_oi"}
        for row in chain["rows"]:
            assert set(row) == {
                "strike",
                "call_oi",
                "put_oi",
                "call_oi_chg",
                "put_oi_chg",
                "call_ltp",
                "put_ltp",
                "call_iv",
                "put_iv",
                "atm",
                "max_pain",
            }
            # Replay uses the fixed synthetic baseline, not the live chain IV.
            if row["call_iv"] is not None:
                assert row["call_iv"] == pytest.approx(15.0)

        phases = step["phases"]
        assert set(phases) == {"phase1", "phase2", "phase3"}
        assert set(phases["phase3"]["ce"]) == {
            "gate",
            "strike",
            "diff",
            "threshold",
            "detail",
            "scope",
            "setup_time",
            "setup_state",
        }

        paper = step["paper"]
        assert set(paper) == {
            "open_trade",
            "realized_r",
            "closed_trades",
            "trades",
        }
        assert paper["closed_trades"] == len(paper["trades"])

        for event in step["events"]:
            assert set(event) == {
                "time",
                "kind",
                "side",
                "text",
                "phase",
                "status",
                "variant",
                "level",
                "price",
            }
            assert event["variant"] in {"auto", "curated"}
            assert event["phase"] in {1, 2, 3}
            assert event["kind"] in {
                "levels",
                "breakout",
                "armed",
                "trigger",
                "blocked",
                "wick",
                "expired",
                "invalidated",
                "gate",
            }

    summary = payload["summary"]
    assert summary["bars"] == 75
    assert summary["trades"] >= 0
    assert isinstance(summary["realized_r"], float)

    traces = payload["traces"]
    assert traces["data_source"] == "replay"
    assert traces["counts"]["total"] == len(traces["items"])
    for trace in traces["items"]:
        assert trace["side"] in {"CE", "PE"}
        assert trace["phase3"]["source"] in {"replay", "none"}
        phase2 = trace["phase2"]
        for node_key in ("breakout", "armed", "wick", "trigger", "end"):
            node = phase2.get(node_key)
            if not node:
                continue
            assert isinstance(node["bar"], int)
            assert 0 <= node["bar"] < len(steps)
            assert steps[node["bar"]]["time"] == node["time"]
            assert node["epoch"] == bars[node["bar"]]["time"]
        trigger = phase2.get("trigger")
        if trigger:
            step = steps[trigger["bar"]]
            side = trace["side"].lower()
            gate = trace["phase3"]["gate"]
            if gate in {"PASS", "BLOCK"}:
                assert step["phases"]["phase3"][side]["gate"] == gate
            assert step["phases"]["phase2"][side]["last"]["time"] == trigger["time"]
            assert step["phases"]["phase2"][side]["state"] == "triggered"

    # The options block is exactly the replay_options() payload.
    assert payload["options"] == desk.replay_options()

    # Scenario / character / date selection is honoured for real sessions.
    pinned = desk.replay_payload("2026-10-05", "trend_up", "expiry_pin")
    assert pinned["ok"] is True
    assert pinned["session"] == "2026-10-05"
    assert pinned["character"] == "trend_up"
    assert pinned["scenario"] == "expiry_pin"
    assert "Expiry pin" in pinned["steps"][0]["chain"]["note"]
    _assert_json_safe(pinned)

    # A supplied-but-unknown session is an error, not a silent substitution
    # with a different day's replay (A6); the fallback only applies when the
    # caller omits the session (covered by the default call above).
    for unknown in ("not-a-date", "1999-01-01"):
        missing = desk.replay_payload(unknown, "nonsense", "nonsense")
        assert missing["ok"] is False, unknown
        assert missing["steps"] == [] and missing["bars"] == []
        assert missing["session"] is None
        assert missing["error"]
        assert missing["character"] == "all"
        assert missing["scenario"] == "mixed"
        _assert_json_safe(missing)


def test_replay_payload_synthetic_fallback_when_no_cache():
    payload = desk.replay_payload()
    assert payload["ok"] is True, payload.get("error")
    assert len(payload["bars"]) == len(payload["steps"]) >= 1
    assert payload["session"]
    assert payload["data_source"] == "synthetic"
    assert payload["options"]["data_source"] == "synthetic"
    _assert_json_safe(payload)
    assert desk.replay_options()["data_source"] == "synthetic"


def test_live_payload_graceful_when_no_data_at_all():
    payload = desk.live_payload()  # no cache, no token, no chain
    assert payload["ok"] is False
    assert isinstance(payload["error"], str) and payload["error"]
    assert payload["chart"]["candles"] == []
    assert payload["chart"]["meta"]["bars"] == 0
    assert payload["chain"]["rows"] == []
    assert payload["paper"]["open_trade"] is None
    _assert_json_safe(payload)


def test_replay_graceful_when_no_data_at_all(monkeypatch):
    monkeypatch.setattr(desk, "_synthetic_replay_frame", lambda: desk._empty_frame())

    options = desk.replay_options()
    assert options["ok"] is False
    assert options["sessions"] == []
    assert options["error"]
    _assert_json_safe(options)

    payload = desk.replay_payload()
    assert payload["ok"] is False
    assert payload["steps"] == [] and payload["bars"] == []
    assert payload["summary"]["bars"] == 0
    assert payload["error"]
    _assert_json_safe(payload)


def test_reload_caches_clears_state(monkeypatch):
    monkeypatch.setattr(desk, "_cached_5m", lambda: _synthetic_days(days=5, seed=17))
    assert desk.live_payload()["ok"] is True
    assert desk._PATTERN_CACHE and desk._SESSION_META_CACHE
    desk.reload_caches()
    assert desk._PATTERN_CACHE == {}
    assert desk._REPLAY_CACHE == {}
    assert desk._SESSION_META_CACHE == {}
    assert desk._FRAME_CACHE == {}
    assert desk._current_chain() is None


def test_synthetic_oi_is_scenario_directional():
    atm = desk.at_money_strike(25_000, 50)
    put_frame = desk._synthetic_oi_table(
        25_000, base_oi=50, base_iv=0.15, scenario="put_buildup", step=50
    )
    put_row = put_frame[put_frame["strike"] == atm].iloc[0]
    assert put_row["put_oi"] > put_row["call_oi"]
    assert put_row["put_tick"] != 0.0

    call_frame = desk._synthetic_oi_table(
        25_000, base_oi=50, base_iv=0.15, scenario="call_buildup", step=50
    )
    call_row = call_frame[call_frame["strike"] == atm].iloc[0]
    assert call_row["call_oi"] > call_row["put_oi"]
    assert len(put_frame) == len(call_frame) == 17
    assert put_frame["call_oi_change"].equals(put_frame["call_tick"])


def test_live_payload_has_no_fill_basis_selector(monkeypatch):
    """Lab cases 15/16 decision: the live payload no longer exposes a basis."""
    frame = _synthetic_days(days=3, seed=19)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    payload = desk.live_payload()
    assert payload["ok"] is True
    assert "trigger" not in payload
    _assert_json_safe(payload)


def test_live_payload_oi_threshold_option(monkeypatch):
    frame = _synthetic_days(days=3, seed=19)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    payload = desk.live_payload(oi_threshold=15)
    assert payload["ok"] is True
    assert payload["oi_gate"]["threshold"] == 15.0
    assert payload["oi_gate"]["options"] == [12.0, 15.0]
    for side in ("ce", "pe"):
        assert payload["phases"]["phase3"][side]["threshold"] == 15.0
    assert payload["traces"]["oi_threshold"] == 15.0
    assert (
        desk._normalise_live_oi_threshold("nonsense")
        == desk.DEFAULT_LIVE_OI_THRESHOLD
    )
    _assert_json_safe(payload)


def test_live_frame_persists_fetched_intraday(monkeypatch):
    frame = _synthetic_days(days=1, seed=23)
    monkeypatch.setattr(desk, "token_status", lambda: "found")
    monkeypatch.setattr(desk, "_cached_5m", lambda: desk._empty_frame())
    monkeypatch.setattr(desk, "fetch_intraday", lambda *args, **kwargs: frame)

    calls = []

    def _record(df, symbol, unit, interval):
        calls.append((df.copy(), symbol, unit, interval))
        return len(df)

    monkeypatch.setattr(desk, "save_intraday_cache", _record)
    merged, source = desk._live_frame(True)

    assert source == "live"
    assert len(merged) == len(frame)
    assert len(calls) == 1
    saved, symbol, unit, interval = calls[0]
    assert symbol == "NIFTY50"
    assert (unit, interval) == ("minutes", 5)
    assert saved["timestamp"].equals(frame["timestamp"])


def test_live_frame_survives_intraday_persist_failure(monkeypatch):
    frame = _synthetic_days(days=1, seed=29)
    monkeypatch.setattr(desk, "token_status", lambda: "found")
    monkeypatch.setattr(desk, "_cached_5m", lambda: desk._empty_frame())
    monkeypatch.setattr(desk, "fetch_intraday", lambda *args, **kwargs: frame)

    def _fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(desk, "save_intraday_cache", _fail)
    merged, source = desk._live_frame(True)

    assert source == "live"
    assert len(merged) == len(frame)


def test_module_source_has_no_web_or_ui_imports():
    source = (ROOT / "services" / "nifty_desk.py").read_text(encoding="utf-8").lower()
    assert "import streamlit" not in source
    assert "streamlit" not in source
    assert "import flask" not in source
    assert "from flask" not in source


def test_phase2_lifecycle_event_survives_expiry():
    """An expired setup must stay visible on the Phase-2 payload."""
    times = pd.to_datetime(
        [
            "2026-11-23 12:30:00+05:30",
            "2026-11-23 12:35:00+05:30",
            "2026-11-23 12:40:00+05:30",
        ]
    )
    bars = pd.DataFrame(
        {
            "timestamp": times,
            "open": [100.0, 100.5, 100.2],
            "high": [101.0, 101.2, 100.5],
            "low": [99.5, 99.8, 99.9],
            "close": [100.5, 100.0, 100.1],
            "volume": 0.0,
        }
    )
    states = [
        PhaseState(
            idx=0,
            time=times[0],
            ce_state=1,
            ce_level=100.0,
            ce_pb_high=None,
            ce_pb_low=None,
            pe_state=0,
            pe_level=None,
            pe_pb_high=None,
            pe_pb_low=None,
            ce_event={"kind": "breakout", "level": 100.0, "price": None},
        ),
        PhaseState(
            idx=1,
            time=times[1],
            ce_state=2,
            ce_level=100.0,
            ce_pb_high=101.0,
            ce_pb_low=99.5,
            pe_state=0,
            pe_level=None,
            pe_pb_high=None,
            pe_pb_low=None,
            ce_event={"kind": "armed", "level": 100.0, "price": 101.0},
        ),
        PhaseState(
            idx=2,
            time=times[2],
            ce_state=0,
            ce_level=None,
            ce_pb_high=None,
            ce_pb_low=None,
            pe_state=0,
            pe_level=None,
            pe_pb_high=None,
            pe_pb_low=None,
            ce_event={
                "kind": "expired",
                "level": 100.0,
                "price": None,
                "reason": "no trigger within 1 bar(s)",
            },
        ),
    ]
    events = desk._events_for_states(states, bars, start_local=0)
    assert [event["kind"] for event in events] == ["breakout", "armed", "expired"]
    assert all(event["phase"] == 2 for event in events)

    side = desk._phase2_side(states[-1], "CE", events[-1])
    assert side["active"] is False
    assert side["state"] == "expired"
    assert side["last"]["kind"] == "expired"
    assert "expired" in side["detail"].lower()
    assert "12:40" in side["detail"]


def test_gate_payload_marks_last_setup_scope():
    """Phase 3 must answer for the last setup, not say WAITING."""
    config = Nifty3PConfig(
        oi_mode=OI_MODE_LADDER,
        oi_threshold=7.0,
        oi_strike_band=100.0,
        oi_require_near=True,
    )
    rows = [OIRow(strike=25500.0, put_oi=60.0, call_oi=40.0)]
    gate = evaluate_oi_gate("CE", 25515.7, config, rows)
    payload = desk._gate_payload(
        gate,
        "CE",
        7.0,
        None,
        True,
        last_event={"time": "12:20", "kind": "expired", "level": 25515.7},
        scope="last",
    )
    assert payload["gate"] == "PASS"
    assert payload["scope"] == "last"
    assert payload["setup_time"] == "12:20"
    assert payload["setup_state"] == "expired"
    assert "last setup" in payload["detail"]


def test_phases_payload_exposes_active_and_last_setup():
    config = Nifty3PConfig(
        oi_mode=OI_MODE_LADDER,
        oi_threshold=7.0,
        oi_strike_band=100.0,
        oi_require_near=True,
    )
    stamp = pd.Timestamp("2026-11-23 12:30:00+05:30")
    active = PhaseState(
        idx=0,
        time=stamp,
        ce_state=2,
        ce_level=25515.7,
        ce_pb_high=25533.6,
        ce_pb_low=25512.0,
        pe_state=0,
        pe_level=None,
        pe_pb_high=None,
        pe_pb_low=None,
        ce_event={"kind": "armed", "level": 25515.7, "price": 25533.6},
    )
    last_ce = {
        "phase": 2,
        "kind": "armed",
        "status": "armed",
        "time": "12:30",
        "text": "CE pullback armed @ 25,533.60",
        "level": 25515.7,
        "price": 25533.6,
    }
    phases = desk._phases_payload(
        None, active, [], 25520.0, config, 5.0, last_events={"CE": last_ce}
    )
    assert phases["phase2"]["active_sides"] == ["CE"]
    assert phases["phase2"]["ce"]["active"] is True
    assert phases["phase2"]["ce"]["since"] == "12:30"

    rows = [OIRow(strike=25500.0, put_oi=60.0, call_oi=40.0)]
    gate = evaluate_oi_gate("PE", 25515.7, config, rows)
    expired = PhaseState(
        idx=1,
        time=stamp,
        ce_state=0,
        ce_level=None,
        ce_pb_high=None,
        ce_pb_low=None,
        pe_state=0,
        pe_level=None,
        pe_pb_high=None,
        pe_pb_low=None,
    )
    last_pe = {
        "phase": 2,
        "kind": "expired",
        "status": "expired",
        "time": "12:40",
        "text": "PE setup expired · no trigger within 1 bar(s)",
        "level": 25515.7,
        "price": None,
    }
    phases = desk._phases_payload(
        None,
        expired,
        rows,
        25513.0,
        config,
        5.0,
        None,
        gate,
        last_events={"PE": last_pe},
    )
    assert phases["phase2"]["pe"]["state"] == "expired"
    assert phases["phase3"]["pe"]["scope"] == "last"
    assert phases["phase3"]["pe"]["setup_time"] == "12:40"


# ─────────────────────────────────────────────────────────────────────────────
# Regression tests for the FIX-A audit findings
# ─────────────────────────────────────────────────────────────────────────────


def test_live_payload_fallback_keeps_shape_when_desk_raises(monkeypatch):
    """A1/L1: the documented 'never raises' degrade path must return ok=False."""

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated desk failure")

    monkeypatch.setattr(desk, "_live_payload", _boom)
    payload = desk.live_payload(tracks=["auto"])

    assert payload["ok"] is False
    assert "simulated desk failure" in payload["error"]
    assert payload["chart"]["candles"] == []
    assert payload["chart"]["meta"]["bars"] == 0
    assert payload["tracks"]["enabled"] == ["auto"]
    assert payload["levels_state"]["session"] is None
    assert payload["levels_state"]["counts"]["curated"] == 0
    assert payload["paper"]["open_trade"] is None
    assert payload["chain"]["rows"] == []
    assert isinstance(payload["events"], list)
    assert payload["ticker"]["vix"] is None
    assert payload["market_open"] is False
    _assert_json_safe(payload)


def test_fresh_chain_spot_is_used_for_the_hero_price(monkeypatch):
    """L2: a genuinely live, same-session chain keeps supplying the spot."""
    frame = _session_frame(5)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    monkeypatch.setattr(desk, "_market_open", lambda now=None: True)
    monkeypatch.setattr(desk, "token_status", lambda: "found")
    monkeypatch.setattr(
        desk,
        "fetch_option_chain",
        lambda *args, **kwargs: parse_option_chain(fixture_payload()),
    )
    monkeypatch.setattr(desk, "fetch_expiries", lambda *args, **kwargs: [])

    payload = desk.live_payload(force=True)
    assert payload["ok"] is True, payload.get("error")
    assert payload["chain"]["source"] == "live"
    assert payload["ticker"]["spot_source"] == "chain"
    assert payload["ticker"]["spot"] == pytest.approx(25620.0)
    _assert_json_safe(payload)


def test_stale_chain_spot_falls_back_to_the_candle_close(monkeypatch):
    """L2: a stale OI snapshot must not override the trusted candle close."""
    frame = _session_frame(5)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    monkeypatch.setattr(desk, "_market_open", lambda now=None: True)
    monkeypatch.setattr(desk, "token_status", lambda: "found")
    stale_chain = parse_option_chain(fixture_payload())
    stale_chain.fetched_at = datetime.now(IST) - timedelta(minutes=30)
    monkeypatch.setattr(
        desk, "fetch_option_chain", lambda *args, **kwargs: stale_chain
    )
    monkeypatch.setattr(desk, "fetch_expiries", lambda *args, **kwargs: [])

    payload = desk.live_payload(force=True)
    assert payload["ok"] is True, payload.get("error")
    assert payload["chain"]["source"] == "stale"
    assert payload["ticker"]["spot_source"] == "candle"
    assert payload["ticker"]["spot"] == pytest.approx(
        float(frame["close"].iloc[-1])
    )
    _assert_json_safe(payload)


def test_vix_as_of_reports_the_cached_bar_date(monkeypatch, tmp_path):
    """L3: the VIX value carries its date, and a missing file never crashes."""
    vix_file = tmp_path / "INDIAVIX_days1.csv"
    vix_file.write_text(
        "timestamp,open,high,low,close,volume\n"
        "2026-11-19 00:00:00+05:30,15.57,16.9,15.52,16.11,0\n"
        "2026-11-20 00:00:00+05:30,16.11,17.56,15.03,17.32,0\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(desk, "VIX_DAILY_FILE", vix_file)
    monkeypatch.setattr(desk, "_cached_vix_close", _REAL_VIX_CLOSE)
    desk.reload_caches()
    assert desk._cached_vix_close() == pytest.approx(17.32)
    assert desk._cached_vix_as_of() == "2026-11-20"

    frame = _synthetic_days(days=3, seed=79)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    payload = desk.live_payload()
    assert payload["ticker"]["vix"] == pytest.approx(17.32)
    assert payload["ticker"]["vix_as_of"] == "2026-11-20"
    _assert_json_safe(payload)

    monkeypatch.setattr(desk, "VIX_DAILY_FILE", tmp_path / "missing.csv")
    desk.reload_caches()
    assert desk._cached_vix_close() is None
    assert desk._cached_vix_as_of() is None


def test_candle_stale_flags_an_old_intraday_frame(monkeypatch):
    """L4: an old in-memory frame stays 'cache'-sourced but is marked stale."""
    old_frame = _session_frame(20)
    monkeypatch.setattr(desk, "_cached_5m", lambda: old_frame)
    monkeypatch.setattr(desk, "_market_open", lambda now=None: True)
    payload = desk.live_payload()
    assert payload["ok"] is True, payload.get("error")
    # candle_source semantics are unchanged; only the additive flag is new.
    assert payload["ticker"]["candle_source"] == "cache"
    assert payload["ticker"]["candle_stale"] is True

    desk.reload_caches()
    fresh_frame = _session_frame(6)
    monkeypatch.setattr(desk, "_cached_5m", lambda: fresh_frame)
    fresh = desk.live_payload()
    assert fresh["ticker"]["candle_source"] == "cache"
    assert fresh["ticker"]["candle_stale"] is False


def test_intraday_fetch_is_negatively_cached(monkeypatch):
    """L6: failed/empty intraday fetches back off instead of hammering Upstox."""
    calls: list[int] = []

    def _failing_fetch(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("upstream down")

    monkeypatch.setattr(desk, "token_status", lambda: "found")
    monkeypatch.setattr(desk, "_market_open", lambda now=None: True)
    monkeypatch.setattr(desk, "fetch_intraday", _failing_fetch)
    monkeypatch.setattr(desk, "fetch_expiries", lambda *args, **kwargs: [])

    first = desk.live_payload()
    second = desk.live_payload()
    assert first["ok"] is False and second["ok"] is False
    assert len(calls) == 1, "a failed poll was retried before the backoff window"

    # The explicit refresh path must always bypass the negative cache.
    desk.live_payload(force=True)
    assert len(calls) == 2

    with desk._CACHE_LOCK:
        desk._INTRADAY_STATE["attempt_at"] = datetime.now(IST) - timedelta(
            seconds=desk._INTRADAY_ERROR_RETRY_SECONDS + 1
        )
    desk.live_payload()
    assert len(calls) == 3

    # Closed market: the documented first fetch still happens once, then backs off.
    desk.reload_caches()
    calls.clear()
    monkeypatch.setattr(desk, "_market_open", lambda now=None: False)
    desk.live_payload()
    desk.live_payload()
    assert len(calls) == 1


def test_merge_frames_lets_the_fresh_row_win():
    """L8: a revised bar from the fresh fetch replaces the cached duplicate."""
    stamp = pd.Timestamp("2026-12-01 10:00:00", tz=IST)
    base = pd.DataFrame(
        {
            "timestamp": [stamp],
            "open": [1.0],
            "high": [1.0],
            "low": [1.0],
            "close": [1.5],
            "volume": [0.0],
        }
    )
    fresh = pd.DataFrame(
        {
            "timestamp": [stamp],
            "open": [9.0],
            "high": [9.0],
            "low": [9.0],
            "close": [9.0],
            "volume": [0.0],
        }
    )
    merged = desk._merge_frames(base, fresh)
    assert len(merged) == 1
    assert float(merged["close"].iloc[0]) == pytest.approx(9.0)


def test_ensure_expiries_prunes_expired_dates_and_honours_force(monkeypatch):
    """L9: expired dates are pruned and force refetches the expiry list."""
    today = datetime.now(IST).date()
    past = (today - timedelta(days=7)).isoformat()
    future = (today + timedelta(days=7)).isoformat()
    calls: list[int] = []

    def _fake_fetch(*args, **kwargs):
        calls.append(1)
        return [past, future]

    monkeypatch.setattr(desk, "token_status", lambda: "found")
    monkeypatch.setattr(desk, "fetch_expiries", _fake_fetch)

    assert desk._ensure_expiries() == [future]
    assert len(calls) == 1
    assert desk._ensure_expiries() == [future]
    assert len(calls) == 1, "a fresh future expiry list should be reused"
    assert desk._ensure_expiries(force=True) == [future]
    assert len(calls) == 2, "force must refetch the expiry list"

    # A cache holding only expired dates is pruned and refetched; a failing
    # refetch still answers with the (now empty) cache instead of raising.
    with desk._CACHE_LOCK:
        desk._EXPIRY_CACHE = [past, future]
    monkeypatch.setattr(
        desk,
        "fetch_expiries",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("down")),
    )
    assert desk._ensure_expiries() == [future]

    with desk._CACHE_LOCK:
        desk._EXPIRY_CACHE = [past]
    assert desk._ensure_expiries() == []


def test_synthetic_chain_payload_marks_the_max_pain_strike():
    """P1: the synthetic fallback derives max pain and flags its row."""
    frame = desk._synthetic_oi_table(
        25_000.0, base_oi=50.0, base_iv=0.15, scenario="pin", step=0
    )
    payload = desk._chain_payload(
        frame,
        spot=25_000.0,
        expiry=None,
        note="Synthetic",
        default_iv_pct=15.0,
    )
    assert payload["max_pain"] is not None
    flagged = [row for row in payload["rows"] if row["max_pain"]]
    assert len(flagged) == 1
    assert flagged[0]["strike"] == pytest.approx(payload["max_pain"])


def test_live_chart_covers_eight_sessions(monkeypatch):
    """P2: the chart window is deep enough for the 4D/8D range pills."""
    frame = _synthetic_days(days=12, seed=71)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)

    payload = desk.live_payload()
    chart = payload["chart"]
    assert desk.MAX_CHART_BARS >= 8 * 75
    assert chart["meta"]["bars"] == desk.MAX_CHART_BARS
    assert len(chart["candles"]) == desk.MAX_CHART_BARS
    expected_days = {
        stamp.date() for stamp in frame["timestamp"].tail(desk.MAX_CHART_BARS)
    }
    shown_days = {
        pd.Timestamp(item["time"], unit="s").date() for item in chart["candles"]
    }
    assert shown_days == expected_days
    assert len(shown_days) >= 8
    _assert_json_safe(payload)


def test_armed_phase2_quotes_the_buffered_trigger_level():
    """P4: the armed card quotes pullback +/- trig_buf, the real trigger."""
    stamp = pd.Timestamp("2026-11-23 12:30:00+05:30")
    config = Nifty3PConfig(oi_mode=OI_MODE_LADDER, trig_buf=2.0)
    armed = PhaseState(
        idx=0,
        time=stamp,
        ce_state=2,
        ce_level=25515.7,
        ce_pb_high=25533.6,
        ce_pb_low=25512.0,
        pe_state=2,
        pe_level=25515.7,
        pe_pb_high=25533.6,
        pe_pb_low=25512.0,
    )
    phases = desk._phases_payload(None, armed, [], 25520.0, config, 5.0)
    assert "Trigger above 25,535.60" in phases["phase2"]["ce"]["detail"]
    assert "Trigger below 25,510.00" in phases["phase2"]["pe"]["detail"]


def test_base_oi_clamps_implausible_iv():
    """P6: a 226 % ATM IV must not reach the synthetic premium pricing."""
    chain = parse_option_chain(fixture_payload())
    chain.rows["call_iv"] = 226.56
    chain.rows["put_iv"] = 226.56
    _base_oi, base_iv = desk._base_oi(chain)
    assert base_iv == pytest.approx(1.2)
    assert 0.05 <= base_iv <= 1.2

    chain.rows["call_iv"] = 0.02
    chain.rows["put_iv"] = 0.02
    assert desk._base_oi(chain)[1] == pytest.approx(0.05)


def test_end_of_data_trade_is_reported_as_open(monkeypatch):
    """E6: an end_of_data mark is an open position, not a realised close."""
    frame = _synthetic_days(days=3, seed=53)
    last_ts = frame["timestamp"].iloc[-1]
    day = last_ts.date()
    last_close = float(frame["close"].iloc[-1])
    ladder = Ladder(
        levels=[Level(price=last_close, tag="D", depth=1, touches=2, major=True)],
        aux=[],
        close=last_close,
        built_at=last_ts,
        tree_count=1,
        anchors=Anchors(
            weekly_high=last_close + 100.0,
            weekly_low=last_close - 100.0,
            daily_high=last_close + 50.0,
            daily_low=last_close - 50.0,
            micro_high=last_close + 25.0,
            micro_low=last_close - 25.0,
        ),
    )
    signal = Signal(
        side="CE",
        signal_idx=len(frame) - 1,
        signal_time=last_ts,
        level=last_close,
        entry=last_close - 15.0,
        stop=last_close - 35.0,
        target=last_close + 45.0,
        risk=20.0,
        breakout_idx=len(frame) - 2,
        pullback_idx=len(frame) - 2,
    )
    pattern = PatternResult(
        signals=[signal],
        blocked_ce=0,
        blocked_pe=0,
        ladders={day: ladder},
        last_ladder=ladder,
        bars=len(frame),
        states=[],
    )
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    monkeypatch.setattr(desk, "simulate_patterns", lambda *args, **kwargs: pattern)

    payload = desk.live_payload()
    assert payload["ok"] is True, payload.get("error")
    paper = payload["paper"]
    assert paper["open_trade"] is not None
    assert paper["open_trade"]["state"] == "open"
    assert paper["closed_trades"] == 0
    assert paper["realized_r"] == pytest.approx(0.0)
    assert any(
        str(level["title"]).endswith("entry") for level in payload["chart"]["levels"]
    )
    _assert_json_safe(payload)


def test_pattern_cache_key_includes_the_curated_ladder_rows():
    """S6: the override ladder content must be part of the pattern cache key."""
    frame = _synthetic_days(days=3, seed=61)
    day = frame["timestamp"].iloc[-1].date()
    auto = desk._auto_ladder_for(frame, day)
    assert auto is not None

    def _override(price: float) -> Ladder:
        return Ladder(
            levels=[Level(price=price, tag="T", depth=1, touches=2, major=True)],
            aux=[],
            close=auto.close,
            built_at=auto.built_at,
            tree_count=auto.tree_count,
            anchors=auto.anchors,
        )

    first, _ = desk._pattern_for(
        frame,
        "live",
        variant="curated",
        revision=5,
        ladder_overrides={day: _override(26_000.0)},
    )
    second, _ = desk._pattern_for(
        frame,
        "live",
        variant="curated",
        revision=5,
        ladder_overrides={day: _override(24_000.0)},
    )
    assert first is not second
    assert first.ladders[day].levels[0].price == pytest.approx(26_000.0)
    assert second.ladders[day].levels[0].price == pytest.approx(24_000.0)


def test_replay_is_deterministic_regardless_of_the_live_chain(monkeypatch):
    """R1: the same historical session must replay identically without a chain."""
    frame = _synthetic_days(days=6, seed=83)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)

    baseline = desk.replay_payload()
    assert baseline["ok"] is True, baseline.get("error")

    live_chain = parse_option_chain(fixture_payload())
    live_chain.rows["call_oi"] = live_chain.rows["call_oi"] * 2.4
    live_chain.rows["put_oi"] = live_chain.rows["put_oi"] * 2.4
    live_chain.rows["call_iv"] = 226.56
    live_chain.rows["put_iv"] = 226.56
    monkeypatch.setattr(desk, "_current_chain", lambda: live_chain)
    with desk._CACHE_LOCK:
        desk._REPLAY_CACHE.clear()

    again = desk.replay_payload()
    assert again["ok"] is True
    assert again["summary"] == baseline["summary"]
    for index in (0, len(baseline["steps"]) // 2, len(baseline["steps"]) - 1):
        assert (
            again["steps"][index]["chain"]["totals"]
            == baseline["steps"][index]["chain"]["totals"]
        )
        assert (
            again["steps"][index]["phases"]["phase3"]
            == baseline["steps"][index]["phases"]["phase3"]
        )
    _assert_json_safe(again)


# ─────────────────────────────────────────────────────────────────────────────
# E2/E9 — per-bar Phase-2 event tuples (wick breach + same-bar transition)
# ─────────────────────────────────────────────────────────────────────────────


def _wick_and_invalidation_state(with_events: bool) -> tuple[PhaseState, int, int]:
    """A bar that wick-breached the trigger and invalidated on the same bar."""
    frame = _synthetic_days(days=3, seed=97)
    day = frame["timestamp"].iloc[-1].date()
    positions = np.flatnonzero((frame["timestamp"].dt.date == day).to_numpy())
    session_start = int(positions[0])
    local = 10
    global_idx = session_start + local
    level = 26_000.0
    trigger = level + 1.0
    wick = {
        "kind": "wick",
        "level": level,
        "price": trigger,
        "reason": (
            f"wick broke {trigger:,.2f} but close 25,990.00 was not green"
        ),
    }
    transition = {
        "kind": "invalidated",
        "level": level,
        "price": 25_985.0,
        "reason": "close 25,985.00 below pullback low 25,990.00",
    }
    state = PhaseState(
        idx=global_idx,
        time=frame["timestamp"].iloc[global_idx],
        ce_state=0,
        ce_level=None,
        ce_pb_high=None,
        ce_pb_low=None,
        pe_state=0,
        pe_level=None,
        pe_pb_high=None,
        pe_pb_low=None,
        ce_event=transition,
        ce_events=(wick, transition) if with_events else (),
    )
    return state, session_start, global_idx


def test_phase2_per_bar_events_are_emitted_in_order():
    """Every event of a bar is logged: wick first, then the transition."""
    state, session_start, global_idx = _wick_and_invalidation_state(
        with_events=True
    )
    frame = _synthetic_days(days=3, seed=97)
    bars = frame.iloc[session_start:].reset_index(drop=True)
    events = desk._events_for_states([state], bars, start_local=session_start)

    assert [event["kind"] for event in events] == ["wick", "invalidated"]
    assert all(event["phase"] == 2 and event["side"] == "CE" for event in events)
    stamp = bars["timestamp"].iloc[global_idx - session_start].strftime("%H:%M")
    assert all(event["time"] == stamp for event in events)
    assert events[0]["price"] == pytest.approx(26_001.0)
    assert events[0]["text"]
    assert events[1]["text"]
    # The Phase-2 card quotes the transition, never the wick, on such a bar.
    assert desk._last_phase2_event(events, "CE")["kind"] == "invalidated"
    assert desk._last_phase2_event(events, "PE") is None

    # Hand-built/legacy snapshots only carry the single legacy slot.
    legacy = _wick_and_invalidation_state(with_events=False)[0]
    legacy_events = desk._events_for_states(
        [legacy], bars, start_local=session_start
    )
    assert [event["kind"] for event in legacy_events] == ["invalidated"]


def test_intrabar_wick_breach_reaches_the_payload(monkeypatch):
    """A wick-only breach must reach the event log without changing paper R."""
    frame = _synthetic_days(days=3, seed=97)
    last_ts = frame["timestamp"].iloc[-1]
    day = last_ts.date()
    last_close = float(frame["close"].iloc[-1])
    signal = Signal(
        side="CE",
        signal_idx=len(frame) - 1,
        signal_time=last_ts,
        level=last_close,
        entry=last_close - 15.0,
        stop=last_close - 35.0,
        target=last_close + 45.0,
        risk=20.0,
        breakout_idx=len(frame) - 2,
        pullback_idx=len(frame) - 2,
    )

    def _payload(with_events: bool) -> dict:
        state = _wick_and_invalidation_state(with_events=with_events)[0]
        pattern = PatternResult(
            signals=[signal],
            blocked_ce=0,
            blocked_pe=0,
            ladders={},
            last_ladder=None,
            bars=len(frame),
            states=[state],
        )
        monkeypatch.setattr(
            desk, "simulate_patterns", lambda *args, **kwargs: pattern
        )
        monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
        with desk._CACHE_LOCK:
            desk._PATTERN_CACHE.clear()
        payload = desk.live_payload(tracks=["auto"])
        assert payload["ok"] is True, payload.get("error")
        _assert_json_safe(payload)
        return payload

    legacy = _payload(with_events=False)
    with_wick = _payload(with_events=True)

    legacy_kinds = [
        event["kind"]
        for event in legacy["events"]
        if event["phase"] == 2 and event["side"] == "CE"
    ]
    kinds = [
        event["kind"]
        for event in with_wick["events"]
        if event["phase"] == 2 and event["side"] == "CE"
    ]
    assert "wick" not in legacy_kinds
    assert kinds == ["wick", "invalidated"], kinds

    # The extra log row is visibility-only: signals and paper P&L are untouched.
    assert (
        with_wick["tracks"]["auto"]["signals"]
        == legacy["tracks"]["auto"]["signals"]
    )
    assert with_wick["paper"] == legacy["paper"]
    assert with_wick["paper"]["open_trade"] is not None
    # The Phase-2 card still quotes the invalidation, not the wick.
    assert with_wick["phases"]["phase2"]["ce"]["label"] == "Invalidated"
    assert with_wick["phases"]["phase2"]["ce"]["state"] == "invalidated"


# ─────────────────────────────────────────────────────────────────────────────
# E6 (replay) — end_of_data positions stay open in the replay telemetry
# ─────────────────────────────────────────────────────────────────────────────


def _replay_signal(idx: int, stamp: pd.Timestamp, entry: float = 25_000.0) -> Signal:
    return Signal(
        side="CE",
        signal_idx=idx,
        signal_time=stamp,
        level=entry - 10.0,
        entry=entry,
        stop=entry - 30.0,
        target=entry + 40.0,
        risk=30.0,
        breakout_idx=idx - 1,
        pullback_idx=idx - 1,
    )


def _replay_trade(
    *,
    signal_idx: int,
    exit_idx: int,
    reason: str,
    r: float,
    entry: float = 25_000.0,
) -> Trade:
    stamp = pd.Timestamp("2026-10-03 10:00:00", tz=IST)
    return Trade(
        side="CE",
        signal_idx=signal_idx,
        signal_time=stamp,
        entry_idx=signal_idx,
        entry_time=stamp,
        entry=entry,
        stop=entry - 20.0,
        target=entry + 40.0,
        exit_idx=exit_idx,
        exit_time=stamp,
        exit=entry + r * 20.0,
        reason=reason,
        risk=20.0,
        points=r * 20.0,
        r_multiple=r,
        mfe_points=0.0,
        mae_points=0.0,
        bars_held=max(0, exit_idx - signal_idx),
        level=entry - 10.0,
    )


def test_replay_open_trade_treats_end_of_data_as_open():
    """The replay bar that hits the engine's end_of_data mark must stay open."""
    start = 150
    closed_trade = _replay_trade(
        signal_idx=155, exit_idx=160, reason="target", r=1.5
    )
    open_trade = _replay_trade(
        signal_idx=170, exit_idx=224, reason="end_of_data", r=-0.25
    )
    payload = {
        "start": start,
        "signals": [
            _replay_signal(155, closed_trade.signal_time),
            _replay_signal(170, open_trade.signal_time),
        ],
        "trades": [closed_trade, open_trade],
        "gate_passed": {155: True, 170: True},
    }

    # The final visible bar reaches the end_of_data mark (old rule closed it).
    held, realized, closed = desk._replay_open_trade(payload, 74, 25_000.0)
    assert held is open_trade
    assert closed == [closed_trade]
    assert realized == pytest.approx(1.5)

    # Earlier bars also report it as an open mark, never as realised R.
    held_early, realized_early, closed_early = desk._replay_open_trade(
        payload, 60, 25_000.0
    )
    assert held_early is open_trade
    assert closed_early == [closed_trade]
    assert realized_early == pytest.approx(1.5)


def test_replay_payload_reports_end_of_data_trade_as_open(monkeypatch):
    """Replay telemetry: open mark in paper, genuine exit still realised."""
    frame = _synthetic_days(days=3, seed=101)
    last_date = frame["timestamp"].iloc[-1].date()
    positions = np.flatnonzero((frame["timestamp"].dt.date == last_date).to_numpy())
    start = int(positions[0])
    sig1_idx, sig2_idx = start + 10, start + 20
    signals = [
        _replay_signal(sig1_idx, frame["timestamp"].iloc[sig1_idx]),
        _replay_signal(sig2_idx, frame["timestamp"].iloc[sig2_idx]),
    ]
    pattern = PatternResult(
        signals=signals,
        blocked_ce=0,
        blocked_pe=0,
        ladders={},
        last_ladder=None,
        bars=len(frame),
        states=[],
    )
    monkeypatch.setattr(desk, "simulate_patterns", lambda *args, **kwargs: pattern)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)

    closed_trade = _replay_trade(
        signal_idx=sig1_idx, exit_idx=sig1_idx + 5, reason="target", r=1.5
    )
    open_trade = _replay_trade(
        signal_idx=sig2_idx,
        exit_idx=len(frame) - 1,
        reason="end_of_data",
        r=-0.25,
    )
    monkeypatch.setattr(
        desk,
        "simulate_trade_outcomes",
        lambda signals_arg, df, cfg=None: [closed_trade, open_trade],
    )

    class _Gate:
        available = True
        passed = True
        reason = "interpolation"
        ref_strike = 25_000.0
        diff = 10.0

    monkeypatch.setattr(desk, "evaluate_oi_gate", lambda *args, **kwargs: _Gate())

    replay = desk.replay_payload()
    assert replay["ok"] is True, replay.get("error")
    assert replay["session"] == last_date.isoformat()
    _assert_json_safe(replay)

    final = replay["steps"][-1]["paper"]
    assert final["open_trade"] is not None
    assert final["open_trade"]["state"] == "open"
    assert final["closed_trades"] == 1
    assert final["realized_r"] == pytest.approx(1.5)
    assert replay["summary"]["realized_r"] == pytest.approx(1.5)
    assert replay["summary"]["trades"] == 2


# ─────────────────────────────────────────────────────────────────────────────
# D1/D4 — pre-merge review fixes
# ─────────────────────────────────────────────────────────────────────────────


def test_corrupt_level_store_degrades_to_the_auto_track(monkeypatch, caplog):
    """D1: a strict-read failure only drops curated levels, not the desk."""
    frame = _synthetic_days(days=6, seed=131)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    levels_mod.LEVELS_STORE_FILE.parent.mkdir(parents=True, exist_ok=True)
    levels_mod.LEVELS_STORE_FILE.write_text(
        "{ definitely not valid json", encoding="utf-8"
    )

    with caplog.at_level(logging.WARNING, logger="services.nifty_desk"):
        payload = desk.live_payload(tracks=["auto", "curated"])

    assert payload["ok"] is True, payload.get("error")
    _assert_json_safe(payload)
    # The trusted auto track and every price-derived block still render.
    assert payload["ticker"]["spot"] is not None
    assert payload["chart"]["candles"]
    assert payload["chain"]["rows"]
    assert payload["phases"] == payload["tracks"]["auto"]["phases"]
    assert payload["paper"] == payload["tracks"]["auto"]["paper"]
    assert payload["tracks"]["enabled"] == ["auto"]
    assert payload["tracks"]["order"] == ["auto"]
    assert "curated" not in payload["tracks"]
    # The level-editor block degrades to the empty shape plus a note.
    levels_state = payload["levels_state"]
    assert levels_state["session"] is None
    assert levels_state["curated"]["items"] == []
    assert levels_state["counts"]["curated"] == 0
    assert levels_state["note"]

    messages = [record.getMessage() for record in caplog.records]
    assert any("Curated level store unavailable" in text for text in messages)
    assert any("Curated level state unavailable" in text for text in messages)

    # Mutations still fail closed: the strict read keeps raising (S1/S14).
    with pytest.raises(StateReadError):
        levels_mod.current_revision()


def test_fetch_backoff_does_not_label_yesterdays_frame_as_live(monkeypatch):
    """D4: the reused in-memory frame is yesterday's, so source stays 'cache'."""
    today = datetime.now(IST).date()
    yesterday = today - timedelta(days=1)
    frame = _synthetic_days(days=1, seed=137)
    target = pd.Timestamp(yesterday, tz=IST) + pd.Timedelta(
        hours=15, minutes=30
    )
    shifted = frame.copy()
    shifted["timestamp"] = shifted["timestamp"] + (
        target - frame["timestamp"].iloc[-1]
    )
    frame = prepare_candles(shifted)
    assert frame["timestamp"].iloc[-1].date() == yesterday

    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    monkeypatch.setattr(desk, "token_status", lambda: "found")
    monkeypatch.setattr(desk, "_market_open", lambda now=None: True)
    monkeypatch.setattr(desk, "fetch_expiries", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        desk, "fetch_intraday", lambda *args, **kwargs: desk._empty_frame()
    )
    with desk._CACHE_LOCK:
        desk._INTRADAY_STATE.update(
            {
                "date": yesterday,
                "frame": frame,
                "fetched_at": None,
                "attempt_at": None,
                "attempt_failed": False,
            }
        )

    # First poll: the open-of-day fetch fails, the desk falls back to the cache.
    first = desk.live_payload()
    assert first["ok"] is True, first.get("error")
    assert first["ticker"]["candle_source"] == "cache"
    assert first["ticker"]["spot"] is not None

    # Second poll is inside the 120 s backoff and reuses the in-memory frame.
    second = desk.live_payload()
    assert second["ok"] is True, second.get("error")
    assert second["source"] == "cache"
    assert second["ticker"]["candle_source"] == "cache"
    assert second["ticker"]["candle_as_of"].startswith(yesterday.isoformat())
    assert second["ticker"]["candle_stale"] is True


# ── Intrabar preview (forming 5-minute bar) ──────────────────────────────


class _FrozenDatetime(datetime):
    """datetime with a fixed now() so preview tests never depend on the clock."""

    frozen = datetime(2026, 12, 3, 10, 1, 12, tzinfo=IST)

    @classmethod
    def now(cls, tz=None):
        value = cls.frozen
        return value.astimezone(tz) if tz is not None else value


def _frozen_clock(monkeypatch) -> datetime:
    monkeypatch.setattr(desk, "datetime", _FrozenDatetime)
    return _FrozenDatetime.frozen


def _crafted_level(price: float) -> Level:
    return Level(
        price=float(price),
        tag="MAN",
        depth=-1,
        touches=0,
        major=False,
        id=f"m|{int(price)}",
        source="curated",
        origin="manual",
        locked=True,
    )


def _preview_frame(*, armed: bool, level: float = 25_005.0) -> pd.DataFrame:
    """Two sessions of 5-minute bars; the last bar is still forming at 10:00.

    ``armed=False``: the forming bar reclaims ``level`` (preview breakout).
    ``armed=True``: the 09:55 bar reclaims it and the forming 10:00 bar is the
    red pullback (preview armed).
    """
    rows: list[list] = []
    prev_start = pd.Timestamp("2026-12-02 09:15:00", tz=IST)
    for bar in range(75):
        ts = prev_start + pd.Timedelta(minutes=5 * bar)
        rows.append([ts, level - 20, level - 16, level - 24, level - 20])
    start = pd.Timestamp("2026-12-03 09:15:00", tz=IST)
    for bar in range(8):  # 09:15 .. 09:50 closed bars below the level
        ts = start + pd.Timedelta(minutes=5 * bar)
        rows.append([ts, level - 20, level - 16, level - 24, level - 20])
    if armed:
        rows.append(
            [
                pd.Timestamp("2026-12-03 09:55:00", tz=IST),
                level - 20,
                level + 15,
                level - 22,
                level + 13,
            ]
        )
        rows.append(
            [
                pd.Timestamp("2026-12-03 10:00:00", tz=IST),
                level + 13,
                level + 16,
                level + 3,
                level + 7,
            ]
        )
    else:
        rows.append(
            [
                pd.Timestamp("2026-12-03 09:55:00", tz=IST),
                level - 20,
                level - 16,
                level - 24,
                level - 20,
            ]
        )
        rows.append(
            [
                pd.Timestamp("2026-12-03 10:00:00", tz=IST),
                level - 20,
                level + 8,
                level - 25,
                level + 7,
            ]
        )
    frame = pd.DataFrame(
        rows, columns=["timestamp", "open", "high", "low", "close"]
    )
    frame["volume"] = 0.0
    return prepare_candles(frame)


def _preview_payload(monkeypatch, *, armed: bool, preview: bool = True) -> dict:
    frame = _preview_frame(armed=armed)
    ladder = Ladder(
        levels=[_crafted_level(25_005.0)],
        aux=[],
        close=float(frame["close"].iloc[-1]),
        built_at="09:15",
        tree_count=1,
        anchors=None,
    )
    _frozen_clock(monkeypatch)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    monkeypatch.setattr(desk, "_market_open", lambda now=None: True)
    monkeypatch.setattr(levels_mod, "curated_ladder", lambda session, auto, **kwargs: ladder)
    monkeypatch.setattr(levels_mod, "current_revision", lambda: 1)
    monkeypatch.setattr(levels_mod, "levels_state", lambda *a, **k: {})
    return desk.live_payload(preview=preview, tracks=["curated"])


def test_live_payload_preview_is_off_by_default(monkeypatch):
    payload = _preview_payload(monkeypatch, armed=False, preview=False)
    assert payload["preview"] is None
    _assert_json_safe(payload)


def test_live_payload_preview_exposes_forming_breakout(monkeypatch):
    payload = _preview_payload(monkeypatch, armed=False)
    _assert_json_safe(payload)
    preview = payload["preview"]
    assert preview["ok"] is True
    assert preview["forming"]["time"] == "10:00"
    assert preview["forming"]["open"] == pytest.approx(24_985.0)
    assert preview["engine"]["brk_buf"] == pytest.approx(0.0)
    assert preview["forming"]["progress"] == pytest.approx(0.24, abs=0.01)
    assert len(preview["items"]) == 1
    item = preview["items"][0]
    assert item["forming"] == "breakout"
    assert item["forming_of"] == "10:00"
    assert item["phase2"]["breakout"]["level"] == pytest.approx(25_005.0)
    assert item["phase2"]["armed"] is None
    assert item["observed_at"]
    track = preview["tracks"]["curated"]
    assert track["phase2_raw"]["ce"]["state"] == 1
    assert track["phase2_raw"]["ce"]["level"] == pytest.approx(25_005.0)
    events = track["events"]
    assert [(e["kind"], e["side"]) for e in events] == [("breakout", "CE")]
    # The closed-bar trace list must not smuggle the forming bar in.
    assert all(not item.get("forming") for item in payload["traces"]["items"])


def test_live_payload_preview_exposes_forming_armed(monkeypatch):
    payload = _preview_payload(monkeypatch, armed=True)
    _assert_json_safe(payload)
    preview = payload["preview"]
    assert len(preview["items"]) == 1
    item = preview["items"][0]
    assert item["forming"] == "armed"
    armed = item["phase2"]["armed"]
    assert armed["time"] == "10:00"
    assert armed["pullback"] == pytest.approx(25_021.0)
    assert armed["trigger_level"] == pytest.approx(25_021.0)
    raw = preview["tracks"]["curated"]["phase2_raw"]["ce"]
    assert raw["state"] == 2
    assert raw["pb_high"] == pytest.approx(25_021.0)
    assert raw["pb_low"] == pytest.approx(25_008.0)
    phase2 = preview["tracks"]["curated"]["phase2"]
    assert phase2["ce"]["state"] == "armed"



def _real_replay_fixture(monkeypatch, *, put_oi=30.0, missing=False, source="historical"):
    frame = pd.DataFrame({
        "timestamp": pd.date_range("2026-11-18 09:15", periods=5, freq="5min", tz=IST),
        "open": [25780., 25790., 25795., 25810., 25850.],
        "high": [25795., 25800., 25810., 25860., 25880.],
        "low": [25770., 25780., 25790., 25799., 25840.],
        "close": [25790., 25795., 25800., 25850., 25860.], "volume": 0.,
    })
    day = frame.timestamp.iloc[0].date()
    ladder = Ladder(levels=[Level(25770., "WM", 1, 2, True)], aux=[], close=25790.,
                    built_at=frame.timestamp.iloc[0], tree_count=1,
                    anchors=Anchors(26000., 25000., 25900., 25500., 25800., 25600.))
    signal = Signal(side="CE", signal_idx=2, signal_time=frame.timestamp.iloc[2], level=25770.,
                    entry=25800., stop=25770., target=25845., risk=30., breakout_idx=0, pullback_idx=1)
    events = [{"kind":"breakout", "level":25770., "price":25790.},
              {"kind":"armed", "level":25770., "price":25795., "pb_high":25800., "pb_low":25780.},
              {"kind":"trigger", "level":25770., "price":25800., "entry":25800.}, None, None]
    states = [PhaseState(idx=i, time=row.timestamp, ce_state=1 if i==0 else 2 if i==1 else 0,
                ce_level=25770., ce_pb_high=25800., ce_pb_low=25780., pe_state=0,
                pe_level=None, pe_pb_high=None, pe_pb_low=None, ce_signal=i==2, ce_event=events[i])
              for i, row in enumerate(frame.itertuples())]
    pattern = PatternResult(signals=[signal], blocked_ce=0, blocked_pe=0, ladders={day:ladder},
                            last_ladder=ladder, bars=5, states=states)
    snapshots = []
    for i, row in enumerate(frame.itertuples()):
        at = row.timestamp + pd.Timedelta(minutes=5 if source=="historical" else 4)
        chain = {"source":source, "expiry":"2026-11-19", "spot":row.close,
                 "rows":[{"strike":25800., "call_oi":5., "put_oi":None if missing else put_oi,
                          "call_ltp":80., "put_ltp":90.}], "as_of":at.isoformat()}
        snapshots.append({"time":(row.timestamp+pd.Timedelta(minutes=4)).strftime("%H:%M"),
                          "captured_at":at.isoformat(), "available_at":at.isoformat(), "chain":chain})
    monkeypatch.setattr(desk, "_replay_frame", lambda:(frame,"cache"))
    monkeypatch.setattr(desk, "_auto_ladder_for", lambda *a:ladder)
    monkeypatch.setattr(desk, "_pattern_for", lambda *a, **k:(pattern,1.))
    monkeypatch.setattr(desk.nifty_option_archive, "session_snapshots", lambda day:snapshots if source=="recorded" else [])
    monkeypatch.setattr(desk.nifty_historical_oi, "load_history", lambda *a, **k:(snapshots,"2026-11-19",""))
    return frame, snapshots


@pytest.mark.parametrize("source", ["historical", "recorded"])
def test_real_replay_oi_drives_chain_gate_trace_and_paper_consistently(monkeypatch, source):
    frame, snapshots = _real_replay_fixture(monkeypatch, source=source)
    replay = desk.replay_payload(session_date="2026-11-18", oi_source=source)
    assert replay["ok"], replay.get("error")
    assert replay["steps"][2]["chain"]["source"] == source
    assert replay["steps"][2]["phases"]["phase3"]["ce"]["gate"] == "PASS"
    assert replay["steps"][2]["phases"]["phase3"]["ce"]["diff"] == 25
    trace = replay["traces"]["items"][0]
    assert trace["result"] == "PASS"
    assert trace["phase3"]["source"] == source
    assert trace["phase3"]["observed_at"] == replay["steps"][2]["chain"]["as_of"]
    assert trace["paper"]["gate_applied"] is True
    assert replay["summary"]["trades"] == 1
    _assert_json_safe(replay)


def test_real_replay_cache_changes_when_oi_changes_and_blocks_paper_fill(monkeypatch):
    _real_replay_fixture(monkeypatch, put_oi=30.)
    passed = desk.replay_payload(session_date="2026-11-18", oi_source="historical")
    assert passed["summary"]["trades"] == 1
    _real_replay_fixture(monkeypatch, put_oi=1.)
    blocked = desk.replay_payload(session_date="2026-11-18", oi_source="historical")
    assert blocked["ok"], blocked.get("error")
    assert blocked["summary"]["trades"] == 0
    assert blocked["steps"][2]["phases"]["phase3"]["ce"]["gate"] == "BLOCK"
    assert blocked["traces"]["items"][0]["paper"] is None
    assert blocked["traces"]["items"][0]["phase3"]["diff"] == -4


def test_missing_real_oi_is_unknown_and_cannot_fill_a_paper_trade(monkeypatch):
    _real_replay_fixture(monkeypatch, missing=True)
    replay = desk.replay_payload(session_date="2026-11-18", oi_source="historical")
    assert replay["ok"], replay.get("error")
    trace = replay["traces"]["items"][0]
    assert trace["phase3"]["gate"] == "UNKNOWN"
    assert trace["paper"] is None and replay["summary"]["trades"] == 0
    assert replay["oi_source"]["selected"] == "historical"
    assert replay["oi_source"]["covered_bars"] == 0
    assert any(event["status"] == "UNKNOWN" for event in replay["steps"][2]["events"] if event["phase"]==3)


def test_explicit_synthetic_never_uses_available_recordings(monkeypatch):
    _real_replay_fixture(monkeypatch, source="recorded")
    replay = desk.replay_payload(session_date="2026-11-18", oi_source="synthetic")
    assert replay["ok"], replay.get("error")
    assert replay["oi_recording"]["available"] is True
    assert replay["oi_source"]["label"] == "Synthetic"
    assert not replay["oi_snapshots"]
    assert all(step["chain"]["source"]=="synthetic" for step in replay["steps"])
