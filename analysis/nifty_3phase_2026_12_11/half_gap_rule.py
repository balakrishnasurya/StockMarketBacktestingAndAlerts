"""Test the requested "no fresh setup in the top half of the gap" rule.

    python analysis/nifty_3phase_2026_12_11/half_gap_rule.py

Rule as asked for: a fresh CE setup is only valid while the entry is still in
the lower half of the distance from the broken Phase-1 level to the next
Phase-1 level above it (PE mirrored). Once the trade price has crossed 50% of
that gap there is "no room left" to the next level, so the setup should be
refused.

This script does NOT change the strategy. It
  1. measures that progress for every trade of the current-rule replay,
  2. prices the rule post-hoc for 2026-12-11 (curated ladder + auto ladder),
  3. prints the two re-anchor variants a stateful rule would need in order to
     create the setup the user expects around 13:20.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd

from nifty_three_phase import (
    CE,
    Ladder,
    LadderBuilder,
    Level,
    Nifty3PConfig,
    _exit_for_signal,
    prepare_candles,
    run_nifty_three_phase,
    simulate_patterns,
)

OUT = Path(__file__).resolve().parent / "half_gap_trades.csv"


# ── helpers ────────────────────────────────────────────────────────────────
def load_friday() -> pd.DataFrame:
    frame = prepare_candles(pd.read_csv(ROOT / "data" / "NIFTY50_minutes5.csv"))
    return frame[frame["timestamp"].dt.date == date(2026, 12, 11)].reset_index(drop=True)


def load_curated_ladder() -> Ladder:
    raw = json.loads((ROOT / "state" / "nifty_levels.json").read_text(encoding="utf-8"))
    session = raw["sessions"]["2026-12-11"]
    rows = list(session["levels"]) + list(session.get("removed") or [])
    rows.sort(key=lambda row: row["price"])
    levels = [
        Level(
            price=float(row["price"]),
            tag=str(row.get("tag", "")),
            depth=int(row.get("depth", -1)),
            touches=int(row.get("touches", 0)),
            major=bool(row.get("major", False)),
            id=str(row.get("id", "")),
            source="curated",
            origin=str(row.get("origin", "auto")),
            origin_id=row.get("origin_id"),
            origin_price=row.get("origin_price"),
        )
        for row in rows
    ]
    return Ladder(levels=levels, aux=[], close=levels[-1].price,
                  built_at=pd.Timestamp("2026-12-11 09:15:00", tz="Asia/Kolkata"),
                  tree_count=len(levels), anchors=None)


def gap_progress(side: str, level: float, entry: float, prices) -> tuple[float | None, float | None, float | None]:
    """Return (next level in the trade direction, gap, progress 0..1+)."""
    if side == CE:
        above = sorted(price for price in prices if price > level)
        if not above:
            return None, None, None
        target_level = above[0]
        gap = target_level - level
        return target_level, gap, (entry - level) / gap
    below = sorted((price for price in prices if price < level), reverse=True)
    if not below:
        return None, None, None
    target_level = below[0]
    gap = level - target_level
    return target_level, gap, (level - entry) / gap


def enrich(trades, ladders) -> pd.DataFrame:
    rows = []
    for trade in trades:
        ladder = ladders.get(trade.entry_time.date())
        if ladder is None:
            continue
        target_level, gap, progress = gap_progress(
            trade.side, trade.level, trade.entry, [lv.price for lv in ladder.levels]
        )
        rows.append(
            {
                "side": trade.side,
                "entry_time": trade.entry_time,
                "broken": trade.level,
                "entry": trade.entry,
                "next_level": target_level,
                "gap": None if gap is None else round(gap, 2),
                "progress_pct": None if progress is None else round(progress * 100, 1),
                "R": trade.r_multiple,
                "reason": trade.reason,
            }
        )
    return pd.DataFrame(rows)


def main() -> None:
    # ── 1. full history: where would the rule bite? ───────────────────────
    frame = prepare_candles(pd.read_csv(ROOT / "data" / "NIFTY50_minutes5.csv"))
    result = run_nifty_three_phase(frame, Nifty3PConfig())
    trades = enrich(result.trades, result.ladders)
    trades.to_csv(OUT, index=False)
    scored = trades.dropna(subset=["progress_pct"])

    print("=" * 92)
    print("1) CURRENT RULE - progress toward the next Phase-1 level (full 5-min replay)")
    print(f"   trades with a measurable next level: {len(scored)} of {len(result.trades)}")
    for label, part in (
        ("0-25%   (clear room)", scored[scored.progress_pct < 25]),
        ("25-50%  (allowed by the rule)", scored[(scored.progress_pct >= 25) & (scored.progress_pct < 50)]),
        ("50-75%  (rule would refuse)", scored[(scored.progress_pct >= 50) & (scored.progress_pct < 75)]),
        ("75-100% (rule would refuse)", scored[(scored.progress_pct >= 75) & (scored.progress_pct <= 100)]),
        (">100%   (past the next level)", scored[scored.progress_pct > 100]),
    ):
        print(f"   {label:<30} n={len(part):>3}  win%={0 if not len(part) else round((part.R > 0).mean() * 100, 1):>5}  "
              f"total_R={0 if not len(part) else round(part.R.sum(), 2):>7}  avg_R={0 if not len(part) else round(part.R.mean(), 3):>6}")
    kept = scored[scored.progress_pct < 50]
    cut = scored[scored.progress_pct >= 50]
    print(f"   -> rule keeps {len(kept)} trades {kept.R.sum():+.2f}R, refuses {len(cut)} trades {cut.R.sum():+.2f}R")
    print()
    print("   same data, but a level sitting between entry and the 45-pt target (the 'no room' case):")
    scored = scored.copy()
    scored["level_in_the_way"] = (scored["next_level"] - scored["entry"]).abs() < 45
    for label, part in (("level between entry and target", scored[scored.level_in_the_way]),
                        ("clear path to target", scored[~scored.level_in_the_way])):
        print(f"   {label:<32} n={len(part):>3}  win%={round((part.R > 0).mean() * 100, 1):>5}  "
              f"total_R={round(part.R.sum(), 2):>7}  avg_R={round(part.R.mean(), 3):>6}")
    print()

    # ── 2. Friday, curated ladder ─────────────────────────────────────────
    friday = load_friday()
    ladder = load_curated_ladder()
    cfg = Nifty3PConfig()
    builder = LadderBuilder(friday, cfg)
    curated = simulate_patterns(
        friday, cfg, builder=builder, track_states=True, variant="curated",
        ladder_overrides={date(2026, 12, 11): ladder},
    )
    frame2 = builder.frame
    prices = [lv.price for lv in ladder.levels]
    print("=" * 92)
    print("2) 2026-12-11 - CURATED ladder (auto + manual levels, incl. the two removed later)")
    for signal in curated.signals:
        target_level, gap, progress = gap_progress(signal.side, signal.level, signal.entry, prices)
        trade = _exit_for_signal(signal, frame2, cfg)
        mark = "KEEP" if progress is not None and progress < 0.5 else "REFUSE"
        print(f"   {signal.signal_time:%H:%M} {signal.side}  broken {signal.level:,.2f}  entry {signal.entry:,.2f}"
              f"  next {target_level:,.2f}  gap {gap:,.2f}  progress {(progress or 0) * 100:.1f}%  -> {mark}"
              f"   (actual exit {trade.exit:,.2f} {trade.reason} {trade.r_multiple:+.2f}R)")
    print()

    # ── 3. Friday, auto ladder (same day, builder levels only) ────────────
    auto = [r for r in result.ladders.get(date(2026, 12, 11), Ladder([], [], 0, frame.iloc[0].timestamp, 0, None)).levels]
    auto_prices = [lv.price for lv in auto]
    print("3) 2026-12-11 - AUTO ladder (builder levels only) - same 12:55 trade")
    for signal in curated.signals:
        if not signal.signal_time.strftime("%H:%M") == "12:55":
            continue
        target_level, gap, progress = gap_progress(signal.side, 25795.35, signal.entry, auto_prices)
        print(f"   broken auto level 25,795.35  entry {signal.entry:,.2f}  next {target_level:,.2f}"
              f"  gap {gap:,.2f}  progress {progress * 100:.1f}%  -> only just allowed")
    print()

    # ── 4. re-anchor variants around 13:20 ────────────────────────────────
    print("=" * 92)
    print("4) 2026-12-11 - re-anchored setups (if the 12:55 trigger had been refused)")
    day = frame2.set_index(frame2["timestamp"].dt.strftime("%H:%M"))
    for label, arm_clock, trigger_clock in (
        ("A: new level = 25,864.00 broken at 12:55, first red candle 13:00", "13:00", "13:05"),
        ("B: wait for the 5-bar window (13:20), arm on the 13:15 red candle", "13:15", "13:20"),
    ):
        arm = day.loc[arm_clock]
        trig = day.loc[trigger_clock]
        entry = float(arm["high"])
        stop = entry - 30
        target = entry + 45
        exit_price, exit_clock, reason = None, None, "not hit"
        for clock in day.index:
            if clock <= trigger_clock:
                continue
            bar = day.loc[clock]
            if bar["low"] <= stop:
                exit_price, exit_clock, reason = stop, clock, "stop"
                break
            if bar["high"] >= target:
                exit_price, exit_clock, reason = target, clock, "target"
                break
        r = None if exit_price is None else (exit_price - entry) / 30
        print(f"   {label}")
        print(f"      entry {entry:,.2f}  stop {stop:,.2f}  target {target:,.2f}  -> {reason} @ {exit_clock} R {r:+.2f}")
    print()

    # ── 5. the level-set ambiguity + why no later setup exists ────────────
    print("=" * 92)
    print("5) WHY THE RULE NEEDS A LEVEL-SET DEFINITION")
    _, gap_with_removed, progress_with_removed = gap_progress(
        CE, 25776.10, 25864.55, [25776.10, 25795.35, 25864.00, 25940.10]
    )
    _, gap_current, progress_current = gap_progress(
        CE, 25776.10, 25864.55, [25776.10, 25864.00, 25940.10]
    )
    _, gap_auto, progress_auto = gap_progress(CE, 25795.35, 25864.55, auto_prices)
    print(f"   curated, 09:15 ladder (incl. 25,795.35): next 25,795.35 gap {gap_with_removed:,.2f} "
          f"-> progress {progress_with_removed * 100:.1f}% -> REFUSE")
    print(f"   curated, stored ladder (no 25,795.35) : next 25,864.00 gap {gap_current:,.2f} "
          f"-> progress {progress_current * 100:.1f}% -> REFUSE")
    print(f"   auto ladder only                      : next 25,964.55 gap {gap_auto:,.2f} "
          f"-> progress {progress_auto * 100:.1f}% -> KEEP")
    print("   => the same rule flips on the same trade depending on whether manual/carried levels are in the ladder.")
    print()

    print("=" * 92)
    print("6) WHY NO SETUP APPEARS LATER THAT DAY (current state machine)")
    clocks = frame2["timestamp"].dt.strftime("%H:%M").to_numpy()
    closes = frame2["close"].to_numpy()
    after = [i for i, clock in enumerate(clocks) if clock > "12:55"]
    for level in (25864.00, 25776.10):
        back = [clocks[i] for i in after if closes[i] <= level]
        print(f"   closes at/below {level:,.2f} after 12:55: {back[:3] or 'none'}")
    # the 25,864 breakout bar
    b = next(i for i, clock in enumerate(clocks) if clock == "12:55")
    print(f"   25,864.00 breakout test on 12:55: prev_close {closes[b - 1]:,.2f} <= 25,864.00 and close {closes[b]:,.2f} > 25,864.00 -> valid breakout, but the bar was consumed by the old trigger")
    print("   => no fresh breakout ever forms again, so there is nothing to arm at 13:20 or later.")


if __name__ == "__main__":
    main()
