"""Trade Journal page model + sync job.

The journal itself lives in ``journal.py`` (persistence, setup rebuilding,
outcome settlement). This module only filters/aggregates for the UI.
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta
from typing import Any, Iterable

from config import IST, JOURNAL_FILE
from journal import load_journal, save_journal, summary_stats, sync_journal_multi
from services.common import fmt_money, get_resolver, ist_now, json_safe
from services.labels import (
    JOURNAL_PRESETS,
    JOURNAL_TARGET_OUTCOMES,
    outcome_chip,
    outcome_tier,
    side_chip,
    zone_chip,
)
from services.store import (
    journal_notional,
    load_settings,
    load_watchlist,
    save_settings,
    tracked_strategy_ids,
)
from strategies import get_display_name

TARGET_OUTCOMES = JOURNAL_TARGET_OUTCOMES


def preset_range(
    preset: str,
    custom_start: Any = None,
    custom_end: Any = None,
) -> tuple[date | None, date | None]:
    """Return (start, end); start=None means 'all available'."""
    today = ist_now().date()
    if preset == "Today":
        return today, today
    if preset == "This week":
        return today - timedelta(days=today.weekday()), today
    if preset == "Last 7 days":
        return today - timedelta(days=6), today
    if preset == "Last 30 days":
        return today - timedelta(days=29), today
    if preset == "Custom":
        start = _parse_day(custom_start) or (today - timedelta(days=6))
        end = _parse_day(custom_end) or today
        return (start, end) if start <= end else (end, start)
    return None, None


def _parse_day(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def weekdays(start: date | None, end: date | None) -> list[date]:
    if start is None or end is None:
        return []
    days = []
    cursor = start
    while cursor <= end:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def filter_entries(
    entries: Iterable[dict],
    start: date | None,
    end: date | None,
    strategy: str = "__all__",
) -> list[dict]:
    out = []
    for entry in entries:
        day = _parse_day(entry.get("date")) or _entry_day(entry)
        if start is not None and (day is None or day < start):
            continue
        if end is not None and (day is None or day > end):
            continue
        if strategy and strategy != "__all__" and entry.get("strategy") != strategy:
            continue
        out.append(entry)
    return out


def _entry_day(entry: dict) -> date | None:
    try:
        return datetime.fromisoformat(str(entry.get("entry_time"))).date()
    except (TypeError, ValueError):
        return None


def _tier_for_row(entry: dict) -> str:
    net = entry.get("net_pnl")
    stops = 1 if entry.get("outcome") == "SL_HIT" else 0
    targets = 1 if entry.get("outcome") in TARGET_OUTCOMES else 0
    try:
        value = float(net or 0)
    except (TypeError, ValueError):
        value = 0.0
    if value > 0 and targets and not stops:
        return "tp2"
    if value > 0:
        return "profit"
    if value < 0 and stops:
        return "sl"
    if value < 0:
        return "loss"
    return "flat"


def _tier_for_net(net: Any, targets: int = 0, stops: int = 0) -> str:
    try:
        value = float(net or 0)
    except (TypeError, ValueError):
        value = 0.0
    if value > 0 and targets and not stops:
        return "tp2"
    if value > 0:
        return "profit"
    if value < 0 and stops:
        return "sl"
    if value < 0:
        return "loss"
    return "flat"


def page_context(args: dict | None = None) -> dict:
    args = args or {}
    entries_all = load_journal()
    settings = load_settings()
    if args.get("notional"):
        try:
            notional_value = float(args["notional"])
            if notional_value >= 1000:
                settings = save_settings({"notional": notional_value})
        except (TypeError, ValueError):
            pass
    unit = settings["unit"]
    interval = int(settings["interval"])
    notional = journal_notional()
    tracked = tracked_strategy_ids()

    preset = str(args.get("preset") or "")
    if preset not in JOURNAL_PRESETS:
        preset = _default_preset(entries_all)

    strategy_options = sorted(
        {e.get("strategy") for e in entries_all if e.get("strategy")} | set(tracked)
    )
    strategy_filter = str(args.get("strategy") or "__all__")
    if strategy_filter not in strategy_options:
        strategy_filter = "__all__"

    custom_from = args.get("from") or ""
    custom_to = args.get("to") or ""
    start, end = preset_range(preset, custom_from, custom_to)
    filtered = filter_entries(entries_all, start, end, strategy_filter)
    stats = summary_stats(filtered)
    pf = stats["profit_factor"]
    stats["profit_factor_display"] = "∞" if pf == float("inf") else (f"{pf:.2f}" if pf else "0.00")

    include_empty = preset != "All"
    if start is not None and end is not None:
        days = [
            start + timedelta(days=offset)
            for offset in range((end - start).days + 1)
            if (start + timedelta(days=offset)).weekday() < 5
        ]
    else:
        days = sorted(
            {_parse_day(e.get("date")) for e in filtered if _parse_day(e.get("date"))}
        )

    day_rows: list[dict] = []
    cumulative = 0.0
    for day in days:
        day_entries = [e for e in filtered if str(e.get("date")) == day.isoformat()]
        if not day_entries and not include_empty:
            continue
        day_stats = summary_stats(day_entries)
        cumulative += day_stats["net"]
        row_net = day_stats["net"]
        day_rows.append(
            {
                "date": day.isoformat(),
                "date_short": day.strftime("%d %b"),
                "day": day.strftime("%a"),
                "setups": day_stats["count"],
                "targets": day_stats["targets"],
                "stops": day_stats["stops"],
                "win_rate": round(day_stats["win_rate"], 0),
                "eod_profit": sum(1 for e in day_entries if e.get("eod_zone") == "PROFIT"),
                "eod_loss": sum(1 for e in day_entries if e.get("eod_zone") == "LOSS"),
                "open": day_stats["open"],
                "gross": round(day_stats["gross"], 2),
                "costs": round(day_stats["costs"], 2),
                "net": round(row_net, 2),
                "cumulative": round(cumulative, 2),
                "tier": _tier_for_net(row_net, day_stats["targets"], day_stats["stops"]),
            }
        )

    outcome_filter = str(args.get("outcome") or "All")
    search = str(args.get("search") or "").strip().upper()
    log_entries = [e for e in filtered if _outcome_match(e, outcome_filter)]
    if search:
        log_entries = [e for e in log_entries if search in str(e.get("symbol") or "").upper()]
    log_entries.sort(
        key=lambda e: (str(e.get("date")), str(e.get("entry_time"))), reverse=True
    )

    log_rows = []
    for entry in log_entries:
        net = entry.get("net_pnl")
        log_rows.append(
            {
                "id": entry.get("id"),
                "date": str(entry.get("date") or ""),
                "time": str(entry.get("entry_time") or "")[11:16],
                "symbol": entry.get("symbol"),
                "side": entry.get("side"),
                "side_chip": side_chip(entry.get("side")),
                "strategy": entry.get("strategy"),
                "strategy_name": entry.get("strategy_name")
                or get_display_name(str(entry.get("strategy") or "")),
                "entry": entry.get("entry_price"),
                "stop": entry.get("stop_loss"),
                "tp1": entry.get("tp1"),
                "tp2": entry.get("tp2"),
                "qty": entry.get("qty"),
                "outcome": entry.get("outcome_label") or "Awaiting result",
                "outcome_chip": outcome_chip(entry.get("outcome_label")),
                "exit": entry.get("exit_price"),
                "exit_reason": str(entry.get("exit_reason") or "—").replace("_", " ").title(),
                "gross": entry.get("gross_pnl"),
                "costs": entry.get("costs"),
                "net": net,
                "tier": outcome_tier(
                    entry.get("outcome"),
                    bool(entry.get("settled", True)),
                    net,
                    entry.get("exit_reason", ""),
                ),
                "eod_zone": entry.get("eod_zone") or "—",
                "eod_zone_chip": zone_chip(entry.get("eod_zone")),
                "eod_pct": entry.get("eod_move_pct"),
                "mfe": entry.get("mfe"),
                "mae": entry.get("mae"),
                "source": entry.get("source") or "sync",
                "settled": bool(entry.get("settled")),
                "ambiguous": bool(entry.get("ambiguous")),
                "eod_profit": entry.get("outcome") == "EOD_PROFIT",
                "eod_loss": entry.get("outcome") == "EOD_LOSS",
            }
        )

    symbol_rows = []
    for symbol in sorted({e.get("symbol") for e in filtered if e.get("symbol")}):
        sub = [e for e in filtered if e.get("symbol") == symbol]
        sub_stats = summary_stats(sub)
        symbol_rows.append(
            {
                "symbol": symbol,
                "setups": sub_stats["count"],
                "targets": sub_stats["targets"],
                "stops": sub_stats["stops"],
                "win_rate": round(sub_stats["win_rate"], 0),
                "net": round(sub_stats["net"], 2),
                "tier": _tier_for_net(sub_stats["net"], sub_stats["targets"], sub_stats["stops"]),
            }
        )
    symbol_rows.sort(key=lambda item: item["net"], reverse=True)

    strategy_rows = []
    for sid in sorted({e.get("strategy") for e in filtered if e.get("strategy")}):
        sub = [e for e in filtered if e.get("strategy") == sid]
        sub_stats = summary_stats(sub)
        strategy_rows.append(
            {
                "strategy": sid,
                "strategy_name": get_display_name(sid),
                "setups": sub_stats["count"],
                "targets": sub_stats["targets"],
                "stops": sub_stats["stops"],
                "win_rate": round(sub_stats["win_rate"], 0),
                "net": round(sub_stats["net"], 2),
                "tier": _tier_for_net(sub_stats["net"], sub_stats["targets"], sub_stats["stops"]),
            }
        )
    strategy_rows.sort(key=lambda item: item["net"], reverse=True)

    if preset == "All":
        sync_start = ist_now().date() - timedelta(days=6)
        sync_end = ist_now().date()
        sync_note = "All view syncs the last 7 days"
    else:
        sync_start, sync_end = start, end
        sync_note = ""
    sync_dates = weekdays(sync_start, sync_end)
    sync_capped = False
    if len(sync_dates) > 31:
        sync_dates = sync_dates[-31:]
        sync_capped = True

    resolved = get_resolver().resolve_many(load_watchlist())
    resolved_count = sum(1 for v in resolved.values() if v)
    last_sync = _last_sync_label()

    return {
        "entries_all": len(entries_all),
        "preset": preset,
        "presets": JOURNAL_PRESETS,
        "start": start.isoformat() if start else "",
        "end": end.isoformat() if end else "",
        "custom_from": custom_from or (start.isoformat() if start else ""),
        "custom_to": custom_to or (end.isoformat() if end else ""),
        "strategy_filter": strategy_filter,
        "strategy_options": [
            {"id": sid, "name": get_display_name(sid)} for sid in strategy_options
        ],
        "notional": notional,
        "unit": unit,
        "interval": interval,
        "tracked_count": len(tracked),
        "filtered_count": len(filtered),
        "stats": json_safe(stats),
        "day_rows": day_rows,
        "log_rows": json_safe(log_rows),
        "log_count": len(log_rows),
        "outcome_filter": outcome_filter,
        "search": search,
        "symbol_rows": symbol_rows,
        "strategy_rows": strategy_rows,
        "sync_dates": [d.isoformat() for d in sync_dates],
        "sync_count": len(sync_dates),
        "sync_symbols": resolved_count,
        "sync_note": sync_note,
        "sync_capped": sync_capped,
        "last_sync": last_sync,
        "journal_file": str(JOURNAL_FILE),
        "has_entries": bool(entries_all),
        "targets": stats["targets"],
        "stops": stats["stops"],
        "open": stats["open"],
        "gross": round(stats["gross"], 2),
        "costs": round(stats["costs"], 2),
        "net": round(stats["net"], 2),
        "avg": round(stats["avg"], 2),
        "win_rate": round(stats["win_rate"], 1),
        "tp_rate": round(stats["tp_rate"], 1),
    }


def _default_preset(entries: list[dict]) -> str:
    if not entries:
        return "This week"
    today = ist_now().date()
    week_start = today - timedelta(days=today.weekday())
    month_start = today - timedelta(days=29)
    have_week = any(str(e.get("date") or "") >= week_start.isoformat() for e in entries)
    have_month = any(str(e.get("date") or "") >= month_start.isoformat() for e in entries)
    return "This week" if have_week else ("Last 30 days" if have_month else "All")


def _outcome_match(entry: dict, outcome_filter: str) -> bool:
    outcome = entry.get("outcome")
    if outcome_filter == "Targets" and outcome not in TARGET_OUTCOMES:
        return False
    if outcome_filter == "SL" and outcome != "SL_HIT":
        return False
    if outcome_filter == "EOD Profit" and outcome != "EOD_PROFIT":
        return False
    if outcome_filter == "EOD Loss" and outcome != "EOD_LOSS":
        return False
    if outcome_filter == "Open" and entry.get("settled"):
        return False
    if outcome_filter == "Ambiguous" and not entry.get("ambiguous"):
        return False
    return True


def today_session_rows(limit: int = 60) -> dict:
    """Today's journal rows with their one-per-stock Role (Alerts strip)."""
    import selection

    today = ist_now().date().isoformat()
    entries = [e for e in load_journal() if str(e.get("date") or "") == today]
    roles = {
        entry.get("id"): role
        for entry, role in selection.classify(entries, selection.BOOK_STOCK)
    }
    rows = []
    for entry in sorted(
        entries, key=lambda e: str(e.get("entry_time") or ""), reverse=True
    )[:limit]:
        net = entry.get("net_pnl")
        role = roles.get(entry.get("id"), "active")
        rows.append(
            {
                "id": entry.get("id"),
                "time": str(entry.get("entry_time") or "")[11:16],
                "symbol": entry.get("symbol"),
                "strategy": entry.get("strategy_name")
                or get_display_name(str(entry.get("strategy") or "")),
                "side": entry.get("side"),
                "side_chip": side_chip(entry.get("side")),
                "entry": entry.get("entry_price"),
                "outcome": entry.get("outcome_label") or "Awaiting result",
                "outcome_chip": outcome_chip(entry.get("outcome_label")),
                "net": net,
                "tier": outcome_tier(
                    entry.get("outcome"),
                    bool(entry.get("settled", True)),
                    net,
                    entry.get("exit_reason", ""),
                ),
                "role": role,
                "role_label": {"active": "ACTIVE", "duplicate": "DUPLICATE", "confirmation": "CONFIRM"}.get(
                    role, "ACTIVE"
                ),
                "role_css": {"active": "new", "duplicate": "missed", "confirmation": "armed"}.get(
                    role, "neutral"
                ),
            }
        )
    return {
        "date": today,
        "rows": rows,
        "count": len(entries),
        "active": sum(1 for row in rows if row["role"] == "active"),
        "duplicate": sum(1 for row in rows if row["role"] == "duplicate"),
        "confirmation": sum(1 for row in rows if row["role"] == "confirmation"),
    }


