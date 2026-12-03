# Telegram Settings Page — Design & Implementation Plan

**Status:** implemented (v1: page, preview gallery, filters, activity, dry run, pause).
**Goal:** a dedicated Telegram settings page where NIFTY Live Desk notifications are previewed,
configured and planned, instead of the current three controls hidden in the NIFTY strip.

Implementation notes: the page lives at `/?page=telegram`; the API is `/api/telegram/config`,
`/preview`, `/sample` and `/pause`; notification rules live in the extended `nifty_notify_*`
settings; suppression and activity are recorded by `services/nifty_notifier.py`. The shared
`nifty_level_tracks` setting drives both the desk and notifications. A separate early ARMED alert
(triggered before the existing trigger alert) is implemented in
[`NIFTY_EARLY_ARMED_ALERT_PLAN.md`](NIFTY_EARLY_ARMED_ALERT_PLAN.md).

---

## 1. Request recap

Requested:

- A **separate Telegram Settings page**.
- **Preview of various message types** directly on the page.
- Tick-box control for **Auto / Curated / both** notifications.
- More control and planning for notifications.

Current state:

- Settings live in `state/settings.json`: `nifty_telegram_enabled`,
  `nifty_notify_interval_minutes`, `nifty_notify_basis`, plus the desk-level `nifty_level_tracks`.
- The only controls are three compact controls in [`templates/partials/nifty.html`](../templates/partials/nifty.html)
  (on/off, basis, interval) and "Send test".
- Message format is fixed to C1; there is no preview gallery.
- `nifty_notifier` sends every trigger for every enabled desk track; side/gate/track filters do not
  exist. If Auto + Curated are both enabled, the same bar can produce two messages.
- Status/log APIs exist (`/api/telegram/status`, `/test`, `/check`) but no page consumes them.

---

## 2. Review — what I would add to make this genuinely useful

### 2.1 Strong recommendations (include in the first version)

| # | Addition | Why it matters |
|---|---|---|
| 1 | **Track checkboxes: Auto / Curated**, at least one required | Directly requested. Decide whether this also controls the desk computation (see §5.1). |
| 2 | **Side checkboxes: CE / PE** | Lets you follow only calls or only puts. |
| 3 | **Gate outcome checkboxes: PASS / BLOCK / UNKNOWN** | Right now a blocked trigger and a clean trigger look equally urgent. UNKNOWN matters because it means live OI was unavailable. |
| 4 | **Preview gallery with scenarios** — CE PASS, PE BLOCK, gate UNKNOWN, Auto vs Curated — and **style tabs C1 / C2 / C3** | The requested preview; all rendered by the same production formatter. |
| 5 | **"Test rules on latest snapshot" (dry run)** | Answers *"would this trigger have been sent with my current rules?"* without sending anything. This is the most useful planning tool. |
| 6 | **Today's notification plan / activity** — triggers, sent, suppressed and why, plus next check | Makes the settings understandable; currently a filtered trigger silently disappears. |
| 7 | **Pause / snooze** (30m, 1h, rest of day) with resume | There is currently no way to silence alerts without disabling the whole feature. |
| 8 | **Duplicate policy when both tracks fire on the same bar** — send both / prefer Curated / prefer Auto | Prevents the double-message problem before it becomes normal noise. |
| 9 | **Send connection test vs send sample alert** as two separate buttons | Confirms the bot, then shows the real ticket format on the phone. |
| 10 | **Validation + dirty-state save** | At least one track/side/gate must remain selected; bad windows/limits are rejected server-side. |

### 2.2 Recommended, but can be second iteration

- **Session window** (start/end time) so alerts stop at the configured time rather than 15:30.
- **Maximum alerts per day** and **minimum gap between alerts** (semantic spam guard).
- **Message content toggles**: footer, risk row, gate detail rows, track label.
- **Field "why suppressed" reason** in the activity list and dry run.
- **Recent sends with retry/copy** and a link to the raw log.
- **Link from the NIFTY strip** to the new page ("Advanced settings →") so the quick controls remain useful.
- **Masked delivery status** ("chat configured, token present") — never show the token/chat id.

### 2.3 Useful later, not in the first cut

- Additional **message types**: blocked-trigger alert, paper trade hit SL/TP, end-of-day summary,
  scheduler-health alert.
