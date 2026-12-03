# NSE Strategy Desk — Flask Edition

A read-only research terminal for **NSE equity strategies**: backtests, a live watchlist scanner,
a hypothetical trade journal, a broker-style daily P&L dashboard and a NIFTY 50 three-phase desk.
Market data comes from **Upstox Analytics v3**.

> [!CAUTION]
> **Alert only.** This tool never places, modifies or cancels an order. Every signal must be reviewed
> manually. Trade at your own risk.

The project was rewritten from a Streamlit monolith into a small **Flask backend** with a
**server-rendered single page** (`templates/index.html`), **vanilla JavaScript**
(`static/dashboard.js`) and **hand-written CSS** (`static/style.css`). There is no frontend build
step and no SPA framework.

![Command Center](docs/screenshots/command-center.png)

---

## Quick Start

### 1. Get an Upstox Analytics Token

1. Open <https://account.upstox.com/developer/apps>
2. Go to the **Analytics** tab → **Generate Token**
3. Copy the token — it is read-only, valid for about a year, and **cannot place orders**

### 2. Store the token

```bash
cp .env.example .env
# Windows PowerShell: Copy-Item .env.example .env
```

Edit `.env`:

```ini
UPSTOX_ACCESS_TOKEN=your_token_here
```

`.env` is git-ignored. The token is never displayed by the app or written to logs.

### 3. Install dependencies

```bash
python -m venv venv

# Windows
venv\Scripts\activate

# macOS / Linux
source venv/bin/activate

pip install -r requirements.txt
```

### 4. Run the app

```bash
python app.py
```

Open <http://127.0.0.1:5000>. A different port can be selected with the `PORT` environment
variable, e.g. `set PORT=5055` on Windows before `python app.py`.

The first request loads the Upstox NSE instrument master (cached for a day in
`data/nse_instruments.json`); subsequent pages are fast.

---

## Architecture

```
Browser
  │  server-rendered HTML (all sections in templates/index.html)
  │  vanilla JS fetch() calls → JSON API
  ▼
Flask (app.py)  ── routes + template filters
  │
  ├── services/            pure-ish orchestration, JSON-safe results
  │     common.py          time, formatting, resolver, cache readers, json_safe
  │     store.py           atomic state: watchlist, alerts, settings, prefs
  │     jobs.py            threaded job registry with progress (scan/sync/backtest)
  │     scan.py            multi-strategy watchlist scanning + alert history
  │     charts.py          OHLCV payloads, session VWAP, EMAs, levels, markers
  │     backtest_service.py
  │     journal_service.py Trade Journal aggregation + sync job
  │     pnl_service.py     Today's P&L, books A/B/C and trade dossier
  │     api_monitor_service.py
  │     strategies_service.py
  │     theme.py           palette engine + saved themes
  │     nifty_desk.py      NIFTY 3-phase live desk + replay payloads
  │     nifty_notifier.py  trigger filtering, de-dupe, ticket formatting, dry run
  │     telegram.py        Telegram transport, retries, capped send log
  │     telegram_service.py NIFTY notification page model + validation
  │     telegram_preview.py sample tickets for the preview gallery
  │     scheduler.py       in-process notification scheduler (window/pause/tracks)
  │
  ├── templates/index.html + partials/  (Jinja, server-rendered)
  └── static/
        dashboard.js       ~2,700 lines of vanilla JS
        telegram.js        Telegram settings page (preview + rules)
        style.css          hand-written CSS with theme variables
        telegram.css       Telegram page layout + chat bubble
        vendor/            TradingView Lightweight Charts 4.1.3 (vendored)
```

The trading logic itself — scanner, engines, journal settlement, NIFTY phases, option chain,
research tools and CLI scripts — is unchanged, and every module remains importable without
Flask or a browser.

### Project layout

```
├── app.py                     Flask app: page + JSON routes
├── services/                  Web/service layer (see above)
├── templates/
│   ├── index.html             the single page shell (all sections)
│   └── partials/              one partial per workspace + shared macros
├── static/
│   ├── dashboard.js           navigation, charts, drawing tools, all interactions
│   ├── style.css              base hand-written design system
│   ├── terminal-theme.css     terminal card/control/atmosphere layer (app-wide)
│   ├── nifty.css              NIFTY terminal-specific layout
│   ├── telegram.css           Telegram settings page + preview bubble
│   ├── telegram.js            Telegram settings page logic
│   └── vendor/                Lightweight Charts standalone bundle
├── config.py                  central configuration
├── scanner.py                 alert scan logic (no UI)
├── journal.py                 setup construction, settlement, persistence
├── selection.py               read-time setup books A/B/C
├── pnl_basis.py               gross/net P&L arithmetic
├── api_tracker.py             in-memory API call telemetry
├── data_loader.py             Upstox candles: chunking, caching, retries
├── instruments.py             NSE instrument master resolver
├── strategies/                7 registered 5-minute bullish engines + template
├── backtest/engine.py         long-only backtest engine
├── strategy_core.py           shared bullish 5-minute engine
├── nifty_three_phase.py       NIFTY 3-phase Pine port (Patterns/OI gate/exits)
├── nifty_oi.py                Upstox option chain → OI ladder / max pain
├── nifty_scenarios.py         regime / synthetic / OI / option simulations
├── nifty_research.py          IS/OOS, bootstrap, walk-forward, costs
├── services/nifty_desk.py     NIFTY live desk + replay payload builders
├── services/nifty_trace.py    correlated Phase-1/2/3 setup traces + day store
├── chartink.py                Chartink screener client
├── chartink_sync.py           replace the watchlist from Chartink
├── journal_sync.py            CLI: rebuild/settle the journal
├── run_backtest.py            CLI backtest
├── run_nifty_backtest.py      CLI NIFTY replay
├── run_nifty_research.py      CLI robustness research
├── run_nifty_scenarios.py     CLI scenario simulations
├── tests/                     pytest: engines, services, Flask routes, NIFTY desk
├── docs/
│   ├── NIFTY_3PHASE_TESTING_PLAN.md
│   ├── NIFTY_3PHASE_SCENARIO_SIM.md
│   ├── TELEGRAM_NOTIFICATIONS_PLAN.md
│   ├── TELEGRAM_MESSAGE_OPTIONS.md
│   ├── TELEGRAM_SETTINGS_PAGE_PLAN.md
│   ├── NIFTY_EARLY_ARMED_ALERT_PLAN.md
│   ├── NIFTY_LIVE_INTRABAR_ALERTS_PLAN.md
│   └── screenshots/           current UI screenshots
├── data/                      cached candles (git-ignored)
├── results/                   backtest CSVs (git-ignored)
├── state/                     watchlist, alerts, journal, settings, theme (git-ignored)
├── .env.example
├── requirements.txt
└── README.md
```

