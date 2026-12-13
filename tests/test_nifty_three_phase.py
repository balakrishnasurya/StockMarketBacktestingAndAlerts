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

# Lab-case traceability (see docs/LAB_CASE_TRACEABILITY.md): wick-trigger
# reviews are Lab cases 3 (CE) and 4 (PE); cases 15/16 (`6b828d493ecb` /
# `b4ac290657d9`) fixed the crossing-price fill with the 30/45 plan and removed
# the Intrabar / Bar close choice; case 5 (pe_reclaim) was revised on
# 2026-12-11: pullback wick depth is unrestricted, but a close through the
# broken level invalidates the setup (CE mirrored); case 6 (ce_retest) removed
# the pullback retest gate (require_retest/retest_dist); case 7 (ce_rearm)
# accepted the existing re-arm rule; case 8 (ce_expiry) accepted the existing
# pullback-wait expiry; case 9 (ce_invalidated) revised 2026-12-11: a close
# through the broken level invalidates (accepted; PE mirrored); case 10
# (ce_exact_buffer) confirmed the wick above the pullback high triggers with no
# +1 buffer; case 11
# (ce_outside_session) extended the active session to 09:20–15:15 IST; case 12
# (ce_two_levels) accepted the highest crossed CE level; case 13 (ce_cooldown)
# kept the 5-bar per-level cooldown; case 14 (pe_other_level_cooldown) confirmed
# one level's cooldown does not block another level's setup; case 17
# (7d45d13a8b0d) kept the strict-close breakout (a wick touch is not one);
# case 18 (e15e4f2c695a) confirmed a wick crossing the level is not enough;
# case 19 (1d72a4d759a6) removed the default 3-point breakout buffer; case 20
# (b6990bcbb2c0) confirmed the PE mirror (a wick touch is not a breakdown);
# case 21 (213d1743acb5) confirmed a wick crossing is not enough; case 22
# (eb2276445ab2) confirmed the zero default buffer on the PE side; case 23
# (0a25640921e6) confirmed exact-touch pullbacks arm despite legacy retest
# settings; case 24 (3060d781efb1) kept the delayed trigger with max_wait_trig = 0;
# case 25 (db5308a5423b) confirmed the PE mirror; case 26 (0c4ed35e0d82)
# confirmed an exact touch of the pullback low does not trigger.
# Manual review 2026-12-13: 75% gap-progress rule + design-A re-anchor — see the
# "#ManualReview" comments in nifty_three_phase.py (Nifty3PConfig fields plus the
# CE/PE trigger blocks) and the three tests below.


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
    """CE clean setup; fill rule from Lab cases 15/16 (crossing entry, fixed 30/45)."""
    df = ce_setup()
    result = n3.run_nifty_three_phase(df, base_config())
    assert len(result.signals) == 1, result.signals
    signal = result.signals[0]
    assert signal.side == n3.CE
    assert signal.signal_idx == 3
    assert math.isclose(signal.level, 100.0)
    assert math.isclose(signal.entry, 104.0)
    assert math.isclose(signal.stop, 74.0)
    assert math.isclose(signal.risk, 30.0)
    assert math.isclose(signal.target, 149.0)
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.reason == "end_of_data", trade
    assert math.isclose(trade.r_multiple, (120.0 - 104.0) / 30.0, rel_tol=1e-9), trade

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
    """PE clean setup; fill rule from Lab cases 15/16 (crossing entry, fixed 30/45)."""
    df = pe_setup()
    result = n3.run_nifty_three_phase(df, base_config())
    assert len(result.signals) == 1, result.signals
    signal = result.signals[0]
    assert signal.side == n3.PE
    assert signal.signal_idx == 3
    assert math.isclose(signal.entry, 96.2)
    assert math.isclose(signal.stop, 126.2)
    assert math.isclose(signal.risk, 30.0)
    assert math.isclose(signal.target, 51.2)
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.reason == "end_of_data", trade
    assert math.isclose(trade.r_multiple, (96.2 - 80.5) / 30.0, rel_tol=1e-9), trade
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


def test_wick_break_triggers_at_crossing_price():
    """A wick through the pullback level fires at the crossing price.

    Lab cases 4/16 (PE mirror); fill rule from Lab cases 15/16.
    Reviewed 2026-12-09: enter at the trigger level (no close wait), with the
    fixed 30-point stop and 45-point target.
    """
    rows = [
        (101.0, 102.0, 100.0, 100.5),
        (100.5, 101.0, 96.0, 96.5),
        (96.5, 99.0, 96.2, 98.5),
        (98.5, 98.8, 94.6, 96.0),   # wick below the 96.20 pullback low
        (96.0, 96.2, 80.5, 81.0),
    ]
    df = make_candles(rows)

    result = n3.run_nifty_three_phase(df, base_config())
    assert len(result.signals) == 1, result.signals
    signal = result.signals[0]
    assert signal.side == n3.PE
    assert signal.signal_idx == 3
    assert math.isclose(signal.entry, 96.2)
    assert math.isclose(signal.stop, 126.2)
    assert math.isclose(signal.risk, 30.0)
    assert math.isclose(signal.target, 51.2)
    pattern = n3.simulate_patterns(df, base_config(), track_states=True)
    assert [state.pe_event["kind"] for state in pattern.states if state.pe_event] == [
        "breakout",
        "armed",
        "trigger",
    ]
    print("✅ test_wick_break_triggers_at_crossing_price PASSED")


def test_ce_wick_review_case_triggers_at_crossing_price():
    """Lab cases 3 (ce_wick) and 15 (`6b828d493ecb`): wick trigger, crossing entry.

    Reviewed 2026-12-09 for case 15: enter when the next candle crosses the
    104.00 pullback high — no +1 buffer and no close wait — with a 30-point
    stop below the entry and a 45-point target above it.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),
        (103.5, 104.0, 101.0, 101.5),
        (101.5, 105.6, 101.2, 104.0),  # high 105.6 clears the 104.0 pullback high
    ]
    df = make_candles(rows)
    pattern = n3.simulate_patterns(df, base_config(), track_states=True)
    assert [event["kind"] for state in pattern.states for event in state.ce_events] == [
        "breakout",
        "armed",
        "trigger",
    ]
    result = n3.run_nifty_three_phase(df, base_config())
    assert len(result.signals) == 1, result.signals
    signal = result.signals[0]
    assert signal.side == n3.CE
    assert signal.signal_idx == 3
    assert math.isclose(signal.level, 100.0)
    assert math.isclose(signal.entry, 104.0)
    assert math.isclose(signal.stop, 74.0)
    assert math.isclose(signal.risk, 30.0)
    assert math.isclose(signal.target, 149.0)
    print("✅ test_ce_wick_review_case_triggers_at_crossing_price PASSED")


def test_pe_wick_review_case_triggers_at_crossing_price():
    """Lab cases 4 (pe_wick) and 16 (`b4ac290657d9`): entry at the 96.20 crossing.

    Reviewed 2026-12-09 for case 16: enter when the next candle crosses below
    the 96.20 pullback low — no -1 buffer and no close wait — with a 30-point
    stop above the entry and a 45-point target below it.
    """
    rows = [
        (101.0, 102.0, 100.0, 100.5),
        (100.5, 101.0, 96.0, 96.5),
        (96.5, 99.0, 96.2, 98.5),
        (98.5, 98.8, 94.6, 96.0),  # low 94.6 clears the 96.20 pullback low
    ]
    df = make_candles(rows)
    pattern = n3.simulate_patterns(df, base_config(), track_states=True)
    assert [event["kind"] for state in pattern.states for event in state.pe_events] == [
        "breakout",
        "armed",
        "trigger",
    ]
    result = n3.run_nifty_three_phase(df, base_config())
    assert len(result.signals) == 1, result.signals
    signal = result.signals[0]
    assert signal.side == n3.PE
    assert signal.signal_idx == 3
    assert math.isclose(signal.level, 100.0)
    assert math.isclose(signal.entry, 96.2)
    assert math.isclose(signal.stop, 126.2)
    assert math.isclose(signal.risk, 30.0)
    assert math.isclose(signal.target, 51.2)
    print("✅ test_pe_wick_review_case_triggers_at_crossing_price PASSED")


def test_wick_breach_logged_when_colour_filter_rejects():
    """Lab cases 3/15: a colour-rejected wick is logged, not silently dropped."""
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),
        (103.5, 104.0, 101.0, 101.5),   # red pullback -> armed at high 104.0
        (104.5, 105.6, 104.0, 104.2),   # red candle wicks through 104.0
    ]
    df = make_candles(rows)
    config = base_config()
    pattern = n3.simulate_patterns(df, config, track_states=True)
    wick_events = [
        state.ce_event
        for state in pattern.states
        if state.ce_event and state.ce_event.get("kind") == "wick"
    ]
    assert len(wick_events) == 1, wick_events
    assert "104.00" in wick_events[0]["reason"], wick_events[0]
    assert n3.run_nifty_three_phase(df, config).signals == []

    unfiltered = n3.run_nifty_three_phase(
        df, base_config(require_green_trig=False)
    )
    assert len(unfiltered.signals) == 1, unfiltered.signals
    assert unfiltered.signals[0].signal_idx == 3
    assert math.isclose(unfiltered.signals[0].entry, 104.0)
    print("✅ test_wick_breach_logged_when_colour_filter_rejects PASSED")


def test_wick_breach_kept_when_same_bar_expires():
    """Lab cases 3/15: the wick breach survives a same-bar expiry."""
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
    assert "104.00" in state.ce_events[0]["reason"]
    assert state.ce_events[1]["reason"]
    # The legacy single-event slot keeps its old (last-event) meaning.
    assert state.ce_event is not None and state.ce_event["kind"] == "expired"
    # Bars without a wick breach still carry exactly one event.
    assert [event["kind"] for event in pattern.states[2].ce_events] == ["armed"]
    print("✅ test_wick_breach_kept_when_same_bar_expires PASSED")


def test_pe_pullback_closing_above_the_level_invalidates():
    """Lab case #5 (revised 2026-12-11): a close above 100 kills the PE idea."""
    rows = [
        (101.0, 102.0, 100.0, 100.5),   # 09:15 base
        (100.5, 101.0, 96.0, 96.5),     # 09:20 PE breakdown below 100
        (96.5, 109.0, 96.2, 108.5),     # 09:25 green pullback closes above 100
        (108.5, 108.8, 92.5, 93.0),     # 09:30 fresh breakdown after invalidation
    ]
    df = make_candles(rows)
    pattern = n3.simulate_patterns(df, base_config(), track_states=True)
    assert [state.pe_event["kind"] for state in pattern.states[1:]] == [
        "breakout", "invalidated", "breakout",
    ]
    assert pattern.states[2].pe_state == 0
    assert pattern.states[2].pe_level is None
    assert "close 108.50 above level 100.00" in pattern.states[2].pe_event["reason"]
    assert pattern.states[3].pe_event["kind"] == "breakout"
    assert n3.run_nifty_three_phase(df, base_config()).signals == []
    print("✅ test_pe_pullback_closing_above_the_level_invalidates PASSED")


