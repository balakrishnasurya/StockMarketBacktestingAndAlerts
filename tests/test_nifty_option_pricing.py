"""
Offline tests for NIFTY option contract selection and premium trade plans.

These cover the pure strategy helpers in ``nifty_three_phase``:

* the CE/PE ARMED projection fixtures from the option-strike plan,
* the fresh TRIGGER entry reference,
* threshold boundaries, malformed quotes and rejection accounting,
* tick rounding, level ordering and deterministic tie-breaks,
* gate eligibility (off / unknown / blocked / non-live) and snapshot hygiene.

No network, no Telegram, no persisted state: ``now`` is always explicit.
"""
from __future__ import annotations

import math
import sys
from datetime import datetime, timedelta
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # pragma: no cover - console only
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import IST  # noqa: E402
from nifty_three_phase import (  # noqa: E402
    CE,
    OI_MODE_LADDER,
    OI_MODE_OFF,
    PE,
    Nifty3PConfig,
    OIResult,
    OPTION_ENTRY_BASIS_OBSERVED,
    OPTION_ENTRY_BASIS_PROJECTED,
    OPTION_STATUS_NOT_APPLICABLE,
    OPTION_STATUS_SELECTED,
    OPTION_STATUS_UNAVAILABLE,
    OPTION_STAGE_ARMED,
    OPTION_STAGE_TRIGGER,
    OptionQuote,
    OptionSelectionConfig,
    OptionSetup,
    OptionSnapshot,
    build_option_trade_plan,
    option_snapshot_from_chain,
    round_to_tick,
    select_option_contract,
)

NOW = datetime(2026, 12, 12, 13, 30, tzinfo=IST)
EXPIRY = "2026-12-17"


def _gate(
    side: str = CE,
    *,
    passed: bool = True,
    available: bool = True,
    mode: str = OI_MODE_LADDER,
    ref_strike: float | None = 25600.0,
) -> OIResult:
    return OIResult(
        side=side,
        passed=passed,
        available=available,
        mode=mode,
        reason="passed" if passed else "blocked",
        ref_strike=ref_strike,
        diff=8.0 if passed else -2.0,
    )


def _quote(
    strike: float,
    option_type: str,
    *,
    ask: float,
    delta: float,
    bid: float | None = None,
    spot: float = 25675.0,
    bid_qty: float = 75.0,
    ask_qty: float = 75.0,
    tick: float | None = 0.05,
    expiry: str = EXPIRY,
    instrument_key: str | None = None,
) -> OptionQuote:
    return OptionQuote(
        instrument_key=instrument_key or f"NSE_FO|{int(strike)}{option_type}",
        expiry=expiry,
        option_type=option_type,
        strike=strike,
        spot=spot,
        spot_is_genuine=True,
        ltp=ask,
        bid=ask - 0.5 if bid is None else bid,
        ask=ask,
        bid_qty=bid_qty,
        ask_qty=ask_qty,
        delta_signed=delta,
        tick_size=tick,
        fetched_at=NOW - timedelta(seconds=1),
        source="upstox_option_chain",
    )


def _snapshot(
    quotes: list[OptionQuote],
    *,
    spot: float = 25675.0,
    expiry: str = EXPIRY,
    source: str = "upstox_option_chain",
    spot_is_genuine: bool = True,
    fetched_at: datetime | None = None,
    session_date=NOW.date(),
) -> OptionSnapshot:
    return OptionSnapshot(
        expiry=expiry,
        spot=spot,
        quotes=tuple(quotes),
        spot_is_genuine=spot_is_genuine,
        fetched_at=NOW - timedelta(seconds=1) if fetched_at is None else fetched_at,
        source=source,
        tick_size=0.05,
        session_date=session_date,
        snapshot_id="snap-1",
    )