---

## Terminal design

The whole app now shares the design language of the reference **NIFTY 50 terminal**:
dark navy card tiers, a dotted grid and aurora background, compact Inter / JetBrains Mono
typography, segmented controls and gradient icon tiles. Font Awesome icons are loaded from a CDN
(alongside Google Fonts).

Three **atmosphere** palettes are available from the NIFTY header, Theme Studio or the JSON API:

| Atmosphere | Background | Surface | Accent |
|---|---|---|---|
| **Midnight** | `#060b17` | `#111a2e` | sky `#38bdf8` |
| **Cyber** | `#051014` | `#0d1d24` | teal `#2dd4bf` |
| **Daylight** | `#eef2f7` | `#ffffff` | blue `#0284c7` |

Switching atmosphere is **application-wide** and persisted in `state/ui_prefs.json`. Prefer one of
the original six palettes? Theme Studio still lists them, and any custom palette still works.

## Workspaces

Navigation is client-side (`#/alerts`, `#/pnl`, …) over one server-rendered document; charts and
tables are hydrated from the JSON API without leaving the page.

The sidebar collapses into an icon-only rail via the **‹ / › tab on its edge**, the button at its
bottom, or **Ctrl+B**. The choice is remembered in `localStorage`; when *Hover-expand collapsed
sidebar* is enabled in Theme Studio, hovering the rail peeks the full menu open. On narrow screens
it becomes a slide-in drawer opened with the ☰ button (the NIFTY header has its own ☰ button).

![Collapsed sidebar rail](docs/screenshots/sidebar-collapsed.png)

### 🏠 Command Center

- Six KPIs: watchlist, tracked engines, journal setups, win rate, hypothetical P&L, profit factor
- **Watchlist Market Pulse** cards built from the local candle cache (zero API calls) with
  sparklines, day move and range position
- Cumulative journal P&L chart and net P&L by engine
- Recent setup feed (entry / stop / target / outcome)
- Quick chart desk with the full chart toolbar

### 🔔 Alerts

- **Watchlist editor**: add many symbols at once, remove, clear, manual instrument key fallback;
  max 20 symbols by default to respect rate limits
- **Scan now** evaluates the latest closed candle for every symbol × every tracked engine, with
  live progress streamed through a background job. NEW setups are de-duplicated per entry candle
  and written to the journal automatically
- **Auto-refresh** (on by default, 5 minutes) runs in the browser while the Alerts page is open.
  Pause outside market hours unless **Run outside market hours** is enabled; interval 1–60 minutes
- **↻ Chartink** replaces the watchlist with today's UB Intra Scan results (atomic write) and shows
  a diff with an **Undo** button
- Status filters + symbol search, CSV export, setup chart with entry/SL/TP overlays
- **Today's session journal** strip tags every row for the one-setup-per-stock book:
  `ACTIVE` (first trigger), `DUPLICATE` (same candle, another engine), `CONFIRM` (later trigger)
- Persistent alert history (last 500) with CSV export and clear

![Alerts](docs/screenshots/alerts.png)

### 📊 Backtest

- Instant replay from the local cache (no network call) or a live Upstox fetch
- Strategy + timeframe come from the sidebar's **Engine & Timeframe** card
- Metric strip, equity curve, drawdown profile, per-trade bars and trade log
- Trades CSV download
- Results files are also written to `results/`

![Backtest results](docs/screenshots/backtest-results.png)

### 📒 Trade Journal

- Period presets (`Today`, `This week`, `Last 7 days`, `Last 30 days`, `All`, `Custom`), strategy
  filter, notional per trade
- KPI strip: setups, TP hit rate, SL hits, net P&L, win rate, average, profit factor, open
- **Sync & settle range** rebuilds every setup from the session's candles and settles outcomes;
  one candle request per symbol covers every engine and date
- Day-wise table, cumulative and daily net-P&L charts, setup log with outcome/search filters,
  by-symbol and by-strategy breakdowns, CSV export
- Hypothetical P&L uses `floor(notional / entry)` quantity and estimated 0.1% costs per side

![Trade Journal](docs/screenshots/journal.png)

### 💼 Today's P&L

- Session picker defaults to today, falling back to the latest session that has setups
- **Gross / net of charges** switch: gross by default; net deducts the estimated round-trip cost
- Broker-style hero band: P&L, return on deployed capital, realised/unrealised, invested, current
  value and the charge amount
- **Setup books A/B/C** (read-time projections, the journal is never rewritten):
  - **A · All engines** — every engine × every trigger (baseline)
  - **B · One per candle** — collapse engines that fired on the same candle
  - **C · One per stock** — only the first trigger per stock is active
- Three-tile book comparison, effect-of-the-rule caption, KPI strip
- TP/SL hit ledger with kind filters and symbol search
- Open positions marked to the last cached close (no extra API calls)
- Breakdown by engine and symbol
- **Trade dossier** modal: interactive session chart with entry/SL/TP/exit/eod lines and
  ENTRY/EXIT markers, risk→reward excursion band, full fact grid, setup-book roles, same-candle
  engines and the raw journal id
- **Sync** rebuilds and settles the selected session

