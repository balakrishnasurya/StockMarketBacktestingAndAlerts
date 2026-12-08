# Restore — shared deactivated code (`_shared/`)

**Status:** inactive since 2026-12-03
**Manifest:** `inactive/manifest.json` → `shared`

## What this folder is

Modules used by two or more deactivated features, plus the fragments cut out of files that are still active. Restore this folder **first** — every feature RESTORE.md assumes it is back.

## Restore procedure

1. Copy the equity stack and the shared services back:

   ```powershell
   python inactive/restore.py --feature _shared --apply
   ```

2. Paste the service fragments at their anchors: `services/common.py` (`[inactive:equity-helpers]`),
   `services/store.py` (`[inactive:store-feature-state]`, `[inactive:store-strategy-helpers]`) and
   `services/theme.py` (`[inactive:studio-mutations]`, only for the Theme Studio).
3. Paste the frontend fragments at their anchors (`static/dashboard.js`, `static/style.css`).
4. Paste the app.py / template fragments only when the feature that needs them is restored.
5. Run the verification below.

## Files moved

| Inactive path | Restore to | Purpose |
|---|---|---|
| `inactive/_shared/equity/strategies/__init__.py` | `strategies/__init__.py` | Equity strategy plugin registry. |
| `inactive/_shared/equity/strategies/bullish_3c.py` | `strategies/bullish_3c.py` | 3-candle plugin. |
| `inactive/_shared/equity/strategies/bullish_adapter.py` | `strategies/bullish_adapter.py` | Signal adapter. |
| `inactive/_shared/equity/strategies/bullish_h1.py` | `strategies/bullish_h1.py` | H1 plugin. |
| `inactive/_shared/equity/strategies/bullish_h2.py` | `strategies/bullish_h2.py` | H2 plugin. |
| `inactive/_shared/equity/strategies/bullish_h3.py` | `strategies/bullish_h3.py` | H3 plugin. |
| `inactive/_shared/equity/strategies/bullish_h4.py` | `strategies/bullish_h4.py` | H4 plugin. |
| `inactive/_shared/equity/strategies/bullish_h5.py` | `strategies/bullish_h5.py` | H5 plugin. |
| `inactive/_shared/equity/strategies/bullish_vwap.py` | `strategies/bullish_vwap.py` | VWAP plugin. |
| `inactive/_shared/equity/strategies/template.py` | `strategies/template.py` | New-strategy template. |
| `inactive/_shared/equity/strategy_core.py` | `strategy_core.py` | Backtest primitives + CLI. |
| `inactive/_shared/equity/hybrid_engine.py` | `hybrid_engine.py` | Hybrid engine base. |
| `inactive/_shared/equity/hybrid_h1_pyramid.py` | `hybrid_h1_pyramid.py` | H1 strategy. |
| `inactive/_shared/equity/hybrid_h2_confirmation_extension.py` | `hybrid_h2_confirmation_extension.py` | H2 strategy. |
| `inactive/_shared/equity/hybrid_h3_aplus_confluence.py` | `hybrid_h3_aplus_confluence.py` | H3 strategy. |
| `inactive/_shared/equity/hybrid_h4_trend_runner.py` | `hybrid_h4_trend_runner.py` | H4 strategy. |
| `inactive/_shared/equity/hybrid_h5_adaptive_master.py` | `hybrid_h5_adaptive_master.py` | H5 strategy. |
| `inactive/_shared/equity/three_candle_bullish.py` | `three_candle_bullish.py` | 3-candle engine. |
| `inactive/_shared/equity/vwap_bullish.py` | `vwap_bullish.py` | VWAP engine. |
| `inactive/_shared/equity/indicators.py` | `indicators.py` | Legacy indicator helpers (unused by the active app). |
| `inactive/_shared/equity/scanner.py` | `scanner.py` | Watchlist scanner. |
| `inactive/_shared/equity/selection.py` | `selection.py` | One-setup-per-stock selection (journal/P&L). |
| `inactive/_shared/equity/instruments.py` | `instruments.py` | Upstox instrument master resolver. |
| `inactive/_shared/services/charts.py` | `services/charts.py` | /api/chart payload builder. |
| `inactive/_shared/services/labels.py` | `services/labels.py` | Chip labels + journal presets. |
| `inactive/_shared/tests/test_charts.py` | `tests/test_charts.py` | Chart payload tests. |
| `inactive/_shared/tests/test_instruments.py` | `tests/test_instruments.py` | Resolver tests. |
| `inactive/_shared/tests/test_jobs.py` | `tests/test_jobs.py` | Job registry + scan/backtest job routes. |
| `inactive/_shared/tests/test_selection.py` | `tests/test_selection.py` | Selection tests. |

