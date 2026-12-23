"""Validated, closed-only IST market data using the project's Upstox adapter."""
from datetime import date, timedelta

import numpy as np
import pandas as pd

from config import DATA_DIR, IST, token_status

INSTRUMENT = "NSE_INDEX|Nifty 50"


def normalize(frame, *, daily=False, as_of=None):
    required = ["timestamp", "open", "high", "low", "close"]
    if frame.empty or not set(required).issubset(frame.columns):
        raise ValueError("OHLC data is empty or missing required columns.")
    out = frame[required].copy()
    stamps = pd.to_datetime(out.timestamp, errors="raise")
    out["timestamp"] = stamps.dt.tz_localize(IST) if stamps.dt.tz is None else stamps.dt.tz_convert(IST)
    for col in required[1:]:
        out[col] = pd.to_numeric(out[col], errors="raise")
    if not np.isfinite(out[required[1:]].to_numpy()).all():
        raise ValueError("OHLC contains non-finite prices.")
    if ((out.high < out[["open", "close", "low"]].max(axis=1)) |
            (out.low > out[["open", "close", "high"]].min(axis=1))).any():
        raise ValueError("Invalid OHLC candle geometry.")
    out = out.sort_values("timestamp").drop_duplicates("timestamp", keep="last")
    clock = pd.Timestamp(as_of) if as_of is not None else pd.Timestamp.now(tz=IST)
    clock = clock.tz_localize(IST) if clock.tzinfo is None else clock.tz_convert(IST)
    if daily:
        available = out.timestamp.dt.normalize() + pd.Timedelta(hours=15, minutes=30)
        out = out.loc[available <= clock]
    else:
        minute = out.timestamp.dt.hour * 60 + out.timestamp.dt.minute
        out = out.loc[(minute >= 555) & (minute < 930) & ((minute - 555) % 5 == 0)
                      & (out.timestamp + pd.Timedelta(minutes=5) <= clock)]
    return out.reset_index(drop=True)


def load_data(start: date, end: date, *, offline=False, as_of=None):
    """No synthetic fallback. Record actual data coverage even on partial API results."""
    from data_loader import fetch_historical, fetch_intraday

    frames, provenance = [], {}
    for unit, interval, begin in (("minutes", 5, start), ("days", 1, start - timedelta(days=60))):
        if offline:
            path = DATA_DIR / f"NIFTY50_{unit}{interval}.csv"
            if not path.exists():
                raise ValueError(f"No offline cache for {unit}/{interval}.")
            frame = pd.read_csv(path)
            source = "local Upstox cache"
        else:
            if token_status() != "found":
                raise ValueError("Set UPSTOX_ACCESS_TOKEN or choose offline cache mode.")
            frame = fetch_historical(INSTRUMENT, "NIFTY50", unit, interval, begin, end)
            if unit == "minutes" and end >= pd.Timestamp.now(tz=IST).date():
                frame = pd.concat([frame, fetch_intraday(INSTRUMENT, "NIFTY50", unit, interval)])
            source = "project Upstox adapter (API/cache)"
        frame = normalize(frame, daily=unit == "days", as_of=as_of)
        frame = frame.loc[(frame.timestamp.dt.date >= begin) & (frame.timestamp.dt.date <= end)].reset_index(drop=True)
        if frame.empty:
            raise ValueError(f"No closed {unit}/{interval} candles in the selected range.")
        provenance[unit] = {"source": source, "rows": len(frame), "first": str(frame.timestamp.iloc[0]),
                            "last": str(frame.timestamp.iloc[-1])}
        frames.append(frame)
    return *frames, provenance