def test_armed_pullback_can_update_within_max_wait_pb():
    """The pullback high/low can be refined while the setup stays armed."""
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),     # CE breakout above 100
        (103.5, 104.0, 101.0, 101.5),   # initial red pullback
        (101.5, 102.5, 100.8, 101.2),   # lower-high red pullback update
        (101.2, 104.6, 101.0, 104.2),   # green trigger above 102.5
        (104.2, 110.0, 104.0, 109.0),
    ]
    df = make_candles(rows)
    config = base_config()
    pattern = n3.simulate_patterns(df, config, track_states=True)
    assert pattern.states[2].ce_event["kind"] == "armed"
    assert pattern.states[3].ce_event["kind"] == "armed"
    assert pattern.states[3].ce_pb_high == 102.5
    assert pattern.states[4].ce_signal is True

    result = n3.run_nifty_three_phase(df, config)
    assert len(result.signals) == 1, result.signals
    assert math.isclose(result.signals[0].entry, 102.5)
    assert math.isclose(result.signals[0].stop, 72.5)
    assert math.isclose(result.signals[0].target, 147.5)
    print("✅ test_armed_pullback_can_update_within_max_wait_pb PASSED")


def test_ce_rearm_review_case_trails_trigger_to_the_lower_high():
    """Lab case #7 (ce_rearm): accepted re-arm behavior, no strategy change.

    The reviewer accepted the current rule: the second lower-high red pullback
    trails the trigger line down to its high while keeping the same breakout
    setup, and the 09:35 green candle triggers it.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),    # 09:20 CE breakout above 100
        (103.5, 104.0, 101.0, 101.5),  # 09:25 first red pullback, high 104.0
        (101.5, 102.5, 100.8, 101.2),  # 09:30 lower-high red pullback, high 102.5
        (101.2, 104.6, 101.0, 104.2),  # 09:35 green trigger through 102.5
    ]
    df = make_candles(rows)
    config = base_config()

    pattern = n3.simulate_patterns(df, config, track_states=True)
    assert [state.ce_event["kind"] for state in pattern.states[1:]] == [
        "breakout", "armed", "armed", "trigger",
    ]
    assert pattern.states[2].ce_pb_high == 104.0
    assert pattern.states[3].ce_pb_high == 102.5  # trigger line trails to the lower high
    assert pattern.states[3].ce_level == 100.0    # still the same breakout setup
    assert all(not state.ce_signal for state in pattern.states[:4])
    assert pattern.states[4].ce_signal is True

    result = n3.run_nifty_three_phase(df, config)
    assert [(signal.side, signal.signal_idx) for signal in result.signals] == [(n3.CE, 4)]
    assert math.isclose(result.signals[0].entry, 102.5)  # trigger line is the lower high
    assert math.isclose(result.signals[0].stop, 72.5)
    assert math.isclose(result.signals[0].target, 147.5)
    print("✅ test_ce_rearm_review_case_trails_trigger_to_the_lower_high PASSED")


def test_pe_reclaim_review_case_rejects_a_close_back_above_the_level():
    """Lab case #5 (pe_reclaim), revised 2026-12-11: the close is the rule.

    The 09:25 green pullback closes at 108.50, above the broken 100.00 level.
    The PE setup must invalidate at 09:25, and the 09:30 candle is a fresh
    breakdown, not a trigger for the old setup. No call is emitted.
    """
    rows = [
        (101.0, 102.0, 100.0, 100.5),   # 09:15 base
        (100.5, 101.0, 96.0, 96.5),     # 09:20 PE breakdown below 100
        (96.5, 109.0, 96.2, 108.5),     # 09:25 green pullback closes above 100
        (108.5, 108.8, 92.5, 93.0),     # 09:30 fresh breakdown after invalidation
    ]
    df = make_candles(rows)
    pattern = n3.simulate_patterns(df, base_config(), track_states=True)
    assert [state.pe_event["kind"] for state in pattern.states[1:]] == [
        "breakout", "invalidated", "breakout",
    ]
    assert pattern.states[2].pe_event["kind"] == "invalidated"
    assert "close 108.50 above level 100.00" in pattern.states[2].pe_event["reason"]
    assert pattern.states[3].pe_event["kind"] == "breakout"
    assert pattern.states[3].pe_state == 1
    assert n3.run_nifty_three_phase(df, base_config()).signals == []

    # pb_tol is a deprecated no-op: no tolerance can resurrect this setup.
    for tolerance in (0.0, 50.0, 500.0):
        alt = n3.simulate_patterns(
            df, base_config(pb_tol=tolerance), track_states=True
        )
        assert [state.pe_event["kind"] for state in alt.states[1:]] == [
            "breakout", "invalidated", "breakout",
        ]
    assert math.isclose(n3.Nifty3PConfig().pb_tol, 50.0)
    print("✅ test_pe_reclaim_review_case_rejects_a_close_back_above_the_level PASSED")


def test_pullback_wick_depth_is_unrestricted_but_the_close_is_not():
    """Case #5 boundary: the wick may go anywhere; the close may not cross."""
    ce_rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),          # CE breakout above 100
        (103.5, 104.0, -200.0, 101.5),      # wick 300 points below, close above 100
        (101.5, 105.6, 101.2, 105.5),       # trigger above the pullback high
    ]
    ce = n3.simulate_patterns(make_candles(ce_rows), base_config(), track_states=True)
    assert [state.ce_event["kind"] for state in ce.states[1:]] == [
        "breakout", "armed", "trigger",
    ]
    assert math.isclose(ce.states[2].ce_pb_low, -200.0)
    assert [(signal.side, signal.signal_idx) for signal in ce.signals] == [(n3.CE, 3)]
    assert math.isclose(ce.signals[0].entry, 104.0)

    ce_close = ce_rows[:2] + [(103.5, 104.0, 99.99, 99.99)]
    rejected = n3.simulate_patterns(
        make_candles(ce_close), base_config(), track_states=True
    )
    assert [state.ce_event["kind"] for state in rejected.states[1:]] == [
        "breakout", "invalidated",
    ]
    assert rejected.states[2].ce_state == 0
    assert n3.run_nifty_three_phase(make_candles(ce_close), base_config()).signals == []

    pe_rows = [
        (101.0, 102.0, 100.0, 100.5),
        (100.5, 101.0, 96.0, 96.5),          # PE breakdown below 100
        (96.5, 400.0, 96.2, 98.5),           # wick 300 points above, close below 100
        (98.5, 98.8, 94.6, 94.8),            # trigger below the pullback low
    ]
    pe = n3.simulate_patterns(make_candles(pe_rows), base_config(), track_states=True)
    assert [state.pe_event["kind"] for state in pe.states[1:]] == [
        "breakout", "armed", "trigger",
    ]
    assert math.isclose(pe.states[2].pe_pb_high, 400.0)
    assert [(signal.side, signal.signal_idx) for signal in pe.signals] == [(n3.PE, 3)]
    assert math.isclose(pe.signals[0].entry, 96.2)

    pe_close = pe_rows[:2] + [(96.5, 100.01, 96.2, 100.01)]
    pe_rejected = n3.simulate_patterns(
        make_candles(pe_close), base_config(), track_states=True
    )
    assert [state.pe_event["kind"] for state in pe_rejected.states[1:]] == [
        "breakout", "invalidated",
    ]
    assert pe_rejected.states[2].pe_state == 0
    assert n3.run_nifty_three_phase(make_candles(pe_close), base_config()).signals == []
    print("✅ test_pullback_wick_depth_is_unrestricted_but_the_close_is_not PASSED")