def _setup(
    *,
    side: str = CE,
    stage: str = OPTION_STAGE_ARMED,
    trigger: float | None = 25685.0,
    active: bool = True,
    gate_source: str = "live",
    setup_id: str = "TEST-1",
    chart_stop: float | None = 25655.0,
    chart_target: float | None = 25730.0,
    oi_reference_strike: float | None = 25600.0,
) -> OptionSetup:
    return OptionSetup(
        setup_id=setup_id,
        side=side,
        stage=stage,
        trigger=trigger,
        session="2026-12-12",
        variant="auto",
        chart_stop=chart_stop,
        chart_target=chart_target,
        active=active,
        gate_source=gate_source,
        oi_reference_strike=oi_reference_strike,
    )


# ─────────────────────────────────────────────────────────────────────────────
# ARMED projection fixtures (plan section 6)
# ─────────────────────────────────────────────────────────────────────────────


def test_armed_ce_projection_matches_plan_fixture():
    snapshot = _snapshot([
        _quote(25600, CE, ask=100.0, delta=0.70),
        _quote(25550, CE, ask=160.0, delta=0.80),
    ])
    plan = build_option_trade_plan(
        _setup(side=CE, trigger=25685.0),
        _gate(CE),
        snapshot,
        Nifty3PConfig(stop_pts=30.0, rr_target=1.5),
        OptionSelectionConfig(),
        NOW,
    )
    assert plan.status == OPTION_STATUS_SELECTED, plan.reason
    assert plan.entry_basis == OPTION_ENTRY_BASIS_PROJECTED
    assert plan.estimated is True
    assert plan.entry == 107.00
    assert plan.sl == 86.00
    assert plan.tp == 138.50
    assert plan.entry_raw == 107.0
    assert plan.risk_points == 30.0
    assert plan.reward_points == 45.0
    assert plan.baseline_rr == 1.5
    assert plan.rounded_rr == 1.5
    assert plan.underlying_trigger == 25685.0
    assert plan.underlying_spot_at_quote == 25675.0
    assert plan.trigger_displacement == -10.0
    print("✅ test_armed_ce_projection_matches_plan_fixture PASSED")


def test_armed_pe_projection_mirrors_ce():
    snapshot = _snapshot(
        [_quote(25750, PE, ask=100.0, delta=-0.70)],
        spot=25675.0,
    )
    plan = build_option_trade_plan(
        _setup(side=PE, trigger=25665.0),
        _gate(PE),
        snapshot,
        Nifty3PConfig(),
        OptionSelectionConfig(),
        NOW,
    )
    assert plan.status == OPTION_STATUS_SELECTED, plan.reason
    assert plan.entry == 107.00
    assert plan.sl == 86.00
    assert plan.tp == 138.50
    assert plan.delta_signed == -0.70
    assert plan.delta_abs == 0.70
    print("✅ test_armed_pe_projection_mirrors_ce PASSED")


def test_trigger_uses_observed_ask_not_projection():
    snapshot = _snapshot([_quote(25550, CE, ask=140.0, delta=0.80)])
    plan = build_option_trade_plan(
        _setup(side=CE, stage=OPTION_STAGE_TRIGGER, trigger=25685.0),
        _gate(CE),
        snapshot,
        Nifty3PConfig(),
        OptionSelectionConfig(),
        NOW,
    )
    assert plan.status == OPTION_STATUS_SELECTED, plan.reason
    assert plan.entry_basis == OPTION_ENTRY_BASIS_OBSERVED
    assert plan.entry == 140.00
    assert plan.sl == 116.00
    assert plan.tp == 176.00
    assert plan.rounded_rr == 1.5
    print("✅ test_trigger_uses_observed_ask_not_projection PASSED")


