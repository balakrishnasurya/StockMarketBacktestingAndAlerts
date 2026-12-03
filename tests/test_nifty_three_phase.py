"""
test_nifty_three_phase.py — offline tests for the Python port of the
NIFTY 3-Phase Pine indicator.

The tests are deliberately deterministic: manual anchors and exact pins keep
Phase 1 stable, so Phase 2/3 tests exercise the state machine rather than the
weekly/daily anchor discovery. No Upstox calls.
"""
from __future__ import annotations

import math
import sys
from datetime import date
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

import nifty_three_phase as n3
from config import IST


# ─────────────────────────────────────────────────────────────────────────────
# Fixtures / helpers
# ─────────────────────────────────────────────────────────────────────────────


def make_candles(
    rows: list[tuple[float, float, float, float]],
    start: str = "2026-11-16 09:15:00",
    step_minutes: int = 5,
    volume: float = 0.0,
) -> pd.DataFrame:
    t0 = pd.Timestamp(start, tz=IST)
    return pd.DataFrame(
        [
            {
                "timestamp": t0 + pd.Timedelta(minutes=step_minutes * i),
                "open": o,
                "high": h,
                "low": low,
                "close": c,
                "volume": volume,
            }
            for i, (o, h, low, c) in enumerate(rows)
        ]
    )


def base_config(**overrides) -> n3.Nifty3PConfig:
    """A stable one-level ladder at 100, isolated from the geometric trees."""
    values = dict(
        macro_mode="Manual",
        macro_high=300.0,
        macro_low=200.0,
        daily_depth=4,
        micro_mode="Manual",
        micro_high=60.0,
        micro_low=50.0,
        micro_depth=2,
        pins="B=100",
        min_gap=100.0,
        merge_tol=30.0,
        view_range=800.0,
        show_aux=False,
        enable_snap=False,
        oi_mode=n3.OI_MODE_OFF,
        entry_timing="Bar close",
    )
    values.update(overrides)
    return n3.Nifty3PConfig(**values)


def ce_setup(**overrides) -> pd.DataFrame:
    """Breakout above 100, red pullback holding it, green trigger."""
    rows = [
        (99.0, 100.0, 98.0, 99.5),        # 09:15 base
        (99.5, 104.0, 99.0, 103.5),       # 09:20 breakout
        (103.5, 104.0, 101.0, 101.5),     # 09:25 red pullback
        (101.5, 105.6, 101.2, 105.5),     # 09:30 trigger
        (105.5, 121.0, 105.4, 120.5),     # 09:35 target
        (120.5, 121.0, 119.8, 120.0),
    ]
    return make_candles(rows)


def pe_setup(**overrides) -> pd.DataFrame:
    """Breakdown below 100, green pullback, red trigger."""
    rows = [
        (101.0, 102.0, 100.0, 100.5),     # 09:15 base
        (100.5, 101.0, 96.0, 96.5),       # 09:20 breakout down
        (96.5, 99.0, 96.2, 98.5),         # 09:25 green pullback
        (98.5, 98.8, 94.6, 94.8),         # 09:30 trigger
        (94.8, 95.0, 80.5, 81.0),         # 09:35 target
        (81.0, 81.5, 80.0, 80.5),
    ]
    return make_candles(rows)


# ─────────────────────────────────────────────────────────────────────────────
# Phase 1 — geometric trees, merge, spacing, pins, AUX
# ─────────────────────────────────────────────────────────────────────────────


def test_geometric_tree_shape_and_means():
    tree = n3.geometric_tree(100.0, 400.0, 2)
    prices = [price for price, _ in tree]
    assert len(prices) == 5, prices
    assert prices[0] == 100.0 and prices[-1] == 400.0
    assert math.isclose(prices[1], math.sqrt(100 * 200), rel_tol=1e-12)
    assert math.isclose(prices[2], 200.0, rel_tol=1e-12)
    assert math.isclose(prices[3], math.sqrt(200 * 400), rel_tol=1e-12)
    assert [depth for _, depth in tree] == [0, 2, 1, 2, 0]
    assert len(n3.geometric_tree(100.0, 400.0, 5)) == 33
    assert n3.geometric_tree(400.0, 100.0, 4) == []
    print("✅ test_geometric_tree_shape_and_means PASSED")


def test_tag_merge_and_strength():
    assert n3.tag_add("W", "D") == "WD"
    assert n3.tag_add("WD", "DP") == "WDP"
    assert n3.tag_add("M", "P") == "MP"
    assert n3.level_strength("WD", 0) > n3.level_strength("D", 0)
    assert n3.level_strength("M", 0) < n3.level_strength("P", 0)
    assert n3.level_strength("M", 20) > n3.level_strength("M", 1)
    print("✅ test_tag_merge_and_strength PASSED")


def test_ladder_min_gap_and_confluence():
    df = make_candles([(200.0, 201.0, 199.0, 200.0)])
    cfg = n3.Nifty3PConfig(
        macro_mode="Manual",
        macro_high=300.0,
        macro_low=200.0,
        macro_depth=4,
        daily_days=1,
        daily_depth=4,
        micro_mode="Manual",
        micro_high=60.0,
        micro_low=50.0,
        micro_depth=2,
        min_gap=30.0,
        merge_tol=5.0,
        show_aux=False,
        enable_snap=False,
        pins="",
    )
    ladder = n3.LadderBuilder(df, cfg).build(0)
    assert ladder.levels, "ladder should not be empty"
    prices = sorted(level.price for level in ladder.levels)
    for left, right in zip(prices, prices[1:]):
        assert right - left >= 30.0 - 1e-9, (left, right)
    # Weekly low (200) and daily high (200) must have merged into one level.
    at_200 = [level for level in ladder.levels if abs(level.price - 200.0) < 1.0]
    assert at_200, "the shared 200 anchor should survive"
    assert "W" in at_200[0].tag and "D" in at_200[0].tag, at_200[0]
    print("✅ test_ladder_min_gap_and_confluence PASSED")


def test_pins_and_aux():
    df = make_candles([(150.0, 151.0, 149.0, 150.0)])
    cfg = n3.Nifty3PConfig(
        macro_mode="Manual",
        macro_high=300.0,
        macro_low=200.0,
        macro_depth=3,
        daily_days=1,
        daily_depth=3,
        micro_mode="Manual",
        micro_high=60.0,
        micro_low=50.0,
        micro_depth=1,
        pins="B=250.5, L1=150.0, AUX=225.0",
        pin_max_dist=25.0,
        min_gap=20.0,
        show_aux=True,
        aux_gap_min=40.0,
        enable_snap=False,
    )
    ladder = n3.LadderBuilder(df, cfg).build(0)
    majors = [level for level in ladder.levels if level.major]
    assert any(math.isclose(level.price, 250.5) for level in majors), majors
    assert any(
        math.isclose(level.price, 150.0) and "P" in level.tag for level in ladder.levels
    ), ladder.levels
    assert any(math.isclose(aux, 225.0) for aux in ladder.aux), ladder.aux
    print("✅ test_pins_and_aux PASSED")