def _last_sync_label() -> str:
    """When the journal file was last written (proxy for 'last sync')."""
    try:
        if JOURNAL_FILE.exists():
            return datetime.fromtimestamp(JOURNAL_FILE.stat().st_mtime, tz=IST).strftime(
                "%d %b %H:%M IST"
            )
    except OSError:
        pass
    return ""


def run_sync(dates: list[str], progress=None) -> dict:
    """Rebuild + settle the journal for the given session dates."""
    progress = progress or (lambda *_: None)
    settings = load_settings()
    unit = settings["unit"]
    interval = int(settings["interval"])
    strategy_ids = tracked_strategy_ids()
    watchlist = load_watchlist()
    resolved = get_resolver().resolve_many(watchlist)
    if not resolved:
        raise RuntimeError("Watchlist is empty.")
    if not strategy_ids:
        raise RuntimeError("No strategies are tracked.")

    parsed: list[date] = []
    for value in dates:
        day = _parse_day(value)
        if day is not None:
            parsed.append(day)
    if not parsed:
        raise RuntimeError("No weekdays to sync in this range.")

    progress(2.0, f"Rebuilding {len(parsed)} day(s) × {len(strategy_ids)} engines…")

    def on_progress(idx: int, total: int, symbol: str, message: str) -> None:
        pct = 4.0 + (float(idx) / max(float(total), 1.0)) * 92.0
        progress(pct, message)

    summary = sync_journal_multi(
        resolved,
        parsed,
        strategy_ids,
        unit,
        interval,
        notional=journal_notional(),
        progress=on_progress,
    )
    progress(100.0, "Journal rebuilt and settled.")
    summary["synced_at"] = ist_now().isoformat()
    return json_safe(summary)


