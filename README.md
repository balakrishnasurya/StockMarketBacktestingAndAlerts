# NSE Strategy Desk — Flask Edition

A read-only **NIFTY 50 Live Desk** with **Telegram alerts**, built on Upstox Analytics v3 candles
and option-chain data. This is the focused edition of the project: the NIFTY desk, Phase 2 Lab,
Phase 3 Lab, and Telegram Alerts page are active. The equity scanner, backtest, trade journal, P\&L,
API monitor, strategy manager and Theme Studio were deactivated and moved to `inactive/` with a
complete restore procedure — see [`inactive/RESTORE.md`](inactive/RESTORE.md).

> \[!CAUTION]
> \*\*Alert only.\*\* This tool never places, modifies or cancels an order. Every signal must be reviewed
> manually. Trade at your own risk.

The app is a small **Flask backend** with a **server-rendered single page**
(`templates/index.html`), **vanilla JavaScript** (`static/dashboard.js`, `static/phase2\_lab.js`,
`static/phase3\_lab.js`, `static/telegram.js`) and **hand-written CSS**. There is no frontend build
step and no SPA framework.

!\[NIFTY Live Desk](docs/screenshots/nifty-desk.png)

**Active pages:** `#/nifty` (NIFTY Live Desk) · `#/phase2\_lab` (Phase 2 Lab) · `#/phase3\_lab`
(Phase 3 Lab) · `#/telegram` (Telegram Alerts)

\---

## Quick Start

### 1\. Get an Upstox Analytics Token

