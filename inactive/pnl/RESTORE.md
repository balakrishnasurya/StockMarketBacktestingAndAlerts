# Restore — Today's P&L

**Status:** inactive since 2026-12-03
**Page id:** `pnl`  ·  **Partial:** `templates/partials/pnl.html`
**Manifest:** `inactive/manifest.json` → `features.pnl`

## What this feature does

Journal-derived P&L workspace: books A/B/C (all / one-per-candle / one-per-stock), gross vs net after estimated charges, the trade dossier modal with its own chart, and the alerts session strip.

Screenshots: `inactive/docs/screenshots/pnl.png`, `inactive/docs/screenshots/trade-dossier.png`

## Endpoints it adds

- `GET  /api/pnl`
- `POST /api/pnl/sync`
- `GET  /api/pnl/trade/<entry_id>`
- `GET  /api/chart (shared)`

## Restore procedure

1. Restore the dependencies first: `inactive/_shared/RESTORE.md`, `inactive/journal/RESTORE.md`.
2. Copy the feature files (and optionally the dependencies) back into the repo:

   ```powershell
   python inactive/restore.py --feature pnl --with-deps --apply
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
| `inactive/pnl/services/pnl_service.py` | `services/pnl_service.py` | P&L context, books, trade dossier. |
| `inactive/pnl/pnl_basis.py` | `pnl_basis.py` | Charges / gross-net basis arithmetic. |
| `inactive/pnl/templates/partials/pnl.html` | `templates/partials/pnl.html` | Page markup. |
| `inactive/pnl/tests/test_pnl.py` | `tests/test_pnl.py` | P&L page + dossier API. |
| `inactive/pnl/tests/test_pnl_basis.py` | `tests/test_pnl_basis.py` | Charges arithmetic. |

## Code fragments (paste at the anchor)

| Fragment | Target | Anchor | Notes |
|---|---|---|---|
| `inactive/pnl/fragments/dashboard.js` | `static/dashboard.js` | `[inactive:pnl]` | The P&L page module. |
| `inactive/pnl/fragments/style_part1.css` | `static/style.css` | `[inactive:pnl]` | Book tiles, hero tiles and path rules. |
| `inactive/pnl/fragments/style_part2.css` | `static/style.css` | `[inactive:pnl-dossier]` | Trade-dossier rules (the .seg/.seg-btn rules stayed active because Nifty/Telegram use them). |
| `inactive/pnl/fragments/app_routes.py` | `app.py` | `[inactive:pnl]` | P&L routes. |
| `inactive/_shared/fragments/app_chart_route.py` | `app.py` | `[inactive:chart]` | /api/chart route used by the dossier modal. |
| `inactive/_shared/fragments/app_imports.py` | `app.py` | `[inactive:imports]` | `pnl_service` import. |
| `inactive/_shared/fragments/app_render_index_original.py` | `app.py` | `[inactive:index-context]` | Add the `"pnl": pnl_service.page_context(args)` context key. |
| `inactive/_shared/fragments/index_includes.html` | `templates/index.html` | `[inactive:pages]` | pnl.html include. |
| `inactive/_shared/fragments/app_nav_entries.py` | `app.py` | `[inactive:nav]` | P&L NAV entry. |
| `inactive/_shared/fragments/store_settings_keys.py` | `services/store.py` | DEFAULT_SETTINGS / load_settings() | pnl_book and pnl_include_charges keys. |
| `inactive/_shared/fragments/conftest_fixtures.py` | `tests/conftest.py` | `[inactive:fixtures]` | The synthetic_journal fixture the P&L tests use. |

## Verification

- `python -m pytest tests/test_pnl.py tests/test_pnl_basis.py -q`
- `open /?page=pnl and open a trade dossier`

## Notes / gotchas

- pnl_service.py imports journal, selection, services.charts and services.labels — restore the journal feature and _shared first.
- The P&L sync reuses the journal sync job (services/journal_service.start_sync_job).

## Back to the master guide

`inactive/RESTORE.md` — scope, anchor table, dependency graph and troubleshooting.