- **Multiple recipients / topics** (per-side, per-track chat routing).
- **Quiet hours** beyond the market session; weekday/holiday scheduling.
- **Settings import/export** and a full notification audit trail.

### 2.4 Keep out of the UI

- Editing `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` in the browser. Keep secrets in `.env`; the page
  shows only `configured` / `missing` and a test button. This avoids state-file and API leakage.

---

## 3. Proposed page

- Nav item: **✈️ Telegram Alerts** (`id: telegram`), after **Nifty Live Desk**.
- URL: `/?page=telegram` (same server-rendered page shell and hash navigation).
- Layout: one main column plus a sticky preview column, with a full-width activity card below.
- Works on mobile: preview stacks under the rules.

### 3.1 Wireframe

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│ ✈️ Telegram Alerts                          [Configured] [Scheduler running] │
│ Preview and control NIFTY Live Desk notifications.                          │
├───────────────────────────────────────────┬──────────────────────────────────┤
│ STATUS                                    │ MESSAGE PREVIEW                  │
│ Bot: configured · Chat: configured        │ Style: [C1 Ticket] [C2] [C3]     │
│ Scheduler: running · Last check 14:31     │ Scenario: [PE·BLOCK] [CE·PASS]   │
│ Last send 14:25 · Next check 14:32        │          [Gate unknown]          │
│ [Send connection test] [Send sample]      │ ┌──────────────────────────────┐ │
│ [Pause 30m] [Pause 1h] [Rest of day]      │ │ ✈️ NSE Strategy Desk    14:25 │ │
│                                           │ │ 🔴 NIFTY PE · TRIGGER        │ │
│ WHAT TO NOTIFY                            │ │ ──────────────────────────   │ │
│ Tracks     [x] Auto   [x] Curated         │ │ Entry    25,632.10           │ │
│ Sides      [x] CE     [x] PE              │ │ Stop     25,649.45           │ │
│ Gate       [x] PASS   [x] BLOCK  [x] UNK  │ │ Target   25,606.08           │ │
│ Basis      [Intrabar ▼]                   │ │ ...                          │ │
│ Duplicates [Prefer Curated ▼]             │ └──────────────────────────────┘ │
│                                           │ Sample data · not a live alert    │
│ WHEN & HOW OFTEN                          │ [Send this sample]               │
│ Check every [1m ▼]                        │                                  │
│ Window [09:20] – [15:05] IST              │                                  │
│ Max/day [10]   Min gap [0] min            │                                  │
│ [x] Enabled                               │                                  │
├───────────────────────────────────────────┴──────────────────────────────────┤
│ TODAY'S PLAN                                                                │
│ Triggers 3 · Sent 1 · Suppressed 2 · Failed 0 · Budget 1/10                │
│ 14:25 PE Curated PASS  sent                                                │
│ 14:10 CE Auto BLOCK    suppressed · gate filter                            │
│ 13:55 CE Curated UNKNOWN suppressed · duplicate (prefer Curated)           │
│ [Dry run latest snapshot]        [Save changes]  [Reset]                   │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 3.2 Cards

1. **Status** — env configured/missing, scheduler running, market open, last check, last send,
   next check, pause state. Buttons: connection test, send sample, pause/resume, check now.
2. **What to notify** — tracks, sides, gate outcomes, trigger basis, duplicate policy.
3. **When & how often** — check interval, session window, max/day, cooldown, master enable.
4. **Message preview** — style selector, scenario selector, chat bubble, "send sample".
5. **Today's plan** — counts, recent activity with suppression reasons, dry-run button.
6. **Save bar** — Save / Reset, dirty indicator; server validation errors inline.

### 3.3 Preview gallery behaviour

- The page loads a **matrix of sample messages**: 3 styles × 3–4 scenarios. Switching tabs is
  instant, no round trip.
- Previews are built by the **production formatter** (`format_trigger`) against deterministic sample
  payloads, so what you see is what Telegram receives.
- Scenarios:
  - `PE · BLOCK · Curated` — the “gate blocked” case, shows the gate rows.
  - `CE · PASS · Auto` — clean pass.
  - `CE · UNKNOWN · Auto` — gate block omitted.
  - `PE · BLOCK · Curated` with no optional plan fields — fallback check.
- The preview is explicitly labelled **sample data**; there is an optional later
  “latest live trigger” preview.
