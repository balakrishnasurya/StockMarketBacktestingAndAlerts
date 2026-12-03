"""End-to-end replay of the 2026-12-03 missed-early-alert example.

This drives the real desk intrabar preview and the real notifier over the
recorded 1-minute tape, minute by minute, and prints the alerts that would
have been sent with the new live-preview pipeline.

Run from the repo root:
    venv\\Scripts\\python.exe docs\\analysis\\replay_live_alerts_2026_12_03.py
"""
from __future__ import annotations

import copy
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

from config import IST  # noqa: E402
from nifty_three_phase import (  # noqa: E402
    OI_MODE_LADDER,
    Nifty3PConfig,
    OIRow,
    prepare_candles,
)
from services import nifty_desk as desk  # noqa: E402
from services import nifty_levels, nifty_notifier, telegram  # noqa: E402
from services import nifty_trace as trace_mod  # noqa: E402

SESSION = date(2026, 12, 3)
M1_FILE = ROOT / "docs" / "analysis" / "nifty50_1m_2026-12-03.csv"
GATE_CFG = Nifty3PConfig(
    oi_mode=OI_MODE_LADDER, oi_threshold=12.0, oi_strike_band=100.0
)
SETTINGS = {
    "nifty_telegram_enabled": True,
    "nifty_notify_basis": "intrabar",
    "nifty_notify_interval_minutes": 1,
    "nifty_notify_sides": ["ce", "pe"],
    "nifty_notify_gate_outcomes": ["pass", "block", "unknown"],
    "nifty_notify_duplicate_mode": "prefer_curated",
    "nifty_notify_window_start": "09:20",
    "nifty_notify_window_end": "15:05",
    "nifty_notify_max_per_day": 0,
    "nifty_notify_cooldown_minutes": 0,
    "nifty_notify_style": "c1",
    "nifty_notify_include_footer": False,
    "nifty_notify_early_enabled": True,
    "nifty_notify_live_enabled": True,
    "nifty_notify_reclaim_enabled": True,
    "nifty_notify_paused_until": None,
    "nifty_level_tracks": ["curated"],
}
ACTUAL_ALERTS = [
    ("10:06:06", "CE ARMED (closed 10:00-10:05 bar)", "spot 25,607.10 · 48.7 pts from trigger"),
    ("10:21:04", "PE ARMED (closed 10:15-10:20 bar)", "spot near trigger"),
    ("10:36:05", "PE TRIGGER (10:30 bar close)", "entry 25,596.20"),
]


class _SimDatetime(datetime):
    """Frozen clock for the trace builder's ``observed_at`` stamps."""

    frozen = datetime(2026, 12, 3, 9, 15, tzinfo=IST)

    @classmethod
    def now(cls, tz=None):
        value = cls.frozen
        return value.astimezone(tz) if tz is not None else value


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


def oi_rows(put: float, call: float) -> list[OIRow]:
    return [
        OIRow(25_600.0, round(put - 1.1, 2), round(call - 0.9, 2)),
        OIRow(25_650.0, round(put, 2), round(call, 2)),
        OIRow(25_700.0, round(put + 0.8, 2), round(call + 1.2, 2)),
    ]


def ce_oi_rows(now: datetime) -> list[OIRow]:
    """Interpolate the real frozen snapshots along the 10:00 → 10:21 window.

    CE: 10:00 diff 2.80L (put 30.60 / call 27.80) → 10:06 diff 3.22L.
    PE armed: 10:00 diff -3.22L → 10:21 diff +6.22L (put 28.75 / call 34.97).
    """
    ts = pd.Timestamp(now)
    start = pd.Timestamp("2026-12-03 10:00:00", tz=IST)
    if ts <= pd.Timestamp("2026-12-03 10:06:00", tz=IST):
        frac = max(0.0, min(1.0, (ts - start).total_seconds() / 360.0))
        put = 30.60 + (33.08 - 30.60) * frac
        call = 27.80 + (29.86 - 27.80) * frac
    else:
        frac = max(0.0, min(1.0, (ts - start).total_seconds() / (21 * 60.0)))
        put = 33.08 + (28.75 - 33.08) * frac
        call = 29.86 + (34.97 - 29.86) * frac
    return oi_rows(put, call)


