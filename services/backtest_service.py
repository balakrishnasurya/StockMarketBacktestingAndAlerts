"""Backtest orchestration for the Flask API."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd

from backtest.engine import run_backtest
from config import DEFAULT_CAPITAL, DEFAULT_QTY, RESULTS_DIR
from services.common import (
    get_resolver,
    ist_now,
    json_safe,
    local_symbol_df,
    to_float,
)
from services.store import load_watchlist
from strategies import get_display_name, list_strategies, load_strategy

INTRADAY_STRATEGIES = frozenset(
    {
        "three_candle_bullish",
        "vwap_bullish",
        "h1_pyramid",
        "h2_confirm_extend",
        "h3_aplus_confluence",
        "h4_trend_runner",
        "h5_adaptive_master",
    }
)


def _strategy_ids() -> list[str]:
    return [sid for sid, _ in list_strategies()]


def cached_symbols() -> list[str]:
    out = []
    for symbol in load_watchlist():
        df, _tf = local_symbol_df(symbol)
        if not df.empty:
            out.append(symbol)
    return out


def saved_result_files() -> list[dict]:
    if not RESULTS_DIR.exists():
        return []
    files = []
    for path in sorted(RESULTS_DIR.glob("*_trades.csv")):
        try:
            stamp = datetime.fromtimestamp(path.stat().st_mtime).strftime("%d %b %H:%M")
        except OSError:
            stamp = ""
        files.append({"name": path.name, "size_kb": round(path.stat().st_size / 1024, 1), "modified": stamp})
    return files


def _parse_date(value: Any, fallback: date) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return fallback


def _run_kwargs(strategy_id: str) -> dict:
    if strategy_id in INTRADAY_STRATEGIES:
        return {"mode": "INTRADAY_5M", "direction_bias": "BULLISH"}
    return {}


def _serialise_trades(trades: list[dict]) -> list[dict]:
    clean = []
    for trade in trades:
        item = dict(trade)
        for key in ("entry_time", "exit_time"):
            value = item.get(key)
            if isinstance(value, (pd.Timestamp, datetime, date)):
                item[key] = value.isoformat()
            elif value is not None:
                item[key] = str(value)
        clean.append(json_safe(item))
    return clean


def _metrics_with_factor(metrics: dict, trades: list[dict]) -> dict:
    wins = [float(t.get("net_pnl") or 0) for t in trades if float(t.get("net_pnl") or 0) > 0]
    losses = [float(t.get("net_pnl") or 0) for t in trades if float(t.get("net_pnl") or 0) < 0]
    gross_w, gross_l = sum(wins), abs(sum(losses))
    metrics = dict(metrics)
    metrics["sum_wins"] = round(gross_w, 2)
    metrics["sum_losses"] = round(-gross_l, 2)
    metrics["profit_factor"] = (
        round(gross_w / gross_l, 2) if gross_l else (None if gross_w == 0 else "inf")
    )
    return metrics


def run(payload: dict, progress=None) -> dict:
    """Run a backtest from a JSON request payload."""
    progress = progress or (lambda *_: None)
    strategy_id = str(payload.get("strategy") or "").strip()
    if strategy_id not in _strategy_ids():
        raise ValueError(f"Unknown strategy '{strategy_id}'.")

    symbol = str(payload.get("symbol") or "").strip().upper()
    if not symbol:
        raise ValueError("Enter a symbol.")

    settings_unit = payload.get("unit") or "minutes"
    unit = str(settings_unit)
    try:
        interval = max(1, int(payload.get("interval") or 5))
    except (TypeError, ValueError):
        interval = 5

    capital = float(to_float(payload.get("capital"), DEFAULT_CAPITAL) or DEFAULT_CAPITAL)
    try:
        qty = max(1, int(payload.get("qty") or DEFAULT_QTY))
    except (TypeError, ValueError):
        qty = DEFAULT_QTY

    today = ist_now().date()
    from_day = _parse_date(payload.get("from"), today - timedelta(days=365))
    to_day = _parse_date(payload.get("to"), today)
    if from_day > to_day:
        raise ValueError("'From' date must be before 'To' date.")

    source = "live"
    df: pd.DataFrame
    if payload.get("use_cache") and not payload.get("no_cache"):
        df, _tf = local_symbol_df(symbol)
        if df.empty:
            raise ValueError(f"No cached candles for {symbol}. Run a live backtest or a scan first.")
        source = "cache"
        progress(45.0, f"Replaying {len(df):,} cached candles for {symbol}…")
    else:
        from data_loader import fetch_historical

        key = get_resolver().resolve(symbol)
        manual_key = str(payload.get("manual_key") or "").strip()
        if manual_key:
            get_resolver().set_manual_key(symbol, manual_key)
            key = manual_key
        if not key:
            raise ValueError(
                f"Symbol '{symbol}' not found in the NSE instrument master. "
                "Add a manual instrument key in the form."
            )
        progress(25.0, f"Fetching {symbol} candles ({from_day} → {to_day})…")
        df = fetch_historical(
            key,
            symbol,
            unit,
            interval,
            from_day,
            to_day,
            no_cache=bool(payload.get("no_cache")),
        )
        if df is None or df.empty:
            raise ValueError("No candle data returned for the selected range.")
        progress(55.0, f"Fetched {len(df):,} candles · simulating {get_display_name(strategy_id)}…")

    result = run_backtest(
        df,
        strategy_id,
        capital=capital,
        qty=qty,
        symbol=symbol,
        **_run_kwargs(strategy_id),
    )
    progress(90.0, "Computing metrics and equity curve…")
    trades = _serialise_trades(result.get("trades") or [])
    metrics = _metrics_with_factor(result.get("metrics") or {}, trades)
    return {
        "ok": True,
        "symbol": symbol,
        "strategy": strategy_id,
        "strategy_name": get_display_name(strategy_id),
        "source": source,
        "candles": int(len(df)),
        "capital": capital,
        "qty": qty,
        "from": from_day.isoformat(),
        "to": to_day.isoformat(),
        "unit": unit,
        "interval": interval,
        "metrics": json_safe(metrics),
        "trades": trades,
        "equity_curve": json_safe(result.get("equity_curve") or []),
    }


def start_job(payload: dict) -> dict:
    from services.jobs import start_job

    symbol = str(payload.get("symbol") or "").upper()
    return start_job("backtest", f"Backtesting {symbol}", lambda progress: run(payload, progress))


def page_context() -> dict:
    return {
        "strategies": [
            {"id": sid, "name": name, "intraday": sid in INTRADAY_STRATEGIES}
            for sid, name in list_strategies()
        ],
        "watchlist": load_watchlist(),
        "cached_symbols": cached_symbols(),
        "saved_results": saved_result_files(),
        "default_capital": DEFAULT_CAPITAL,
        "default_qty": DEFAULT_QTY,
        "today": ist_now().date().isoformat(),
        "year_ago": (ist_now().date() - timedelta(days=365)).isoformat(),
    }


__all__ = [
    "INTRADAY_STRATEGIES",
    "cached_symbols",
    "saved_result_files",
    "run",
    "start_job",
    "page_context",
]
