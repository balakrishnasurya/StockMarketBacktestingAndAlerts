"""Does the 50% gap rule merely remove trades, or does it create replacements?

    python analysis/nifty_3phase_2026_12_11/half_gap_rule_replacement.py

Two separate changes are measured against the current-rule replay:

  RULE 1 (50% gap)   refuse a trigger when the entry is above 50% of the gap
                     from the broken Phase-1 level to the next Phase-1 level.
  RULE 2 (re-anchor) after a refusal, adopt the highest level the refused bar
                     closed above as the new broken level, then run the normal
                     pullback -> trigger logic on that level.

The re-anchor is simulated post-hoc (shadow) from the same bars: it does not
feed back into the state machine, so it is an estimate of "replacement
opportunities", not an exact variant replay. Exits use the production fixed
plan (30-pt stop, 45-pt target, stop-first, 15:15 square-off).
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd

from nifty_three_phase import CE, Nifty3PConfig, prepare_candles, run_nifty_three_phase

MAX_WAIT_PB = 6
STOP_PTS = 30.0
RR = 1.5
SQUARE_OFF = "15:15"


def gap_progress(side: str, level: float, entry: float, prices) -> float | None:
    if side == CE:
        above = sorted(price for price in prices if price > level)
        if not above:
            return None
        gap = above[0] - level
        return (entry - level) / gap if gap > 0 else None
    below = sorted((price for price in prices if price < level), reverse=True)
    if not below:
        return None
    gap = level - below[0]
    return (level - entry) / gap if gap > 0 else None


def simulate_exit(side, entry, frame, start_idx) -> tuple[float, str]:
    entry_date = frame["timestamp"].iloc[start_idx].date()
    stop = entry - STOP_PTS if side == CE else entry + STOP_PTS
    target = entry + STOP_PTS * RR if side == CE else entry - STOP_PTS * RR
    for j in range(start_idx + 1, len(frame)):
        bar = frame.iloc[j]
        if bar["timestamp"].date() != entry_date or bar["timestamp"].strftime("%H:%M") >= SQUARE_OFF:
            close = float(frame["close"].iloc[j - 1])
            gross = (close - entry) if side == CE else (entry - close)
            return gross / STOP_PTS, "square_off"
        if side == CE:
            if bar["low"] <= stop:
                return (stop - entry) / STOP_PTS, "stop"
            if bar["high"] >= target:
                return (target - entry) / STOP_PTS, "target"
        else:
            if bar["high"] >= stop:
                return (entry - stop) / STOP_PTS, "stop"
            if bar["low"] <= target:
                return (entry - target) / STOP_PTS, "target"
    return 0.0, "no_exit"


def reanchor_setup(side, frame, signal_idx, prices) -> dict | None:
    """Shadow re-anchor: highest level the refused bar closed beyond -> new setup."""
    bar = frame.iloc[signal_idx]
    close = float(bar["close"])
    prev_close = float(frame["close"].iloc[signal_idx - 1]) if signal_idx > 0 else float("nan")
    if side == CE:
        candidates = [p for p in prices if prev_close <= p < close]
        if not candidates:
            return None
        level = max(candidates)
        above = sorted(p for p in prices if p > level)
        if above:
            gap = above[0] - level
            if gap <= 0:
                return None
            if (close - level) / gap > 0.5:  # Rule 1 also applies to the replacement
                return None
    else:
        candidates = [p for p in prices if prev_close >= p > close]
        if not candidates:
            return None
        level = min(candidates)
        below = sorted((p for p in prices if p < level), reverse=True)
        if below:
            gap = level - below[0]
            if gap <= 0:
                return None
            if (level - close) / gap > 0.5:
                return None
    day = frame["timestamp"].iloc[signal_idx].date()
    session_end = frame["timestamp"].iloc[signal_idx].strftime("%H:%M")

    pb_idx = None
    for j in range(signal_idx + 1, min(signal_idx + 1 + MAX_WAIT_PB, len(frame))):
        b = frame.iloc[j]
        if b["timestamp"].date() != day:
            break
        if side == CE:
            if b["close"] < b["open"] and b["close"] >= level:
                pb_idx = j
                break
        else:
            if b["close"] > b["open"] and b["close"] <= level:
                pb_idx = j
                break
    if pb_idx is None:
        return None
    pb = frame.iloc[pb_idx]
    trigger_level = float(pb["high"]) if side == CE else float(pb["low"])

    for k in range(pb_idx + 1, len(frame)):
        b = frame.iloc[k]
        if b["timestamp"].date() != day or b["timestamp"].strftime("%H:%M") >= SQUARE_OFF:
            return None
        if side == CE:
            if b["high"] > trigger_level and b["close"] > b["open"]:
                r, reason = simulate_exit(side, trigger_level, frame, k)
                return {"level": level, "arm": frame["timestamp"].iloc[pb_idx].strftime("%H:%M"),
                        "trigger": b["timestamp"].strftime("%H:%M"), "entry": trigger_level,
                        "R": round(r, 2), "reason": reason}
        else:
            if b["low"] < trigger_level and b["close"] < b["open"]:
                r, reason = simulate_exit(side, trigger_level, frame, k)
                return {"level": level, "arm": frame["timestamp"].iloc[pb_idx].strftime("%H:%M"),
                        "trigger": b["timestamp"].strftime("%H:%M"), "entry": trigger_level,
                        "R": round(r, 2), "reason": reason}
    return None


def main() -> None:
    frame = prepare_candles(pd.read_csv(ROOT / "data" / "NIFTY50_minutes5.csv"))
    result = run_nifty_three_phase(frame, Nifty3PConfig())
    frame = prepare_candles(frame)

    refused, kept = [], []
    for signal in result.signals:
        ladder = result.ladders.get(signal.signal_time.date())
        if ladder is None:
            continue
        prices = [level.price for level in ladder.levels]
        progress = gap_progress(signal.side, signal.level, signal.entry, prices)
        if progress is None:
            continue
        trade = next(t for t in result.trades if t.signal_idx == signal.signal_idx)
        (refused if progress >= 0.5 else kept).append((signal, progress, trade, prices))

    kept_r = sum(trade.r_multiple for _, _, trade, _ in kept)
    refused_r = sum(trade.r_multiple for _, _, trade, _ in refused)
    print(f"keep (<50%): {len(kept)} trades, {kept_r:+.2f}R")
    print(f"refuse (+50%): {len(refused)} trades, {refused_r:+.2f}R")
    print()

    replacements = []
    no_breakout = no_pullback = no_trigger = 0
    for signal, progress, trade, prices in refused:
        setup = reanchor_setup(signal.side, frame, signal.signal_idx, prices)
        if setup is None:
            # classify why (rough): can a fresh breakout even exist?
            bar = frame.iloc[signal.signal_idx]
            prev_close = float(frame["close"].iloc[signal.signal_idx - 1])
            if signal.side == CE:
                exists = any(prev_close <= p < bar["close"] for p in prices)
            else:
                exists = any(prev_close >= p > bar["close"] for p in prices)
            if not exists:
                no_breakout += 1
            else:
                no_pullback += 1
            continue
        replacements.append(setup)

    print(f"refused setups that get a re-anchored replacement: {len(replacements)} of {len(refused)}")
    print(f"  no level to re-anchor on (price already far past) : {no_breakout}")
    print(f"  re-anchor existed but no valid pullback/trigger/session end : {no_pullback}")
    if replacements:
        repl = pd.DataFrame(replacements)
        print(f"  replacement trades: {len(repl)}  total R {repl['R'].sum():+.2f}  avg R {repl['R'].mean():+.3f}  "
              f"win% {round((repl['R'] > 0).mean() * 100, 1)}")
        print(replacements[:5])
    print()
    print("Net effect of '50% rule + re-anchor' on this sample:")
    print(f"  refused trades removed: {refused_r:+.2f}R")
    print(f"  replacement trades   : {sum(r['R'] for r in replacements):+.2f}R")
    print(f"  => change vs current rule: {sum(r['R'] for r in replacements) - refused_r:+.2f}R")


if __name__ == "__main__":
    main()