def test_trigger_reselection_never_reuses_a_now_ineligible_contract():
    """A contract that passed at ARMED may fail the filters at TRIGGER.

    The plan's own illustrative ask of 108 on the 25600 CE pushes its extrinsic
    ratio to 0.304, past the 0.30 cap. Re-selection must move to an eligible
    contract (or report unavailable) instead of silently reusing the old one.
    """
    armed = build_option_trade_plan(
        _setup(stage=OPTION_STAGE_ARMED, trigger=25685.0),
        _gate(CE),
        _snapshot([_quote(25600, CE, ask=100.0, delta=0.70)]),
        Nifty3PConfig(),
        OptionSelectionConfig(),
        NOW,
    )
    assert armed.status == OPTION_STATUS_SELECTED, armed.reason
    assert armed.strike == 25600.0
    assert armed.entry == 107.00

    trigger_snapshot = _snapshot([
        _quote(25600, CE, ask=108.0, delta=0.70),
        _quote(25550, CE, ask=140.0, delta=0.80),
    ])
    trigger = build_option_trade_plan(
        _setup(stage=OPTION_STAGE_TRIGGER, trigger=25685.0),
        _gate(CE),
        trigger_snapshot,
        Nifty3PConfig(),
        OptionSelectionConfig(),
        NOW,
    )
    assert trigger.status == OPTION_STATUS_SELECTED, trigger.reason
    assert trigger.instrument_key != armed.instrument_key
    assert trigger.strike == 25550.0
    assert trigger.entry_basis == OPTION_ENTRY_BASIS_OBSERVED
    assert trigger.rejection_counts == {"extrinsic_too_high": 1}
    print("✅ test_trigger_reselection_never_reuses_a_now_ineligible_contract PASSED")


def test_reference_entry_rr_and_buffer_arithmetic():
    """1:1.5 holds at the reference entry, not across the +3 buffer range."""
    snapshot = _snapshot([_quote(25600, CE, ask=100.0, delta=0.70)])
    plan = build_option_trade_plan(
        _setup(stage=OPTION_STAGE_TRIGGER),
        _gate(CE),
        snapshot,
        Nifty3PConfig(),
        OptionSelectionConfig(),
        NOW,
    )
    assert (plan.entry, plan.sl, plan.tp) == (100.0, 79.0, 131.5)
    assert plan.rounded_rr == 1.5
    # The notifier buffers the entry by 3 points without moving SL/TP.
    buffered = plan.entry + 3.0
    assert buffered == 103.0
    assert math.isclose((plan.tp - buffered) / (buffered - plan.sl), 1.1875)
    print("✅ test_reference_entry_rr_and_buffer_arithmetic PASSED")


def test_oi_strike_and_traded_strike_are_independent():
    """A deeper ITM contract selection never moves the OI reference strike."""
    snapshot = _snapshot([
        _quote(25600, CE, ask=100.0, delta=0.70),
        _quote(25550, CE, ask=160.0, delta=0.80),
    ])
    plan = build_option_trade_plan(
        _setup(oi_reference_strike=25600.0),
        _gate(CE, ref_strike=25600.0),
        snapshot,
        Nifty3PConfig(),
        OptionSelectionConfig(min_delta=0.75),  # forces the 25550 contract
        NOW,
    )
    assert plan.status == OPTION_STATUS_SELECTED, plan.reason
    assert plan.strike == 25550.0
    assert plan.oi_reference_strike == 25600.0
    print("✅ test_oi_strike_and_traded_strike_are_independent PASSED")


# ─────────────────────────────────────────────────────────────────────────────
# Filters, boundaries and rejection accounting
# ─────────────────────────────────────────────────────────────────────────────


def test_delta_floor_boundary_is_inclusive():
    snapshot = _snapshot([_quote(25600, CE, ask=100.0, delta=0.65)])
    ok = select_option_contract(snapshot, CE, OptionSelectionConfig(), now=NOW)
    assert ok.status == OPTION_STATUS_SELECTED
    assert ok.selected.delta_abs == 0.65

    below = select_option_contract(
        _snapshot([_quote(25600, CE, ask=100.0, delta=0.6499)]),
        CE,
        OptionSelectionConfig(),
        now=NOW,
    )
    assert below.status == OPTION_STATUS_UNAVAILABLE
    assert below.reason_code == "no_eligible_contract"
    assert below.rejection_counts == {"delta_below_floor": 1}
    print("✅ test_delta_floor_boundary_is_inclusive PASSED")