1. Open [https://account.upstox.com/developer/apps](https://account.upstox.com/developer/apps)
2. Go to the **Analytics** tab → **Generate Token**
3. Copy the token — it is read-only, valid for about a year, and **cannot place orders**

### 2\. Store the token

```bash
cp .env.example .env
# Windows PowerShell: Copy-Item .env.example .env
```

Edit `.env`:

```ini
UPSTOX\_ACCESS\_TOKEN=your\_token\_here
```

`.env` is git-ignored. The token is never displayed by the app or written to logs.

### 3\. Install dependencies

```bash
python -m venv venv

# Windows
venv\\Scripts\\activate

# macOS / Linux
source venv/bin/activate

pip install -r requirements.txt
```

### 4\. Run the app

```bash
python app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000). A different port can be selected with the `PORT` environment
variable, e.g. `set PORT=5055` on Windows before `python app.py`.

The NIFTY desk reads the Upstox candle cache in `data/` and the option-chain API. The equity
instrument master (`data/nse\_instruments.json`) is only needed by the deactivated equity
features.

\---

## Architecture

```
Browser
  │  server-rendered HTML (templates/index.html: NIFTY, Phase 2 Lab, Phase 3 Lab, Telegram)
  │  vanilla JS fetch() calls → JSON API
  ▼
Flask (app.py)  ── routes + template filters
  │
  ├── services/            pure-ish orchestration, JSON-safe results
  │     common.py          time, formatting, json\_safe, atomic JSON I/O
  │     store.py           notification settings + Phase-1 tracks (state/settings.json)
  │     theme.py           palette engine (appearance; the studio UI is inactive)
  │     jobs.py            threaded job registry (kept for restored features)
  │     nifty\_desk.py      NIFTY 3-phase live desk + replay payloads
  │     nifty\_levels.py    curated Phase-1 level store
  │     nifty\_trace.py     correlated Phase-1/2/3 setup traces + day store
  │     nifty\_notifier.py  trigger filtering, de-dupe, ticket formatting, dry run
  │     phase2\_lab.py      controlled Phase-2 cases, reviews, Excel export, test tickets
  │     phase3\_lab.py      frozen Phase-3 OI cases, production-gate reruns and run reviews
  │     telegram.py        Telegram transport, retries, capped send log
  │     telegram\_service.py notification page model + validation
  │     telegram\_preview.py sample tickets for the preview gallery
  │     scheduler.py       in-process notification scheduler (window/pause/tracks)
  │
  ├── templates/index.html + partials/  (Jinja, server-rendered)
  └── static/
        dashboard.js       navigation, Lightweight Charts, drawing tools, NIFTY desk
        phase2\_lab.js      independent setup lab page and playback
        phase3\_lab.js      Phase-3 OI verdict lab (cases, chart, verdicts, run history)
        telegram.js        Telegram settings page (preview + rules)
        style.css          shared design system
        terminal-theme.css app-wide terminal skin / atmosphere layer
        nifty.css          NIFTY terminal layout
        phase2\_lab.css     setup lab layout
        phase3\_lab.css     Phase-3 strike-evidence lab layout
        telegram.css       Telegram page layout + chat bubble
        vendor/            TradingView Lightweight Charts 4.1.3 (vendored)
```

The NIFTY computation itself — `nifty\_three\_phase.py`, `nifty\_oi.py`, `nifty\_scenarios.py`,
`nifty\_research.py`, the desk services and the research CLIs — remains importable without Flask or a
browser.

\---

### Project layout

```
├── app.py                     Flask app: shell + NIFTY/Lab/Telegram JSON routes
├── services/                  NIFTY desk, notifier, Telegram, scheduler, state
├── templates/
│   ├── index.html             the single page shell
│   └── partials/              nifty.html, phase2\_lab.html, phase3\_lab.html, telegram.html, sidebar
├── static/                    dashboard.js, phase2\_lab.js, phase3\_lab.js, telegram.js, CSS, charts
├── config.py                  central configuration (paths, Upstox, Telegram, IST)
├── api\_tracker.py             in-memory API call telemetry
├── data\_loader.py             Upstox candles: chunking, caching, retries
├── nifty\_three\_phase.py       NIFTY 3-phase Pine port (Patterns/OI gate/exits)
├── nifty\_oi.py                Upstox option chain → OI ladder / max pain
├── nifty\_scenarios.py         regime / synthetic / OI / option simulations
├── nifty\_research.py          IS/OOS, bootstrap, walk-forward, costs
├── run\_nifty\_backtest.py      CLI NIFTY replay
├── run\_nifty\_research.py      CLI robustness research
├── run\_nifty\_scenarios.py     CLI scenario simulations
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

**Deactivated code** lives in `inactive/` (`\_shared/`, one folder per feature, `manifest.json`,
`restore.py`). The split is documented in [`inactive/RESTORE.md`](inactive/RESTORE.md) — nothing was
deleted, so any feature can be brought back.

\---

## Terminal design

The whole app now shares the design language of the reference **NIFTY 50 terminal**:
dark navy card tiers, a dotted grid and aurora background, compact Inter / JetBrains Mono
typography, segmented controls and gradient icon tiles. Font Awesome icons are loaded from a CDN
(alongside Google Fonts).

Three **atmosphere** palettes are available from the NIFTY header or the JSON API:

|Atmosphere|Background|Surface|Accent|
|-|-|-|-|
|**Midnight**|`#060b17`|`#111a2e`|sky `#38bdf8`|
|**Cyber**|`#051014`|`#0d1d24`|teal `#2dd4bf`|
|**Daylight**|`#eef2f7`|`#ffffff`|blue `#0284c7`|

Switching atmosphere is **application-wide** and persisted in `state/ui\_prefs.json`. The full
Theme Studio (custom palettes, saved themes) is deactivated — restore it from
`inactive/theme-studio/RESTORE.md` if you want it back.

\---

## Workspaces

Navigation is client-side (`#/nifty`, `#/phase2\_lab`, `#/phase3\_lab`, `#/telegram`) over one
server-rendered document; charts and tables are hydrated from the JSON API without leaving the page.

The sidebar collapses into an icon-only rail via the **‹ / › tab on its edge**, the button at its
bottom, or **Ctrl+B**. The choice is remembered in `localStorage`; hovering the collapsed rail peeks
the full menu open. On narrow screens it becomes a slide-in drawer opened with the ☰ button (the
NIFTY header has its own ☰ button).

|Page|What it is|
|-|-|
|📈 **NIFTY Live Desk** (`#/nifty`)|Live/replay NIFTY 50 terminal: Phase-1 levels, Phase-2 CE/PE state machine, Phase-3 OI gate, paper trades, option chain, setup traces and Telegram controls.|
|🧪 **Phase 2 Lab** (`#/phase2\_lab`)|Separate controlled-case page: edit candles and levels, inspect each rule decision, record chart judgments, and export the review log to Excel.|
|🎯 **Phase 3 Lab** (`#/phase3\_lab`)|Separate evidence page for the Phase-3 OI gate: which strike the rule used, what was captured around it, and a saved verdict per run.|
|✈️ **Telegram Alerts** (`#/telegram`)|Notification settings, filters, ticket style gallery, previews, dry-run rule testing and today's send activity.|

### Phase 2 Lab

Choose one of the 13 unreviewed starter setups. Each opens with a timestamped tester question,
the code's current assumption, and a point to judge on the chart. Duplicate a case to make a new one. Edit its manual
levels, 5-minute IST candles, expected CE/PE events and Phase-2 settings; **Save and run** plays the
case through the production `simulate\_patterns` engine. Below the chart, the candle decision and
test alert timeline sit side by side on wide screens. Colors distinguish breakout, armed, trigger,
wick, invalidation, expiry, and alert delivery states. Measurements and the code rule are available
on demand. The manual code drawer shows the exact condition for the selected candle, its line
number, and the surrounding rule section. The candle guide under the case question
names each chart candle by its IST start timestamp; click a time to focus that candle. Record **Correct**, **Change requested**, or
**Needs evidence** with your reasoning. The review log's **Code checks** column expands to show
the tested line numbers, source statements, chart times, and code version. A decision stays attached
to that run and case revision; the generated change request includes those lines and reproducible
case data for a later code change and regression test. The `.xlsx` export contains the case log,
a Code Checks sheet, bar events, every run and decision, and Telegram test
delivery attempts. Lab data lives in
`state/phase2\_lab.json` and is separate from live desk state.

### Phase 3 Lab

Puts one NIFTY entry's **Phase-3 OI gate** on trial: *which strike did the rule use, which
strikes were available, and which should it have considered?* The first case is the recorded
11 December 2026 curated CE setup (`CUR-2026-12-11-CE-1230-06-25776`): trigger candle 12:55–13:00
IST, broken Phase 1 level 25,776.10, Phase 2 entry 25,864.55. The captured gate used **25,800**
(nearest to the broken level) and passed with a +45.73 lakh put-minus-call difference against a
12 lakh threshold at 13:00. The reviewed rule resolves the probe strike from the **Phase 2 entry
price** instead: 25,850 for this case, whose OI was never captured, so the current-rule run
blocks on the missing row while the captured broken-level result stays pinned as historical
evidence. A second recorded case from the same session shows **Phase 3 not reached** (the
breakout never triggered), and a synthetic CE case makes the 50-point difference testable:
25,800 blocks at +11 lakh while 25,850 passes at +16 lakh on the same threshold.

Pick a case, read the pinned captured result, and scrub the real five-minute NIFTY candles. After
the chart the page stays deliberately simple: a quick-facts row shows what the captured gate did
(25,800 → PASS, +45.73 lakh), the strike the current rule targets (25,850) and that run's gate
result, and then you pick a **Correct / Wrong — change requested / Need more data**
verdict, write the reason and save. The current-rule run is loaded automatically, so no run
button is needed; the **Phase 3 not reached** case loads its outcome run the same way, so you can
judge whether skipping Phase 3 was correct even though no gate exists to rerun. **Copy agent
prompt** works exactly like the Phase 2 Lab: it is available whenever the case revision has a
saved verdict (the latest verdict is used, even if it belongs to an earlier run) and turns that
review — case identity, captured gate, captured ladder, candidate strikes, anchor comparison,
your reasoning and the current source hashes — into a ready-to-paste coding-agent task,
including the in-code comment format `# Phase 3 Lab <case-id> r<revision> (<run-id>) · #P3TestCase<number> · review verdict: <verdict> — <reason>` (the Phase 3 counterpart of the
Phase 2 `TestCase#` convention) and honest-provenance guardrails. Below the verdict card, two
collapsed disclosures hold the run history/comparator and a short explanation of how the Lab
decides. Runs freeze their case snapshot, settings, strategy fingerprint and input-data hash;
save **Correct / Wrong / Need more data**, reopen it later, and compare any two runs to see
whether the reference, candidate set or PASS/BLOCK result changed. Editing the synthetic case's
settings or ladder saves a new revision; the recorded case is frozen. Lab data lives in
`state/phase3\_lab.json`. Full details:
[`docs/PHASE3\_LAB.md`](docs/PHASE3_LAB.md) and the frontend contract
[`docs/PHASE3\_LAB\_API.md`](docs/PHASE3_LAB_API.md).

The Telegram Alerts page has separate **TEST ARMED** and **TEST TRIGGER** switches, both off by
default. When enabled, **Play** advances each five-minute candle at the selected pace (6, 12, 20,
or 300 seconds) and sends the corresponding TEST ticket at the simulated bar close. The timeline
shows only alert activity, with simulated candle times, actual delivery times and Telegram message IDs. Manual stepping and
scrubbing never send. Re-arming the same setup does not resend its ARMED ticket. The existing
**Send test alert** button remains available for a single trigger ticket. All lab deliveries are
logged separately from live notifier deduplication and caps. The lab uses fixed levels and bypasses
live OI and spot filters; five-minute OHLC cannot establish exact intrabar alert timing.

### Deactivated workspaces

These were removed from the active app (front end + back end + tests + state) and parked in
`inactive/`: Command Center, Alerts (equity scanner + Chartink watchlist), Today's P\&L, Backtest,
Trade Journal, API Calls \& Data monitor, Strategies manager and Theme Studio. Each has its own
`inactive/<feature>/RESTORE.md` with the exact files, anchors and verification steps.

\---

### 🇮🇳 NIFTY 50 · Live Desk

The desk is a close reproduction of the reference **NIFTY 50 Live Desk Terminal**, wired to the
live/synthetic data in `services/nifty\_desk.py`. A full logic-and-UI audit of this workspace —
including the deferred, measured trading-semantics decisions — is in
[docs/NIFTY\_DASHBOARD\_AUDIT.md](docs/NIFTY_DASHBOARD_AUDIT.md).

* Header with **Atmosphere** switch (Midnight / Cyber / Daylight), refresh, auto-poll and interval
* Hero ticker: NIFTY spot, change, day range bar, India VIX, PCR with sentiment tag, max pain and
expiry, plus separate candle/OI timestamps and market state. The spot follows the live OI snapshot
when it is fresh and same-session, otherwise the latest candle close; the VIX readout reports the
date of its cached bar (`vix\_as\_of`) and `candle\_stale` flags an intraday frame that stopped
advancing during market hours
* **Recessed chart**: Candles / Hollow / Area Glow, VWAP / EMA20 / EMA50 / Zones / Vol overlays,
Reset, drawing tools (Select, Trend, H-Line, Zone Box, Long setup, Short setup, undo, clear)
and Today / 2D / 4D / 8D / All ranges (the desk payload carries \~8 sessions of 5-minute bars, so
4D/8D are real windows). A floating OHLCV HUD follows the crosshair; the chart also exposes a text
summary of the focused bar for keyboard/screen-reader use. NIFTY index bars carry no traded
volume, so the VWAP overlay is disabled (with a tooltip) instead of drawing an unweighted average
* **Option chain**: CALL OI (Δ), CALL LTP, STRIKE, PUT LTP, PUT OI (Δ); ATM and max-pain
markers, click a strike to pin it on the chart, totals and a call/put ratio bar. The heading
identifies live, cached, stale and synthetic OI. Synthetic OI is illustrative; Phase 3 stays
WAITING when live OI is unavailable, stale during market hours, or from a different candle session.
* **Three-phase pipeline**: 01 Levels (nearest support/resistance, level count, spot proximity),
02 Pattern Trigger (CE/PE state, active setup and its last lifecycle event), 03 OI Gate (PASS /
BLOCK / WAITING with details, **12L / 15L threshold selector defaulting to 12L**; marks whether the
reading is live or for the last setup)
* **Phase event log** split into collapsible 01 Levels / 02 Pattern Trigger / 03 OI Gate sections,
collapsed by default, with All / Breakouts / Armed / Triggers / Gates filters. Expired,
invalidated and filter-rejected wick breaches are logged instead of silently disappearing (a wick
break that the candle-colour filter rejects is recorded as a `wick` row ahead of the setup's next
lifecycle event).
* **Setup Trace Log**: one dense, expandable table row per setup. Filter by status KPI (All / Pass /
Pending / Expired / Invalid / Unknown / Blocked), track, side or free-text search; hide no-trade
setups; sort by setup, time, key level, R:R or outcome; expand a row for its 01 Levels / 02
Pattern / 03 OI Gate / Paper cells plus the event trace; expand/collapse all, keyboard
↑/↓/Enter/Esc navigation, and CSV export of the visible rows. **View** zooms the live chart to the
setup with Entry/SL/TP and confirms with a "Chart Synced" toast. Auto-track setups are labelled by
their Phase-1 timeframe tag (WM, WDM, …) while curated-track setups read CURATED. Armed setups show
their pending trigger note, open paper positions show unrealised R, and a position still open at
the last bar (`end\_of\_data`) is **OPEN** with unrealised R.
* **Paper simulation**: open trade, realised R, closed trades, last trade card and an R-multiple
equity sparkline (realised R excludes the open mark-to-market position)
* **Replay Mode Studio**: real historical sessions, candle-by-candle playback, play/pause, step,
reset, timeline scrubber, 1×/2×/5× speed, a **scenario picker** (Mixed / Put buildup / Call
buildup / Unwind / Expiry pin / Shock) and a telemetry panel (scenario, time, price, CE/PE gate,
active trade, session P\&L). Replay strategy OI remains **deterministic** (a fixed synthetic baseline),
so the same session's gates replay identically. When recorded OI is available, the option-chain
panel shows the captured ATM ±3 strikes and a separate one-minute scrubber. The payload reports
`data\_source: cache|synthetic`, and requesting a session that is not in the cache returns an error
instead of silently replaying a different day.
**The replay desk now mirrors the live desk end to end**: the same **AUTO / CURATED Phase-1
tracks** with the **Phase-1 level editor** (the custom-level input — add/lock/re-price/remove/
restore/sync/reset, scoped to the replayed session), the same **12L / 15L** Phase-3 OI
gate threshold, chart style/overlay + drawing tools (in a replay-only drawing namespace), the OHLC
HUD, the labelled recorded or synthetic option chain, the Auto/Curated **paper accounts**, the **phase event
log** and the **Replay Setup Trace Log** with matching compact rows and filters. Its **View setup**
button pauses playback, jumps to the setup's entry or latest known event and draws the same
position box. Advancing or rewinding reveals only the state available at the current candle,
including the historical pullback plan and paper outcome. The latest session
loads automatically on the 46th bar.
* Optional 10–120s auto-poll; one-shot **Refresh now**
* **Telegram alerts for CE/PE triggers**: a server-side scheduler polls the desk during market hours
(default every minute, even with the browser closed) and sends one ticket-style message per new
trigger — entry, stop, target, risk, R:R, plus an OI gate block (PASS/BLOCK with reference strike,
OI difference and minimum threshold). When the gate is unknown the gate block is omitted, leaving
the clean plan ticket. Each message names its Phase-1 track (`Auto` / `Curated`); when both tracks
are enabled the Telegram page decides whether both fire or the preferred track wins. An optional
**early setup alert** can fire when Phase 2 becomes *armed* (breakout + pullback complete) and the
OI gate is improving in the trade direction; the trigger ticket is unchanged. **Live (forming-bar)
alerts** evaluate the still-forming 5-minute bar: a *level reclaimed* watch message goes out within
about a minute of price crossing a Phase-1 level, the ARMED alert appears as soon as the pullback
bar starts forming, and the TRIGGER ticket fires when the wick crosses the pullback high/low while
the candle is still forming, with the entry at that crossing price. Live alerts are labelled as
unconfirmed, and a setup whose price is already far from the trigger is suppressed — see
[Live (forming-bar) alerts](#live-forming-bar-alerts). Toggle live alerts and the poll interval and
send a test message from the strip under the read-only
banner. Open the separate
**✈️ Telegram Alerts** page for message previews, track/side/gate filters, scheduling, dry runs and
today's activity. Setup is in [Telegram alerts](#telegram-alerts) below.
* Starts after the close? The first poll still pulls the current session's intraday candles once, so the
desk shows today's setup instead of the last cached day. Fetched intraday bars are appended to
`data/NIFTY50\_minutes5.csv` (closed bars only, newest values win on a timestamp), so the session
survives a restart and Replay sees the same candles.
* Read-only; no orders

#### Phase-1 level tracks (Auto / Curated)

Phase 1 runs as **two independent tracks** over the same candles:

* **Auto** — the geometric weekly/daily/micro ladder, unchanged.
* **Curated** — a per-session snapshot of the Auto ladder that you can **lock**, re-price, add to
and remove from. Open the editor from the 01 Levels card: *Sync from auto* pulls in new Auto
levels without touching locked/edited ones, and a lock protects a level from edits, sync, resets
and removal — Remove asks you to unlock first. A no-op lock/re-price does not bump the revision,
so it never forces a needless re-simulation. Restore is strict: if the exact Auto level no longer
exists (or another level now sits at that price) it returns an error and keeps the Removed entry
instead of silently restoring a different level.
* **Levels carry across sessions.** A manual row is kept by default, and a row you lock or re-price
is kept too; the pin button on a curated row opts any level in or out, and the add form's *Keep*
checkbox controls a new manual level. When a later session is first seeded, the latest earlier
session's kept rows are merged into its Auto ladder after the same ±10 % band, duplicate-gap and
40-level cap checks a manual add uses. The editor reports `last\_carry` (`source`, `carried` and
the skip counts), and each carried row carries `carried\_from`. *Reset* keeps locked, manual and
explicitly kept rows and re-seeds the Auto rows around them; it cannot be undone by re-pulling
the source. A forced re-seed (`/api/nifty/levels/seed?force=true`) is unchanged: it restores
Auto and keeps only locked rows. Replay uses the same rule with the previous earlier replayed
session as its source, so a historical day can never pull a later session's levels.
* Toggle **AUTO** / **CURATED** in the 01 Levels header (at least one stays on). With both on,
every phase card, paper account, event, setup trace, chart level/marker and Telegram alert is
tagged with its track. Both tracks use the same OI threshold, so the
comparison is like-for-like; each track has its own paper R account. When both tracks trigger on
the same bar, the Telegram page chooses whether to send both, prefer Curated (default) or prefer
Auto.
* Curated edits re-simulate the current session from its open, so the desk shows what the new
ladder would have caught. Closed-bar triggers are never re-sent for old bars, and live preview
alerts only exist while their bar is still forming, so a retroactive signal never becomes a burst
of old alerts.
* **Replay honours both tracks too.** Replay starts on the tracks enabled for the live desk but owns
its toggles (flipping them never rewrites `nifty\_level\_tracks`). Opening the Replay Level Editor
seeds/edits the curated ladder for **that replayed session only**, so experimenting on a historical
day cannot move the live ladder; the level price band is anchored to that session's own close
rather than today's spot.
* The curated snapshot and its revision live in `state/nifty\_levels.json`; the enabled tracks are
`nifty\_level\_tracks` in `state/settings.json`. Zones ribbons draw the primary track (Auto when
enabled); price lines and markers carry both tracks. Replay follows the same rule.

#### Telegram alerts

1. Create a bot with **@BotFather** (`/newbot`) and copy the token.
2. Press **Start** in the new bot, send it any message, then open
`https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `result\[0].message.chat.id`
(negative for groups — add the bot to the group first).
3. Put both values in `.env`:

```ini
   TELEGRAM\_BOT\_TOKEN=123456789:AA...
   TELEGRAM\_CHAT\_ID=987654321
   ```

4. Restart `python app.py`. On the NIFTY Live Desk press **Send test** to confirm delivery.
5. Leave **CE/PE triggers** checked (it is on by default). The scheduler runs inside `python app.py`;
the status pill shows *Armed · every 1m* once the keys are configured (or
*Armed · scheduler off* when `NIFTY\_SCHEDULER=off`).
6. Every new CE/PE `trigger` event of the current session is sent **once**. Re-polls, restarts and the
browser staying closed do not duplicate it. State lives in `state/nifty\_telegram\_state.json`; the
last check time (including quiet checks) is persisted so *last checked* and the external
scheduler's interval guard are accurate.
7. For an external scheduler (Windows Task Scheduler / cron) instead of the in-process thread, start
the app with the in-process scheduler disabled — otherwise both schedulers poll the desk:

```bash
   # PowerShell: $env:NIFTY\_SCHEDULER='off'
   NIFTY\_SCHEDULER=off python app.py
   # elsewhere, every minute during market hours, guarded by the same settings/dedupe
   python -m services.scheduler --once
   ```

The token is never written to state files, logs or API responses. Notifications are deliberately
limited to the **NIFTY Live Desk CE/PE triggers** — watchlist scan alerts are not sent to Telegram.

\---

### ✈️ Telegram Alerts

A dedicated settings page (`/?page=telegram`) for previewing and controlling the NIFTY trigger
notifications. It never shows the bot token or chat id.

* **Delivery status**: bot configured/missing, scheduler running/stopped, market state, last check,
last send, next check. Buttons: connection test, send sample, check now, pause 30m / 1h / rest of
day, resume.
* **What to notify**:

  * Phase-1 tracks: **Auto** / **Curated** (this is the same `nifty\_level\_tracks` setting used by the
desk, so the page warns implicitly by controlling both).
  * Signal side: **CE** / **PE**.
  * OI gate outcome: **PASS** / **BLOCK** / **UNKNOWN** (UNKNOWN = live OI unavailable; the ticket
omits the gate block).
  * If both tracks fire on the same bar: send both / prefer Curated (default) / prefer Auto.
* **When \& how often**: check interval, notification window (default 09:20–15:05 IST), maximum
alerts per day (0 = unlimited), minimum gap between alerts (0 = off), master enable, optional
“Alert only — no auto-order” footer.
* **Message style**: C1 full ticket, C2 compact gate, C3 literal gate line, rendered by the same
formatter the scheduler uses.
* **Early setup alerts**: on by default. When Phase 2 becomes **ARMED** and the OI gate has improved
in the trade direction (the diff is larger than at the breakout and is positive for that side,
even if it has not reached the pass threshold), send an extended armed ticket. It shows breakout,
pullback and trigger levels, put/call OI and gate diff at breakout vs now, the gate transition,
spot distance to trigger, and the track. It has no stop/target plan and does not alter trigger
alerts or consume the trigger daily cap/cooldown. With live alerts enabled the ARMED alert can be
sent from the still-forming pullback bar (footer says `live 10:00–10:05 bar`); the closed-bar alert
remains the confirmation path and never re-sends the same setup.
* **Live (forming-bar) alerts**: see [Live (forming-bar) alerts](#live-forming-bar-alerts). Two
switches: *Live (forming-bar) alerts from the still-forming 5-minute bar* and
*Level-reclaim watch alerts while the bar is still open*.
* **Message preview gallery**: a **Trigger / Early setup** switch. Trigger previews cover three
styles × three scenarios (PE · BLOCK · Curated, CE · PASS · Auto, CE · UNKNOWN · Auto); Early
previews cover PE · ARMED · BLOCK → PASS and CE · ARMED · BLOCK → BLOCK. “Send this sample”
delivers the selected ticket without touching trigger de-dupe state.
* **Ticket layout**: the ARMED, TRIGGER and RECLAIM tickets keep their levels/plan/gate rows in one
aligned monospace block, sent as inline `<code>` rows (one per line) rather than a `<pre>` block —
Telegram paints a `<pre>` block with a **copy** header a bot cannot switch off. Levels inside the
ARMED ticket lead with their 5-minute candle (`Breakout 14:05 · 25,648.00`), OI reads name their
strike, and gate states carry 🟢/🔴 badges. Set `TICKET\_BLOCK\_MODE = "pre"` in
`services/nifty\_notifier.py` to restore a single code block.
* **Today's plan / activity**: triggers, sent, suppressed and failed counts, budget used, and a
recent table with side, track, gate, status and suppression reason (side/gate filter, duplicate,
daily cap, cooldown, first-run seed, stale). **Test rules on latest snapshot** runs a dry run —
it reports what would send or be suppressed without sending anything.
* Settings persist in `state/settings.json`; suppression and activity state lives in
`state/nifty\_telegram\_state.json`; the send log is capped in `state/telegram\_log.json`.
* The NIFTY strip’s **⚙ Advanced** link opens this page.

#### Live (forming-bar) alerts

The desk normally evaluates Phase 2 on **closed** 5-minute bars, which makes every closed-bar alert at
least one bar late. With `nifty\_notify\_live\_enabled` (default on) it also evaluates the
**still-forming** bar and the notifier can alert while that bar is open:

|Message|Fires when|2026-12-03 example|
|-|-|-|
|`👀 NIFTY CE · 25,646.00 RECLAIMED`|the forming bar closes through a Phase-1 level; price is still on the reclaimed side, inside the engine's `max\_break\_dist`, the bar did not open through the level, and live OI is not against the trade|**09:59** (level reclaimed 09:58)|
|`🟡 NIFTY CE · ARMED` (live)|the forming pullback bar satisfies the armed conditions; OI positive and not materially worse than at the breakout; spot within 30 pts of the trigger and above the pullback invalidation|**10:01** (was 10:06:06 — sent 48.7 pts from the trigger, already dead)|
|`🟢/🔴 NIFTY … · TRIGGER` (live)|a wick through the pullback high/low while the forming bar is open|**10:31** for the 10:30 PE trigger (was 10:36:05)|

`nifty\_notify\_reclaim\_enabled` controls the watch message. Live messages are explicitly labelled
`live … bar`, never quote a fake close time, and are de-duplicated against the closed-bar alert for
the same setup. A setup whose spot has already run away (more than 30 pts from the trigger), is
through its invalidation, or already traded the trigger is suppressed (`far\_from\_trigger`,
`invalidated`, `triggered` in the activity table). The full forensic timeline and replay are in
[docs/NIFTY\_LIVE\_INTRABAR\_ALERTS\_PLAN.md](docs/NIFTY_LIVE_INTRABAR_ALERTS_PLAN.md) and
`docs/analysis/`.

!\[NIFTY Live Desk](docs/screenshots/nifty-desk.png)
!\[NIFTY replay](docs/screenshots/nifty-replay-parity-detail.png)
!\[NIFTY area chart](docs/screenshots/nifty-area.png)
!\[NIFTY Daylight atmosphere](docs/screenshots/nifty-daylight.png)

\---

## JSON API

The page is server-rendered, but every interactive action uses a small JSON API. Jobs return an id;
poll `/api/jobs/<id>` for `progress`, `message`, `logs`, `result` and `error`.

|Method|Endpoint|Purpose|
|-|-|-|
|GET|`/api/health`|market/token status|
|GET/POST|`/api/settings`|NIFTY notification interval/basis, master switch and Phase-1 tracks|
|GET|`/api/jobs/<id>`|background-job progress (kept for restored features)|
|GET|`/api/theme`|active theme (preset, atmosphere, tokens, CSS variables)|
|POST|`/api/theme/apply`|apply a named theme/atmosphere|
|GET|`/api/nifty/live`, `/replay/options`, `/replay`|NIFTY desk payloads (`live?tracks=auto,curated` previews tracks; `replay?session=…\&trigger=intrabar\&oi\_threshold=15\&tracks=auto,curated` mirrors the live knobs)|
|GET/POST|`/api/phase2-lab`, `/cases`, `/run`, `/runs/<id>`, `/reviews`, `/export.xlsx`, `/send-test`, `/replay-settings`, `/replay-alert`|controlled cases, paced ARMED/TRIGGER test replay, run history, decisions and Excel log|
|GET/POST|`/api/phase3-lab`, `/cases/<id>`, `/cases`, `/runs`, `/runs/<id>`, `/runs/<id>/prompt`, `/reviews`, `/compare`|frozen Phase-3 strike cases, production-gate reruns, verdicts, copy/paste coding-agent prompts and run comparison|
|GET|`/api/nifty/levels`|Phase-1 Auto/Curated ladders for the level editor (`?session=…\&source=replay` for the Replay Studio)|
|POST|`/api/nifty/levels/seed`, `/lock`, `/update`, `/add`, `/remove`, `/restore`, `/sync`, `/reset`|curated level editing|
|POST|`/api/nifty/reload`|refresh caches and live snapshot|
|GET|`/api/telegram/status`|Telegram config, scheduler state, notifier state, recent sends|
|POST|`/api/telegram/test`|send one test message (ignores the on/off switch)|
|POST|`/api/telegram/check`|run one notifier check now; pass `{"dry\_run": true}` to evaluate rules without sending|
|GET|`/api/telegram/config`|Telegram settings page model: settings, options, status, activity, previews|
|POST|`/api/telegram/config`|validate + save notification rules/tracks|
|GET|`/api/telegram/preview?style=c1`|preview gallery messages for a style (`c1`/`c2`/`c3`); add `kind=early` for armed previews|
|POST|`/api/telegram/sample`|send one `{kind, style, scenario}` sample ticket (not a trigger)|
|POST|`/api/telegram/pause`|pause/resume: `{minutes}`, `{until\_day}`, or `{resume}`|

All responses are JSON-safe (`NaN`/`Infinity` become `null`); errors use `{"ok": false, "error": "..."}`.
Unhandled errors log the traceback server-side and return a fixed message (internal exception text is
never echoed); request bodies larger than 64 KB get a JSON `413`. Routes of the deactivated features
answer the same JSON 404 as an unknown endpoint.

\---

## Chart controls

Every candle chart is TradingView Lightweight Charts with a hand-written overlay layer:

* Range buttons: Today / 2D / 40 / 80 / All on ordinary chart panels
* **≋ VWAP** toggle — session-anchored VWAP on the typical price, automatically on for VWAP-based
setups; EMA 20 / EMA 50 toggles
* Drawing tools: trend line, ray, horizontal line, rectangle, long-position tool (entry → stop →
target with shaded risk/reward boxes and R:R label), short-position tool, eraser, undo, clear
* Drawings persist per symbol/timeframe in `localStorage`
* `Esc` clears the active tool; drag the price/time axes to scale; double-click an axis to reset
* Charts re-read the active atmosphere's colours when you switch Midnight / Cyber / Daylight

The NIFTY desk uses the same engine through an external terminal toolbar, adding:

* **Candles / Hollow / Area Glow** chart styles
* **VWAP / EMA20 / EMA50 / Zones / Vol** overlays (Zones draws shaded Phase-1 level ribbons)
* **Zone Box**, **Long setup** and **Short setup** tools plus undo/clear
* A floating OHLCV HUD, Today / 2D / 4D / 8D / All ranges and click-to-pin option strikes

\---

## NIFTY 3-Phase strategy

The Python port of the Pine v6 indicator lives in `nifty\_three\_phase.py` and is surfaced on the
**NIFTY 50 · Live Desk** page.

|Phase|What it does|Module|
|-|-|-|
|**1 · Levels**|Weekly / daily / micro geometric bisection trees, pivot snapping, confluence merge, exact pins, AUX midpoints|`LadderBuilder`|
|**2 · Pattern**|Green breakout → red pullback that must not **close** below the broken level (a wick may pierce it) → wick through the pullback high (CE); mirror for PE. A close through the level invalidates the setup. Entry is the crossing price, with a fixed **30-point stop** and **45-point target (1.5R)**. `maxWaitTrig=0` = unlimited attempts after the pullback. A confirmed trigger cools **only its own level** for `cooldownBars=5`; other levels keep scanning, and OI-blocked / min-risk-rejected triggers arm no cooldown|`simulate\_patterns`|
|**3 · OI gate**|Manual ladder or two OI values; Put−Call (CE) / Call−Put (PE) threshold at the **nearest strike** from `oi\_strike\_step`; optional PCR filter. `oi\_strike\_band` is deprecated. The [Phase 3 Lab](docs/PHASE3_LAB.md) replays this exact function on captured/synthetic ladders so a reviewer can question the strike choice|`evaluate\_oi\_gate`|

**Replay assumptions**: trigger-price entries (optimistic because the intrabar path is unknown),
fixed 30-point stop and 45-point target, stop-first on same-bar ambiguity, gap fills at the open,
15:15 square-off. Results are **R multiples in NIFTY index points**, not option-premium P\&L.

```bash
python run\_nifty\_backtest.py --days 400
python run\_nifty\_backtest.py --days 400 --grid
python run\_nifty\_research.py --days 400 --walk-forward
python run\_nifty\_scenarios.py --seeds 10 --synth-days 30
python run\_nifty\_backtest.py --synthetic
```

**First-pass baseline (17 Oct 2025 → 20 Nov 2026, 18,776 bars, Phase 3 off):**
190 trades, 39.0% win rate, −3.69R total, −0.019R expectancy, PF 0.966.
The 60/40 split is worse: in-sample **+7.07R**, out-of-sample **−10.76R** (PF 0.767), bootstrap
90% CI **\[−29.89R, +23.05R]**, and 1 point per side of cost turns the sample into **−16.95R**.
Over the full 2.7-year live cache (47,715 bars, 640 sessions): **491 trades, 37.3% win rate,
−43.40R, PF 0.852**.

**Rule update (Nov 2026, amended Dec 2026):** pullback **wick depth is
unrestricted**; the **close** must stay on the broken side of the level. A PE
pullback may wick above the broken level as far as it likes but must not close
above it; the CE mirror must not close below its level. The Phase 2 Lab case #5
(`pe\_reclaim`) review was revised on 2026-12-11: a close back above 100
invalidates the PE idea, so the old 50-point reclaim tolerance is retired.
`maxWaitTrig` now defaults to `0` (unlimited attempts after the pullback until
invalidation/EOD). These baseline numbers were produced before these changes;
rerun the research before comparing new results.

**Fill update (Dec 2026):** after the Phase 2 Lab `ce\_wick`/`pe\_wick` reviews, the Intrabar / Bar
close choice was removed. A wick through the pullback high/low is the trigger, the entry is that
crossing price, and every plan uses a fixed 30-point stop and 45-point target. This changes signals
and fills the baselines above would produce — rerun them before comparing. Phase 2 Lab case #10
(`ce\_exact\_buffer`) confirmed the rule: the CE call is valid as soon as price breaks above the
pullback candle's high, with **no +1 trigger buffer**.

**Invalidation update (Dec 2026; case #5 revision):** before a pullback arms, a
candle that **closes through** the broken level invalidates the setup; the wick
may pierce the level. `pre\_arm\_inval\_buf` is retired as a rule input (kept only
as a deprecated no-op for older saved Lab cases). Case #9 (`ce\_invalidated`) was
re-reviewed on 2026-12-11 and accepted: the idea is invalid at 09:25 because it
closed below 100 (No call; PE mirrored). After a pullback arms, the original
`inval\_buf = 5` still governs pullback-low/high invalidation.

**Session update (Dec 2026):** the Phase 2 Lab case #11 (`ce\_outside\_session`)
review extended the default active session from `0920-1500` to
**`0920-1515`** IST (`trade\_session`), so a 15:05 trigger now produces the call
(the window is `start <= t < end`, so a 15:15 trigger is still excluded; PE
mirrors the same window). The Telegram notification window
(`nifty\_notify\_window\_start` / `\_end`) is a separate delivery setting and is not
changed by this rule.

**Breakout buffer update (Dec 2026):** the Phase 2 Lab case #19
(`1d72a4d759a6`) review removed the default 3-point breakout buffer
(`brk\_buf` 3.0 → **0.0**): a directional close strictly above (CE) / below (PE)
the level now starts the breakout, with no extra buffer. Equality at the level
is still not a breakout (the comparisons stay strict), and `brk\_buf` remains
available for explicit overrides (Lab edge cases 17/18/20/21 already pass `0`).
This changes which candles count as breakouts — rerun the research baselines
before comparing.

**Gap-progress + re-anchor update (Dec 2026, `#ManualReview`):** a fresh setup is now
**refused when the trigger entry has already covered 75% of the gap** from the broken Phase-1
level to the next Phase-1 level in the trade direction (CE: nearest above, PE: nearest below).
`Nifty3PConfig.gap\_progress\_rule` / `gap\_progress\_max` hold the rule; a ladder with no next
level in that direction cannot judge the setup and never blocks it. On a refusal the refused bar
is **re-anchored** (`re\_anchor\_on\_refuse`, design A) to the highest level it freshly closed beyond
(PE: lowest closed below), so the next pullback can start a valid setup on that new level.
Evidence from the 5-min replay (475 measurable trades): 0-25% n=275 +62.30R, 25-50% n=140 +45.36R,
**50-75% n=43 +12.52R (still profitable)**, 75-100% n=11 −6.00R, >100% n=6 −1.00R — refusing only
the >75% tail lifts kept R from **+113.18R to +120.18R**, while a 50% cutoff would also cut the
profitable zone (**+107.66R**), which is why the review chose 75%. Curated 2026-12-11 example: the
12:55 CE (entry 25,864.55 = 100.6% of the 25,776.10 → 25,864.00 gap) is refused, re-anchors to
25,864.00, arms on the 13:00 red candle and triggers at **13:05** (entry 25,877.65, stop 25,847.65,
target 25,922.65 → +1.5R at 14:05); only 1 of 60 refused setups in the replay had a level to
re-anchor on, so most refusals simply remove the trade. This changes signals — rerun the research
baselines before comparing. Source comments carry the `#ManualReview 2026-12-13` tag for future
search, and `tests/test\_nifty\_three\_phase.py` has CE refusal, CE re-anchor and PE re-anchor tests.

**Scenario simulation:** every live regime is negative — worst is **Bear · Low vol** (−15.56R).
OI-gate stress improves the loss only by removing trades. Option P\&L is theta/IV-dominated. Full
tables: [docs/NIFTY\_3PHASE\_SCENARIO\_SIM.md](docs/NIFTY_3PHASE_SCENARIO_SIM.md).

\---

## Upstox API chunk limits

|Unit|Interval|Max per request|
|-|-|-|
|minutes|1–15|1 month|
|minutes|16–300|1 quarter|
|hours|1–5|1 quarter|
|days|1|10 years|
|weeks / months|1|unlimited|

A 0.35s delay is added between requests; on HTTP 429 the fetcher retries once after 2 seconds.

\---

## Running tests

```bash
python -m pytest tests -q
```

The suite is offline (no Upstox token needed). It covers the NIFTY 3-phase engine, OI parsing,
scenarios/research, the desk services, the notifier/Telegram pipeline, the scheduler, the Flask
shell and every active JSON API, state persistence and the active-scope guard
(`tests/test\_active\_scope.py`).

Opt-in read-only live OI smoke test (PowerShell):

```powershell
$env:NIFTY\_OI\_LIVE="1"; python -m pytest tests/test\_nifty\_oi.py -q
```

`pytest.ini` keeps `inactive/` out of collection.

\---

## Configuration

`config.py` is the single place for:

* paths (`data/`, `results/`, `state/`)
* Upstox base URLs and chunk limits
* `COST\_PER\_SIDE = 0.001` (0.1% per side)
* `MAX\_WATCHLIST = 20`, `DEFAULT\_NOTIONAL = 25,000`
* `DEFAULT\_CAPITAL`, `DEFAULT\_QTY`
* request delay/retry/timeout and the IST timezone

NIFTY notification behaviour and the Phase-1 track selection persist in `state/settings.json`;
the level store, setup traces, Telegram de-dupe state and send log are separate files in the
same folder.

Telegram secrets are environment-only (`.env`, never `settings.json`):

```ini
TELEGRAM\_BOT\_TOKEN=      # @BotFather token
TELEGRAM\_CHAT\_ID=        # private chat, group (negative) or channel id
# optional
TELEGRAM\_DASHBOARD\_URL=http://192.168.1.10:5000/?page=nifty
TELEGRAM\_TIMEOUT=10
```

NIFTY notification behaviour persists in `state/settings.json` and is normally edited on the
**Telegram Alerts** page:

|Key|Default|Meaning|
|-|-|-|
|`nifty\_telegram\_enabled`|`true`|master switch|
|`nifty\_level\_tracks`|`\["auto"]`|tracks computed by the desk and notified|
|`nifty\_notify\_sides`|`\["ce","pe"]`|CE/PE filter|
|`nifty\_notify\_gate\_outcomes`|`\["pass","block","unknown"]`|OI-gate filter|
|`nifty\_notify\_duplicate\_mode`|`prefer\_curated`|same-bar Auto/Curated policy|
|`nifty\_notify\_interval\_minutes`|`1`|scheduler check interval|
|`nifty\_notify\_window\_start` / `\_end`|`09:20` / `15:05`|notification window (IST)|
|`nifty\_notify\_max\_per\_day`|`0` (unlimited)|daily send cap|
|`nifty\_notify\_cooldown\_minutes`|`0` (off)|minimum gap between sends|
|`nifty\_notify\_style`|`c1`|ticket style (`c1`/`c2`/`c3`)|
|`nifty\_notify\_include\_footer`|`false`|add “Alert only — no auto-order”|
|`nifty\_notify\_early\_enabled`|`true`|early ARMED setup alerts|
|`nifty\_notify\_live\_enabled`|`true`|forming-bar (live) alerts|
|`nifty\_notify\_reclaim\_enabled`|`true`|level-reclaim watch alerts|
|`nifty\_notify\_paused\_until`|`null`|pause/snooze timestamp|

The in-process scheduler starts with `python app.py`; run only one app instance so two schedulers
cannot race (the notifier also de-duplicates by session + track + side + bar). Send history is capped
in `state/telegram\_log.json`; suppressed triggers are recorded with a reason in
`state/nifty\_telegram\_state.json`.

\---

## Known limitations (active scope)

* **One app instance only**: the scheduler is an in-process thread. Two `python app.py` processes
could each poll the desk (state de-dupe reduces, but does not eliminate, duplicate sends). Use an
external scheduler with `NIFTY\_SCHEDULER=off` if needed.
* **The server must stay running** for notifications; a sleeping machine stops the scheduler.
* **NIFTY alerts have two confirmation levels**: the desk's charts/replay/paper keep using
**closed** 5-minute bars, and the closed-bar alert is the confirmation path. With live alerts on,
a forming-bar reclaim/ARMED/TRIGGER message can arrive about a minute after the price event, but
the forming bar can still close differently — those messages are labelled `live … bar` and are
watch/early warnings, not confirmed signals.
* **Recorded option OI**: while the server runs during market hours with an Upstox token, it saves
one option-chain snapshot per minute for ATM ±3 strikes in `data/nifty\_option\_snapshots.sqlite3`.
The live page can also contribute snapshots. Replay displays those real snapshots beside the chart
and explicitly labels dates or bars without a recording. Earlier dates cannot be backfilled from
Upstox's snapshot endpoint; their option-chain panel stays synthetic. Replay Phase-3 strategy
calculations still use the deterministic synthetic baseline.
* **Entries use the trigger price** and are optimistic: the 5-minute bar path is unknown, so the
paper entry is booked at the pullback high/low crossing rather than the close — treat paper R as
an upper bound.
* **Desk payload cost**: the chart carries \~8 sessions (640 five-minute bars, \~130 KB) and the live
pattern is rebuilt over the full history (\~3.7–5.7 s per track) on each new bar / curated edit, so
the first poll after a restart or a level edit is noticeably slower than a steady-state poll.
* **Telegram staleness window**: an alert is sent while the trigger bar is at most 15 minutes old
(10 on the first run); a trigger older than the window after an outage is dropped, not re-sent.
* **Telegram filters suppress for the session**: a trigger rejected by a track/side/gate filter,
duplicate policy, daily cap or cooldown will not be re-sent if the rule is relaxed later that
session. Use “Test rules on latest snapshot” before changing filters mid-session.
* **Early-alert OI is first-observed**: if the app was not running at the breakout, an exact
breakout-time OI cannot be reconstructed; the closed-bar early alert is skipped unless both
numeric readings exist.
* **Curated levels are per session** and locked levels do not carry to the next day; curated edits
re-simulate Phase-2/3 history from the session open with the current ladder.
* **`GET /api/nifty/live` can write**: it may fetch candles (writing
`data/NIFTY50\_minutes5.csv`), persist setup traces and seed the curated level store.
* **Index OI units**: Upstox OI is divided by 100,000 to get lakh contracts; keep the same unit when
pasting an NSE ladder. The NIFTY 50 index has no traded volume.
* **Holidays are not modelled**; on non-trading days you may see stale data or no candles.
* **Alert-only by design.** No order, portfolio or funds endpoint is called.

\---

## Safety checklist

Before trading any signal:

* \[ ] Backtest on daily data
* \[ ] Backtest on intraday data
* \[ ] Check the max drawdown — can you tolerate it?
* \[ ] Verify a stop-loss is set in the strategy
* \[ ] Review every single alert manually before placing a trade
* \[ ] Paper trade first
* \[ ] Remember that past performance does not predict future results

\---

## Future additions

* Discord notifications behind the same trigger-dedupe contract
* More NIFTY strategy variants behind the same desk/notifier contract
* Restore the equity tooling from `inactive/` when it is needed again

\---

## Deactivated features

The earlier workspaces outside the NIFTY desk and Telegram page were moved to `inactive/` on
2026-12-03: Command Center, Alerts/Chartink, P\&L, Backtest, Trade Journal, API monitor, Strategies
and Theme Studio — plus the shared equity strategy stack.

* Start here: [`inactive/RESTORE.md`](inactive/RESTORE.md) (scope, anchors, dependency graph,
troubleshooting).
* Machine-readable index: `inactive/manifest.json`; helper: `python inactive/restore.py --list`.
* The pre-split README is archived at `inactive/docs/README-original.md`.

\---

## License

This project is for personal educational use. Not financial advice. Trade at your own risk.

