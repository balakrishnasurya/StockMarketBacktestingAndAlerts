"""NSE Strategy Desk — Flask application.

Run with:  python app.py     (defaults to http://127.0.0.1:5000)

The page is server-rendered once (templates/index.html); vanilla JS in
static/dashboard.js handles navigation, charts and the JSON API below.
Alert only — this app never places, modifies or cancels an order.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from flask import Flask, Response, jsonify, redirect, render_template, request, url_for
from markupsafe import Markup

from config import DEFAULT_CAPITAL, DEFAULT_QTY, MAX_WATCHLIST, token_status
from services import (
    api_monitor_service,
    backtest_service,
    charts,
    dashboard_service,
    journal_service,
    nifty_levels,
    nifty_notifier,
    pnl_service,
    scan as scan_service,
    scheduler,
    store,
    strategies_service,
    telegram,
    telegram_service,
    theme as theme_service,
)
from services.common import (
    fmt_money,
    fmt_pct,
    get_resolver,
    ist_now,
    json_safe,
    market_state,
    resolver_status,
    timeframe_label,
    to_float,
    watchlist_with_status,
)
from services.labels import JOURNAL_PRESETS
from services.store import load_settings, save_settings

BASE_DIR = Path(__file__).parent
app = Flask(
    __name__,
    template_folder=str(BASE_DIR / "templates"),
    static_folder=str(BASE_DIR / "static"),
)
app.config["JSON_SORT_KEYS"] = False
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
# API bodies are a handful of scalars or short text; reject anything bigger
# before Flask parses it into memory (413 is answered as JSON for /api/ paths).
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
app.jinja_env.trim_blocks = True
app.jinja_env.lstrip_blocks = True

NAV = [
    {"id": "command-center", "icon": "🏠", "label": "Command Center"},
    {"id": "nifty", "icon": "📈", "label": "Nifty Live Desk"},
    {"id": "telegram", "icon": "✈️", "label": "Telegram Alerts"},
    {"id": "pnl", "icon": "💼", "label": "Today's P&L"},
    {"id": "alerts", "icon": "🔔", "label": "Alerts"},
    {"id": "backtest", "icon": "📊", "label": "Backtest"},
    {"id": "journal", "icon": "📒", "label": "Trade Journal"},
    {"id": "api-monitor", "icon": "📡", "label": "API Calls & Data"},
    {"id": "strategies", "icon": "🧠", "label": "Strategies"},
    {"id": "theme", "icon": "🎨", "label": "Theme Studio"},
]
NAV_IDS = {item["id"] for item in NAV}


# ── Template filters ────────────────────────────────────────────────────


@app.template_filter("money")
def _money(value, decimals: int = 0, signed: bool = False):
    return fmt_money(value, int(decimals), signed=bool(signed))


@app.template_filter("price")
def _price(value):
    number = to_float(value)
    return f"₹{number:,.2f}" if number is not None else "—"


@app.template_filter("pct")
def _pct(value, decimals: int = 2, signed: bool = True):
    return fmt_pct(value, int(decimals), signed=bool(signed))


@app.template_filter("tone")
def _tone(value):
    number = to_float(value, 0.0) or 0.0
    return "pos" if number > 0 else ("neg" if number < 0 else "flat")


@app.template_filter("num")
def _num(value):
    number = to_float(value)
    if number is None:
        return "—"
    if number == int(number):
        return f"{int(number):,}"
    return f"{number:,.2f}"


@app.template_filter("clock")
def _clock(value):
    text = str(value or "")
    return text[11:16] if len(text) >= 16 and "T" in text else (text[:5] if len(text) >= 5 else "—")


@app.template_filter("js")
def _js(value):
    """Safe JSON for embedding in a <script> tag."""
    return Markup(json.dumps(json_safe(value), ensure_ascii=False).replace("</", "<\\/"))


@app.context_processor
def inject_globals():
    return {
        "nav": NAV,
        "market": market_state(),
        "token": token_status(),
        "resolver_status": resolver_status(),
        "now_ist": ist_now(),
        "max_watchlist": MAX_WATCHLIST,
        "default_capital": DEFAULT_CAPITAL,
        "default_qty": DEFAULT_QTY,
        "journal_presets": JOURNAL_PRESETS,
        "telegram": telegram.telegram_status(),
    }


def _active_page() -> str:
    page = str(request.args.get("page") or "command-center").strip()
    return page if page in NAV_IDS else "command-center"


def _alert_context(scan: dict | None) -> dict:
    settings = load_settings()
    statuses = watchlist_with_status()
    chartink = store.load_chartink_state()
    if chartink and chartink.get("symbols") and chartink.get("previous") is not None:
        added = [s for s in chartink["symbols"] if s not in chartink["previous"]]
        removed = [s for s in chartink["previous"] if s not in chartink["symbols"]]
        chartink["added"] = added
        chartink["removed"] = removed
        chartink["carried"] = len(chartink["symbols"]) - len(added)
    return {
        "watchlist": statuses,
        "watchlist_count": len(statuses),
        "resolved_count": sum(1 for item in statuses if item["resolved"]),
        "unresolved": [item["symbol"] for item in statuses if not item["resolved"]],
        "scan": scan,
        "history": scan_service.alert_history_view(),
        "history_count": len(scan_service.alert_history_view()),
        "settings": settings,
        "chartink": chartink,
        "last_sync_label": store.last_chartink_sync_label(),
        "today": journal_service.today_session_rows(),
    }


def _render_index():
    active = _active_page()
    args = request.args.to_dict()
    scan = scan_service.scan_view(store.load_last_scan())
    theme = theme_service.active_theme()

    ctx = {
        "active": active,
        "page_args": args,
        "theme": theme,
        "theme_css": theme_service.theme_css_vars(theme),
        "settings": load_settings(),
        "scan_view": scan,
        "command": dashboard_service.context(),
        "alerts": _alert_context(scan),
        "backtest": backtest_service.page_context(),
        "journal": journal_service.page_context(args),
        "pnl": pnl_service.page_context(args),
        "api": api_monitor_service.context(),
        "strategies_ctx": strategies_service.study_context(args),
        "theme_ctx": {
            "presets": theme_service.THEME_PRESETS,
            "custom": theme_service.CUSTOM_THEME,
            "names": theme["names"],
            "saved": theme["saved_themes"],
            "contrast": theme["contrast"],
        },
        "pair_charts": [],
    }
    return render_template("index.html", **ctx)


@app.get("/")
def index():
    return _render_index()


# ── Small helpers for the JSON API ──────────────────────────────────────


def _payload() -> dict:
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        return data
    if request.form:
        return request.form.to_dict(flat=True)
    return {}


def _as_bool(value: object) -> bool:
    """Strict boolean coercion for JSON/form payloads.

    ``bool("false")`` is ``True``, so intent flags (``locked``/``force``) must
    be parsed explicitly: JSON booleans win, the strings ``"true"/"1"/"on"``
    mean True, and anything else means False.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "on")
    return False


