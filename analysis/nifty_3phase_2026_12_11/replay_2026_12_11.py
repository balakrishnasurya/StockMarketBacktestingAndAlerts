"""Reproduce the 2026-12-11 (Friday) 12:55 CE trigger and test what-ifs.

Run from the repo root:

    python analysis/nifty_3phase_2026_12_11/replay_2026_12_11.py

What it does
------------
1. Rebuilds the **curated** Phase-1 ladder frozen in state/nifty_levels.json for
   2026-12-11 (auto + manual levels, including the two that were removed later,
   so the run matches setup trace CUR-2026-12-11-CE-1230-06-25776).
2. Replays production Phase 1 + Phase 2 (``simulate_patterns``) and applies the
   production fixed exit (``_exit_for_signal``).
3. Prints the bar-by-bar breakout -> arm -> trigger chain and the trade result.
4. Prices the "what if we refused entries near a level / far past the level"
   variants on that same session.
5. Replays the Phase-3 OI gate for the frozen Lab case with the RECORDED anchor
   (broken Phase-1 level) and the CURRENT anchor (Phase-2 entry price).

No network access, no order calls. Read-only against state/.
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
    simulate_patterns,
)

DAY = date(2026, 12, 11)
BREAK_LEVEL = 25776.10
NEXT_MANUAL_LEVEL = 25864.00
NEXT_AUTO_LEVEL = 25940.10


def load_friday() -> pd.DataFrame:
    frame = prepare_candles(pd.read_csv(ROOT / "data" / "NIFTY50_minutes5.csv"))
    return frame[frame["timestamp"].dt.date == DAY].reset_index(drop=True)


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
            locked=bool(row.get("locked", False)),
            note=str(row.get("note", "")),
        )
        for row in rows
    ]
    return Ladder(
        levels=levels,
        aux=[],
        close=levels[-1].price,
        built_at=pd.Timestamp("2026-12-11 09:15:00", tz="Asia/Kolkata"),
        tree_count=len(levels),
        anchors=None,
    )


def phase2() -> None:
    frame = load_friday()
    ladder = load_curated_ladder()
    cfg = Nifty3PConfig()  # production defaults
    builder = LadderBuilder(frame, cfg)
    result = simulate_patterns(
        frame, cfg, builder=builder, track_states=True, variant="curated",
        ladder_overrides={DAY: ladder},
    )
    frame = builder.frame
    print("=" * 90)
    print("PHASE 1 — curated ladder around the trigger")
    for lv in ladder.levels:
        if 25_600 <= lv.price <= 26_100:
            print(f"  {lv.price:>10,.2f}  {lv.tag:<4} depth {lv.depth:<3} touches {lv.touches:<3} origin {lv.origin}")
    print()
    print("=" * 90)
    print("PHASE 2 — bar chain (production rule)")
    for st in result.states:
        clock = st.time.strftime("%H:%M")
        if not ("12:15" <= clock <= "13:05"):
            continue
        bar = frame.iloc[st.idx]
        kinds = [event["kind"] for event in st.ce_events] or [""]
        print(
            f"  {clock}  O {bar['open']:>9,.2f} H {bar['high']:>9,.2f} L {bar['low']:>9,.2f} C {bar['close']:>9,.2f}"
            f"  ce_state={st.ce_state}  pb_high={st.ce_pb_high}  {kinds}"
        )
        for event in st.ce_events:
            print(f"          {event}")
    print()
    print("=" * 90)
    print("TRADE — production fixed exit")
    for signal in result.signals:
        if signal.side != CE:
            continue
        trade = _exit_for_signal(signal, frame, cfg)
        nearest_below = max((lv.price for lv in ladder.levels if lv.price < signal.entry), default=None)
        nearest_above = min((lv.price for lv in ladder.levels if lv.price > signal.entry), default=None)
        print(
            f"  {signal.signal_time:%H:%M}  level {signal.level:,.2f} -> entry {signal.entry:,.2f} "
            f"(chase {signal.entry - signal.level:+.2f})  stop {signal.stop:,.2f}  target {signal.target:,.2f}"
        )
        if nearest_below is not None:
            print(f"    nearest level below entry: {nearest_below:,.2f}  ({signal.entry - nearest_below:+.2f} pts)")
        if nearest_above is not None:
            print(f"    nearest level above entry: {nearest_above:,.2f}  ({nearest_above - signal.entry:+.2f} pts)")
        print(
            f"    exit {trade.exit:,.2f} @ {trade.exit_time:%H:%M}  reason={trade.reason}  "
            f"bars_held={trade.bars_held}  R={trade.r_multiple:+.2f}  MFE={trade.mfe_points:.2f}  MAE={trade.mae_points:.2f}"
        )
    print()
    print("=" * 90)
    print("WHAT-IFS for this one session (all arithmetic from the same bars)")
    trigger = frame[(frame["timestamp"].dt.strftime("%H:%M") == "12:55")].iloc[0]
    pullback = frame[(frame["timestamp"].dt.strftime("%H:%M") == "12:50")].iloc[0]
    entry = 25864.55
    trade_r = 1.5
    print(f"  current rule                                    : entry {entry:,.2f} -> target {entry + 45:,.2f} -> {trade_r:+.1f}R")
    print(f"  veto if entry within 10 pts of a level          : entry is 0.55 from 25,864.00 -> SKIPPED (0.0R)")
    print(f"  require pullback retest within 30 pts of level  : pullback low {pullback['low']:,.2f} is "
          f"{pullback['low'] - BREAK_LEVEL:.2f} pts above {BREAK_LEVEL:,.2f} -> never arms (0.0R)")
    print(f"  require trigger bar to CLOSE above 25,864.00    : 12:55 close {trigger['close']:,.2f} > 25,864.00 "
          f"-> same trade ({trade_r:+.1f}R)")
    print(f"  cap chase at 40 pts past the broken level       : chase {entry - BREAK_LEVEL:.2f} > 40 -> SKIPPED (0.0R)")
    print()


def phase3() -> None:
    from services import phase3_lab as lab

    print("=" * 90)
    print("PHASE 3 — frozen Lab case, recorded anchor vs current anchor")
    data = json.loads((ROOT / "state" / "phase3_lab.json").read_text(encoding="utf-8"))
    case = data["cases"][lab.CASE_REAL_ID]
    anchors = case["anchors"]
    print(f"  case {lab.CASE_REAL_ID} ({lab.p3_test_case_name(lab.CASE_REAL_ID, data)})")
    print(f"  broken Phase-1 level {anchors['level']:,.2f}   Phase-2 entry {anchors['entry']:,.2f}")
    for anchor_key in (lab.ANCHOR_BROKEN, lab.ANCHOR_ENTRY):
        evaluation = lab._evaluate_anchor(case, anchor_key, lab.VIEW_BAR_CLOSE)
        gate = evaluation.get("gate") or {}
        print(
            f"  anchor {anchor_key:<12} -> strike {evaluation.get('target_strike')}  "
            f"available={evaluation.get('available')}  passed={gate.get('passed')}  "
            f"ref={gate.get('ref_strike')}  diff={gate.get('diff')}  reason={gate.get('reason')!r}"
        )
    synthetic = data["cases"][lab.CASE_SYNTH_ID]
    print(f"  synthetic practice ladder ({lab.CASE_SYNTH_ID}, threshold 12.00L):")
    for anchor_key in (lab.ANCHOR_BROKEN, lab.ANCHOR_ENTRY):
        evaluation = lab._evaluate_anchor(synthetic, anchor_key, lab.VIEW_BAR_CLOSE)
        gate = evaluation.get("gate") or {}
        print(
            f"    anchor {anchor_key:<12} -> strike {evaluation.get('target_strike')}  "
            f"passed={gate.get('passed')}  diff={gate.get('diff')}  reason={gate.get('reason')!r}"
        )


if __name__ == "__main__":
    phase2()
    phase3()
