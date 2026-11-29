"""Watchlist scanning: orchestration, alert history and journal logging."""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Callable

from config import IST
from data_loader import fetch_historical, fetch_intraday
from scanner import is_market_open, scan_watchlist_multi
from services.common import get_resolver, iso, ist_now, json_safe, to_float
from services.labels import (
    STATUS_LABELS,
    scan_status_tier,
    side_chip,
    status_priority,
)
from services.store import (
    append_alert_history,
    journal_notional,
    load_settings,
    load_watchlist,
    save_last_scan,
    tracked_strategy_ids,
)
from strategies import get_display_name

ProgressFn = Callable[[float, str], None]


def _noop(_percent: float, _message: str) -> None:
    return None


def _enrich(result: dict) -> dict:
    """Add display metadata the templates/JS need to one scan row."""
    item = dict(result)
    strategy = str(item.get("strategy") or "")
    item["strategy_name"] = get_display_name(strategy) if strategy else ""
    status_key = str(item.get("status") or "none")
    item["tier"] = scan_status_tier(status_key)
    item["status_label"] = STATUS_LABELS.get(status_key, status_key.replace("_", " ").upper())
    item["side_meta"] = side_chip(item.get("side"))
    item["price"] = to_float(item.get("price"))
    item["entry_price"] = to_float(item.get("entry_price"))
    item["stop_loss"] = to_float(item.get("stop_loss"))
    item["tp1"] = to_float(item.get("tp1"))
    item["tp2"] = to_float(item.get("tp2"))
    return item


def counts_for(results: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for item in results:
        key = str(item.get("status") or "none")
        counts[key] = counts.get(key, 0) + 1
    counts["actionable"] = sum(
        counts.get(key, 0) for key in ("NEW", "ARMED", "already_alerted")
    )
    counts["issues"] = sum(
        counts.get(key, 0) for key in ("error", "insufficient_data", "no_candles")
    )
    counts["total"] = len(results)
    counts["symbols"] = len({item.get("symbol") for item in results if item.get("symbol")})
    return counts


def run_scan(
    progress: ProgressFn | None = None,
    *,
    now: datetime | None = None,
) -> dict:
    """Run one full multi-strategy scan and persist alerts + journal rows."""
    progress = progress or _noop
    scan_time = now or ist_now()
    settings = load_settings()
    unit = settings["unit"]
    interval = int(settings["interval"])
    strategy_ids = tracked_strategy_ids()
    watchlist = load_watchlist()
    resolver = get_resolver()
    resolved = resolver.resolve_many(watchlist)

    if not resolved:
        raise RuntimeError("Watchlist is empty — add symbols on the Alerts page.")
    from config import token_status

    if token_status() == "missing":
        raise RuntimeError("Set UPSTOX_ACCESS_TOKEN in .env before scanning.")

    total = len(resolved)
    progress(1.0, f"Scanning {total} symbols × {len(strategy_ids)} engines ({unit} {interval})…")

    def on_progress(idx: int, total_count: int, symbol: str, message: str, _result) -> None:
        pct = 3.0 + (float(idx) / max(float(total_count), 1.0)) * 82.0
        progress(pct, message)

    started = time.time()
    results_by_strategy = scan_watchlist_multi(
        symbols=resolved,
        strategy_ids=strategy_ids,
        unit=unit,
        interval=interval,
        fetch_historical_fn=fetch_historical,
        fetch_intraday_fn=fetch_intraday,
        now=scan_time,
        progress_callback=on_progress,
        progress_strategy=strategy_ids[0] if strategy_ids else None,
    )
    elapsed = round(time.time() - started, 2)

    raw_results: list[dict] = []
    for sid in strategy_ids:
        raw_results.extend(results_by_strategy.get(sid, []))
    raw_results.sort(
        key=lambda r: (
            status_priority(r.get("status")),
            str(r.get("symbol") or ""),
            str(r.get("strategy") or ""),
        )
    )

    progress(88.0, "Persisting alerts and journal rows…")

    # Alert history — only genuinely new triggers, de-duplicated by candle.
    new_items = [
        {"time": scan_time.isoformat(), **item}
        for item in raw_results
        if item.get("status") == "NEW"
    ]
    alerts_added = append_alert_history(new_items)

    # Journal logging must never break a live scan.
    journal_added = journal_updated = 0
    try:
        from journal import record_multi_scan_alerts

        journal_payload = {
            sid: results_by_strategy.get(sid, [])
            for sid in strategy_ids
            if results_by_strategy.get(sid)
        }
        journal_added, journal_updated = record_multi_scan_alerts(
            journal_payload,
            scan_time,
            unit,
            interval,
            notional=journal_notional(),
        )
    except Exception:
        pass

    counts = counts_for(raw_results)
    snapshot = {
        "at": scan_time.isoformat(),
        "unit": unit,
        "interval": interval,
        "strategies": strategy_ids,
        "results": json_safe(raw_results),
        "counts": counts,
        "elapsed": elapsed,
        "alerts_added": alerts_added,
        "journal_added": journal_added,
        "journal_updated": journal_updated,
        "market_open": is_market_open(scan_time),
        "watchlist_size": len(resolved),
    }
    save_last_scan(snapshot)
    progress(100.0, f"Scan complete — {counts['total']} evaluations in {elapsed}s")
    return snapshot


def start_scan_job() -> dict:
    from services.jobs import start_job

    return start_job("scan", "Scanning watchlist", run_scan)


def scan_view(snapshot: dict | None = None) -> dict | None:
    """Enrich a stored scan snapshot for rendering."""
    from services.store import load_last_scan

    snapshot = snapshot or load_last_scan()
    if not isinstance(snapshot, dict) or not snapshot.get("results"):
        return None
    view = dict(snapshot)
    view["results"] = [_enrich(item) for item in snapshot.get("results", [])]
    view["counts"] = snapshot.get("counts") or counts_for(snapshot.get("results", []))
    view["at_display"] = _at_display(snapshot.get("at"))
    return view


def _at_display(value: Any) -> str:
    try:
        stamp = datetime.fromisoformat(str(value))
        return stamp.astimezone(IST).strftime("%d %b · %H:%M:%S IST")
    except Exception:
        return str(value or "")


def alert_history_view() -> list[dict]:
    """Persisted alert history prepared for the table (newest first)."""
    from services.store import load_alert_history

    rows = []
    for item in reversed(load_alert_history()):
        row = _enrich(item)
        row["time_display"] = _at_display(item.get("time"))
        rows.append(row)
    return rows


__all__ = [
    "counts_for",
    "run_scan",
    "start_scan_job",
    "scan_view",
    "alert_history_view",
    "iso",
]