def test_no_lookahead_ladder():
    """A ladder built today must not change when future candles are appended."""
    rng = np.random.default_rng(7)
    rows = []
    price = 24000.0
    t0 = pd.Timestamp("2026-10-01 09:15:00", tz=IST)
    for day in range(6):
        for bar in range(75):
            price += float(rng.normal(0, 12))
            o = price + float(rng.normal(0, 3))
            c = price + float(rng.normal(0, 3))
            h = max(o, c) + abs(float(rng.normal(0, 6)))
            low = min(o, c) - abs(float(rng.normal(0, 6)))
            ts = t0 + pd.Timedelta(days=day) + pd.Timedelta(minutes=5 * bar)
            rows.append(
                {"timestamp": ts, "open": o, "high": h, "low": low, "close": c, "volume": 0}
            )
    full = pd.DataFrame(rows)
    idx = 3 * 75 + 20
    truncated = full.iloc[: idx + 1].reset_index(drop=True)
    cfg = n3.Nifty3PConfig()
    full_ladder = n3.LadderBuilder(full, cfg).build(idx)
    trunc_ladder = n3.LadderBuilder(truncated, cfg).build(len(truncated) - 1)
    assert len(full_ladder.levels) == len(trunc_ladder.levels), (
        len(full_ladder.levels),
        len(trunc_ladder.levels),
    )
    for a, b in zip(full_ladder.levels, trunc_ladder.levels):
        assert math.isclose(a.price, b.price, rel_tol=1e-12), (a, b)
        assert a.tag == b.tag and a.touches == b.touches and a.major == b.major, (a, b)
    assert len(full_ladder.aux) == len(trunc_ladder.aux)
    print("✅ test_no_lookahead_ladder PASSED")


def test_prepare_candles_newest_duplicate_and_naive_timezones():
    """Duplicates keep the newest row; mixed naive/aware rows are all kept."""
    tz = pd.Timestamp("2026-11-16 09:15:00", tz=IST)

    def row(tstamp, close):
        return {
            "timestamp": tstamp,
            "open": 100.0,
            "high": max(101.0, close),
            "low": 99.0,
            "close": close,
            "volume": 0.0,
        }

    stale_then_fresh = pd.DataFrame(
        [row(tz, 100.5), row(tz, 104.9), row(tz, 106.1)]
    )
    out = n3.prepare_candles(stale_then_fresh)
    assert len(out) == 1, out
    assert math.isclose(out["close"].iloc[0], 106.1), out

    mixed = pd.DataFrame(
        [
            row("2026-11-16T09:15:00+05:30", 100.5),
            row("2026-11-16 09:20:00", 101.5),
        ]
    )
    out = n3.prepare_candles(mixed)
    assert len(out) == 2, out
    stamps = list(out["timestamp"])
    assert all(stamp.tzinfo is not None for stamp in stamps), stamps
    assert [stamp.strftime("%H:%M") for stamp in stamps] == ["09:15", "09:20"], stamps

    # Same mixture as timestamp objects rather than strings: pandas coerces
    # the aware value to NaT in the vectorised parse, so it must be re-read.
    mixed_objects = pd.DataFrame(
        [
            row(pd.Timestamp("2026-11-16 09:15:00"), 100.5),
            row(pd.Timestamp("2026-11-16 09:20:00+05:30"), 101.5),
        ]
    )
    out = n3.prepare_candles(mixed_objects)
    assert len(out) == 2, out
    assert [stamp.strftime("%H:%M") for stamp in out["timestamp"]] == ["09:15", "09:20"]

    unparseable = pd.DataFrame([row("not-a-timestamp", 100.5)])
    try:
        n3.prepare_candles(unparseable)
    except ValueError as exc:
        assert "unparseable timestamp" in str(exc), exc
    else:
        raise AssertionError("an unparseable timestamp must raise, not vanish")
    print("✅ test_prepare_candles_newest_duplicate_and_naive_timezones PASSED")


# ─────────────────────────────────────────────────────────────────────────────
# Phase 2 — CE / PE patterns and state-machine edge cases
# ─────────────────────────────────────────────────────────────────────────────


def test_ce_pattern_signal_and_target():
    df = ce_setup()
    result = n3.run_nifty_three_phase(df, base_config())
    assert len(result.signals) == 1, result.signals
    signal = result.signals[0]
    assert signal.side == n3.CE
    assert signal.signal_idx == 3
    assert math.isclose(signal.level, 100.0)
    assert math.isclose(signal.entry, 105.5)
    assert math.isclose(signal.stop, 96.0)
    assert math.isclose(signal.risk, 9.5)
    assert math.isclose(signal.target, 105.5 + 1.5 * 9.5)
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.reason == "target", trade
    assert math.isclose(trade.r_multiple, 1.5, rel_tol=1e-9), trade

    # Phase-2 state snapshots for the live desk.
    pattern = n3.simulate_patterns(
        df, base_config(), track_states=True
    )
    assert len(pattern.states) == len(df)
    assert pattern.states[1].ce_state == 1, pattern.states[1]
    assert pattern.states[2].ce_state == 2, pattern.states[2]
    assert pattern.states[3].ce_signal is True, pattern.states[3]
    assert pattern.states[3].ce_state == 0, pattern.states[3]
    assert pattern.states[1].ce_event["kind"] == "breakout"
    assert pattern.states[2].ce_event["kind"] == "armed"
    assert pattern.states[3].ce_event["kind"] == "trigger"
    print("✅ test_ce_pattern_signal_and_target PASSED")


def test_pe_pattern_signal_and_target():
    df = pe_setup()
    result = n3.run_nifty_three_phase(df, base_config())
    assert len(result.signals) == 1, result.signals
    signal = result.signals[0]
    assert signal.side == n3.PE
    assert signal.signal_idx == 3
    assert math.isclose(signal.entry, 94.8)
    assert math.isclose(signal.stop, 104.0)
    assert math.isclose(signal.risk, 9.2)
    trade = result.trades[0]
    assert trade.reason == "target", trade
    assert math.isclose(trade.r_multiple, 1.5, rel_tol=1e-9), trade
    print("✅ test_pe_pattern_signal_and_target PASSED")


