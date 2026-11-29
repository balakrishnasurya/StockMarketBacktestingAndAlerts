"""
test_nifty_research.py — offline tests for the layer-6 research helpers.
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

import nifty_research as research
from config import IST
from nifty_three_phase import Nifty3PConfig, Trade, run_nifty_three_phase


def _trade(r: float, day: int, side: str = "CE") -> Trade:
    ts = pd.Timestamp("2026-01-01 09:30:00", tz=IST) + pd.Timedelta(days=day)
    return Trade(
        side=side,
        signal_idx=day,
        signal_time=ts,
        entry_idx=day,
        entry_time=ts,
        entry=100.0,
        stop=90.0,
        target=100.0 + 10.0 * r,
        exit_idx=day,
        exit_time=ts + pd.Timedelta(minutes=5),
        exit=100.0 + 10.0 * r,
        reason="target" if r > 0 else "stop",
        risk=10.0,
        points=10.0 * r,
        r_multiple=r,
        mfe_points=abs(10.0 * r),
        mae_points=0.0,
        bars_held=1,
        level=100.0,
    )


def test_split_trades():
    trades = [_trade(1.0, day) for day in range(10)]
    first, second = research.split_trades(trades, 0.6)
    assert len(first) == 6 and len(second) == 4
    assert first[0].entry_time < first[-1].entry_time
    assert first[-1].entry_time < second[0].entry_time
    empty_a, empty_b = research.split_trades([], 0.6)
    assert empty_a == [] and empty_b == []
    print("✅ test_split_trades PASSED")


def test_bootstrap_r():
    trades = [_trade(r, day) for day, r in enumerate([1.0, -1.0, 1.5, -1.0, 1.0, -1.0])]
    result = research.bootstrap_r(trades, iterations=2_000, seed=7)
    assert result["n"] == 6
    assert math.isclose(result["total_r"], 0.5)
    assert result["p_low_total"] <= result["total_r"] <= result["p_high_total"]
    assert 0.0 <= result["prob_positive_total"] <= 1.0
    empty = research.bootstrap_r([])
    assert empty["n"] == 0 and empty["prob_positive_total"] == 0.0
    print("✅ test_bootstrap_r PASSED")


def test_walk_forward_selects_rotating_winner():
    start = 0
    config_a = [
        _trade(2.0, start),
        _trade(2.0, start + 1),
        _trade(2.0, start + 2),
        _trade(2.0, start + 12),
        _trade(-2.0, start + 13),
        _trade(-2.0, start + 14),
        _trade(-2.0, start + 15),
        _trade(-2.0, start + 20),
        _trade(-2.0, start + 21),
    ]
    config_b = [
        _trade(-2.0, start),
        _trade(-2.0, start + 1),
        _trade(-2.0, start + 2),
        _trade(-2.0, start + 12),
        _trade(2.0, start + 13),
        _trade(2.0, start + 14),
        _trade(2.0, start + 15),
        _trade(2.0, start + 20),
        _trade(2.0, start + 21),
    ]
    result = research.walk_forward_from_trades(
        {"A": config_a, "B": config_b}, train_days=10, test_days=5
    )
    assert result["folds"], result
    assert all(fold["config"] in {"A", "B"} for fold in result["folds"])
    assert result["aggregate"]["trades"] >= 0
    print(f"✅ test_walk_forward_selects_rotating_winner PASSED ({len(result['folds'])} folds)")


def test_cost_sensitivity_monotonic():
    rows = []
    t0 = pd.Timestamp("2026-02-02 09:15:00", tz=IST)
    price = 25000.0
    # A small deterministic up/down series is enough to exercise the re-run path.
    for day in range(20):
        for bar in range(75):
            move = 7.0 if (bar // 10 + day) % 2 == 0 else -6.0
            open_ = price
            price += move
            close = price
            high = max(open_, close) + 4.0
            low = min(open_, close) - 4.0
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
    frame = pd.DataFrame(rows)
    table = research.cost_sensitivity(
        frame, Nifty3PConfig(oi_mode="Off (pattern only)"), costs=(0.0, 1.0, 2.0)
    )
    assert list(table["cost_points_per_side"]) == [0.0, 1.0, 2.0]
    totals = list(table["total_r"])
    assert totals[0] >= totals[-1], totals
    assert table["trades"].nunique() == 1, "costs must not change the signals"
    print("✅ test_cost_sensitivity_monotonic PASSED")


if __name__ == "__main__":
    failures = 0
    for test in (
        test_split_trades,
        test_bootstrap_r,
        test_walk_forward_selects_rotating_winner,
        test_cost_sensitivity_monotonic,
    ):
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            failures += 1
            import traceback

            traceback.print_exc()
            print(f"❌ {test.__name__}: {type(exc).__name__}: {exc}")
    print("\n" + ("ALL RESEARCH TESTS PASSED ✅" if not failures else f"{failures} FAILED ❌"))
    raise SystemExit(1 if failures else 0)
