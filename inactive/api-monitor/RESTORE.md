# Restore — API Calls & Data monitor

**Status:** inactive since 2026-12-03
**Page id:** `api-monitor`  ·  **Partial:** `templates/partials/api_monitor.html`
**Manifest:** `inactive/manifest.json` → `features.api-monitor`

## What this feature does

Observability page for the Upstox integration: the request log with latency/status, a manual test call, the dataset inspector for cached CSVs and the API health summary.

Screenshots: `inactive/docs/screenshots/api-monitor.png`

## Endpoints it adds

- `GET  /api/api-monitor`
- `POST /api/api-monitor/test`
- `POST /api/api-monitor/clear`
- `GET  /api/api-monitor/dataset`

## Restore procedure

1. Restore the dependencies first: `inactive/_shared/RESTORE.md`.
2. Copy the feature files (and optionally the dependencies) back into the repo:

   ```powershell
   python inactive/restore.py --feature api-monitor --with-deps --apply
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
| `inactive/api-monitor/services/api_monitor_service.py` | `services/api_monitor_service.py` | Monitor view model, test call, dataset inspector. |
| `inactive/api-monitor/templates/partials/api_monitor.html` | `templates/partials/api_monitor.html` | Page markup. |

## Code fragments (paste at the anchor)

| Fragment | Target | Anchor | Notes |
|---|---|---|---|
| `inactive/api-monitor/fragments/dashboard.js` | `static/dashboard.js` | `[inactive:api-monitor]` | The API-monitor page module. |
| `inactive/api-monitor/fragments/style.css` | `static/style.css` | `[inactive:api-monitor]` | Health / dataset / preview rules. |
| `inactive/api-monitor/fragments/app_routes.py` | `app.py` | `[inactive:api-monitor]` | API-monitor routes. |
| `inactive/_shared/fragments/app_imports.py` | `app.py` | `[inactive:imports]` | `api_monitor_service` import. |
| `inactive/_shared/fragments/app_render_index_original.py` | `app.py` | `[inactive:index-context]` | Add the `"api": api_monitor_service.context()` context key. |
| `inactive/_shared/fragments/index_includes.html` | `templates/index.html` | `[inactive:pages]` | api_monitor.html include. |
| `inactive/_shared/fragments/app_nav_entries.py` | `app.py` | `[inactive:nav]` | API Calls & Data NAV entry. |
| `inactive/_shared/fragments/style_responsive.css` | `static/style.css` | Responsive block | dataset-summary media rules. |

## Verification

- `python -m pytest tests/test_api_tracker.py -q`
- `open /?page=api-monitor and run the test call`

## Notes / gotchas

- api_tracker.py stayed active because data_loader/instruments/nifty_oi log through it; only the page service moved.
- api_monitor_service.py imports get_resolver() from services.common, so restore the _shared common-equity fragment first.

## Back to the master guide

`inactive/RESTORE.md` — scope, anchor table, dependency graph and troubleshooting.