def test_pullback_close_boundary_at_the_level():
    """A pullback close exactly at the broken level still arms (both sides)."""
    ce_rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),      # CE breakout above 100
        (103.5, 104.0, 99.9, 100.0),     # close exactly at the level
        (100.0, 105.6, 99.8, 105.5),     # trigger above the pullback high
    ]
    ce = n3.simulate_patterns(make_candles(ce_rows), base_config(), track_states=True)
    assert [state.ce_event["kind"] for state in ce.states[1:]] == [
        "breakout", "armed", "trigger",
    ]
    assert [(signal.side, signal.signal_idx) for signal in ce.signals] == [(n3.CE, 3)]

    pe_rows = [
        (101.0, 102.0, 100.0, 100.5),
        (100.5, 101.0, 96.0, 96.5),      # PE breakdown below 100
        (96.5, 100.1, 96.2, 100.0),      # close exactly at the level
        (100.0, 100.2, 94.6, 94.8),      # trigger below the pullback low
    ]
    pe = n3.simulate_patterns(make_candles(pe_rows), base_config(), track_states=True)
    assert [state.pe_event["kind"] for state in pe.states[1:]] == [
        "breakout", "armed", "trigger",
    ]
    assert [(signal.side, signal.signal_idx) for signal in pe.signals] == [(n3.PE, 3)]
    print("✅ test_pullback_close_boundary_at_the_level PASSED")


def test_armed_setup_invalidates_on_any_close_through_the_level():
    """Cases 5/9: a later close cannot revive the old five-point allowance."""
    for side in (n3.CE, n3.PE):
        for breach in (0.01, 1.0, 5.0):
            for buffer in (5.0, 50.0):
                if side == n3.CE:
                    close = 100.0 - breach
                    rows = [
                        (99.0, 100.0, 98.0, 99.5),
                        (99.5, 104.0, 99.0, 103.5),
                        (103.5, 104.0, 40.0, 101.5),
                        (101.5, 103.0, 40.0, close),
                        (close, 105.6, 40.0, 105.5),
                    ]
                else:
                    close = 100.0 + breach
                    rows = [
                        (101.0, 102.0, 100.0, 100.5),
                        (100.5, 101.0, 96.0, 96.5),
                        (96.5, 160.0, 96.2, 98.5),
                        (98.5, 160.0, 97.0, close),
                        (close, 160.0, 94.6, 94.8),
                    ]
                pattern = n3.simulate_patterns(
                    make_candles(rows), base_config(inval_buf=buffer), track_states=True
                )
                prefix = side.lower()
                events = [getattr(state, f"{prefix}_event") for state in pattern.states[1:]]
                assert [event["kind"] if event else None for event in events] == [
                    "breakout", "armed", "invalidated", "breakout",
                ], (side, breach, buffer)
                assert getattr(pattern.states[3], f"{prefix}_state") == 0
                assert "level 100.00" in events[2]["reason"]
                assert pattern.signals == [], "the later cross must not trigger the invalid setup"


def test_armed_pullback_keeps_equality_and_unrestricted_wicks():
    """Cases 5/9: re-arming still permits deep wicks and a close on the level."""
    for close in (100.0, 101.0):
        rows = [
            (99.0, 100.0, 98.0, 99.5),
            (99.5, 104.0, 99.0, 103.5),
            (103.5, 104.0, 90.0, 101.5),
            (101.5, 104.0, 1.0, close),
            (close, 105.6, 1.0, 105.5),
        ]
        ce = n3.simulate_patterns(make_candles(rows), base_config(), track_states=True)
        assert [state.ce_event["kind"] for state in ce.states[1:]] == [
            "breakout", "armed", "armed", "trigger",
        ]
        assert [(signal.side, signal.signal_idx, signal.entry) for signal in ce.signals] == [
            (n3.CE, 4, 104.0),
        ]

    for close in (100.0, 99.0):
        rows = [
            (101.0, 102.0, 100.0, 100.5),
            (100.5, 101.0, 96.0, 96.5),
            (96.5, 110.0, 96.2, 98.5),
            (98.5, 1000.0, 96.2, close),
            (close, 1000.0, 94.6, 94.8),
        ]
        pe = n3.simulate_patterns(make_candles(rows), base_config(), track_states=True)
        assert [state.pe_event["kind"] for state in pe.states[1:]] == [
            "breakout", "armed", "armed", "trigger",
        ]
        assert [(signal.side, signal.signal_idx, signal.entry) for signal in pe.signals] == [
            (n3.PE, 4, 96.2),
        ]


def test_ce_expiry_review_case_expires_after_the_pullback_wait():
    """Lab case #8 (ce_expiry): accepted expiry after the configured wait.

    The reviewer accepted the current rule: a breakout that does not get a
    qualifying pullback within max_wait_pb bars expires, and no call is made.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),    # 09:20 CE breakout above 100
        (103.5, 105.0, 103.0, 104.0),  # 09:25 green candle, not a pullback
        (104.0, 106.0, 103.5, 105.0),  # 09:30 still no pullback -> expired
    ]
    df = make_candles(rows)
    config = base_config(max_wait_pb=1)

    pattern = n3.simulate_patterns(df, config, track_states=True)
    assert [state.ce_event["kind"] if state.ce_event else None for state in pattern.states[1:]] == [
        "breakout", None, "expired",
    ]
    assert pattern.states[1].ce_state == 1
    assert pattern.states[2].ce_state == 1        # max_wait_pb=1 still allows the next bar
    assert pattern.states[3].ce_state == 0
    assert pattern.states[3].ce_level is None
    assert "1 bar" in pattern.states[3].ce_event["reason"]
    assert n3.run_nifty_three_phase(df, config).signals == []

    # With the wider default wait the same fixture is still waiting at 09:30.
    waiting = n3.simulate_patterns(df, base_config(), track_states=True)
    assert [state.ce_event["kind"] if state.ce_event else None for state in waiting.states[1:]] == [
        "breakout", None, None,
    ]
    assert waiting.states[3].ce_state == 1
    assert n3.run_nifty_three_phase(df, base_config()).signals == []
    print("✅ test_ce_expiry_review_case_expires_after_the_pullback_wait PASSED")


def test_ce_invalidated_review_case_invalidates_on_a_close_through_the_level():
    """Lab case #9 (ce_invalidated): a close through 100 invalidates at 09:25.

    Case #9 was re-reviewed on 2026-12-11 and accepted this close rule: a close
    50 points below the level invalidates, and so does a close 0.01 below it.
    A wick-only pierce with the close back at the level does not invalidate.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),    # 09:20 CE breakout above 100
        (103.5, 104.0, 49.0, 50.0),    # 09:25 close 50 below the level
    ]
    df = make_candles(rows)
    config = base_config()

    pattern = n3.simulate_patterns(df, config, track_states=True)
    assert [state.ce_event["kind"] if state.ce_event else None for state in pattern.states[1:]] == [
        "breakout", "invalidated",
    ]
    assert pattern.states[2].ce_state == 0
    assert pattern.states[2].ce_level is None
    assert "close 50.00 below level 100.00" in pattern.states[2].ce_event["reason"]
    assert n3.run_nifty_three_phase(df, config).signals == []

    # A close just 0.01 below the level also invalidates.
    shallow = make_candles(rows[:2] + [(103.5, 104.0, 99.99, 99.99)])
    shallow_pattern = n3.simulate_patterns(shallow, config, track_states=True)
    assert shallow_pattern.states[2].ce_event["kind"] == "invalidated"

    # A wick-only pierce with the close at the level arms CE instead.
    wick = make_candles(rows[:2] + [(103.5, 104.0, 49.0, 100.0)])
    wick_pattern = n3.simulate_patterns(wick, config, track_states=True)
    assert wick_pattern.states[2].ce_event["kind"] == "armed"
    assert wick_pattern.states[2].ce_state == 2

    # The retired buffer no longer changes the outcome, whatever its value.
    for buffer in (5.0, 50.0, 500.0):
        old = n3.simulate_patterns(
            df, base_config(pre_arm_inval_buf=buffer), track_states=True
        )
        assert old.states[2].ce_event["kind"] == "invalidated"

    # PE mirror: a close above the level invalidates, a wick-only pierce arms.
    pe_rows = [
        (101.0, 102.0, 100.0, 100.5),
        (100.5, 101.0, 96.0, 96.5),      # PE breakout below 100
        (96.5, 151.0, 96.0, 150.0),      # close 50 above the level
    ]
    pe = n3.simulate_patterns(make_candles(pe_rows), config, track_states=True)
    assert pe.states[2].pe_event["kind"] == "invalidated"
    assert pe.states[2].pe_state == 0
    assert "close 150.00 above level 100.00" in pe.states[2].pe_event["reason"]

    pe_wick = make_candles(pe_rows[:2] + [(96.5, 151.0, 96.0, 100.0)])
    pe_wick_pattern = n3.simulate_patterns(pe_wick, config, track_states=True)
    assert pe_wick_pattern.states[2].pe_event["kind"] == "armed"
    assert pe_wick_pattern.states[2].pe_state == 2
    print("✅ test_ce_invalidated_review_case_invalidates_on_a_close_through_the_level PASSED")


