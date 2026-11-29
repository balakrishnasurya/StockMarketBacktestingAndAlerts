"""Candlestick / overlay payloads for the vanilla-JS charting layer.

The browser only draws what this module returns: OHLCV bars, a session VWAP,
optional EMAs, horizontal trade levels and event markers. No pandas objects
cross the JSON boundary.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd

from config import DATA_DIR, IST
from services.common import (
    get_resolver,
    json_safe,
    local_symbol_df,
    to_float,
)
from strategies import get_display_name, includes_vwap

LEVEL_COLORS = {
    "entry": "#38bdf8",
    "sl": "#f43f5e",
    "tp1": "#10b981",
    "tp2": "#fbbf24",
    "exit": "#a78bfa",
}

RANGE_LABELS = ["today", "2d", "last40", "last80", "all"]
RANGE_TITLES = {
    "today": "Today only",
    "2d": "Last 2 days",
    "last40": "Last 40 candles",
    "last80": "Last 80 candles",
    "all": "All loaded",
}


def _symbol_key(symbol: str) -> str | None:
    return get_resolver().resolve(symbol)


def load_candles(
    symbol: str,
    unit: str = "minutes",
    interval: int = 5,
    *,
    days: int = 7,
    use_cache: bool = True,
    now: datetime | None = None,
) -> tuple[pd.DataFrame, str]:
    """Fetch (or read) candles for a symbol. Returns ``(df, source)``."""
    from data_loader import fetch_historical, fetch_intraday

    now = now or datetime.now(IST)
    key = _symbol_key(symbol)
    if not key:
        return pd.DataFrame(), "unresolved"

    try:
        if unit in ("days", "weeks", "months"):
            start = now.date() - timedelta(days=90 if unit == "days" else 400)
            df = fetch_historical(key, symbol, unit, int(interval), start, now.date())
            return df, "live"
        start = now.date() - timedelta(days=max(2, int(days)))
        hist_end = now.date() - timedelta(days=1)
        frames = []
        if start <= hist_end:
            frames.append(
                fetch_historical(key, symbol, unit, int(interval), start, hist_end)
            )
        intra = fetch_intraday(key, symbol, unit, int(interval))
        if intra is not None and not intra.empty:
            frames.append(intra)
        frames = [f for f in frames if f is not None and not f.empty]
        if not frames:
            return pd.DataFrame(), "empty"
        df = (
            pd.concat(frames)
            .drop_duplicates(subset=["timestamp"])
            .sort_values("timestamp")
            .reset_index(drop=True)
        )
        return df, "live"
    except Exception as exc:  # noqa: BLE001 — surfaced to the chart panel
        return pd.DataFrame(), f"error: {exc}"


def _chart_time(ts: pd.Timestamp, intraday: bool):
    if intraday:
        offset = ts.utcoffset().total_seconds() if ts.utcoffset() else 0
        return int(ts.timestamp() + offset)
    return ts.strftime("%Y-%m-%d")


def _filter_range(df: pd.DataFrame, range_name: str) -> pd.DataFrame:
    if df.empty:
        return df
    range_name = range_name if range_name in RANGE_LABELS else "today"
    if range_name == "today":
        latest = df["timestamp"].dt.date.max()
        out = df[df["timestamp"].dt.date == latest]
        return (out if len(out) >= 5 else df.tail(40)).reset_index(drop=True)
    if range_name == "2d":
        dates = sorted(df["timestamp"].dt.date.unique())
        keep = dates[-2:]
        return df[df["timestamp"].dt.date.isin(keep)].reset_index(drop=True)
    if range_name == "last40":
        return df.tail(40).reset_index(drop=True)
    if range_name == "last80":
        return df.tail(80).reset_index(drop=True)
    return df.reset_index(drop=True)


def session_vwap(candles: list[dict], volume: list[dict]) -> list[dict]:
    """Session-anchored VWAP on the typical price, mirroring the engines."""
    volume_by_time = {}
    for item in volume:
        try:
            volume_by_time[str(item["time"])] = max(float(item.get("value") or 0.0), 0.0)
        except (TypeError, ValueError, KeyError):
            continue

    points: list[dict] = []
    session = None
    cum_pv = cum_vol = tp_sum = 0.0
    bars = 0
    for bar in candles:
        time_value = bar["time"]
        session_key = int(float(time_value)) // 86_400 if not isinstance(time_value, str) else "all"
        if session_key != session:
            session = session_key
            cum_pv = cum_vol = tp_sum = 0.0
            bars = 0
        typical = (float(bar["high"]) + float(bar["low"]) + float(bar["close"])) / 3.0
        vol = volume_by_time.get(str(time_value), 0.0)
        cum_pv += typical * vol
        cum_vol += vol
        tp_sum += typical
        bars += 1
        value = cum_pv / cum_vol if cum_vol > 0 else tp_sum / max(bars, 1)
        points.append({"time": time_value, "value": round(value, 2)})
    return points


def _ema_points(closes: pd.Series, times: list, period: int) -> list[dict]:
    values = closes.ewm(span=period, adjust=False).mean()
    return [
        {"time": time_value, "value": round(float(value), 2)}
        for time_value, value in zip(times, values)
        if pd.notna(value)
    ]


def _levels_from(values: list[tuple[Any, str, str]]) -> list[dict]:
    levels = []
    for price, kind, title in values:
        number = to_float(price)
        if number is None or number <= 0:
            continue
        levels.append(
            {
                "price": round(number, 2),
                "color": LEVEL_COLORS.get(kind, "#94a3b8"),
                "title": title,
                "style": "dashed" if kind in ("sl", "tp1", "tp2") else "solid",
            }
        )
    return levels


def build_chart(
    df: pd.DataFrame,
    *,
    symbol: str,
    unit: str,
    interval: int,
    range_name: str = "today",
    levels: list[dict] | None = None,
    markers: list[dict] | None = None,
    show_vwap: bool = True,
    source: str = "live",
) -> dict:
    """Turn a candle frame into the JSON payload the chart layer consumes."""
    if df is None or df.empty:
        return {"ok": False, "error": f"No candle data available for {symbol}.", "symbol": symbol}

    df = df.copy()
    if "timestamp" not in df.columns:
        return {"ok": False, "error": "Candle frame has no timestamp column.", "symbol": symbol}
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df = df.dropna(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)

    raw_rows = len(df)
    cdf = _filter_range(df, range_name)
    if cdf.empty:
        return {"ok": False, "error": f"No candles for {symbol} in this range.", "symbol": symbol}

    is_intraday = unit in ("minutes", "hours")
    times = [_chart_time(ts, is_intraday) for ts in cdf["timestamp"]]
    candles = [
        {
            "time": t,
            "open": round(float(o), 2),
            "high": round(float(h), 2),
            "low": round(float(l), 2),
            "close": round(float(c), 2),
        }
        for t, o, h, l, c in zip(
            times, cdf["open"], cdf["high"], cdf["low"], cdf["close"]
        )
    ]

    volume: list[dict] = []
    if "volume" in cdf.columns and float(cdf["volume"].fillna(0).sum()) > 0:
        volume = [
            {
                "time": t,
                "value": float(v),
                "color": "rgba(16,185,129,0.34)" if c >= o else "rgba(244,63,94,0.34)",
            }
            for t, v, o, c in zip(
                times, cdf["volume"].fillna(0), cdf["open"], cdf["close"]
            )
        ]

    first_close = float(cdf["close"].iloc[0])
    last_close = float(cdf["close"].iloc[-1])
    change_pct = ((last_close - first_close) / first_close * 100.0) if first_close else 0.0

    payload: dict[str, Any] = {
        "ok": True,
        "symbol": symbol,
        "unit": unit,
        "interval": int(interval),
        "timeframe": f"{int(interval)}{'m' if unit == 'minutes' else ('h' if unit == 'hours' else unit[0].upper())}",
        "range": range_name,
        "range_title": RANGE_TITLES.get(range_name, range_name),
        "candles": candles,
        "volume": volume,
        "levels": levels or [],
        "markers": markers or [],
        "vwap": session_vwap(candles, volume) if show_vwap else [],
        "ema20": _ema_points(cdf["close"], times, 20),
        "ema50": _ema_points(cdf["close"], times, 50),
        "meta": {
            "bars": len(candles),
            "raw_rows": raw_rows,
            "last": round(last_close, 2),
            "first": round(first_close, 2),
            "change_pct": round(change_pct, 2),
            "high": round(float(cdf["high"].max()), 2),
            "low": round(float(cdf["low"].min()), 2),
            "session": str(cdf["timestamp"].dt.date.max()),
            "source": source,
            "intraday": is_intraday,
        },
    }
    return json_safe(payload)


def _marker_for(side: str, candle_time: Any, times: list, is_intraday: bool, unit: str) -> list[dict]:
    """Marker on the trigger candle when it falls inside the chart window."""
    side_text = str(side or "").upper()
    if not side_text or candle_time in (None, ""):
        return []
    try:
        ts = pd.Timestamp(str(candle_time))
        if ts.tzinfo is None:
            ts = ts.tz_localize(IST)
        else:
            ts = ts.tz_convert(IST)
    except Exception:
        return []
    target = _chart_time(ts, is_intraday)
    if target not in set(times):
        return []
    is_bull = "BEAR" not in side_text and ("BUY" in side_text or "BULL" in side_text or "ARMED" in side_text)
    label = "ARMED" if "ARMED" in side_text else ("BUY" if is_bull else "SELL")
    return [
        {
            "time": target,
            "position": "belowBar" if is_bull else "aboveBar",
            "color": "#f59e0b" if label == "ARMED" else ("#10b981" if is_bull else "#f43f5e"),
            "shape": "circle" if label == "ARMED" else ("arrowUp" if is_bull else "arrowDown"),
            "text": label,
        }
    ]


def chart_for_symbol(
    symbol: str,
    *,
    unit: str = "minutes",
    interval: int = 5,
    range_name: str = "today",
    strategy: str | None = None,
    entry: Any = None,
    sl: Any = None,
    tp1: Any = None,
    tp2: Any = None,
    side: str = "",
    candle_time: Any = None,
    vwap: bool | None = None,
    days: int = 7,
    use_cache: bool = True,
    df: pd.DataFrame | None = None,
    source: str = "live",
) -> dict:
    """Full chart payload for one symbol and timeframe."""
    if df is None:
        df, source = load_candles(
            symbol, unit, interval, days=days, use_cache=use_cache
        )
    if df is None or df.empty:
        return {
            "ok": False,
            "symbol": symbol,
            "error": f"No recent candle data available for {symbol}.",
        }

    is_intraday = unit in ("minutes", "hours")
    filtered = _filter_range(df.copy(), range_name)
    times = [_chart_time(pd.Timestamp(ts), is_intraday) for ts in filtered["timestamp"]]
    levels = _levels_from(
        [(entry, "entry", "Entry"), (sl, "sl", "SL"), (tp1, "tp1", "TP1"), (tp2, "tp2", "TP2")]
    )
    markers = _marker_for(side, candle_time, times, is_intraday, unit)
    show_vwap = includes_vwap(strategy or "") if vwap is None else bool(vwap)
    payload = build_chart(
        df,
        symbol=symbol,
        unit=unit,
        interval=interval,
        range_name=range_name,
        levels=levels,
        markers=markers,
        show_vwap=show_vwap,
        source=source,
    )
    if payload.get("ok"):
        payload["strategy"] = strategy or ""
        payload["strategy_name"] = get_display_name(strategy) if strategy else ""
        payload["vwap_on"] = show_vwap
    return payload


def cached_chart(symbol: str, *, range_name: str = "today") -> dict:
    """Chart from local disk cache only — zero API calls (Command Center)."""
    df, tf_label = local_symbol_df(symbol, prefer_intraday=True)
    if df.empty:
        return {"ok": False, "symbol": symbol, "error": "No local candles for this symbol."}
    if tf_label.startswith("minutes") or tf_label.endswith("m"):
        unit = "minutes"
    elif tf_label.startswith("hours") or tf_label.endswith("h"):
        unit = "hours"
    elif tf_label.startswith("weeks") or tf_label.endswith("W"):
        unit = "weeks"
    elif tf_label.startswith("months") or tf_label.endswith("M"):
        unit = "months"
    else:
        unit = "days"
    digits = "".join(ch for ch in tf_label if ch.isdigit())
    interval = int(digits or 1)
    return chart_for_symbol(
        symbol,
        unit=unit,
        interval=interval,
        range_name=range_name,
        df=df,
        source="cache",
    )


def setup_chart(entry: dict) -> dict:
    """Chart for a journal setup's own session (dossier / View action)."""
    symbol = str(entry.get("symbol") or "")
    day = _entry_day(entry)
    unit = str(entry.get("unit") or "minutes")
    interval = int(entry.get("interval") or 5)
    if not symbol or day is None:
        return {"ok": False, "error": "Journal row has no symbol/date."}

    path = DATA_DIR / f"{symbol.upper()}_{unit}{interval}.csv"
    df = pd.DataFrame()
    source = "local candle cache"
    if path.exists():
        try:
            df = pd.read_csv(path, parse_dates=["timestamp"])
            if "timestamp" in df.columns and not df.empty:
                df["timestamp"] = (
                    pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
                    .dt.tz_convert(IST)
                )
                df = df.dropna(subset=["timestamp"]).sort_values("timestamp")
                df = df.loc[df["timestamp"].dt.date <= day].reset_index(drop=True)
                if df.empty or day not in set(df["timestamp"].dt.date):
                    df = pd.DataFrame()
        except Exception:
            df = pd.DataFrame()

    if df.empty:
        key = _symbol_key(symbol)
        if not key:
            return {"ok": False, "error": f"No instrument key for {symbol}."}
        from data_loader import fetch_historical, fetch_intraday

        frames = []
        lookback = 180 if unit in ("days", "weeks", "months") else 5
        start = day - timedelta(days=lookback)
        end = min(day, datetime.now(IST).date() - timedelta(days=1))
        try:
            if start <= end:
                frames.append(fetch_historical(key, symbol, unit, interval, start, end))
            if day >= datetime.now(IST).date():
                frames.append(fetch_intraday(key, symbol, unit, interval))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"Could not load candles: {exc}"}
        frames = [f for f in frames if f is not None and not f.empty]
        if not frames:
            return {"ok": False, "error": "No candle data for this setup session."}
        df = (
            pd.concat(frames)
            .drop_duplicates(subset=["timestamp"])
            .sort_values("timestamp")
            .reset_index(drop=True)
        )
        source = "live"

    day_df = df[df["timestamp"].dt.date == day].reset_index(drop=True)
    if day_df.empty:
        return {"ok": False, "error": f"No bars for {symbol} on {day}."}

    # Keep a little pre-session context so the chart is not a single stripe.
    window = df[df["timestamp"].dt.date == day].index
    start_idx = max(0, int(window[0]) - 24)
    chart_df = df.iloc[start_idx:].reset_index(drop=True)

    is_intraday = unit in ("minutes", "hours")
    times = [_chart_time(pd.Timestamp(ts), is_intraday) for ts in chart_df["timestamp"]]
    levels = _levels_from(
        [
            (entry.get("entry_price"), "entry", "Entry"),
            (entry.get("stop_loss"), "sl", "SL"),
            (entry.get("tp1"), "tp1", "TP1"),
            (entry.get("tp2"), "tp2", "TP2"),
            (entry.get("exit_price"), "exit", "Exit"),
        ]
    )
    markers = []
    entry_marker = _marker_for(entry.get("side", "BUY"), entry.get("entry_time"), times, is_intraday, unit)
    for item in entry_marker:
        item["text"] = "ENTRY"
    markers.extend(entry_marker)
    exit_marker = _marker_for(
        "SELL" if str(entry.get("side")).upper() == "BUY" else "BUY",
        entry.get("exit_time"),
        times,
        is_intraday,
        unit,
    )
    for item in exit_marker:
        item["text"] = "EXIT"
        item["shape"] = "square"
        item["position"] = "aboveBar" if str(entry.get("side")).upper() == "BUY" else "belowBar"
    markers.extend(exit_marker)

    payload = build_chart(
        chart_df,
        symbol=symbol,
        unit=unit,
        interval=interval,
        range_name="all",
        levels=levels,
        markers=markers,
        show_vwap=includes_vwap(str(entry.get("strategy") or "")),
        source=source,
    )
    if payload.get("ok"):
        payload["session"] = str(day)
        payload["entry_id"] = entry.get("id")
        payload["source_label"] = source
    return payload


def _entry_day(entry: dict) -> date | None:
    raw = entry.get("date")
    if raw:
        try:
            return date.fromisoformat(str(raw)[:10])
        except ValueError:
            pass
    stamp = entry.get("entry_time")
    if stamp:
        try:
            return datetime.fromisoformat(str(stamp)).date()
        except ValueError:
            return None
    return None


__all__ = [
    "RANGE_LABELS",
    "RANGE_TITLES",
    "load_candles",
    "build_chart",
    "chart_for_symbol",
    "cached_chart",
    "setup_chart",
    "session_vwap",
]