def pe_oi_rows(now: datetime) -> list[OIRow]:
    # Real frozen snapshot at the 10:30 trigger: put 29.04 · call 36.36.
    return oi_rows(29.04, 36.36)


def build_frame(m1: pd.DataFrame, now: pd.Timestamp) -> tuple[pd.DataFrame, dict]:
    """History + today's closed bars + the forming bar as of ``now``."""
    history = desk._cached_5m()
    history = history[history["timestamp"].dt.date < SESSION].reset_index(drop=True)
    history = history.tail(150).reset_index(drop=True)
    today_1m = m1[m1["timestamp"].dt.date == SESSION].reset_index(drop=True)
    closed_1m = today_1m[today_1m["timestamp"] < now.floor("5min")]
    closed_5m = resample_5m(closed_1m) if len(closed_1m) else closed_1m
    bucket = now.floor("5min")
    partial_1m = today_1m[
        (today_1m["timestamp"] >= bucket) & (today_1m["timestamp"] < now)
    ]
    forming = None
    bars = pd.concat([history, closed_5m], ignore_index=True)
    if len(partial_1m):
        forming = {
            "time": bucket.strftime("%H:%M"),
            "epoch": desk._epoch(bucket),
            "open": float(partial_1m["open"].iloc[0]),
            "high": float(partial_1m["high"].max()),
            "low": float(partial_1m["low"].min()),
            "close": float(partial_1m["close"].iloc[-1]),
            "observed_at": pd.Timestamp(now).isoformat(),
            "progress": round(
                min(1.0, (pd.Timestamp(now) - bucket).total_seconds() / 300.0), 3
            ),
        }
        bars = pd.concat(
            [
                bars,
                pd.DataFrame(
                    [
                        {
                            "timestamp": bucket,
                            "open": forming["open"],
                            "high": forming["high"],
                            "low": forming["low"],
                            "close": forming["close"],
                            "volume": 0.0,
                        }
                    ]
                ),
            ],
            ignore_index=True,
        )
    return prepare_candles(bars), {
        "forming": forming,
        "session_start": int(len(history)),
        "bars_session": int(len(bars) - len(history)),
        "spot": (
            forming["close"]
            if forming is not None
            else float(bars["close"].iloc[-1])
        ),
    }