def test_ce_exact_buffer_review_case_triggers_above_the_pullback_high():
    """Lab case #10 (ce_exact_buffer): no +1 trigger buffer on the pullback high.

    The reviewer asked for the CE call to be valid as soon as price breaks above
    the pullback candle's high, without the old +1 trigger buffer.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),    # 09:20 CE breakout above 100
        (103.5, 104.0, 101.0, 101.5),  # 09:25 red pullback, high 104.0
        (101.5, 105.0, 101.2, 105.0),  # 09:30 trades above 104.0
    ]
    df = make_candles(rows)
    pattern = n3.simulate_patterns(df, base_config(), track_states=True)
    assert [state.ce_event["kind"] if state.ce_event else None for state in pattern.states[1:]] == [
        "breakout", "armed", "trigger",
    ]
    assert pattern.states[3].ce_signal is True

    result = n3.run_nifty_three_phase(df, base_config())
    assert [(signal.side, signal.signal_idx) for signal in result.signals] == [(n3.CE, 3)]
    assert math.isclose(result.signals[0].entry, 104.0)   # trigger line is the pullback high
    assert math.isclose(result.signals[0].stop, 74.0)
    assert math.isclose(result.signals[0].target, 149.0)

    # No +1 buffer: a 0.01 break above the pullback high fires ...
    small_break = make_candles(rows[:3] + [(101.5, 104.01, 101.2, 104.0)])
    assert [(signal.side, signal.signal_idx) for signal in n3.run_nifty_three_phase(small_break, base_config()).signals] == [(n3.CE, 3)]

    # ... while a wick that only touches 104.00 exactly does not (strict break).
    touch = make_candles(rows[:3] + [(101.5, 104.0, 101.2, 104.0)])
    assert n3.run_nifty_three_phase(touch, base_config()).signals == []
    print("✅ test_ce_exact_buffer_review_case_triggers_above_the_pullback_high PASSED")


def test_breakout_invalidation():
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),
        (103.5, 104.0, 44.0, 45.0),  # close through the level: pre-arm invalidation
        (50.0, 52.0, 49.5, 51.0),
        (51.0, 55.0, 50.0, 54.0),
    ]
    pattern = n3.simulate_patterns(make_candles(rows), base_config(), track_states=True)
    assert pattern.states[2].ce_event["kind"] == "invalidated"
    result = n3.run_nifty_three_phase(make_candles(rows), base_config())
    assert result.signals == [], result.signals
    print("✅ test_breakout_invalidation PASSED")


def test_ce_outside_session_review_case_triggers_inside_the_extended_window():
    """Lab case #11 (ce_outside_session): the session now runs 09:20–15:15 IST.

    The reviewer asked for the active session to be extended to 15:15 so a
    15:05 trigger still produces the CE call.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),     # 14:55 CE breakout above 100
        (103.5, 104.0, 101.0, 101.5),   # 15:00 red pullback arms
        (101.5, 105.6, 101.2, 105.5),   # 15:05 wick trigger inside the window
    ]
    assert n3.Nifty3PConfig().trade_session == "0920-1515"
    df = make_candles(rows, start="2026-11-16 14:50:00")

    pattern = n3.simulate_patterns(df, base_config(), track_states=True)
    assert [state.ce_event["kind"] if state.ce_event else None for state in pattern.states[1:]] == [
        "breakout", "armed", "trigger",
    ]
    result = n3.run_nifty_three_phase(df, base_config())
    assert [(signal.side, signal.signal_idx) for signal in result.signals] == [(n3.CE, 3)]
    assert math.isclose(result.signals[0].entry, 104.0)
    assert math.isclose(result.signals[0].stop, 74.0)
    assert math.isclose(result.signals[0].target, 149.0)

    # A trigger at 15:10 is still inside the window ...
    inside = make_candles(rows, start="2026-11-16 14:55:00")
    assert [(signal.side, signal.signal_idx) for signal in n3.run_nifty_three_phase(inside, base_config()).signals] == [(n3.CE, 3)]
    # ... while 15:15 exactly is outside it (start <= t < end).
    boundary = make_candles(rows, start="2026-11-16 15:00:00")
    assert n3.run_nifty_three_phase(boundary, base_config()).signals == []
    # The previous 15:00 cutoff still suppresses the same fixture when configured.
    old = n3.run_nifty_three_phase(df, base_config(trade_session="0920-1500"))
    assert old.signals == []
    print("✅ test_ce_outside_session_review_case_triggers_inside_the_extended_window PASSED")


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
    """Lab case #14 (pe_other_level_cooldown): accepted per-level cooldown.

    Dec 3 repro: the 09:35 PE cools 25,776.55 only, and the reviewer confirmed
    that cooldown must not block a different level. The 25,646 breakdown at
    09:50 still arms, pulls back at 09:55 and triggers at 10:00.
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
        (25627.15, 25661.30, 25622.20, 25640.00),  # 09:55 pullback closes below 25,646
        (25654.75, 25654.75, 25606.85, 25611.20),  # 10:00 trigger
    ]
    day = date(2026, 12, 3)
    pattern = n3.simulate_patterns(
        make_candles(rows, start="2026-12-03 09:15:00"),
        base_config(cooldown_bars=5),
        track_states=True,
        ladder_overrides={day: make_ladder([25_646.0, 25_776.55])},
    )
    assert [state.pe_event["kind"] if state.pe_event else None for state in pattern.states[1:]] == [
        "breakout", "armed", None, "trigger", None, None, "breakout", "armed", "trigger",
    ]
    assert pattern.states[4].pe_signal is True
    assert pattern.states[9].pe_signal is True
    assert pattern.states[7].pe_event["kind"] == "breakout"
    assert math.isclose(pattern.states[7].pe_event["level"], 25_646.0)
    assert pattern.states[7].pe_state == 1, "the 09:50 breakdown must open the setup"

    pe = [signal for signal in pattern.signals if signal.side == n3.PE]
    assert [(signal.signal_time.strftime("%H:%M"), signal.level) for signal in pe] == [
        ("09:35", 25_776.55),
        ("10:00", 25_646.0),
    ]
    assert pe[1].breakout_idx == 7, "the 09:50 breakdown must open the setup"
    assert pe[1].pullback_idx == 8
    assert math.isclose(pe[0].entry, 25_726.50)
    assert math.isclose(pe[0].stop, 25_756.50)
    assert math.isclose(pe[0].target, 25_681.50)
    assert math.isclose(pe[1].entry, 25_622.20)
    assert math.isclose(pe[1].stop, 25_652.20)
    assert math.isclose(pe[1].target, 25_577.20)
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
        make_candles(ce_rows), base_config(cooldown_bars=5, brk_buf=3.0), track_states=True
    )
    ce = [signal for signal in ce_pattern.signals if signal.side == n3.CE]
    assert [signal.signal_idx for signal in ce] == [3, 11], ce
    assert ce_pattern.states[5].ce_event is None, "09:40 is still cooling"
    assert ce_pattern.states[7].ce_event is None, "09:50 is still cooling"

    pe_pattern = n3.simulate_patterns(
        make_candles(pe_rows), base_config(cooldown_bars=5, brk_buf=3.0), track_states=True
    )
    pe = [signal for signal in pe_pattern.signals if signal.side == n3.PE]
    assert [signal.signal_idx for signal in pe] == [3, 11], pe
    assert pe_pattern.states[5].pe_event is None, "09:40 is still cooling"
    assert pe_pattern.states[7].pe_event is None, "09:50 is still cooling"
    print("✅ test_same_level_cooldown_suppresses_then_releases PASSED")


def test_ce_cooldown_review_case_keeps_the_five_bar_level_cooldown():
    """Lab case #13 (ce_cooldown): accepted 5-bar per-level cooldown.

    The reviewer kept the current cooldown: after a confirmed CE call the level
    ignores a fresh breakout for ``cooldown_bars`` (5) bars, then scans again.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),      # 09:15
        (99.5, 104.0, 99.0, 103.5),     # 09:20 breakout
        (103.5, 104.0, 101.0, 101.5),   # 09:25 armed
        (101.5, 105.6, 101.2, 105.5),   # 09:30 trigger -> 5-bar cooldown on 100
        (105.5, 106.0, 98.0, 99.0),     # 09:35
        (99.0, 105.0, 99.0, 104.0),     # 09:40 would break out, but 100 is cooling
        (104.0, 104.5, 100.0, 101.0),   # 09:45
        (101.0, 102.0, 99.5, 99.9),     # 09:50 still cooling, closes below the level
        (101.5, 104.5, 101.0, 104.0),   # 09:55 cooldown over -> fresh breakout
    ]
    assert n3.Nifty3PConfig().cooldown_bars == 5
    pattern = n3.simulate_patterns(make_candles(rows), base_config(), track_states=True)
    assert [state.ce_event["kind"] if state.ce_event else None for state in pattern.states[1:]] == [
        "breakout", "armed", "trigger", None, None, None, None, "breakout",
    ]
    assert pattern.states[5].ce_event is None, "09:40 is still inside the cooldown"
    assert pattern.states[8].ce_event["kind"] == "breakout"
    assert pattern.states[8].ce_event["level"] == 100.0

    signals = pattern.signals
    assert [(signal.side, signal.signal_idx, signal.level) for signal in signals] == [(n3.CE, 3, 100.0)]
    assert math.isclose(signals[0].entry, 104.0)
    assert math.isclose(signals[0].stop, 74.0)
    assert math.isclose(signals[0].target, 149.0)
    print("✅ test_ce_cooldown_review_case_keeps_the_five_bar_level_cooldown PASSED")


