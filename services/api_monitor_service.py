"""API call monitor: tracker metrics, call log, dataset inspector and cache."""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from api_tracker import tracker
from config import DATA_DIR, IST, token_status
from services.common import get_resolver, json_safe, to_float


def _call_rows() -> list[dict]:
    rows = []
    for call in tracker.get_calls():
        rows.append(
            {
                "time": call.timestamp.strftime("%H:%M:%S"),
                "type": call.call_type,
                "symbol": call.symbol,
                "endpoint": call.endpoint,
                "unit_interval": call.unit_interval,
                "range": call.range_str,
                "status_code": call.status_code,
                "latency_ms": call.latency_ms,
                "candles": call.candles_count,
                "status": call.status,
                "details": call.details,
            }
        )
    return rows


def cache_files() -> list[dict]:
    files = []
    if not DATA_DIR.exists():
        return files
    for path in DATA_DIR.glob("*_*.csv"):
        try:
            stat = path.stat()
            files.append(
                {
                    "name": path.name,
                    "stem": path.stem,
                    "size_kb": round(stat.st_size / 1024, 1),
                    "modified": datetime.fromtimestamp(stat.st_mtime, tz=IST).strftime(
                        "%Y-%m-%d %H:%M"
                    ),
                }
            )
        except OSError:
            continue
    files.sort(key=lambda item: item["size_kb"], reverse=True)
    return files


def context(filters: dict | None = None) -> dict:
    filters = filters or {}
    metrics = tracker.get_metrics()
    calls = _call_rows()

    type_filter = str(filters.get("type") or "All")
    symbol_filter = str(filters.get("symbol") or "All")
    filtered = calls
    if type_filter != "All":
        filtered = [c for c in filtered if c["type"] == type_filter]
    if symbol_filter != "All":
        filtered = [c for c in filtered if c["symbol"] == symbol_filter]

    files = cache_files()
    total_kb = round(sum(item["size_kb"] for item in files), 1)
    datasets = sorted(
        {
            *(tracker.get_latest_datasets().keys()),
            *(f"Disk Cache: {item['stem']}" for item in files),
        }
    )
    symbols = sorted({c["symbol"] for c in calls if c["symbol"] != "N/A"})
    types = sorted({c["type"] for c in calls})
    by_symbol: dict[str, int] = {}
    for call in filtered:
        by_symbol[call["symbol"]] = by_symbol.get(call["symbol"], 0) + 1
    top_symbols = sorted(by_symbol.items(), key=lambda kv: kv[1], reverse=True)[:12]

    return {
        "metrics": json_safe(metrics),
        "calls": json_safe(filtered),
        "call_count": len(filtered),
        "total_calls": len(calls),
        "types": types,
        "symbols": symbols,
        "filters": {"type": type_filter, "symbol": symbol_filter},
        "cache_files": json_safe(files),
        "cache_count": len(files),
        "cache_total_kb": total_kb,
        "memory_datasets": len(tracker.get_latest_datasets()),
        "datasets": datasets,
        "requests_by_symbol": [{"symbol": s, "calls": n} for s, n in top_symbols],
        "token": token_status(),
    }


def inspect_dataset(name: str, *, full: bool = False) -> dict:
    """Load a tracked or cached dataset and return summary/audit/preview."""
    if not name:
        return {"ok": False, "error": "No dataset selected."}
    df: pd.DataFrame | None = None
    source = ""
    if name in tracker.get_latest_datasets():
        df = tracker.get_latest_datasets()[name].copy()
        source = "memory"
    elif name.startswith("Disk Cache: "):
        path = DATA_DIR / f"{name.replace('Disk Cache: ', '')}.csv"
        if path.exists():
            try:
                df = pd.read_csv(path)
                source = "disk"
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"Could not read {path.name}: {exc}"}
    if df is None or df.empty:
        return {"ok": False, "error": "Dataset is empty or no longer available."}

    if "timestamp" in df.columns:
        try:
            df["timestamp"] = (
                pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
                .dt.tz_convert(IST)
            )
            df = df.dropna(subset=["timestamp"]).sort_values("timestamp")
        except Exception:
            pass

    total_rows = len(df)
    truncated = False
    if full and total_rows > 2000:
        df = pd.concat([df.head(1000), df.tail(1000)])
        truncated = True
    preview = df if full else (pd.concat([df.head(5), df.tail(5)]) if len(df) > 10 else df)
    rows = []
    for record in preview.to_dict(orient="records"):
        clean = {}
        for key, value in record.items():
            if isinstance(value, pd.Timestamp):
                clean[key] = value.strftime("%Y-%m-%d %H:%M")
            else:
                clean[key] = json_safe(value)
        rows.append(clean)

    trend = []
    if "close" in df.columns and "timestamp" in df.columns:
        sample = df.tail(320)
        trend = [
            {"t": ts.strftime("%d %b %H:%M") if hasattr(ts, "strftime") else str(ts), "c": float(close)}
            for ts, close in zip(sample["timestamp"], sample["close"])
            if pd.notna(close)
        ]

    timestamps = df["timestamp"] if "timestamp" in df.columns else None
    audit = {
        "nulls": int(df.isnull().sum().sum()),
        "duplicates": int(df.duplicated(subset=["timestamp"]).sum()) if timestamps is not None else 0,
        "sorted": bool(timestamps.is_monotonic_increasing) if timestamps is not None else False,
        "timezone": "IST / Asia/Kolkata",
    }
    summary = {
        "rows": int(total_rows),
        "latest_close": to_float(df["close"].iloc[-1]) if "close" in df.columns else None,
        "low": to_float(df["low"].min()) if "low" in df.columns else None,
        "high": to_float(df["high"].max()) if "high" in df.columns else None,
        "from": str(timestamps.iloc[0])[:10] if timestamps is not None else "N/A",
        "to": str(timestamps.iloc[-1])[:10] if timestamps is not None else "N/A",
    }
    return {
        "ok": True,
        "name": name,
        "source": source,
        "columns": list(df.columns),
        "summary": json_safe(summary),
        "audit": audit,
        "rows": rows,
        "full": full,
        "truncated": truncated,
        "trend": trend,
    }


def test_call(symbol: str, unit: str = "days", interval: int = 1) -> dict:
    """One live Upstox request to prove the token and connectivity."""
    from data_loader import fetch_historical, fetch_intraday

    if token_status() == "missing":
        return {"ok": False, "error": "UPSTOX_ACCESS_TOKEN is missing in .env."}
    symbol = str(symbol or "").strip().upper()
    if not symbol:
        return {"ok": False, "error": "Choose a symbol."}
    key = get_resolver().resolve(symbol)
    if not key:
        return {"ok": False, "error": f"Could not resolve an instrument key for {symbol}."}

    started = time.time()
    try:
        if unit == "days":
            end = datetime.now(IST).date()
            start = end - timedelta(days=7)
            df = fetch_historical(key, symbol, unit, int(interval), start, end, no_cache=True)
        else:
            df = fetch_intraday(key, symbol, unit, int(interval))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    elapsed = round((time.time() - started) * 1000, 1)
    return {
        "ok": True,
        "symbol": symbol,
        "candles": int(len(df)),
        "latency_ms": elapsed,
        "message": f"Received {len(df)} candles for {symbol} in {elapsed:.0f} ms.",
    }


def clear_log() -> None:
    tracker.clear()


__all__ = ["context", "inspect_dataset", "test_call", "clear_log", "cache_files"]