def test_extrinsic_ratio_boundary_is_inclusive():
    # spot 26000, strike 25950 → intrinsic 50; mid 71.5 → extrinsic 21.5/71.5
    quote = _quote(25950, CE, ask=72.0, bid=71.0, delta=0.70, spot=26000.0)
    snapshot = _snapshot([quote], spot=26000.0)
    ratio = (71.5 - 50.0) / 71.5
    ok = select_option_contract(
        snapshot, CE, OptionSelectionConfig(max_extrinsic_ratio=ratio), now=NOW
    )
    assert ok.status == OPTION_STATUS_SELECTED, ok.reason

    tight = select_option_contract(
        snapshot, CE, OptionSelectionConfig(max_extrinsic_ratio=0.30), now=NOW
    )
    assert tight.status == OPTION_STATUS_UNAVAILABLE
    assert tight.rejection_counts == {"extrinsic_too_high": 1}
    print("✅ test_extrinsic_ratio_boundary_is_inclusive PASSED")


def test_spread_cap_boundaries_and_relative_mode():
    wide = _snapshot([_quote(25600, CE, ask=100.5, bid=99.5, delta=0.70)])
    ok = select_option_contract(wide, CE, OptionSelectionConfig(), now=NOW)
    assert ok.status == OPTION_STATUS_SELECTED, ok.reason

    too_wide = _snapshot([_quote(25600, CE, ask=100.6, bid=99.5, delta=0.70)])
    rejected = select_option_contract(too_wide, CE, OptionSelectionConfig(), now=NOW)
    assert rejected.rejection_counts == {"spread_too_wide": 1}

    # Relative mode is conjunctive: a 0.5-point spread on a cheap premium
    # fails only the relative cap, and a 1.2-point spread fails the absolute one.
    cheap = _snapshot([_quote(25650, CE, ask=26.5, bid=26.0, delta=0.66)])
    relative_fail = select_option_contract(
        cheap,
        CE,
        OptionSelectionConfig(max_relative_spread=0.005),
        now=NOW,
    )
    assert relative_fail.status == OPTION_STATUS_UNAVAILABLE
    assert relative_fail.rejection_counts == {"relative_spread_too_wide": 1}

    absolute_fail = select_option_contract(
        _snapshot([_quote(25600, CE, ask=100.6, bid=99.4, delta=0.70)]),
        CE,
        OptionSelectionConfig(max_relative_spread=0.02),
        now=NOW,
    )
    assert absolute_fail.rejection_counts == {"spread_too_wide": 1}
    print("✅ test_spread_cap_boundaries_and_relative_mode PASSED")


def test_missing_and_malformed_quotes_are_rejected_not_zeroed():
    cases = {
        "missing_quote": dict(ask=100.0, delta=0.70, bid=float("nan")),
        "crossed_quote": dict(ask=99.0, bid=100.0, delta=0.70),
        "missing_depth": dict(ask=100.0, delta=0.70, ask_qty=0.0),
        "invalid_delta": dict(ask=100.0, delta=1.4),
        "not_itm": dict(ask=100.0, delta=0.70, strike=25750.0),
    }
    for expected, kwargs in cases.items():
        strike = kwargs.pop("strike", 25600.0)
        snapshot = _snapshot([_quote(strike, CE, **kwargs)])
        result = select_option_contract(snapshot, CE, OptionSelectionConfig(), now=NOW)
        assert result.status == OPTION_STATUS_UNAVAILABLE, expected
        assert result.rejection_counts == {expected: 1}, (expected, result.rejection_counts)

    nan_delta = _snapshot([_quote(25600, CE, ask=100.0, delta=float("nan"))])
    assert select_option_contract(
        nan_delta, CE, OptionSelectionConfig(), now=NOW
    ).rejection_counts == {"missing_delta": 1}
    print("✅ test_missing_and_malformed_quotes_are_rejected_not_zeroed PASSED")


