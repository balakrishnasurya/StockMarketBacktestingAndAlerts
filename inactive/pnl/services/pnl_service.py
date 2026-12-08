"""Today's Position & P&L page model + trade dossier.

The arithmetic lives in :mod:`pnl_basis`; this module arranges the journal
rows into the broker-style session dashboard and the read-time A/B/C books.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pnl_basis
import selection
from config import DEFAULT_NOTIONAL, IST
from journal import entry_id as journal_entry_id
from journal import load_journal, summary_stats
from services.charts import setup_chart
from services.common import json_safe, ist_now, symbol_snapshot, to_float
from services.labels import HIT_LABELS, hit_kind, outcome_chip, side_chip, zone_chip
from services.store import journal_notional, load_settings, save_settings
from strategies import get_display_name

EXIT_LABELS = {
    "TP1_HIT": "Target 1 hit",
    "TP2_HIT": "Target 2 hit",
    "SL_HIT": "Stop-loss hit",
    "TRAILING_SL": "Trailed out at break-even",
    "SQUARE_OFF": "Squared off at the session close",
    "EOD_CLOSE": "Closed at the end of the day",
}


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _session_label(day: date, today: date) -> str:
    if day == today:
        return "Today · " + day.strftime("%a %d %b %Y")
    return day.strftime("%a %d %b %Y")


def _positions(entry: dict, mark: float | None, include_charges: bool) -> dict:
    return pnl_basis.position_metrics(entry, mark, include_charges=include_charges)


def _book_summary(views: list[tuple[dict, dict]]) -> dict:
    total = sum(view["total"] or 0.0 for _, view in views)
    invested = sum(view["notional"] for _, view in views)
    return {
        "total": total,
        "gross": sum(view["gross"] or 0.0 for _, view in views),
        "net": sum(view["net"] or 0.0 for _, view in views),
        "charges": sum(view["charges"] or 0.0 for _, view in views),
        "invested": invested,
        "rows": len(views),
        "stocks": len({str(entry.get("symbol") or "") for entry, _ in views}),
        "open": sum(1 for _, view in views if not view["settled"]),
        "return_pct": (total / invested * 100.0) if invested else None,
    }


def _return_pct(total: float, invested: float) -> float | None:
    return round(total / invested * 100.0, 2) if invested else None


def page_context(args: dict | None = None) -> dict:
    args = args or {}
    settings = load_settings()
    journal = load_journal()
    today = ist_now().date()
    notional = journal_notional()

    day_set = sorted(
        {day for day in (_day(e.get("date")) for e in journal) if day}, reverse=True
    )
    if today not in day_set:
        day_set = [today] + day_set
    has_today = any(_day(e.get("date")) == today for e in journal)
    default_day = today if (has_today or len(day_set) == 1) else day_set[1]

    selected = _day(args.get("day")) if args.get("day") else None
    session_day = selected if selected in day_set else default_day

    include_charges = args.get("charges")
    if include_charges is None:
        include_charges = bool(settings.get("pnl_include_charges"))
    else:
        include_charges = str(include_charges).lower() in ("1", "true", "yes", "on")
        if include_charges != bool(settings.get("pnl_include_charges")):
            save_settings({"pnl_include_charges": include_charges})

    book_choice = str(args.get("book") or settings.get("pnl_book") or selection.BOOK_ALL)
    if book_choice not in selection.book_keys():
        book_choice = selection.BOOK_ALL
    if book_choice != settings.get("pnl_book"):
        save_settings({"pnl_book": book_choice})

    session_entries = [e for e in journal if _day(e.get("date")) == session_day]
    session_entries.sort(key=lambda e: str(e.get("entry_time") or ""), reverse=True)

    marks: dict[str, dict] = {}

    def mark_for(symbol: str) -> dict:
        if symbol not in marks:
            snap = symbol_snapshot(symbol)
            marks[symbol] = {
                "price": to_float(snap.get("close")) if snap.get("cached") else None,
                "as_of": str(snap.get("date") or ""),
            }
        return marks[symbol]

    mark_dates: dict[str, str] = {}

    def build_views(book: str, record_marks: bool = False) -> list[tuple[dict, dict]]:
        out = []
        for entry in selection.select_entries(session_entries, book):
            symbol = str(entry.get("symbol") or "")
            if entry.get("settled"):
                out.append((entry, _positions(entry, None, include_charges)))
                continue
            mark = mark_for(symbol)
            out.append((entry, _positions(entry, mark["price"], include_charges)))
            if record_marks and mark["price"] is not None:
                mark_dates[symbol] = mark["as_of"]
        return out

    book_views = {
        key: build_views(key, record_marks=(key == book_choice))
        for key in selection.book_keys()
    }
    views = book_views[book_choice]
    summaries = {key: _book_summary(book_views[key]) for key in selection.book_keys()}

    roles = {
        key: {
            journal_entry_id(entry): role
            for entry, role in selection.classify(session_entries, key)
        }
        for key in selection.book_keys()
    }
    candle_peers: dict[tuple, list[str]] = {}
    for entry in session_entries:
        label = entry.get("strategy_name") or get_display_name(str(entry.get("strategy") or ""))
        bucket = candle_peers.setdefault(selection.setup_key(entry), [])
        if label not in bucket:
            bucket.append(label)

    ctx: dict[str, Any] = {
        "today": today.isoformat(),
        "session_day": session_day.isoformat(),
        "session_label": _session_label(session_day, today),
        "is_today": session_day == today,
        "day_options": [
            {"value": d.isoformat(), "label": _session_label(d, today)} for d in day_set
        ],
        "book": book_choice,
        "book_options": [
            {
                "id": key,
                "letter": selection.BOOK_LETTERS[key],
                "label": selection.BOOK_LABELS[key],
                "help": selection.BOOK_HELP[key],
            }
            for key in selection.book_keys()
        ],
        "include_charges": include_charges,
        "basis": "net" if include_charges else "gross",
        "basis_word": "Net" if include_charges else "Gross",
        "notional": notional,
        "journal_count": len(journal),
        "book_summaries": json_safe(summaries),
        "book_letter": selection.BOOK_LETTERS[book_choice],
        "book_label": selection.BOOK_LABELS[book_choice],
        "book_help": selection.BOOK_HELP[book_choice],
        "has_session": bool(session_entries),
        "session_count": len(session_entries),
        "latest_day": day_set[1].isoformat() if len(day_set) > 1 else "",
        "latest_day_label": _session_label(day_set[1], today) if len(day_set) > 1 else "",
        "views": [],
        "open_rows": [],
        "hit_rows": [],
        "symbol_rows": [],
        "strategy_rows": [],
        "kpis": [],
        "empty": not views,
    }

    if not views:
        return ctx

    total = sum(view["total"] or 0.0 for _, view in views)
    gross_total = sum(view["gross"] or 0.0 for _, view in views)
    net_total = sum(view["net"] or 0.0 for _, view in views)
    realised = sum(view["realised"] or 0.0 for _, view in views)
    unrealised = sum(view["unrealised"] or 0.0 for entry, view in views if not view["settled"])
    charges = sum(view["charges"] or 0.0 for _, view in views)
    invested = sum(view["notional"] for _, view in views)
    open_views = [(e, v) for e, v in views if not v["settled"]]
    closed_views = [(e, v) for e, v in views if v["settled"]]
    hits = [(e, v) for e, v in views if hit_kind(e)]
    tier_hits = {kind: sum(1 for e, _ in hits if hit_kind(e) == kind) for kind in ("TP2", "TP1", "TRAIL", "SL")}
    tp_count = tier_hits["TP2"] + tier_hits["TP1"] + tier_hits["TRAIL"]
    sl_count = tier_hits["SL"]

    ctx.update(
        {
            "total": total,
            "gross_total": gross_total,
            "net_total": net_total,
            "realised": realised,
            "unrealised": unrealised,
            "charges": charges,
            "invested": invested,
            "current_value": invested + total,
            "return_pct": _return_pct(total, invested),
            "views_count": len(views),
            "open_count": len(open_views),
            "closed_count": len(closed_views),
            "hits_count": len(hits),
            "tp_count": tp_count,
            "sl_count": sl_count,
            "hit_mix": tier_hits,
            "tone": "pos" if total > 0 else ("neg" if total < 0 else "flat"),
        }
    )

    # Open positions ledger
    for index, (entry, view) in enumerate(open_views, start=1):
        mark_date = mark_dates.get(str(entry.get("symbol") or ""), "")
        ctx["open_rows"].append(
            {
                "index": index,
                "id": entry.get("id"),
                "symbol": entry.get("symbol"),
                "strategy": entry.get("strategy_name")
                or get_display_name(str(entry.get("strategy") or "")),
                "side": entry.get("side"),
                "side_chip": side_chip(entry.get("side")),
                "entry": entry.get("entry_price"),
                "stop": entry.get("stop_loss"),
                "tp1": entry.get("tp1"),
                "qty": view["qty"],
                "notional": view["notional"],
                "mark": view["mark"],
                "mark_date": mark_date,
                "gross": view["gross_unrealised"],
                "net": view["net_unrealised"],
                "charges": view["charges"],
                "pnl": view["total"],
                "return_pct": view["return_pct"],
                "tier": "pos" if (view["total"] or 0) > 0 else ("neg" if (view["total"] or 0) < 0 else "flat"),
            }
        )

    # TP / SL hit ledger
    for index, (entry, view) in enumerate(hits, start=1):
        kind = hit_kind(entry)
        ctx["hit_rows"].append(
            {
                "index": index,
                "id": entry.get("id"),
                "symbol": entry.get("symbol"),
                "strategy": entry.get("strategy_name")
                or get_display_name(str(entry.get("strategy") or "")),
                "side": entry.get("side"),
                "side_chip": side_chip(entry.get("side")),
                "kind": kind,
                "kind_label": HIT_LABELS.get(kind, kind),
                "kind_chip": {
                    "TP2": "tp2",
                    "TP1": "tp1",
                    "TRAIL": "trail",
                    "SL": "sl",
                }.get(kind, "neutral"),
                "entry": entry.get("entry_price"),
                "stop": entry.get("stop_loss"),
                "tp1": entry.get("tp1"),
                "exit": entry.get("exit_price"),
                "exit_time": str(entry.get("exit_time") or "")[11:16],
                "exit_reason": EXIT_LABELS.get(
                    str(entry.get("exit_reason") or ""),
                    str(entry.get("exit_reason") or "—").replace("_", " ").title(),
                ),
                "qty": view["qty"],
                "pnl": view["total"],
                "gross": view["gross"],
                "net": view["net"],
                "charges": view["charges"],
                "return_pct": view["return_pct"],
                "tier": "pos" if (view["total"] or 0) > 0 else ("neg" if (view["total"] or 0) < 0 else "flat"),
            }
        )

    # Breakdown by engine / symbol
    for sid in sorted({e.get("strategy") for e, _ in views if e.get("strategy")}):
        sub = [(e, v) for e, v in views if e.get("strategy") == sid]
        sub_total = sum(v["total"] or 0 for _, v in sub)
        sub_invested = sum(v["notional"] for _, v in sub)
        ctx["strategy_rows"].append(
            {
                "id": sid,
                "name": get_display_name(sid),
                "setups": len(sub),
                "open": sum(1 for _, v in sub if not v["settled"]),
                "pnl": round(sub_total, 2),
                "return_pct": _return_pct(sub_total, sub_invested),
                "tier": "pos" if sub_total > 0 else ("neg" if sub_total < 0 else "flat"),
            }
        )
    for symbol in sorted({str(e.get("symbol")) for e, _ in views}):
        sub = [(e, v) for e, v in views if str(e.get("symbol")) == symbol]
        sub_total = sum(v["total"] or 0 for _, v in sub)
        sub_invested = sum(v["notional"] for _, v in sub)
        ctx["symbol_rows"].append(
            {
                "symbol": symbol,
                "setups": len(sub),
                "open": sum(1 for _, v in sub if not v["settled"]),
                "pnl": round(sub_total, 2),
                "return_pct": _return_pct(sub_total, sub_invested),
                "tier": "pos" if sub_total > 0 else ("neg" if sub_total < 0 else "flat"),
            }
        )
    ctx["strategy_rows"].sort(key=lambda row: row["pnl"], reverse=True)
    ctx["symbol_rows"].sort(key=lambda row: row["pnl"], reverse=True)

    # KPI tiles
    ctx["kpis"] = [
        {
            "label": f"{ctx['basis_word']} P&L",
            "value": total,
            "kind": "money",
            "tone": ctx["tone"],
            "delta": f"{ctx['return_pct']:+.2f}% on deployed" if ctx["return_pct"] is not None else "",
            "icon": "💰",
        },
        {
            "label": "Realised",
            "value": realised,
            "kind": "money",
            "tone": "pos" if realised > 0 else ("neg" if realised < 0 else "flat"),
            "delta": f"{len(closed_views)} closed",
            "icon": "✅",
        },
        {
            "label": "Unrealised",
            "value": unrealised,
            "kind": "money",
            "tone": "flat" if not open_views else ("pos" if unrealised >= 0 else "neg"),
            "delta": f"{len(open_views)} running",
            "icon": "⏳",
        },
        {
            "label": "TP Hits",
            "value": tp_count,
            "kind": "int",
            "tone": "pos" if tp_count else "flat",
            "delta": (
                f"{tier_hits['TP2']} TP2 · {tier_hits['TP1']} TP1"
                + (f" · {tier_hits['TRAIL']} trailed" if tier_hits["TRAIL"] else "")
            )
            if tp_count
            else "none yet",
            "icon": "🎯",
        },
        {
            "label": "SL Hits",
            "value": sl_count,
            "kind": "int",
            "tone": "neg" if sl_count else "flat",
            "delta": f"{sl_count} of {len(hits)} level exits" if hits else "none yet",
            "icon": "🛑",
        },
        {
            "label": "Positions",
            "value": len(views),
            "kind": "int",
            "tone": "flat",
            "delta": f"{len(open_views)} open · {len(closed_views)} closed",
            "icon": "📌",
        },
    ]

    # Book comparison effect captions
    baseline = summaries.get(selection.BOOK_ALL, {}).get("total", 0.0)
    candle = summaries.get(selection.BOOK_CANDLE, {}).get("total", 0.0)
    stock = summaries.get(selection.BOOK_STOCK, {}).get("total", 0.0)
    ctx["book_effect"] = {
        "candle_delta": round(candle - baseline, 2),
        "stock_delta": round(stock - baseline, 2),
        "candle_then_stock": round(stock - candle, 2),
        "baseline": round(baseline, 2),
        "candle": round(candle, 2),
        "stock": round(stock, 2),
    }

    # Marks whose cache is older than the session — a quiet warning in the UI.
    stale = {
        symbol: value
        for symbol, value in mark_dates.items()
        if value and value < session_day.isoformat()
    }
    ctx["stale_marks"] = json_safe(stale)
    ctx["roles"] = json_safe({key: {k: v for k, v in roles[key].items()} for key in roles})
    ctx["candle_peers"] = {
        "|".join(map(str, key)): value for key, value in candle_peers.items()
    }
    return json_safe(ctx)


# ── Trade dossier ───────────────────────────────────────────────────────


def _parse_ts(value: Any):
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value))
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=IST)
    except ValueError:
        return None


def _held(entry: dict) -> str:
    start = _parse_ts(entry.get("entry_time"))
    if start is None:
        return "—"
    end = _parse_ts(entry.get("exit_time"))
    if end is None:
        if entry.get("settled"):
            return "—"
        end = ist_now()
    minutes = max(int((end - start).total_seconds() // 60), 0)
    if minutes >= 60:
        return f"{minutes // 60}h {minutes % 60:02d}m"
    return f"{minutes}m"


def _fact(label: str, value: Any) -> dict:
    return {"label": label, "value": value}


def trade_context(entry_ref: str, args: dict | None = None) -> dict:
    """Everything the trade dossier shows for one journal row."""
    args = args or {}
    journal = load_journal()
    entry = next((e for e in journal if str(e.get("id")) == str(entry_ref)), None)
    if entry is None:
        # Allow index-based lookup into the currently filtered view? Not needed.
        return {"ok": False, "error": "This journal row no longer exists."}

    include_charges = str(args.get("charges", "")).lower() in ("1", "true", "yes", "on")
    day = _day(entry.get("date"))
    session_entries = [e for e in journal if _day(e.get("date")) == day] if day else []
    roles = {
        key: {
            journal_entry_id(e): role for e, role in selection.classify(session_entries, key)
        }
        for key in selection.book_keys()
    }
    entry_key = selection.setup_key(entry)
    peers = []
    for other in session_entries:
        if selection.setup_key(other) == entry_key:
            label = other.get("strategy_name") or get_display_name(str(other.get("strategy") or ""))
            if label not in peers:
                peers.append(label)

    view = pnl_basis.position_metrics(entry, include_charges=include_charges)
    kind = hit_kind(entry)
    direction = -1 if str(entry.get("side") or "").upper() == "SELL" else 1
    entry_price = to_float(entry.get("entry_price"))
    exit_price = to_float(entry.get("exit_price"))
    eod_close = to_float(entry.get("eod_close"))

    path_values = [
        value
        for value in (
            entry_price,
            to_float(entry.get("stop_loss")),
            to_float(entry.get("tp1")),
            to_float(entry.get("tp2")),
            exit_price,
            eod_close,
            (entry_price + (to_float(entry.get("mfe")) or 0) * direction) if entry_price else None,
            (entry_price - (to_float(entry.get("mae")) or 0) * direction) if entry_price else None,
        )
        if value is not None and value > 0
    ]
    low, high = (min(path_values), max(path_values)) if path_values else (0.0, 1.0)
    span = (high - low) or 1.0

    def pct(value):
        number = to_float(value)
        if number is None:
            return None
        return round((number - low) / span * 100.0, 1)

    path = {
        "low": round(low, 2),
        "high": round(high, 2),
        "markers": [
            {"label": "Entry", "value": entry_price, "pct": pct(entry_price), "color": "#38bdf8"},
            {"label": "SL", "value": to_float(entry.get("stop_loss")), "pct": pct(entry.get("stop_loss")), "color": "#f43f5e"},
            {"label": "TP1", "value": to_float(entry.get("tp1")), "pct": pct(entry.get("tp1")), "color": "#10b981"},
            {"label": "TP2", "value": to_float(entry.get("tp2")), "pct": pct(entry.get("tp2")), "color": "#fbbf24"},
            {"label": "Exit", "value": exit_price, "pct": pct(exit_price), "color": "#a78bfa"},
            {"label": "EOD", "value": eod_close, "pct": pct(eod_close), "color": "#94a3b8"},
        ],
        "mfe_pct": pct((entry_price + (to_float(entry.get("mfe")) or 0) * direction) if entry_price else None),
        "mae_pct": pct((entry_price - (to_float(entry.get("mae")) or 0) * direction) if entry_price else None),
    }
    path["markers"] = [m for m in path["markers"] if m["value"] is not None]

    facts = [
        _fact("Session", str(entry.get("date") or "—")),
        _fact("Entry time", _fmt_clock(entry.get("entry_time"))),
        _fact("Exit time", _fmt_clock(entry.get("exit_time"))),
        _fact("Held", _held(entry)),
        _fact("Exit reason", EXIT_LABELS.get(str(entry.get("exit_reason") or ""), str(entry.get("exit_reason") or "—"))),
        _fact("Quantity", entry.get("qty")),
        _fact("Notional", view["notional"]),
        _fact("Entry price", entry_price),
        _fact("Stop loss", to_float(entry.get("stop_loss"))),
        _fact("TP1 / TP2", f"{to_float(entry.get('tp1')) or '—'} / {to_float(entry.get('tp2')) or '—'}"),
        _fact("Gross P&L", view["gross"]),
        _fact("Estimated charges", view["charges"]),
        _fact("Net P&L", view["net"]),
        _fact("Return", view["return_pct"]),
        _fact("MFE / MAE", f"{to_float(entry.get('mfe_pct')) or 0:.2f}% / {to_float(entry.get('mae_pct')) or 0:.2f}%"),
        _fact("R:R", entry.get("rr") or "—"),
        _fact("EOD close", eod_close),
        _fact("EOD zone", entry.get("eod_zone") or "—"),
        _fact("EOD move", f"{to_float(entry.get('eod_move_pct')) or 0:+.2f}%"),
        _fact("Journal source", entry.get("source") or "sync"),
        _fact("Settled at", _fmt_clock(entry.get("last_updated"))),
        _fact("Ambiguous fill", "Yes — SL assumed first" if entry.get("ambiguous") else "No"),
        _fact("Setup key", " · ".join(str(x) for x in entry_key)),
        _fact("Raw entry id", entry.get("id")),
    ]

    book_roles = [
        {
            "letter": selection.BOOK_LETTERS[key],
            "label": selection.BOOK_LABELS[key],
            "role": roles[key].get(journal_entry_id(entry), "active"),
        }
        for key in selection.book_keys()
    ]

    chart = setup_chart(entry)
    return {
        "ok": True,
        "entry": json_safe(entry),
        "view": json_safe(view),
        "session": str(entry.get("date") or ""),
        "symbol": entry.get("symbol"),
        "strategy_name": entry.get("strategy_name") or get_display_name(str(entry.get("strategy") or "")),
        "side": entry.get("side"),
        "side_chip": side_chip(entry.get("side")),
        "outcome_chip": outcome_chip(entry.get("outcome_label")),
        "zone_chip": zone_chip(entry.get("eod_zone")),
        "kind": kind,
        "kind_label": HIT_LABELS.get(kind, "No level hit"),
        "path": path,
        "facts": facts,
        "book_roles": book_roles,
        "peers": peers,
        "include_charges": include_charges,
        "chart": chart,
    }


def _fmt_clock(value: Any) -> str:
    stamp = _parse_ts(value)
    return stamp.strftime("%d %b %Y · %H:%M IST") if stamp else "—"


def start_sync_job(day_iso: str) -> dict:
    from services.journal_service import start_sync_job as journal_sync

    return journal_sync([day_iso])


__all__ = ["page_context", "trade_context", "start_sync_job", "EXIT_LABELS"]