# Fixed client-facing text for unexpected failures: exception text stays in the log.
_INTERNAL_ERROR = "The desk hit an internal error; retry."


def _error(message: str, status: int = 400):
    return jsonify({"ok": False, "error": str(message)}), status


def _job_response(job: dict):
    return jsonify({"ok": True, "job": job})


@app.get("/api/health")
def api_health():
    return jsonify(
        {
            "ok": True,
            "time": ist_now().isoformat(),
            "market": market_state(),
            "token": token_status(),
            "resolver": resolver_status(),
            "watchlist": len(store.load_watchlist()),
        }
    )


@app.get("/api/jobs/<job_id>")
def api_job(job_id: str):
    from services.jobs import get_job

    job = get_job(job_id)
    if job is None:
        return _error("Unknown job.", 404)
    return jsonify({"ok": True, "job": job})


# ── Settings ────────────────────────────────────────────────────────────


@app.get("/api/settings")
def api_get_settings():
    return jsonify({"ok": True, "settings": json_safe(load_settings())})


@app.post("/api/settings")
def api_save_settings():
    payload = _payload()
    from strategies import list_strategies

    ids = {sid for sid, _ in list_strategies()}
    patch = {}
    if "engine" in payload:
        engine = str(payload["engine"])
        if engine in ids:
            patch["engine"] = engine
            from services.strategies_service import INTRADAY_5M_STRATEGIES

            if "tf_choice" not in payload:
                patch["tf_choice"] = "5m" if engine in INTRADAY_5M_STRATEGIES else "1D"
    if "tf_choice" in payload:
        choice = str(payload["tf_choice"])
        if choice in {"5m", "15m", "1h", "1D", "Custom"}:
            patch["tf_choice"] = choice
            if choice != "Custom":
                mapping = {
                    "5m": ("minutes", 5),
                    "15m": ("minutes", 15),
                    "1h": ("hours", 1),
                    "1D": ("days", 1),
                }
                patch["unit"], patch["interval"] = mapping[choice]
    if "unit" in payload and str(payload["unit"]) in {
        "minutes",
        "hours",
        "days",
        "weeks",
        "months",
    }:
        patch["unit"] = str(payload["unit"])
    for key in ("interval", "alerts_refresh_minutes", "nifty_notify_interval_minutes"):
        if key in payload:
            try:
                patch[key] = int(payload[key])
            except (TypeError, ValueError):
                pass
    if "nifty_notify_basis" in payload:
        basis = str(payload["nifty_notify_basis"]).strip().lower()
        if basis in {"intrabar", "close"}:
            patch["nifty_notify_basis"] = basis
    for key in ("notional",):
        if key in payload:
            try:
                patch[key] = float(payload[key])
            except (TypeError, ValueError):
                pass
    for key in (
        "scan_all_engines",
        "alerts_auto_refresh",
        "alerts_sound",
        "alerts_override_hours",
        "pnl_include_charges",
        "nifty_telegram_enabled",
    ):
        if key in payload:
            patch[key] = bool(payload[key])
    if "tracked_strategies" in payload and isinstance(payload["tracked_strategies"], list):
        patch["tracked_strategies"] = [
            str(sid) for sid in payload["tracked_strategies"] if str(sid) in ids
        ]
    if "nifty_level_tracks" in payload:
        patch["nifty_level_tracks"] = payload["nifty_level_tracks"]
    settings = save_settings(patch)
    return jsonify(
        {
            "ok": True,
            "settings": json_safe(settings),
            "tracked": store.tracked_strategy_ids(),
            "timeframe": timeframe_label(settings["interval"], settings["unit"]),
        }
    )