## Code fragments

| Fragment | Target | Anchor | Notes |
|---|---|---|---|
| `inactive/_shared/fragments/common_equity_helpers.py` | `services/common.py` | [inactive:equity-helpers] | Resolver, candle-cache helpers, sparkline, timeframe_label, watchlist_with_status + __all__ entries. |
| `inactive/_shared/fragments/store_watchlist.py` | `services/store.py` | [inactive:store-feature-state] | Watchlist persistence. |
| `inactive/_shared/fragments/store_manual_keys_chartink.py` | `services/store.py` | [inactive:store-feature-state] | Manual instrument keys + Chartink UI state. |
| `inactive/_shared/fragments/store_strategy_helpers.py` | `services/store.py` | [inactive:store-strategy-helpers] | tracked_strategy_ids() / journal_notional(). |
| `inactive/_shared/fragments/store_settings_keys.py` | `services/store.py` | DEFAULT_SETTINGS / load_settings() | Settings keys + validation for the deactivated features. |
| `inactive/_shared/fragments/dashboard_engine_controls.js` | `static/dashboard.js` | [inactive:engine-controls] + [inactive:engine-controls-call] | bindSettings() and its boot() call. |
| `inactive/_shared/fragments/style_filter_pills.css` | `static/style.css` | [inactive:filter-pills] | Filter pills / tabs. |
| `inactive/_shared/fragments/style_mini_charts.css` | `static/style.css` | [inactive:mini-charts] | Mini SVG chart / chart-tip rules. |
| `inactive/_shared/fragments/style_details_misc.css` | `static/style.css` | [inactive:details-misc] | details.panel / bullets rules. |
| `inactive/_shared/fragments/style_responsive.css` | `static/style.css` | Responsive block | Page-specific media-query rules. |
| `inactive/_shared/fragments/app_imports.py` | `app.py` | [inactive:imports] | Reference import block. |
| `inactive/_shared/fragments/app_nav_entries.py` | `app.py` | [inactive:nav] | All eight NAV entries. |
| `inactive/_shared/fragments/app_render_index_original.py` | `app.py` | [inactive:index-context] | Reference context block. |
| `inactive/_shared/fragments/app_chart_route.py` | `app.py` | [inactive:chart] | /api/chart route. |
| `inactive/_shared/fragments/index_includes.html` | `templates/index.html` | [inactive:pages] | All eight partial includes. |
| `inactive/_shared/fragments/index_boot_keys.html` | `templates/index.html` | [inactive:boot] | Extra __BOOT__ keys. |
| `inactive/_shared/fragments/index_topbar_pills.html` | `templates/index.html` | [inactive:topbar] | Topbar pills. |
| `inactive/_shared/fragments/conftest_fixtures.py` | `tests/conftest.py` | [inactive:fixtures] | synthetic_journal / weekday_range. |

## Verification

- `python -c "import strategies, strategy_core, scanner, selection, instruments, services.charts, services.labels"`
- `python -m pytest tests/test_charts.py tests/test_instruments.py tests/test_jobs.py tests/test_selection.py -q`

## Notes / gotchas

- Copying the equity modules back is enough for the modules to import; the /api/chart route and the settings keys still need their own fragments.
- services/jobs.py stayed active, so no restore is needed for the job registry itself.
- api_tracker.py stayed active.

`inactive/RESTORE.md` — master guide.
