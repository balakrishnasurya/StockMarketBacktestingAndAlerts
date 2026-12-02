"""
test_nifty_scenarios.py — offline tests for the scenario/stress simulations.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd

import nifty_scenarios as sc
from config import IST
from nifty_three_phase import (
    CE,
    PE,
    Nifty3PConfig,
    Signal,
    Trade,
    evaluate_oi_gate,
    run_nifty_three_phase,
)


def _synthetic_trend(days: int = 8, drift: float = 0.01) -> pd.DataFrame:
    rows = []
    price = 25000.0
    t0 = pd.Timestamp("2026-02-02 09:15:00", tz=IST)
    for day in range(days):
        for bar in range(75):
            open_ = price
            close = open_ * (1.0 + drift / 75.0)
            high = max(open_, close) * 1.0004
            low = min(open_, close) * 0.9996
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
            price = close
    return pd.DataFrame(rows)


def _trade(
    side: str,
    entry: float,
    exit_: float,
    day: int = 0,
    session_date=None,
) -> Trade:
    if session_date is not None:
        ts = pd.Timestamp(session_date).tz_localize(IST) + pd.Timedelta(hours=9, minutes=30)
    else:
        ts = pd.Timestamp("2026-01-01 09:30:00", tz=IST) + pd.Timedelta(days=day)
    return Trade(
        side=side,
        signal_idx=day,
        signal_time=ts,
        entry_idx=day,
        entry_time=ts,
        entry=entry,
        stop=entry - 20 if side == CE else entry + 20,
        target=entry + 30 if side == CE else entry - 30,
        exit_idx=day,
        exit_time=ts + pd.Timedelta(hours=1),
        exit=exit_,
        reason="target",
        risk=20.0,
        points=(exit_ - entry) if side == CE else (entry - exit_),
        r_multiple=((exit_ - entry) if side == CE else (entry - exit_)) / 20.0,
        mfe_points=abs(exit_ - entry),
        mae_points=0.0,
        bars_held=12,
        level=entry,
    )


def _signal(side: str, level: float, idx: int = 0) -> Signal:
    ts = pd.Timestamp("2026-01-01 09:30:00", tz=IST) + pd.Timedelta(days=idx)
    entry = level + 5.0 if side == CE else level - 5.0
    return Signal(
        side=side,
        signal_idx=idx,
        signal_time=ts,
        level=level,
        entry=entry,
        stop=entry - 10.0 if side == CE else entry + 10.0,
        target=entry + 15.0 if side == CE else entry - 15.0,
        risk=10.0,
        breakout_idx=idx,
        pullback_idx=idx,
        entry_timing="Bar close",
    )


def test_session_table_and_regime_metrics():
    candles = _synthetic_trend(40, 0.02)
    vix_rows = []
    for i, ts in enumerate(pd.bdate_range("2026-01-01", periods=40)):
        vix_rows.append(
            {
                "timestamp": pd.Timestamp(ts).tz_localize(IST),
                "open": 12.0 + i * 0.2,
                "high": 12.5 + i * 0.2,
                "low": 11.5 + i * 0.2,
                "close": 12.0 + i * 0.2,
                "volume": 0.0,
            }
        )
    sessions = sc.session_table(candles, pd.DataFrame(vix_rows))
    assert len(sessions) == 40
    assert set(["trend", "vol_regime", "regime", "vix"]).issubset(sessions.columns)
    assert sessions["regime"].notna().all()
    trades = [
        _trade(CE, 25000, 25030, session_date=sessions["date"].iloc[25]),
        _trade(PE, 25010, 24980, session_date=sessions["date"].iloc[26]),
        _trade(CE, 25020, 24990, session_date=sessions["date"].iloc[27]),
    ]
    metrics = sc.regime_metrics(trades, sessions)
    assert not metrics.empty
    assert metrics["trades"].sum() == 3
    print("✅ test_session_table_and_regime_metrics PASSED")


def test_synthetic_path_direction_and_determinism():
    profile = sc.intraday_vol_profile(_synthetic_trend(10, 0.02))
    bull = next(s for s in sc.scenario_catalog() if s.key == "bull_low")
    bear = next(s for s in sc.scenario_catalog() if s.key == "bear_low")
    path_a = sc.generate_synthetic_path(
        bull, days=12, seed=4, start_price=25000, profile=profile
    )
    path_b = sc.generate_synthetic_path(
        bull, days=12, seed=4, start_price=25000, profile=profile
    )
    pd.testing.assert_frame_equal(path_a, path_b)
    assert len(path_a) == 12 * 75
    assert path_a["close"].iloc[-1] > path_a["close"].iloc[0]
    bear_path = sc.generate_synthetic_path(
        bear, days=12, seed=4, start_price=25000, profile=profile
    )
    assert bear_path["close"].iloc[-1] < bear_path["close"].iloc[0]
    assert (path_a["high"] >= path_a[["open", "close"]].max(axis=1)).all()
    assert (path_a["low"] <= path_a[["open", "close"]].min(axis=1)).all()
    print("✅ test_synthetic_path_direction_and_determinism PASSED")


def test_live_bootstrap_uses_sessions():
    candles = _synthetic_trend(10, 0.01)
    sessions = sc._live_sessions(candles)
    assert sessions
    spec = next(s for s in sc.scenario_catalog() if s.key == "live_bootstrap")
    path = sc.generate_synthetic_path(
        spec, days=8, seed=3, start_price=25000, live_sessions=sessions
    )
    assert len(path) == 8 * 75
    # Each chained session should be continuous at the join.
    for day in range(1, 8):
        prev = path.iloc[day * 75 - 1]["close"]
        cur = path.iloc[day * 75]["open"]
        assert math.isclose(prev, cur, rel_tol=1e-9), (day, prev, cur)
    print("✅ test_live_bootstrap_uses_sessions PASSED")


def test_black_scholes_parity_and_limits():
    spot, strike, t, iv = 25000.0, 25000.0, 7 / 365, 0.15
    call = sc.black_scholes_price(spot, strike, t, iv, CE)
    put = sc.black_scholes_price(spot, strike, t, iv, PE)
    # Put-call parity with r: C - P = S - K*exp(-rT)
    rhs = spot - strike * math.exp(-0.065 * t)
    assert math.isclose(call - put, rhs, rel_tol=1e-9, abs_tol=1e-7)
    assert call > 0 and put > 0
    assert math.isclose(
        sc.black_scholes_price(25000, 24000, 0.0, iv, CE), 1000.0
    )
    assert math.isclose(
        sc.black_scholes_price(25000, 26000, 0.0, iv, PE), 1000.0
    )
    high_iv = sc.black_scholes_price(spot, strike, t, 0.30, CE)
    assert high_iv > call
    print("✅ test_black_scholes_parity_and_limits PASSED")


def test_option_simulation_direction():
    ce = _trade(CE, 25000, 25050)
    pe = _trade(PE, 25000, 24950)
    cfg = dict(base_iv=0.12, lot_size=75, expiry_days=5, spread_pct=0.01)
    ce_frame = sc.simulate_option_trades([ce], **cfg)
    pe_frame = sc.simulate_option_trades([pe], **cfg)
    assert ce_frame.iloc[0]["pnl"] > 0, ce_frame
    assert pe_frame.iloc[0]["pnl"] > 0, pe_frame
    table = sc.option_scenario_table([ce, pe], base_iv=0.12, lot_size=75)
    assert not table.empty
    assert set(["expiry_days", "iv_shock_pct", "total_pnl"]).issubset(table.columns)
    print("✅ test_option_simulation_direction PASSED")


def test_oi_scenarios_and_gate_stress():
    rows = sc.synthetic_oi_rows(25000, width=10)
    base, step = sc.oi_base_from_rows(rows, 25000)
    assert base > 0 and step == 50
    put_heavy = sc.scenario_oi_ladder(25000, "put_heavy", base_oi=base, step=50)
    at_level = next(row for row in put_heavy if math.isclose(row.strike, 25000))
    assert at_level.put_oi > at_level.call_oi
    call_heavy = sc.scenario_oi_ladder(25000, "call_heavy", base_oi=base, step=50)
    at_level = next(row for row in call_heavy if math.isclose(row.strike, 25000))
    assert at_level.call_oi > at_level.put_oi

    # Small live-like replay to obtain real signals and trades.
    candles = _synthetic_trend(18, 0.004)
    result = run_nifty_three_phase(candles, Nifty3PConfig(oi_mode="Off (pattern only)"))
    if result.signals:
        config = Nifty3PConfig(
            oi_mode="Manual ladder", oi_threshold=7.0, oi_strike_band=100.0
        )
        table = sc.oi_gate_stress(
            result.signals, result.trades, rows, 25000.0, config
        )
        assert not table.empty
        assert "off" in table.iloc[0]["scenario"].lower()
        assert table.iloc[0]["pass_rate_pct"] == 100.0
        assert table["passed"].max() <= len(result.signals)
    print("✅ test_oi_scenarios_and_gate_stress PASSED")


def test_oi_gate_stress_uses_option_strike_grid():
    """Scenario strikes must sit on the gate's grid or every gate lookup misses (E1)."""
    # Off-grid signal level (25,821.8) and the default 50-point option grid.
    level = 25_821.8
    ladder = sc.scenario_oi_ladder(level, "mild_put", base_oi=30.0, step=50)
    assert len(ladder) == 17, len(ladder)
    for row in ladder:
        assert math.isclose(row.strike % 50, 0.0, abs_tol=1e-9), row.strike
    gate = evaluate_oi_gate(
        CE,
        level,
        Nifty3PConfig(
            oi_mode="Manual ladder",
            oi_threshold=1.0,
            oi_strike_step=50,
            oi_require_near=True,
        ),
        ladder,
    )
    assert gate.near_ok is True, gate
    assert gate.reason == "passed", gate

    # End-to-end: off-grid signal levels through the stress layer must produce
    # non-zero pass rates instead of the old all-blocked 0 % / 0 R table.
    levels = [25_821.8 + 7.0 * i for i in range(4)]
    levels += [25_850.0 + 13.0 * i for i in range(4)]
    signals = [
        _signal(CE if index < 4 else PE, lvl, index) for index, lvl in enumerate(levels)
    ]
    trades = [
        _trade(signal.side, signal.entry, signal.target, day=signal.signal_idx)
        for signal in signals
    ]
    rows = sc.synthetic_oi_rows(25000, width=10)
    table = sc.oi_gate_stress(
        signals,
        trades,
        rows,
        25000.0,
        Nifty3PConfig(oi_mode="Manual ladder", oi_threshold=7.0),
    )
    stressed = table[~table["scenario"].str.startswith("off")]
    assert (stressed["pass_rate_pct"] > 0.0).any(), table
    assert (stressed["passed_trades"] > 0).any(), table
    assert stressed["total_r"].abs().sum() > 0.0, table
    print("✅ test_oi_gate_stress_uses_option_strike_grid PASSED")


