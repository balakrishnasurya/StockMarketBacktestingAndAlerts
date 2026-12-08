"""Rebuild README.md for the focused NIFTY + Telegram scope.

The original README (974 lines) described all ten workspaces. It is archived
verbatim at ``inactive/docs/README-original.md``; this script assembles the new
README from the still-accurate NIFTY/Telegram/CLI sections plus fresh
active-scope sections.

Run from the repository root:

    python inactive/tools/split_readme.py
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
ARCHIVE = ROOT / "inactive" / "docs" / "README-original.md"

# 1-based inclusive ranges of the original README that stay accurate.
KEPT_RANGES = {
    "quick_start": (20, 70),
    "terminal_design": (172, 189),
    "nifty_desk": (285, 431),
    "telegram": (432, 500),
    "chart_controls": (573, 594),
    "nifty_3phase": (641, 683),
    "upstox_chunks": (776, 789),
    "configuration": (809, 861),
    "safety": (952, 965),
    "license": (972, 974),
}

INTRO = """# NSE Strategy Desk — Flask Edition

A read-only **NIFTY 50 Live Desk** with **Telegram alerts**, built on Upstox Analytics v3 candles
and option-chain data. This is the focused edition of the project: only the NIFTY desk and the
Telegram Alerts page are active. The equity scanner, backtest, trade journal, P&L, API monitor,
strategy manager and Theme Studio were deactivated and moved to `inactive/` with a complete
restore procedure — see [`inactive/RESTORE.md`](inactive/RESTORE.md).

> [!CAUTION]
> **Alert only.** This tool never places, modifies or cancels an order. Every signal must be reviewed
> manually. Trade at your own risk.

The app is a small **Flask backend** with a **server-rendered single page**
(`templates/index.html`), **vanilla JavaScript** (`static/dashboard.js`, `static/telegram.js`) and
**hand-written CSS**. There is no frontend build step and no SPA framework.

![NIFTY Live Desk](docs/screenshots/nifty-desk.png)

**Active pages:** `#/nifty` (NIFTY Live Desk) · `#/telegram` (Telegram Alerts)
"""

ARCHITECTURE = """## Architecture

```
Browser
  │  server-rendered HTML (templates/index.html: NIFTY desk + Telegram page)
  │  vanilla JS fetch() calls → JSON API
  ▼
Flask (app.py)  ── routes + template filters
  │
  ├── services/            pure-ish orchestration, JSON-safe results
  │     common.py          time, formatting, json_safe, atomic JSON I/O
  │     store.py           notification settings + Phase-1 tracks (state/settings.json)
  │     theme.py           palette engine (appearance; the studio UI is inactive)
  │     jobs.py            threaded job registry (kept for restored features)
  │     nifty_desk.py      NIFTY 3-phase live desk + replay payloads
  │     nifty_levels.py    curated Phase-1 level store
  │     nifty_trace.py     correlated Phase-1/2/3 setup traces + day store
  │     nifty_notifier.py  trigger filtering, de-dupe, ticket formatting, dry run
  │     telegram.py        Telegram transport, retries, capped send log
  │     telegram_service.py notification page model + validation
  │     telegram_preview.py sample tickets for the preview gallery
  │     scheduler.py       in-process notification scheduler (window/pause/tracks)
  │
  ├── templates/index.html + partials/  (Jinja, server-rendered)
  └── static/
        dashboard.js       navigation, Lightweight Charts, drawing tools, NIFTY desk
        telegram.js        Telegram settings page (preview + rules)
        style.css          shared design system
        terminal-theme.css app-wide terminal skin / atmosphere layer
        nifty.css          NIFTY terminal layout
        telegram.css       Telegram page layout + chat bubble
        vendor/            TradingView Lightweight Charts 4.1.3 (vendored)
```

The NIFTY computation itself — `nifty_three_phase.py`, `nifty_oi.py`, `nifty_scenarios.py`,
`nifty_research.py`, the desk services and the research CLIs — remains importable without Flask or a
browser.
"""

PROJECT_LAYOUT = """### Project layout

