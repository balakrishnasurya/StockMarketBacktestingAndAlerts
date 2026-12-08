# Restore — Strategies manager

**Status:** inactive since 2026-12-03
**Page id:** `strategies`  ·  **Partial:** `templates/partials/strategies.html`
**Manifest:** `inactive/manifest.json` → `features.strategies`

## What this feature does

Strategy-manager workspace: browse the equity strategy engines, their parameters and source, inspect the tracked strategy state and preview signal behaviour.

Screenshots: `inactive/docs/screenshots/strategies.png`

## Endpoints it adds

- `GET  /api/strategies`
- `POST /api/strategies`
- `POST /api/strategies/inspect`

## Restore procedure

1. Restore the dependencies first: `inactive/_shared/RESTORE.md`.
2. Copy the feature files (and optionally the dependencies) back into the repo:

   ```powershell
   python inactive/restore.py --feature strategies --with-deps --apply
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
| `inactive/strategies/services/strategies_service.py` | `services/strategies_service.py` | Strategy study context, create/inspect. |
| `inactive/strategies/templates/partials/strategies.html` | `templates/partials/strategies.html` | Page markup. |
| `inactive/strategies/tests/test_strategies.py` | `tests/test_strategies.py` | Strategy engines + CLI. |
| `inactive/strategies/tests/test_strategies_api.py` | `tests/test_strategies_api.py` | Strategies routes. |

## Code fragments (paste at the anchor)

| Fragment | Target | Anchor | Notes |
|---|---|---|---|
| `inactive/strategies/fragments/dashboard.js` | `static/dashboard.js` | `[inactive:strategies]` | The Strategies page module. |
| `inactive/strategies/fragments/style.css` | `static/style.css` | `[inactive:strategies]` | Param tile, doc block and flow rules. |
| `inactive/strategies/fragments/app_routes.py` | `app.py` | `[inactive:strategies]` | Strategies routes. |
| `inactive/_shared/fragments/app_imports.py` | `app.py` | `[inactive:imports]` | `strategies_service` import. |
| `inactive/_shared/fragments/app_render_index_original.py` | `app.py` | `[inactive:index-context]` | Add the `"strategies_ctx": strategies_service.study_context(args)` context key (also needed by the sidebar engine card). |
| `inactive/_shared/fragments/index_includes.html` | `templates/index.html` | `[inactive:pages]` | strategies.html include. |
| `inactive/_shared/fragments/app_nav_entries.py` | `app.py` | `[inactive:nav]` | Strategies NAV entry. |
| `inactive/_shared/fragments/style_responsive.css` | `static/style.css` | Responsive block | flow-grid media rules. |

## Verification

- `python -m pytest tests/test_strategies.py tests/test_strategies_api.py -q`
- `open /?page=strategies and inspect an engine`

## Notes / gotchas

- Requires inactive/_shared/equity (the `strategies/` plugin package and the strategy modules) and journal.

## Back to the master guide

`inactive/RESTORE.md` — scope, anchor table, dependency graph and troubleshooting.