# ── Watchlist + Chartink ────────────────────────────────────────────────


@app.get("/api/watchlist")
def api_watchlist():
    return jsonify(
        {
            "ok": True,
            "watchlist": watchlist_with_status(),
            "max": MAX_WATCHLIST,
            "chartink": store.load_chartink_state(),
            "last_sync": store.last_chartink_sync_label(),
        }
    )


@app.post("/api/watchlist/add")
def api_watchlist_add():
    payload = _payload()
    symbols = payload.get("symbols")
    if isinstance(symbols, list):
        raw = "\n".join(str(item) for item in symbols)
    else:
        raw = str(symbols or "")
    result = store.add_watchlist_symbols([raw])
    return jsonify({"ok": True, **json_safe(result), "max": MAX_WATCHLIST})


@app.post("/api/watchlist/remove")
def api_watchlist_remove():
    payload = _payload()
    symbols = payload.get("symbols") or []
    if isinstance(symbols, str):
        symbols = [symbols]
    return jsonify({"ok": True, "watchlist": store.remove_watchlist_symbols(symbols)})


@app.post("/api/watchlist/clear")
def api_watchlist_clear():
    return jsonify({"ok": True, "watchlist": store.save_watchlist([])})


@app.post("/api/watchlist/manual-key")
def api_watchlist_manual_key():
    payload = _payload()
    symbol = str(payload.get("symbol") or "").strip().upper()
    key = str(payload.get("key") or "").strip()
    if not symbol or not key:
        return _error("Symbol and instrument key are required.")
    get_resolver().set_manual_key(symbol, key)
    store.save_manual_keys({**store.load_manual_keys(), symbol: key})
    return jsonify({"ok": True, "symbol": symbol, "key": key})


@app.post("/api/watchlist/chartink")
def api_watchlist_chartink():
    import chartink_sync
    from chartink import ChartinkError

    previous = store.load_watchlist()
    try:
        summary = chartink_sync.sync(resolver=get_resolver())
    except ChartinkError as exc:
        state = {"status": "error", "message": str(exc)}
        store.save_chartink_state(state)
        return jsonify({"ok": False, "state": state}), 502
    except Exception as exc:  # noqa: BLE001
        state = {"status": "error", "message": f"{type(exc).__name__}: {exc}"}
        store.save_chartink_state(state)
        return jsonify({"ok": False, "state": state}), 502

    if not summary.get("ok"):
        state = {
            "status": "blocked",
            "message": summary.get("reason") or "Chartink returned no usable symbols.",
            "at": summary.get("checked_at"),
        }
        store.save_chartink_state(state)
        return jsonify({"ok": False, "state": state, "summary": json_safe(summary)})

    state = {
        "status": "ok",
        "at": summary.get("checked_at"),
        "symbols": summary.get("symbols") or [],
        "previous": previous,
        "dropped": summary.get("dropped") or [],
        "reason": summary.get("reason"),
    }
    store.save_chartink_state(state)
    added = [s for s in state["symbols"] if s not in previous]
    removed = [s for s in previous if s not in state["symbols"]]
    return jsonify(
        {
            "ok": True,
            "state": state,
            "added": added,
            "removed": removed,
            "carried": len(state["symbols"]) - len(added),
            "watchlist": store.load_watchlist(),
            "summary": json_safe(summary),
        }
    )