```
├── app.py                     Flask app: shell + NIFTY/Telegram JSON routes
├── services/                  NIFTY desk, notifier, Telegram, scheduler, state
├── templates/
│   ├── index.html             the single page shell
│   └── partials/              nifty.html, telegram.html, sidebar, macros
├── static/                    dashboard.js, telegram.js, CSS, vendored charts
├── config.py                  central configuration (paths, Upstox, Telegram, IST)
├── api_tracker.py             in-memory API call telemetry
├── data_loader.py             Upstox candles: chunking, caching, retries
├── nifty_three_phase.py       NIFTY 3-phase Pine port (Patterns/OI gate/exits)
├── nifty_oi.py                Upstox option chain → OI ladder / max pain
├── nifty_scenarios.py         regime / synthetic / OI / option simulations
├── nifty_research.py          IS/OOS, bootstrap, walk-forward, costs
├── run_nifty_backtest.py      CLI NIFTY replay
├── run_nifty_research.py      CLI robustness research
├── run_nifty_scenarios.py     CLI scenario simulations
├── tests/                     pytest: NIFTY engines/services/routes/UI + shell
├── docs/                      NIFTY + Telegram design/audit docs, screenshots
├── inactive/                  deactivated features + RESTORE.md (see below)
├── data/                      cached candles (git-ignored)
├── results/                   backtest CSVs (git-ignored)
├── state/                     levels, traces, settings, Telegram state (git-ignored)
├── .env.example
├── requirements.txt
└── README.md
```

**Deactivated code** lives in `inactive/` (`_shared/`, one folder per feature, `manifest.json`,
`restore.py`). The split is documented in [`inactive/RESTORE.md`](inactive/RESTORE.md) — nothing was
deleted, so any feature can be brought back.
"""

WORKSPACES = """## Workspaces

Navigation is client-side (`#/nifty`, `#/telegram`) over one server-rendered document; charts and
tables are hydrated from the JSON API without leaving the page.

The sidebar collapses into an icon-only rail via the **‹ / › tab on its edge**, the button at its
bottom, or **Ctrl+B**. The choice is remembered in `localStorage`; hovering the collapsed rail peeks
the full menu open. On narrow screens it becomes a slide-in drawer opened with the ☰ button (the
NIFTY header has its own ☰ button).

| Page | What it is |
|---|---|
| 📈 **NIFTY Live Desk** (`#/nifty`) | Live/replay NIFTY 50 terminal: Phase-1 levels, Phase-2 CE/PE state machine, Phase-3 OI gate, paper trades, option chain, setup traces and Telegram controls. |
| ✈️ **Telegram Alerts** (`#/telegram`) | Notification settings, filters, ticket style gallery, previews, dry-run rule testing and today's send activity. |

### Deactivated workspaces

These were removed from the active app (front end + back end + tests + state) and parked in
`inactive/`: Command Center, Alerts (equity scanner + Chartink watchlist), Today's P&L, Backtest,
Trade Journal, API Calls & Data monitor, Strategies manager and Theme Studio. Each has its own
`inactive/<feature>/RESTORE.md` with the exact files, anchors and verification steps.
"""

JSON_API = """## JSON API