def test_negative_extrinsic_tolerance_is_bounded():
    """A stale quote below intrinsic is rejected, a sub-tick artefact is not."""
    # spot 25700, strike 25600 → intrinsic 100; mid 95 → extrinsic -5.
    stale = _snapshot(
        [_quote(25600, CE, ask=95.5, bid=94.5, delta=0.90, spot=25700.0)],
        spot=25700.0,
    )
    result = select_option_contract(stale, CE, OptionSelectionConfig(), now=NOW)
    assert result.rejection_counts == {"negative_extrinsic": 1}

    # mid 99.975 → extrinsic -0.025, inside the one-tick rounding tolerance.
    tiny = _snapshot(
        [_quote(25600, CE, ask=100.0, bid=99.95, delta=0.90, spot=25700.0)],
        spot=25700.0,
    )
    ok = select_option_contract(tiny, CE, OptionSelectionConfig(), now=NOW)
    assert ok.status == OPTION_STATUS_SELECTED, ok.reason
    assert ok.selected.extrinsic == 0.0
    assert ok.selected.extrinsic_ratio == 0.0
    print("✅ test_negative_extrinsic_tolerance_is_bounded PASSED")


def test_no_survivors_reports_rejection_counts():
    snapshot = _snapshot([
        _quote(25600, CE, ask=100.0, delta=0.55),
        _quote(25650, CE, ask=60.0, delta=0.62),
        _quote(25750, CE, ask=20.0, delta=0.40),
    ])
    result = select_option_contract(snapshot, CE, OptionSelectionConfig(), now=NOW)
    assert result.status == OPTION_STATUS_UNAVAILABLE
    assert result.reason_code == "no_eligible_contract"
    assert result.evaluated == 3
    assert result.eligible == 0
    assert sum(result.rejection_counts.values()) == 3
    print("✅ test_no_survivors_reports_rejection_counts PASSED")


def test_deterministic_tie_breaks():
    # Identical score inputs; only spread differs → tighter spread wins.
    tight = _quote(25600, CE, ask=100.4, bid=99.6, delta=0.70, instrument_key="A")
    wide = _quote(25600, CE, ask=100.5, bid=99.5, delta=0.70, instrument_key="B")
    assert tight.midpoint == wide.midpoint
    chosen = select_option_contract(
        _snapshot([wide, tight]), CE, OptionSelectionConfig(), now=NOW
    )
    assert chosen.selected.quote.instrument_key == "A"

    # Equal spread and score → greater two-sided depth wins.
    thin = _quote(25600, CE, ask=100.4, bid=99.6, delta=0.70, instrument_key="A",
                  bid_qty=10.0, ask_qty=10.0)
    deep = _quote(25600, CE, ask=100.4, bid=99.6, delta=0.70, instrument_key="B",
                  bid_qty=90.0, ask_qty=90.0)
    chosen_depth = select_option_contract(
        _snapshot([thin, deep]), CE, OptionSelectionConfig(), now=NOW
    )
    assert chosen_depth.selected.quote.instrument_key == "B"

    # Fully tied → stable instrument-key order.
    left = _quote(25600, CE, ask=100.4, bid=99.6, delta=0.70, instrument_key="AAA")
    right = _quote(25600, CE, ask=100.4, bid=99.6, delta=0.70, instrument_key="ZZZ")
    ids = [
        select_option_contract(
            _snapshot(order), CE, OptionSelectionConfig(), now=NOW
        ).selected.quote.instrument_key
        for order in ([right, left], [left, right])
    ]
    assert ids == ["AAA", "AAA"]
    print("✅ test_deterministic_tie_breaks PASSED")


def test_pe_delta_sign_is_normalized_from_either_convention():
    positive_put = _quote(25750, PE, ask=100.0, delta=0.70)
    assert positive_put.delta_signed == -0.70
    assert positive_put.delta_abs == 0.70
    assert OptionQuote.from_record(
        {"option_type": "CE", "delta_signed": -0.70}
    ).delta_signed == 0.70
    print("✅ test_pe_delta_sign_is_normalized_from_either_convention PASSED")