@app.post("/api/watchlist/undo")
def api_watchlist_undo():
    import chartink_sync

    state = store.load_chartink_state()
    if not state or state.get("previous") is None:
        return _error("There is no Chartink sync to undo.", 404)
    chartink_sync.write_watchlist_atomic(state["previous"])
    store.clear_chartink_state()
    return jsonify({"ok": True, "watchlist": store.load_watchlist()})


@app.post("/api/watchlist/chartink/dismiss")
def api_watchlist_chartink_dismiss():
    store.clear_chartink_state()
    return jsonify({"ok": True})


# ── Scan ────────────────────────────────────────────────────────────────


@app.post("/api/scan")
def api_scan():
    try:
        job = scan_service.start_scan_job()
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return _job_response(job)


@app.get("/api/scan/latest")
def api_scan_latest():
    view = scan_service.scan_view(store.load_last_scan())
    return jsonify({"ok": True, "scan": view})


@app.post("/api/alerts/history/clear")
def api_alert_history_clear():
    store.save_alert_history([])
    return jsonify({"ok": True, "history": []})


@app.get("/api/alerts/history.csv")
def api_alert_history_csv():
    import csv
    import io

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    columns = [
        ("time", "Time"),
        ("symbol", "Symbol"),
        ("strategy", "Strategy"),
        ("side", "Signal"),
        ("entry_price", "Entry"),
        ("stop_loss", "SL"),
        ("tp1", "TP1"),
        ("tp2", "TP2"),
        ("rr", "R:R"),
        ("price", "Price"),
        ("candle_time", "Candle Time"),
        ("status", "Status"),
        ("message", "Message"),
    ]
    writer.writerow([label for _, label in columns])
    for row in store.load_alert_history():
        writer.writerow([row.get(key) for key, _ in columns])
    body = "\ufeff" + buffer.getvalue()
    return Response(
        body,
        mimetype="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=alert_history_{ist_now():%Y%m%d_%H%M}.csv"
        },
    )


# ── Charts ──────────────────────────────────────────────────────────────


@app.get("/api/chart")
def api_chart():
    args = request.args
    symbol = str(args.get("symbol") or "").strip().upper()
    if not symbol:
        return _error("Symbol is required.")
    unit = str(args.get("unit") or "minutes")
    try:
        interval = max(1, int(args.get("interval") or 5))
    except (TypeError, ValueError):
        interval = 5
    range_name = str(args.get("range") or "today")
    strategy = str(args.get("strategy") or "")
    vwap = args.get("vwap")
    vwap_flag = None
    if vwap is not None and vwap != "":
        vwap_flag = str(vwap).lower() in ("1", "true", "on", "yes")

    if str(args.get("cached") or "") in ("1", "true"):
        return jsonify(charts.cached_chart(symbol, range_name=range_name))

    payload = charts.chart_for_symbol(
        symbol,
        unit=unit,
        interval=interval,
        range_name=range_name,
        strategy=strategy or None,
        entry=args.get("entry"),
        sl=args.get("sl"),
        tp1=args.get("tp1"),
        tp2=args.get("tp2"),
        side=str(args.get("side") or ""),
        candle_time=args.get("candle_time"),
        vwap=vwap_flag,
    )
    return jsonify(payload)


# ── Backtest ────────────────────────────────────────────────────────────


@app.get("/api/backtest/context")
def api_backtest_context():
    return jsonify({"ok": True, **json_safe(backtest_service.page_context())})


@app.post("/api/backtest")
def api_backtest():
    payload = _payload()
    try:
        job = backtest_service.start_job(payload)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return _job_response(job)


# ── Journal ─────────────────────────────────────────────────────────────


@app.get("/api/journal")
def api_journal():
    return jsonify({"ok": True, "journal": json_safe(journal_service.page_context(request.args.to_dict()))})