def test_trigger_must_be_next_candle():
    rows = list(ce_setup()[["open", "high", "low", "close"]].itertuples(index=False, name=None))
    # Insert a neutral candle between the pullback and the trigger.
    rows = rows[:3] + [(101.5, 104.0, 101.0, 103.0)] + rows[3:]
    df = make_candles(rows)
    result = n3.run_nifty_three_phase(df, base_config(max_wait_trig=1))
    assert result.signals == [], result.signals
    pattern = n3.simulate_patterns(df, base_config(max_wait_trig=1), track_states=True)
    events = [state.ce_event for state in pattern.states if state.ce_event]
    assert [event["kind"] for event in events[:3]] == [
        "breakout",
        "armed",
        "expired",
    ]
    assert "1 bar" in events[2]["reason"]
    print("✅ test_trigger_must_be_next_candle PASSED")


def test_intrabar_trigger_uses_wick_break():
    """A wick through the pullback low triggers only in Intrabar mode."""
    rows = [
        (101.0, 102.0, 100.0, 100.5),
        (100.5, 101.0, 96.0, 96.5),
        (96.5, 99.0, 96.2, 98.5),
        (98.5, 98.8, 94.6, 96.0),   # wick below 95.20, close back above it
        (96.0, 96.2, 80.5, 81.0),
    ]
    df = make_candles(rows)

    close_result = n3.run_nifty_three_phase(
        df, base_config(entry_timing="Bar close")
    )
    # With max_wait_trig=0 the setup stays armed until a close confirms, so
    # the bar-close signal lands on the next candle (bar 4), not the wick bar.
    assert len(close_result.signals) == 1, close_result.signals
    assert close_result.signals[0].signal_idx == 4
    assert math.isclose(close_result.signals[0].entry, 81.0)
    pattern = n3.simulate_patterns(
        df, base_config(entry_timing="Bar close"), track_states=True
    )
    wick_events = [
        state.pe_event
        for state in pattern.states
        if state.pe_event and state.pe_event.get("kind") == "wick"
    ]
    assert len(wick_events) == 1, wick_events
    assert "95.20" in wick_events[0]["reason"]
    assert "96.00" in wick_events[0]["reason"]

    intrabar_result = n3.run_nifty_three_phase(
        df, base_config(entry_timing="Intrabar")
    )
    assert len(intrabar_result.signals) == 1, intrabar_result.signals
    signal = intrabar_result.signals[0]
    assert signal.side == n3.PE
    assert signal.signal_idx == 3
    assert math.isclose(signal.entry, 95.2)
    print("✅ test_intrabar_trigger_uses_wick_break PASSED")


