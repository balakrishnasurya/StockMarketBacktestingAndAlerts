# Restore — Trade Journal

**Status:** inactive since 2026-12-03
**Page id:** `journal`  ·  **Partial:** `templates/partials/journal.html`
**Manifest:** `inactive/manifest.json` → `features.journal`

## What this feature does

Trade Journal workspace: the hypothetical trade log with outcomes, MFE/MAE, books A/B/C and the end-of-day sync that resolves open trades against Upstox candles. Data lived in `state/trade_journal.json`.

Screenshots: `inactive/docs/screenshots/journal.png`

## Endpoints it adds

- `GET  /api/journal`
- `POST /api/journal/sync`
- `GET  /api/journal/export.csv`
- `POST /api/journal/clear`

## Restore procedure

1. Restore the dependencies first: `inactive/_shared/RESTORE.md`.
2. Copy the feature files (and optionally the dependencies) back into the repo:

   ```powershell
   python inactive/restore.py --feature journal --with-deps --apply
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
| `inactive/journal/services/journal_service.py` | `services/journal_service.py` | Journal context, sync job, CSV export. |
| `inactive/journal/journal.py` | `journal.py` | Journal model, outcome resolution, sync engine. |
| `inactive/journal/journal_sync.py` | `journal_sync.py` | CLI rebuild of the journal. |
| `inactive/journal/templates/partials/journal.html` | `templates/partials/journal.html` | Page markup. |
| `inactive/journal/tests/test_journal.py` | `tests/test_journal.py` | Journal engine tests. |

## Code fragments (paste at the anchor)

| Fragment | Target | Anchor | Notes |
|---|---|---|---|
| `inactive/journal/fragments/dashboard.js` | `static/dashboard.js` | `[inactive:journal]` | The Journal page module. |
| `inactive/journal/fragments/style.css` | `static/style.css` | `[inactive:journal]` | Custom date-range rules. |
| `inactive/journal/fragments/app_routes.py` | `app.py` | `[inactive:journal]` | Journal routes. |
| `inactive/_shared/fragments/app_imports.py` | `app.py` | `[inactive:imports]` | `journal_service` import. |
| `inactive/_shared/fragments/app_render_index_original.py` | `app.py` | `[inactive:index-context]` | Add the `"journal": journal_service.page_context(args)` context key. |
| `inactive/_shared/fragments/index_includes.html` | `templates/index.html` | `[inactive:pages]` | journal.html include. |
| `inactive/_shared/fragments/app_nav_entries.py` | `app.py` | `[inactive:nav]` | Trade Journal NAV entry. |
| `inactive/_shared/fragments/store_settings_keys.py` | `services/store.py` | DEFAULT_SETTINGS / load_settings() | journal_preset / notional keys. |
| `inactive/_shared/fragments/conftest_fixtures.py` | `tests/conftest.py` | `[inactive:fixtures]` | synthetic_journal / weekday_range fixtures (shared with the P&L tests). |
| `inactive/_shared/fragments/style_responsive.css` | `static/style.css` | Responsive block | Book-grid media rules. |

## State files (copy back to `state/`)

- `inactive/journal/state/trade_journal.json` → `state/trade_journal.json` — The trade journal data (778 KB, preserved).

## Verification

- `python -m pytest tests/test_journal.py -q`
- `open /?page=journal and run the end-of-day sync`

## Notes / gotchas

- journal.py imports strategies and scanner.get_strategy_trade_levels; journal_service imports selection, labels and services/jobs (active).
- Restore the `journal_preset`/`notional` settings keys or the page falls back to defaults.

## Back to the master guide

`inactive/RESTORE.md` — scope, anchor table, dependency graph and troubleshooting.