def test_multi_level_candle_skips_the_cooling_extreme():
    """A candle crossing two levels arms the eligible one, not the cool one."""
    rows = [
        (106.00, 106.50, 105.50, 106.00),  # 09:15
        (106.00, 106.20, 95.50, 96.00),    # 09:20 breakdown of 100 only
        (96.00, 99.50, 95.80, 98.50),      # 09:25 pullback
        (98.50, 98.80, 94.20, 94.50),      # 09:30 trigger on 100 -> cooling
        (94.50, 112.00, 94.40, 111.50),    # 09:35 rally above both levels
        (111.50, 111.80, 96.00, 96.20),    # 09:40 breaks 110 *and* 100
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


def test_ce_two_levels_review_case_selects_the_highest_level():
    """Lab case #12 (ce_two_levels): accepted behavior — the highest level wins.

    The reviewer confirmed the current rule: when one candle closes beyond
    several eligible levels, the latest (highest) level owns the CE setup.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 110.0, 99.0, 109.0),    # 09:20 closes beyond both 100 and 105
        (109.0, 109.5, 104.0, 105.0),  # 09:25 red pullback on the 105 setup
        (105.0, 111.6, 104.5, 111.5),  # 09:30 trigger through the pullback high
    ]
    pattern = n3.simulate_patterns(
        make_candles(rows),
        base_config(),
        track_states=True,
        ladder_overrides={date(2026, 11, 16): make_ladder([100.0, 105.0], close=99.5)},
    )
    assert pattern.states[1].ce_event["kind"] == "breakout"
    assert pattern.states[1].ce_level == 105.0   # highest crossed eligible level
    assert [event["kind"] for event in pattern.states[2].ce_events] == ["armed"]
    assert math.isclose(pattern.states[2].ce_pb_high, 109.5)
    assert pattern.states[3].ce_signal is True

    signals = pattern.signals
    assert [(signal.side, signal.signal_idx, signal.level) for signal in signals] == [(n3.CE, 3, 105.0)]
    assert math.isclose(signals[0].entry, 109.5)
    assert math.isclose(signals[0].stop, 79.5)
    assert math.isclose(signals[0].target, 154.5)
    print("✅ test_ce_two_levels_review_case_selects_the_highest_level PASSED")


# ─────────────────────────────────────────────────────────────────────────────
# #ManualReview 2026-12-13 · 75% gap-progress rule + design-A re-anchor
# ─────────────────────────────────────────────────────────────────────────────


def test_gap_progress_rule_refuses_a_late_ce_entry():
    """#ManualReview 2026-12-13 · CE refused at >= 75% of the level gap.

    Requested rule: a fresh setup must not start once the trigger entry has
    covered 75% of the distance from the broken Phase-1 level to the next one
    in the trade direction. Entry 129 against 100 -> 130 is 96.7% -> refused;
    the trigger bar closes 128.50, so it never breaks 130 and no re-anchor
    level exists. The same setup is accepted with a wider next level (100 ->
    200 = 29% used) and when the rule is switched off for legacy replays.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),     # 09:15 base
        (99.5, 130.0, 99.0, 129.0),    # 09:20 breakout above 100
        (128.0, 129.0, 121.0, 122.0),  # 09:25 red pullback, high 129 = entry
        (122.0, 130.0, 121.5, 128.5),  # 09:30 trigger entry 129 (closes below 130)
    ]
    day = date(2026, 11, 16)
    refused = n3.simulate_patterns(
        make_candles(rows),
        base_config(),
        track_states=True,
        ladder_overrides={day: make_ladder([100.0, 130.0])},
    )
    assert refused.signals == [], refused.signals
    event = refused.states[3].ce_event
    assert event is not None and event["kind"] == "blocked", event
    assert "96.7%" in event["reason"], event["reason"]
    assert ">= 75%" in event["reason"], event["reason"]
    assert refused.states[3].ce_state == 0

    # 100 -> 200 gap = 29% used: accepted.
    allowed = n3.simulate_patterns(
        make_candles(rows),
        base_config(),
        track_states=True,
        ladder_overrides={day: make_ladder([100.0, 200.0])},
    )
    assert len(allowed.signals) == 1, allowed.signals
    assert math.isclose(allowed.signals[0].entry, 129.0)

    # Legacy replay switch keeps the pre-review behaviour.
    legacy = n3.simulate_patterns(
        make_candles(rows),
        base_config(gap_progress_rule=False),
        track_states=True,
        ladder_overrides={day: make_ladder([100.0, 130.0])},
    )
    assert len(legacy.signals) == 1, legacy.signals
    print("✅ test_gap_progress_rule_refuses_a_late_ce_entry PASSED")


def test_gap_progress_refusal_reanchors_the_ce_setup_to_the_next_level():
    """#ManualReview 2026-12-13 · design-A re-anchor (CE).

    The refused 09:30 entry is 125 against 100 -> 120 = 125% of the gap, but the
    same bar closes 126 beyond 120, so 120 becomes the new broken level: 09:35
    arms at 126.50 and 09:40 triggers the replacement setup at 126.50.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),     # 09:15 base
        (99.5, 110.0, 99.0, 109.0),    # 09:20 breakout above 100 only
        (124.0, 125.0, 108.0, 119.0),  # 09:25 red pullback, high 125 = refused entry
        (119.0, 127.0, 118.0, 126.0),  # 09:30 refusal; close 126 breaks 120 -> re-anchor
        (126.0, 126.5, 120.5, 121.0),  # 09:35 red pullback on 120 -> arm at 126.50
        (121.0, 128.0, 120.8, 127.5),  # 09:40 trigger the 120 setup at 126.50
    ]
    day = date(2026, 11, 16)
    pattern = n3.simulate_patterns(
        make_candles(rows),
        base_config(),
        track_states=True,
        ladder_overrides={day: make_ladder([100.0, 120.0])},
    )
    refusal = pattern.states[3].ce_event
    assert refusal is not None and refusal["kind"] == "breakout", refusal
    assert math.isclose(refusal["level"], 120.0)
    assert "re-anchored" in refusal["reason"], refusal["reason"]
    assert pattern.states[3].ce_state == 1
    assert pattern.states[3].ce_level == 120.0
    assert pattern.states[4].ce_state == 2
    assert math.isclose(pattern.states[4].ce_pb_high, 126.5)

    signals = pattern.signals
    assert [(signal.side, signal.signal_idx, signal.level) for signal in signals] == [
        (n3.CE, 5, 120.0)
    ], signals
    assert signals[0].breakout_idx == 3, "the re-anchored level's breakout is the refused bar"
    assert math.isclose(signals[0].entry, 126.5)
    assert math.isclose(signals[0].stop, 96.5)
    print("✅ test_gap_progress_refusal_reanchors_the_ce_setup_to_the_next_level PASSED")


def test_gap_progress_refusal_reanchors_the_pe_setup_to_the_next_level():
    """#ManualReview 2026-12-13 · 75% rule + design-A re-anchor (PE mirror)."""
    rows = [
        (101.0, 102.0, 100.0, 100.5),  # 09:15 base
        (100.5, 101.0, 90.0, 91.0),    # 09:20 breakdown below 100 only
        (78.0, 81.0, 75.0, 80.5),      # 09:25 green pullback, low 75 = refused entry
        (80.5, 80.8, 73.0, 74.0),      # 09:30 refusal; close 74 breaks 80 -> re-anchor
        (74.0, 76.0, 73.5, 75.5),      # 09:35 green pullback on 80 -> arm at 73.50
        (75.5, 76.0, 72.5, 73.0),      # 09:40 trigger the 80 setup at 73.50
    ]
    day = date(2026, 11, 16)
    pattern = n3.simulate_patterns(
        make_candles(rows),
        base_config(),
        track_states=True,
        ladder_overrides={day: make_ladder([80.0, 100.0])},
    )
    refusal = pattern.states[3].pe_event
    assert refusal is not None and refusal["kind"] == "breakout", refusal
    assert math.isclose(refusal["level"], 80.0)
    assert "re-anchored" in refusal["reason"], refusal["reason"]
    assert pattern.states[3].pe_state == 1
    assert math.isclose(pattern.states[4].pe_pb_low, 73.5)

    signals = [signal for signal in pattern.signals if signal.side == n3.PE]
    assert [(signal.signal_idx, signal.level) for signal in signals] == [(5, 80.0)], signals
    assert math.isclose(signals[0].entry, 73.5)
    assert math.isclose(signals[0].stop, 103.5)
    print("✅ test_gap_progress_refusal_reanchors_the_pe_setup_to_the_next_level PASSED")