def test_intrabar_wick_breach_is_logged_without_entry():
    """A wick that fails the close-colour filter is logged, not silently dropped.

    Fill semantics are unchanged: with ``require_green_trig`` on there is no
    entry on the wick bar, and turning the filter off still triggers there.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),
        (103.5, 104.0, 101.0, 101.5),   # red pullback -> armed, trig level 105
        (104.5, 105.6, 104.0, 104.2),   # red candle wicks through 105
    ]
    df = make_candles(rows)
    config = base_config(entry_timing="Intrabar")
    pattern = n3.simulate_patterns(df, config, track_states=True)
    wick_events = [
        state.ce_event
        for state in pattern.states
        if state.ce_event and state.ce_event.get("kind") == "wick"
    ]
    assert len(wick_events) == 1, wick_events
    assert "105.00" in wick_events[0]["reason"], wick_events[0]
    assert n3.run_nifty_three_phase(df, config).signals == []

    unfiltered = n3.run_nifty_three_phase(
        df, base_config(entry_timing="Intrabar", require_green_trig=False)
    )
    assert len(unfiltered.signals) == 1, unfiltered.signals
    assert unfiltered.signals[0].signal_idx == 3
    assert math.isclose(unfiltered.signals[0].entry, 105.0)
    print("✅ test_intrabar_wick_breach_is_logged_without_entry PASSED")


def test_wick_breach_kept_when_same_bar_expires():
    """The wick breach survives a same-bar expiry in the per-bar event list."""
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),
        (103.5, 104.0, 101.0, 101.5),   # armed on this bar
        (104.5, 105.6, 104.0, 104.2),   # wick breach + max_wait_trig=1 expiry
    ]
    pattern = n3.simulate_patterns(
        make_candles(rows), base_config(max_wait_trig=1), track_states=True
    )
    state = pattern.states[3]
    assert [event["kind"] for event in state.ce_events] == ["wick", "expired"]
    assert "105.00" in state.ce_events[0]["reason"]
    assert state.ce_events[1]["reason"]
    # The legacy single-event slot keeps its old (last-event) meaning.
    assert state.ce_event is not None and state.ce_event["kind"] == "expired"
    # Bars without a wick breach still carry exactly one event.
    assert [event["kind"] for event in pattern.states[2].ce_events] == ["armed"]
    print("✅ test_wick_breach_kept_when_same_bar_expires PASSED")


def test_pe_pullback_can_reclaim_level_and_trigger():
    """A green pullback may close back above the PE level and still arm."""
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 100.0, 94.0, 94.5),     # PE breakdown below 100
        (94.5, 109.0, 94.2, 108.5),    # green pullback closes 8.5 above the level
        (108.5, 108.8, 92.5, 93.0),    # red trigger below 94.2 - 1
        (93.0, 93.5, 80.0, 81.0),
    ]
    df = make_candles(rows)
    config = base_config(pb_tol=40.0, entry_timing="Intrabar")
    pattern = n3.simulate_patterns(df, config, track_states=True)
    assert pattern.states[2].pe_event["kind"] == "armed", pattern.states[2].pe_event
    assert pattern.states[3].pe_signal is True, pattern.states[3]

    result = n3.run_nifty_three_phase(df, config)
    assert len(result.signals) == 1, result.signals
    signal = result.signals[0]
    assert signal.side == n3.PE
    assert signal.signal_idx == 3
    assert math.isclose(signal.entry, 93.2)
    print("✅ test_pe_pullback_can_reclaim_level_and_trigger PASSED")


def test_armed_pullback_can_update_within_max_wait_pb():
    """The pullback high/low can be refined while the setup stays armed."""
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),     # CE breakout above 100
        (103.5, 104.0, 101.0, 101.5),   # initial red pullback
        (101.5, 102.5, 100.8, 101.2),   # lower-high red pullback update
        (101.2, 104.6, 101.0, 104.2),   # green trigger above 102.5 + 1
        (104.2, 110.0, 104.0, 109.0),
    ]
    df = make_candles(rows)
    config = base_config(entry_timing="Intrabar")
    pattern = n3.simulate_patterns(df, config, track_states=True)
    assert pattern.states[2].ce_event["kind"] == "armed"
    assert pattern.states[3].ce_event["kind"] == "armed"
    assert pattern.states[3].ce_pb_high == 102.5
    assert pattern.states[4].ce_signal is True

    result = n3.run_nifty_three_phase(df, config)
    assert len(result.signals) == 1, result.signals
    assert math.isclose(result.signals[0].entry, 103.5)
    print("✅ test_armed_pullback_can_update_within_max_wait_pb PASSED")


def test_breakout_invalidation():
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),
        (103.5, 104.0, 49.0, 50.0),  # far below level - 40, not a pullback
        (50.0, 52.0, 49.5, 51.0),
        (51.0, 55.0, 50.0, 54.0),
    ]
    result = n3.run_nifty_three_phase(make_candles(rows), base_config())
    assert result.signals == [], result.signals
    print("✅ test_breakout_invalidation PASSED")


def test_session_filter_blocks_entries():
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),
        (103.5, 104.0, 101.0, 101.5),
        (101.5, 105.6, 101.2, 105.5),
    ]
    df = make_candles(rows, start="2026-11-16 15:05:00")
    result = n3.run_nifty_three_phase(df, base_config())
    assert result.signals == [], result.signals
    print("✅ test_session_filter_blocks_entries PASSED")


def test_cooldown_blocks_back_to_back_signals():
    """After a completed setup, a fresh breakout inside the cooldown is ignored."""
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),   # breakout #1
        (103.5, 104.0, 101.0, 101.5),  # pullback #1
        (101.5, 105.6, 101.2, 105.5),  # trigger #1 -> cooldown 5 bars
        (105.5, 106.0, 104.0, 105.0),
        (105.0, 107.0, 104.5, 106.8),  # immediate breakout attempt
        (106.8, 108.0, 106.0, 107.0),
        (107.0, 109.0, 106.5, 108.5),
    ]
    result = n3.run_nifty_three_phase(make_candles(rows), base_config(cooldown_bars=10))
    assert len(result.signals) == 1, result.signals
    print("✅ test_cooldown_blocks_back_to_back_signals PASSED")


# ─────────────────────────────────────────────────────────────────────────────
# Per-level cooldown: one level's trigger never freezes another level
# ─────────────────────────────────────────────────────────────────────────────


def make_ladder(prices: list[float], *, close: float = 100.0) -> n3.Ladder:
    """A deterministic ladder override holding exactly the given levels."""
    return n3.Ladder(
        levels=[
            n3.Level(
                price=float(price),
                tag="WM",
                depth=2,
                touches=5,
                major=True,
            )
            for price in prices
        ],
        aux=[],
        close=float(close),
        built_at=pd.Timestamp("2026-12-03 09:15:00", tz=IST),
        tree_count=0,
        anchors=n3.Anchors(300.0, 200.0, 120.0, 80.0, 110.0, 90.0),
    )


def test_per_level_cooldown_keeps_a_second_level_alive():
    """Dec 3 repro: the 09:35 PE cools 25,776.55 only.

    The 25,646 breakdown at 09:50 must still arm, pull back at 09:55 and
    trigger at 10:00 even though 25,776.55 was triggered five bars earlier.
    """
    rows = [
        (25779.85, 25820.00, 25754.65, 25776.55),  # 09:15
        (25778.75, 25791.95, 25723.10, 25727.05),  # 09:20 breakdown 25,776.55
        (25729.65, 25764.95, 25726.50, 25764.40),  # 09:25 pullback
        (25766.65, 25785.10, 25751.60, 25753.90),  # 09:30
        (25756.00, 25760.45, 25711.95, 25717.40),  # 09:35 trigger -> cool 25,776.55
        (25720.05, 25726.85, 25676.65, 25687.75),  # 09:40
        (25690.70, 25706.40, 25646.20, 25655.15),  # 09:45
        (25656.15, 25656.20, 25622.25, 25624.15),  # 09:50 breakdown 25,646
        (25627.15, 25661.30, 25622.20, 25653.30),  # 09:55 pullback
        (25654.75, 25654.75, 25606.85, 25611.20),  # 10:00 trigger
    ]
    day = date(2026, 12, 3)
    pattern = n3.simulate_patterns(
        make_candles(rows, start="2026-12-03 09:15:00"),
        base_config(cooldown_bars=5),
        track_states=True,
        ladder_overrides={day: make_ladder([25_646.0, 25_776.55])},
    )
    pe = [signal for signal in pattern.signals if signal.side == n3.PE]
    assert [signal.signal_time.strftime("%H:%M") for signal in pe] == [
        "09:35",
        "10:00",
    ], pe
    assert math.isclose(pe[0].level, 25_776.55)
    assert math.isclose(pe[1].level, 25_646.0)
    assert pe[1].breakout_idx == 7, "the 09:50 breakdown must open the setup"
    assert pe[1].pullback_idx == 8
    assert math.isclose(pe[1].entry, 25_611.20)
    assert math.isclose(pe[1].stop, 25_666.30)
    assert pattern.states[7].pe_event["kind"] == "breakout"
    assert math.isclose(pattern.states[7].pe_event["level"], 25_646.0)
    print("✅ test_per_level_cooldown_keeps_a_second_level_alive PASSED")


def test_same_level_cooldown_suppresses_then_releases():
    """A second setup on the *same* level waits for cooldown_bars."""
    ce_rows = [
        (99.0, 100.0, 98.0, 99.5),      # 09:15
        (99.5, 104.0, 99.0, 103.5),     # 09:20 breakout
        (103.5, 104.0, 101.0, 101.5),   # 09:25 pullback
        (101.5, 105.6, 101.2, 105.5),   # 09:30 trigger -> cool until bar 8
        (105.5, 106.0, 100.0, 100.2),   # 09:35 back below the level
        (100.2, 104.5, 100.0, 104.0),   # 09:40 breakout inside cooldown
        (104.0, 105.0, 99.5, 99.8),     # 09:45 back below
        (99.8, 103.9, 99.6, 103.8),     # 09:50 breakout inside cooldown
        (103.8, 104.2, 99.9, 100.1),    # 09:55 back below
        (100.1, 104.6, 100.0, 104.2),   # 10:00 breakout allowed
        (104.2, 104.6, 101.0, 101.4),   # 10:05 pullback
        (101.4, 106.0, 101.2, 105.8),   # 10:10 trigger
    ]
    pe_rows = [
        (101.0, 102.0, 100.0, 100.5),   # 09:15
        (100.5, 101.0, 96.0, 96.5),     # 09:20 breakdown
        (96.5, 99.0, 96.2, 98.5),       # 09:25 pullback
        (98.5, 98.8, 94.6, 94.8),       # 09:30 trigger -> cool until bar 8
        (94.8, 95.0, 99.0, 98.9),       # 09:35 back above the level
        (98.9, 99.5, 96.0, 96.2),       # 09:40 breakdown inside cooldown
        (96.2, 98.0, 95.0, 97.9),       # 09:45 back above
        (97.9, 98.5, 95.5, 95.8),       # 09:50 breakdown inside cooldown
        (95.8, 96.5, 99.0, 98.7),       # 09:55 back above
        (98.7, 99.0, 96.5, 96.7),       # 10:00 breakdown allowed
        (96.7, 98.2, 96.4, 98.0),       # 10:05 pullback
        (98.0, 98.3, 94.2, 94.4),       # 10:10 trigger
    ]
    ce_pattern = n3.simulate_patterns(
        make_candles(ce_rows), base_config(cooldown_bars=5), track_states=True
    )
    ce = [signal for signal in ce_pattern.signals if signal.side == n3.CE]
    assert [signal.signal_idx for signal in ce] == [3, 11], ce
    assert ce_pattern.states[5].ce_event is None, "09:40 is still cooling"
    assert ce_pattern.states[7].ce_event is None, "09:50 is still cooling"

    pe_pattern = n3.simulate_patterns(
        make_candles(pe_rows), base_config(cooldown_bars=5), track_states=True
    )
    pe = [signal for signal in pe_pattern.signals if signal.side == n3.PE]
    assert [signal.signal_idx for signal in pe] == [3, 11], pe
    assert pe_pattern.states[5].pe_event is None, "09:40 is still cooling"
    assert pe_pattern.states[7].pe_event is None, "09:50 is still cooling"
    print("✅ test_same_level_cooldown_suppresses_then_releases PASSED")


def test_multi_level_candle_skips_the_cooling_extreme():
    """A candle crossing two levels arms the eligible one, not the cool one."""
    rows = [
        (106.00, 106.50, 105.50, 106.00),  # 09:15
        (106.00, 106.20, 95.50, 96.00),    # 09:20 breakdown of 100 only
        (96.00, 99.50, 95.80, 98.50),      # 09:25 pullback
        (98.50, 98.80, 94.20, 94.50),      # 09:30 trigger on 100 -> cooling
        (94.50, 108.60, 94.40, 108.00),    # 09:35 rally above both levels
        (108.00, 108.20, 96.00, 96.20),    # 09:40 breaks 110 *and* 100
    ]
    pattern = n3.simulate_patterns(
        make_candles(rows, start="2026-12-03 09:15:00"),
        base_config(cooldown_bars=5),
        track_states=True,
        ladder_overrides={date(2026, 12, 3): make_ladder([100.0, 110.0])},
    )
    pe = [signal for signal in pattern.signals if signal.side == n3.PE]
    assert len(pe) == 1, pe
    assert math.isclose(pe[0].level, 100.0)
    event = pattern.states[5].pe_event
    assert event is not None and event["kind"] == "breakout"
    assert math.isclose(event["level"], 110.0), "the cooling 100 level must be skipped"
    print("✅ test_multi_level_candle_skips_the_cooling_extreme PASSED")


def test_oi_blocked_trigger_arms_no_cooldown():
    """A Phase-3 block is not a trade: it must not cool the level down."""
    rows = [
        (99.0, 100.0, 98.0, 99.5),      # 09:15
        (99.5, 104.0, 99.0, 103.5),     # 09:20 breakout
        (103.5, 104.0, 101.0, 101.5),   # 09:25 pullback
        (101.5, 105.6, 101.2, 105.5),   # 09:30 trigger -> OI BLOCK
        (105.5, 106.0, 100.0, 100.2),   # 09:35 back below
        (100.2, 104.5, 100.0, 104.0),   # 09:40 fresh breakout must be seen
        (104.0, 104.2, 101.0, 101.4),   # 09:45 pullback
        (101.4, 106.0, 101.2, 105.8),   # 09:50 trigger -> OI BLOCK again
    ]
    cfg = base_config(
        cooldown_bars=5,
        oi_mode=n3.OI_MODE_LADDER,
        oi_ladder="100:10:10",
        oi_threshold=12.0,
    )
    pattern = n3.simulate_patterns(make_candles(rows), cfg, track_states=True)
    assert pattern.signals == [], pattern.signals
    assert pattern.blocked_ce == 2, "both attempts must reach the gate"
    assert pattern.states[3].ce_event["kind"] == "blocked"
    assert pattern.states[5].ce_event["kind"] == "breakout"
    print("✅ test_oi_blocked_trigger_arms_no_cooldown PASSED")


def test_min_risk_rejection_arms_no_cooldown():
    """A trigger rejected by ``min_risk_pts`` must not cool the level down."""
    rows = [
        (99.0, 100.0, 98.0, 99.5),      # 09:15
        (99.5, 104.0, 99.0, 103.5),     # 09:20 breakout
        (104.0, 104.2, 104.0, 103.5),   # 09:25 tight red pullback
        (103.5, 105.6, 103.2, 105.5),   # 09:30 trigger, risk 6.5 < 10
        (105.5, 106.0, 100.0, 100.2),   # 09:35 back below
        (100.2, 104.5, 100.0, 104.0),   # 09:40 fresh breakout must be seen
    ]
    pattern = n3.simulate_patterns(
        make_candles(rows),
        base_config(cooldown_bars=5, min_risk_pts=10.0),
        track_states=True,
    )
    assert pattern.signals == [], pattern.signals
    rejected = pattern.states[3].ce_event
    assert rejected is not None and rejected["kind"] == "blocked"
    assert "risk" in rejected["reason"]
    assert pattern.states[5].ce_event["kind"] == "breakout"
    print("✅ test_min_risk_rejection_arms_no_cooldown PASSED")


def test_cooldown_resets_on_a_new_session():
    """The per-level cooldown maps must not leak into the next trading day."""
    day_one = make_candles(
        [
            (99.0, 100.0, 98.0, 99.5),
            (99.5, 104.0, 99.0, 103.5),    # 09:20 breakout
            (103.5, 104.0, 101.0, 101.5),  # 09:25 pullback
            (101.5, 105.6, 101.2, 105.5),  # 09:30 trigger -> cooldown past EOD
            (105.5, 106.0, 104.0, 105.0),
        ],
        start="2026-11-16 09:15:00",
    )
    day_two = make_candles(
        [
            (99.0, 100.0, 98.0, 99.5),
            (99.5, 104.0, 99.0, 103.5),    # 09:20 breakout on the new day
            (103.5, 104.0, 101.0, 101.5),  # 09:25 pullback
            (101.5, 105.6, 101.2, 105.5),  # 09:30 trigger
        ],
        start="2026-11-17 09:15:00",
    )
    frame = pd.concat([day_one, day_two], ignore_index=True)
    pattern = n3.simulate_patterns(frame, base_config(cooldown_bars=5), track_states=True)
    ce = [signal for signal in pattern.signals if signal.side == n3.CE]
    assert [signal.signal_idx for signal in ce] == [3, 8], ce
    assert pattern.states[6].ce_event["kind"] == "breakout"
    print("✅ test_cooldown_resets_on_a_new_session PASSED")


def test_require_retest():
    """A pullback that stays far above the level fails the retest filter."""
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),
        (103.5, 104.0, 103.0, 103.2),  # low is 0.2 above level, outside default
        (103.2, 105.6, 103.0, 105.5),
    ]
    df = make_candles(rows)
    loose = n3.run_nifty_three_phase(df, base_config(require_retest=False))
    strict = n3.run_nifty_three_phase(
        df, base_config(require_retest=True, retest_dist=0.1)
    )
    assert len(loose.signals) == 1, loose.signals
    assert strict.signals == [], strict.signals
    print("✅ test_require_retest PASSED")


# ─────────────────────────────────────────────────────────────────────────────
# Backtest exits
# ─────────────────────────────────────────────────────────────────────────────


def test_same_bar_stop_wins():
    rows = list(ce_setup()[["open", "high", "low", "close"]].itertuples(index=False, name=None))
    rows[4] = (105.5, 121.0, 95.0, 119.0)  # both stop and target touched
    result = n3.run_nifty_three_phase(make_candles(rows), base_config())
    trade = result.trades[0]
    assert trade.reason == "stop", trade
    assert math.isclose(trade.r_multiple, -1.0, rel_tol=1e-9), trade
    print("✅ test_same_bar_stop_wins PASSED")


def test_gap_through_stop_fills_at_open():
    rows = list(ce_setup()[["open", "high", "low", "close"]].itertuples(index=False, name=None))
    rows[4] = (90.0, 92.0, 89.0, 91.0)  # gaps below the 96 stop
    result = n3.run_nifty_three_phase(make_candles(rows), base_config())
    trade = result.trades[0]
    assert trade.reason == "stop", trade
    assert math.isclose(trade.exit, 90.0)
    assert trade.r_multiple < -1.0
    print("✅ test_gap_through_stop_fills_at_open PASSED")


def test_square_off():
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),
        (103.5, 104.0, 101.0, 101.5),
        (101.5, 105.6, 101.2, 105.5),  # 09:30 trigger
        (105.5, 106.0, 104.0, 105.0),  # 09:35
    ]
    df = make_candles(rows)
    # Move the post-entry candle to 15:15 so square-off triggers.
    df.loc[4, "timestamp"] = pd.Timestamp("2026-11-16 15:15:00", tz=IST)
    result = n3.run_nifty_three_phase(df, base_config())
    trade = result.trades[0]
    assert trade.reason == "square_off", trade
    assert math.isclose(trade.exit, 105.5)
    print("✅ test_square_off PASSED")


# ─────────────────────────────────────────────────────────────────────────────
# Phase 3 — OI gate truth table
# ─────────────────────────────────────────────────────────────────────────────


def _oi_cfg(**overrides) -> n3.Nifty3PConfig:
    values = dict(
        oi_mode=n3.OI_MODE_LADDER,
        oi_ladder="25500:60:40,25550:55:38,25600:30:70",
        oi_threshold=7.0,
        oi_strike_step=50,
        oi_strike_band=100.0,
        oi_require_near=True,
    )
    values.update(overrides)
    return n3.Nifty3PConfig(**values)


def test_oi_gate_manual_ladder():
    cfg = _oi_cfg()
    rows = n3.parse_oi_ladder(cfg.oi_ladder)
    ce = n3.evaluate_oi_gate(n3.CE, 25520.0, cfg, rows)
    assert ce.passed and ce.ref_strike == 25500.0 and math.isclose(ce.diff, 20.0)
    pe = n3.evaluate_oi_gate(n3.PE, 25520.0, cfg, rows)
    assert not pe.passed and math.isclose(pe.diff, -20.0)
    pe2 = n3.evaluate_oi_gate(n3.PE, 25600.0, cfg, rows)
    assert pe2.passed and pe2.ref_strike == 25600.0
    print("✅ test_oi_gate_manual_ladder PASSED")


def test_oi_gate_nearest_strike_missing():
    cfg = _oi_cfg(oi_threshold=-100.0)
    rows = n3.parse_oi_ladder(cfg.oi_ladder)
    missing = n3.evaluate_oi_gate(n3.CE, 25750.0, cfg, rows)
    assert not missing.passed, missing
    assert not missing.near_ok
    assert missing.available is True
    assert missing.ref_strike == 25750.0
    assert "nearest strike 25750 not found" in missing.reason
    fallback = n3.evaluate_oi_gate(
        n3.CE,
        25750.0,
        _oi_cfg(oi_threshold=-100.0, oi_require_near=False),
        rows,
    )
    assert fallback.passed, fallback
    assert fallback.ref_strike == 25600.0
    print("✅ test_oi_gate_nearest_strike_missing PASSED")


def test_oi_gate_offset_and_pcr():
    rows = n3.parse_oi_ladder("25500:60:40,25550:55:38,25600:30:70")
    offset = n3.evaluate_oi_gate(
        n3.CE, 25520.0, _oi_cfg(oi_strike_offset=1), rows
    )
    assert offset.ref_strike == 25550.0 and math.isclose(offset.diff, 17.0)
    pcr_fail = n3.evaluate_oi_gate(
        n3.CE, 25520.0, _oi_cfg(pcr_min_ce=1.2), rows
    )
    assert not pcr_fail.passed and not pcr_fail.pcr_ok
    bad_parse = n3.parse_oi_ladder("bad, 1:2, 0:1:1, -5:1:1, 25500:10:20")
    assert len(bad_parse) == 1 and bad_parse[0].strike == 25500.0
    print("✅ test_oi_gate_offset_and_pcr PASSED")


def test_oi_gate_two_values_and_off():
    cfg = n3.Nifty3PConfig(
        oi_mode=n3.OI_MODE_TWO,
        oi_put_now=50.0,
        oi_call_now=40.0,
        oi_threshold=7.0,
        oi_two_strike=25500.0,
        oi_strike_band=100.0,
    )
    ce = n3.evaluate_oi_gate(n3.CE, 25520.0, cfg)
    assert ce.passed and ce.ref_strike == 25500.0 and math.isclose(ce.diff, 10.0)
    pe = n3.evaluate_oi_gate(n3.PE, 25520.0, cfg)
    assert not pe.passed and math.isclose(pe.diff, -10.0)
    unset = n3.evaluate_oi_gate(
        n3.CE, 25520.0, n3.Nifty3PConfig(oi_mode=n3.OI_MODE_TWO)
    )
    assert not unset.passed and not unset.available
    off = n3.evaluate_oi_gate(n3.CE, 25520.0, n3.Nifty3PConfig())
    assert off.passed and off.available
    empty = n3.evaluate_oi_gate(n3.CE, 25520.0, _oi_cfg(oi_ladder=""), [])
    assert not empty.passed and not empty.available
    print("✅ test_oi_gate_two_values_and_off PASSED")


def test_nearest_strike_rounding_and_offset():
    assert n3._nearest_strike(25000.0, 50) == 25000.0
    assert n3._nearest_strike(25024.9, 50) == 25000.0
    assert n3._nearest_strike(25025.0, 50) == 25050.0
    assert n3._nearest_strike(25074.9, 50) == 25050.0
    assert n3._nearest_strike(25075.0, 50) == 25100.0
    assert n3._nearest_strike(25100.0, 50) == 25100.0
    assert n3._nearest_strike(25010.0, 50, offset=1) == 25050.0
    assert n3._nearest_strike(25010.0, 50, offset=-1) == 24950.0
    assert n3._nearest_strike(25010.0, 0) == 25010.0
    print("✅ test_nearest_strike_rounding_and_offset PASSED")


def test_oi_gate_two_auto_nearest_strike():
    cfg = n3.Nifty3PConfig(
        oi_mode=n3.OI_MODE_TWO,
        oi_put_now=60.0,
        oi_call_now=40.0,
        oi_threshold=7.0,
        oi_strike_step=50,
        oi_two_strike=0.0,
        oi_require_near=True,
    )
    ce = n3.evaluate_oi_gate(n3.CE, 25010.0, cfg)
    assert ce.ref_strike == 25000.0, ce
    assert ce.near_ok is True, ce
    assert math.isclose(ce.diff, 20.0)
    assert ce.passed is True

    manual = n3.evaluate_oi_gate(
        n3.CE,
        25010.0,
        n3.Nifty3PConfig(
            oi_mode=n3.OI_MODE_TWO,
            oi_put_now=60.0,
            oi_call_now=40.0,
            oi_threshold=7.0,
            oi_strike_step=50,
            oi_two_strike=25100.0,
            oi_require_near=True,
        ),
    )
    assert manual.near_ok is False
    assert manual.passed is False
    assert manual.ref_strike == 25100.0
    assert "does not match nearest strike 25000" in manual.reason
    print("✅ test_oi_gate_two_auto_nearest_strike PASSED")


def test_oi_gate_ladder_uses_exact_nearest_strike():
    rows = n3.parse_oi_ladder("25000:60:40,25050:55:38,25100:30:70")
    cfg = _oi_cfg(
        oi_ladder="25000:60:40,25050:55:38,25100:30:70",
        oi_threshold=7.0,
        oi_strike_step=50,
        oi_require_near=True,
    )
    ce = n3.evaluate_oi_gate(n3.CE, 25030.0, cfg, rows)
    assert ce.ref_strike == 25050.0 and ce.near_ok is True
    assert math.isclose(ce.diff, 17.0) and ce.passed is True

    pe = n3.evaluate_oi_gate(n3.PE, 25030.0, cfg, rows)
    assert pe.ref_strike == 25050.0 and pe.near_ok is True
    assert math.isclose(pe.diff, -17.0) and pe.passed is False

    sparse = n3.parse_oi_ladder("25000:60:40,25100:30:70")
    missing = n3.evaluate_oi_gate(n3.CE, 25030.0, cfg, sparse)
    assert missing.available is True
    assert missing.passed is False
    assert missing.near_ok is False
    assert missing.ref_strike == 25050.0
    assert (
        missing.reason
        == "nearest strike 25050 not found in OI ladder"
    )

    fallback = n3.evaluate_oi_gate(
        n3.CE,
        25030.0,
        _oi_cfg(
            oi_ladder="25000:60:40,25100:30:70",
            oi_threshold=7.0,
            oi_strike_step=50,
            oi_require_near=False,
        ),
        sparse,
    )
    assert fallback.near_ok is True
    assert fallback.ref_strike == 25000.0
    assert fallback.passed is True
    print("✅ test_oi_gate_ladder_uses_exact_nearest_strike PASSED")


def test_oi_ladder_keeps_strike_with_missing_leg():
    """A ``nan`` leg is sanitised to 0 so the strike survives (E5)."""
    rows = n3.parse_oi_ladder("25000:40.00:50.00,25050:50.00:nan,25100:90.00:30.00")
    assert [row.strike for row in rows] == [25000.0, 25050.0, 25100.0], rows
    assert math.isclose(rows[1].put_oi, 50.0) and rows[1].call_oi == 0.0
    cfg = _oi_cfg(
        oi_ladder="25000:40.00:50.00,25050:50.00:nan,25100:90.00:30.00",
        oi_threshold=7.0,
    )
    gate = n3.evaluate_oi_gate(n3.CE, 25050.0, cfg, rows)
    assert gate.near_ok is True, gate
    assert gate.reason == "passed", gate
    assert gate.call_oi == 0.0 and math.isclose(gate.diff, 50.0)
    print("✅ test_oi_ladder_keeps_strike_with_missing_leg PASSED")


def test_oi_gate_pcr_filter_fails_closed_without_call_oi():
    """A configured PCR filter cannot pass when total call OI is zero (E7)."""
    rows = n3.parse_oi_ladder("25000:50:0,25050:60:0")
    blocked = n3.evaluate_oi_gate(
        n3.CE,
        25000.0,
        _oi_cfg(oi_ladder="25000:50:0,25050:60:0", oi_threshold=12.0, pcr_min_ce=1.2),
        rows,
    )
    assert blocked.pcr is None and blocked.pcr_ok is False, blocked
    assert blocked.passed is False
    assert "PCR unavailable" in blocked.reason, blocked.reason

    pe_blocked = n3.evaluate_oi_gate(
        n3.PE,
        25000.0,
        _oi_cfg(oi_ladder="25000:50:0,25050:60:0", oi_threshold=12.0, pcr_max_pe=0.8),
        rows,
    )
    assert pe_blocked.passed is False and "PCR unavailable" in pe_blocked.reason

    # With no PCR bound configured the zero-call-OI book is not blocked by PCR.
    unbound = n3.evaluate_oi_gate(
        n3.CE,
        25000.0,
        _oi_cfg(oi_ladder="25000:50:0,25050:60:0", oi_threshold=12.0),
        rows,
    )
    assert unbound.pcr is None and unbound.pcr_ok is True, unbound
    assert unbound.passed is True
    print("✅ test_oi_gate_pcr_filter_fails_closed_without_call_oi PASSED")


def test_oi_gate_blocks_signal():
    """A failing Phase-3 gate must suppress the signal and count the block."""
    cfg = base_config(
        oi_mode=n3.OI_MODE_LADDER,
        oi_ladder="25500:10:30,25600:10:30",  # CE diffs are negative
        oi_threshold=7.0,
        oi_strike_band=500.0,
    )
    result = n3.run_nifty_three_phase(ce_setup(), cfg)
    assert result.signals == [], result.signals
    assert result.blocked_ce == 1 and result.blocked_pe == 0
    print("✅ test_oi_gate_blocks_signal PASSED")


# ─────────────────────────────────────────────────────────────────────────────
# Integration / determinism
# ─────────────────────────────────────────────────────────────────────────────


def _synthetic_days(days: int = 12, seed: int = 11) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    price = 24500.0
    t0 = pd.Timestamp("2026-09-01 09:15:00", tz=IST)
    for day in range(days):
        for bar in range(75):
            price += float(rng.normal(0, 9))
            o = price + float(rng.normal(0, 2.5))
            c = price + float(rng.normal(0, 2.5))
            h = max(o, c) + abs(float(rng.normal(0, 5)))
            low = min(o, c) - abs(float(rng.normal(0, 5)))
            rows.append(
                {
                    "timestamp": t0 + pd.Timedelta(days=day) + pd.Timedelta(minutes=5 * bar),
                    "open": o,
                    "high": h,
                    "low": low,
                    "close": c,
                    "volume": 0.0,
                }
            )
    return pd.DataFrame(rows)


def test_synthetic_replay_is_deterministic():
    df = _synthetic_days()
    cfg = n3.Nifty3PConfig()
    first = n3.run_nifty_three_phase(df, cfg)
    second = n3.run_nifty_three_phase(df, cfg)
    assert first.metrics == second.metrics, (first.metrics, second.metrics)
    assert [trade.to_dict() for trade in first.trades] == [
        trade.to_dict() for trade in second.trades
    ]
    assert first.bars == len(df)
    assert len(first.ladders) > 0
    for signal in first.signals:
        assert signal.risk > 0
        assert signal.target > signal.entry > signal.stop or (
            signal.target < signal.entry < signal.stop
        )
    assert first.metrics["trades"] == len(first.trades)
    print(
        f"  synthetic replay: {len(first.signals)} signals, "
        f"{first.metrics['trades']} trades, {first.metrics['total_r']:+.2f}R"
    )
    print("✅ test_synthetic_replay_is_deterministic PASSED")


def test_patterns_have_no_lookahead():
    """Appending future candles must not change signals on earlier bars."""
    df = _synthetic_days(10, seed=23)
    cut = 6 * 75 + 40
    cfg = n3.Nifty3PConfig()
    full = n3.simulate_patterns(df, cfg)
    truncated = n3.simulate_patterns(df.iloc[: cut + 1].reset_index(drop=True), cfg)
    full_early = [
        (
            signal.side,
            signal.signal_idx,
            round(signal.level, 6),
            round(signal.entry, 6),
            round(signal.stop, 6),
        )
        for signal in full.signals
        if signal.signal_idx <= cut
    ]
    trunc = [
        (
            signal.side,
            signal.signal_idx,
            round(signal.level, 6),
            round(signal.entry, 6),
            round(signal.stop, 6),
        )
        for signal in truncated.signals
    ]
    assert full_early == trunc, (full_early, trunc)
    print(f"✅ test_patterns_have_no_lookahead PASSED ({len(trunc)} signals before cut)")


def test_respect_build_window():
    """Pine's buildDays window skips ladder builds before the window."""
    df = _synthetic_days(12, seed=31)
    cfg = n3.Nifty3PConfig(respect_build_window=True, build_days=3)
    result = n3.simulate_patterns(df, cfg)
    dates = sorted(result.ladders)
    assert dates, "the window should still build the final sessions"
    assert (df["timestamp"].iloc[-1].date() - dates[0]).days <= 3
    for signal in result.signals:
        assert signal.signal_time.date() >= dates[0]
    print(f"✅ test_respect_build_window PASSED ({len(dates)} sessions built)")


