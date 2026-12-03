"""
run_nifty_research.py — layer-6 checks for the NIFTY 3-Phase replay.
====================================================================

Produces:

* 60/40 in-sample / out-of-sample metrics
* bootstrap confidence interval for total R and expectancy
* walk-forward selection across a small configuration set
* cost sensitivity (0/1/2/3 points per side)

Examples
--------
    python run_nifty_research.py --days 400
    python run_nifty_research.py --days 400 --walk-forward
    python run_nifty_research.py --synthetic --synthetic-days 120

Outputs ``results/NIFTY50_3phase_research.json``. Research only.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, replace
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from config import RESULTS_DIR
from nifty_research import (
    cost_sensitivity,
    research_summary,
    walk_forward_from_trades,
)
from nifty_three_phase import (
    OI_MODE_OFF,
    Nifty3PConfig,
    run_nifty_three_phase,
)
from run_nifty_backtest import load_candles

OUT_PATH = RESULTS_DIR / "NIFTY50_3phase_research.json"


def _sanitize(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _sanitize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    return value


def _print_metrics(label: str, metrics: dict) -> None:
    print(
        f"{label:<18} {metrics['trades']:>3} trades · "
        f"win {metrics['win_rate_pct']:5.1f}% · "
        f"total {metrics['total_r']:+7.2f}R · "
        f"expectancy {metrics['expectancy_r']:+.3f}R · "
        f"PF {metrics['profit_factor']}"
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=400)
    parser.add_argument("--from", dest="from_date", type=date.fromisoformat, default=None)
    parser.add_argument("--to", type=date.fromisoformat, default=None)
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--synthetic", action="store_true")
    parser.add_argument("--synthetic-days", type=int, default=120)
    parser.add_argument("--rr", type=float, default=1.5)
    parser.add_argument("--wait", type=int, default=1)
    parser.add_argument(
        "--cooldown",
        type=int,
        default=5,
        help="Bars a level waits after its own trigger (per level)",
    )
    parser.add_argument("--train-days", type=int, default=120)
    parser.add_argument("--test-days", type=int, default=30)
    parser.add_argument("--oos-fraction", type=float, default=0.6)
    parser.add_argument("--bootstrap", type=int, default=10_000)
    parser.add_argument("--costs", type=str, default="0,1,2,3")
    parser.add_argument("--walk-forward", action="store_true")
    parser.add_argument("--no-costs", action="store_true")
    args = parser.parse_args(argv)

    data_args = SimpleNamespace(
        synthetic=args.synthetic,
        synthetic_days=args.synthetic_days,
        to=args.to,
        from_date=args.from_date,
        days=args.days,
        no_cache=args.no_cache,
    )
    frame = load_candles(data_args)
    base_cfg = Nifty3PConfig(
        rr_target=float(args.rr),
        max_wait_trig=int(args.wait),
        cooldown_bars=int(args.cooldown),
        oi_mode=OI_MODE_OFF,
        entry_timing="Bar close",
        respect_build_window=False,
    )
    base = run_nifty_three_phase(frame, base_cfg)
    summary = research_summary(
        base,
        oos_fraction=float(args.oos_fraction),
        bootstrap_iterations=int(args.bootstrap),
    )

    print("\n" + "=" * 78)
    print("NIFTY 3-PHASE RESEARCH")
    print("=" * 78)
    print(f"Bars {base.bars:,} · sessions {len(base.ladders):,}")
    _print_metrics("Full sample", summary["full"])
    _print_metrics(f"IS {args.oos_fraction:.0%}", summary["in_sample"])
    _print_metrics(f"OOS {1 - args.oos_fraction:.0%}", summary["out_of_sample"])
    boot = summary["bootstrap"]
    print(
        f"\nBootstrap ({boot['n']} trades, {args.bootstrap:,} draws): "
        f"total R 90% CI [{boot['p_low_total']:+.2f}, {boot['p_high_total']:+.2f}] · "
        f"expectancy 90% CI [{boot['p_low_mean']:+.3f}, {boot['p_high_mean']:+.3f}] · "
        f"P(total R > 0) = {boot['prob_positive_total']:.1%}"
    )

    walk_forward_summary = None
    if args.walk_forward:
        variants = {
            "RR 1.5 · wait 1": base_cfg,
            "RR 2.0 · wait 1": replace(base_cfg, rr_target=2.0),
            "RR 2.5 · wait 1": replace(base_cfg, rr_target=2.5),
            "RR 1.5 · wait 2": replace(base_cfg, max_wait_trig=2),
        }
        trades_by_config = {}
        for name, config in variants.items():
            if name == "RR 1.5 · wait 1":
                trades_by_config[name] = list(base.trades)
            else:
                trades_by_config[name] = list(
                    run_nifty_three_phase(frame, config).trades
                )
        walk = walk_forward_from_trades(
            trades_by_config,
            train_days=int(args.train_days),
            test_days=int(args.test_days),
        )
        walk_forward_summary = {
            "train_days": int(args.train_days),
            "test_days": int(args.test_days),
            "folds": walk["folds"],
            "aggregate": walk["aggregate"],
        }
        print("\nWalk-forward:")
        if not walk["folds"]:
            print("  not enough history for the requested windows")
        for fold in walk["folds"]:
            print(
                f"  test {fold['test_start']} → {fold['test_end']} · "
                f"{fold['config']:<18} · train {fold['train_r']:+7.2f}R → "
                f"test {fold['test_r']:+7.2f}R ({fold['test_trades']} trades)"
            )
        _print_metrics("WF OOS", walk["aggregate"])

    cost_frame = None
    if not args.no_costs:
        costs = tuple(float(item) for item in str(args.costs).split(",") if item.strip())
        cost_frame = cost_sensitivity(frame, base_cfg, costs=costs)
        print("\nCost sensitivity (points per side):")
        print(cost_frame.to_string(index=False))

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "bars": base.bars,
        "sessions": len(base.ladders),
        "config": asdict(base_cfg),
        "summary": summary,
        "walk_forward": walk_forward_summary,
        "cost_sensitivity": (
            cost_frame.to_dict(orient="records") if cost_frame is not None else None
        ),
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        json.dumps(_sanitize(payload), indent=2, default=str), encoding="utf-8"
    )
    print(f"\nSaved: {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
