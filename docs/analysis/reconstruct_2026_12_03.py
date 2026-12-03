"""Forensic reconstruction of the 2026-12-03 NIFTY CE ARMED alert timing.

Goal: prove when each Phase-2 event became knowable, minute by minute, and
when the current (closed-bar-only) engine could alert vs. an intrabar preview.

Run from the repo root:
    venv\Scripts\python.exe docs\analysis\reconstruct_2026_12_03.py

The script fetches today's 1-minute intraday NIFTY candles (read-only), rebuilds
the 5-minute bars, and re-runs the real Phase-2 state machine once per minute:

* ``closed``  — only finished 5-minute bars (what the live desk does today),
* ``preview`` — finished bars + the *forming* 5-minute bar aggregated from the
  1-minute data up to that minute (what an intrabar early alert could see).
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from config import IST  # noqa: E402
from data_loader import fetch_intraday  # noqa: E402
from nifty_oi import NIFTY50_INSTRUMENT  # noqa: E402
from nifty_three_phase import OI_MODE_OFF, Nifty3PConfig, simulate_patterns  # noqa: E402
from services import nifty_desk, nifty_levels  # noqa: E402

SESSION = date(2026, 12, 3)
OUT_1M = ROOT / "docs" / "analysis" / "nifty50_1m_2026-12-03.csv"
DAY_START = pd.Timestamp(f"{SESSION} 09:15:00", tz=IST)
DAY_END = pd.Timestamp(f"{SESSION} 15:30:00", tz=IST)


def load_1m() -> pd.DataFrame:
    if OUT_1M.exists():
        frame = pd.read_csv(OUT_1M, parse_dates=["timestamp"])
    else:
        frame = fetch_intraday(NIFTY50_INSTRUMENT, "NIFTY50", "minutes", 1)
        if frame is None or frame.empty:
            raise SystemExit("No 1-minute candles returned (token/expiry?)")
        frame.to_csv(OUT_1M, index=False)
    return frame[frame["timestamp"].dt.date == SESSION].reset_index(drop=True)


def resample_5m(m1: pd.DataFrame) -> pd.DataFrame:
    frame = m1.copy()
    frame["bucket"] = frame["timestamp"].dt.floor("5min")
    return (
        frame.groupby("bucket")
        .agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
        )
        .reset_index()
        .rename(columns={"bucket": "timestamp"})
    )


def partial_bar(m1: pd.DataFrame, bucket: pd.Timestamp, upto: pd.Timestamp) -> pd.DataFrame | None:
    rows = m1[(m1["timestamp"] >= bucket) & (m1["timestamp"] <= upto)]
    if rows.empty:
        return None
    return pd.DataFrame(
        [
            {
                "timestamp": bucket,
                "open": float(rows["open"].iloc[0]),
                "high": float(rows["high"].max()),
                "low": float(rows["low"].min()),
                "close": float(rows["close"].iloc[-1]),
                "volume": float(rows["volume"].sum()),
            }
        ]
    )


CFG = Nifty3PConfig(
    oi_mode=OI_MODE_OFF,
    respect_build_window=False,
    entry_timing="Intrabar",
)


def run(frame: pd.DataFrame, ladder) -> tuple[dict, dict]:
    frame = frame.reset_index(drop=True)
    pattern = simulate_patterns(
        frame,
        CFG,
        track_states=True,
        variant="curated",
        ladder_overrides={SESSION: ladder},
    )
    state = pattern.states[-1] if pattern.states else None
    events: dict[str, list[dict]] = {"CE": [], "PE": []}
    if state is not None:
        for side, slot, bar_events in (
            ("CE", state.ce_event, getattr(state, "ce_events", ())),
            ("PE", state.pe_event, getattr(state, "pe_events", ())),
        ):
            lifecycles = tuple(bar_events or ()) or ((slot,) if slot else ())
            for event in lifecycles:
                if event:
                    events[side].append(
                        {
                            "kind": str(event.get("kind") or ""),
                            "level": event.get("level"),
                            "price": event.get("price"),
                        }
                    )
    return events, {
        "ce_state": None if state is None else state.ce_state,
        "pe_state": None if state is None else state.pe_state,
        "ce_level": None if state is None else state.ce_level,
        "ce_pb_high": None if state is None else state.ce_pb_high,
        "ce_pb_low": None if state is None else state.ce_pb_low,
        "pe_level": None if state is None else state.pe_level,
        "pe_pb_low": None if state is None else state.pe_pb_low,
        "pe_pb_high": None if state is None else state.pe_pb_high,
    }


def fmt(value, digits: int = 2) -> str:
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def crossings(m1: pd.DataFrame, level: float, *, after: str, above: bool) -> list[str]:
    """Minutes where the 1-minute close crosses ``level`` in the given direction."""
    rows = m1[m1["timestamp"].dt.strftime("%H:%M") >= after].reset_index(drop=True)
    out: list[str] = []
    prev = None
    for _, row in rows.iterrows():
        close = float(row["close"])
        if prev is not None:
            if above and prev <= level < close:
                out.append(row["timestamp"].strftime("%H:%M"))
            if not above and prev >= level > close:
                out.append(row["timestamp"].strftime("%H:%M"))
        prev = close
    return out


def main() -> None:
    m1 = load_1m()
    bars5 = resample_5m(m1)
    history, ladder = nifty_desk._cached_5m(), None
    auto = nifty_desk._auto_ladder_for(history, SESSION)
    ladder = nifty_levels.curated_ladder(SESSION, auto)
    closed_history = history[history["timestamp"].dt.date < SESSION].reset_index(drop=True)

    print("== 1-minute tape 09:48-10:12 ==")
    window = m1[(m1["timestamp"].dt.strftime("%H:%M") >= "09:48") & (m1["timestamp"].dt.strftime("%H:%M") <= "10:12")]
    print(window.to_string(index=False))
    print()

    for label, level, after, above in (
        ("CE reclaim 25,646 (level)", 25646.0, "09:45", True),
        ("CE reclaim 25,649 (level+brk_buf)", 25649.0, "09:45", True),
        ("CE trigger 25,655.75", 25655.75, "09:45", True),
        ("CE invalidation 25,641", 25641.0, "09:50", False),
        ("PE trigger 25,593.30", 25593.30, "10:00", False),
    ):
        hits = crossings(m1, level, after=after, above=above)
        print(f"{label}: {hits or '—'}")
    print()

    # ── minute-by-minute preview vs closed-only ───────────────────────────
    print("== lifecycle timing (closed-bar engine vs intrabar preview) ==")
    closed_first: dict[tuple[str, str], str] = {}
    preview_first: dict[tuple[str, str], str] = {}
    preview_log: list[tuple[str, str, str, float]] = []
    rows: list[dict] = []
    minutes = m1["timestamp"].dt.strftime("%H:%M").tolist()
    for minute in minutes:
        stamp = pd.Timestamp(f"{SESSION} {minute}:00", tz=IST)
        closed_today = bars5[bars5["timestamp"] + pd.Timedelta(minutes=5) <= stamp]
        frame_closed = pd.concat([closed_history.tail(400), closed_today], ignore_index=True)
        closed_events, closed_state = run(frame_closed, ladder)

        bucket = stamp.floor("5min")
        partial = partial_bar(m1, bucket, stamp)
        frame_preview = (
            pd.concat([closed_history.tail(400), closed_today, partial], ignore_index=True)
            if partial is not None
            else frame_closed
        )
        preview_events, preview_state = run(frame_preview, ladder)

        for side in ("CE", "PE"):
            for event in closed_events.get(side, []):
                closed_first.setdefault((side, event["kind"]), minute)
            for event in preview_events.get(side, []):
                preview_first.setdefault((side, event["kind"]), minute)
                preview_log.append(
                    (minute, side, event["kind"], float(partial["close"].iloc[0]) if partial is not None else float("nan"))
                )
        rows.append(
            {
                "minute": minute,
                "spot": float(partial["close"].iloc[0]) if partial is not None else None,
                "closed": ",".join(f"{s}:{e['kind']}" for s in ("CE", "PE") for e in closed_events.get(s, [])),
                "preview": ",".join(f"{s}:{e['kind']}" for s in ("CE", "PE") for e in preview_events.get(s, [])),
                "ce_pv": preview_state.get("ce_state"),
                "pe_pv": preview_state.get("pe_state"),
            }
        )

    print("closed-bar engine (first minute each event became visible):")
    for (side, kind), minute in sorted(closed_first.items()):
        print(f"  {side} {kind:12s} {minute}")
    print("intrabar preview (first minute each event became visible):")
    for (side, kind), minute in sorted(preview_first.items()):
        print(f"  {side} {kind:12s} {minute}")
    print()

    print("preview event log (all events, duplicates included):")
    print(f"{'min':>5} {'side':>4} {'kind':>12} {'spot':>10}")
    for minute, side, kind, spot in preview_log:
        print(f"{minute:>5} {side:>4} {kind:>12} {fmt(spot):>10}")


if __name__ == "__main__":
    main()