def test_metrics_math():
    def trade(r: float) -> n3.Trade:
        return n3.Trade(
            side=n3.CE,
            signal_idx=0,
            signal_time=pd.Timestamp("2026-01-01", tz=IST),
            entry_idx=0,
            entry_time=pd.Timestamp("2026-01-01", tz=IST),
            entry=100.0,
            stop=90.0,
            target=115.0,
            exit_idx=1,
            exit_time=pd.Timestamp("2026-01-01 00:05", tz=IST),
            exit=100.0 + r * 10.0,
            reason="target" if r > 0 else "stop",
            risk=10.0,
            points=r * 10.0,
            r_multiple=r,
            mfe_points=abs(r) * 10.0,
            mae_points=0.0,
            bars_held=1,
            level=100.0,
        )

    metrics = n3.compute_metrics([trade(1.5), trade(-1.0), trade(-1.0)])
    assert metrics["trades"] == 3
    assert math.isclose(metrics["total_r"], -0.5)
    assert math.isclose(metrics["win_rate_pct"], 33.33, abs_tol=0.01)
    assert math.isclose(metrics["profit_factor"], 1.5 / 2.0)
    assert math.isclose(metrics["max_drawdown_r"], 2.0)
    assert n3.compute_metrics([])["trades"] == 0
    print("✅ test_metrics_math PASSED")


