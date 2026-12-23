# NSE Strategy Desk — NIFTY 50

A local, read-only NIFTY 50 market research, strategy validation and alerting dashboard.
It combines Upstox market data, a three-phase CE/PE setup engine, historical session replay,
two interactive strategy-review labs, and configurable Telegram alerts in one Flask application.

> [!IMPORTANT]
> **Alert-only and paper simulation.** This application never places, modifies or cancels
> broker orders. Simulated trades and estimated option-premium plans are not actual fills.

![NIFTY 50 Live Desk](docs/screenshots/nifty-desk-audit.png)

## Contents

- [Quick start](#quick-start)
- [UI and workspaces](#ui-and-workspaces)
  - [Navigation and appearance](#navigation-and-appearance)
  - [NIFTY Live Desk](#nifty-live-desk)
  - [Replay Mode Studio](#replay-mode-studio)
  - [Phase 2 Lab](#phase-2-lab)
  - [Phase 3 Lab](#phase-3-lab)
  - [Telegram Alerts](#telegram-alerts)
- [Market data and recorded OI](#market-data-and-recorded-oi)
- [Architecture and project structure](#architecture-and-project-structure)
- [JSON API reference](#json-api-reference)
- [NIFTY 3-Phase strategy](#nifty-3-phase-strategy)
- [Tests and research](#tests-and-research)
- [Configuration and local storage](#configuration-and-local-storage)
- [Known limitations](#known-limitations)
- [Inactive workspaces](#inactive-workspaces)

## Quick start

The dashboard uses Flask, server-rendered Jinja templates, vanilla JavaScript and CSS.
There is no Node.js requirement or frontend build step to run the application.

### 1. Configure market data

Generate a read-only Analytics token from the [Upstox developer apps portal](https://account.upstox.com/developer/apps).
If you have not created an environment file yet, copy the example (do not overwrite
an existing populated file):

```powershell
Copy-Item .env.example .env
```

Edit `.env`:

```ini
UPSTOX_ACCESS_TOKEN=your_token_here
```

The token is stored locally, not in source control. Telegram credentials are optional;
see [Telegram Alerts](#telegram-alerts).

### 2. Install dependencies and launch

Windows PowerShell:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

If PowerShell prevents activation, use `.\venv\Scripts\python.exe` directly for the
install and launch commands.

macOS/Linux:

```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

Open **http://127.0.0.1:5000**. To change the port:

```powershell
$env:PORT = "5055"
python app.py
```

Launching with `python app.py` also starts the in-process notification scheduler
(unless disabled) and separate one-minute option-chain recorder. They can continue
running with the browser closed. Live data needs the Upstox token; the labs and cached
replay remain useful without live connectivity.

## UI and workspaces

### Level DNA Profiler

Open **Level DNA Profiler** in the sidebar to profile 13 color-tagged Nifty levels,
compare 30 placebo prices, benchmark three causal detectors and export the research
package. CLI: `python main.py` (Upstox) or `python main.py --offline` (existing cache).
See [Level DNA usage and timing contracts](docs/LEVEL_DNA.md) for configuration and report definitions.

### Navigation and appearance

Five active workspaces are available in the sidebar. They use hash-based navigation over
a single server-rendered document, with JSON hydration for charts and other controls.
A workspace can also be opened directly using `?page=<workspace-id>`.

| Workspace | Hash route | Purpose |
| --- | --- | --- |
| **Nifty Live Desk** | `#/nifty` | Live market overview, chart, option chain, CE/PE pipeline, level editing, setup traces, paper results and replay. |
| **Level DNA Profiler** | `#/level_dna` | Level fingerprints, placebo comparisons, detector benchmarks, interactive charts and inference reports. |
| **Phase 2 Lab** | `#/phase2_lab` | Controlled candle fixtures, rule-level decisions, review verdicts, source comparisons and fix verification. |
| **Phase 3 Lab** | `#/phase3_lab` | Recorded and practice OI-gate evidence, strike comparison, production-rule reruns and reviews. |
| **Telegram Alerts** | `#/telegram` | Delivery status, filters, option-plan rules, scheduling, message previews, tests and activity. |

- Collapse the sidebar using its edge toggle, footer button or **Ctrl+B**. Hover over
  the collapsed icon rail to peek at the full menu. The preference persists locally.
- On smaller screens, the sidebar becomes a slide-in drawer; cards and workspaces
  stack/wrap and wide tables can scroll.
- The Live Desk header's **Atmosphere** switch applies an application-wide palette:

| Atmosphere | Visual design |
| --- | --- |
| Midnight | Dark navy surfaces and sky-blue accents. |
| Cyber | Dark teal surfaces and cyan accents. |
| Daylight | Light gray/white surfaces and blue accents. |

The selected atmosphere persists in `state/ui_prefs.json`. The terminal design uses
compact cards, status chips, Inter/JetBrains Mono typography and Font Awesome icons.
Fonts and icons load from CDNs. TradingView Lightweight Charts 4.1.3 is vendored locally.

<details>
<summary>Appearance and mobile navigation</summary>

![Daylight atmosphere](docs/screenshots/nifty-daylight.png)

![Mobile layout](docs/screenshots/nifty-mobile.png)

![Mobile navigation drawer](docs/screenshots/nifty-mobile-nav.png)

</details>

The screenshots in this guide are existing repository captures of the layout. The text
below describes the current source, including newer controls that may not appear in those
earlier images.

### NIFTY Live Desk

The primary workspace presents the strategy end to end — from current market conditions
to setup detection, OI validation and paper outcomes — instead of a standalone buy/sell signal.

#### 1. Header and market overview

| Area | Display and controls |
| --- | --- |
| Desk header | Data readiness, atmosphere, **Refresh now**, **Auto-poll**, and 10s / 30s / 60s / 120s intervals (30s initially). |
| Read-only banner | Reminds the viewer that this is an alert/simulation tool. |
| Telegram strip | Master notification switch, 1/2/5/10/15-minute check interval, Send test and **Advanced** link to Telegram settings. |
| Hero ticker | NIFTY spot/change, day range, India VIX, OI PCR and sentiment tag, max pain and current expiry. |
| Feed clocks | Separate candle/OI timestamps and market status, with stale/unavailable feed indicators. |

Fresh same-session option-chain spot can take precedence over the last candle close.
The VIX figure has its own data date. Browser polling and server notification polling are
independent.

#### 2. Interactive five-minute chart

| Control group | Available controls |
| --- | --- |
| Chart types | Candles, Hollow, Area Glow. |
| Overlays | EMA20, EMA50, Zones (Phase-1 ribbons), VWAP and Vol controls. VWAP is disabled when meaningful traded volume is unavailable for the NIFTY index. |
| Drawing toolbar | Select, Trend, H-Line, Zone Box, Long setup, Short setup, Undo and Clear. |
| Position tools | Mark entry/SL/TP with shaded risk/reward areas and R:R; these are annotations, not orders. |
| Visible range | Today, 2D, 4D, 8D, All (the desk carries roughly eight sessions of five-minute data). |
| Navigation | Pan/zoom, scale the axes, Reset view; crosshair OHLCV HUD and accessible text summary of the selected candle. |

Chart drawings persist in browser local storage; replay uses a separate drawing namespace.
Click an option strike in the adjacent chain to pin its price level to the chart.

<details>
<summary>Area Glow chart style</summary>

![Area Glow chart](docs/screenshots/nifty-area.png)

</details>

#### 3. Option chain

The option-chain card displays CALL OI (Δ), CALL LTP, STRIKE, PUT LTP and PUT OI (Δ).
The panel also shows ATM/max-pain markers, expiry, OI/PCR totals and a call-put balance bar.
OI is measured in **lakh contracts**. Data provenance distinguishes live, cached/stale and
synthetic observations. Live Phase 3 will not treat synthetic OI as a real confirmation;
missing, stale or wrong-session OI can result in WAITING/UNKNOWN.

#### 4. Three-phase strategy cards

| Card | What it shows |
| --- | --- |
| **01 Levels** | Nearest support/resistance, level tags, total level count, build information and spot proximity. AUTO/CURATED toggles and the level editor. |
| **02 Pattern Trigger** | Separate CE and PE tiles with breakout, pullback/armed, trigger and lifecycle state. |
| **03 OI Gate Validation** | CE/PE PASS/BLOCK/WAITING, reference strike, OI difference, PCR, current or historical setup scope, and a shared 12L/15L threshold selector (12L default). |

**AUTO** uses the geometric weekly/daily/micro ladder from the strategy engine.
**CURATED** uses your explicitly saved levels, unchanged across sessions. It starts empty
and includes Auto levels only when you import them. Both can be enabled
simultaneously; at least one remains enabled. Events, chart markers, paper accounts and setup
traces identify their track.

#### 5. Phase 1 Level Editor

Open the pencil icon in the 01 Levels card:

- Add your own prices and optional tags, or click **Import** beside an individual Auto
  level. **Import all Auto** appends Auto levels to your draft, skipping duplicates and
  already imported levels. It never moves or replaces your existing prices.
- Re-price, lock/unlock or remove draft levels. Unlock a level before editing or removing it.
- Click **Save levels** to apply the complete ladder to the live Curated strategy and
  persist it in `state/nifty_levels.json`. Until then, both studios use the saved ladder.
  **Discard changes** restores the latest saved version. Background polling preserves drafts.
- Both studios share one saved list. All saved levels, including imported Auto prices,
  remain exactly the same through new
  sessions, refreshes, restarts and Auto rebuilds. Saving an empty ladder keeps it empty.
  There is no live Auto sync, daily reseed or per-level Keep switch.
- A new or repriced level must be within ±10% of current spot. Existing saved prices
  remain valid if spot later moves outside that band. The 40-level cap and 1-point
  duplicate check still apply.
- The upgrade retains manually added, repriced, locked and explicitly kept legacy rows
  from the latest existing session; untouched Auto copies are excluded. Historical session
  ladders remain available. Save once to commit the retained rows to the persistent ladder.
- Saving recalculates the current session's Curated setups. Concurrent changes in another
  tab are detected; discard to reload the latest saved ladder before editing again.

The **Replay Level Editor** uses the same saved Curated ladder as Live Desk, including
when replaying an older session. It offers individual Auto imports, **Import all Auto**,
manual additions, locks, **Save levels** and **Discard changes**. Auto imports use the
selected replay session's Auto ladder. Saving from either editor updates the shared
list and refreshes both strategy views; drafts remain separate until saved. An unsaved
draft in the other editor is preserved and reports a conflict rather than overwriting
newer saved levels. Replay evaluates your current saved levels against historical
candles; these are not reconstructed historical level choices.

Both tracks use the same OI threshold, and their paper accounts remain independent.
Zones draw the primary track (AUTO if enabled); price lines and markers identify both.
The live track selection is also used by the Telegram notifier.

#### 6. Phase Event Log and Paper Simulation

**Phase Event Log** groups events into three collapsed-by-default disclosures (Levels,
Pattern Trigger and OI Gate). Filter by track and choose All / Breakouts / Armed / Triggers /
Gates. Expired and invalidated setups and wick breaches rejected by a filter remain
visible in the lifecycle history.

**Paper Simulation** shows open trade, realized R, closed-trade count, recent trade and
R-multiple equity curve for each enabled track. Open mark-to-market R is not included
in realized R. A position still open at the final bar remains OPEN. These are hypothetical
index-point results, not option-premium profits.

#### 7. Setup Trace Log

One compact, expandable row ties the setup's Phase-1 level to its Phase-2 event sequence,
Phase-3 OI verdict and paper outcome.

![Setup Trace Log](docs/screenshots/setup-trace-log-v2.png)

| Control | Behavior |
| --- | --- |
| Status KPIs | All / Pass / Pending / Expired / Invalid / Unknown / Blocked. |
| Filtering | Hide no-trade, track, side (LONG/CE or SHORT/PE), text search by setup, level or reason. |
| Sorting | Setup, time (IST), key level, R:R and outcome/P&L. |
| Row expansion | Inspect the three phase cells, paper result, lifecycle trace and pending trigger note; expand/collapse all. |
| **View** | Zoom the live chart to the selected setup, annotate entry/SL/TP and show a Chart Synced confirmation. Clear view exits setup focus. |
| **Export CSV** | Export the currently visible setup rows. |

Use **↑ / ↓**, **Enter** and **Esc** to navigate/expand/collapse rows. Auto setups carry
timeframe ladder tags such as WM/WDM; curated setups are identified as CURATED.
The OI verdict is separate from the paper outcome, which can be Phase-2-only when a
historical gate was not applied.

![Chart synchronized from a setup trace](docs/screenshots/setup-trace-log-v2-chart-sync.png)

### Replay Mode Studio

Located beneath the live desk, Replay Studio provides a second, historical desk rather
than simply redrawing a completed chart.

![Replay Studio and strategy cards](docs/screenshots/nifty-replay-parity.png)

1. Select a date and OI source: **Recorded Live**, **Historical Upstox**, or **Synthetic**.
   **Automatic** prefers local recordings, then Upstox history, then clearly labelled synthetic
   data. The scenario picker applies only to Synthetic. Click **Load Replay**.
2. Play/pause, step, reset or scrub five-minute candles at 1×/2×/5× speed. Chart style,
   drawing and overlay controls work independently of the live chart.
3. Review the Phase 1 / 2 / 3 panels below the chart for setup and gate state, and the
   paper accounts for active trades and simulated session P&L.
4. Toggle historical AUTO/CURATED tracks and the 12L/15L gate threshold. Open the
   **Replay Level Editor** to add/lock/re-price/remove/restore/carry/sync/reset curated levels
   for that date. The price band uses the historical session's own spot; carry only flows
   forward from earlier sessions. Replay toggles do not rewrite the live settings.
5. Inspect the replay pipeline, option chain, phase event log, independent paper accounts
   and Replay Setup Trace Log. Filter traces by track, passed/blocked/pending/not-triggered
   result, direction and open/completed/armed/watching/other trade state; export CSV.
   **View setup** pauses replay and focuses the entry or latest visible event on its chart.

Setup state and historical paper decisions advance or rewind with the selected candle.
An unavailable date returns an error instead of substituting a different day.
The payload reports `data_source` (cache or synthetic).

#### Replay OI sources

The chosen OI source drives the option table, Phase-3 gates, setup traces and gate-filtered
paper results together. The source badge always identifies the data actually used.

- **Recorded Live** reads the original local one-minute captures. It never rewrites them.
- **Historical Upstox** downloads one-minute CE/PE candle OI and premiums for the session's
  price range and stores them separately in `data/nifty_historical_options.sqlite3`.
  Expired-contract discovery/history requires Upstox Plus. With standard access, enter an
  active contract's **OI expiry** explicitly to fetch its historical candles through V3.
  Blank expiry uses provider expiry discovery; expiry dates and instrument keys are never guessed.
- **Synthetic** uses the selected scenario and is explicitly simulated, including its gates.

A historical minute is available only after it closes. A completed five-minute replay bar
uses its latest eligible snapshot; later candles/captures and snapshots from other bars are
never borrowed. OI snapshot navigation moves to the corresponding five-minute bar; its table
and gate remain aligned. Missing real OI, including one missing CE/PE leg, stays unavailable
and cannot create a paper fill. Explicit real-source selection never substitutes synthetic OI.
Automatic fallback reports the reason and selected source in the status line.

Historical premiums are one-minute closes, not captured bid/ask quotes. Historical OI changes
compare consecutive minutes; the first observation or a gap has unknown change. Totals/PCR
cover downloaded strikes, and no full-chain max pain, IV or Greeks are invented.
**Refresh historical data** bypasses the candle cache. Cached past sessions remain usable offline;
failed refreshes preserve previously fetched candles and report any remaining gaps.

![Replay setup trace and position detail](docs/screenshots/nifty-replay-parity-detail.png)

### Phase 2 Lab

A controlled workbench for reviewing the CE/PE breakout, pullback and trigger rules.
The case runner calls the production `simulate_patterns()` engine using manual inputs.

![Phase 2 Lab — case playback and before/now review](docs/screenshots/phase2-lab-redesign.png)

#### Case selection, editing and playback

- Search the case picker by title/verdict. Built-in cases cover clean mirrored setups,
  wick-only triggers, pullback invalidation/retest, re-arm, expiry, exact boundaries,
  session restrictions and same-/other-level cooldown. Custom saved cases are included.
- Read the **Tester Q&A** (question, current rule assumption and challenge). The candle
  guide identifies relevant candles by IST start time and focuses one on the chart.
- **Run Code** executes the selected case. **Edit Case** lets you change the title,
  rule area, side, question, manual levels, five-minute OHLC values, Phase-2 settings
  and suggested CE/PE events. Duplicate as new case, Save case, or Save and run.
- Use the chart's play/pause, previous/next controls and scrubber at 6, 12, 20 or 300
  seconds per candle. Inspect the selected candle's CE/PE decisions, measurements
  and exact code condition.

#### Before → Now Comparison & Verdict

Choose a prior baseline run and **Compare Selected** after a rerun. Align the before/now
candle events, signal presence and reviewed expectations. The selected-candle detail card
explains the decision and the Signal Ticket shows the simulated plan.

**Confirm Suggestion**, **Mark Incorrect** and **Add Review Note** open the review
workflow. Save Correct, Wrong (change requested) or Need more data, with reasoning.
Starter suggestions are not reviewed expectations; save your approved exact CE/PE
timeline and signal/no-signal result separately. Reviews stay attached to a run and case
revision rather than being overwritten by a later engine change.

#### Code review and fix verification

| Feature | What it does |
| --- | --- |
| **View Strategy Code** | Line-numbered code drawer, jump to rule section/exact line and full-screen reading. |
| Diff / Side by side / Full source | Inspect baseline vs current source snapshots, files and changed hunks. |
| **Copy Agent Prompt** | Generate a reproducible coding-agent task from the saved verdict, desired behavior, case data, source lines and hashes. |
| Fix status | Not started, Prompt ready, Change detected, Retest passed, Verified fixed, Reopened; correct cases use Reviewed correct / Documentation verified. Verdict is separate from fix status. |
| Review proof | Record reviewer notes, examined hunks/lines, regression results and explicit acknowledgment before verification. |
| Engine status | Warn if the imported strategy differs from the code on disk; restart before relying on a rerun. |
| Strategy-wide Review Coverage | Inspect and mark source lines/conditions reviewed; filter by reviewed/unreviewed/stale. This is human review coverage, not automated test or branch coverage. |
| All Cases & Review Log | Case numbers, rule area, tested code lines, observed outcome, verdict, fix status, Telegram delivery and saved runs. |

Run evidence retains case snapshots, strategy fingerprints, captured source and Git identity
where available. Older runs without a source snapshot are identified as such; source
changes can make verification stale.

**Export Log** downloads an XLSX workbook with Case Log, Code Checks, Bar Events,
Run History, Decisions, Telegram Tests, Source Files, Fix History, Reviewed Expectations
and Coverage Summary. The lab is persisted in `state/phase2_lab.json`.

#### Lab Telegram tests

**Send Test Alert** can send a single simulated trigger ticket. Enable TEST ARMED /
TEST TRIGGER on the Telegram Alerts page to send corresponding TEST messages during Play.
The timeline records simulated bar-close time, actual delivery and message ID; stepping
and scrubbing never send. Repeated arming of the same setup does not repeatedly send
within a playback. Tests are separate from live deduplication/caps and bypass live OI and
spot filters. Five-minute candles cannot establish exact intrabar delivery timing.

See [Phase 2 edge cases](docs/PHASE2_LAB_EDGE_CASES.md),
[fix review](docs/PHASE2_LAB_FIX_REVIEW_PLAN.md),
[case traceability](docs/LAB_CASE_TRACEABILITY.md) and
[fill basis](docs/FILL_BASIS_DECISION.md).

### Phase 3 Lab

An independent evidence workbench for questioning the strike used by the OI gate:
*which strike did the rule use, which inputs were available, and what should its verdict be?*

- Pick a recorded or synthetic practice case. The pinned recorded result preserves the
  original observed gate decision even after the production rule changes.
- Read the tester/strategy dialogue, inspect the five-minute chart with broken-level,
  entry and OI-observation markers, and play/step/scrub the candle sequence.
- A current-rule run loads automatically. Quick facts compare captured and current
  reference strikes, OI difference and PASS/BLOCK or not-reached result.
- **Edit practice rule** enables threshold, strike step/offset, exact strike, CE PCR
  minimum and OI ladder editing for synthetic cases. Blank OI stays missing.
  Saving creates a revision; recorded cases remain frozen.
- Save Correct / Wrong – change requested / Need more data with a reason. **Copy agent
  prompt** uses the saved verdict, ladder, anchor comparison, source hashes and the
  Phase 3 test-case comment convention.
- Expand Run history and comparison to inspect immutable run evidence and choose a
  baseline. A separate explanation panel describes provenance and the production rule.

The recorded December 11 CE example captured a PASS at strike 25,800 (+45.73L at
a 12L threshold), based on the broken level. The reviewed rule targets 25,850 from
the Phase-2 entry; that historical row was not captured, so the new run blocks on
missing evidence. Other cases include a setup where Phase 3 was never reached and a
synthetic example where adjacent strikes produce different results.

The review store is `state/phase3_lab.json`. See
[Phase 3 Lab documentation](docs/PHASE3_LAB.md) and
[API contract](docs/PHASE3_LAB_API.md).

### Telegram Alerts

A dedicated configuration and delivery workspace; rule controls and status panels sit
alongside a ticket preview and today's activity.

#### Connect Telegram

1. Create a bot with **@BotFather** using `/newbot`.
2. Start the bot and send it a message (or add it to your group); read the chat ID from
   `https://api.telegram.org/bot<TOKEN>/getUpdates`, in the message's chat object.
3. Set these values in `.env`, restart the app, and press Send connection test.

```ini
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=your_chat_id
# Optional:
TELEGRAM_DASHBOARD_URL=http://127.0.0.1:5000/?page=nifty
TELEGRAM_TIMEOUT=10
```

The optional dashboard link must be reachable by the recipient; the local server binds
to loopback by default. Credentials are kept out of notification settings/state and the
status API. Do not expose the local app publicly without authentication/access controls.

#### Settings and message UI

| Panel | Controls |
| --- | --- |
| Delivery status | Bot readiness, scheduler and market state, last/next check and last send; connection test, sample, Check now, pause 30m/1h/rest of day or Resume. |
| What to notify | Auto/Curated, CE/PE, PASS/BLOCK/UNKNOWN; same-bar track policy Send both / Prefer Curated / Prefer Auto; 1/2/5/10/15/30-minute checks. |
| **Option plan rules** | Read-only version/config, risk/reward, minimum absolute delta, max extrinsic ratio, spread, quote age and entry buffer. |
| When & how often | IST window, daily cap, minimum gap, master enable, optional no-auto-order footer, early ARMED, forming-bar and reclaim switches. |
| Phase 2 Lab replay tests | Separate TEST ARMED/TEST TRIGGER switches (initially off), recent test delivery history. |
| Message style | C1 Full ticket, C2 Compact gate, C3 Literal gate. Save changes or Reset. |
| Message preview | Trigger vs Early/ARMED, styles and scenario examples. Send this sample uses the real formatter without production trigger dedupe. |
| Today's plan/activity | Trigger/sent/suppressed/failed totals, budget and recent activity with side, track, gate, delivery status and suppression reason. Test rules on latest snapshot performs a dry run without sending. |

Tickets retain aligned plan and OI rows; UNKNOWN gate means the gate block is omitted.
The ticket preview uses the production formatter.

#### Alert lifecycle

| Message | Meaning |
| --- | --- |
| RECLAIMED | Forming-bar watch message on a qualifying level cross, subject to live geometry and OI filters. |
| ARMED | Breakout plus pullback has produced a pending trigger. A legacy improving-OI warning can still occur while blocked. |
| ARMED · OI PASS | A fresh live gate passes for the pending setup. One ticket per setup; no legacy improvement requirement. If a BLOCK warning already went out, a one-time **OI PASS UPDATE** can follow. |
| TRIGGER | Qualifying crossing of pullback high/low; index entry, stop, target, R:R and available OI evidence. |

Forming-bar alerts are explicitly unconfirmed (the candle can close differently).
They are evaluated at the polling cadence; stale, distant, invalidated or already-triggered
setups are suppressed where applicable. The notifier correlates live and confirmed
closed-bar identities, so confirmation is not a duplicate message.

#### Estimated option-contract plans (v1)

For eligible ARMED/TRIGGER setups with a fresh **live PASS**, the strategy produces a
long ITM CE or PE contract plan from the same option-chain expiry. This contract is
separate from the Phase-3 OI reference strike.

| Rule displayed in Telegram settings | Default |
| --- | --- |
| NIFTY risk/reward | 30/45 index points (1.5R) |
| Minimum absolute delta | 0.65 |
| Max extrinsic ratio | 30% |
| Max bid/ask spread | 1 option point |
| Max quote snapshot age | 30 seconds |
| Entry range | Reference entry to reference entry + 3 option points (tick-aware) |

Eligible contracts use a deterministic delta/extrinsic/price score. ARMED projects the
ask to the pending NIFTY trigger using signed delta; TRIGGER uses the observed ask.
Estimated SL/TP convert the 30/45-point distances using absolute delta and contract
tick rounding. The displayed reference R:R and SL/TP stay anchored to the reference
entry rather than the upper end of the Telegram range. Missing/stale/blocked/unsuitable
data produces an unavailable or not-applicable reason, not an invented contract.
Plans are captured on setup traces; current armed plans can refresh.

These are estimates, not orders or actual option fills. See
[option strike selection implementation](docs/NIFTY_OPTION_STRIKE_SELECTION_IMPLEMENTATION.md),
[message options](docs/TELEGRAM_MESSAGE_OPTIONS.md),
[early alerts](docs/NIFTY_EARLY_ARMED_ALERT_PLAN.md) and
[forming-bar alerts](docs/NIFTY_LIVE_INTRABAR_ALERTS_PLAN.md).

## Market data and recorded OI

| Input | Source | Used for |
| --- | --- | --- |
| NIFTY historical/intraday candles | Upstox v3 + local CSV cache | Chart, levels, strategy events, replay and research. |
| Live option chain | Upstox snapshots | OI, PCR, max pain, premium quotes and live option-plan estimates. |
| Recorded Live OI | Local SQLite archive | Replay table, Phase-3 gates, traces and paper results. |
| Historical Upstox OI | Active V3 / expired-option candles + separate SQLite cache | Real OI backfill for unrecorded replay dates. |
| Synthetic OI | Fixed strategy baseline / display scenarios | Reproducible replay when actual OI is absent. |
| Lab inputs | Manual fixtures and frozen recorded evidence | Individual Phase-2 and Phase-3 rule reviews. |

Closed intraday candles are appended to `data/NIFTY50_minutes5.csv`, with the newest
value winning duplicate timestamps. The first poll after the close can refresh the current
session so a restart need not show yesterday's data.

**One-minute option recorder:** `services/nifty_option_recorder.py` runs independently of
Telegram and the browser, attempting a fetch at market minutes when an Upstox token is
available. Fresh live desk chain fetches also contribute to
`data/nifty_option_snapshots.sqlite3` through `services/nifty_option_archive.py`.

SQLite table `snapshots` retains the first genuine capture per `(session, minute, expiry)`,
with capture timestamp and JSON chain payload containing up to seven ATM-adjacent strikes
and chain totals. The API returns `oi_recording.available`, `count`, `message` and
`snapshots` to replay. No external database is required. Missing snapshots cannot be
backfilled retrospectively from the snapshot endpoint; the Historical Upstox source uses
option candles through a separate adapter/cache. Archive failures do not disable the live desk.

## Architecture and project structure

```text
Browser: Jinja shell + JS controllers + CSS + Lightweight Charts
                 | HTTP / JSON / CSV / XLSX
                 v
Flask (app.py)
  |-- NIFTY desk ----- Upstox candles / OI / three-phase engine
  |     |-- Curated levels + setup trace history (JSON)
  |     +-- Recorded minute option snapshots (SQLite)
  |-- Phase 2 Lab ---- production pattern engine + review store
  |-- Phase 3 Lab ---- production OI gate + evidence store
  +-- Telegram ------ notifier / previews / delivery log
        Background threads: alert scheduler + option recorder
```

| Component | Responsibility |
| --- | --- |
| `app.py` | Flask page/API routes, validation and startup. |
| `templates/index.html`, `templates/partials/` | Shell, sidebar and four active workspaces. |
| `static/dashboard.js` | Navigation, live/replay controllers, chart tools and level editing. |
| `static/setup_trace_log.js`, `static/nifty_trace_view.js` | Trace expansion/filtering, synchronization and position detail. |
| `static/phase2_lab.js`, `static/phase3_lab.js`, `static/telegram.js` | Dedicated lab/settings controllers. |
| `static/style.css`, `static/terminal-theme.css`, workspace CSS | Shared terminal design and responsive layouts. |
| `nifty_three_phase.py` | Level ladder, CE/PE state machine, OI gate, option selection/pricing and paper simulation. |
| `nifty_oi.py`, `data_loader.py`, `config.py` | Upstox adapters, caching, retry configuration and IST. |
| `services/nifty_desk.py` | Live/replay orchestration and serialized payloads. |
| `services/nifty_levels.py`, `services/nifty_trace.py` | Curated session ladders, setup trace persistence and captured gate/plan evidence. |
| `services/nifty_option_archive.py`, `services/nifty_option_recorder.py` | SQLite archive and background option capture. |
| `services/phase2_lab.py`, `services/phase3_lab.py` | Controlled cases, runs, reviews and comparisons. |
| `services/nifty_notifier.py`, `services/telegram*.py`, `services/scheduler.py` | Alert rules, formatting, previews, transport and scheduling. |
| `services/store.py`, `services/theme.py`, `services/common.py` | Settings, appearance, time and JSON utilities. |
| `nifty_scenarios.py`, `nifty_research.py`, `run_nifty_*.py` | Backtest, scenario simulation and research CLIs. |
| `tests/`, `docs/` | Automated tests, review documentation and screenshots. |
| `data/`, `state/`, `results/` | Local caches, persistent settings/evidence and generated results. |
| `inactive/` | Archived equity workspaces and restore instructions. |

## JSON API reference

The active routes are summarized below. Suffixes in the operations column are relative to
the listed prefix.

| Method | Endpoint/prefix | Operations |
| --- | --- | --- |
| GET | `/api/health` | Market/token status. |
| GET/POST | `/api/settings` | Read/save notification and track settings. |
| GET | `/api/jobs/<job_id>` | Job status (retained for restored features). |
| GET/POST | `/api/theme`, `/api/theme/apply` | Read/apply atmosphere. |
| GET | `/api/nifty/live` | Live desk data, tracks, traces, threshold and paper state. |
| GET | `/api/nifty/replay/options`, `/api/nifty/replay` | Dates/scenarios, replay payload and OI recording. |
| POST | `/api/nifty/reload` | Refresh caches and live snapshot. |
| GET | `/api/nifty/levels` | Auto/Curated levels; `session` and `source=replay` for historical editor. |
| POST | `/api/nifty/levels/save` | Save the shared ladder atomically from either studio: `items`, `saved_revision`, optional `unlocked_ids`, `source=replay` for replay session Auto/price context; stale revisions return 409. |
| POST | `/api/nifty/levels/*` | Retired immediate-mutation endpoints return 400; use Save levels. |
| GET | `/api/phase2-lab` | Case catalogue. |
| GET | `/api/phase2-lab/*` | `source`, `engine`, `source-snapshots/<sha256>`, `runs/<run_id>`, `runs/<run_id>/compare/<comparison_id>`, `runs/<run_id>/prompt`, `coverage`, `replay-settings`, `export.xlsx`. |
| POST | `/api/phase2-lab/*` | `cases`, `run`, `reviews`, `expectations`, `fix-status`, `coverage/review`, `send-test`, `replay-alert`. |
| GET | `/api/phase3-lab` | Case catalogue. |
| GET | `/api/phase3-lab/*` | `cases/<case_id>`, `runs/<run_id>`, `runs/<run_id>/prompt`, `compare`. |
| POST | `/api/phase3-lab/*` | `cases`, `runs`, `reviews`. |
| GET | `/api/telegram/status`, `/api/telegram/config`, `/api/telegram/preview` | Status, settings and ticket preview. |
| POST | `/api/telegram/config`, `/api/telegram/test`, `/api/telegram/check`, `/api/telegram/sample`, `/api/telegram/pause` | Save, test, check/dry-run, sample, pause/resume. |

Example: select a date in your candle cache:

```text
GET /api/nifty/replay?session=2026-12-11&scenario=mixed&oi_threshold=12&tracks=auto,curated
```

Responses are JSON-safe; non-finite values become null. Errors use `{"ok": false, "error": "..."}`.
Request bodies over 64 KB get a 413. Unknown or deactivated API routes return JSON 404.
Unhandled errors are logged on the server with a generic client response.

## NIFTY 3-Phase strategy

The Python port of the Pine v6 indicator lives in `nifty_three_phase.py` and is surfaced on the
**NIFTY 50 · Live Desk** page.

| Phase | What it does | Module |
| --- | --- | --- |
| **1 · Levels** | Weekly / daily / micro geometric bisection trees, pivot snapping, confluence merge, exact pins, AUX midpoints | `LadderBuilder` |
| **2 · Pattern** | Green breakout → red pullback that must not **close** below the broken level (a wick may pierce it) → wick through the pullback high (CE); mirror for PE. A close through the level invalidates the setup. Entry is the crossing price, with a fixed **30-point stop** and **45-point target (1.5R)**. `max_wait_trig=0` = unlimited attempts after the pullback. A confirmed trigger cools **only its own level** for `cooldown_bars=5`; other levels keep scanning, and OI-blocked / min-risk-rejected triggers arm no cooldown | `simulate_patterns` |
| **3 · OI gate** | Manual ladder or two OI values; Put−Call (CE) / Call−Put (PE) threshold at the **nearest strike to the Phase-2 entry** using `oi_strike_step`; optional PCR filter. `oi_strike_band` is deprecated. The [Phase 3 Lab](docs/PHASE3_LAB.md) replays this exact function on captured/synthetic ladders so a reviewer can question the strike choice | `evaluate_oi_gate` |

**Paper/replay assumptions**: trigger-price entries (optimistic because the intrabar path is unknown),
fixed 30-point stop and 45-point target, stop-first on same-bar ambiguity, gap fills at the open,
15:15 square-off. Results are **R multiples in NIFTY index points**, not option-premium P&L.

```bash
python run_nifty_backtest.py --days 400
python run_nifty_backtest.py --days 400 --grid
python run_nifty_research.py --days 400 --walk-forward
python run_nifty_scenarios.py --seeds 10 --synth-days 30
python run_nifty_backtest.py --synthetic
```

### Historical research and rule revisions

**First-pass baseline (17 Oct 2025 → 20 Nov 2026, 18,776 bars, Phase 3 off):**
190 trades, 39.0% win rate, −3.69R total, −0.019R expectancy, PF 0.966.
The 60/40 split is worse: in-sample **+7.07R**, out-of-sample **−10.76R** (PF 0.767), bootstrap
90% CI **[−29.89R, +23.05R]**, and 1 point per side of cost turns the sample into **−16.95R**.
Over the full 2.7-year live cache (47,715 bars, 640 sessions): **491 trades, 37.3% win rate,
−43.40R, PF 0.852**.

**Pullback rule (Nov 2026, amended Dec 2026):** pullback **wick depth is
unrestricted**; the **close** must stay on the broken side of the level. A PE
pullback may wick above the broken level as far as it likes but must not close
above it; the CE mirror must not close below its level. The Phase 2 Lab case #5
(`pe_reclaim`) review was revised on 2026-12-11: a close back above 100
invalidates the PE idea, so the old 50-point reclaim tolerance is retired.
`maxWaitTrig` now defaults to `0` (unlimited attempts after the pullback until
invalidation/EOD). These baseline numbers were produced before these changes;
rerun the research before comparing new results.

**Fill update (Dec 2026):** after the Phase 2 Lab `ce_wick`/`pe_wick` reviews, the Intrabar / Bar
close choice was removed. A wick through the pullback high/low is the trigger, the entry is that
crossing price, and every plan uses a fixed 30-point stop and 45-point target. This changes signals
and fills the baselines above would produce — rerun them before comparing. Phase 2 Lab case #10
(`ce_exact_buffer`) confirmed the rule: the CE call is valid as soon as price breaks above the
pullback candle's high, with **no +1 trigger buffer**.

**Invalidation update (Dec 2026; case #5 revision):** before a pullback arms, a
candle that **closes through** the broken level invalidates the setup; the wick
may pierce the level. `pre_arm_inval_buf` is retired as a rule input (kept only
as a deprecated no-op for older saved Lab cases). Case #9 (`ce_invalidated`) was
re-reviewed on 2026-12-11 and accepted: the idea is invalid at 09:25 because it
closed below 100 (No call; PE mirrored). After a pullback arms, the original
`inval_buf = 5` still governs pullback-low/high invalidation.

**Session update (Dec 2026):** the Phase 2 Lab case #11 (`ce_outside_session`)
review extended the default active session from `0920-1500` to
**`0920-1515`** IST (`trade_session`), so a 15:05 trigger now produces the call
(the window is `start <= t < end`, so a 15:15 trigger is still excluded; PE
mirrors the same window). The Telegram notification window
(`nifty_notify_window_start` / `_end`) is a separate delivery setting and is not
changed by this rule.

**Breakout buffer update (Dec 2026):** the Phase 2 Lab case #19
(`1d72a4d759a6`) review removed the default 3-point breakout buffer
(`brk_buf` 3.0 → **0.0**): a directional close strictly above (CE) / below (PE)
the level now starts the breakout, with no extra buffer. Equality at the level
is still not a breakout (the comparisons stay strict), and `brk_buf` remains
available for explicit overrides (Lab edge cases 17/18/20/21 already pass `0`).
This changes which candles count as breakouts — rerun the research baselines
before comparing.

**Gap-progress + re-anchor update (Dec 2026, `#ManualReview`):** a fresh setup is now
**refused when the trigger entry has already covered 75% of the gap** from the broken Phase-1
level to the next Phase-1 level in the trade direction (CE: nearest above, PE: nearest below).
`Nifty3PConfig.gap_progress_rule` / `gap_progress_max` hold the rule; a ladder with no next
level in that direction cannot judge the setup and never blocks it. On a refusal the refused bar
is **re-anchored** (`re_anchor_on_refuse`, design A) to the highest level it freshly closed beyond
(PE: lowest closed below), so the next pullback can start a valid setup on that new level.
Evidence from the 5-min replay (475 measurable trades): 0-25% n=275 +62.30R, 25-50% n=140 +45.36R,
**50-75% n=43 +12.52R (still profitable)**, 75-100% n=11 −6.00R, >100% n=6 −1.00R — refusing only
the >=75% tail lifts kept R from **+113.18R to +120.18R**, while a 50% cutoff would also cut the
profitable zone (**+107.66R**), which is why the review chose 75%. Curated 2026-12-11 example: the
12:55 CE (entry 25,864.55 = 100.6% of the 25,776.10 → 25,864.00 gap) is refused, re-anchors to
25,864.00, arms on the 13:00 red candle and triggers at **13:05** (entry 25,877.65, stop 25,847.65,
target 25,922.65 → +1.5R at 14:05); only 1 of 60 refused setups in the replay had a level to
re-anchor on, so most refusals simply remove the trade. This changes signals — rerun the research
baselines before comparing. Source comments carry the `#ManualReview 2026-12-13` tag for future
search, and `tests/test_nifty_three_phase.py` has CE refusal, CE re-anchor and PE re-anchor tests.

**Historical scenario simulation:** every live regime is negative — worst is **Bear · Low vol** (−15.56R).
OI-gate stress improves the loss only by removing trades. Option P&L is theta/IV-dominated. Full
tables: [docs/NIFTY_3PHASE_SCENARIO_SIM.md](docs/NIFTY_3PHASE_SCENARIO_SIM.md).

## Tests and research

### Offline tests

```powershell
python -m pytest tests -q
```

The normal suite uses offline fixtures and mocks: three-phase engine, OI parser, live/replay
desk, option selection/pricing, SQLite archive, level and trace persistence, both labs,
Telegram notifier/transport/scheduler, Flask routes, state and UI markup. The active-scope
guard is `tests/test_active_scope.py`. `pytest.ini` excludes archived tests in `inactive/`.

The standalone JavaScript trace tests can be run with Node.js, if installed:

```powershell
node --test tests/setup_trace_log.test.js tests/nifty_trace_view.test.js
```

Explicit opt-in live OI smoke test (requires Upstox credentials):

```powershell
$env:NIFTY_OI_LIVE = "1"
python -m pytest tests/test_nifty_oi.py -q
Remove-Item Env:NIFTY_OI_LIVE
```

See the [strategy test plan](docs/NIFTY_3PHASE_TESTING_PLAN.md),
[dashboard audit](docs/NIFTY_DASHBOARD_AUDIT.md) and
[December 11 research](analysis/nifty_3phase_2026_12_11/README.md).
Earlier plans, audits, screenshots and research are historical documents; they can describe
superseded behavior. The Labs' human review status is not a claim of full automated test coverage.

## Configuration and local storage

Secrets are kept in `.env`; application behavior is normally edited through the UI.

| Notification setting | Default |
| --- | --- |
| `nifty_telegram_enabled` | true |
| `nifty_level_tracks` | Auto |
| `nifty_notify_sides` | CE + PE |
| `nifty_notify_gate_outcomes` | PASS + BLOCK + UNKNOWN |
| `nifty_notify_duplicate_mode` | `prefer_curated` |
| `nifty_notify_interval_minutes` | 1 minute |
| `nifty_notify_window_start` / `nifty_notify_window_end` | 09:20 / 15:05 IST |
| `nifty_notify_max_per_day` / `nifty_notify_cooldown_minutes` | 0 (unlimited / off) |
| `nifty_notify_style` / `nifty_notify_include_footer` | C1 / false |
| `nifty_notify_early_enabled` / `nifty_notify_live_enabled` / `nifty_notify_reclaim_enabled` | true |
| `nifty_lab_armed_test_enabled` / `nifty_lab_trigger_test_enabled` | false |
| `nifty_notify_paused_until` | null |

| File or storage location | Contents |
| --- | --- |
| `data/NIFTY50_minutes5.csv` | Cached NIFTY five-minute candles. |
| `data/nifty_option_snapshots.sqlite3` | Genuine recorded one-minute option-chain snapshots. |
| `data/nifty_historical_options.sqlite3` | Upstox contract metadata and historical one-minute option candles. |
| `state/settings.json` | Notification preferences and active level tracks. |
| `state/nifty_levels.json` | Shared live/replay Curated ladder, saved revisions, locks and legacy session archives. |
| `state/nifty_setup_traces.json` | Setup histories, observed gates and option plan evidence. |
| `state/phase2_lab.json` | Phase 2 cases, runs, verdicts, source snapshots, expectations, fixes and human review coverage. |
| `state/phase3_lab.json` | Phase 3 cases, recorded evidence, practice revisions, runs and reviews. |
| `state/nifty_telegram_state.json` | Notification identity/deduplication, suppression and check state. |
| `state/telegram_log.json` | Capped Telegram send log. |
| `state/ui_prefs.json` | Global appearance preferences. |
| Browser local storage | Sidebar preference and chart drawings. |
| `results/` | Generated backtest/research results. |

`.env`, `data/`, `state/` and `results/` are Git-ignored. Back up the local data to
preserve the option archive and lab reviews between installations.

### Background tasks

Run a single instance of `python app.py`. The in-process scheduler uses the configured
window and interval plus pause, dedupe, staleness, cap and cooldown guards. Its state
persists even after browser close or a server restart. The option recorder is a separate
thread.

For an external notification scheduler, disable only the internal scheduler:

```powershell
$env:NIFTY_SCHEDULER = "off"
python app.py

# Run separately from Task Scheduler / cron:
python -m services.scheduler --once
```

The scheduler flag does not disable the option recorder. Importing the Flask app without
running its main entry point does not automatically start either background thread.

### Upstox request configuration

`config.py` defines conservative candle fetch chunk limits:

| Candle unit/interval | Maximum request window in the implementation |
| --- | --- |
| Minutes 1–15 | 30 days |
| Minutes over 15 / hours | 89 days |
| Days | 3,650 days |
| Weeks / months | 36,500 days |

The candle loader spaces requests by 0.35 seconds and retries HTTP 429 after a 2-second
delay. Configuration also defines timeout, cache/result/state paths and the Asia/Kolkata
timezone.

## Known limitations

- The current Flask development app binds to loopback. There is no multi-user authentication
  or production deployment configuration in the active app.
- The server and machine must remain running for notification checks and option recording.
  Multiple app processes can race despite local deduplication.
- Holidays are not explicitly modeled; on non-trading days the UI may show stale or
  unavailable data.
- Five-minute OHLC does not establish the precise intrabar sequence. Forming-bar signals
  are unconfirmed and trigger-price paper fills are optimistic; paper R does not represent
  realized option-premium P&L. Delta-based option plans are estimates and do not account
  for all Greek changes, costs or slippage.
- The replay option archive has only captured market minutes and its seven-strike window.
  Missing historical OI is explicitly labeled; replay's strategy gate remains synthetic.
- The notifier does not resend old triggers outside its staleness window (normally 15
  minutes, 10 on first check). Rejected triggers remain suppressed for the session even
  if filters are relaxed later; use the dry run to inspect rules.
- Early-alert breakout OI is first-observed. A missed capture cannot be reconstructed;
  the legacy numeric-improvement path needs both observations.
- Both studios share Curated levels, which persist until explicitly edited and saved. Saving re-simulates the session without recreating historical OI observations.
- Live GET endpoints may write the candle cache, curated ladder, traces and option archive
  even though all broker operations are read-only. Full history rebuilds and curated edits
  can be slower than routine polling.
- NIFTY index candles do not have traded volume. Raw OI is normalized by 100,000 to lakh
  contracts. No order, funds or portfolio endpoint is called.

## Inactive workspaces

The original equity features have been deactivated and retained in `inactive/`:
Command Center, Alerts/Chartink, Today's P&L, Backtest, Trade Journal, API Calls & Data
monitor, Strategies Manager and Theme Studio, plus the shared equity strategy stack.

- [Restore guide](inactive/RESTORE.md): files, anchors, dependencies and checks.
- `inactive/manifest.json`: restoration list; run `python inactive/restore.py --list`.
- [Previous full-scope README](inactive/docs/README-original.md): historical UI/features.

---

For personal educational and research use. This project is not an order-execution system.