@app.post("/api/journal/sync")
def api_journal_sync():
    payload = _payload()
    dates = payload.get("dates")
    if not isinstance(dates, list) or not dates:
        context = journal_service.page_context(request.args.to_dict())
        dates = context["sync_dates"]
    try:
        job = journal_service.start_sync_job([str(d) for d in dates])
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return _job_response(job)


@app.get("/api/journal/export.csv")
def api_journal_csv():
    context = journal_service.page_context(request.args.to_dict())
    body = journal_service.export_csv(context["log_rows"])
    return Response(
        body,
        mimetype="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=trade_journal_{ist_now():%Y%m%d_%H%M}.csv"
        },
    )


@app.post("/api/journal/clear")
def api_journal_clear():
    journal_service.clear_journal()
    return jsonify({"ok": True})


# ── P&L ─────────────────────────────────────────────────────────────────


@app.get("/api/pnl")
def api_pnl():
    return jsonify({"ok": True, "pnl": json_safe(pnl_service.page_context(request.args.to_dict()))})


@app.post("/api/pnl/sync")
def api_pnl_sync():
    payload = _payload()
    day = str(payload.get("day") or "")
    if not day:
        context = pnl_service.page_context()
        day = context["session_day"]
    try:
        job = pnl_service.start_sync_job(day)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return _job_response(job)


@app.get("/api/pnl/trade/<path:entry_id>")
def api_pnl_trade(entry_id: str):
    context = pnl_service.trade_context(entry_id, request.args.to_dict())
    if not context.get("ok"):
        return jsonify(context), 404
    return jsonify(context)


# ── API monitor ─────────────────────────────────────────────────────────


@app.get("/api/api-monitor")
def api_monitor():
    args = request.args.to_dict()
    return jsonify({"ok": True, "monitor": json_safe(api_monitor_service.context(args))})


@app.post("/api/api-monitor/test")
def api_monitor_test():
    payload = _payload()
    result = api_monitor_service.test_call(
        str(payload.get("symbol") or "RELIANCE"),
        str(payload.get("unit") or "days"),
        int(payload.get("interval") or 1),
    )
    return jsonify(result)


@app.post("/api/api-monitor/clear")
def api_monitor_clear():
    api_monitor_service.clear_log()
    return jsonify({"ok": True})


@app.get("/api/api-monitor/dataset")
def api_monitor_dataset():
    name = str(request.args.get("name") or "")
    full = str(request.args.get("full") or "") in ("1", "true")
    result = api_monitor_service.inspect_dataset(name, full=full)
    return jsonify(result)


# ── Strategies ──────────────────────────────────────────────────────────


@app.get("/api/strategies")
def api_strategies():
    return jsonify({"ok": True, **json_safe(strategies_service.study_context(request.args.to_dict()))})


@app.post("/api/strategies")
def api_strategies_create():
    payload = _payload()
    try:
        result = strategies_service.create_strategy(payload)
    except ValueError as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        return _error(exc, 500)
    return jsonify(json_safe(result))


@app.post("/api/strategies/inspect")
def api_strategies_inspect():
    payload = _payload()
    try:
        result = strategies_service.inspect_state(payload)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return jsonify(json_safe(result))


# ── Theme ───────────────────────────────────────────────────────────────


def _theme_response(extra: dict | None = None):
    theme = theme_service.active_theme()
    body = {
        "ok": True,
        "theme": json_safe(theme),
        "css": theme_service.theme_css_vars(theme),
        "contrast": theme["contrast"],
    }
    if extra:
        body.update(json_safe(extra))
    return jsonify(body)


@app.get("/api/theme")
def api_theme():
    return _theme_response()


@app.post("/api/theme")
def api_theme_set():
    payload = _payload()
    if "preset" in payload and "name" in payload:
        theme_service.apply_named_theme(str(payload["name"]))
    else:
        theme_service.set_palette(payload, preset=str(payload.get("preset")) if payload.get("preset") else None)
    return _theme_response()


@app.post("/api/theme/apply")
def api_theme_apply():
    payload = _payload()
    name = str(payload.get("name") or "")
    theme_service.apply_named_theme(name)
    return _theme_response({"message": f"Applied “{name}”."})


@app.post("/api/theme/save")
def api_theme_save():
    payload = _payload()
    ok, message = theme_service.save_current_theme(str(payload.get("name") or ""))
    return _theme_response({"saved_ok": ok, "message": message})


@app.post("/api/theme/delete")
def api_theme_delete():
    payload = _payload()
    ok, message = theme_service.delete_saved_theme(str(payload.get("name") or ""))
    return _theme_response({"saved_ok": ok, "message": message})