def test_ce_breakout_edge_case_requires_a_close_beyond_the_level():
    """Lab case #17 (`7d45d13a8b0d`): a wick touch is not a CE breakout.

    The reviewer kept the strict-close rule: with ``brk_buf = 0`` a candle whose
    high only touches 100.00 (close 99.80) must not start a breakout; a close at
    the level is also excluded, while a close strictly above it breaks out.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 100.0, 99.4, 99.8),   # high touches 100.00, close 99.80
    ]
    config = base_config(brk_buf=0.0)
    assert n3._find_break_up(99.5, 99.8, 99.5, [100.0], config) is None
    snapshot = n3.simulate_patterns(make_candles(rows), config, track_states=True)
    assert [state.ce_event["kind"] if state.ce_event else None for state in snapshot.states] == [None, None]
    assert n3.run_nifty_three_phase(make_candles(rows), config).signals == []

    # A close exactly at the level is still not a breakout (strict greater-than).
    at_level = rows[:1] + [(99.5, 100.2, 99.4, 100.0)]
    assert n3.run_nifty_three_phase(make_candles(at_level), config).signals == []

    # A close strictly above the level starts the breakout.
    beyond = rows[:1] + [(99.5, 100.2, 99.4, 100.01)]
    pattern = n3.simulate_patterns(make_candles(beyond), config, track_states=True)
    assert pattern.states[1].ce_event["kind"] == "breakout"
    assert pattern.states[1].ce_level == 100.0
    print("✅ test_ce_breakout_edge_case_requires_a_close_beyond_the_level PASSED")


def test_ce_breakout_edge_case_wick_cross_with_close_below_does_not_break_out():
    """Lab case #18 (`e15e4f2c695a`): a wick crossing the level is not enough.

    With ``brk_buf = 0`` a candle whose high reaches 101.00 but closes at 99.80
    must not start a CE breakout; the same wick with a close above the level is
    a breakout.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 101.0, 99.4, 99.8),   # high crosses 100.00, close stays below
    ]
    config = base_config(brk_buf=0.0)
    assert n3._find_break_up(99.5, 99.8, 99.5, [100.0], config) is None
    snapshot = n3.simulate_patterns(make_candles(rows), config, track_states=True)
    assert [state.ce_event["kind"] if state.ce_event else None for state in snapshot.states] == [None, None]
    assert n3.run_nifty_three_phase(make_candles(rows), config).signals == []

    # The same wick with a close strictly above the level does break out.
    crossed = rows[:1] + [(99.5, 101.0, 99.4, 100.1)]
    pattern = n3.simulate_patterns(make_candles(crossed), config, track_states=True)
    assert pattern.states[1].ce_event["kind"] == "breakout"
    assert pattern.states[1].ce_level == 100.0
    print("✅ test_ce_breakout_edge_case_wick_cross_with_close_below_does_not_break_out PASSED")


def test_ce_breakout_edge_case_default_buffer_is_zero():
    """Lab case #19 (`1d72a4d759a6`): no 3-point default breakout buffer.

    The reviewer wants a clear close above the level: with the new default
    ``brk_buf = 0`` a 103.00 close over level 100.00 is a breakout, while a
    close exactly at the level is not (the cross stays strict).
    """
    assert n3.Nifty3PConfig().brk_buf == 0.0
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 103.0, 99.4, 103.0),   # closes 3 points above the level
    ]
    pattern = n3.simulate_patterns(make_candles(rows), base_config(), track_states=True)
    assert pattern.states[1].ce_event["kind"] == "breakout"
    assert pattern.states[1].ce_level == 100.0
    assert n3.run_nifty_three_phase(make_candles(rows), base_config()).signals == []

    # Equality at the level is still not a breakout.
    equality = rows[:1] + [(99.5, 100.2, 99.4, 100.0)]
    equality_pattern = n3.simulate_patterns(make_candles(equality), base_config(), track_states=True)
    assert equality_pattern.states[1].ce_event is None
    print("✅ test_ce_breakout_edge_case_default_buffer_is_zero PASSED")


def test_pe_breakout_edge_case_requires_a_close_below_the_level():
    """Lab case #20 (`b6990bcbb2c0`): a wick touch is not a PE breakout.

    The reviewer kept the strict-close rule: with ``brk_buf = 0`` a candle whose
    low only touches 100.00 (close 100.20) must not start a breakdown; a close at
    the level is also excluded, while a close strictly below it breaks out.
    """
    rows = [
        (101.0, 102.0, 100.0, 100.5),
        (100.5, 100.6, 100.0, 100.2),   # low touches 100.00, close 100.20
    ]
    config = base_config(brk_buf=0.0)
    assert n3._find_break_down(100.5, 100.2, 100.5, [100.0], config) is None
    snapshot = n3.simulate_patterns(make_candles(rows), config, track_states=True)
    assert [state.pe_event["kind"] if state.pe_event else None for state in snapshot.states] == [None, None]
    assert n3.run_nifty_three_phase(make_candles(rows), config).signals == []

    # A close exactly at the level is still not a breakout (strict less-than).
    equality = rows[:1] + [(100.5, 100.6, 99.8, 100.0)]
    assert n3.run_nifty_three_phase(make_candles(equality), config).signals == []

    # A close strictly below the level starts the breakdown.
    beyond = rows[:1] + [(100.5, 100.6, 99.8, 99.99)]
    pattern = n3.simulate_patterns(make_candles(beyond), config, track_states=True)
    assert pattern.states[1].pe_event["kind"] == "breakout"
    assert pattern.states[1].pe_level == 100.0
    print("✅ test_pe_breakout_edge_case_requires_a_close_below_the_level PASSED")


def test_pe_breakout_edge_case_wick_cross_with_close_above_does_not_break_out():
    """Lab case #21 (`213d1743acb5`): a wick crossing the level is not enough.

    With ``brk_buf = 0`` a candle whose low reaches 99.00 but closes at 100.20
    must not start a PE breakdown; the same wick with a close below the level is
    a breakdown.
    """
    rows = [
        (101.0, 102.0, 100.0, 100.5),
        (100.5, 100.6, 99.0, 100.2),   # low crosses 100.00, close stays above
    ]
    config = base_config(brk_buf=0.0)
    assert n3._find_break_down(100.5, 100.2, 100.5, [100.0], config) is None
    snapshot = n3.simulate_patterns(make_candles(rows), config, track_states=True)
    assert [state.pe_event["kind"] if state.pe_event else None for state in snapshot.states] == [None, None]
    assert n3.run_nifty_three_phase(make_candles(rows), config).signals == []

    # The same wick with a close strictly below the level does break out.
    crossed = rows[:1] + [(100.5, 100.6, 99.0, 99.9)]
    pattern = n3.simulate_patterns(make_candles(crossed), config, track_states=True)
    assert pattern.states[1].pe_event["kind"] == "breakout"
    assert pattern.states[1].pe_level == 100.0
    print("✅ test_pe_breakout_edge_case_wick_cross_with_close_above_does_not_break_out PASSED")


def test_pe_breakout_edge_case_default_buffer_is_zero():
    """Lab case #22 (`eb2276445ab2`): no 3-point default breakout buffer (PE).

    The reviewer wants a clear close below the level: with the new default
    ``brk_buf = 0`` a 97.00 close under level 100.00 is a breakdown, while a
    close exactly at the level is not (the cross stays strict).
    """
    assert n3.Nifty3PConfig().brk_buf == 0.0
    rows = [
        (101.0, 102.0, 100.0, 100.5),
        (100.5, 100.6, 97.0, 97.0),   # closes 3 points below the level
    ]
    pattern = n3.simulate_patterns(make_candles(rows), base_config(), track_states=True)
    assert pattern.states[1].pe_event["kind"] == "breakout"
    assert pattern.states[1].pe_level == 100.0
    assert n3.run_nifty_three_phase(make_candles(rows), base_config()).signals == []

    # Equality at the level is still not a breakout.
    equality = rows[:1] + [(100.5, 100.6, 99.8, 100.0)]
    equality_pattern = n3.simulate_patterns(make_candles(equality), base_config(), track_states=True)
    assert equality_pattern.states[1].pe_event is None
    print("✅ test_pe_breakout_edge_case_default_buffer_is_zero PASSED")