- “Send this sample” sends the selected style/scenario to Telegram. It is logged as
  `kind="sample"` and never touches the trigger de-dupe state.

---

## 4. Settings model

All behaviour stays in `state/settings.json`; secrets stay in `.env`.

| Key | Default | Allowed | Purpose |
|---|---|---|---|
| `nifty_telegram_enabled` | `true` | bool | Master switch |
| `nifty_notify_interval_minutes` | `1` | 1–30 | Scheduler check interval |
| `nifty_notify_basis` | `intrabar` | `intrabar`/`close` | Trigger basis |
| `nifty_notify_sides` | `["ce","pe"]` | subset, non-empty | CE/PE filter |
| `nifty_notify_gate_outcomes` | `["pass","block","unknown"]` | subset, non-empty | Gate filter |
| `nifty_notify_duplicate_mode` | `prefer_curated` (decision) | `all`/`prefer_curated`/`prefer_auto` | Same-bar Auto+Curated policy |
| `nifty_notify_window_start` | `09:20` | HH:MM, in market hours | First allowed check |
| `nifty_notify_window_end` | `15:05` | HH:MM, > start | Last allowed check |
| `nifty_notify_max_per_day` | `0` (unlimited) | 0–50 | Daily cap |
| `nifty_notify_cooldown_minutes` | `0` (off) | 0–60 | Minimum gap between sends |
| `nifty_notify_style` | `c1` | `c1`/`c2`/`c3` | Message ticket style |
| `nifty_notify_include_footer` | `false` | bool | Add `Alert only — no auto-order.` |
| `nifty_notify_paused_until` | `null` | ISO timestamp/null | Snooze/pause |

### 4.1 Track selection decision

Two possible models:

- **A — Shared setting (recommended for v1):** the page checkboxes edit the existing
  `nifty_level_tracks`. The desk computes and displays exactly the tracks that produce notifications.
  No divergence, no extra computations, easiest to reason about.
- **B — Independent `nifty_notify_tracks`:** notifications can use a different subset than the desk.
  The scheduler must call `live_payload(tracks=...)` explicitly, and the page must warn when a
  notification track is not computed/available on the desk (e.g. Curated level store unavailable).
  More control, more failure modes.

Recommendation: **A for v1**; keep B as a follow-up if you genuinely need to view Auto only while
receiving both. The page should explain “these checkboxes also control the NIFTY desk’s Phase-1
tracks”.

### 4.2 Duplicate mode

When both tracks trigger on the same `(session, side, bar)`:

- `all` — two messages (current behaviour).
- `prefer_curated` — send Curated, suppress the Auto duplicate (recommended).
- `prefer_auto` — the reverse.

Merging both into one message is a separate formatter feature and is not in the first cut.

### 4.3 Suppression state

Filtered triggers must not silently disappear. Extend `state/nifty_telegram_state.json` (version 3):

```json
{
  "version": 3,
  "sessions": {
    "2026-12-02": {
      "seen": {
        "2026-12-02|curated|PE|14:25": {
          "at": "2026-12-02T14:31:00+05:30",
          "status": "suppressed",
          "reason": "gate_filter",
          "side": "PE",
          "variant": "curated",
          "gate": "BLOCK",
          "price": 25632.10
        }
      },
      "last_check": "...",
      "last_sent": "..."
    }
  }
}
```

Old entries (version 1/2) are read by parsing the key, so no data migration is required. The
activity card and dry run read these statuses.

Important rule: once a trigger has been evaluated and suppressed, it is **seen** — changing the
filters later must not replay it. The existing `STALE_TRIGGER_MINUTES = 15` remains the backstop for
retroactive re-simulations.

---

## 5. Backend design

### 5.1 Modules

| Module | Responsibility |
|---|---|
| `services/telegram_service.py` (new) | Page/config view model, validation helpers, preview matrix, activity summary, API payloads |
| `services/telegram_preview.py` (new, or inside the above) | Deterministic sample payloads/scenarios for the gallery |
| `services/nifty_notifier.py` | Filter pipeline, `style`/`footer` support, C2/C3 formatters, dry-run, extended status/activity |
| `services/scheduler.py` | Window/pause/track-aware due logic; pass `tracks=` to the desk |
| `services/store.py` | New `DEFAULT_SETTINGS`, validators, normalisation for lists/enums/times |
| `services/telegram.py` | Add sample send/log metadata if needed; no token exposure |
| `app.py` | Nav entry, page context, config/preview/sample/pause routes |
| `templates/partials/telegram.html` (new) | Page markup |
| `templates/index.html` | Include partial + new CSS/JS |
| `static/telegram.css` (new) | Page layout + chat bubble styles |
| `static/telegram.js` (new) | Page init, save, preview tabs, status polling |
| `static/dashboard.js` | Register `pageInit.telegram`; add “Advanced settings” link in NIFTY strip |
| `templates/partials/nifty.html` | Link to the page; keep quick controls |

