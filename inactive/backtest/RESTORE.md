# Restore — Backtest

**Status:** inactive since 2026-12-03
**Page id:** `backtest`  ·  **Partial:** `templates/partials/backtest.html`
**Manifest:** `inactive/manifest.json` → `features.backtest`

## What this feature does

Backtest workspace: pick a cached symbol and one of the equity strategy engines, run the engine over historical candles, then inspect metrics, the equity curve, per-trade rows and the saved result files. Also shipped the `run_backtest.py` / `run_all.py` CLI equivalents.

Screenshots: `inactive/docs/screenshots/backtest.png`, `inactive/docs/screenshots/backtest-results.png`

## Endpoints it adds

- `GET /api/backtest/context`
- `POST /api/backtest`

## Restore procedure

1. Restore the dependencies first: `inactive/_shared/RESTORE.md`.
2. Copy the feature files (and optionally the dependencies) back into the repo:

   ```powershell
   python inactive/restore.py --feature backtest --with-deps --apply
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
| `inactive/backtest/services/backtest_service.py` | `services/backtest_service.py` | Backtest job + page context. |
| `inactive/backtest/backtest/engine.py` | `backtest/engine.py` | Vectorised equity backtest engine. |
| `inactive/backtest/backtest/__init__.py` | `backtest/__init__.py` | Package marker. |
| `inactive/backtest/run_backtest.py` | `run_backtest.py` | CLI backtest entry point. |
| `inactive/backtest/run_all.py` | `run_all.py` | CLI comparison of every strategy. |
| `inactive/backtest/templates/partials/backtest.html` | `templates/partials/backtest.html` | Page markup. |
| `inactive/backtest/tests/test_engine.py` | `tests/test_engine.py` | Engine tests. |

## Code fragments (paste at the anchor)

| Fragment | Target | Anchor | Notes |
|---|---|---|---|
| `inactive/backtest/fragments/dashboard.js` | `static/dashboard.js` | `[inactive:backtest]` | The Backtest page module. |
| `inactive/backtest/fragments/style.css` | `static/style.css` | `[inactive:backtest]` | Vault card, metric and result-line rules. |
| `inactive/backtest/fragments/app_routes.py` | `app.py` | `[inactive:backtest]` | Backtest routes. |
| `inactive/_shared/fragments/app_imports.py` | `app.py` | `[inactive:imports]` | `backtest_service` import. |
| `inactive/_shared/fragments/app_render_index_original.py` | `app.py` | `[inactive:index-context]` | Add the `"backtest": backtest_service.page_context()` context key. |
| `inactive/_shared/fragments/index_boot_keys.html` | `templates/index.html` | `[inactive:boot]` | BOOT.backtest is dereferenced by the template — it must come back with the page. |
| `inactive/_shared/fragments/index_includes.html` | `templates/index.html` | `[inactive:pages]` | backtest.html include. |
| `inactive/_shared/fragments/app_nav_entries.py` | `app.py` | `[inactive:nav]` | Backtest NAV entry. |
| `inactive/_shared/fragments/store_settings_keys.py` | `services/store.py` | DEFAULT_SETTINGS / load_settings() | engine / tf_choice / unit / interval / notional keys. |
| `inactive/_shared/fragments/style_responsive.css` | `static/style.css` | Responsive block | bt-metrics / bt-charts media rules. |

## Verification

- `python -m pytest tests/test_engine.py -q`
- `open /?page=backtest and run a backtest on a cached symbol`

## Notes / gotchas

- Needs the equity strategy stack (`_shared/equity`) and services/jobs.py (which stayed active).
- results/ (saved backtest outputs) stayed in place as a cache directory.

## Back to the master guide

`inactive/RESTORE.md` — scope, anchor table, dependency graph and troubleshooting.