def test_ce_pullback_retest_edge_case_arms_on_an_exact_level_touch():
    """Lab case #23 (`0a25640921e6`): legacy retest settings no longer gate arming.

    With ``require_retest=True`` and ``retest_dist=0`` the shallow red pullback
    whose low touches 100.00 still arms CE (case 6 removed the gate). The fixture
    has no trigger candle, so the outcome is still No call.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),    # 09:20 breakout
        (103.5, 104.0, 100.0, 102.0),  # 09:25 red pullback; low touches the level
    ]
    legacy = base_config(require_retest=True, retest_dist=0.0)
    pattern = n3.simulate_patterns(make_candles(rows), legacy, track_states=True)
    assert [state.ce_event["kind"] if state.ce_event else None for state in pattern.states[1:]] == [
        "breakout", "armed",
    ]
    assert n3.run_nifty_three_phase(make_candles(rows), legacy).signals == []

    # The legacy retest settings are inert: the same fixture arms without them.
    reference = n3.simulate_patterns(make_candles(rows), base_config(), track_states=True)
    assert [state.ce_event["kind"] if state.ce_event else None for state in reference.states[1:]] == [
        "breakout", "armed",
    ]
    print("✅ test_ce_pullback_retest_edge_case_arms_on_an_exact_level_touch PASSED")


def test_ce_trigger_edge_case_late_cross_triggers_with_unlimited_wait():
    """Lab case #24 (`3060d781efb1`): a later cross still triggers.

    The reviewer accepted the delayed CE trigger: the first post-pullback candle
    stays inside the 104.00 pullback high, and the next candle's wick through it
    triggers when ``max_wait_trig = 0``.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),    # 09:20 breakout
        (103.5, 104.0, 101.0, 101.5),  # 09:25 armed (pullback high 104.00)
        (101.5, 103.9, 101.0, 102.5),  # 09:30 first post-pullback candle stays inside
        (102.5, 104.5, 102.0, 104.2),  # 09:35 later cross -> trigger
    ]
    pattern = n3.simulate_patterns(make_candles(rows), base_config(max_wait_trig=0), track_states=True)
    assert [state.ce_event["kind"] if state.ce_event else None for state in pattern.states[1:]] == [
        "breakout", "armed", None, "trigger",
    ]
    signals = [signal for signal in pattern.signals if signal.side == n3.CE]
    assert [(signal.signal_idx, signal.level) for signal in signals] == [(4, 100.0)]
    assert math.isclose(signals[0].entry, 104.0)
    assert math.isclose(signals[0].stop, 74.0)
    assert math.isclose(signals[0].target, 149.0)

    # A finite wait still expires the setup before the late cross.
    limited = n3.simulate_patterns(make_candles(rows), base_config(max_wait_trig=1), track_states=True)
    assert [signal for signal in limited.signals if signal.side == n3.CE] == []
    print("✅ test_ce_trigger_edge_case_late_cross_triggers_with_unlimited_wait PASSED")


def test_pe_trigger_edge_case_late_cross_triggers_with_unlimited_wait():
    """Lab case #25 (`db5308a5423b`): a later cross still triggers (PE).

    The reviewer accepted the delayed PE trigger: the first post-pullback candle
    stays above the 96.20 pullback low, and the next candle's wick below it
    triggers when ``max_wait_trig = 0``.
    """
    rows = [
        (101.0, 102.0, 100.0, 100.5),
        (100.5, 101.0, 96.0, 96.5),    # 09:20 breakdown
        (96.5, 99.0, 96.2, 98.5),      # 09:25 armed (pullback low 96.20)
        (98.5, 99.0, 96.3, 97.5),      # 09:30 first post-pullback candle stays above
        (97.5, 98.0, 95.8, 96.0),      # 09:35 later cross -> trigger
    ]
    pattern = n3.simulate_patterns(make_candles(rows), base_config(max_wait_trig=0), track_states=True)
    assert [state.pe_event["kind"] if state.pe_event else None for state in pattern.states[1:]] == [
        "breakout", "armed", None, "trigger",
    ]
    signals = [signal for signal in pattern.signals if signal.side == n3.PE]
    assert [(signal.signal_idx, signal.level) for signal in signals] == [(4, 100.0)]
    assert math.isclose(signals[0].entry, 96.2)
    assert math.isclose(signals[0].stop, 126.2)
    assert math.isclose(signals[0].target, 51.2)

    # A finite wait still expires the setup before the late cross.
    limited = n3.simulate_patterns(make_candles(rows), base_config(max_wait_trig=1), track_states=True)
    assert [signal for signal in limited.signals if signal.side == n3.PE] == []
    print("✅ test_pe_trigger_edge_case_late_cross_triggers_with_unlimited_wait PASSED")


def test_pe_trigger_edge_case_exact_touch_does_not_trigger():
    """Lab case #26 (`0c4ed35e0d82`): an exact touch of the pullback low is not a trigger.

    The reviewer accepted the strict check: the candle after the PE pullback may
    wick exactly to 96.20, but only a wick strictly below it triggers.
    """
    rows = [
        (101.0, 102.0, 100.0, 100.5),
        (100.5, 101.0, 96.0, 96.5),    # 09:20 breakdown
        (96.5, 99.0, 96.2, 98.5),      # 09:25 armed (pullback low 96.20)
        (98.5, 98.8, 96.2, 96.3),      # 09:30 low equals the pullback low
    ]
    pattern = n3.simulate_patterns(make_candles(rows), base_config(), track_states=True)
    assert [state.pe_event["kind"] if state.pe_event else None for state in pattern.states[1:]] == [
        "breakout", "armed", None,
    ]
    assert pattern.states[3].pe_state == 2, "the exact touch leaves the setup armed"
    assert n3.run_nifty_three_phase(make_candles(rows), base_config()).signals == []

    # One tick below the pullback low triggers.
    crossed = rows[:3] + [(98.5, 98.8, 96.19, 96.3)]
    bus = n3.run_nifty_three_phase(make_candles(crossed), base_config())
    assert len(bus.signals) == 1, bus.signals
    signal = bus.signals[0]
    assert signal.side == n3.PE and signal.signal_idx == 3
    assert math.isclose(signal.entry, 96.2)
    assert math.isclose(signal.stop, 126.2)
    assert math.isclose(signal.target, 51.2)
    print("✅ test_pe_trigger_edge_case_exact_touch_does_not_trigger PASSED")


def test_oi_blocked_trigger_arms_no_cooldown():
    """A Phase-3 block is not a trade: it must not cool the level down."""
    rows = [
        (99.0, 100.0, 98.0, 99.5),      # 09:15
        (99.5, 104.0, 99.0, 103.5),     # 09:20 breakout
        (103.5, 104.0, 101.0, 101.5),   # 09:25 pullback
        (101.5, 105.6, 101.2, 105.5),   # 09:30 trigger -> OI BLOCK
        (105.5, 106.0, 100.0, 100.0),   # 09:35 back below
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
        (105.5, 106.0, 100.0, 100.0),   # 09:35 back below
        (100.2, 104.5, 100.0, 104.0),   # 09:40 fresh breakout must be seen
    ]
    pattern = n3.simulate_patterns(
        make_candles(rows),
        base_config(cooldown_bars=5, min_risk_pts=10.0, stop_pts=6.5),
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


def test_ce_retest_review_case_arms_without_a_tight_retest():
    """Lab case #6 (ce_retest): a shallow pullback above the level still arms.

    The reviewer confirmed the setup must arm even though the red pullback
    never retests the level within the configured 1-point retest distance.
    """
    rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),    # 09:20 CE breakout above 100
        (103.5, 105.0, 102.0, 102.5),  # 09:25 shallow red pullback, low 2 above level
    ]
    df = make_candles(rows)
    reviewed = base_config(require_retest=True, retest_dist=1.0)
    pattern = n3.simulate_patterns(df, reviewed, track_states=True)
    assert [state.ce_event["kind"] for state in pattern.states[1:]] == ["breakout", "armed"]
    assert pattern.states[2].ce_state == 2
    assert pattern.states[2].ce_pb_low == 102.0

    result = n3.run_nifty_three_phase(df, reviewed)
    assert result.signals == [], result.signals  # no later trigger candle in the fixture

    # The setting is a deprecated no-op: the same fixture behaves the same way
    # with the retest requirement switched off.
    plain = n3.run_nifty_three_phase(df, base_config(require_retest=False))
    assert plain.signals == [], plain.signals


def test_retest_setting_no_longer_gates_ce_or_pe_arming():
    """Case #6 boundary: a shallow wick that misses the level by 2 points arms.

    Before the review, ``require_retest=True`` with ``retest_dist=0.0``
    rejected both of these pullbacks; shape and close side now decide.
    """
    ce_rows = [
        (99.0, 100.0, 98.0, 99.5),
        (99.5, 104.0, 99.0, 103.5),    # CE breakout above 100
        (103.5, 104.0, 102.0, 102.5),  # red pullback low stays 2 points above level
        (102.5, 104.5, 102.0, 104.2),  # green trigger above the pullback high
    ]
    pe_rows = [
        (101.0, 102.0, 100.0, 100.5),
        (100.5, 101.0, 96.0, 96.5),    # PE breakout below 100
        (96.5, 98.0, 96.0, 97.5),      # green pullback high stays 2 points below level
        (97.5, 97.6, 95.0, 95.1),      # red trigger below the pullback low
    ]
    strict = dict(require_retest=True, retest_dist=0.0)
    ce = n3.run_nifty_three_phase(make_candles(ce_rows), base_config(**strict))
    assert [(signal.side, signal.signal_idx) for signal in ce.signals] == [(n3.CE, 3)]
    assert math.isclose(ce.signals[0].entry, 104.0)

    pe = n3.run_nifty_three_phase(make_candles(pe_rows), base_config(**strict))
    assert [(signal.side, signal.signal_idx) for signal in pe.signals] == [(n3.PE, 3)]
    assert math.isclose(pe.signals[0].entry, 96.0)

    assert n3.Nifty3PConfig().require_retest is False
    print("✅ test_retest_setting_no_longer_gates_ce_or_pe_arming PASSED")