# ─────────────────────────────────────────────────────────────────────────────
# Tick rounding and level validation
# ─────────────────────────────────────────────────────────────────────────────


def test_tick_rounding_half_up_and_validation():
    assert round_to_tick(107.025, 0.05) == 107.05
    assert round_to_tick(107.024, 0.05) == 107.00
    assert round_to_tick(138.50, 0.05) == 138.50
    assert round_to_tick(100.0, 0.0) == 100.0
    try:
        round_to_tick(float("nan"), 0.05)
    except ValueError:
        pass
    else:
        raise AssertionError("a non-finite value must not silently round")

    plan = build_option_trade_plan(
        _setup(stage=OPTION_STAGE_TRIGGER),
        _gate(CE),
        _snapshot([_quote(25600, CE, ask=100.02, delta=0.70)]),
        Nifty3PConfig(),
        OptionSelectionConfig(),
        NOW,
    )
    assert plan.entry == 100.00
    assert plan.sl == 79.00
    assert plan.tp == 131.50
    print("✅ test_tick_rounding_half_up_and_validation PASSED")


def test_nonpositive_sl_is_rejected():
    plan = build_option_trade_plan(
        _setup(stage=OPTION_STAGE_TRIGGER),
        _gate(CE),
        _snapshot([_quote(25600, CE, ask=100.0, delta=0.70)]),
        Nifty3PConfig(stop_pts=200.0, rr_target=1.5),
        OptionSelectionConfig(),
        NOW,
    )
    assert plan.status == OPTION_STATUS_UNAVAILABLE
    assert plan.reason_code == "invalid_levels"
    print("✅ test_nonpositive_sl_is_rejected PASSED")


# ─────────────────────────────────────────────────────────────────────────────
# Snapshot hygiene and gate eligibility
# ─────────────────────────────────────────────────────────────────────────────


def test_snapshot_hygiene_rejections():
    good = [_quote(25600, CE, ask=100.0, delta=0.70)]
    cases = {
        "stale_snapshot": _snapshot(good, fetched_at=NOW - timedelta(seconds=31)),
        "non_live_snapshot": _snapshot(good, source="synthetic_chain"),
        "spot_not_genuine": _snapshot(good, spot_is_genuine=False),
        "cross_session_snapshot": _snapshot(
            good, session_date=NOW.date() - timedelta(days=1)
        ),
        "expired_contract": _snapshot(good, expiry="2026-12-10"),
        "unknown_snapshot_age": OptionSnapshot(
            expiry=EXPIRY,
            spot=25675.0,
            quotes=tuple(good),
            fetched_at=None,
            source="upstox_option_chain",
            session_date=NOW.date(),
        ),
    }
    for expected, snapshot in cases.items():
        result = select_option_contract(snapshot, CE, OptionSelectionConfig(), now=NOW)
        assert result.status == OPTION_STATUS_UNAVAILABLE, expected
        assert result.reason_code == expected, (expected, result.reason_code)

    # Exactly 30 seconds old is still usable; the 31s case above is not.
    boundary = select_option_contract(
        _snapshot(good, fetched_at=NOW - timedelta(seconds=30)),
        CE,
        OptionSelectionConfig(),
        now=NOW,
    )
    assert boundary.status == OPTION_STATUS_SELECTED, boundary.reason

    # Expiry-day contracts remain selectable while the session is live.
    expiry_day = select_option_contract(
        _snapshot(
            [_quote(25600, CE, ask=100.0, delta=0.70, expiry="2026-12-12")],
            expiry="2026-12-12",
        ),
        CE,
        OptionSelectionConfig(),
        now=NOW,
    )
    assert expiry_day.status == OPTION_STATUS_SELECTED, expiry_day.reason
    print("✅ test_snapshot_hygiene_rejections PASSED")


