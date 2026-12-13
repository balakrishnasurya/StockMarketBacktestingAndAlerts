"""Full-history evidence: does buying near a Phase-1 level / far past the broken
level actually hurt?

    python analysis/nifty_3phase_2026_12_11/history_chase.py

Runs the production Phase 1+2+exit replay over data/NIFTY50_minutes5.csv
(current-rule defaults) and splits the CE trades by

  chase      = entry - broken Phase-1 level  (how far past the level we bought)
  dist_level = distance from the entry to the nearest Phase-1 level of that
               session's auto ladder

then prices a hypothetical "skip entries within D pts of a level" filter and a
"cap the chase" filter. Skipping is measured post-hoc on trade R only: a skipped
trigger also leaves no per-level cooldown, which this table does not model.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd

from nifty_three_phase import CE, Nifty3PConfig, prepare_candles, run_nifty_three_phase

OUT = Path(__file__).resolve().parent / "history_trades.csv"


def enrich(trades, ladders) -> pd.DataFrame:
    rows = []
    for trade in trades:
        ladder = ladders.get(trade.entry_time.date())
        levels = [level.price for level in ladder.levels] if ladder else []
        above = sorted(price for price in levels if price > trade.entry)
        below = sorted((price for price in levels if price < trade.entry), reverse=True)
        nearest = min(levels, key=lambda price: abs(price - trade.entry)) if levels else None
        rows.append(
            {
                "side": trade.side,
                "entry_time": trade.entry_time,
                "level": trade.level,
                "entry": trade.entry,
                "chase": (trade.entry - trade.level) if trade.side == CE else (trade.level - trade.entry),
                "dist_level": abs(trade.entry - nearest) if nearest is not None else None,
                "next_above_dist": (above[0] - trade.entry) if above else None,
                "next_below_dist": (trade.entry - below[0]) if below else None,
                "reason": trade.reason,
                "R": trade.r_multiple,
                "MFE": trade.mfe_points,
                "MAE": trade.mae_points,
            }
        )
    return pd.DataFrame(rows)


def buckets(df: pd.DataFrame, column: str, edges: list[float], labels: list[str]) -> pd.DataFrame:
    out = []
    for label, low, high in zip(labels, edges[:-1], edges[1:]):
        part = df[(df[column] >= low) & (df[column] < high)]
        if part.empty:
            continue
        out.append(
            {
                "bucket": label,
                "n": len(part),
                "win%": round((part["R"] > 0).mean() * 100, 1),
                "total_R": round(part["R"].sum(), 2),
                "avg_R": round(part["R"].mean(), 3),
                "avg_MAE": round(part["MAE"].mean(), 1),
            }
        )
    return pd.DataFrame(out)


def skip_filter(df: pd.DataFrame, column: str, threshold: float) -> dict:
    kept = df[df[column] > threshold]
    skipped = df[df[column] <= threshold]
    return {
        "filter": f"skip {column} <= {threshold:g}",
        "kept_n": len(kept),
        "skipped_n": len(skipped),
        "kept_total_R": round(kept["R"].sum(), 2),
        "skipped_total_R": round(skipped["R"].sum(), 2),
        "kept_avg_R": round(kept["R"].mean(), 3) if len(kept) else 0.0,
        "kept_win%": round((kept["R"] > 0).mean() * 100, 1) if len(kept) else 0.0,
    }


def main() -> None:
    frame = prepare_candles(pd.read_csv(ROOT / "data" / "NIFTY50_minutes5.csv"))
    print(f"Bars {len(frame):,}  sessions {frame['timestamp'].dt.date.nunique()}")
    result = run_nifty_three_phase(frame, Nifty3PConfig())
    print("Baseline (current rule):", result.metrics)
    print()

    df = enrich(result.trades, result.ladders)
    df = df.dropna(subset=["dist_level", "chase"]).reset_index(drop=True)
    df.to_csv(OUT, index=False)
    ce = df[df.side == CE].copy()
    print(f"Enriched trades {len(df)} (CE {len(ce)}, PE {len(df) - len(ce)}); saved {OUT.name}")
    print()

    print("CE: distance from entry to the nearest Phase-1 level (auto ladder)")
    print(buckets(ce, "dist_level", [0, 2, 10, 25, 50, 1e6],
                  ["0-2 (entry ON a level)", "2-10", "10-25", "25-50", ">50"]).to_string(index=False))
    print()
    print("CE: chase = entry - broken level")
    print(buckets(ce, "chase", [-1e6, 10, 30, 60, 100, 1e6],
                  ["<10", "10-30", "30-60", "60-100", ">100"]).to_string(index=False))
    print()
    print("Hypothetical filters (post-hoc trade R):")
    rows = [skip_filter(ce, "dist_level", d) for d in (2, 5, 10, 20, 30)]
    rows += [skip_filter(ce, "chase", d) for d in (40, 60, 80, 100)]
    print(pd.DataFrame(rows).to_string(index=False))
    print()
    friday = df[df.entry_time.astype(str).str.startswith("2026-12-11")]
    print("2026-12-11 CE trades in the auto-ladder replay:")
    print(friday.to_string(index=False))


if __name__ == "__main__":
    main()