# ─────────────────────────────────────────────────────────────────────────────
# Backtest exits
# ─────────────────────────────────────────────────────────────────────────────


def test_same_bar_stop_wins():
    rows = list(ce_setup()[["open", "high", "low", "close"]].itertuples(index=False, name=None))
    rows[4] = (105.5, 150.0, 70.0, 100.0)  # both stop 74 and target 149 touched
    result = n3.run_nifty_three_phase(make_candles(rows), base_config())
    trade = result.trades[0]
    assert trade.reason == "stop", trade
    assert math.isclose(trade.r_multiple, -1.0, rel_tol=1e-9), trade
    print("✅ test_same_bar_stop_wins PASSED")


def test_gap_through_stop_fills_at_open():
    rows = list(ce_setup()[["open", "high", "low", "close"]].itertuples(index=False, name=None))
    rows[4] = (70.0, 72.0, 68.0, 71.0)  # gaps below the 74 stop
    result = n3.run_nifty_three_phase(make_candles(rows), base_config())
    trade = result.trades[0]
    assert trade.reason == "stop", trade
    assert math.isclose(trade.exit, 70.0)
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


def test_entry_gate_uses_the_entry_nearest_strike():
    """real-2026-12-11-ce-25776 r1 (38dec2698f5045fa).

    The reviewed rule resolves the Phase-3 strike from the Phase-2 entry
    (25,864.55 -> 25,850) instead of the broken level (25,776.10 -> 25,800).
    The first ladder passes at 25,800 (+150L) and fails at 25,850 (-90L), so
    the old broken-level anchor would book a signal while the reviewed rule
    blocks; the inverse ladder proves the gate reads the 25,850 row.
    """
    rows = [
        (25720.0, 25740.0, 25700.0, 25730.0),   # 09:15 below the broken level
        (25730.0, 25800.0, 25725.0, 25790.0),   # 09:20 breakout above 25,776.10
        (25860.0, 25864.55, 25820.0, 25830.0),  # 09:25 red pullback, high = entry
        (25850.0, 25900.0, 25840.0, 25890.0),   # 09:30 trigger above 25,864.55
    ]
    day = date(2026, 11, 16)
    ladder = {day: make_ladder([25776.10], close=25730.0)}

    blocks = base_config(
        oi_mode=n3.OI_MODE_LADDER,
        oi_ladder="25800:200:50,25850:10:100",
        oi_threshold=12.0,
    )
    pattern = n3.simulate_patterns(
        make_candles(rows),
        blocks,
        track_states=True,
        ladder_overrides=ladder,
    )
    assert pattern.signals == [], pattern.signals
    blocked = pattern.states[3].ce_event
    assert blocked is not None and blocked["kind"] == "blocked", blocked
    assert "-90.00L" in blocked["reason"], blocked["reason"]
    assert math.isclose(blocked["price"], 25864.55)

    passes = base_config(
        oi_mode=n3.OI_MODE_LADDER,
        oi_ladder="25800:10:100,25850:200:50",
        oi_threshold=12.0,
    )
    pattern = n3.simulate_patterns(
        make_candles(rows),
        passes,
        track_states=True,
        ladder_overrides=ladder,
    )
    assert len(pattern.signals) == 1, pattern.signals
    signal = pattern.signals[0]
    assert signal.side == n3.CE
    assert math.isclose(signal.entry, 25864.55)
    assert signal.oi is not None
    assert signal.oi.ref_strike == 25850.0
    assert math.isclose(signal.oi.diff, 150.0)


def test_synthetic_25800_vs_25850_entry_strike_gate_arithmetic():
    """synthetic-ce-25800-vs-25850 r1 (6457e256f5174157).

    Same practice-ladder inputs as the Lab fixture. The captured broken-level
    anchor resolves 25,776.10 to 25,800 (+27L put - 16L call = +11L, below the
    12L threshold -> BLOCK); the reviewed current rule resolves the Phase-2
    entry 25,864.55 to 25,850 (+36L - 20L = +16L, at/above the threshold ->
    PASS) for the 13:00 IST decision.
    """
    rows = n3.ladder_from_pairs(
        [
            (25750.0, 24.0, 19.0),
            (25800.0, 27.0, 16.0),
            (25850.0, 36.0, 20.0),
            (25900.0, 30.0, 21.0),
            (25950.0, 22.0, 25.0),
        ]
    )
    cfg = _oi_cfg(oi_threshold=12.0, oi_strike_step=50, oi_strike_offset=0)

    assert n3._nearest_strike(25776.10, 50, 0) == 25800.0
    blocked = n3.evaluate_oi_gate(n3.CE, 25776.10, cfg, rows)
    assert blocked.near_ok is True
    assert blocked.ref_strike == 25800.0
    assert math.isclose(blocked.put_oi, 27.0) and math.isclose(blocked.call_oi, 16.0)
    assert math.isclose(blocked.diff, 11.0)
    assert blocked.threshold_ok is False
    assert blocked.passed is False
    assert blocked.reason == "CE OI diff 11.00L < threshold 12.00L"

    assert n3._nearest_strike(25864.55, 50, 0) == 25850.0
    passed = n3.evaluate_oi_gate(n3.CE, 25864.55, cfg, rows)
    assert passed.near_ok is True
    assert passed.ref_strike == 25850.0
    assert math.isclose(passed.put_oi, 36.0) and math.isclose(passed.call_oi, 20.0)
    assert math.isclose(passed.diff, 16.0)
    assert passed.threshold_ok is True
    assert passed.passed is True
    assert passed.reason == "passed"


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
        test_wick_break_triggers_at_crossing_price,
        test_ce_wick_review_case_triggers_at_crossing_price,
        test_pe_wick_review_case_triggers_at_crossing_price,
        test_wick_breach_logged_when_colour_filter_rejects,
        test_wick_breach_kept_when_same_bar_expires,
        test_pe_pullback_closing_above_the_level_invalidates,
        test_pe_reclaim_review_case_rejects_a_close_back_above_the_level,
        test_pullback_wick_depth_is_unrestricted_but_the_close_is_not,
        test_pullback_close_boundary_at_the_level,
        test_armed_setup_invalidates_on_any_close_through_the_level,
        test_armed_pullback_keeps_equality_and_unrestricted_wicks,
        test_ce_expiry_review_case_expires_after_the_pullback_wait,
        test_ce_invalidated_review_case_invalidates_on_a_close_through_the_level,
        test_ce_exact_buffer_review_case_triggers_above_the_pullback_high,
        test_breakout_invalidation,
        test_ce_outside_session_review_case_triggers_inside_the_extended_window,
        test_session_filter_blocks_entries,
        test_cooldown_blocks_back_to_back_signals,
        test_per_level_cooldown_keeps_a_second_level_alive,
        test_same_level_cooldown_suppresses_then_releases,
        test_ce_cooldown_review_case_keeps_the_five_bar_level_cooldown,
        test_multi_level_candle_skips_the_cooling_extreme,
        test_ce_two_levels_review_case_selects_the_highest_level,
        test_gap_progress_rule_refuses_a_late_ce_entry,
        test_gap_progress_refusal_reanchors_the_ce_setup_to_the_next_level,
        test_gap_progress_refusal_reanchors_the_pe_setup_to_the_next_level,
        test_ce_breakout_edge_case_requires_a_close_beyond_the_level,
        test_ce_breakout_edge_case_wick_cross_with_close_below_does_not_break_out,
        test_ce_breakout_edge_case_default_buffer_is_zero,
        test_pe_breakout_edge_case_requires_a_close_below_the_level,
        test_pe_breakout_edge_case_wick_cross_with_close_above_does_not_break_out,
        test_pe_breakout_edge_case_default_buffer_is_zero,
        test_ce_pullback_retest_edge_case_arms_on_an_exact_level_touch,
        test_ce_trigger_edge_case_late_cross_triggers_with_unlimited_wait,
        test_pe_trigger_edge_case_late_cross_triggers_with_unlimited_wait,
        test_pe_trigger_edge_case_exact_touch_does_not_trigger,
        test_oi_blocked_trigger_arms_no_cooldown,
        test_min_risk_rejection_arms_no_cooldown,
        test_cooldown_resets_on_a_new_session,
        test_ce_retest_review_case_arms_without_a_tight_retest,
        test_retest_setting_no_longer_gates_ce_or_pe_arming,
        test_ce_rearm_review_case_trails_trigger_to_the_lower_high,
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