def test_expiry_mismatch_and_side_mismatch():
    snapshot = _snapshot([_quote(25600, CE, ask=100.0, delta=0.70)])
    assert select_option_contract(
        snapshot, PE, OptionSelectionConfig(), now=NOW
    ).reason_code == "no_quotes_for_side"

    mismatched = select_option_contract(
        snapshot,
        CE,
        OptionSelectionConfig(),
        now=NOW,
        expiry="2026-12-24",
    )
    assert mismatched.reason_code == "no_quotes_for_side"
    print("✅ test_expiry_mismatch_and_side_mismatch PASSED")


def test_gate_eligibility_paths():
    snapshot = _snapshot([_quote(25600, CE, ask=100.0, delta=0.70)])
    strategy = Nifty3PConfig()

    off = build_option_trade_plan(
        _setup(), _gate(mode=OI_MODE_OFF), snapshot, strategy, None, NOW
    )
    assert (off.status, off.reason_code) == (OPTION_STATUS_NOT_APPLICABLE, "gate_off")

    blocked = build_option_trade_plan(
        _setup(), _gate(passed=False), snapshot, strategy, None, NOW
    )
    assert (blocked.status, blocked.reason_code) == (
        OPTION_STATUS_NOT_APPLICABLE,
        "oi_blocked",
    )

    unknown = build_option_trade_plan(
        _setup(), _gate(available=False), snapshot, strategy, None, NOW
    )
    assert (unknown.status, unknown.reason_code) == (
        OPTION_STATUS_UNAVAILABLE,
        "gate_unknown",
    )

    replay = build_option_trade_plan(
        _setup(gate_source="replay"), _gate(), snapshot, strategy, None, NOW
    )
    assert (replay.status, replay.reason_code) == (
        OPTION_STATUS_UNAVAILABLE,
        "gate_not_live",
    )

    inactive = build_option_trade_plan(
        _setup(active=False), _gate(), snapshot, strategy, None, NOW
    )
    assert (inactive.status, inactive.reason_code) == (
        OPTION_STATUS_NOT_APPLICABLE,
        "setup_not_active",
    )

    no_gate = build_option_trade_plan(_setup(), None, snapshot, strategy, None, NOW)
    assert (no_gate.status, no_gate.reason_code) == (
        OPTION_STATUS_NOT_APPLICABLE,
        "gate_missing",
    )

    bad_stage = build_option_trade_plan(
        _setup(stage="closed"), _gate(), snapshot, strategy, None, NOW
    )
    assert bad_stage.reason_code == "invalid_stage"
    print("✅ test_gate_eligibility_paths PASSED")


def test_trigger_not_ahead_is_unavailable():
    snapshot = _snapshot([_quote(25600, CE, ask=100.0, delta=0.70)], spot=25690.0)
    behind = build_option_trade_plan(
        _setup(trigger=25685.0), _gate(CE), snapshot, Nifty3PConfig(), None, NOW
    )
    assert (behind.status, behind.reason_code) == (
        OPTION_STATUS_UNAVAILABLE,
        "trigger_not_ahead",
    )

    equal = build_option_trade_plan(
        _setup(trigger=25690.0), _gate(CE), snapshot, Nifty3PConfig(), None, NOW
    )
    assert equal.reason_code == "trigger_not_ahead"

    missing = build_option_trade_plan(
        _setup(trigger=None), _gate(CE), snapshot, Nifty3PConfig(), None, NOW
    )
    assert missing.reason_code == "trigger_unavailable"
    print("✅ test_trigger_not_ahead_is_unavailable PASSED")