@app.post("/api/theme/reset")
def api_theme_reset():
    theme_service.reset_theme()
    return _theme_response({"message": "Reset to Midnight Terminal."})


@app.get("/api/theme/export")
def api_theme_export():
    payload = theme_service.export_palette()
    return Response(
        json.dumps(payload, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=nse-theme-palette.json"},
    )


# ── Nifty Live Desk (backend module is optional during the rewrite) ────


_NIFTY_IMPORT_FAILED = False


def _nifty_module():
    """Import the optional Nifty backend, logging its first failure.

    The module is optional during the rewrite; when the import fails every
    route answers the same generic 503 body. The exception is logged once per
    process so a deploy-time import regression is not mistaken for the feature
    being intentionally disabled.
    """
    global _NIFTY_IMPORT_FAILED
    try:
        from services import nifty_desk  # type: ignore

        return nifty_desk
    except Exception as exc:  # noqa: BLE001
        if not _NIFTY_IMPORT_FAILED:
            _NIFTY_IMPORT_FAILED = True
            app.logger.exception("nifty desk backend import failed")
        return exc


@app.get("/api/nifty/live")
def api_nifty_live():
    module = _nifty_module()
    if isinstance(module, Exception):
        return _error("Nifty desk backend is not available yet.", 503)
    force = str(request.args.get("force") or "") in ("1", "true")
    trigger_basis = (
        request.args.get("trigger")
        or request.args.get("trigger_basis")
        or "close"
    )
    oi_threshold = (
        request.args.get("oi_threshold")
        or request.args.get("threshold")
        or "12"
    )
    tracks = request.args.get("tracks")
    try:
        return jsonify(
            json_safe(
                module.live_payload(
                    force=force,
                    trigger_basis=trigger_basis,
                    oi_threshold=oi_threshold,
                    tracks=tracks,
                )
            )
        )
    except Exception:  # noqa: BLE001
        app.logger.exception("nifty live payload failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/nifty/replay/options")
def api_nifty_replay_options():
    module = _nifty_module()
    if isinstance(module, Exception):
        return _error("Nifty desk backend is not available yet.", 503)
    try:
        return jsonify(json_safe(module.replay_options()))
    except Exception:  # noqa: BLE001
        app.logger.exception("nifty replay options failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/nifty/replay")
def api_nifty_replay():
    module = _nifty_module()
    if isinstance(module, Exception):
        return _error("Nifty desk backend is not available yet.", 503)
    trigger_basis = (
        request.args.get("trigger")
        or request.args.get("trigger_basis")
        or "close"
    )
    oi_threshold = (
        request.args.get("oi_threshold")
        or request.args.get("threshold")
        or "12"
    )
    try:
        payload = module.replay_payload(
            session_date=request.args.get("session") or None,
            character=str(request.args.get("character") or "all"),
            scenario=str(request.args.get("scenario") or "mixed"),
            trigger_basis=trigger_basis,
            oi_threshold=oi_threshold,
            tracks=request.args.get("tracks") or None,
        )
        return jsonify(json_safe(payload))
    except Exception:  # noqa: BLE001
        app.logger.exception("nifty replay failed")
        return _error(_INTERNAL_ERROR, 500)


@app.post("/api/nifty/reload")
def api_nifty_reload():
    module = _nifty_module()
    if isinstance(module, Exception):
        return _error("Nifty desk backend is not available yet.", 503)
    try:
        module.reload_caches()
    except Exception:  # noqa: BLE001
        app.logger.exception("nifty cache reload failed")
        return (
            jsonify(
                {
                    "ok": False,
                    "reload": False,
                    "error": "Cache reload failed; the desk data was not refreshed.",
                }
            ),
            500,
        )
    return api_nifty_live()


# ── NIFTY Phase-1 curated levels ──────────────────────────────────────


def _price_field(payload: dict) -> tuple[float | None, str | None]:
    """Return ``(price, error)`` for a level add/update body.

    A missing field yields ``(None, None)``. A present but unusable value is
    reported as an error for the route to answer 400 with. ``to_float`` rejects
    huge integers (``OverflowError``), NaN and Inf by returning ``None``, so a
    legal-but-absurd JSON number such as ``10**400`` cannot leak a 500 out of
    the service's own ``float()`` validation.
    """
    raw = payload.get("price")
    if raw is None:
        return None, None
    price = to_float(raw)
    if price is None:
        return None, "Price must be a finite number."
    return price, None


def _levels_context(payload: dict | None = None):
    module = _nifty_module()
    if isinstance(module, Exception):
        return None, _error("Nifty desk backend is not available yet.", 503)
    data = payload or {}
    try:
        # A client-supplied ``spot`` is deliberately ignored: the trusted
        # reference comes from the desk context, because the service uses it
        # as the anchor for the ±10 % level band. ``source=replay`` asks the
        # desk for the replay candle frame, so a historical session's editor
        # is seeded from and validated against the candles being replayed.
        context = module.levels_context(
            session_date=data.get("session") or request.args.get("session"),
            spot=None,
            source=(
                data.get("source")
                or request.args.get("source")
                or "live"
            ),
        )
    except Exception:  # noqa: BLE001
        app.logger.exception("nifty levels context failed")
        return None, _error(_INTERNAL_ERROR, 500)
    if not context.get("ok"):
        return None, _error(context.get("error") or "Levels are unavailable.", 400)
    return context, None


def _levels_response(result: dict, context: dict):
    if not isinstance(result, dict) or not result.get("ok"):
        return (
            jsonify(
                json_safe(
                    result
                    or {"ok": False, "error": "The level update failed."}
                )
            ),
            400,
        )
    state = nifty_levels.levels_state(
        context["session"], context["ladder"], context["spot"]
    )
    payload = dict(result)
    payload["levels_state"] = state
    return jsonify(json_safe(payload))


@app.get("/api/nifty/levels")
def api_nifty_levels():
    context, error = _levels_context()
    if error is not None:
        return error
    state = nifty_levels.levels_state(
        context["session"], context["ladder"], context["spot"]
    )
    return jsonify(
        json_safe({"ok": True, **state, "source": context.get("source")})
    )


@app.post("/api/nifty/levels/seed")
def api_nifty_levels_seed():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.seed_session(
            context["session"],
            context["ladder"],
            force=_as_bool(payload.get("force")),
        ),
        context,
    )


