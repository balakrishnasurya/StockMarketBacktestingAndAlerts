# Restore — Theme Studio

**Status:** inactive since 2026-12-03
**Page id:** `theme`  ·  **Partial:** `templates/partials/theme_studio.html`
**Manifest:** `inactive/manifest.json` → `features.theme-studio`

## What this feature does

Appearance editor: preset gallery, live custom-palette editor with contrast warnings, saved themes, ambient/compact/hover-sidebar toggles and palette export. The theme *engine* stayed active because the shell and the Nifty atmosphere buttons need it.

Screenshots: `inactive/docs/screenshots/theme-studio.png`

## Endpoints it adds

- `POST /api/theme (custom palette + appearance toggles)`
- `POST /api/theme/save`
- `POST /api/theme/delete`
- `POST /api/theme/reset`
- `GET  /api/theme/export`

## Restore procedure

1. No shared dependency is required for this feature.
2. Copy the feature files (and optionally the dependencies) back into the repo:

   ```powershell
   python inactive/restore.py --feature theme-studio --with-deps --apply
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
| `inactive/theme-studio/templates/partials/theme_studio.html` | `templates/partials/theme_studio.html` | Page markup. |
| `inactive/theme-studio/tests/test_theme_studio.py` | `tests/test_theme_studio.py` | Studio API + preview tests. |

## Code fragments (paste at the anchor)

| Fragment | Target | Anchor | Notes |
|---|---|---|---|
| `inactive/theme-studio/fragments/dashboard.js` | `static/dashboard.js` | `[inactive:theme-studio]` | The Theme Studio UI module (the appearance engine above the anchor stayed active). |
| `inactive/theme-studio/fragments/style.css` | `static/style.css` | `[inactive:theme-studio]` | Preset gallery, swatch and preview rules. |
| `inactive/theme-studio/fragments/app_theme_set.py` | `app.py` | `[inactive:theme-studio]` | POST /api/theme. |
| `inactive/theme-studio/fragments/app_theme_admin.py` | `app.py` | `[inactive:theme-studio-admin]` | Save / delete / reset / export routes. |
| `inactive/theme-studio/fragments/theme_mutations.py` | `services/theme.py` | `[inactive:studio-mutations]` | set_palette / save_current_theme / delete_saved_theme / reset_theme / export_palette. |
| `inactive/theme-studio/fragments/sidebar_theme_link.html` | `templates/partials/_sidebar.html` | `[inactive:theme-mini]` | Sidebar appearance link. |
| `inactive/_shared/fragments/app_render_index_original.py` | `app.py` | `[inactive:index-context]` | Add the `"theme_ctx"` context key. |
| `inactive/_shared/fragments/index_includes.html` | `templates/index.html` | `[inactive:pages]` | theme_studio.html include. |
| `inactive/_shared/fragments/app_nav_entries.py` | `app.py` | `[inactive:nav]` | Theme Studio NAV entry. |
| `inactive/_shared/fragments/style_responsive.css` | `static/style.css` | Responsive block | theme-hero / preview-metrics media rules. |

## Verification

- `python -m pytest tests/test_theme_studio.py tests/test_theme.py -q`
- `open /?page=theme and apply a preset + save a custom palette`

## Notes / gotchas

- GET /api/theme and POST /api/theme/apply stayed active — do not duplicate them.
- The dashboard.js fragment starts *after* `window.DeskTheme`; the appearance engine (hexToRgb … applyThemeDom, DeskTheme) is still in static/dashboard.js.

## Back to the master guide

`inactive/RESTORE.md` — scope, anchor table, dependency graph and troubleshooting.
