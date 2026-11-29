"""
nifty_research.py — statistical checks for the NIFTY 3-Phase replay.
=====================================================================

The layer-6 tools from ``docs/NIFTY_3PHASE_TESTING_PLAN.md``:

* ``split_trades`` — in-sample / out-of-sample split
* ``bootstrap_r`` — bootstrap confidence intervals for total R / expectancy
* ``walk_forward`` — rolling train/test selection across configurations
* ``cost_sensitivity`` — re-run with 0/1/2/3 points per side

Pure functions on ``Trade`` objects unless they need a replay. No UI,
no order endpoints.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import numpy as np
import pandas as pd

from nifty_three_phase import (
    BacktestResult,
    Nifty3PConfig,
    Trade,
    compute_metrics,
    run_nifty_three_phase,
)


def split_trades(
    trades: list[Trade], fraction: float = 0.6
) -> tuple[list[Trade], list[Trade]]:
    """Chronological split; the first ``fraction`` is in-sample."""
    ordered = sorted(trades, key=lambda trade: trade.entry_time)
    if not ordered:
        return [], []
    fraction = min(max(float(fraction), 0.05), 0.95)
    # At least one trade on each side when the sample allows it.
    cut = int(round(len(ordered) * fraction))
    cut = max(1, min(len(ordered) - 1, cut)) if len(ordered) > 1 else len(ordered)
    return ordered[:cut], ordered[cut:]


def bootstrap_r(
    trades: list[Trade],
    iterations: int = 10_000,
    seed: int = 42,
    confidence: float = 0.90,
) -> dict:
    """Bootstrap the trade sequence and report R-distribution intervals."""
    rs = np.array([trade.r_multiple for trade in trades], dtype=float)
    if len(rs) == 0:
        return {
            "n": 0,
            "mean_r": 0.0,
            "total_r": 0.0,
            "p_low_total": 0.0,
            "p_high_total": 0.0,
            "p_low_mean": 0.0,
            "p_high_mean": 0.0,
            "prob_positive_total": 0.0,
        }
    iterations = max(100, int(iterations))
    rng = np.random.default_rng(int(seed))
    samples = rng.choice(rs, size=(iterations, len(rs)), replace=True)
    totals = samples.sum(axis=1)
    means = samples.mean(axis=1)
    tail = (1.0 - float(confidence)) / 2.0
    return {
        "n": int(len(rs)),
        "mean_r": float(rs.mean()),
        "total_r": float(rs.sum()),
        "p_low_total": float(np.quantile(totals, tail)),
        "p_high_total": float(np.quantile(totals, 1.0 - tail)),
        "p_low_mean": float(np.quantile(means, tail)),
        "p_high_mean": float(np.quantile(means, 1.0 - tail)),
        "prob_positive_total": float(np.mean(totals > 0.0)),
    }


def walk_forward_from_trades(
    trades_by_config: dict[str, list[Trade]],
    *,
    train_days: int = 120,
    test_days: int = 30,
) -> dict:
    """Roll a train/test window over cached trades and pick the best config.

    ``trades_by_config`` maps a display name to that configuration's complete
    trade list. The function never re-simulates; it filters by entry time, so
    the caller can run each configuration once.
    """
    all_trades = [trade for trades in trades_by_config.values() for trade in trades]
    if not all_trades:
        return {"folds": [], "aggregate": compute_metrics([])}
    start = min(trade.entry_time for trade in all_trades)
    end = max(trade.entry_time for trade in all_trades)
    folds: list[dict] = []
    test_collect: list[Trade] = []

    test_start = start + timedelta(days=int(train_days))
    while test_start < end:
        test_end = min(test_start + timedelta(days=int(test_days)), end + timedelta(seconds=1))
        train_start = test_start - timedelta(days=int(train_days))
        best_name = None
        best_score = -float("inf")
        best_count = 0
        for name, trades in trades_by_config.items():
            train = [
                trade
                for trade in trades
                if train_start <= trade.entry_time < test_start
            ]
            if len(train) < 3:
                continue
            score = float(sum(trade.r_multiple for trade in train))
            if score > best_score:
                best_score = score
                best_name = name
                best_count = len(train)
        if best_name is not None:
            test = [
                trade
                for trade in trades_by_config[best_name]
                if test_start <= trade.entry_time < test_end
            ]
            test_collect.extend(test)
            metrics = compute_metrics(test)
            folds.append(
                {
                    "train_start": train_start.date().isoformat(),
                    "test_start": test_start.date().isoformat(),
                    "test_end": test_end.date().isoformat(),
                    "config": best_name,
                    "train_trades": best_count,
                    "train_r": round(best_score, 3),
                    "test_trades": metrics["trades"],
                    "test_r": metrics["total_r"],
                    "test_expectancy": metrics["expectancy_r"],
                    "test_win_rate": metrics["win_rate_pct"],
                }
            )
        test_start = test_end

    return {
        "folds": folds,
        "aggregate": compute_metrics(test_collect),
        "test_trades": test_collect,
    }


def run_walk_forward(
    frame: pd.DataFrame,
    configs: dict[str, Nifty3PConfig],
    *,
    train_days: int = 120,
    test_days: int = 30,
) -> dict:
    """Replay each configuration once, then run the walk-forward selection."""
    trades_by_config: dict[str, list[Trade]] = {}
    for name, config in configs.items():
        result = run_nifty_three_phase(frame, config)
        trades_by_config[name] = list(result.trades)
    return walk_forward_from_trades(
        trades_by_config, train_days=train_days, test_days=test_days
    )


def cost_sensitivity(
    frame: pd.DataFrame,
    base_config: Nifty3PConfig,
    costs: tuple[float, ...] = (0.0, 1.0, 2.0, 3.0),
) -> pd.DataFrame:
    """Re-run the same configuration with different per-side point costs."""
    rows = []
    for cost in costs:
        cfg = replace(base_config, cost_points_per_side=float(cost))
        result = run_nifty_three_phase(frame, cfg)
        metrics = result.metrics
        rows.append(
            {
                "cost_points_per_side": float(cost),
                "trades": metrics["trades"],
                "win_rate_pct": metrics["win_rate_pct"],
                "total_r": metrics["total_r"],
                "expectancy_r": metrics["expectancy_r"],
                "profit_factor": metrics["profit_factor"],
                "max_drawdown_r": metrics["max_drawdown_r"],
            }
        )
    return pd.DataFrame(rows)


def research_summary(
    result: BacktestResult,
    *,
    oos_fraction: float = 0.6,
    bootstrap_iterations: int = 10_000,
) -> dict:
    """Bundle the layer-6 numbers for one replay result."""
    in_sample, out_sample = split_trades(result.trades, oos_fraction)
    return {
        "full": result.metrics,
        "in_sample": compute_metrics(in_sample),
        "out_of_sample": compute_metrics(out_sample),
        "bootstrap": bootstrap_r(result.trades, iterations=bootstrap_iterations),
        "split_fraction": float(oos_fraction),
    }


__all__ = [
    "split_trades",
    "bootstrap_r",
    "walk_forward_from_trades",
    "run_walk_forward",
    "cost_sensitivity",
    "research_summary",
]
