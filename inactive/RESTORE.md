# Restore guide — deactivated features

**Date of the split:** 2026-12-03
**Active scope:** Nifty Live Desk (`#/nifty`) + Telegram Alerts (`#/telegram`) and the
shared shell/theme/scheduler infrastructure they need.
**Everything else lives in this folder** with a per-feature `RESTORE.md`.

> Quick start: `python inactive/restore.py --list`, then read
> `inactive/<feature>/RESTORE.md`. This file explains the mechanics and the
> order in which features must be restored.

---

## 1. What was deactivated

| Folder | Page id | Feature | Restore doc | Dependencies |
|---|---|---|---|---|
| `command-center/` | `command-center` | Landing dashboard (market pulse, watchlist tiles, journal analytics, recent setups) | [RESTORE.md](command-center/RESTORE.md) | `_shared` |
| `alerts/` | `alerts` | Equity scanner + Chartink watchlist + alert history + alert chart | [RESTORE.md](alerts/RESTORE.md) | `_shared`, `journal` |
| `pnl/` | `pnl` | Today's P&L books + trade dossier | [RESTORE.md](pnl/RESTORE.md) | `_shared`, `journal` |
| `backtest/` | `backtest` | Backtest workspace + `run_backtest.py` / `run_all.py` CLIs | [RESTORE.md](backtest/RESTORE.md) | `_shared` |
| `journal/` | `journal` | Trade journal + end-of-day sync + `journal_sync.py` | [RESTORE.md](journal/RESTORE.md) | `_shared` |
| `api-monitor/` | `api-monitor` | Upstox API call log + dataset inspector | [RESTORE.md](api-monitor/RESTORE.md) | — |
| `strategies/` | `strategies` | Strategy manager (engines, params, source, inspect) | [RESTORE.md](strategies/RESTORE.md) | `_shared` |
| `theme-studio/` | `theme` | Theme Studio (presets, palette editor, saved themes, export) | [RESTORE.md](theme-studio/RESTORE.md) | — |
| `_shared/` | — | Equity strategy stack, charts, labels, instruments + fragments cut from active files | [RESTORE.md](_shared/RESTORE.md) | — |

The NIFTY research CLIs (`run_nifty_backtest.py`, `run_nifty_scenarios.py`,
`run_nifty_research.py`, `nifty_research.py`) **stayed active** by request.

---

## 2. How the split works

There are three kinds of inactive content:

1. **Moved files** — whole modules/templates/tests/state files, kept at their
   original relative path inside the feature folder, e.g.
   `alerts/services/scan.py` → `services/scan.py`.
   `inactive/restore.py` copies these back.

2. **Fragments** — code that was cut out of a file that is **still active**
   (`app.py`, `static/dashboard.js`, `static/style.css`,
   `templates/index.html`, `templates/partials/_sidebar.html`,
   `services/store.py`, `services/common.py`, `services/theme.py`,
   `tests/conftest.py`). The active file keeps a short anchor comment at the
   exact cut point:

   ```python
   # [inactive:alerts] Watchlist, Chartink sync, scan and alert-history routes.
   ```

   The removed code sits verbatim in `inactive/<feature>/fragments/…`.
   Restoring = **paste the fragment at the anchor**. `restore.py` never edits
   these files; it prints the anchor checklist instead.

3. **`inactive/originals/`** — pristine pre-split copies of every file that was
   edited (used by `inactive/tools/verify_split.py` to prove the fragments are
   authentic). Do not edit these.

`inactive/manifest.json` is the machine-readable index: for every feature it
lists `files`, `fragments` (with `target` + `anchor`), `tests`, `state`,
`dependencies` and `verify` commands. `tests/test_active_scope.py` fails if the
manifest, the anchors or this folder drift apart.

---

## 3. Anchor reference