def test_synthetic_scenarios_summary():
    candles = _synthetic_trend(40, 0.01)
    profile = sc.intraday_vol_profile(candles)
    sessions = sc._live_sessions(candles)
    specs = [s for s in sc.scenario_catalog() if s.key in ("bull_low", "range_high")]
    summary, raw = sc.run_synthetic_scenarios(
        Nifty3PConfig(),
        specs=specs,
        seeds=2,
        days=10,
        start_price=25000,
        profile=profile,
        live_sessions=sessions,
    )
    assert len(summary) == 2
    assert set(summary["scenario"]) == {"bull_low", "range_high"}
    assert len(raw) == 4
    assert summary["seeds"].eq(2).all()
    print("✅ test_synthetic_scenarios_summary PASSED")


if __name__ == "__main__":
    failures = 0
    for test in (
        test_session_table_and_regime_metrics,
        test_synthetic_path_direction_and_determinism,
        test_live_bootstrap_uses_sessions,
        test_black_scholes_parity_and_limits,
        test_option_simulation_direction,
        test_oi_scenarios_and_gate_stress,
        test_oi_gate_stress_uses_option_strike_grid,
        test_synthetic_scenarios_summary,
    ):
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            failures += 1
            import traceback

            traceback.print_exc()
            print(f"❌ {test.__name__}: {type(exc).__name__}: {exc}")
    print("\n" + ("ALL SCENARIO TESTS PASSED ✅" if not failures else f"{failures} FAILED ❌"))
    raise SystemExit(1 if failures else 0)
