# Restore — Command Center

**Status:** inactive since 2026-12-03
**Page id:** `command-center`  ·  **Partial:** `templates/partials/command_center.html`
**Manifest:** `inactive/manifest.json` → `features.command-center`

## What this feature does

The landing dashboard. It combined a market pulse strip, watchlist tiles with sparklines, a mini candle chart, journal analytics (equity curve, win rate, books A/B/C), the most recent scan setups and the alert-history feed. It was the default page before the split.

Screenshots: `inactive/docs/screenshots/command-center.png`, `inactive/docs/screenshots/command-center-daylight.png`, `inactive/docs/screenshots/command-center-mobile.png`

## Endpoints it adds

- `GET / — rendered from the `command` template context (no dedicated JSON API)`

## Restore procedure

1. Restore the dependencies first: `inactive/_shared/RESTORE.md`.
2. Copy the feature files (and optionally the dependencies) back into the repo:

   ```powershell
   python inactive/restore.py --feature command-center --with-deps --apply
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
| `inactive/command-center/services/dashboard_service.py` | `services/dashboard_service.py` | Builds the Command Center context: market pulse, watchlist tiles, journal analytics, recent setups. |
| `inactive/command-center/templates/partials/command_center.html` | `templates/partials/command_center.html` | Page markup (10 partials used to be rendered by index.html). |

## Code fragments (paste at the anchor)

| Fragment | Target | Anchor | Notes |
|---|---|---|---|
| `inactive/command-center/fragments/dashboard.js` | `static/dashboard.js` | `[inactive:command-center]` | initCommandCenter() and pageInit['command-center']. |
| `inactive/command-center/fragments/style.css` | `static/style.css` | `[inactive:command-center]` | Watchlist grid, signal feed and bar-list rules. The mini-chart rules are the separate [inactive:mini-charts] shared fragment. |
| `inactive/_shared/fragments/app_nav_entries.py` | `app.py` | `[inactive:nav]` | Add the command-center NAV entry. Put it first only if it should be the landing page again (nifty must otherwise stay first). |
| `inactive/_shared/fragments/index_includes.html` | `templates/index.html` | `[inactive:pages]` | Add the command_center.html include. |
| `inactive/_shared/fragments/app_render_index_original.py` | `app.py` | `[inactive:index-context]` | Add the `"command": dashboard_service.context()` context key. |

## Verification

- `python -m pytest tests/test_app.py -q`
- `open /?page=command-center and check the market pulse, watchlist tiles and feed`

## Notes / gotchas

- The page degrades gracefully when only `_shared` is restored, but it needs the journal, alerts and strategies features for a complete context.
- dashboard_service.py imports journal, strategies and the watchlist/alert-history store helpers.

## Back to the master guide

`inactive/RESTORE.md` — scope, anchor table, dependency graph and troubleshooting.