@app.post("/api/nifty/levels/lock")
def api_nifty_levels_lock():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.lock_level(
            context["session"],
            str(payload.get("id") or ""),
            _as_bool(payload.get("locked")),
        ),
        context,
    )


@app.post("/api/nifty/levels/update")
def api_nifty_levels_update():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    price, price_error = _price_field(payload)
    if price_error is not None:
        return _error(price_error)
    return _levels_response(
        nifty_levels.update_level(
            context["session"],
            str(payload.get("id") or ""),
            price=price,
            tag=payload.get("tag"),
            note=payload.get("note"),
            spot=context.get("spot"),
        ),
        context,
    )


@app.post("/api/nifty/levels/add")
def api_nifty_levels_add():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    price, price_error = _price_field(payload)
    if price_error is not None:
        return _error(price_error)
    return _levels_response(
        nifty_levels.add_level(
            context["session"],
            price,
            tag=payload.get("tag"),
            note=str(payload.get("note") or ""),
            spot=context.get("spot"),
        ),
        context,
    )


@app.post("/api/nifty/levels/remove")
def api_nifty_levels_remove():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.remove_level(
            context["session"], str(payload.get("id") or "")
        ),
        context,
    )


@app.post("/api/nifty/levels/restore")
def api_nifty_levels_restore():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.restore_level(
            context["session"],
            str(payload.get("id") or ""),
            context["ladder"],
        ),
        context,
    )


@app.post("/api/nifty/levels/sync")
def api_nifty_levels_sync():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.sync_session(context["session"], context["ladder"]),
        context,
    )


@app.post("/api/nifty/levels/reset")
def api_nifty_levels_reset():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.reset_session(context["session"]),
        context,
    )


# ── Telegram notifications (NIFTY Live Desk CE/PE triggers) ────────────


@app.get("/api/telegram/status")
def api_telegram_status():
    return jsonify(
        {
            "ok": True,
            "telegram": telegram.telegram_status(),
            "notifier": nifty_notifier.status(),
            "scheduler": scheduler.status(),
            "log": telegram.recent_log(12),
        }
    )


@app.post("/api/telegram/test")
def api_telegram_test():
    result = telegram.send_test_message()
    code = 200 if result.get("ok") else 502
    return jsonify({"ok": bool(result.get("ok")), **result}), code


