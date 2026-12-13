"""Replay the CURATED (live-desk) track for every stored level session.

    python analysis/nifty_3phase_2026_12_11/curated_track.py

The live desk / setup-trace archive uses curated Phase-1 levels from
state/nifty_levels.json (auto + manual). This replays each stored session with
the production rule and measures how close the entry sits to a Phase-1 level.

Caveat: the stored ladder is the end-of-session state; levels the user deleted
during the day are not re-added, so this is a close but not exact live replay.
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

OUT = Path(__file__).resolve().parent / "curated_trades.csv"


def load_ladders() -> dict[date, Ladder]:
    raw = json.loads((ROOT / "state" / "nifty_levels.json").read_text(encoding="utf-8"))
    overrides: dict[date, Ladder] = {}
    for session_day, session in raw["sessions"].items():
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
            for row in session.get("levels") or []
        ]
        if not levels:
            continue
        day = date.fromisoformat(session_day)
        overrides[day] = Ladder(
            levels=sorted(levels, key=lambda level: level.price),
            aux=[],
            close=levels[-1].price,
            built_at=pd.Timestamp(f"{session_day} 09:15:00", tz="Asia/Kolkata"),
            tree_count=len(levels),
            anchors=None,
        )
    return overrides


def main() -> None:
    frame = prepare_candles(pd.read_csv(ROOT / "data" / "NIFTY50_minutes5.csv"))
    overrides = load_ladders()
    frame = frame[frame["timestamp"].dt.date.isin(overrides)].reset_index(drop=True)
    cfg = Nifty3PConfig()
    builder = LadderBuilder(frame, cfg)
    result = simulate_patterns(frame, cfg, builder=builder, variant="curated", ladder_overrides=overrides)
    frame = builder.frame

    rows = []
    for signal in result.signals:
        levels = [level.price for level in overrides[signal.signal_time.date()].levels]
        nearest = min(levels, key=lambda price: abs(price - signal.entry))
        above = sorted(price for price in levels if price > signal.entry)
        trade = _exit_for_signal(signal, frame, cfg)
        rows.append(
            {
                "date": signal.signal_time.strftime("%Y-%m-%d"),
                "time": signal.signal_time.strftime("%H:%M"),
                "side": signal.side,
                "broken": signal.level,
                "entry": signal.entry,
                "chase": round((signal.entry - signal.level) if signal.side == CE else (signal.level - signal.entry), 2),
                "nearest_level": nearest,
                "dist_level": round(abs(signal.entry - nearest), 2),
                "next_above": above[0] if above else None,
                "next_above_dist": round(above[0] - signal.entry, 2) if above else None,
                "exit": trade.exit,
                "reason": trade.reason,
                "R": round(trade.r_multiple, 2),
                "MFE": round(trade.mfe_points, 1),
                "MAE": round(trade.mae_points, 1),
            }
        )
    table = pd.DataFrame(rows)
    print(f"Curated sessions {len(overrides)}  bars {len(frame):,}  signals {len(table)}")
    print(table.to_string(index=False))
    print()
    near = table[table.dist_level <= 10]
    print(f"entries within 10 pts of a Phase-1 level: n={len(near)}  total R {near['R'].sum():+.2f}")
    print(f"entries farther than 10 pts:              n={len(table) - len(near)}  total R {table['R'].sum() - near['R'].sum():+.2f}")
    table.to_csv(OUT, index=False)
    print(f"saved {OUT.name}")


if __name__ == "__main__":
    main()