![Today's P&L](docs/screenshots/pnl.png)
![Trade dossier](docs/screenshots/trade-dossier.png)

### 📡 API Calls & Data Monitor

- Live call count, cache hits/savings, average latency, 429 retries, candles processed, health
- One-click **test Upstox call**
- Full call log with type/symbol filters and CSV export; request distribution by symbol
- **Data fetched & OHLCV inspector**: summary, integrity audit (nulls, duplicates, order,
  timezone), head/tail or full preview, close-price trend
- Disk cache inventory with file sizes and modified times

![API monitor](docs/screenshots/api-monitor.png)

### 🇮🇳 NIFTY 50 · Live Desk

The desk is a close reproduction of the reference **NIFTY 50 Live Desk Terminal**, wired to the
live/synthetic data in `services/nifty_desk.py`. A full logic-and-UI audit of this workspace —
including the deferred, measured trading-semantics decisions — is in
[docs/NIFTY_DASHBOARD_AUDIT.md](docs/NIFTY_DASHBOARD_AUDIT.md).

- Header with **Atmosphere** switch (Midnight / Cyber / Daylight), refresh, auto-poll and interval
- Hero ticker: NIFTY spot, change, day range bar, India VIX, PCR with sentiment tag, max pain and
  expiry, plus separate candle/OI timestamps and market state. The spot follows the live OI snapshot
  when it is fresh and same-session, otherwise the latest candle close; the VIX readout reports the
  date of its cached bar (`vix_as_of`) and `candle_stale` flags an intraday frame that stopped
  advancing during market hours
- **Recessed chart**: Candles / Hollow / Area Glow, VWAP / EMA20 / EMA50 / Zones / Vol overlays,
  Reset, drawing tools (Select, Trend, H-Line, Zone Box, Long setup, Short setup, undo, clear)
  and Today / 2D / 4D / 8D / All ranges (the desk payload carries ~8 sessions of 5-minute bars, so
  4D/8D are real windows). A floating OHLCV HUD follows the crosshair; the chart also exposes a text
  summary of the focused bar for keyboard/screen-reader use. NIFTY index bars carry no traded
  volume, so the VWAP overlay is disabled (with a tooltip) instead of drawing an unweighted average
- **Option chain**: CALL OI (Δ), CALL LTP, STRIKE, PUT LTP, PUT OI (Δ); ATM and max-pain
  markers, click a strike to pin it on the chart, totals and a call/put ratio bar. The heading
  identifies live, cached, stale and synthetic OI. Synthetic OI is illustrative; Phase 3 stays
  WAITING when live OI is unavailable, stale during market hours, or from a different candle session.
- **Three-phase pipeline**: 01 Levels (nearest support/resistance, level count, spot proximity),
  02 Pattern Trigger (CE/PE state, active setup and its last lifecycle event, **Intrabar / Bar close
  trigger-basis selector**), 03 OI Gate (PASS / BLOCK / WAITING with details, **12L / 15L threshold
  selector defaulting to 12L**; marks whether the reading is live or for the last setup)
- **Phase event log** split into collapsible 01 Levels / 02 Pattern Trigger / 03 OI Gate sections,
  collapsed by default, with All / Breakouts / Armed / Triggers / Gates filters. Expired,
  invalidated and wick-only breaches are logged instead of silently disappearing (including on the
  Intrabar basis, where a wick break that the close filter rejects is now recorded as a `wick` row
  ahead of the setup's next lifecycle event).
- **Setup Trace Log**: one chronological row per setup combining the Phase-1 level, the Phase-2
  breakout → pullback → trigger (or expiry/invalidation), the Phase-3 gate PASS/BLOCK and the paper
  R outcome. A position still open at the last bar (`end_of_data`) is recorded as **OPEN** with its
  mark-to-market value, not as a fabricated closed trade. **View** zooms the live chart to the setup
  and draws its Phase-1 level, pullback trigger, Phase-2 markers and Phase-3 gate strike as a
  highlighted window. Filter by result, export the day's traces to CSV, and keep them persisted per
  session, trigger basis and OI threshold for end-of-day review.
- **Paper simulation**: open trade, realised R, closed trades, last trade card and an R-multiple
  equity sparkline (realised R excludes the open mark-to-market position)
- **Replay Mode Studio**: real historical sessions, candle-by-candle playback, play/pause, step,
  reset, timeline scrubber, 1×/2×/5× speed, a **scenario picker** (Mixed / Put buildup / Call
  buildup / Unwind / Expiry pin / Shock) and a telemetry panel (scenario, time, price, CE/PE gate,
  active trade, session P&L). Replay OI is **deterministic** (a fixed synthetic baseline, never the
  live chain), so the same session replays identically; the payload reports
  `data_source: cache|synthetic`, and requesting a session that is not in the cache returns an error
  instead of silently replaying a different day.
  **The replay desk now mirrors the live desk end to end**: the same **AUTO / CURATED Phase-1
  tracks** with the **Phase-1 level editor** (the custom-level input — add/lock/re-price/remove/
  restore/sync/reset, scoped to the replayed session), the same **Intrabar / Bar close** Phase-2
  basis selector (seeded from the live desk's current choice), the same **12L / 15L** Phase-3 OI
  gate threshold, chart style/overlay + drawing tools (in a replay-only drawing namespace), the OHLC
  HUD, the labelled synthetic option chain, the Auto/Curated **paper accounts**, the **phase event
  log** and the **Replay Setup Trace Log** with a track filter. Its **View** button jumps the replay
  to the setup's completion bar and highlights the setup on the replay chart. The latest session
  loads automatically on the 46th bar.
- Optional 10–120s auto-poll; one-shot **Refresh now**
- **Telegram alerts for CE/PE triggers**: a server-side scheduler polls the desk during market hours
  (default every minute, even with the browser closed) and sends one ticket-style message per new
  trigger — entry, stop, target, risk, R:R, plus an OI gate block (PASS/BLOCK with reference strike,
  OI difference and minimum threshold). When the gate is unknown the gate block is omitted, leaving
  the clean plan ticket. Each message names its Phase-1 track (`Auto` / `Curated`); when both tracks
  are enabled the Telegram page decides whether both fire or the preferred track wins. An optional
  **early setup alert** can fire when Phase 2 becomes *armed* (breakout + pullback complete) and the
  OI gate is improving in the trade direction; the trigger ticket is unchanged. **Live (intrabar)
  alerts** evaluate the still-forming 5-minute bar: a *level reclaimed* watch message goes out within
  about a minute of price crossing a Phase-1 level, the ARMED alert appears as soon as the pullback
  bar starts forming, and on the Intrabar basis the TRIGGER ticket fires at the wick instead of after
  the bar close. Live alerts are labelled as unconfirmed and a setup whose price is already far from
  the trigger is suppressed — see [Intrabar (live) alerts](#intrabar-live-alerts). Toggle it, choose the
  notification trigger basis and interval, and send a test message from the strip under the read-only
  banner. Open the separate
  **✈️ Telegram Alerts** page for message previews, track/side/gate filters, scheduling, dry runs and
  today's activity. Setup is in [Telegram alerts](#telegram-alerts) below.
- Starts after the close? The first poll still pulls the current session's intraday candles once, so the
  desk shows today's setup instead of the last cached day. Fetched intraday bars are appended to
  `data/NIFTY50_minutes5.csv` (closed bars only, newest values win on a timestamp), so the session
  survives a restart and Replay sees the same candles.
- Read-only; no orders

#### Phase-1 level tracks (Auto / Curated)

Phase 1 runs as **two independent tracks** over the same candles:

- **Auto** — the geometric weekly/daily/micro ladder, unchanged.
- **Curated** — a per-session snapshot of the Auto ladder that you can **lock**, re-price, add to
  and remove from. Open the editor from the 01 Levels card: *Sync from auto* pulls in new Auto
  levels without touching locked/edited ones, *Reset* discards the session and re-seeds it while
  keeping locked levels (the result reports `kept_locked`), and a lock protects a level from edits,
  sync, resets and removal — Remove asks you to unlock first. A no-op lock/re-price does not bump
  the revision, so it never forces a needless re-simulation. Restore is strict: if the exact Auto
  level no longer exists (or another level now sits at that price) it returns an error and keeps
  the Removed entry instead of silently restoring a different level.
- Toggle **AUTO** / **CURATED** in the 01 Levels header (at least one stays on). With both on,
  every phase card, paper account, event, setup trace, chart level/marker and Telegram alert is
  tagged with its track. Both tracks use the same trigger basis and OI threshold, so the
  comparison is like-for-like; each track has its own paper R account. When both tracks trigger on
  the same bar, the Telegram page chooses whether to send both, prefer Curated (default) or prefer
  Auto.
- Curated edits re-simulate the current session from its open, so the desk shows what the new
  ladder would have caught. Closed-bar triggers are never re-sent for old bars, and live preview
  alerts only exist while their bar is still forming, so a retroactive signal never becomes a burst
  of old alerts.
- **Replay honours both tracks too.** Replay starts on the tracks enabled for the live desk but owns
  its toggles (flipping them never rewrites `nifty_level_tracks`). Opening the Replay Level Editor
  seeds/edits the curated ladder for **that replayed session only**, so experimenting on a historical
  day cannot move the live ladder; the level price band is anchored to that session's own close
  rather than today's spot.
- The curated snapshot and its revision live in `state/nifty_levels.json`; the enabled tracks are
  `nifty_level_tracks` in `state/settings.json`. Zones ribbons draw the primary track (Auto when
  enabled); price lines and markers carry both tracks. Replay follows the same rule.

#### Telegram alerts

1. Create a bot with **@BotFather** (`/newbot`) and copy the token.
2. Press **Start** in the new bot, send it any message, then open
   `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `result[0].message.chat.id`
   (negative for groups — add the bot to the group first).
3. Put both values in `.env`:

   ```ini
   TELEGRAM_BOT_TOKEN=123456789:AA...
   TELEGRAM_CHAT_ID=987654321
   ```

4. Restart `python app.py`. On the NIFTY Live Desk press **Send test** to confirm delivery.
5. Leave **CE/PE triggers** checked (it is on by default). The scheduler runs inside `python app.py`;
   the status pill shows *Armed · every 1m* once the keys are configured (or
   *Armed · scheduler off* when `NIFTY_SCHEDULER=off`).
6. Every new CE/PE `trigger` event of the current session is sent **once**. Re-polls, restarts and the
   browser staying closed do not duplicate it. State lives in `state/nifty_telegram_state.json`; the
   last check time (including quiet checks) is persisted so *last checked* and the external
   scheduler's interval guard are accurate.
7. For an external scheduler (Windows Task Scheduler / cron) instead of the in-process thread, start
   the app with the in-process scheduler disabled — otherwise both schedulers poll the desk:

   ```bash
   # PowerShell: $env:NIFTY_SCHEDULER='off'
   NIFTY_SCHEDULER=off python app.py
   # elsewhere, every minute during market hours, guarded by the same settings/dedupe
   python -m services.scheduler --once
   ```

The token is never written to state files, logs or API responses. Notifications are deliberately
limited to the **NIFTY Live Desk CE/PE triggers** — watchlist scan alerts are not sent to Telegram.

### ✈️ Telegram Alerts

A dedicated settings page (`/?page=telegram`) for previewing and controlling the NIFTY trigger
notifications. It never shows the bot token or chat id.

- **Delivery status**: bot configured/missing, scheduler running/stopped, market state, last check,
  last send, next check. Buttons: connection test, send sample, check now, pause 30m / 1h / rest of
  day, resume.
- **What to notify**:
  - Phase-1 tracks: **Auto** / **Curated** (this is the same `nifty_level_tracks` setting used by the
    desk, so the page warns implicitly by controlling both).
  - Signal side: **CE** / **PE**.
  - OI gate outcome: **PASS** / **BLOCK** / **UNKNOWN** (UNKNOWN = live OI unavailable; the ticket
    omits the gate block).
  - Trigger basis: Intrabar / Bar close.
  - If both tracks fire on the same bar: send both / prefer Curated (default) / prefer Auto.
- **When & how often**: check interval, notification window (default 09:20–15:05 IST), maximum
  alerts per day (0 = unlimited), minimum gap between alerts (0 = off), master enable, optional
  “Alert only — no auto-order” footer.
- **Message style**: C1 full ticket, C2 compact gate, C3 literal gate line, rendered by the same
  formatter the scheduler uses.
- **Early setup alerts**: on by default. When Phase 2 becomes **ARMED** and the OI gate has improved
  in the trade direction (the diff is larger than at the breakout and is positive for that side,
  even if it has not reached the pass threshold), send an extended armed ticket. It shows breakout,
  pullback and trigger levels, put/call OI and gate diff at breakout vs now, the gate transition,
  spot distance to trigger, and the track. It has no stop/target plan and does not alter trigger
  alerts or consume the trigger daily cap/cooldown. On the **Intrabar** basis the ARMED alert can be
  sent from the still-forming pullback bar (footer says `live 10:00–10:05 bar`); the closed-bar alert
  remains the confirmation path and never re-sends the same setup.
- **Live (intrabar) alerts**: see [Intrabar (live) alerts](#intrabar-live-alerts). Two switches:
  *Live (intrabar) alerts from the still-forming 5-minute bar* and
  *Level-reclaim watch alerts while the bar is still open*.
- **Message preview gallery**: a **Trigger / Early setup** switch. Trigger previews cover three
  styles × three scenarios (PE · BLOCK · Curated, CE · PASS · Auto, CE · UNKNOWN · Auto); Early
  previews cover PE · ARMED · BLOCK → PASS and CE · ARMED · BLOCK → BLOCK. “Send this sample”
  delivers the selected ticket without touching trigger de-dupe state.
- **Today's plan / activity**: triggers, sent, suppressed and failed counts, budget used, and a
  recent table with side, track, gate, status and suppression reason (side/gate filter, duplicate,
  daily cap, cooldown, first-run seed, stale). **Test rules on latest snapshot** runs a dry run —
  it reports what would send or be suppressed without sending anything.
- Settings persist in `state/settings.json`; suppression and activity state lives in
  `state/nifty_telegram_state.json`; the send log is capped in `state/telegram_log.json`.
- The NIFTY strip’s **⚙ Advanced** link opens this page.

#### Intrabar (live) alerts

The desk normally evaluates Phase 2 on **closed** 5-minute bars, which makes every alert at least
one bar late. With `nifty_notify_live_enabled` (default on, Intrabar basis only) it also evaluates
the **still-forming** bar and the notifier can alert while that bar is open:

| Message | Fires when | 2026-12-03 example |
|---|---|---|
| `👀 NIFTY CE · 25,646.00 RECLAIMED` | the forming bar closes through a Phase-1 level; price is still on the reclaimed side, inside the engine's `max_break_dist`, the bar did not open through the level, and live OI is not against the trade | **09:59** (level reclaimed 09:58) |
| `🟡 NIFTY CE · ARMED` (live) | the forming pullback bar satisfies the armed conditions; OI positive and not materially worse than at the breakout; spot within 30 pts of the trigger and above the pullback invalidation | **10:01** (was 10:06:06 — sent 48.7 pts from the trigger, already dead) |
| `🟢/🔴 NIFTY … · TRIGGER` (live) | on the Intrabar basis a wick through the trigger level while the bar is open | **10:31** for the 10:30 PE trigger (was 10:36:05) |

`nifty_notify_reclaim_enabled` controls the watch message. Live messages are explicitly labelled
`live … bar`, never quote a fake close time, and are de-duplicated against the closed-bar alert for
the same setup. A setup whose spot has already run away (more than 30 pts from the trigger), is
through its invalidation, or already traded the trigger is suppressed (`far_from_trigger`,
`invalidated`, `triggered` in the activity table). The full forensic timeline and replay are in
[docs/NIFTY_LIVE_INTRABAR_ALERTS_PLAN.md](docs/NIFTY_LIVE_INTRABAR_ALERTS_PLAN.md) and
`docs/analysis/`.

![NIFTY Live Desk](docs/screenshots/nifty-desk.png)
![NIFTY replay](docs/screenshots/nifty-replay-parity-detail.png)
![NIFTY area chart](docs/screenshots/nifty-area.png)
![NIFTY Daylight atmosphere](docs/screenshots/nifty-daylight.png)

### 🧠 Strategies

- Study every registered engine: parameters, docstring, four-state detector diagram, shared rules
- **Live pattern & state inspector** on any symbol/timeframe (network fetch)
- Expandable source code viewer
- Performance overview by engine from the journal
- **Create & register** a strategy from a preset or blank template: generates `strategies/<id>.py`
  and patches the registry. The new engine appears in the sidebar after the reload.

![Strategies](docs/screenshots/strategies.png)

### 🎨 Theme Studio

- Edit page background, panel surface, accent, glow and bright text; the rest of the palette is
  derived and applied instantly via CSS custom properties
- **Nine presets**: the three terminal atmospheres (Midnight, Cyber, Daylight) plus the six
  original palettes, and a **Custom** scratch palette; live preview and WCAG contrast readout
- Behaviour: ambient background glow, compact density, hover-expand collapsed sidebar
- Name and save palettes, apply/delete later, export the current palette as JSON
- Persisted in `state/ui_prefs.json`; the old preferences file is compatible

![Theme Studio](docs/screenshots/theme-studio.png)

---

## JSON API

The page is server-rendered, but every interactive action uses a small JSON API. Jobs return an id;
poll `/api/jobs/<id>` for `progress`, `message`, `logs`, `result` and `error`.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/health` | market/token/resolver status |
| GET/POST | `/api/settings` | engine, timeframe, scanner coverage, notional, scan settings |
| GET | `/api/watchlist` | watchlist + resolution + cached snapshots |
| POST | `/api/watchlist/add`, `/remove`, `/clear`, `/manual-key` | watchlist editing |
| POST | `/api/watchlist/chartink`, `/undo`, `/chartink/dismiss` | Chartink sync + undo |
| POST | `/api/scan` | start a multi-engine scan job |
| GET | `/api/scan/latest` | last scan snapshot |
| GET | `/api/alerts/history.csv` | alert history export |
| GET | `/api/chart` | candles, VWAP, EMAs, levels, markers |
| POST | `/api/backtest` | start a backtest job (cached or live) |
| GET | `/api/journal` | journal page model + aggregations |
| POST | `/api/journal/sync` | rebuild/settle a range (job) |
| GET | `/api/journal/export.csv` | journal CSV |
| GET | `/api/pnl` | Today's P&L model for a day/book/basis |
| POST | `/api/pnl/sync` | sync one session (job) |
| GET | `/api/pnl/trade/<id>` | trade dossier + setup chart payload |
| GET | `/api/api-monitor`, `/dataset` | call log + dataset inspector |
| POST | `/api/api-monitor/test`, `/clear` | connectivity test / clear log |
| GET | `/api/strategies` | study context |
| POST | `/api/strategies`, `/inspect` | create/register a strategy, inspect live state |
| GET/POST | `/api/theme`, `/apply`, `/save`, `/delete`, `/reset` | theme engine |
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
never echoed); request bodies larger than 64 KB get a JSON `413`.

---

## Chart controls

Every candle chart is TradingView Lightweight Charts with a hand-written overlay layer:

- Range buttons: Today / 2D / 40 / 80 / All on ordinary chart panels
- **≋ VWAP** toggle — session-anchored VWAP on the typical price, automatically on for VWAP-based
  setups; EMA 20 / EMA 50 toggles
- Drawing tools: trend line, ray, horizontal line, rectangle, long-position tool (entry → stop →
  target with shaded risk/reward boxes and R:R label), short-position tool, eraser, undo, clear
- Drawings persist per symbol/timeframe in `localStorage`
- `Esc` clears the active tool; drag the price/time axes to scale; double-click an axis to reset
- Charts re-read the active atmosphere's colours when you switch Midnight / Cyber / Daylight

The NIFTY desk uses the same engine through an external terminal toolbar, adding:

- **Candles / Hollow / Area Glow** chart styles
- **VWAP / EMA20 / EMA50 / Zones / Vol** overlays (Zones draws shaded Phase-1 level ribbons)
- **Zone Box**, **Long setup** and **Short setup** tools plus undo/clear
- A floating OHLCV HUD, Today / 2D / 4D / 8D / All ranges and click-to-pin option strikes

---

## How the engines work

All seven registered strategies are **long-only, 5-minute intraday engines** with a shared risk
model: structural stop with a 0.1% buffer (skip if risk > 2%), 50% booked at 1:1.5R, stop moved to
entry + 0.25R, a structure trail for the runner and a hard square-off at 14:55 IST.

| ID | Strategy | Edge |
|---|---|---|
| `three_candle_bullish` | 3-Candle Bullish | Three progressive green candles → compulsory red pullback → intrabar break of the pullback high |
| `vwap_bullish` | VWAP Reclaim Bullish | First close back above session VWAP after a close below; buy through the setup candle's high |
| `h1_pyramid` | H1 · Pyramid | First 3C/VWAP trigger; adds up to two 0.5R legs once risk-free |
| `h2_confirm_extend` | H2 · Confirmation Extension | First trigger; extends T2 (≥2.5R) and loosens the trail when the other setup confirms |
| `h3_aplus_confluence` | H3 · A+ Confluence | Only entries where 3C and VWAP agree inside a 12-bar window |
| `h4_trend_runner` | H4 · Trend Runner | First trigger with a wide swing trail and a VWAP regime floor |
| `h5_adaptive_master` | H5 · Adaptive Master | Switches between class, A+, extension and pyramid behaviour |

### Writing a new strategy

```bash
cp strategies/template.py strategies/my_strategy.py
```

```python
STOP_LOSS_PCT = 0.03
TAKE_PROFIT_PCT = 0.08
MIN_CANDLES = 50

def signal(df):
    """Return 'BUY', 'SELL', or None for the last row."""
    return None
```

Register it with one line in `strategies/__init__.py`:

```python
REGISTRY = {
    ...,
    "my_strategy": ("strategies.my_strategy", "My Strategy"),
}
```

The scanner, journal and backtester pick it up automatically. The **Strategies → Create** tab does
this from the browser, including the registry patch.

---

## NIFTY 3-Phase strategy

The Python port of the Pine v6 indicator lives in `nifty_three_phase.py` and is surfaced on the
**NIFTY 50 · Live Desk** page.

| Phase | What it does | Module |
|---|---|---|
| **1 · Levels** | Weekly / daily / micro geometric bisection trees, pivot snapping, confluence merge, exact pins, AUX midpoints | `LadderBuilder` |
| **2 · Pattern** | Green breakout → red pullback whose **wick and close** may reclaim up to `pbTol=40` beyond the level → break of the pullback high (CE); mirror for PE. `maxWaitTrig=0` = unlimited attempts after the pullback. A confirmed trigger cools **only its own level** for `cooldownBars=5`; other levels keep scanning, and OI-blocked / min-risk-rejected triggers arm no cooldown | `simulate_patterns` |
| **3 · OI gate** | Manual ladder or two OI values; Put−Call (CE) / Call−Put (PE) threshold at the **nearest strike** from `oi_strike_step`; optional PCR filter. `oi_strike_band` is deprecated | `evaluate_oi_gate` |

**Replay assumptions**: bar-close entries, fixed stop at the pullback extreme ± 5, fixed `R`
target, stop-first on same-bar ambiguity, gap fills at the open, 15:15 square-off. Results are
**R multiples in NIFTY index points**, not option-premium P&L.

```bash
python run_nifty_backtest.py --days 400
python run_nifty_backtest.py --days 400 --grid
python run_nifty_research.py --days 400 --walk-forward
python run_nifty_scenarios.py --seeds 10 --synth-days 30
python run_nifty_backtest.py --synthetic
```

**First-pass baseline (17 Oct 2025 → 20 Nov 2026, 18,776 bars, Phase 3 off):**
190 trades, 39.0% win rate, −3.69R total, −0.019R expectancy, PF 0.966.
The 60/40 split is worse: in-sample **+7.07R**, out-of-sample **−10.76R** (PF 0.767), bootstrap
90% CI **[−29.89R, +23.05R]**, and 1 point per side of cost turns the sample into **−16.95R**.
Over the full 2.7-year live cache (47,715 bars, 640 sessions): **491 trades, 37.3% win rate,
−43.40R, PF 0.852**.

**Rule update (Nov 2026):** `pbTol = 40` is the maximum pullback reclaim for
both the **wick** and the **close** (`pb_close_tol = pb_tol = 40`); a valid
pullback is checked before the `invalBuf` reset. `maxWaitTrig` now defaults to
`0` (unlimited attempts after the pullback until invalidation/EOD). These
baseline numbers were produced before that change; rerun the research before
comparing new results.

**Scenario simulation:** every live regime is negative — worst is **Bear · Low vol** (−15.56R).
OI-gate stress improves the loss only by removing trades. Option P&L is theta/IV-dominated. Full
tables: [docs/NIFTY_3PHASE_SCENARIO_SIM.md](docs/NIFTY_3PHASE_SCENARIO_SIM.md).

---

## Trade journal assumptions

- **Entry** is the strategy's trigger price on the candle where the setup fired.
- If a single candle touches both SL and TP, the **SL is assumed first** (conservative) and the row
  is flagged *ambiguous*.
- **TP1** books 50% at 1:1.5R and moves the stop to entry + 0.25R; the runner trails on swing lows
  and exits at square-off or the close. H2/H5 may extend TP2.
- **Square-off** is 14:55 IST. **EOD zone** compares the session's last close with the entry.
- **P&L** is hypothetical: `floor(notional / entry)` quantity, configurable notional (default
  ₹25,000), estimated 0.1% costs per side.
- Current-session outcomes are **provisional** until 15:30 IST. Run a sync after the close.
- This is a research journal only. It never places orders.

### Automated end-of-day sync

The app's **Sync** buttons run inside the browser, but the same rebuild is available from a
scheduler without the dashboard:

```bash
python journal_sync.py
python journal_sync.py --days 5
python journal_sync.py --date 2026-11-10 --symbols RELIANCE,INFY
python journal_sync.py --strategies all
```

Schedule `journal_sync.py --days 1` with **Windows Task Scheduler** at 15:35 IST.

### One setup per stock — books A/B/C

The journal keeps every engine's row. `selection.py` derives three read-time books:

| Book | Rule |
|---|---|
| **A · All engines** | every engine × every trigger — the baseline |
| **B · One per candle** | collapse engines that fired on the same candle (same fill) |
| **C · One per stock** | only the first trigger of the session counts; later rows are confirmations |

Nothing is rewritten or re-settled. “First” means earliest `entry_time`; ties break by registry
order, then strategy id, so a live scan and a post-close sync agree.

---

## Daily watchlist from Chartink

The **UB Intra Scan** screener on chartink.com can fill the watchlist without a browser or login.

From the Alerts page: **⇄ Chartink** → replaces the watchlist atomically and shows
*N new · N removed · N carried over* with **Undo**.

From a terminal:

```bash
python chartink_sync.py --dry-run
python chartink_sync.py
python chartink_sync.py --top 10
python chartink_sync.py --max 20
python chartink_sync.py --no-validate
```

1. `GET https://chartink.com/screener/ub-intra-scan` to mint a session and read `XSRF-TOKEN`
2. `POST https://chartink.com/screener/process` with the captured scan clauses
3. Parse `data[].nsecode`, validate against the Upstox master
4. Replace `state/watchlist.json` in one atomic write

Safety rails: zero rows → abort; failed master download → skip validation; every run appends to
`state/chartink_sync_log.json` (last 60 runs).

Schedule it at **09:16 IST** on weekdays with Task Scheduler:

| Field | Value |
|---|---|
| Program | `D:\workspace\Stretegy_alert_Upstocks\venv\Scripts\python.exe` |
| Arguments | `chartink_sync.py` |
| Start in | `D:\workspace\Stretegy_alert_Upstocks` |

Then reload the Alerts page once (Ctrl+R) so the dashboard picks up the new list.

---

## CLI backtest

```bash
python run_backtest.py \
    --strategy three_candle_bullish \
    --symbol RELIANCE \
    --unit minutes --interval 5 \
    --from 2024-01-01 --to 2024-12-31 \
    --capital 100000 --qty 10
```

Add `--no-cache` to force a re-fetch.

## Upstox API chunk limits

| Unit | Interval | Max per request |
|---|---|---|
| minutes | 1–15 | 1 month |
| minutes | 16–300 | 1 quarter |
| hours | 1–5 | 1 quarter |
| days | 1 | 10 years |
| weeks / months | 1 | unlimited |

A 0.35s delay is added between requests; on HTTP 429 the fetcher retries once after 2 seconds.

---

## Running tests

```bash
python -m pytest tests -q
```

The suite is offline (no Upstox token needed). It covers engines, scanner, journal and settlement,
selection books, P&L arithmetic, instruments, Chartink parsing, NIFTY phases/OI/research/scenarios,
the ported NIFTY desk, the Flask page shell and every JSON API, theme persistence and background
jobs. The current suite: **267 passed, 1 skipped** (the opt-in live OI test).

Opt-in read-only live OI smoke test (PowerShell):

```powershell
$env:NIFTY_OI_LIVE="1"; python -m pytest tests/test_nifty_oi.py -q
```

---

## Configuration

`config.py` is the single place for:

- paths (`data/`, `results/`, `state/`)
- Upstox base URLs and chunk limits
- `COST_PER_SIDE = 0.001` (0.1% per side)
- `MAX_WATCHLIST = 20`, `DEFAULT_NOTIONAL = 25,000`
- `DEFAULT_CAPITAL`, `DEFAULT_QTY`
- request delay/retry/timeout and the IST timezone

Scanner/backtest engine and timeframe, notional and scan settings persist in
`state/settings.json`; the watchlist, alerts and journal are separate files in the same folder.

Telegram secrets are environment-only (`.env`, never `settings.json`):

```ini
TELEGRAM_BOT_TOKEN=      # @BotFather token
TELEGRAM_CHAT_ID=        # private chat, group (negative) or channel id
# optional
TELEGRAM_DASHBOARD_URL=http://192.168.1.10:5000/?page=nifty
TELEGRAM_TIMEOUT=10
```

NIFTY notification behaviour persists in `state/settings.json` and is normally edited on the
**Telegram Alerts** page:

| Key | Default | Meaning |
|---|---|---|
| `nifty_telegram_enabled` | `true` | master switch |
| `nifty_level_tracks` | `["auto"]` | tracks computed by the desk and notified |
| `nifty_notify_sides` | `["ce","pe"]` | CE/PE filter |
| `nifty_notify_gate_outcomes` | `["pass","block","unknown"]` | OI-gate filter |
| `nifty_notify_duplicate_mode` | `prefer_curated` | same-bar Auto/Curated policy |
| `nifty_notify_basis` | `intrabar` | trigger basis |
| `nifty_notify_interval_minutes` | `1` | scheduler check interval |
| `nifty_notify_window_start` / `_end` | `09:20` / `15:05` | notification window (IST) |
| `nifty_notify_max_per_day` | `0` (unlimited) | daily send cap |
| `nifty_notify_cooldown_minutes` | `0` (off) | minimum gap between sends |
| `nifty_notify_style` | `c1` | ticket style (`c1`/`c2`/`c3`) |
| `nifty_notify_include_footer` | `false` | add “Alert only — no auto-order” |
| `nifty_notify_early_enabled` | `true` | early ARMED setup alerts |
| `nifty_notify_live_enabled` | `true` | intrabar/forming-bar alerts (Intrabar basis) |
| `nifty_notify_reclaim_enabled` | `true` | level-reclaim watch alerts |
| `nifty_notify_paused_until` | `null` | pause/snooze timestamp |

The in-process scheduler starts with `python app.py`; run only one app instance so two schedulers
cannot race (the notifier also de-duplicates by session + track + side + bar). Send history is capped
in `state/telegram_log.json`; suppressed triggers are recorded with a reason in
`state/nifty_telegram_state.json`.

---

## Known limitations

- **The browser tab must stay open for watchlist auto-scan.** NIFTY CE/PE Telegram alerts do not
  need the tab: the server-side scheduler polls the desk during market hours. The watchlist scanner
  still has no push channel.
- **NIFTY alerts now have two confirmation levels**: the desk's charts/replay/paper keep using
  **closed** 5-minute bars, and the closed-bar alert is the confirmation path. With live alerts on
  (Intrabar basis), a forming-bar reclaim/ARMED/TRIGGER message can arrive about a minute after the
  price event, but the forming bar can still close differently — those messages are labelled
  `live … bar` and are watch/early warnings, not confirmed signals. A sleeping machine stops the
  scheduler; the server process must stay running.
- **One app instance only**: the scheduler is an in-process thread. Two `python app.py` processes
  could each poll the desk (state de-dupe reduces, but does not eliminate, duplicate sends). If you
  use an external scheduler instead, disable the in-process one with `NIFTY_SCHEDULER=off`.
- **Cache**: candles live in `data/`. Delete files there to force a re-fetch.
- **Costs are estimates** (0.1% per side). Real brokerage, STT, stamp duty, SEBI fees and GST differ.
- **Intraday warm-up**: early in the session there may not be enough candles for EMA/RSI; the
  scanner marks those rows *insufficient data*.
- **Holidays** are not modelled. On non-trading days you may see stale data or no candles.
- **Journal outcomes are estimates**: same-candle ties resolve conservatively, partial bookings and
  trailing are simplified, costs are approximate. Current-session results stay provisional.
- **Journal sync needs candle history**: a symbol that was not in the watchlist on a past day is not
  backfilled unless you add it and sync again.
- **Setup books are read-time only** (Phase 1): the journal is never rewritten; confirmations do not
  yet move stops or extend targets; absolute totals are not capital-normalised.
- **NIFTY replay has no historical OI**: Upstox `/v2/option/chain` is a snapshot endpoint. Replay OI
  is synthetic and Phase 3 can only be previewed live. The synthetic baseline is now deterministic
  (fixed 50 L / 15 % IV), so an old session replays identically instead of drifting with the current
  live chain; `data_source` in the payload says whether the candles came from the cache or from the
  built-in synthetic fallback. The replay desk exposes the same 12L/15L gate threshold, but it is
  applied to the synthetic ladder.
- **NIFTY replay's API default is bar-close**: OHLC bars cannot prove intrabar order, and exits are
  documented assumptions. The Replay endpoint defaults to bar close when no basis is supplied; the
  Replay Studio opens on the live desk's current basis (Intrabar by default) and can switch, but the
  intrabar fill caveat below applies there too.
- **Replay payload cost**: mirroring both tracks roughly doubles the per-step payload and the cold
  build (the pattern run is cached per track/basis/revision, and a corrected candle invalidates it).
  Rebuilt payloads are reused for up to 30 minutes or until the next level edit/refresh.
- **Intrabar fills are close-confirmed**: with the Intrabar trigger basis the trigger still requires a
  confirming candle close, but the paper entry is booked at the intrabar trigger price. That entry is
  optimistic; on the research cache it is worth roughly +142 R versus the same rules without the
  close filter (+174.98 R vs +32.77 R), and using the documented stop-first rule on the entry bar
  alone would cut it to +95.43 R. Treat the desk's paper R as an upper bound until the basis is
  redefined (see the audit doc for the measured comparison).
- **Desk payload cost**: the chart carries ~8 sessions (640 five-minute bars, ~130 KB) and the live
  pattern is rebuilt over the full history (~3.7–5.7 s per track) on each new bar / curated edit, so
  the first poll after a restart or a level edit is noticeably slower than a steady-state poll.
- **Telegram staleness window**: an alert is sent while the trigger bar is at most 15 minutes old (10
  on the first run). A curated edit can therefore send a retroactive alert, and a trigger whose bar is
  older than the window (after an outage) is dropped — it is recorded in the notifier counters, not
  re-sent.
- **Telegram filters suppress permanently for the session**: a trigger rejected by a track/side/gate
  filter, duplicate policy, daily cap or cooldown is recorded as *suppressed* and will not be re-sent
  if the rule is relaxed later that session. Use the page's “Test rules on latest snapshot” before
  changing filters mid-session.
- **Early-alert OI is first-observed, not historical**: Upstox option OI is a snapshot endpoint. The
  early setup alert compares the first captured breakout reading with the armed/current reading and
  labels a late capture as `first seen HH:MM`. If the app was not running at the breakout, an exact
  breakout-time OI cannot be reconstructed; the closed-bar alert is skipped unless both numeric
  readings exist and the armed diff is improving. The forming-bar (live) alert still needs a
  positive diff and tolerates up to 1.0 L of give-back versus the breakout snapshot; the reclaim
  watch is suppressed when the live diff is negative for the trade direction.
- **Live alerts are unconfirmed and not followed up**: a forming-bar reclaim can fail to close as a
  breakout, and a live ARMED alert can be followed by a close-based invalidation without a
  “cancelled” message. The activity table records what was sent/suppressed; there is no
  invalidation follow-up yet.
- **Live alerts need a fresh candle feed**: the forming bar comes from the Upstox intraday endpoint
  on each scheduler poll, so an alert can be as late as one poll interval (~1 minute) plus data
  latency. If candles are stale (`ticker.candle_stale`) the desk still evaluates them; treat the
  message timestamps as the observed time.
- **Setup-trace identity**: trace ids embed the setup's ordinal within that build, so a curated
  re-simulation that adds/removes an earlier setup can renumber later traces and leave both rows in
  the merged log.
- **Charts opened in the trade-dossier modal are not disposed** when the modal closes (the desk and
  replay charts are reused correctly); each dossier open retains a chart instance until reload.
- **GET /api/nifty/live can write**: it may fetch candles (writing `data/NIFTY50_minutes5.csv`) and
  persist setup traces, and `GET /api/nifty/levels` seeds the curated store on first use. Health
  checks and prefetching therefore count as desk polls.
- **Curated levels are per session**: the snapshot is seeded from that session's Auto ladder and
  locked levels do not carry to the next day; the Zones overlay draws the primary track only.
- **Curated edits re-simulate the session**: Phase-2/3 history is rebuilt from the session open
  with the current ladder. Telegram suppresses triggers older than the latest closed bar, but the
  desk's trace log (append-only) remains the record of what was actually alerted.
- **Index OI units**: Upstox OI is divided by 100,000 to get lakh contracts; keep the same unit when
  pasting an NSE ladder.
- **NIFTY 50 index has no traded volume**; volume-based indicators are not meaningful on it.
- **Alert-only by design.** No order, portfolio or funds endpoint is called.

---

## Safety checklist

Before trading any signal:

- [ ] Backtest on daily data
- [ ] Backtest on intraday data
- [ ] Check the max drawdown — can you tolerate it?
- [ ] Verify a stop-loss is set in the strategy
- [ ] Review every single alert manually before placing a trade
- [ ] Paper trade first
- [ ] Remember that past performance does not predict future results

---

## Future additions

- Discord notifications behind the same trigger-dedupe contract
- Server-side scheduled **watchlist** scans (the NIFTY desk already has one)
- More strategies: copy the template and register

## License

This project is for personal educational use. Not financial advice. Trade at your own risk.
