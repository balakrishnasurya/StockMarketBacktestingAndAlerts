"""One-off deterministic trim of ``app.py``.

Reads the pristine copy in ``inactive/originals/app.py``, cuts the route blocks
that belong to the deactivated features (leaving one ``[inactive:<name>]``
anchor comment per cut), and rewrites the shell-level sections (imports, NAV,
template context, health, settings API).

Run from the repository root:

    python inactive/tools/trim_app.py
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORIGINAL = ROOT / "inactive" / "originals" / "app.py"
TARGET = ROOT / "app.py"

# 1-based, inclusive line ranges cut out of the original file, with the anchor
# comment inserted in their place. Ranges include the section comment and the
# trailing blank lines, so the kept blocks stay separated by one blank line.
DELETIONS = [
    (149, 172, "# [inactive:index-context] _alert_context() built the deactivated pages' context."),
    (245, 248, None),
    (359, 539, "# [inactive:alerts] Watchlist, Chartink sync, scan and alert-history routes."),
    (540, 580, "# [inactive:chart] /api/chart (shared by the deactivated chart modals)."),
    (581, 598, "# [inactive:backtest] Backtest routes."),
    (599, 639, "# [inactive:journal] Trade-journal routes."),
    (640, 669, "# [inactive:pnl] Today's P&L routes."),
    (670, 703, "# [inactive:api-monitor] API-calls-and-data monitor routes."),
    (704, 733, "# [inactive:strategies] Strategy-manager routes."),
    (755, 764, "# [inactive:theme-studio] POST /api/theme (custom palette + toggles)."),
    (773, 802, "# [inactive:theme-studio-admin] Theme save/delete/reset/export routes."),
]

REPLACEMENTS = [
    # ── imports ──────────────────────────────────────────────────────────
    (
        "from flask import Flask, Response, jsonify, redirect, render_template, request, url_for\n",
        "from flask import Flask, jsonify, redirect, render_template, request, url_for\n",
    ),
    (
        "from config import DEFAULT_CAPITAL, DEFAULT_QTY, MAX_WATCHLIST, token_status\n"
        "from services import (\n"
        "    api_monitor_service,\n"
        "    backtest_service,\n"
        "    charts,\n"
        "    dashboard_service,\n"
        "    journal_service,\n"
        "    nifty_levels,\n"
        "    nifty_notifier,\n"
        "    pnl_service,\n"
        "    scan as scan_service,\n"
        "    scheduler,\n"
        "    store,\n"
        "    strategies_service,\n"
        "    telegram,\n"
        "    telegram_service,\n"
        "    theme as theme_service,\n"
        ")\n"
        "from services.common import (\n"
        "    fmt_money,\n"
        "    fmt_pct,\n"
        "    get_resolver,\n"
        "    ist_now,\n"
        "    json_safe,\n"
        "    market_state,\n"
        "    resolver_status,\n"
        "    timeframe_label,\n"
        "    to_float,\n"
        "    watchlist_with_status,\n"
        ")\n"
        "from services.labels import JOURNAL_PRESETS\n"
        "from services.store import load_settings, save_settings\n",
        "from config import token_status\n"
        "from services import (\n"
        "    nifty_levels,\n"
        "    nifty_notifier,\n"
        "    scheduler,\n"
        "    store,\n"
        "    telegram,\n"
        "    telegram_service,\n"
        "    theme as theme_service,\n"
        ")\n"
        "from services.common import (\n"
        "    fmt_money,\n"
        "    fmt_pct,\n"
        "    ist_now,\n"
        "    json_safe,\n"
        "    market_state,\n"
        "    to_float,\n"
        ")\n"
        "from services.store import load_settings, save_settings\n"
        "\n"
        "# [inactive:imports] The deactivated features' services (dashboard_service,\n"
        "# scan, charts, backtest_service, journal_service, pnl_service,\n"
        "# api_monitor_service, strategies_service, labels) are documented in\n"
        "# inactive/RESTORE.md.\n",
    ),
    # ── NAV ──────────────────────────────────────────────────────────────
    (
        'NAV = [\n'
        '    {"id": "command-center", "icon": "🏠", "label": "Command Center"},\n'
        '    {"id": "nifty", "icon": "📈", "label": "Nifty Live Desk"},\n'
        '    {"id": "telegram", "icon": "✈️", "label": "Telegram Alerts"},\n'
        '    {"id": "pnl", "icon": "💼", "label": "Today\'s P&L"},\n'
        '    {"id": "alerts", "icon": "🔔", "label": "Alerts"},\n'
        '    {"id": "backtest", "icon": "📊", "label": "Backtest"},\n'
        '    {"id": "journal", "icon": "📒", "label": "Trade Journal"},\n'
        '    {"id": "api-monitor", "icon": "📡", "label": "API Calls & Data"},\n'
        '    {"id": "strategies", "icon": "🧠", "label": "Strategies"},\n'
        '    {"id": "theme", "icon": "🎨", "label": "Theme Studio"},\n'
        ']\n',
        "NAV = [\n"
        '    {"id": "nifty", "icon": "📈", "label": "Nifty Live Desk"},\n'
        '    {"id": "telegram", "icon": "✈️", "label": "Telegram Alerts"},\n'
        "]\n"
        "# [inactive:nav] The other eight workspaces are documented in\n"
        "# inactive/RESTORE.md; nifty must stay first so unknown pages fall back to it.\n",
    ),
    # ── template globals ─────────────────────────────────────────────────
    (
        "    return {\n"
        '        "nav": NAV,\n'
        '        "market": market_state(),\n'
        '        "token": token_status(),\n'
        '        "resolver_status": resolver_status(),\n'
        '        "now_ist": ist_now(),\n'
        '        "max_watchlist": MAX_WATCHLIST,\n'
        '        "default_capital": DEFAULT_CAPITAL,\n'
        '        "default_qty": DEFAULT_QTY,\n'
        '        "journal_presets": JOURNAL_PRESETS,\n'
        '        "telegram": telegram.telegram_status(),\n'
        "    }\n",
        "    return {\n"
        '        "nav": NAV,\n'
        '        "market": market_state(),\n'
        '        "token": token_status(),\n'
        '        "now_ist": ist_now(),\n'
        '        "telegram": telegram.telegram_status(),\n'
        "    }\n",
    ),
    # ── default page ─────────────────────────────────────────────────────
    (
        '    page = str(request.args.get("page") or "command-center").strip()\n'
        '    return page if page in NAV_IDS else "command-center"\n',
        '    page = str(request.args.get("page") or "nifty").strip()\n'
        '    return page if page in NAV_IDS else "nifty"\n',
    ),
    # ── index context ────────────────────────────────────────────────────
    (
        "def _render_index():\n"
        "    active = _active_page()\n"
        "    args = request.args.to_dict()\n"
        "    scan = scan_service.scan_view(store.load_last_scan())\n"
        "    theme = theme_service.active_theme()\n"
        "\n"
        "    ctx = {\n"
        '        "active": active,\n'
        '        "page_args": args,\n'
        '        "theme": theme,\n'
        '        "theme_css": theme_service.theme_css_vars(theme),\n'
        '        "settings": load_settings(),\n'
        '        "scan_view": scan,\n'
        '        "command": dashboard_service.context(),\n'
        '        "alerts": _alert_context(scan),\n'
        '        "backtest": backtest_service.page_context(),\n'
        '        "journal": journal_service.page_context(args),\n'
        '        "pnl": pnl_service.page_context(args),\n'
        '        "api": api_monitor_service.context(),\n'
        '        "strategies_ctx": strategies_service.study_context(args),\n'
        '        "theme_ctx": {\n'
        '            "presets": theme_service.THEME_PRESETS,\n'
        '            "custom": theme_service.CUSTOM_THEME,\n'
        '            "names": theme["names"],\n'
        '            "saved": theme["saved_themes"],\n'
        '            "contrast": theme["contrast"],\n'
        "        },\n"
        '        "pair_charts": [],\n'
        "    }\n"
        '    return render_template("index.html", **ctx)\n',
        "def _render_index():\n"
        "    active = _active_page()\n"
        "    theme = theme_service.active_theme()\n"
        "\n"
        "    ctx = {\n"
        '        "active": active,\n'
        '        "theme": theme,\n'
        '        "theme_css": theme_service.theme_css_vars(theme),\n'
        '        "settings": load_settings(),\n'
        "    }\n"
        "    return render_template(\"index.html\", **ctx)\n",
    ),
    # ── health ───────────────────────────────────────────────────────────
    (
        "            \"market\": market_state(),\n"
        '            "token": token_status(),\n'
        '            "resolver": resolver_status(),\n'
        '            "watchlist": len(store.load_watchlist()),\n'
        "        }\n",
        "            \"market\": market_state(),\n"
        '            "token": token_status(),\n'
        "        }\n",
    ),
    # ── settings API ─────────────────────────────────────────────────────
    (
        '@app.post("/api/settings")\n'
        "def api_save_settings():\n"
        "    payload = _payload()\n"
        "    from strategies import list_strategies\n"
        "\n"
        "    ids = {sid for sid, _ in list_strategies()}\n"
        "    patch = {}\n"
        '    if "engine" in payload:\n'
        '        engine = str(payload["engine"])\n'
        "        if engine in ids:\n"
        '            patch["engine"] = engine\n'
        "            from services.strategies_service import INTRADAY_5M_STRATEGIES\n"
        "\n"
        '            if "tf_choice" not in payload:\n'
        '                patch["tf_choice"] = "5m" if engine in INTRADAY_5M_STRATEGIES else "1D"\n'
        '    if "tf_choice" in payload:\n'
        '        choice = str(payload["tf_choice"])\n'
        '        if choice in {"5m", "15m", "1h", "1D", "Custom"}:\n'
        '            patch["tf_choice"] = choice\n'
        '            if choice != "Custom":\n'
        "                mapping = {\n"
        '                    "5m": ("minutes", 5),\n'
        '                    "15m": ("minutes", 15),\n'
        '                    "1h": ("hours", 1),\n'
        '                    "1D": ("days", 1),\n'
        "                }\n"
        '                patch["unit"], patch["interval"] = mapping[choice]\n'
        '    if "unit" in payload and str(payload["unit"]) in {\n'
        '        "minutes",\n'
        '        "hours",\n'
        '        "days",\n'
        '        "weeks",\n'
        '        "months",\n'
        "    }:\n"
        '        patch["unit"] = str(payload["unit"])\n'
        '    for key in ("interval", "alerts_refresh_minutes", "nifty_notify_interval_minutes"):\n'
        "        if key in payload:\n"
        "            try:\n"
        "                patch[key] = int(payload[key])\n"
        "            except (TypeError, ValueError):\n"
        "                pass\n"
        '    if "nifty_notify_basis" in payload:\n'
        '        basis = str(payload["nifty_notify_basis"]).strip().lower()\n'
        '        if basis in {"intrabar", "close"}:\n'
        '            patch["nifty_notify_basis"] = basis\n'
        '    for key in ("notional",):\n'
        "        if key in payload:\n"
        "            try:\n"
        "                patch[key] = float(payload[key])\n"
        "            except (TypeError, ValueError):\n"
        "                pass\n"
        "    for key in (\n"
        '        "scan_all_engines",\n'
        '        "alerts_auto_refresh",\n'
        '        "alerts_sound",\n'
        '        "alerts_override_hours",\n'
        '        "pnl_include_charges",\n'
        '        "nifty_telegram_enabled",\n'
        "    ):\n"
        "        if key in payload:\n"
        "            patch[key] = bool(payload[key])\n"
        '    if "tracked_strategies" in payload and isinstance(payload["tracked_strategies"], list):\n'
        '        patch["tracked_strategies"] = [\n'
        '            str(sid) for sid in payload["tracked_strategies"] if str(sid) in ids\n'
        "        ]\n"
        '    if "nifty_level_tracks" in payload:\n'
        '        patch["nifty_level_tracks"] = payload["nifty_level_tracks"]\n'
        "    settings = save_settings(patch)\n"
        "    return jsonify(\n"
        "        {\n"
        '            "ok": True,\n'
        '            "settings": json_safe(settings),\n'
        '            "tracked": store.tracked_strategy_ids(),\n'
        '            "timeframe": timeframe_label(settings["interval"], settings["unit"]),\n'
        "        }\n"
        "    )\n",
        '@app.post("/api/settings")\n'
        "def api_save_settings():\n"
        "    payload = _payload()\n"
        "    patch = {}\n"
        '    if "nifty_notify_interval_minutes" in payload:\n'
        "        try:\n"
        '            patch["nifty_notify_interval_minutes"] = int(payload["nifty_notify_interval_minutes"])\n'
        "        except (TypeError, ValueError):\n"
        "            pass\n"
        '    if "nifty_notify_basis" in payload:\n'
        '        basis = str(payload["nifty_notify_basis"]).strip().lower()\n'
        '        if basis in {"intrabar", "close"}:\n'
        '            patch["nifty_notify_basis"] = basis\n'
        '    if "nifty_telegram_enabled" in payload:\n'
        '        patch["nifty_telegram_enabled"] = bool(payload["nifty_telegram_enabled"])\n'
        '    if "nifty_level_tracks" in payload:\n'
        '        patch["nifty_level_tracks"] = payload["nifty_level_tracks"]\n'
        "    settings = save_settings(patch)\n"
        '    return jsonify({"ok": True, "settings": json_safe(settings)})\n',
    ),
]


def main() -> None:
    lines = ORIGINAL.read_text(encoding="utf-8").splitlines(keepends=True)
    for start, end, anchor in sorted(DELETIONS, reverse=True):
        replacement = []
        if anchor:
            replacement = [anchor + "\n", "\n"]
        lines[start - 1 : end] = replacement
    text = "".join(lines)
    for old, new in REPLACEMENTS:
        if old not in text:
            raise SystemExit(f"replacement target not found:\n{old[:160]}")
        text = text.replace(old, new, 1)
    TARGET.write_text(text, encoding="utf-8")
    print("app.py trimmed")


if __name__ == "__main__":
    main()