| Active file | Anchor | Feature that owns it |
|---|---|---|
| `app.py` | `# [inactive:imports]` | any (reference block in `_shared/fragments/app_imports.py`) |
| `app.py` | `# [inactive:nav]` | any (`_shared/fragments/app_nav_entries.py`) |
| `app.py` | `# [inactive:index-context]` | command-center / alerts / pnl / backtest / journal / api-monitor / strategies / theme-studio |
| `app.py` | `# [inactive:alerts]` | alerts |
| `app.py` | `# [inactive:chart]` | alerts / pnl / journal / backtest (`_shared/fragments/app_chart_route.py`) |
| `app.py` | `# [inactive:backtest]` | backtest |
| `app.py` | `# [inactive:journal]` | journal |
| `app.py` | `# [inactive:pnl]` | pnl |
| `app.py` | `# [inactive:api-monitor]` | api-monitor |
| `app.py` | `# [inactive:strategies]` | strategies |
| `app.py` | `# [inactive:theme-studio]` | theme-studio (`POST /api/theme`) |
| `app.py` | `# [inactive:theme-studio-admin]` | theme-studio (`save|delete|reset|export`) |
| `templates/index.html` | `{# [inactive:pages] #}` | any page include |
| `templates/index.html` | `{# [inactive:topbar] #}` | alerts (timeframe/engines/scan pills) |
| `templates/index.html` | `// [inactive:boot]` | backtest (`BOOT.backtest`) |
| `templates/partials/_sidebar.html` | `{# [inactive:engine-card] #}` | alerts |
| `templates/partials/_sidebar.html` | `{# [inactive:nav-badge] #}` | alerts |
| `templates/partials/_sidebar.html` | `{# [inactive:theme-mini] #}` | theme-studio |
| `static/dashboard.js` | `// [inactive:engine-controls]` + `// [inactive:engine-controls-call]` | alerts |
| `static/dashboard.js` | `// [inactive:command-center]` | command-center |
| `static/dashboard.js` | `// [inactive:alerts]` | alerts |
| `static/dashboard.js` | `// [inactive:pnl]` | pnl |
| `static/dashboard.js` | `// [inactive:journal]` | journal |
| `static/dashboard.js` | `// [inactive:backtest]` | backtest |
| `static/dashboard.js` | `// [inactive:api-monitor]` | api-monitor |
| `static/dashboard.js` | `// [inactive:strategies]` | strategies |
| `static/dashboard.js` | `// [inactive:theme-studio]` | theme-studio |
| `static/style.css` | `/* [inactive:filter-pills] */` | alerts / pnl / journal / strategies |
| `static/style.css` | `/* [inactive:command-center] */` | command-center |
| `static/style.css` | `/* [inactive:mini-charts] */` | command-center / journal / backtest |
| `static/style.css` | `/* [inactive:alerts] */` | alerts |
| `static/style.css` | `/* [inactive:pnl] */` + `/* [inactive:pnl-dossier] */` | pnl |
| `static/style.css` | `/* [inactive:journal] */` | journal |
| `static/style.css` | `/* [inactive:backtest] */` | backtest |
| `static/style.css` | `/* [inactive:api-monitor] */` | api-monitor |
| `static/style.css` | `/* [inactive:strategies] */` | strategies |
| `static/style.css` | `/* [inactive:theme-studio] */` | theme-studio |
| `static/style.css` | `/* [inactive:details-misc] */` | shared |
| `services/store.py` | `# [inactive:store-feature-state]` | alerts / pnl / journal / command-center |
| `services/store.py` | `# [inactive:store-strategy-helpers]` | alerts / backtest / strategies |
| `services/common.py` | `# [inactive:equity-helpers]` | alerts / backtest / journal / strategies |
| `services/theme.py` | `# [inactive:studio-mutations]` | theme-studio |
| `tests/conftest.py` | `# [inactive:fixtures]` | pnl / journal |

The `Responsive` block at the bottom of `static/style.css` has no anchor; the
page-specific media rules are grouped in
`_shared/fragments/style_responsive.css` — paste the ones a restored feature
needs back into the matching media query.

---

## 4. Dependency graph and restore order

```
_shared/  (equity strategy stack + shared fragments)
   ├── journal/     (journal.py, journal_service.py, journal_sync.py)
   │     ├── alerts/   (scan.py records journal alerts)
   │     ├── pnl/      (P&L reads the journal)
   │     └── command-center/ (journal analytics)
   ├── backtest/    (strategy engine + jobs)
   ├── strategies/  (strategy manager + plugin package)
   └── alerts/      (scanner + Chartink + watchlist + /api/chart)
theme-studio/  (independent — only needs the theme.py mutation fragment)
api-monitor/   (independent — api_tracker.py stayed active)
```

Restore in this order: **`_shared` → journal → (alerts | pnl | backtest |
strategies | command-center) → theme-studio / api-monitor** (the last two are
independent). `restore.py --with-deps` follows the manifest dependencies
automatically.

---

## 5. Restoring

### 5.1 One feature

```powershell
# 1. see what exists
python inactive/restore.py --list

# 2. dry run — prints every file copy, fragment anchor and verify command
python inactive/restore.py --feature alerts --with-deps

# 3. copy the files (fragments still have to be pasted by hand)
python inactive/restore.py --feature alerts --with-deps --apply

# 4. paste the fragments listed by the command, then:
python -m pytest tests/test_alerts_watchlist.py tests/test_chartink.py tests/test_scanner.py tests/test_multi_strategy.py -q
```

Follow `inactive/<feature>/RESTORE.md` step by step — it has the exact anchor
list and gotchas for that feature.

### 5.2 Everything

```powershell
python inactive/restore.py --all --apply
# paste every fragment from inactive/*/fragments/ at its anchor (see §3)
# copy the archived tests back: they are listed as files in each RESTORE.md
python -m pytest tests -q
```

Then delete or keep this folder; `pytest.ini` excludes it from collection
either way.

### 5.3 After restoring

- `state/settings.json` — the deactivated features' keys were dropped from
  `DEFAULT_SETTINGS`; paste `_shared/fragments/store_settings_keys.py` back into
  `services/store.py` (or accept the defaults).
