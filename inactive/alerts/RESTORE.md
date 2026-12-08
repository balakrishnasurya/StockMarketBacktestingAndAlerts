# Restore — Alerts (scanner + Chartink watchlist)

**Status:** inactive since 2026-12-03
**Page id:** `alerts`  ·  **Partial:** `templates/partials/alerts.html`
**Manifest:** `inactive/manifest.json` → `features.alerts`

## What this feature does

The equity scanner workspace: a Chartink-synced watchlist with manual symbol entry, the engine/timeframe controls, manual and auto-refresh scans, the per-symbol alert history (with CSV export) and the alert chart modal. It was the consumer of the equity strategy stack.

Screenshots: `inactive/docs/screenshots/alerts.png`, `inactive/docs/screenshots/mobile-alerts.png`

## Endpoints it adds

- `GET  /api/watchlist`
- `POST /api/watchlist/add | remove | clear | manual-key`
- `POST /api/watchlist/chartink | chartink/undo | chartink/dismiss`
- `POST /api/scan`
- `GET  /api/scan/latest`
- `POST /api/alerts/history/clear`
- `GET  /api/alerts/history.csv`
- `GET  /api/chart (shared with P&L / Journal / Backtest)`

## Restore procedure

1. Restore the dependencies first: `inactive/_shared/RESTORE.md`, `inactive/journal/RESTORE.md`.
2. Copy the feature files (and optionally the dependencies) back into the repo:

   ```powershell
   python inactive/restore.py --feature alerts --with-deps --apply
   ```

   Or copy the rows of the *Files moved* table below by hand.
3. Paste the backend fragments at their anchors in `app.py` (and the service files listed below).
4. Copy the partial to `templates/partials/` and add the include at `{# [inactive:pages] #}` in `templates/index.html`.
5. Add the NAV entry at `# [inactive:nav]` in `app.py` (and any sidebar fragment).
6. Paste the JS fragment at its `// [inactive:…]` anchor inside the IIFE in `static/dashboard.js`.
7. Paste the CSS fragments at their `/* [inactive:…] */` anchors in `static/style.css`.
8. Copy the archived tests back to `tests/` and restore the state files (if any).
9. Run the verification commands below.

## Files moved

| Inactive path | Restore to | Purpose |
|---|---|---|
| `inactive/alerts/services/scan.py` | `services/scan.py` | Scan job + scan view model. |
| `inactive/alerts/chartink.py` | `chartink.py` | Chartink screener client. |
| `inactive/alerts/chartink_sync.py` | `chartink_sync.py` | Chartink → watchlist sync + undo. |
| `inactive/alerts/templates/partials/alerts.html` | `templates/partials/alerts.html` | Page markup. |
| `inactive/alerts/tests/test_alerts_watchlist.py` | `tests/test_alerts_watchlist.py` | Watchlist + Chartink routes. |
| `inactive/alerts/tests/test_chartink.py` | `tests/test_chartink.py` | Chartink client + sync. |
| `inactive/alerts/tests/test_scanner.py` | `tests/test_scanner.py` | Scanner engine. |
| `inactive/alerts/tests/test_multi_strategy.py` | `tests/test_multi_strategy.py` | Multi-engine scan. |

## Code fragments (paste at the anchor)

| Fragment | Target | Anchor | Notes |
|---|---|---|---|
| `inactive/alerts/fragments/dashboard.js` | `static/dashboard.js` | `[inactive:alerts]` | The whole Alerts page module (state, scan runner, auto-scan, alert chart, init). |
| `inactive/alerts/fragments/style.css` | `static/style.css` | `[inactive:alerts]` | Watchlist, scan-meta, Chartink banner and manage-panel rules. |
| `inactive/alerts/fragments/app_routes.py` | `app.py` | `[inactive:alerts]` | All watchlist / Chartink / scan / alert-history routes. |
| `inactive/alerts/fragments/app_alert_context.py` | `app.py` | `[inactive:index-context]` | _alert_context() helper + its call in _render_index(). |
| `inactive/alerts/fragments/sidebar_engine_card.html` | `templates/partials/_sidebar.html` | `[inactive:engine-card]` | Engine & timeframe card. |
| `inactive/alerts/fragments/sidebar_nav_badge.html` | `templates/partials/_sidebar.html` | `[inactive:nav-badge]` | Actionable-alerts badge in the nav loop. |
| `inactive/_shared/fragments/dashboard_engine_controls.js` | `static/dashboard.js` | [inactive:engine-controls] and [inactive:engine-controls-call] | bindSettings() plus its boot() call. |
| `inactive/_shared/fragments/app_chart_route.py` | `app.py` | `[inactive:chart]` | /api/chart route. |
| `inactive/alerts/fragments/store_alert_state.py` | `services/store.py` | `[inactive:store-feature-state]` | Alert-history + last-scan store helpers. |
| `inactive/_shared/fragments/store_watchlist.py` | `services/store.py` | `[inactive:store-feature-state]` | Watchlist persistence. |
| `inactive/_shared/fragments/store_manual_keys_chartink.py` | `services/store.py` | `[inactive:store-feature-state]` | Manual instrument keys + Chartink UI state. |
| `inactive/_shared/fragments/common_equity_helpers.py` | `services/common.py` | `[inactive:equity-helpers]` | Instrument resolver + watchlist_with_status + symbol snapshots. |
| `inactive/_shared/fragments/store_settings_keys.py` | `services/store.py` | DEFAULT_SETTINGS / load_settings() | Engine, timeframe, scan_all_engines, tracked_strategies and alerts_* settings keys. |
| `inactive/_shared/fragments/app_imports.py` | `app.py` | `[inactive:imports]` | `scan as scan_service` and the other imports the routes need. |
| `inactive/_shared/fragments/index_includes.html` | `templates/index.html` | `[inactive:pages]` | alerts.html include. |
| `inactive/_shared/fragments/index_topbar_pills.html` | `templates/index.html` | `[inactive:topbar]` | Timeframe / engine-count / last-scan pills. |
| `inactive/_shared/fragments/style_filter_pills.css` | `static/style.css` | `[inactive:filter-pills]` | Filter pills / tabs used by the scan table. |
| `inactive/_shared/fragments/style_responsive.css` | `static/style.css` | Responsive block | Watchlist grid media rules. |
| `inactive/_shared/fragments/app_nav_entries.py` | `app.py` | `[inactive:nav]` | Alerts NAV entry. |

## State files (copy back to `state/`)

- `inactive/alerts/state/watchlist.json` → `state/watchlist.json` — Last watchlist.
- `inactive/alerts/state/alert_history.json` → `state/alert_history.json` — Alert history (500 rows).
- `inactive/alerts/state/chartink_sync_log.json` → `state/chartink_sync_log.json` — Chartink sync log.

## Verification

- `python -m pytest tests/test_alerts_watchlist.py tests/test_chartink.py tests/test_scanner.py tests/test_multi_strategy.py -q`
- `open /?page=alerts and run a scan`

## Notes / gotchas

- services/scan.py imports journal.record_multi_scan_alerts, so the journal module must be restored too (or that call removed).
- The watchlist resolver lives in inactive/_shared/equity/instruments.py and is reached through the common-equity-helpers fragment; /api/health no longer reports resolver status.
- Chartink credentials/screener URL come from chartink_sync.py constants and .env — the original documentation section is archived in inactive/docs/README-original.md.
- The original Chartink HAR capture (chartink.com.har) is preserved in inactive/alerts/artifacts/ (git-ignored).

## Back to the master guide

`inactive/RESTORE.md` — scope, anchor table, dependency graph and troubleshooting.
