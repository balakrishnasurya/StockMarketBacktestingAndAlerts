"""
Fetch historical candle data from Upstox API v3.
Handles chunking, caching, and retries.
"""
import os
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import pandas as pd
import requests

from config import (
    DATA_DIR,
    HISTORICAL_URL,
    INTRADAY_URL,
    IST,
    REQUEST_DELAY,
    REQUEST_TIMEOUT,
    RETRY_DELAY,
    UPSTOX_ACCESS_TOKEN,
    get_chunk_days,
)
from api_tracker import tracker


def _headers() -> dict:
    """Build request headers. Token value is never logged."""
    return {
        "Accept": "application/json",
        "Authorization": f"Bearer {UPSTOX_ACCESS_TOKEN}",
    }


def _cache_path(symbol: str, unit: str, interval: int) -> Path:
    return DATA_DIR / f"{symbol}_{unit}{interval}.csv"


_CACHE_WRITE_LOCK = threading.RLock()

_CACHE_COLUMNS = ["timestamp", "open", "high", "low", "close", "volume"]


def _read_cache_file(path: Path) -> Optional[pd.DataFrame]:
    """Read one cache CSV with IST timestamps; ``None`` when unusable."""
    if not path.exists():
        return None
    try:
        df = pd.read_csv(path, parse_dates=["timestamp"])
        if df.empty or "timestamp" not in df.columns:
            return None
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True).dt.tz_convert(IST)
        return df
    except Exception:
        return None