Keeping the page JS/CSS separate avoids growing `dashboard.js` (already ~5,400 lines) and lets the
feature be tested/reviewed independently.

### 5.2 Notification pipeline (extended `check`)

Order matters:

1. Settings read; master switch, configured, pause check.
2. Scheduler/window check (see §5.3); manual force can bypass market/window for testing.
3. Fetch live payload with the enabled track list (or shared track setting).
4. Extract triggers; add `gate`, `variant`, `side`, `time`, `message` fields to each trigger.
5. Per trigger:
   - existing de-dupe,
   - first-run seeding / stale guard,
   - **track filter**,
   - **side filter**,
   - **gate filter** (`PASS`/`BLOCK`/`UNKNOWN`),
   - **duplicate policy** when both tracks cover the same bar,
   - **window** (check time),
   - **max/day** and **cooldown**,
   - format with the selected style/footer and send.
6. Mark `sent`, `seeded`, `stale` or `suppressed(reason)` in the state.
7. Update counts/status.

Dry run (`check(..., dry_run=True)` or a dedicated method) runs 1–5 and returns
`would_send` / `suppressed` entries without sending or writing state.

### 5.3 Scheduler changes

`_due()` additions:

- paused → `skipped="paused"`
- outside notification window → `skipped="window_closed"`
- settings/track list unchanged otherwise
- `nifty_notifier.check` receives the selected tracks; internally it calls
  `nifty_desk.live_payload(..., tracks=payload_tracks)`.

Keep the existing single-flight tick lock and `NIFTY_SCHEDULER=off` escape hatch.

### 5.4 Status/activity payload

Extend `nifty_notifier.status()` to include:

```json
{
  "session": "2026-12-02",
  "today": {
    "triggers": 3, "sent": 1, "seeded": 0, "stale": 0,
    "suppressed": {"gate_filter": 1, "duplicate": 1},
    "failed": 0
  },
  "events": [
    {"at": "...", "time": "14:25", "side": "PE", "variant": "curated",
     "gate": "PASS", "status": "sent", "reason": null, "price": 25632.1}
  ],
  "budget": {"used": 1, "max": 10}
}
```

Sends stay in `telegram_log.json`; the activity card merges the two by time. Old log rows are fine —
they are labelled by `kind`.

---