def main() -> None:
    m1 = pd.read_csv(M1_FILE, parse_dates=["timestamp"])
    full_5m = desk._cached_5m()
    auto = desk._auto_ladder_for(full_5m, SESSION)
    ladder = nifty_levels.curated_ladder(SESSION, auto)
    assert ladder is not None
    print("curated levels:", ", ".join(f"{l.price:,.2f}" for l in ladder.levels))
    print()

    tmp = Path(tempfile.mkdtemp(prefix="nifty_replay_"))
    nifty_notifier.STATE_FILE = tmp / "nifty_telegram_state.json"
    trace_mod.TRACE_STORE_FILE = tmp / "nifty_setup_traces.json"
    trace_mod.datetime = _SimDatetime
    nifty_notifier.load_settings = lambda: dict(SETTINGS)
    telegram.telegram_status = lambda: {"configured": True, "missing": []}
    sent: list[dict] = []

    def recorder(text: str):
        sent.append({"text": text, "at": current[0]})
        return {"ok": True, "message_id": len(sent)}

    current: list[pd.Timestamp] = [pd.Timestamp("2026-12-03 09:00", tz=IST)]
    breakout_snapshots: dict[str, dict] = {}

    minutes = []
    for stamp in m1["timestamp"]:
        label = stamp.strftime("%H:%M")
        if ("09:45" <= label <= "10:12") or ("10:26" <= label <= "10:36"):
            minutes.append(stamp + timedelta(minutes=1))

    rows: list[dict] = []
    for now in minutes:
        current[0] = now
        _SimDatetime.frozen = now.to_pydatetime()
        frame, info = build_frame(m1, now)
        forming = info["forming"]
        if forming is None:
            continue
        oi = ce_oi_rows(now) if now.strftime("%H:%M") <= "10:21" else pe_oi_rows(now)
        preview = desk._build_track_preview(
            frame=frame,
            session_start=info["session_start"],
            last_date=SESSION,
            ladder=ladder,
            variant="curated",
            trigger_basis="intrabar",
            revision=1,
            ladder_overrides={SESSION: ladder},
            gate_rows=oi,
            gate_cfg=GATE_CFG,
            forming=forming,
            now=now,
        )
        if not preview:
            continue
        items = preview.get("items") or []
        # Freeze the first observed breakout-time OI snapshot, like the store.
        for item in items:
            if str(item.get("forming")) == "breakout":
                breakout_snapshots.setdefault(item["id"], copy.deepcopy(item.get("phase3_breakout") or {}))
            snapshot = breakout_snapshots.get(item["id"])
            if snapshot:
                item["phase3_breakout"] = copy.deepcopy(snapshot)
        payload = {
            "ok": True,
            "generated_at": now.isoformat(),
            "trigger": {"basis": "intrabar", "label": "Intrabar"},
            "ticker": {"spot": info["spot"]},
            "events": [],
            "traces": {"session_date": SESSION.isoformat(), "items": []},
            "preview": {
                "ok": True,
                "session_date": SESSION.isoformat(),
                "forming": forming,
                "observed_at": now.isoformat(),
                "engine": desk._preview_engine_params(),
                "tracks": {variant: {
                    "variant": variant,
                    "phase2_raw": track.get("phase2_raw") or {},
                } for variant, track in (preview.get("tracks") or {}).items()},
                "items": items,
                "counts": {},
            },
        }
        before = len(sent)
        result = nifty_notifier.check(now=now.to_pydatetime(), payload=payload, send=recorder)
        stage = ",".join(
            f"{item.get('side')}:{item.get('forming')}" for item in items
        ) or "—"
        rows.append(
            {
                "now": now.strftime("%H:%M"),
                "spot": info["spot"],
                "stage": stage,
                "sent": result["sent"] + result["early_sent"] + result["reclaim_sent"],
                "suppressed": dict(result["suppressed"]),
                "early_suppressed": dict(result["early_suppressed"]),
                "reclaim_suppressed": dict(result["reclaim_suppressed"]),
            }
        )
        for message in sent[before:]:
            print(
                f"SEND {message['at'].strftime('%H:%M')}  "
                + message["text"].split("\n")[0]
            )
            print("      " + message["text"].replace("\n", " | ")[:400])
            print()

    print("== minute-by-minute preview (09:45-10:12 + 10:26-10:36) ==")
    print(f"{'now':>6} {'spot':>10} {'stage':>22} {'alerts':>6}  suppressions")
    for row in rows:
        if "10:12" <= row["now"] <= "10:26":
            continue
        supp = ""
        for bucket in ("reclaim_suppressed", "early_suppressed", "suppressed"):
            if row[bucket]:
                supp += f"{bucket.replace('_suppressed', '')}:{row[bucket]} "
        print(
            f"{row['now']:>6} {row['spot']:>10,.2f} {row['stage']:>22} "
            f"{row['sent']:>6}  {supp}"
        )

    print()
    print("== alerts the new pipeline would have sent ==")
    for message in sent:
        text = message["text"]
        title = text.split("\n")[0]
        foot = next(
            (line for line in text.split("\n") if " IST" in line and "·" in line),
            "",
        )
        print(f"{message['at'].strftime('%H:%M')}  {title}")
        if foot:
            print(f"        {foot}")
    print()
    print("== alerts actually sent today (state/nifty_telegram_state.json + log) ==")
    for stamp, what, note in ACTUAL_ALERTS:
        print(f"{stamp}  {what}  ({note})")


if __name__ == "__main__":
    main()