def test_adapter_snapshot_contract():
    """The chain adapter's records must feed the strategy snapshot unchanged."""
    payload = {
        "status": "success",
        "data": [
            {
                "expiry": EXPIRY,
                "strike_price": 25600,
                "underlying_key": "NSE_INDEX|Nifty 50",
                "underlying_spot_price": 25675.0,
                "call_options": {
                    "instrument_key": "NSE_FO|25600CE",
                    "market_data": {
                        "ltp": 100.0,
                        "oi": 5_000_000,
                        "bid_price": 99.5,
                        "bid_qty": 75,
                        "ask_price": 100.0,
                        "ask_qty": 80,
                        "prev_oi": 4_000_000,
                    },
                    "option_greeks": {"delta": 0.70, "iv": 12.0},
                },
                "put_options": {
                    "instrument_key": "NSE_FO|25600PE",
                    "market_data": {
                        "ltp": 40.0,
                        "oi": 3_000_000,
                        "bid_price": 39.5,
                        "bid_qty": 70,
                        "ask_price": 40.0,
                        "ask_qty": 65,
                        "prev_oi": 2_900_000,
                    },
                    "option_greeks": {"delta": -0.30, "iv": 13.0},
                },
            }
        ],
    }
    from nifty_oi import parse_option_chain

    chain = parse_option_chain(payload)
    chain.tick_size = 0.05
    snapshot = option_snapshot_from_chain(chain, CE, session_date=NOW.date())
    assert snapshot.expiry == EXPIRY
    assert snapshot.spot == 25675.0
    assert snapshot.spot_is_genuine is True
    assert snapshot.tick_size == 0.05
    assert len(snapshot.quotes) == 1
    quote = snapshot.quotes[0]
    assert quote.option_type == CE
    assert quote.instrument_key == "NSE_FO|25600CE"
    assert quote.delta_signed == 0.70
    assert quote.bid_qty == 75.0 and quote.ask_qty == 80.0

    plan = build_option_trade_plan(
        _setup(),
        _gate(CE),
        snapshot,
        Nifty3PConfig(),
        OptionSelectionConfig(),
        NOW,
    )
    assert plan.status == OPTION_STATUS_SELECTED, plan.reason
    assert plan.entry == 107.00

    both = option_snapshot_from_chain(chain, ["CE", "PE"], session_date=NOW.date())
    assert {item.option_type for item in both.quotes} == {CE, PE}
    assert next(
        item for item in both.quotes if item.option_type == PE
    ).delta_signed == -0.30
    print("✅ test_adapter_snapshot_contract PASSED")


def test_plan_serializes_to_json_friendly_dict():
    plan = build_option_trade_plan(
        _setup(),
        _gate(CE),
        _snapshot([_quote(25600, CE, ask=100.0, delta=0.70)]),
        Nifty3PConfig(),
        OptionSelectionConfig(),
        NOW,
    )
    payload = plan.to_dict()
    for key in (
        "status",
        "reason_code",
        "reason",
        "setup_id",
        "stage",
        "side",
        "instrument_key",
        "expiry",
        "strike",
        "option_type",
        "tick_size",
        "entry",
        "sl",
        "tp",
        "entry_raw",
        "risk_points",
        "reward_points",
        "baseline_rr",
        "rounded_rr",
        "entry_basis",
        "estimated",
        "delta_signed",
        "delta_abs",
        "intrinsic",
        "extrinsic_ratio",
        "spread",
        "score",
        "underlying_spot_at_quote",
        "underlying_trigger",
        "underlying_chart_stop",
        "underlying_chart_target",
        "gate_snapshot_id",
        "quote_snapshot_id",
        "quote_fetched_at",
        "observed_at",
        "trigger_displacement",
        "source",
        "selection_version",
        "plan_version",
        "config_version",
        "rejection_counts",
    ):
        assert key in payload, key
    # ``entry`` is a scalar reference price, never a range.
    assert isinstance(payload["entry"], float)
    assert payload["estimated"] is True
    import json

    json.dumps(payload)  # must not raise
    print("✅ test_plan_serializes_to_json_friendly_dict PASSED")


if __name__ == "__main__":  # pragma: no cover - manual runner
    failures = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            try:
                func()
            except Exception as exc:  # noqa: BLE001
                failures += 1
                import traceback

                traceback.print_exc()
                print(f"❌ {name}: {type(exc).__name__}: {exc}")
    print("\n" + ("ALL OPTION PRICING TESTS PASSED ✅" if not failures else f"{failures} FAILED ❌"))
    raise SystemExit(1 if failures else 0)
