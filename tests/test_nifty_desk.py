"""Offline tests for the Nifty Live Desk service (no network, no UI)."""
from __future__ import annotations

import json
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
import services.nifty_levels as levels_mod
import services.nifty_trace as trace_mod
from config import IST
from nifty_oi import parse_option_chain
from nifty_three_phase import (
    Nifty3PConfig,
    OI_MODE_LADDER,
    OIRow,
    PhaseState,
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
    monkeypatch.setattr(
        desk,
        "fetch_expiries",
        lambda *args, **kwargs: ["2026-11-26", "2026-12-31"],
    )

    payload = desk.live_payload(force=True)
    assert payload["ok"] is True, payload.get("error")
    _assert_json_safe(payload)

    assert payload["token_found"] is True
    assert payload["source"] == "live"
    assert payload["market_open"] is False
    assert payload["ticker"]["status"] == "CLOSED"
    assert payload["ticker"]["spot"] == pytest.approx(25620.0)
    assert payload["ticker"]["pcr"] == pytest.approx(1.267)
    assert payload["ticker"]["max_pain"] == pytest.approx(25600.0)
    assert payload["ticker"]["expiry"] == "2026-11-26"
    assert payload["ticker"]["expiries"] == ["2026-11-26", "2026-12-31"]
    assert payload["ticker"]["vix"] == pytest.approx(12.5)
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
    assert payload["trigger"]["basis"] == "close"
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
    assert set(traces) >= {"date", "trigger_basis", "counts", "items"}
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
    assert cached["ticker"]["spot"] == pytest.approx(25620.0)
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
    assert auto["levels"]["count"] == curated["levels"]["count"]
    assert (
        payload["levels_state"]["counts"]["curated"]
        == payload["levels_state"]["counts"]["auto"]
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
    added = levels_mod.add_level(
        session, price, tag="MY", note="test level", spot=spot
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


def test_replay_payload_steps_match_bars(monkeypatch):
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
            }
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
    assert traces["trigger_basis"] == "close"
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

    # Scenario / character / date selection is honoured, with graceful fallback.
    pinned = desk.replay_payload("2026-10-05", "trend_up", "expiry_pin")
    assert pinned["ok"] is True
    assert pinned["session"] == "2026-10-05"
    assert pinned["character"] == "trend_up"
    assert pinned["scenario"] == "expiry_pin"
    assert "Expiry pin" in pinned["steps"][0]["chain"]["note"]
    _assert_json_safe(pinned)

    fallback = desk.replay_payload("not-a-date", "nonsense", "nonsense")
    assert fallback["ok"] is True
    assert fallback["character"] == "all"
    assert fallback["scenario"] == "mixed"
    _assert_json_safe(fallback)


def test_replay_payload_synthetic_fallback_when_no_cache():
    payload = desk.replay_payload()
    assert payload["ok"] is True, payload.get("error")
    assert len(payload["bars"]) == len(payload["steps"]) >= 1
    assert payload["session"]
    _assert_json_safe(payload)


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


def test_normalise_trigger_basis():
    assert (
        desk._normalise_trigger_basis("Intrabar")
        == desk.TRIGGER_BASIS_INTRABAR
    )
    assert desk._normalise_trigger_basis("wick") == desk.TRIGGER_BASIS_INTRABAR
    assert desk._normalise_trigger_basis("Bar close") == desk.TRIGGER_BASIS_CLOSE
    assert desk._normalise_trigger_basis(None) == desk.TRIGGER_BASIS_CLOSE


def test_live_payload_intrabar_basis(monkeypatch):
    frame = _synthetic_days(days=3, seed=19)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)
    payload = desk.live_payload(trigger_basis="intrabar")
    assert payload["ok"] is True
    assert payload["trigger"]["basis"] == "intrabar"
    assert payload["trigger"]["label"]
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