## 6. API design

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/telegram/config` | Page bootstrap: settings, options, status, today activity, recent log, preview matrix |
| POST | `/api/telegram/config` | Validate + save a partial settings patch; returns the new config/status |
| GET | `/api/telegram/preview?style=c1` | Preview matrix for the gallery (styles × scenarios) |
| POST | `/api/telegram/sample` | Send one selected sample (`style`, `scenario`); never marked as a trigger |
| POST | `/api/telegram/pause` | `{minutes: 30}` / `{minutes: 60}` / `{until: "day"}` / `{resume: true}` |
| POST | `/api/telegram/check` | Existing; extend with `{force, dry_run}` |
| GET | `/api/telegram/status` | Existing; keep for the NIFTY strip and compatibility |
| POST | `/api/telegram/test` | Existing connection test |

Example config response:

```json
{
  "ok": true,
  "telegram": {"configured": true, "missing": [], "enabled": true},
  "settings": {
    "nifty_telegram_enabled": true,
    "nifty_notify_sides": ["ce", "pe"],
    "nifty_notify_gate_outcomes": ["pass", "block", "unknown"],
    "nifty_notify_duplicate_mode": "prefer_curated",
    "nifty_notify_window_start": "09:20",
    "nifty_notify_window_end": "15:05",
    "nifty_notify_max_per_day": 10,
    "nifty_notify_cooldown_minutes": 0,
    "nifty_notify_style": "c1",
    "nifty_notify_include_footer": false,
    "nifty_notify_paused_until": null
  },
  "options": {
    "styles": [{"id": "c1", "label": "Ticket", "lines": 12},
               {"id": "c2", "label": "Compact gate"},
               {"id": "c3", "label": "Literal gate line"}],
    "scenarios": [{"id": "pe_block_curated", "label": "PE · BLOCK · Curated"},
                  {"id": "ce_pass_auto", "label": "CE · PASS · Auto"},
                  {"id": "ce_unknown_auto", "label": "CE · UNKNOWN · Auto"}],
    "tracks": [{"id": "auto", "label": "Auto", "desk_enabled": true},
               {"id": "curated", "label": "Curated", "desk_enabled": false}]
  },
  "status": {"scheduler": {...}, "market_open": true, "paused": false},
  "today": {...},
  "previews": [{"style": "c1", "scenario": "pe_block_curated",
                "label": "PE · BLOCK · Curated", "html": "🔴 ..."}],
  "recent": [...]
}
```

Validation errors return `400 {"ok": false, "error": "..."}` with one clear message
(e.g. `"Choose at least one notification track."`). Never include the token or chat id.

---

## 7. Frontend plan

- **Page init** (`static/telegram.js`): fetch `/api/telegram/config`, hydrate controls, render
  preview gallery and activity; bind save/reset, pause, test, sample, dry-run.
- **Save** explicit button with dirty indicator; preview state and unsaved controls are clearly
  distinguished. Server is the source of truth; reload config after save.
- **Preview tabs** are local; switching style/scenario does not call the server once the matrix is
  loaded. A “refresh preview” button applies a footer/settings change after save.
- **Chat bubble** uses theme CSS variables; `<pre>` content in the message scrolls horizontally on
  narrow phones instead of wrapping.
- **Polling** every 30 s while the page is active for scheduler/status/activity; stop when leaving.
- **Keyboard/a11y**: real checkboxes, labelled inputs, focus states, no `innerHTML` from user data
  (only server-generated preview HTML is inserted).
- **Entry points**: sidebar nav item, link from the NIFTY Telegram strip
  (`Advanced settings →`).

---

## 8. Implementation phases

### Phase 1 — settings and notification engine (backend)

- [ ] Add new keys/defaults/validators to `services/store.py`.
- [ ] Add `style`/`footer` parameters and C2/C3 formatters to `nifty_notifier`.
- [ ] Add trigger `gate`/variant metadata and the filter pipeline.
- [ ] Extend the de-dupe state with suppression reasons (version 3, backwards compatible).
- [ ] Extend `status()` with today counts/activity/budget.
- [ ] Add `dry_run` support.
- [ ] Update scheduler due logic (pause/window/tracks).
- [ ] Add preview sample payload/scenario builder.
- [ ] Unit tests for settings, filters, formatters, status, scheduler.

**Estimate:** ~1–1.5 days.

### Phase 2 — page, config API and preview gallery

- [ ] `services/telegram_service.py` view model + config/preview/sample/pause logic.
- [ ] `app.py`: nav item, `telegram_ctx`, config/preview/sample/pause routes.
- [ ] `templates/partials/telegram.html` + include in `index.html`.
- [ ] `static/telegram.css`, `static/telegram.js`; `pageInit.telegram`.
- [ ] Save/validation UI, status card, controls, preview tabs, activity card.
- [ ] NIFTY strip link; README/docs.
- [ ] API and page-render tests; update `tests/test_app.py` PAGES.

**Estimate:** ~1–1.5 days.

### Phase 3 — planning extras

- [ ] Pause/snooze presets + resume UI.
- [ ] Max/day and cooldown UI/status; duplicate-mode UI.
- [ ] Dry-run latest snapshot button + results table.
- [ ] Message field toggles (footer, risk, gate details, track) with live preview.
- [ ] Link/navigation polish and mobile QA.

**Estimate:** ~0.5–1 day.

### Phase 4 — future

- Extra message types (blocked-trigger, paper outcome, daily summary), per-chat routing, history
  export/retry, live-trigger preview.

---

## 9. Test plan

| Area | Cases |
|---|---|
| `store` | defaults, validation for tracks/sides/gate/duplicate/window/max/cooldown/pause, invalid values rejected |
| notifier filters | track/side/gate/window/duplicate/cap/cooldown suppression recorded with reasons; no sends |
| notifier happy path | C1/C2/C3 formatting, footer, PASS/BLOCK/UNKNOWN gate blocks, plan fallback |
| state | version-2 file upgrade, suppressed entries, dedupe not broken, write rate limit |
| dry run | returns would-send/suppressed without state or sends |
| scheduler | paused/window skipped; tracks passed to payload; interval unchanged |
| preview | every style × scenario renders, escapes HTML, matches production formatter |
| API | config GET/POST validation, preview, sample (mocked transport), pause/resume, no secrets |
| page | `/?page=telegram` renders active, nav item exists, controls present, PAGES updated |
| regression | full suite (currently 434 passed, 1 skipped) |

All tests offline: fake transport, injected payloads, `tmp_path` state.

---

## 10. Migration and rollout

- New settings have safe defaults; an existing `settings.json` is merged and normalised on read.
- If track selection is shared (recommended), existing `nifty_level_tracks` keeps working; no
  migration.
- State schema version 3 is backward compatible; old `seen` keys still de-dupe.
- Existing NIFTY strip toggles continue to work via `/api/settings`; the new page adds advanced
  controls and links from the strip.
- Rollout: deploy, open `/?page=telegram`, review default rules, send connection test, send sample,
  run dry-run on the latest snapshot, then enable.

---

## 11. Risks / edge cases

| Risk | Handling |
|---|---|
| Filtered triggers replayed after a settings change | Mark suppressed in `seen`; stale guard remains |
| Curated selected but unavailable | Validate/warn; shared-track mode avoids divergence |
| User expects messages for both tracks but sees only one | Duplicate policy + activity reason make it explicit |
| Preview differs from live message | Same formatter; preview labelled sample |
| State write volume from activity fields | Keep the existing 60 s rate limit; bounded `seen` per session |
| Scheduler paused but manual check still sends | Manual check defaults to respecting pause; explicit `force` bypass |
| Secrets exposed on page | Env-only; page shows configured/missing only |
| Too many controls | Progressive disclosure: core rules visible, limits under “Advanced” |
| Two app processes | Existing warning; no change |

---

## 12. Acceptance criteria

1. A separate **Telegram Alerts** page exists in the nav and loads at `/?page=telegram`.
2. The page shows connection/scheduler status, last check/send, pause state, and today's counts.
3. Track checkboxes (Auto/Curated), side checkboxes (CE/PE), gate checkboxes (PASS/BLOCK/UNKNOWN),
   basis, duplicate policy, interval, window, max/day and cooldown are configurable and persisted.
4. At least one track/side/gate must remain selected; invalid input is rejected with a clear message.
5. The preview gallery shows C1/C2/C3 messages for CE PASS, PE BLOCK and gate-UNKNOWN scenarios using
   the production formatter.
6. “Send connection test” and “Send sample alert” both work and are distinguishable.
7. “Test rules on latest snapshot” reports would-send/suppressed with reasons and sends nothing.
8. Suppressed triggers appear in today's activity with a reason; changing filters later does not
   replay them.
9. The scheduler respects pause and the notification window; notifications work with the browser
   closed.
10. The page never displays the bot token or chat id.
11. All existing tests still pass; new tests cover the settings, filters, preview, API and page.

---

## 13. Decisions needed before implementation

1. **Track model:** shared `nifty_level_tracks` (recommended, one setting for desk + notifications) or
   independent `nifty_notify_tracks`?
2. **Duplicate policy default:** send both / prefer Curated (recommended) / prefer Auto.
3. **Session window default:** preserve current market hours `09:15–15:30` or use `09:20–15:05`
   (recommended; avoids the opening auction noise and the last stale bar)?
4. **First version scope:** is Phase 1 + Phase 2 enough, or should Phase 3 items
   (max/day, cooldown, pause/snooze, dry-run) ship together?
5. **Style default:** C1 (recommended).
6. **Gate UNKNOWN default:** notify or suppress when live OI is unavailable? (recommended: notify,
   since it is still a valid Phase-2 trigger and the message omits the gate block).
7. **Footer:** include `Alert only — no auto-order.` on every message? (recommended: optional toggle,
   off by default to match C1.)
8. **Page placement/name:** “Telegram Alerts” after NIFTY Live Desk (recommended).

Once these are confirmed, implementation can start with Phase 1; Phase 2 can proceed in parallel
once the settings/API shapes are fixed.