def start_sync_job(dates: list[str]) -> dict:
    from services.jobs import start_job

    return start_job(
        "journal_sync",
        f"Syncing {len(dates)} day(s)",
        lambda progress: run_sync(dates, progress),
    )


def export_csv(rows: list[dict] | None = None) -> str:
    """CSV of the current log rows (stable column order, BOM-friendly)."""
    rows = rows or page_context().get("log_rows", [])
    columns = [
        ("date", "Date"),
        ("time", "Time"),
        ("symbol", "Symbol"),
        ("strategy_name", "Strategy"),
        ("side", "Signal"),
        ("entry", "Entry"),
        ("stop", "SL"),
        ("tp1", "TP1"),
        ("tp2", "TP2"),
        ("qty", "Qty"),
        ("outcome", "Outcome"),
        ("exit", "Exit"),
        ("exit_reason", "Exit Reason"),
        ("gross", "Gross"),
        ("costs", "Costs"),
        ("net", "Net P&L"),
        ("eod_zone", "EOD Zone"),
        ("eod_pct", "EOD %"),
        ("mfe", "MFE"),
        ("mae", "MAE"),
        ("source", "Source"),
    ]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([label for _, label in columns])
    for row in rows:
        writer.writerow([row.get(key) for key, _ in columns])
    return "\ufeff" + buffer.getvalue()


def clear_journal() -> None:
    save_journal([])


__all__ = [
    "page_context",
    "preset_range",
    "weekdays",
    "filter_entries",
    "run_sync",
    "start_sync_job",
    "export_csv",
    "clear_journal",
]