# ``nifty_notifier.check()`` has no stage/reason field, so these error-string
# prefixes are the only reliable markers that the de-dupe store (not Telegram)
# failed: an unreadable store is re-raised as ``StateReadError``, a failed write
# sets "Could not save notification state.".
_NOTIFIER_STATE_ERROR_MARKERS = (
    "StateReadError:",
    "Could not save notification state",
)


def _telegram_check_status(result: dict) -> int:
    """HTTP status for a ``nifty_notifier.check()`` result.

    The notifier reports ``ok=False`` for desk/data unavailability, notification
    state read/write failures and Telegram delivery failures:
    503 when the check failed before any trigger was parsed (desk/data down),
    500 for a de-dupe store failure, and 502 for a delivery failure (only
    possible once a trigger was parsed). Other notifier-internal errors are
    shaped like send errors, so they keep falling back to the trigger count.
    """
    if result.get("ok"):
        return 200
    error = str(result.get("error") or "")
    if error.startswith(_NOTIFIER_STATE_ERROR_MARKERS):
        return 500
    try:
        triggers = int(result.get("triggers") or 0)
    except (TypeError, ValueError):
        triggers = 0
    return 502 if triggers > 0 else 503


@app.post("/api/telegram/check")
def api_telegram_check():
    payload = _payload()
    check_kwargs = {"force": _as_bool(payload.get("force"))}
    if _as_bool(payload.get("dry_run")):
        check_kwargs["dry_run"] = True
    result = nifty_notifier.check(**check_kwargs)
    return (
        jsonify({"ok": bool(result.get("ok")), **result}),
        _telegram_check_status(result),
    )


@app.get("/api/telegram/config")
def api_telegram_config():
    return jsonify(json_safe(telegram_service.config_payload()))


@app.post("/api/telegram/config")
def api_telegram_config_save():
    settings, error = telegram_service.save_config(_payload())
    if error:
        return _error(error)
    return jsonify(
        {
            "ok": True,
            "settings": json_safe(settings),
            "config": json_safe(telegram_service.config_payload()),
        }
    )


@app.get("/api/telegram/preview")
def api_telegram_preview():
    footer = request.args.get("footer")
    footer_value = _as_bool(footer) if footer is not None else None
    payload = telegram_service.preview_messages(
        str(request.args.get("style") or "c1"),
        footer=footer_value,
        kind=str(request.args.get("kind") or "trigger"),
    )
    return jsonify(json_safe(payload))


@app.post("/api/telegram/sample")
def api_telegram_sample():
    payload = _payload()
    footer = payload.get("footer")
    result = telegram_service.send_sample(
        str(payload.get("style") or "c1"),
        str(payload.get("scenario") or "pe_block_curated"),
        footer=_as_bool(footer) if footer is not None else None,
        kind=str(payload.get("kind") or "trigger"),
    )
    code = 200 if result.get("ok") else 502
    return jsonify({"ok": bool(result.get("ok")), **json_safe(result)}), code


@app.post("/api/telegram/pause")
def api_telegram_pause():
    payload = _payload()
    if _as_bool(payload.get("resume")):
        settings, error = telegram_service.pause_notifications(resume=True)
    elif _as_bool(payload.get("until_day")):
        settings, error = telegram_service.pause_notifications(until_day=True)
    else:
        settings, error = telegram_service.pause_notifications(
            minutes=payload.get("minutes")
        )
    if error:
        return _error(error)
    return jsonify({"ok": True, "settings": json_safe(settings)})


# ── Errors ──────────────────────────────────────────────────────────────


@app.errorhandler(404)
def not_found(_error_value):
    if request.path.startswith("/api/"):
        return _error("Not found.", 404)
    return redirect(url_for("index"))


@app.errorhandler(413)
def request_too_large(_error_value):
    if request.path.startswith("/api/"):
        return _error("Request body is too large.", 413)
    return ("<h1>Request too large</h1><p>The body limit is 64 KB.</p>", 413)


@app.errorhandler(500)
def server_error(_error_value):
    if request.path.startswith("/api/"):
        # Flask logs the traceback (``handle_exception``) before this handler
        # runs; the client only gets a fixed message so internals never leak.
        return _error(_INTERNAL_ERROR, 500)
    return (
        "<h1>Internal error</h1><p>Check the Flask console for the traceback.</p>",
        500,
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    # The debug reloader spawns a second process; start the scheduler only in
    # the child so two daemon threads never poll the desk.
    if not debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        scheduler.start()
    print(f"\n  NSE Strategy Desk -> http://127.0.0.1:{port}\n")
    app.run(host="127.0.0.1", port=port, debug=debug, threaded=True)
