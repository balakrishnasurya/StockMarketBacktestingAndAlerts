"""Command Center model: market pulse, journal analytics and recent setups."""
from __future__ import annotations

from services.common import (
    get_resolver,
    json_safe,
    market_state,
    symbol_snapshot,
    timeframe_label,
)
from services.labels import outcome_chip, side_chip
from services.store import (
    load_alert_history,
    load_settings,
    load_watchlist,
    tracked_strategy_ids,
)
from strategies import get_display_name
from config import MAX_WATCHLIST
from journal import load_journal, summary_stats


def _equity_curve(entries: list[dict], limit: int = 120) -> list[dict]:
    ordered = sorted(
        entries,
        key=lambda entry: (str(entry.get("date") or ""), str(entry.get("entry_time") or "")),
    )
    running = 0.0
    rows = []
    for index, entry in enumerate(ordered, start=1):
        net = float(entry.get("net_pnl") or 0.0)
        running += net
        rows.append(
            {
                "n": index,
                "label": f"#{index} {entry.get('symbol', '')}",
                "date": str(entry.get("date") or ""),
                "pnl": round(net, 2),
                "cumulative": round(running, 2),
            }
        )
    return rows[-limit:]


def context() -> dict:
    watchlist = load_watchlist()
    resolver = get_resolver()
    resolved = resolver.resolve_many(watchlist)
    snapshots = []
    for symbol in watchlist[:8]:
        snapshot = symbol_snapshot(symbol)
        snapshot["resolved"] = bool(resolved.get(symbol))
        snapshots.append(snapshot)
    cached_symbols = [item["symbol"] for item in snapshots if item.get("cached")]
    if not cached_symbols:
        cached_symbols = [item["symbol"] for item in snapshots if item.get("resolved")]

    journal = load_journal()
    stats = summary_stats(journal)
    pf = stats["profit_factor"]
    settings = load_settings()
    tracked = tracked_strategy_ids()
    alert_history = load_alert_history()

    leaderboard = []
    for sid in sorted({entry.get("strategy") for entry in journal if entry.get("strategy")}):
        sub = [entry for entry in journal if entry.get("strategy") == sid]
        sub_stats = summary_stats(sub)
        leaderboard.append(
            {
                "id": sid,
                "name": get_display_name(sid),
                "net": round(sub_stats["net"], 2),
                "setups": sub_stats["count"],
            }
        )
    leaderboard.sort(key=lambda row: row["net"], reverse=True)

    recent = []
    for entry in sorted(
        journal,
        key=lambda item: (str(item.get("date") or ""), str(item.get("entry_time") or "")),
        reverse=True,
    )[:6]:
        net = float(entry.get("net_pnl") or 0.0)
        recent.append(
            {
                "symbol": entry.get("symbol"),
                "strategy": entry.get("strategy_name")
                or get_display_name(str(entry.get("strategy") or "")),
                "side": entry.get("side"),
                "side_chip": side_chip(entry.get("side")),
                "time": str(entry.get("entry_time") or "")[:16].replace("T", " "),
                "entry": entry.get("entry_price"),
                "stop": entry.get("stop_loss"),
                "tp1": entry.get("tp1"),
                "pnl": net,
                "settled": bool(entry.get("settled")),
                "outcome": entry.get("outcome_label") or "In Progress",
                "outcome_chip": outcome_chip(entry.get("outcome_label")),
                "tone": "pos" if net > 0 else ("neg" if net < 0 else "flat"),
            }
        )

    equity = _equity_curve(journal)
    return {
        "watchlist": watchlist,
        "watchlist_count": len(watchlist),
        "max_watchlist": MAX_WATCHLIST,
        "resolved_count": sum(1 for value in resolved.values() if value),
        "unresolved": [symbol for symbol, key in resolved.items() if not key],
        "snapshots": json_safe(snapshots),
        "cached_count": sum(1 for item in snapshots if item.get("cached")),
        "cached_symbols": cached_symbols[:12],
        "tracked_count": len(tracked),
        "tracked": [{"id": sid, "name": get_display_name(sid)} for sid in tracked],
        "engine": settings.get("engine"),
        "engine_name": get_display_name(str(settings.get("engine") or "")),
        "timeframe": timeframe_label(settings.get("interval"), settings.get("unit")),
        "unit": settings.get("unit"),
        "interval": settings.get("interval"),
        "journal_count": stats["count"],
        "targets": stats["targets"],
        "stops": stats["stops"],
        "open_count": stats["open"],
        "win_rate": round(stats["win_rate"], 1),
        "tp_rate": round(stats["tp_rate"], 1),
        "net": round(stats["net"], 2),
        "gross": round(stats["gross"], 2),
        "avg": round(stats["avg"], 2),
        "profit_factor": "∞" if pf == float("inf") else (f"{pf:.2f}" if pf else "—"),
        "profit_factor_tone": "pos" if pf > 1 else ("neg" if pf and pf < 1 else "flat"),
        "equity": equity,
        "leaderboard": leaderboard,
        "recent": recent,
        "alert_count": len(alert_history),
        "has_journal": bool(journal),
        "is_market_open": market_state()["open"],
        "default_chart_symbol": (cached_symbols or watchlist or ["RELIANCE"])[0],
    }


__all__ = ["context"]