The page is server-rendered, but every interactive action uses a small JSON API. Jobs return an id;
poll `/api/jobs/<id>` for `progress`, `message`, `logs`, `result` and `error`.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/health` | market/token status |
| GET/POST | `/api/settings` | NIFTY notification interval/basis, master switch and Phase-1 tracks |
| GET | `/api/jobs/<id>` | background-job progress (kept for restored features) |
| GET | `/api/theme` | active theme (preset, atmosphere, tokens, CSS variables) |
| POST | `/api/theme/apply` | apply a named theme/atmosphere |
| GET | `/api/nifty/live`, `/replay/options`, `/replay` | NIFTY desk payloads (`live?tracks=auto,curated` previews tracks; `replay?session=…&trigger=intrabar&oi_threshold=15&tracks=auto,curated` mirrors the live knobs) |
| GET | `/api/nifty/levels` | Phase-1 Auto/Curated ladders for the level editor (`?session=…&source=replay` for the Replay Studio) |
| POST | `/api/nifty/levels/seed`, `/lock`, `/update`, `/add`, `/remove`, `/restore`, `/sync`, `/reset` | curated level editing |
| POST | `/api/nifty/reload` | refresh caches and live snapshot |
| GET | `/api/telegram/status` | Telegram config, scheduler state, notifier state, recent sends |
| POST | `/api/telegram/test` | send one test message (ignores the on/off switch) |
| POST | `/api/telegram/check` | run one notifier check now; pass `{"dry_run": true}` to evaluate rules without sending |
| GET | `/api/telegram/config` | Telegram settings page model: settings, options, status, activity, previews |
| POST | `/api/telegram/config` | validate + save notification rules/tracks |
| GET | `/api/telegram/preview?style=c1` | preview gallery messages for a style (`c1`/`c2`/`c3`); add `kind=early` for armed previews |
| POST | `/api/telegram/sample` | send one `{kind, style, scenario}` sample ticket (not a trigger) |
| POST | `/api/telegram/pause` | pause/resume: `{minutes}`, `{until_day}`, or `{resume}` |

All responses are JSON-safe (`NaN`/`Infinity` become `null`); errors use `{"ok": false, "error": "..."}`.
Unhandled errors log the traceback server-side and return a fixed message (internal exception text is
never echoed); request bodies larger than 64 KB get a JSON `413`. Routes of the deactivated features
answer the same JSON 404 as an unknown endpoint.
"""

RUNNING_TESTS = """## Running tests

```bash
python -m pytest tests -q
```

The suite is offline (no Upstox token needed). It covers the NIFTY 3-phase engine, OI parsing,
scenarios/research, the desk services, the notifier/Telegram pipeline, the scheduler, the Flask
shell and every active JSON API, state persistence and the active-scope guard
(`tests/test_active_scope.py`).

Opt-in read-only live OI smoke test (PowerShell):

```powershell
$env:NIFTY_OI_LIVE="1"; python -m pytest tests/test_nifty_oi.py -q
```

`pytest.ini` keeps `inactive/` out of collection.
"""

KNOWN_LIMITATIONS = """## Known limitations (active scope)

- **One app instance only**: the scheduler is an in-process thread. Two `python app.py` processes
  could each poll the desk (state de-dupe reduces, but does not eliminate, duplicate sends). Use an
  external scheduler with `NIFTY_SCHEDULER=off` if needed.
- **The server must stay running** for notifications; a sleeping machine stops the scheduler.
- **NIFTY alerts have two confirmation levels**: the desk's charts/replay/paper keep using
  **closed** 5-minute bars, and the closed-bar alert is the confirmation path. With live alerts on
  (Intrabar basis) a forming-bar reclaim/ARMED/TRIGGER message can arrive about a minute after the
  price event, but the forming bar can still close differently — those messages are labelled
  `live … bar` and are watch/early warnings, not confirmed signals.
- **NIFTY replay has no historical OI**: Upstox option-chain endpoints are snapshots. Replay OI is a
  deterministic synthetic baseline (fixed 50 L / 15 % IV); Phase 3 can only be previewed live.
- **Intrabar fills are close-confirmed** and optimistic: the trigger requires a confirming candle
  close but the paper entry is booked at the intrabar trigger price — treat paper R as an upper bound.
- **Desk payload cost**: the chart carries ~8 sessions (640 five-minute bars, ~130 KB) and the live
  pattern is rebuilt over the full history (~3.7–5.7 s per track) on each new bar / curated edit, so
  the first poll after a restart or a level edit is noticeably slower than a steady-state poll.
- **Telegram staleness window**: an alert is sent while the trigger bar is at most 15 minutes old
  (10 on the first run); a trigger older than the window after an outage is dropped, not re-sent.
- **Telegram filters suppress for the session**: a trigger rejected by a track/side/gate filter,
  duplicate policy, daily cap or cooldown will not be re-sent if the rule is relaxed later that
  session. Use “Test rules on latest snapshot” before changing filters mid-session.
- **Early-alert OI is first-observed**: if the app was not running at the breakout, an exact
  breakout-time OI cannot be reconstructed; the closed-bar early alert is skipped unless both
  numeric readings exist.
- **Curated levels are per session** and locked levels do not carry to the next day; curated edits
  re-simulate Phase-2/3 history from the session open with the current ladder.
- **`GET /api/nifty/live` can write**: it may fetch candles (writing
  `data/NIFTY50_minutes5.csv`), persist setup traces and seed the curated level store.
- **Index OI units**: Upstox OI is divided by 100,000 to get lakh contracts; keep the same unit when
  pasting an NSE ladder. The NIFTY 50 index has no traded volume.
- **Holidays are not modelled**; on non-trading days you may see stale data or no candles.
- **Alert-only by design.** No order, portfolio or funds endpoint is called.
"""

FUTURE = """## Future additions

- Discord notifications behind the same trigger-dedupe contract
- More NIFTY strategy variants behind the same desk/notifier contract
- Restore the equity tooling from `inactive/` when it is needed again
"""

DEACTIVATED = """## Deactivated features

Everything that is not the NIFTY desk or the Telegram page was moved to `inactive/` on
2026-12-03: Command Center, Alerts/Chartink, P&L, Backtest, Trade Journal, API monitor, Strategies
and Theme Studio — plus the shared equity strategy stack.

- Start here: [`inactive/RESTORE.md`](inactive/RESTORE.md) (scope, anchors, dependency graph,
  troubleshooting).
- Machine-readable index: `inactive/manifest.json`; helper: `python inactive/restore.py --list`.
- The pre-split README is archived at `inactive/docs/README-original.md`.
"""

PATCHES = [
    (
        "The first request loads the Upstox NSE instrument master (cached for a day in\n"
        "`data/nse_instruments.json`); subsequent pages are fast.",
        "The NIFTY desk reads the Upstox candle cache in `data/` and the option-chain API. The equity\n"
        "instrument master (`data/nse_instruments.json`) is only needed by the deactivated equity\n"
        "features.",
    ),
    (
        "Three **atmosphere** palettes are available from the NIFTY header, Theme Studio or the JSON API:",
        "Three **atmosphere** palettes are available from the NIFTY header or the JSON API:",
    ),
    (
        "Switching atmosphere is **application-wide** and persisted in `state/ui_prefs.json`. Prefer one of\n"
        "the original six palettes? Theme Studio still lists them, and any custom palette still works.",
        "Switching atmosphere is **application-wide** and persisted in `state/ui_prefs.json`. The full\n"
        "Theme Studio (custom palettes, saved themes) is deactivated — restore it from\n"
        "`inactive/theme-studio/RESTORE.md` if you want it back.",
    ),
    (
        "Scanner/backtest engine and timeframe, notional and scan settings persist in\n"
        "`state/settings.json`; the watchlist, alerts and journal are separate files in the same folder.",
        "NIFTY notification behaviour and the Phase-1 track selection persist in `state/settings.json`;\n"
        "the level store, setup traces, Telegram de-dupe state and send log are separate files in the\n"
        "same folder.",
    ),
]


def block(text: str) -> str:
    lines = text.strip("\n").rstrip().splitlines()
    while lines and lines[-1].strip() == "---":
        lines.pop()
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines) + "\n"


def main() -> None:
    # The archive holds the pristine pre-split README; re-running this script
    # must not consume its own output.
    source = ARCHIVE if ARCHIVE.is_file() else README
    lines = source.read_text(encoding="utf-8").splitlines(keepends=True)
    ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    if not ARCHIVE.is_file():
        ARCHIVE.write_text("".join(lines), encoding="utf-8")

    def take(name: str) -> str:
        start, end = KEPT_RANGES[name]
        text = "".join(lines[start - 1 : end])
        for old, new in PATCHES:
            text = text.replace(old, new)
        return block(text)

    parts = [
        block(INTRO),
        block(take("quick_start")),
        block(ARCHITECTURE),
        block(PROJECT_LAYOUT),
        block(take("terminal_design")),
        block(WORKSPACES),
        block(take("nifty_desk")),
        block(take("telegram")),
        block(JSON_API),
        block(take("chart_controls")),
        block(take("nifty_3phase")),
        block(take("upstox_chunks")),
        block(RUNNING_TESTS),
        block(take("configuration")),
        block(KNOWN_LIMITATIONS),
        block(take("safety")),
        block(FUTURE),
        block(DEACTIVATED),
        block(take("license")),
    ]
    README.write_text("\n---\n\n".join(parts), encoding="utf-8")
    print("README rebuilt")


if __name__ == "__main__":
    main()
