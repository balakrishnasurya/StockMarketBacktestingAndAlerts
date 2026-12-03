"""
run_nifty_backtest.py — CLI replay for the NIFTY 3-Phase strategy.
==================================================================

Examples
--------
    # Cached / freshly fetched 400 days of NIFTY 50 5-minute candles
    python run_nifty_backtest.py --days 400

    # Offline synthetic smoke test (no token, no network)
    python run_nifty_backtest.py --synthetic

    # Robustness grid: target R × trigger wait
    python run_nifty_backtest.py --days 400 --grid

    # Stress-test the Phase-3 gate with a static ladder (NOT a historical OI test)
    python run_nifty_backtest.py --days 120 --oi-ladder "25500:60:40,25550:55:38"

The replay is always bar-close. Results are R multiples in NIFTY index points;
they are not option-premium P&L. Alert/research only — no order call exists here.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

from config import RESULTS_DIR
from data_loader import fetch_historical
from nifty_oi import NIFTY50_INSTRUMENT
from nifty_three_phase import (
    OI_MODE_LADDER,
    OI_MODE_OFF,
    Nifty3PConfig,
    compute_metrics,
    format_metrics,
    run_nifty_three_phase,
)

TRADES_PATH = RESULTS_DIR / "NIFTY50_3phase_trades.csv"
SUMMARY_PATH = RESULTS_DIR / "NIFTY50_3phase_summary.json"
GRID_PATH = RESULTS_DIR / "NIFTY50_3phase_grid.csv"


def synthetic_candles(days: int = 90, seed: int = 42) -> pd.DataFrame:
    """Deterministic random-walk 5-minute candles, 75 bars per session."""
    rng = np.random.default_rng(seed)
    rows = []
    price = 24_500.0
    t0 = pd.Timestamp("2026-01-05 09:15:00", tz="Asia/Kolkata")
    for day in range(int(days)):
        for bar in range(75):
            price += float(rng.normal(0, 8))
            open_ = price + float(rng.normal(0, 2))
            close = price + float(rng.normal(0, 2))
            high = max(open_, close) + abs(float(rng.normal(0, 5)))
            low = min(open_, close) - abs(float(rng.normal(0, 5)))
            rows.append(
                {
                    "timestamp": t0
                    + pd.Timedelta(days=day)
                    + pd.Timedelta(minutes=5 * bar),
                    "open": open_,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": 0.0,
                }
            )
    return pd.DataFrame(rows)


def load_candles(args) -> pd.DataFrame:
    if args.synthetic:
        print(f"Synthetic candles: {args.synthetic_days} sessions (seed 42)")
        return synthetic_candles(args.synthetic_days)
    end = args.to or date.today()
    start = args.from_date or (end - timedelta(days=int(args.days)))
    print(f"Fetching NIFTY 50 5m candles: {start} → {end}")
    frame = fetch_historical(
        NIFTY50_INSTRUMENT,
        "NIFTY50",
        "minutes",
        5,
        start,
        end,
        no_cache=args.no_cache,
    )
    if frame.empty:
        raise SystemExit(
            "No candles returned. Check the Upstox token / date range, or use --synthetic."
        )
    print(f"Loaded {len(frame):,} candles ({frame['timestamp'].min()} → {frame['timestamp'].max()})")
    return frame


def build_config(args) -> Nifty3PConfig:
    oi_mode = OI_MODE_LADDER if args.oi_ladder else OI_MODE_OFF
    return Nifty3PConfig(
        rr_target=float(args.rr),
        max_wait_trig=int(args.wait),
        cooldown_bars=int(args.cooldown),
        max_wait_pb=int(args.max_wait_pb),
        min_gap=float(args.min_gap),
        merge_tol=float(args.merge_tol),
        macro_depth=int(args.macro_depth),
        daily_depth=int(args.daily_depth),
        micro_depth=int(args.micro_depth),
        pins=args.pins or "",
        oi_mode=oi_mode,
        oi_ladder=args.oi_ladder or "",
        oi_threshold=float(args.oi_threshold),
        oi_strike_band=float(args.oi_band),
        oi_strike_offset=int(args.oi_offset),
        entry_timing="Bar close",
        respect_build_window=False,
    )


def split_metrics(trades: list) -> tuple[dict, dict]:
    if not trades:
        return compute_metrics([]), compute_metrics([])
    ordered = sorted(trades, key=lambda trade: trade.entry_time)
    midpoint = len(ordered) // 2
    return compute_metrics(ordered[:midpoint]), compute_metrics(ordered[midpoint:])


def _sanitize(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _sanitize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    return value


def save_outputs(result, cfg, frame, label: str = "full") -> dict:
    trades = [trade.to_dict() for trade in result.trades]
    summary = {
        "label": label,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "bars": int(result.bars),
        "sessions": int(len(result.ladders)),
        "first_bar": str(frame["timestamp"].iloc[0]),
        "last_bar": str(frame["timestamp"].iloc[-1]),
        "config": asdict(cfg),
        "metrics": result.metrics,
        "first_half": split_metrics(result.trades)[0],
        "second_half": split_metrics(result.trades)[1],
        "blocked_ce": result.blocked_ce,
        "blocked_pe": result.blocked_pe,
    }
    SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY_PATH.write_text(
        json.dumps(_sanitize(summary), indent=2, default=str), encoding="utf-8"
    )
    if trades:
        pd.DataFrame(trades).to_csv(TRADES_PATH, index=False)
    return summary


def print_report(result, cfg, frame) -> None:
    metrics = result.metrics
    print("\n" + "=" * 78)
    print("NIFTY 3-PHASE REPLAY")
    print("=" * 78)
    print(
        f"Bars {result.bars:,} · sessions {len(result.ladders):,} · "
        f"target {cfg.rr_target:g}R · max wait {cfg.max_wait_trig} · "
        f"cooldown {cfg.cooldown_bars} · Phase 3 {cfg.oi_mode}"
    )
    print(format_metrics(metrics))
    print(
        f"CE {metrics.get('ce_trades', 0)} · PE {metrics.get('pe_trades', 0)} · "
        f"OI blocked CE {result.blocked_ce} / PE {result.blocked_pe}"
    )
    first, second = split_metrics(result.trades)
    print(
        f"First half: {first['trades']} trades, {first['total_r']:+.2f}R, "
        f"expectancy {first['expectancy_r']:+.3f}R"
    )
    print(
        f"Second half: {second['trades']} trades, {second['total_r']:+.2f}R, "
        f"expectancy {second['expectancy_r']:+.3f}R"
    )
    if result.trades:
        print(f"\nLast 5 trades ({TRADES_PATH.name} has all rows):")
        for trade in result.trades[-5:]:
            print(
                f"  {trade.side:2s} {trade.entry_time.strftime('%Y-%m-%d %H:%M')} "
                f"level {trade.level:,.2f} entry {trade.entry:,.2f} "
                f"exit {trade.exit:,.2f} ({trade.reason:10s}) R {trade.r_multiple:+.2f}"
            )
    print(f"\nSaved: {TRADES_PATH}")
    print(f"Saved: {SUMMARY_PATH}")


def run_grid(frame: pd.DataFrame, base_args) -> None:
    records = []
    variants = [(rr, wait) for rr in (1.5, 2.0, 2.5) for wait in (1, 2)]
    print(f"\nRunning {len(variants)}-config robustness grid…")
    for rr, wait in variants:
        args = argparse.Namespace(**vars(base_args))
        args.rr = rr
        args.wait = wait
        cfg = build_config(args)
        result = run_nifty_three_phase(frame, cfg)
        metrics = result.metrics
        first, second = split_metrics(result.trades)
        records.append(
            {
                "target_r": rr,
                "max_wait": wait,
                "trades": metrics["trades"],
                "win_rate_pct": metrics["win_rate_pct"],
                "total_r": metrics["total_r"],
                "expectancy_r": metrics["expectancy_r"],
                "profit_factor": metrics["profit_factor"],
                "max_drawdown_r": metrics["max_drawdown_r"],
                "first_half_r": first["total_r"],
                "second_half_r": second["total_r"],
            }
        )
        print(
            f"  RR {rr:.1f} · wait {wait}: {metrics['trades']:>3} trades · "
            f"win {metrics['win_rate_pct']:5.1f}% · total {metrics['total_r']:+8.2f}R · "
            f"expectancy {metrics['expectancy_r']:+.3f}R"
        )
    frame_out = pd.DataFrame(records)
    GRID_PATH.parent.mkdir(parents=True, exist_ok=True)
    frame_out.to_csv(GRID_PATH, index=False)
    print(f"\nSaved: {GRID_PATH}")
    print(frame_out.to_string(index=False))


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=400, help="Calendar days to fetch (default 400)")
    parser.add_argument("--from", dest="from_date", type=date.fromisoformat, default=None)
    parser.add_argument("--to", type=date.fromisoformat, default=None)
    parser.add_argument("--no-cache", action="store_true", help="Force a fresh Upstox fetch")
    parser.add_argument("--synthetic", action="store_true", help="Offline deterministic candles")
    parser.add_argument("--synthetic-days", type=int, default=90)
    parser.add_argument("--rr", type=float, default=1.5, help="Target R multiple")
    parser.add_argument("--wait", type=int, default=1, help="Max bars pullback → trigger")
    parser.add_argument(
        "--cooldown",
        type=int,
        default=5,
        help="Bars a level waits after its own trigger (per level)",
    )
    parser.add_argument("--max-wait-pb", type=int, default=6)
    parser.add_argument("--min-gap", type=float, default=100.0)
    parser.add_argument("--merge-tol", type=float, default=30.0)
    parser.add_argument("--macro-depth", type=int, default=5)
    parser.add_argument("--daily-depth", type=int, default=4)
    parser.add_argument("--micro-depth", type=int, default=4)
    parser.add_argument("--pins", type=str, default="")
    parser.add_argument("--oi-ladder", type=str, default="", help="Static ladder stress-test only")
    parser.add_argument("--oi-threshold", type=float, default=7.0)
    parser.add_argument(
        "--oi-band",
        type=float,
        default=100.0,
        help="Deprecated; Phase 3 now resolves the nearest strike from oi_strike_step",
    )
    parser.add_argument("--oi-offset", type=int, default=0)
    parser.add_argument("--grid", action="store_true", help="Run the RR × wait robustness grid")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    frame = load_candles(args)
    if args.oi_ladder:
        print(
            "⚠ Static OI ladder supplied: this is a stress-test of the gate over "
            "history, NOT a valid historical OI backtest."
        )
    cfg = build_config(args)
    result = run_nifty_three_phase(frame, cfg)
    save_outputs(result, cfg, frame)
    print_report(result, cfg, frame)
    if args.grid:
        run_grid(frame, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