- `state/` — the archived data files are in `inactive/<feature>/state/`; copy
  them back before starting the app (journal, alert history, watchlist, Chartink
  log). These files are **runtime data and stay git-ignored** (`.gitignore` has a
  `state/` rule that also matches `inactive/*/state/`), so they are preserved on
  this machine but are not part of a fresh clone — a restored feature simply
  starts with empty state there.
- `data/` and `results/` were **not** moved: cached candles and saved backtest
  outputs are still in place.

---

## 6. Verification

```powershell
# syntax / import health
python -m py_compile app.py
python -c "import app; print([item['id'] for item in app.NAV])"

# front end
node --check static/dashboard.js
node --check static/telegram.js

# full active suite (offline; no Upstox/Telegram calls)
python -m pytest tests -q

# split integrity (fragments authentic, anchors documented)
python inactive/tools/verify_split.py
```

The active app should still serve only `#/nifty` and `#/telegram`; any restored
page appears in the NAV once its `# [inactive:nav]` entry is pasted.

---

## 7. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `jinja2.exceptions.TemplateNotFound: partials/alerts.html` | The include was pasted but the partial was not copied back. Copy `inactive/<feature>/templates/partials/*.html`. |
| `jinja2.exceptions.UndefinedError: 'backtest' is undefined` | `templates/index.html` still dereferences `backtest.cached_symbols` but `_render_index()` has no `backtest` context. Restore the context key (`app_render_index_original.py`). |
| Page renders blank / falls back to Nifty | The NAV entry is missing from `app.py` (`# [inactive:nav]`), or `_active_page()` was not restored. |
| `ReferenceError: x is not defined` in the console | A JS fragment was pasted outside the `(() => { … })()` IIFE, or the `bindSettings()` call anchor was not re-enabled. |
| Restored route answers JSON 404 | The route fragment was not pasted at the matching `app.py` anchor. |
| `ModuleNotFoundError: No module named 'strategies'` (or `backtest`, `scanner`) | `_shared` was not restored first — copy `inactive/_shared/equity/*` back to the repo root. |
| `ModuleNotFoundError: No module named 'chartink'` | `inactive/alerts/chartink*.py` not copied back (they live at the repo root). |
| Telegram/Nifty page loses styling after a CSS restore | `.soft-pill` lives in `static/nifty.css`; keep nifty.css loaded and paste the page fragments into `style.css` only. |
| `pytest` starts collecting tests from `inactive/` | `pytest.ini` sets `testpaths = tests`; do not delete it. |
| `/api/theme/save` 404 after restoring the studio | Paste `theme-studio/fragments/app_theme_set.py` + `app_theme_admin.py` and restore the `theme.py` mutations. |
| `/api/jobs/<id>` 404 while a restored feature starts a job | `services/jobs.py` stayed active, but the feature's `start_job` call must be restored from its moved service. |

---

## 8. What was intentionally left active

These are shared runtime pieces, not features:

- **Theme appearance engine** — `services/theme.py` (`active_theme`,
  `theme_css_vars`, `apply_named_theme`), `GET /api/theme`,
  `POST /api/theme/apply`, `window.DeskTheme` and the `themeCss`/`applyThemeDom`
  block in `dashboard.js` (the Nifty desk atmosphere buttons use them).
- **Generic UI runtime** — toasts, modal, background-job helpers + the job dock,
  the mini-SVG chart renderer, the `DeskCharts` candle-chart engine, and
  `services/jobs.py` + `/api/jobs/<id>`.
- **Shared data plumbing** — `api_tracker.py` (all Upstox calls log through it),
  `config.py` (including the constants only inactive features read),
  `services/common.py` I/O helpers, `data/` and `results/` caches.
- **NIFTY research CLIs** — `run_nifty_*.py`, `nifty_research.py`.

If you also want these gone, say so and they can be split the same way.

---

## 9. Tooling in this folder

| Tool | Purpose |
|---|---|
| `restore.py` | list features / dry-run / copy files back / print fragment checklist |
| `manifest.json` | machine-readable index used by `restore.py` and `tests/test_active_scope.py` |
| `tools/smoke_active.py` | offline smoke test of the active app (shell, kept routes, removed-route 404s) |
| `tools/verify_split.py` | proves fragments are authentic and every anchor is documented |
| `tools/split_frontend.py` | reproduces the `dashboard.js` / `style.css` split from `originals/` |
| `tools/trim_app.py` | reproduces the `app.py` trim |
| `tools/trim_services.py` | reproduces the `store.py` / `common.py` / `theme.py` trims |
| `tools/extract_app_fragments.py` | reproduces the app/template/sidebar fragments |
| `tools/write_restore_docs.py` | regenerates `manifest.json` and every `RESTORE.md` from one source of truth |
| `tools/split_readme.py` | rebuilds `README.md` for the focused scope (original archived in `docs/`) |

The split is reproducible: run the tools in the order above and they rebuild the
active files and fragments from `originals/`. The pre-split state is also
recoverable from git (`git log --oneline` → the
`checkpoint before deactivating non-Nifty features` commit).