if __name__ == "__main__":
    failures = 0
    tests = [
        test_geometric_tree_shape_and_means,
        test_tag_merge_and_strength,
        test_ladder_min_gap_and_confluence,
        test_pins_and_aux,
        test_prepare_candles_newest_duplicate_and_naive_timezones,
        test_no_lookahead_ladder,
        test_ce_pattern_signal_and_target,
        test_pe_pattern_signal_and_target,
        test_trigger_must_be_next_candle,
        test_intrabar_wick_breach_is_logged_without_entry,
        test_wick_breach_kept_when_same_bar_expires,
        test_breakout_invalidation,
        test_session_filter_blocks_entries,
        test_cooldown_blocks_back_to_back_signals,
        test_per_level_cooldown_keeps_a_second_level_alive,
        test_same_level_cooldown_suppresses_then_releases,
        test_multi_level_candle_skips_the_cooling_extreme,
        test_oi_blocked_trigger_arms_no_cooldown,
        test_min_risk_rejection_arms_no_cooldown,
        test_cooldown_resets_on_a_new_session,
        test_require_retest,
        test_same_bar_stop_wins,
        test_gap_through_stop_fills_at_open,
        test_square_off,
        test_oi_gate_manual_ladder,
        test_oi_gate_nearest_strike_missing,
        test_oi_gate_offset_and_pcr,
        test_oi_gate_two_values_and_off,
        test_nearest_strike_rounding_and_offset,
        test_oi_gate_two_auto_nearest_strike,
        test_oi_gate_ladder_uses_exact_nearest_strike,
        test_oi_ladder_keeps_strike_with_missing_leg,
        test_oi_gate_pcr_filter_fails_closed_without_call_oi,
        test_oi_gate_blocks_signal,
        test_synthetic_replay_is_deterministic,
        test_patterns_have_no_lookahead,
        test_respect_build_window,
        test_metrics_math,
    ]
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            failures += 1
            import traceback

            traceback.print_exc()
            print(f"❌ {test.__name__}: {type(exc).__name__}: {exc}")
    print("\n" + ("ALL 3-PHASE TESTS PASSED ✅" if not failures else f"{failures} FAILED ❌"))
    raise SystemExit(1 if failures else 0)