def _write_cache_file(df: pd.DataFrame, path: Path) -> None:
    """Atomically replace a cache CSV so readers never see a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        df.to_csv(tmp, index=False)
        for attempt in range(3):
            try:
                os.replace(tmp, path)
                break
            except OSError as exc:
                # Windows may briefly refuse the replace while another reader
                # has the cache open; retry the sharing violation.
                if getattr(exc, "winerror", None) not in (5, 32) or attempt == 2:
                    raise
                time.sleep(0.05)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _load_cache(symbol: str, unit: str, interval: int,
                from_date: date, to_date: date) -> Optional[pd.DataFrame]:
    """Load cache only if it fully covers the requested range."""
    path = _cache_path(symbol, unit, interval)
    if not path.exists():
        return None
    t0 = time.time()
    try:
        df = pd.read_csv(path, parse_dates=["timestamp"])
        if df.empty:
            return None
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True).dt.tz_convert(IST)
        cache_min = df["timestamp"].min().date()
        cache_max = df["timestamp"].max().date()
        if cache_min <= from_date and cache_max >= to_date:
            mask = (df["timestamp"].dt.date >= from_date) & (df["timestamp"].dt.date <= to_date)
            res = df.loc[mask].reset_index(drop=True)
            latency = (time.time() - t0) * 1000
            tracker.record_call(
                call_type="Cache Hit",
                symbol=symbol,
                instrument_key="",
                endpoint=f"data/{symbol}_{unit}{interval}.csv",
                unit_interval=f"{unit}/{interval}",
                range_str=f"{from_date} to {to_date}",
                status_code=200,
                latency_ms=latency,
                candles_count=len(res),
                status="CACHED",
                details="Loaded from local CSV cache",
                df=res,
            )
            return res
    except Exception:
        pass
    return None


def _save_cache(df: pd.DataFrame, symbol: str, unit: str, interval: int) -> None:
    """Merge fetched candles into the cache; newest value per timestamp wins."""
    path = _cache_path(symbol, unit, interval)
    with _CACHE_WRITE_LOCK:
        existing = _read_cache_file(path)
        if existing is not None and not existing.empty:
            df = pd.concat([existing, df], ignore_index=True)
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True).dt.tz_convert(IST)
        df = (
            df.sort_values("timestamp")
            .drop_duplicates(subset=["timestamp"], keep="last")
            .reset_index(drop=True)
        )
        columns = [column for column in _CACHE_COLUMNS if column in df.columns]
        _write_cache_file(df.loc[:, columns], path)


def save_intraday_cache(
    df: pd.DataFrame,
    symbol: str,
    unit: str = "minutes",
    interval: int = 5,
    *,
    closed_only: bool = True,
    now: Optional[datetime] = None,
) -> int:
    """Append fetched intraday candles to the symbol's local CSV cache.

    The desk fetches the current session from the intraday endpoint on every
    poll. Saving it keeps the CSV cache (and every chart, replay or backtest
    that reads it) in sync across restarts instead of losing the session with
    the process memory.

    Rows are merged on ``timestamp`` with the newest values winning, so a
    previously cached bar is corrected by a later poll. By default only bars
    whose interval has already finished are written, so a still-forming candle
    never leaks into the historical file. The write is atomic and skipped when
    the file would not change.

    Returns the number of rows in the cache after the merge (0 when nothing
    was written).
    """
    if df is None or len(df) == 0 or "timestamp" not in df.columns:
        return 0

    frame = df.copy()
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce")
    if getattr(frame["timestamp"].dt, "tz", None) is None:
        frame["timestamp"] = frame["timestamp"].dt.tz_localize(IST)
    else:
        frame["timestamp"] = frame["timestamp"].dt.tz_convert(IST)
    frame = frame.dropna(subset=["timestamp"])
    if frame.empty:
        return 0

    if closed_only:
        if unit == "minutes":
            bar_delta = pd.Timedelta(minutes=max(1, int(interval)))
        elif unit == "hours":
            bar_delta = pd.Timedelta(hours=max(1, int(interval)))
        else:
            bar_delta = None
        if bar_delta is not None:
            clock = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz=IST)
            if clock.tzinfo is None:
                clock = clock.tz_localize(IST)
            else:
                clock = clock.tz_convert(IST)
            cutoff = frame["timestamp"] + bar_delta
            frame = frame.loc[cutoff <= clock]
            if frame.empty:
                return 0

    for column in ("open", "high", "low", "close"):
        if column not in frame.columns:
            return 0
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    if "volume" in frame.columns:
        frame["volume"] = pd.to_numeric(frame["volume"], errors="coerce").fillna(0.0)
    else:
        frame["volume"] = 0.0
    frame = frame.dropna(subset=["open", "high", "low", "close"])
    if frame.empty:
        return 0
    frame = frame.loc[:, _CACHE_COLUMNS]

    path = _cache_path(symbol, unit, interval)
    with _CACHE_WRITE_LOCK:
        existing = _read_cache_file(path)
        if existing is not None and not existing.empty:
            merged = pd.concat([existing, frame], ignore_index=True)
        else:
            merged = frame.copy()
        merged["timestamp"] = pd.to_datetime(
            merged["timestamp"], utc=True
        ).dt.tz_convert(IST)
        merged = (
            merged.sort_values("timestamp")
            .drop_duplicates(subset=["timestamp"], keep="last")
            .reset_index(drop=True)
        )
        columns = [column for column in _CACHE_COLUMNS if column in merged.columns]
        merged = merged.loc[:, columns]

        if existing is not None and not existing.empty:
            aligned = existing.reindex(columns=columns).reset_index(drop=True)
            for column in ("open", "high", "low", "close", "volume"):
                if column in aligned.columns:
                    aligned[column] = pd.to_numeric(
                        aligned[column], errors="coerce"
                    ).astype(float)
            if aligned.equals(merged):
                return int(len(merged))

        _write_cache_file(merged, path)
        return int(len(merged))


def _fetch_chunk(instrument_key: str, symbol: str, unit: str, interval: int,
                 from_date: date, to_date: date) -> list[list]:
    """Fetch one chunk of candles from the historical endpoint."""
    encoded_key = quote(instrument_key, safe="")
    url = HISTORICAL_URL.format(
        instrument_key=encoded_key,
        unit=unit,
        interval=interval,
        to_date=to_date.isoformat(),
        from_date=from_date.isoformat(),
    )
    sanitized_endpoint = f"/v3/historical-candle/{encoded_key}/{unit}/{interval}/{to_date}/{from_date}"

    for attempt in range(2):
        t0 = time.time()
        try:
            resp = requests.get(url, headers=_headers(), timeout=REQUEST_TIMEOUT)
            latency = (time.time() - t0) * 1000

            if resp.status_code == 429:
                tracker.record_call(
                    call_type="Historical",
                    symbol=symbol,
                    instrument_key=instrument_key,
                    endpoint=sanitized_endpoint,
                    unit_interval=f"{unit}/{interval}",
                    range_str=f"{from_date} to {to_date}",
                    status_code=429,
                    latency_ms=latency,
                    candles_count=0,
                    status="429_RETRY",
                    details=f"Rate limit hit on attempt {attempt+1}, retrying after {RETRY_DELAY}s",
                )
                time.sleep(RETRY_DELAY)
                continue

            resp.raise_for_status()
            data = resp.json()
            candles = data.get("data", {}).get("candles", [])

            tracker.record_call(
                call_type="Historical",
                symbol=symbol,
                instrument_key=instrument_key,
                endpoint=sanitized_endpoint,
                unit_interval=f"{unit}/{interval}",
                range_str=f"{from_date} to {to_date}",
                status_code=resp.status_code,
                latency_ms=latency,
                candles_count=len(candles),
                status="SUCCESS",
                details=f"Chunk received ({len(candles)} candles)",
            )
            return candles

        except requests.exceptions.RequestException as e:
            latency = (time.time() - t0) * 1000
            err_code = getattr(getattr(e, "response", None), "status_code", 500)
            tracker.record_call(
                call_type="Historical",
                symbol=symbol,
                instrument_key=instrument_key,
                endpoint=sanitized_endpoint,
                unit_interval=f"{unit}/{interval}",
                range_str=f"{from_date} to {to_date}",
                status_code=err_code,
                latency_ms=latency,
                candles_count=0,
                status="FAILED",
                details=str(e),
            )
            if attempt == 0 and err_code == 429:
                time.sleep(RETRY_DELAY)
                continue
            raise
    return []


def fetch_historical(instrument_key: str, symbol: str,
                     unit: str, interval: int,
                     from_date: date, to_date: date,
                     no_cache: bool = False) -> pd.DataFrame:
    """
    Fetch historical candles with automatic chunking.
    Returns DataFrame with columns: timestamp, open, high, low, close, volume
    sorted oldest first, timestamps timezone-aware IST.
    """
    if not no_cache:
        cached = _load_cache(symbol, unit, interval, from_date, to_date)
        if cached is not None:
            return cached

    chunk_days = get_chunk_days(unit, interval)
    all_candles: list[list] = []
    current_from = from_date

    while current_from <= to_date:
        current_to = min(current_from + timedelta(days=chunk_days - 1), to_date)
        try:
            candles = _fetch_chunk(instrument_key, symbol, unit, interval, current_from, current_to)
            all_candles.extend(candles)
        except Exception:
            pass  # Skip failed chunks, continue with the rest
        current_from = current_to + timedelta(days=1)
        time.sleep(REQUEST_DELAY)

    if not all_candles:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])

    df = pd.DataFrame(all_candles, columns=["timestamp", "open", "high", "low", "close", "volume", "oi"])
    df = df.drop(columns=["oi"])
    df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.tz_convert(IST)
    df = df.sort_values("timestamp").drop_duplicates(subset=["timestamp"]).reset_index(drop=True)

    if not no_cache:
        _save_cache(df, symbol, unit, interval)

    # Filter to requested range
    mask = (df["timestamp"].dt.date >= from_date) & (df["timestamp"].dt.date <= to_date)
    result_df = df.loc[mask].reset_index(drop=True)

    # Save to tracker dataset cache for UI inspection
    tracker.record_call(
        call_type="Dataset Assembled",
        symbol=symbol,
        instrument_key=instrument_key,
        endpoint=f"Assembled ({len(result_df)} candles)",
        unit_interval=f"{unit}/{interval}",
        range_str=f"{from_date} to {to_date}",
        status_code=200,
        latency_ms=0.0,
        candles_count=len(result_df),
        status="READY",
        details=f"Combined {len(result_df)} rows for {symbol}",
        df=result_df,
    )

    return result_df


def fetch_intraday(instrument_key: str, symbol: str,
                   unit: str = "minutes", interval: int = 1) -> pd.DataFrame:
    """
    Fetch today's intraday candles.
    Returns DataFrame with same columns as fetch_historical.
    """
    encoded_key = quote(instrument_key, safe="")
    url = INTRADAY_URL.format(
        instrument_key=encoded_key,
        unit=unit,
        interval=interval,
    )
    sanitized_endpoint = f"/v3/historical-candle/intraday/{encoded_key}/{unit}/{interval}"

    for attempt in range(2):
        t0 = time.time()
        try:
            resp = requests.get(url, headers=_headers(), timeout=REQUEST_TIMEOUT)
            latency = (time.time() - t0) * 1000

            if resp.status_code == 429:
                tracker.record_call(
                    call_type="Intraday",
                    symbol=symbol,
                    instrument_key=instrument_key,
                    endpoint=sanitized_endpoint,
                    unit_interval=f"{unit}/{interval}",
                    range_str="Today (Intraday)",
                    status_code=429,
                    latency_ms=latency,
                    candles_count=0,
                    status="429_RETRY",
                    details=f"Rate limit hit, retrying after {RETRY_DELAY}s",
                )
                time.sleep(RETRY_DELAY)
                continue

            resp.raise_for_status()
            data = resp.json()
            candles = data.get("data", {}).get("candles", [])

            df = pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
            if candles:
                df = pd.DataFrame(candles, columns=["timestamp", "open", "high", "low", "close", "volume", "oi"])
                df = df.drop(columns=["oi"])
                df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.tz_convert(IST)
                df = df.sort_values("timestamp").drop_duplicates(subset=["timestamp"]).reset_index(drop=True)

            tracker.record_call(
                call_type="Intraday",
                symbol=symbol,
                instrument_key=instrument_key,
                endpoint=sanitized_endpoint,
                unit_interval=f"{unit}/{interval}",
                range_str="Today (Intraday)",
                status_code=resp.status_code,
                latency_ms=latency,
                candles_count=len(df),
                status="SUCCESS",
                details=f"Received {len(df)} intraday candles",
                df=df,
            )
            return df

        except requests.exceptions.RequestException as e:
            latency = (time.time() - t0) * 1000
            err_code = getattr(getattr(e, "response", None), "status_code", 500)
            tracker.record_call(
                call_type="Intraday",
                symbol=symbol,
                instrument_key=instrument_key,
                endpoint=sanitized_endpoint,
                unit_interval=f"{unit}/{interval}",
                range_str="Today (Intraday)",
                status_code=err_code,
                latency_ms=latency,
                candles_count=0,
                status="FAILED",
                details=str(e),
            )
            if attempt == 0 and err_code == 429:
                time.sleep(RETRY_DELAY)
                continue
            raise

    return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
