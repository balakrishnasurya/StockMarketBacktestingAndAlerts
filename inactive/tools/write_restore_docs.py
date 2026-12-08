"""Generate ``inactive/manifest.json`` and every ``inactive/**/RESTORE.md``.

The metadata below is the single source of truth for the restore procedure: the
manifest is consumed by ``inactive/restore.py`` and by
``tests/test_active_scope.py``, and the RESTORE.md files are rendered from the
same data so they cannot drift apart.

Run from the repository root:

    python inactive/tools/write_restore_docs.py
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INACTIVE = ROOT / "inactive"
GENERATED = "2026-12-03"


def frm(from_path: str, to_path: str, purpose: str) -> dict:
    return {"from": from_path, "to": to_path, "purpose": purpose}


def frag(from_path: str, target: str, anchor: str, note: str) -> dict:
    return {"from": from_path, "target": target, "anchor": anchor, "note": note}


FEATURES: dict[str, dict] = {
    "command-center": {
        "title": "Command Center",
        "page": "command-center",
        "icon": "🏠",
        "partial": "command_center.html",
        "description": (
            "The landing dashboard. It combined a market pulse strip, watchlist tiles "
            "with sparklines, a mini candle chart, journal analytics (equity curve, win "
            "rate, books A/B/C), the most recent scan setups and the alert-history feed. "
            "It was the default page before the split."
        ),
        "endpoints": ["GET / — rendered from the `command` template context (no dedicated JSON API)"],
        "files": [
            frm(
                "command-center/services/dashboard_service.py",
                "services/dashboard_service.py",
                "Builds the Command Center context: market pulse, watchlist tiles, journal analytics, recent setups.",
            ),
            frm(
                "command-center/templates/partials/command_center.html",
                "templates/partials/command_center.html",
                "Page markup (10 partials used to be rendered by index.html).",
            ),
        ],
        "fragments": [
            frag(
                "command-center/fragments/dashboard.js",
                "static/dashboard.js",
                "[inactive:command-center]",
                "initCommandCenter() and pageInit['command-center'].",
            ),
            frag(
                "command-center/fragments/style.css",
                "static/style.css",
                "[inactive:command-center]",
                "Watchlist grid, signal feed and bar-list rules. The mini-chart rules are the separate [inactive:mini-charts] shared fragment.",
            ),
            frag(
                "_shared/fragments/app_nav_entries.py",
                "app.py",
                "[inactive:nav]",
                "Add the command-center NAV entry. Put it first only if it should be the landing page again (nifty must otherwise stay first).",
            ),
            frag(
                "_shared/fragments/index_includes.html",
                "templates/index.html",
                "[inactive:pages]",
                "Add the command_center.html include.",
            ),
            frag(
                "_shared/fragments/app_render_index_original.py",
                "app.py",
                "[inactive:index-context]",
                "Add the `\"command\": dashboard_service.context()` context key.",
            ),
        ],
        "deps": ["_shared"],
        "tests": [],
        "state": [],
        "verify": [
            "python -m pytest tests/test_app.py -q",
            "open /?page=command-center and check the market pulse, watchlist tiles and feed",
        ],
        "notes": [
            "The page degrades gracefully when only `_shared` is restored, but it needs the journal, alerts and strategies features for a complete context.",
            "dashboard_service.py imports journal, strategies and the watchlist/alert-history store helpers.",
        ],
        "screenshots": ["command-center.png", "command-center-daylight.png", "command-center-mobile.png"],
    },
    "alerts": {
        "title": "Alerts (scanner + Chartink watchlist)",
        "page": "alerts",
        "icon": "🔔",
        "partial": "alerts.html",
        "description": (
            "The equity scanner workspace: a Chartink-synced watchlist with manual symbol "
            "entry, the engine/timeframe controls, manual and auto-refresh scans, the "
            "per-symbol alert history (with CSV export) and the alert chart modal. It was "
            "the consumer of the equity strategy stack."
        ),
        "endpoints": [
            "GET  /api/watchlist",
            "POST /api/watchlist/add | remove | clear | manual-key",
            "POST /api/watchlist/chartink | chartink/undo | chartink/dismiss",
            "POST /api/scan",
            "GET  /api/scan/latest",
            "POST /api/alerts/history/clear",
            "GET  /api/alerts/history.csv",
            "GET  /api/chart (shared with P&L / Journal / Backtest)",
        ],
        "files": [
            frm("alerts/services/scan.py", "services/scan.py", "Scan job + scan view model."),
            frm("alerts/chartink.py", "chartink.py", "Chartink screener client."),
            frm("alerts/chartink_sync.py", "chartink_sync.py", "Chartink → watchlist sync + undo."),
            frm(
                "alerts/templates/partials/alerts.html",
                "templates/partials/alerts.html",
                "Page markup.",
            ),
            frm("alerts/tests/test_alerts_watchlist.py", "tests/test_alerts_watchlist.py", "Watchlist + Chartink routes."),
            frm("alerts/tests/test_chartink.py", "tests/test_chartink.py", "Chartink client + sync."),
            frm("alerts/tests/test_scanner.py", "tests/test_scanner.py", "Scanner engine."),
            frm("alerts/tests/test_multi_strategy.py", "tests/test_multi_strategy.py", "Multi-engine scan."),
        ],
        "fragments": [
            frag("alerts/fragments/dashboard.js", "static/dashboard.js", "[inactive:alerts]", "The whole Alerts page module (state, scan runner, auto-scan, alert chart, init)."),
            frag("alerts/fragments/style.css", "static/style.css", "[inactive:alerts]", "Watchlist, scan-meta, Chartink banner and manage-panel rules."),
            frag("alerts/fragments/app_routes.py", "app.py", "[inactive:alerts]", "All watchlist / Chartink / scan / alert-history routes."),
            frag("alerts/fragments/app_alert_context.py", "app.py", "[inactive:index-context]", "_alert_context() helper + its call in _render_index()."),
            frag("alerts/fragments/sidebar_engine_card.html", "templates/partials/_sidebar.html", "[inactive:engine-card]", "Engine & timeframe card."),
            frag("alerts/fragments/sidebar_nav_badge.html", "templates/partials/_sidebar.html", "[inactive:nav-badge]", "Actionable-alerts badge in the nav loop."),
            frag("_shared/fragments/dashboard_engine_controls.js", "static/dashboard.js", "[inactive:engine-controls] and [inactive:engine-controls-call]", "bindSettings() plus its boot() call."),
            frag("_shared/fragments/app_chart_route.py", "app.py", "[inactive:chart]", "/api/chart route."),
            frag("alerts/fragments/store_alert_state.py", "services/store.py", "[inactive:store-feature-state]", "Alert-history + last-scan store helpers."),
            frag("_shared/fragments/store_watchlist.py", "services/store.py", "[inactive:store-feature-state]", "Watchlist persistence."),
            frag("_shared/fragments/store_manual_keys_chartink.py", "services/store.py", "[inactive:store-feature-state]", "Manual instrument keys + Chartink UI state."),
            frag("_shared/fragments/common_equity_helpers.py", "services/common.py", "[inactive:equity-helpers]", "Instrument resolver + watchlist_with_status + symbol snapshots."),
            frag("_shared/fragments/store_settings_keys.py", "services/store.py", "DEFAULT_SETTINGS / load_settings()", "Engine, timeframe, scan_all_engines, tracked_strategies and alerts_* settings keys."),
            frag("_shared/fragments/app_imports.py", "app.py", "[inactive:imports]", "`scan as scan_service` and the other imports the routes need."),
            frag("_shared/fragments/index_includes.html", "templates/index.html", "[inactive:pages]", "alerts.html include."),
            frag("_shared/fragments/index_topbar_pills.html", "templates/index.html", "[inactive:topbar]", "Timeframe / engine-count / last-scan pills."),
            frag("_shared/fragments/style_filter_pills.css", "static/style.css", "[inactive:filter-pills]", "Filter pills / tabs used by the scan table."),
            frag("_shared/fragments/style_responsive.css", "static/style.css", "Responsive block", "Watchlist grid media rules."),
            frag("_shared/fragments/app_nav_entries.py", "app.py", "[inactive:nav]", "Alerts NAV entry."),
        ],
        "deps": ["_shared", "journal"],
        "tests": [],
        "state": [
            frm("alerts/state/watchlist.json", "state/watchlist.json", "Last watchlist."),
            frm("alerts/state/alert_history.json", "state/alert_history.json", "Alert history (500 rows)."),
            frm("alerts/state/chartink_sync_log.json", "state/chartink_sync_log.json", "Chartink sync log."),
        ],
        "verify": [
            "python -m pytest tests/test_alerts_watchlist.py tests/test_chartink.py tests/test_scanner.py tests/test_multi_strategy.py -q",
            "open /?page=alerts and run a scan",
        ],
        "notes": [
            "services/scan.py imports journal.record_multi_scan_alerts, so the journal module must be restored too (or that call removed).",
            "The watchlist resolver lives in inactive/_shared/equity/instruments.py and is reached through the common-equity-helpers fragment; /api/health no longer reports resolver status.",
            "Chartink credentials/screener URL come from chartink_sync.py constants and .env — the original documentation section is archived in inactive/docs/README-original.md.",
            "The original Chartink HAR capture (chartink.com.har) is preserved in inactive/alerts/artifacts/ (git-ignored).",
        ],
        "screenshots": ["alerts.png", "mobile-alerts.png"],
    },
    "pnl": {
        "title": "Today's P&L",
        "page": "pnl",
        "icon": "💼",
        "partial": "pnl.html",
        "description": (
            "Journal-derived P&L workspace: books A/B/C (all / one-per-candle / "
            "one-per-stock), gross vs net after estimated charges, the trade dossier "
            "modal with its own chart, and the alerts session strip."
        ),
        "endpoints": [
            "GET  /api/pnl",
            "POST /api/pnl/sync",
            "GET  /api/pnl/trade/<entry_id>",
            "GET  /api/chart (shared)",
        ],
        "files": [
            frm("pnl/services/pnl_service.py", "services/pnl_service.py", "P&L context, books, trade dossier."),
            frm("pnl/pnl_basis.py", "pnl_basis.py", "Charges / gross-net basis arithmetic."),
            frm("pnl/templates/partials/pnl.html", "templates/partials/pnl.html", "Page markup."),
            frm("pnl/tests/test_pnl.py", "tests/test_pnl.py", "P&L page + dossier API."),
            frm("pnl/tests/test_pnl_basis.py", "tests/test_pnl_basis.py", "Charges arithmetic."),
        ],
        "fragments": [
            frag("pnl/fragments/dashboard.js", "static/dashboard.js", "[inactive:pnl]", "The P&L page module."),
            frag("pnl/fragments/style_part1.css", "static/style.css", "[inactive:pnl]", "Book tiles, hero tiles and path rules."),
            frag("pnl/fragments/style_part2.css", "static/style.css", "[inactive:pnl-dossier]", "Trade-dossier rules (the .seg/.seg-btn rules stayed active because Nifty/Telegram use them)."),
            frag("pnl/fragments/app_routes.py", "app.py", "[inactive:pnl]", "P&L routes."),
            frag("_shared/fragments/app_chart_route.py", "app.py", "[inactive:chart]", "/api/chart route used by the dossier modal."),
            frag("_shared/fragments/app_imports.py", "app.py", "[inactive:imports]", "`pnl_service` import."),
            frag("_shared/fragments/app_render_index_original.py", "app.py", "[inactive:index-context]", "Add the `\"pnl\": pnl_service.page_context(args)` context key."),
            frag("_shared/fragments/index_includes.html", "templates/index.html", "[inactive:pages]", "pnl.html include."),
            frag("_shared/fragments/app_nav_entries.py", "app.py", "[inactive:nav]", "P&L NAV entry."),
            frag("_shared/fragments/store_settings_keys.py", "services/store.py", "DEFAULT_SETTINGS / load_settings()", "pnl_book and pnl_include_charges keys."),
            frag("_shared/fragments/conftest_fixtures.py", "tests/conftest.py", "[inactive:fixtures]", "The synthetic_journal fixture the P&L tests use."),
        ],
        "deps": ["_shared", "journal"],
        "tests": [],
        "state": [],
        "verify": [
            "python -m pytest tests/test_pnl.py tests/test_pnl_basis.py -q",
            "open /?page=pnl and open a trade dossier",
        ],
        "notes": [
            "pnl_service.py imports journal, selection, services.charts and services.labels — restore the journal feature and _shared first.",
            "The P&L sync reuses the journal sync job (services/journal_service.start_sync_job).",
        ],
        "screenshots": ["pnl.png", "trade-dossier.png"],
    },
    "backtest": {
        "title": "Backtest",
        "page": "backtest",
        "icon": "📊",
        "partial": "backtest.html",
        "description": (
            "Backtest workspace: pick a cached symbol and one of the equity strategy "
            "engines, run the engine over historical candles, then inspect metrics, the "
            "equity curve, per-trade rows and the saved result files. Also shipped the "
            "`run_backtest.py` / `run_all.py` CLI equivalents."
        ),
        "endpoints": ["GET /api/backtest/context", "POST /api/backtest"],
        "files": [
            frm("backtest/services/backtest_service.py", "services/backtest_service.py", "Backtest job + page context."),
            frm("backtest/backtest/engine.py", "backtest/engine.py", "Vectorised equity backtest engine."),
            frm("backtest/backtest/__init__.py", "backtest/__init__.py", "Package marker."),
            frm("backtest/run_backtest.py", "run_backtest.py", "CLI backtest entry point."),
            frm("backtest/run_all.py", "run_all.py", "CLI comparison of every strategy."),
            frm("backtest/templates/partials/backtest.html", "templates/partials/backtest.html", "Page markup."),
            frm("backtest/tests/test_engine.py", "tests/test_engine.py", "Engine tests."),
        ],
        "fragments": [
            frag("backtest/fragments/dashboard.js", "static/dashboard.js", "[inactive:backtest]", "The Backtest page module."),
            frag("backtest/fragments/style.css", "static/style.css", "[inactive:backtest]", "Vault card, metric and result-line rules."),
            frag("backtest/fragments/app_routes.py", "app.py", "[inactive:backtest]", "Backtest routes."),
            frag("_shared/fragments/app_imports.py", "app.py", "[inactive:imports]", "`backtest_service` import."),
            frag("_shared/fragments/app_render_index_original.py", "app.py", "[inactive:index-context]", "Add the `\"backtest\": backtest_service.page_context()` context key."),
            frag("_shared/fragments/index_boot_keys.html", "templates/index.html", "[inactive:boot]", "BOOT.backtest is dereferenced by the template — it must come back with the page."),
            frag("_shared/fragments/index_includes.html", "templates/index.html", "[inactive:pages]", "backtest.html include."),
            frag("_shared/fragments/app_nav_entries.py", "app.py", "[inactive:nav]", "Backtest NAV entry."),
            frag("_shared/fragments/store_settings_keys.py", "services/store.py", "DEFAULT_SETTINGS / load_settings()", "engine / tf_choice / unit / interval / notional keys."),
            frag("_shared/fragments/style_responsive.css", "static/style.css", "Responsive block", "bt-metrics / bt-charts media rules."),
        ],
        "deps": ["_shared"],
        "tests": [],
        "state": [],
        "verify": [
            "python -m pytest tests/test_engine.py -q",
            "open /?page=backtest and run a backtest on a cached symbol",
        ],
        "notes": [
            "Needs the equity strategy stack (`_shared/equity`) and services/jobs.py (which stayed active).",
            "results/ (saved backtest outputs) stayed in place as a cache directory.",
        ],
        "screenshots": ["backtest.png", "backtest-results.png"],
    },
    "journal": {
        "title": "Trade Journal",
        "page": "journal",
        "icon": "📒",
        "partial": "journal.html",
        "description": (
            "Trade Journal workspace: the hypothetical trade log with outcomes, "
            "MFE/MAE, books A/B/C and the end-of-day sync that resolves open trades "
            "against Upstox candles. Data lived in `state/trade_journal.json`."
        ),
        "endpoints": [
            "GET  /api/journal",
            "POST /api/journal/sync",
            "GET  /api/journal/export.csv",
            "POST /api/journal/clear",
        ],
        "files": [
            frm("journal/services/journal_service.py", "services/journal_service.py", "Journal context, sync job, CSV export."),
            frm("journal/journal.py", "journal.py", "Journal model, outcome resolution, sync engine."),
            frm("journal/journal_sync.py", "journal_sync.py", "CLI rebuild of the journal."),
            frm("journal/templates/partials/journal.html", "templates/partials/journal.html", "Page markup."),
            frm("journal/tests/test_journal.py", "tests/test_journal.py", "Journal engine tests."),
        ],
        "fragments": [
            frag("journal/fragments/dashboard.js", "static/dashboard.js", "[inactive:journal]", "The Journal page module."),
            frag("journal/fragments/style.css", "static/style.css", "[inactive:journal]", "Custom date-range rules."),
            frag("journal/fragments/app_routes.py", "app.py", "[inactive:journal]", "Journal routes."),
            frag("_shared/fragments/app_imports.py", "app.py", "[inactive:imports]", "`journal_service` import."),
            frag("_shared/fragments/app_render_index_original.py", "app.py", "[inactive:index-context]", "Add the `\"journal\": journal_service.page_context(args)` context key."),
            frag("_shared/fragments/index_includes.html", "templates/index.html", "[inactive:pages]", "journal.html include."),
            frag("_shared/fragments/app_nav_entries.py", "app.py", "[inactive:nav]", "Trade Journal NAV entry."),
            frag("_shared/fragments/store_settings_keys.py", "services/store.py", "DEFAULT_SETTINGS / load_settings()", "journal_preset / notional keys."),
            frag("_shared/fragments/conftest_fixtures.py", "tests/conftest.py", "[inactive:fixtures]", "synthetic_journal / weekday_range fixtures (shared with the P&L tests)."),
            frag("_shared/fragments/style_responsive.css", "static/style.css", "Responsive block", "Book-grid media rules."),
        ],
        "deps": ["_shared"],
        "tests": [],
        "state": [frm("journal/state/trade_journal.json", "state/trade_journal.json", "The trade journal data (778 KB, preserved).")],
        "verify": [
            "python -m pytest tests/test_journal.py -q",
            "open /?page=journal and run the end-of-day sync",
        ],
        "notes": [
            "journal.py imports strategies and scanner.get_strategy_trade_levels; journal_service imports selection, labels and services/jobs (active).",
            "Restore the `journal_preset`/`notional` settings keys or the page falls back to defaults.",
        ],
        "screenshots": ["journal.png"],
    },
    "api-monitor": {
        "title": "API Calls & Data monitor",
        "page": "api-monitor",
        "icon": "📡",
        "partial": "api_monitor.html",
        "description": (
            "Observability page for the Upstox integration: the request log with "
            "latency/status, a manual test call, the dataset inspector for cached CSVs "
            "and the API health summary."
        ),
        "endpoints": [
            "GET  /api/api-monitor",
            "POST /api/api-monitor/test",
            "POST /api/api-monitor/clear",
            "GET  /api/api-monitor/dataset",
        ],
        "files": [
            frm("api-monitor/services/api_monitor_service.py", "services/api_monitor_service.py", "Monitor view model, test call, dataset inspector."),
            frm("api-monitor/templates/partials/api_monitor.html", "templates/partials/api_monitor.html", "Page markup."),
        ],
        "fragments": [
            frag("api-monitor/fragments/dashboard.js", "static/dashboard.js", "[inactive:api-monitor]", "The API-monitor page module."),
            frag("api-monitor/fragments/style.css", "static/style.css", "[inactive:api-monitor]", "Health / dataset / preview rules."),
            frag("api-monitor/fragments/app_routes.py", "app.py", "[inactive:api-monitor]", "API-monitor routes."),
            frag("_shared/fragments/app_imports.py", "app.py", "[inactive:imports]", "`api_monitor_service` import."),
            frag("_shared/fragments/app_render_index_original.py", "app.py", "[inactive:index-context]", "Add the `\"api\": api_monitor_service.context()` context key."),
            frag("_shared/fragments/index_includes.html", "templates/index.html", "[inactive:pages]", "api_monitor.html include."),
            frag("_shared/fragments/app_nav_entries.py", "app.py", "[inactive:nav]", "API Calls & Data NAV entry."),
            frag("_shared/fragments/style_responsive.css", "static/style.css", "Responsive block", "dataset-summary media rules."),
        ],
        "deps": ["_shared"],
        "tests": [],
        "state": [],
        "verify": [
            "python -m pytest tests/test_api_tracker.py -q",
            "open /?page=api-monitor and run the test call",
        ],
        "notes": [
            "api_tracker.py stayed active because data_loader/instruments/nifty_oi log through it; only the page service moved.",
            "api_monitor_service.py imports get_resolver() from services.common, so restore the _shared common-equity fragment first.",
        ],
        "screenshots": ["api-monitor.png"],
    },
    "strategies": {
        "title": "Strategies manager",
        "page": "strategies",
        "icon": "🧠",
        "partial": "strategies.html",
        "description": (
            "Strategy-manager workspace: browse the equity strategy engines, their "
            "parameters and source, inspect the tracked strategy state and preview "
            "signal behaviour."
        ),
        "endpoints": [
            "GET  /api/strategies",
            "POST /api/strategies",
            "POST /api/strategies/inspect",
        ],
        "files": [
            frm("strategies/services/strategies_service.py", "services/strategies_service.py", "Strategy study context, create/inspect."),
            frm("strategies/templates/partials/strategies.html", "templates/partials/strategies.html", "Page markup."),
            frm("strategies/tests/test_strategies.py", "tests/test_strategies.py", "Strategy engines + CLI."),
            frm("strategies/tests/test_strategies_api.py", "tests/test_strategies_api.py", "Strategies routes."),
        ],
        "fragments": [
            frag("strategies/fragments/dashboard.js", "static/dashboard.js", "[inactive:strategies]", "The Strategies page module."),
            frag("strategies/fragments/style.css", "static/style.css", "[inactive:strategies]", "Param tile, doc block and flow rules."),
            frag("strategies/fragments/app_routes.py", "app.py", "[inactive:strategies]", "Strategies routes."),
            frag("_shared/fragments/app_imports.py", "app.py", "[inactive:imports]", "`strategies_service` import."),
            frag("_shared/fragments/app_render_index_original.py", "app.py", "[inactive:index-context]", "Add the `\"strategies_ctx\": strategies_service.study_context(args)` context key (also needed by the sidebar engine card)."),
            frag("_shared/fragments/index_includes.html", "templates/index.html", "[inactive:pages]", "strategies.html include."),
            frag("_shared/fragments/app_nav_entries.py", "app.py", "[inactive:nav]", "Strategies NAV entry."),
            frag("_shared/fragments/style_responsive.css", "static/style.css", "Responsive block", "flow-grid media rules."),
        ],
        "deps": ["_shared"],
        "tests": [],
        "state": [],
        "verify": [
            "python -m pytest tests/test_strategies.py tests/test_strategies_api.py -q",
            "open /?page=strategies and inspect an engine",
        ],
        "notes": [
            "Requires inactive/_shared/equity (the `strategies/` plugin package and the strategy modules) and journal.",
        ],
        "screenshots": ["strategies.png"],
    },
    "theme-studio": {
        "title": "Theme Studio",
        "page": "theme",
        "icon": "🎨",
        "partial": "theme_studio.html",
        "description": (
            "Appearance editor: preset gallery, live custom-palette editor with contrast "
            "warnings, saved themes, ambient/compact/hover-sidebar toggles and palette "
            "export. The theme *engine* stayed active because the shell and the Nifty "
            "atmosphere buttons need it."
        ),
        "endpoints": [
            "POST /api/theme (custom palette + appearance toggles)",
            "POST /api/theme/save",
            "POST /api/theme/delete",
            "POST /api/theme/reset",
            "GET  /api/theme/export",
        ],
        "files": [
            frm("theme-studio/templates/partials/theme_studio.html", "templates/partials/theme_studio.html", "Page markup."),
            frm("theme-studio/tests/test_theme_studio.py", "tests/test_theme_studio.py", "Studio API + preview tests."),
        ],
        "fragments": [
            frag("theme-studio/fragments/dashboard.js", "static/dashboard.js", "[inactive:theme-studio]", "The Theme Studio UI module (the appearance engine above the anchor stayed active)."),
            frag("theme-studio/fragments/style.css", "static/style.css", "[inactive:theme-studio]", "Preset gallery, swatch and preview rules."),
            frag("theme-studio/fragments/app_theme_set.py", "app.py", "[inactive:theme-studio]", "POST /api/theme."),
            frag("theme-studio/fragments/app_theme_admin.py", "app.py", "[inactive:theme-studio-admin]", "Save / delete / reset / export routes."),
            frag("theme-studio/fragments/theme_mutations.py", "services/theme.py", "[inactive:studio-mutations]", "set_palette / save_current_theme / delete_saved_theme / reset_theme / export_palette."),
            frag("theme-studio/fragments/sidebar_theme_link.html", "templates/partials/_sidebar.html", "[inactive:theme-mini]", "Sidebar appearance link."),
            frag("_shared/fragments/app_render_index_original.py", "app.py", "[inactive:index-context]", "Add the `\"theme_ctx\"` context key."),
            frag("_shared/fragments/index_includes.html", "templates/index.html", "[inactive:pages]", "theme_studio.html include."),
            frag("_shared/fragments/app_nav_entries.py", "app.py", "[inactive:nav]", "Theme Studio NAV entry."),
            frag("_shared/fragments/style_responsive.css", "static/style.css", "Responsive block", "theme-hero / preview-metrics media rules."),
        ],
        "deps": [],
        "tests": [],
        "state": [],
        "verify": [
            "python -m pytest tests/test_theme_studio.py tests/test_theme.py -q",
            "open /?page=theme and apply a preset + save a custom palette",
        ],
        "notes": [
            "GET /api/theme and POST /api/theme/apply stayed active — do not duplicate them.",
            "The dashboard.js fragment starts *after* `window.DeskTheme`; the appearance engine (hexToRgb … applyThemeDom, DeskTheme) is still in static/dashboard.js.",
        ],
        "screenshots": ["theme-studio.png"],
    },
}

SHARED = {
    "title": "Shared deactivated code",
    "description": (
        "Modules used by two or more deactivated features, plus the fragments cut out "
        "of files that are still active. Restore this folder **first** — every feature "
        "RESTORE.md assumes it is back."
    ),
    "files": [
        frm("_shared/equity/strategies/__init__.py", "strategies/__init__.py", "Equity strategy plugin registry."),
        frm("_shared/equity/strategies/bullish_3c.py", "strategies/bullish_3c.py", "3-candle plugin."),
        frm("_shared/equity/strategies/bullish_adapter.py", "strategies/bullish_adapter.py", "Signal adapter."),
        frm("_shared/equity/strategies/bullish_h1.py", "strategies/bullish_h1.py", "H1 plugin."),
        frm("_shared/equity/strategies/bullish_h2.py", "strategies/bullish_h2.py", "H2 plugin."),
        frm("_shared/equity/strategies/bullish_h3.py", "strategies/bullish_h3.py", "H3 plugin."),
        frm("_shared/equity/strategies/bullish_h4.py", "strategies/bullish_h4.py", "H4 plugin."),
        frm("_shared/equity/strategies/bullish_h5.py", "strategies/bullish_h5.py", "H5 plugin."),
        frm("_shared/equity/strategies/bullish_vwap.py", "strategies/bullish_vwap.py", "VWAP plugin."),
        frm("_shared/equity/strategies/template.py", "strategies/template.py", "New-strategy template."),
        frm("_shared/equity/strategy_core.py", "strategy_core.py", "Backtest primitives + CLI."),
        frm("_shared/equity/hybrid_engine.py", "hybrid_engine.py", "Hybrid engine base."),
        frm("_shared/equity/hybrid_h1_pyramid.py", "hybrid_h1_pyramid.py", "H1 strategy."),
        frm("_shared/equity/hybrid_h2_confirmation_extension.py", "hybrid_h2_confirmation_extension.py", "H2 strategy."),
        frm("_shared/equity/hybrid_h3_aplus_confluence.py", "hybrid_h3_aplus_confluence.py", "H3 strategy."),
        frm("_shared/equity/hybrid_h4_trend_runner.py", "hybrid_h4_trend_runner.py", "H4 strategy."),
        frm("_shared/equity/hybrid_h5_adaptive_master.py", "hybrid_h5_adaptive_master.py", "H5 strategy."),
        frm("_shared/equity/three_candle_bullish.py", "three_candle_bullish.py", "3-candle engine."),
        frm("_shared/equity/vwap_bullish.py", "vwap_bullish.py", "VWAP engine."),
        frm("_shared/equity/indicators.py", "indicators.py", "Legacy indicator helpers (unused by the active app)."),
        frm("_shared/equity/scanner.py", "scanner.py", "Watchlist scanner."),
        frm("_shared/equity/selection.py", "selection.py", "One-setup-per-stock selection (journal/P&L)."),
        frm("_shared/equity/instruments.py", "instruments.py", "Upstox instrument master resolver."),
        frm("_shared/services/charts.py", "services/charts.py", "/api/chart payload builder."),
        frm("_shared/services/labels.py", "services/labels.py", "Chip labels + journal presets."),
        frm("_shared/tests/test_charts.py", "tests/test_charts.py", "Chart payload tests."),
        frm("_shared/tests/test_instruments.py", "tests/test_instruments.py", "Resolver tests."),
        frm("_shared/tests/test_jobs.py", "tests/test_jobs.py", "Job registry + scan/backtest job routes."),
        frm("_shared/tests/test_selection.py", "tests/test_selection.py", "Selection tests."),
    ],
    "fragments": [
        frag("_shared/fragments/common_equity_helpers.py", "services/common.py", "[inactive:equity-helpers]", "Resolver, candle-cache helpers, sparkline, timeframe_label, watchlist_with_status + __all__ entries."),
        frag("_shared/fragments/store_watchlist.py", "services/store.py", "[inactive:store-feature-state]", "Watchlist persistence."),
        frag("_shared/fragments/store_manual_keys_chartink.py", "services/store.py", "[inactive:store-feature-state]", "Manual instrument keys + Chartink UI state."),
        frag("_shared/fragments/store_strategy_helpers.py", "services/store.py", "[inactive:store-strategy-helpers]", "tracked_strategy_ids() / journal_notional()."),
        frag("_shared/fragments/store_settings_keys.py", "services/store.py", "DEFAULT_SETTINGS / load_settings()", "Settings keys + validation for the deactivated features."),
        frag("_shared/fragments/dashboard_engine_controls.js", "static/dashboard.js", "[inactive:engine-controls] + [inactive:engine-controls-call]", "bindSettings() and its boot() call."),
        frag("_shared/fragments/style_filter_pills.css", "static/style.css", "[inactive:filter-pills]", "Filter pills / tabs."),
        frag("_shared/fragments/style_mini_charts.css", "static/style.css", "[inactive:mini-charts]", "Mini SVG chart / chart-tip rules."),
        frag("_shared/fragments/style_details_misc.css", "static/style.css", "[inactive:details-misc]", "details.panel / bullets rules."),
        frag("_shared/fragments/style_responsive.css", "static/style.css", "Responsive block", "Page-specific media-query rules."),
        frag("_shared/fragments/app_imports.py", "app.py", "[inactive:imports]", "Reference import block."),
        frag("_shared/fragments/app_nav_entries.py", "app.py", "[inactive:nav]", "All eight NAV entries."),
        frag("_shared/fragments/app_render_index_original.py", "app.py", "[inactive:index-context]", "Reference context block."),
        frag("_shared/fragments/app_chart_route.py", "app.py", "[inactive:chart]", "/api/chart route."),
        frag("_shared/fragments/index_includes.html", "templates/index.html", "[inactive:pages]", "All eight partial includes."),
        frag("_shared/fragments/index_boot_keys.html", "templates/index.html", "[inactive:boot]", "Extra __BOOT__ keys."),
        frag("_shared/fragments/index_topbar_pills.html", "templates/index.html", "[inactive:topbar]", "Topbar pills."),
        frag("_shared/fragments/conftest_fixtures.py", "tests/conftest.py", "[inactive:fixtures]", "synthetic_journal / weekday_range."),
    ],
    "verify": [
        "python -c \"import strategies, strategy_core, scanner, selection, instruments, services.charts, services.labels\"",
        "python -m pytest tests/test_charts.py tests/test_instruments.py tests/test_jobs.py tests/test_selection.py -q",
    ],
    "notes": [
        "Copying the equity modules back is enough for the modules to import; the /api/chart route and the settings keys still need their own fragments.",
        "services/jobs.py stayed active, so no restore is needed for the job registry itself.",
        "api_tracker.py stayed active.",
    ],
}


def render_feature(name: str, feature: dict) -> str:
    lines = [
        f"# Restore — {feature['title']}",
        "",
        f"**Status:** inactive since {GENERATED}",
        f"**Page id:** `{feature['page']}`  ·  **Partial:** `templates/partials/{feature['partial']}`",
        f"**Manifest:** `inactive/manifest.json` → `features.{name}`",
        "",
        "## What this feature does",
        "",
        feature["description"],
        "",
    ]
    if feature["screenshots"]:
        shots = ", ".join(f"`inactive/docs/screenshots/{s}`" for s in feature["screenshots"])
        lines += [f"Screenshots: {shots}", ""]
    lines += ["## Endpoints it adds", ""]
    for endpoint in feature["endpoints"]:
        lines.append(f"- `{endpoint}`")
    lines += ["", "## Restore procedure", ""]
    deps = feature["deps"]
    if deps:
        lines.append(
            "1. Restore the dependencies first: "
            + ", ".join(f"`inactive/{d}/RESTORE.md`" if d != "_shared" else "`inactive/_shared/RESTORE.md`" for d in deps)
            + "."
        )
    else:
        lines.append("1. No shared dependency is required for this feature.")
    lines += [
        "2. Copy the feature files (and optionally the dependencies) back into the repo:",
        "",
        "   ```powershell",
        f"   python inactive/restore.py --feature {name} --with-deps --apply",
        "   ```",
        "",
        "   Or copy the rows of the *Files moved* table below by hand.",
        "3. Paste the backend fragments at their anchors in `app.py` (and the service files listed below).",
        "4. Copy the partial to `templates/partials/` and add the include at `{# [inactive:pages] #}` in `templates/index.html`.",
        "5. Add the NAV entry at `# [inactive:nav]` in `app.py` (and any sidebar fragment).",
        "6. Paste the JS fragment at its `// [inactive:…]` anchor inside the IIFE in `static/dashboard.js`.",
        "7. Paste the CSS fragments at their `/* [inactive:…] */` anchors in `static/style.css`.",
        "8. Copy the archived tests back to `tests/` and restore the state files (if any).",
        "9. Run the verification commands below.",
        "",
        "## Files moved",
        "",
        "| Inactive path | Restore to | Purpose |",
        "|---|---|---|",
    ]
    for entry in feature["files"]:
        lines.append(f"| `inactive/{entry['from']}` | `{entry['to']}` | {entry['purpose']} |")
    lines += ["", "## Code fragments (paste at the anchor)", "", "| Fragment | Target | Anchor | Notes |", "|---|---|---|---|"]
    for entry in feature["fragments"]:
        anchor = entry["anchor"]
        anchor_text = anchor if " " in anchor else f"`{anchor}`"
        lines.append(f"| `inactive/{entry['from']}` | `{entry['target']}` | {anchor_text} | {entry['note']} |")
    if feature["tests"]:
        lines += ["", "## Tests", ""]
        for entry in feature["tests"]:
            lines.append(f"- `inactive/{entry['from']}` → `{entry['to']}`")
    if feature["state"]:
        lines += ["", "## State files (copy back to `state/`)", ""]
        for entry in feature["state"]:
            lines.append(f"- `inactive/{entry['from']}` → `{entry['to']}` — {entry['purpose']}")
    lines += ["", "## Verification", ""]
    for command in feature["verify"]:
        lines.append(f"- `{command}`")
    if feature["notes"]:
        lines += ["", "## Notes / gotchas", ""]
        for note in feature["notes"]:
            lines.append(f"- {note}")
    lines += [
        "",
        "## Back to the master guide",
        "",
        "`inactive/RESTORE.md` — scope, anchor table, dependency graph and troubleshooting.",
        "",
    ]
    return "\n".join(lines)


def render_shared() -> str:
    lines = [
        "# Restore — shared deactivated code (`_shared/`)",
        "",
        f"**Status:** inactive since {GENERATED}",
        "**Manifest:** `inactive/manifest.json` → `shared`",
        "",
        "## What this folder is",
        "",
        SHARED["description"],
        "",
        "## Restore procedure",
        "",
        "1. Copy the equity stack and the shared services back:",
        "",
        "   ```powershell",
        "   python inactive/restore.py --feature _shared --apply",
        "   ```",
        "",
        "2. Paste the service fragments at their anchors: `services/common.py` (`[inactive:equity-helpers]`),",
        "   `services/store.py` (`[inactive:store-feature-state]`, `[inactive:store-strategy-helpers]`) and",
        "   `services/theme.py` (`[inactive:studio-mutations]`, only for the Theme Studio).",
        "3. Paste the frontend fragments at their anchors (`static/dashboard.js`, `static/style.css`).",
        "4. Paste the app.py / template fragments only when the feature that needs them is restored.",
        "5. Run the verification below.",
        "",
        "## Files moved",
        "",
        "| Inactive path | Restore to | Purpose |",
        "|---|---|---|",
    ]
    for entry in SHARED["files"]:
        lines.append(f"| `inactive/{entry['from']}` | `{entry['to']}` | {entry['purpose']} |")
    lines += ["", "## Code fragments", "", "| Fragment | Target | Anchor | Notes |", "|---|---|---|---|"]
    for entry in SHARED["fragments"]:
        lines.append(f"| `inactive/{entry['from']}` | `{entry['target']}` | {entry['anchor']} | {entry['note']} |")
    lines += ["", "## Verification", ""]
    for command in SHARED["verify"]:
        lines.append(f"- `{command}`")
    lines += ["", "## Notes / gotchas", ""]
    for note in SHARED["notes"]:
        lines.append(f"- {note}")
    lines += ["", "`inactive/RESTORE.md` — master guide.", ""]
    return "\n".join(lines)


def main() -> None:
    manifest = {
        "generated": GENERATED,
        "active_pages": ["nifty", "telegram"],
        "active_routes": [
            "/",
            "/api/health",
            "/api/jobs/<job_id>",
            "GET|POST /api/settings",
            "GET /api/theme",
            "POST /api/theme/apply",
            "/api/nifty/*",
            "/api/telegram/*",
        ],
        "features": {},
        "shared": {
            "path": "_shared",
            "description": SHARED["description"],
            "files": SHARED["files"],
            "fragments": SHARED["fragments"],
            "verify": SHARED["verify"],
        },
    }
    for name, feature in FEATURES.items():
        manifest["features"][name] = {
            "title": feature["title"],
            "page": feature["page"],
            "partial": feature["partial"],
            "description": feature["description"],
            "endpoints": feature["endpoints"],
            "dependencies": feature["deps"],
            "files": feature["files"],
            "fragments": feature["fragments"],
            "tests": feature["tests"],
            "state": feature["state"],
            "verify": feature["verify"],
            "notes": feature["notes"],
        }
        (INACTIVE / name / "RESTORE.md").write_text(render_feature(name, feature), encoding="utf-8")
    (INACTIVE / "_shared" / "RESTORE.md").write_text(render_shared(), encoding="utf-8")
    (INACTIVE / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print("manifest + restore docs written")


if __name__ == "__main__":
    main()
