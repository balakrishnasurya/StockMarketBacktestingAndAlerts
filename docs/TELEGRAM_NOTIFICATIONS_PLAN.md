# NIFTY Live Desk → Telegram Trigger Alerts

**Status:** implemented. Scope confirmed with the user:

**Update (2026-12-09):** `nifty_notify_basis` was removed. The notifier always uses
the same wick trigger and fills the trigger price; forming-bar previews are gated by
`nifty_notify_live_enabled` alone. The basis rows below are historical.

- Notify **NEW** triggers only.
- **One message per trigger** (no digest/grouping).
- **Server-side scheduler** included, so alerts do not need the browser open.
- **NIFTY Live Desk CE/PE triggers only** — the watchlist scanner is intentionally *not* wired to
  Telegram.
- A dedicated **Telegram Alerts** page (`/?page=telegram`) previews C1/C2/C3 tickets and controls
  tracks, sides, gate outcomes, scheduling, duplicate policy, caps, pause and dry runs.
- A complementary **ARMED / early setup alert** is implemented separately (on by default); see
  [`NIFTY_EARLY_ARMED_ALERT_PLAN.md`](NIFTY_EARLY_ARMED_ALERT_PLAN.md). Trigger alerts are unchanged.

---

## 1. Trigger model

The NIFTY Live Desk evaluates NIFTY 5-minute candles through the three-phase state machine and
exposes Phase-2 lifecycle events:

| Event kind | Meaning | Notify |
|---|---|---|
| `trigger` (side `CE` / `PE`) | Pullback trigger level was traded through | **Yes — once** |
| `breakout`, `armed`, `wick`, `expired`, `invalidated` | Setup lifecycle, not a trigger | No |
| `gate` | Phase-3 OI gate reading | No |

A trigger is identified by `(session date, side, HH:MM bar label)`. The desk only evaluates closed
bars, so a message can arrive up to one 5-minute bar after the intrabar break.

---

## 2. Architecture

```
python app.py
  └─ scheduler.start()               services/scheduler.py
        every 30 s:
          market open? switch on? keys set? interval elapsed?
              │
              ▼
        nifty_notifier.check()       services/nifty_notifier.py
              │  payload = nifty_desk.live_payload(trigger_basis=setting)
              │  events[kind=trigger, side=CE|PE]  +  traces[item]
              │  state/nifty_telegram_state.json  (session|side|time → seen)
              ▼
        services/telegram.py         POST sendMessage
              │  retries network/5xx/429, no retry on 400/401/403
              ▼
        Telegram chat                state/telegram_log.json (last 200, scrubbed)
```

The browser polls `/api/nifty/live` independently; notifications are **not** attached to the API,
so closing the tab has no effect on the scheduler.

---

## 3. Files

| File | Change |
|---|---|
| `config.py` | `TELEGRAM_*` env constants + `telegram_status()` (configured/missing only) |
| `.env.example` | Telegram variables and optional dashboard URL/timeout |
| `services/telegram.py` | New transport: HTML send, retries, 429/parse fallback, secret scrubbing, capped log, test message |
| `services/nifty_notifier.py` | New trigger extraction, message formatting, per-session dedupe, first-run seeding, status |
| `services/scheduler.py` | New daemon scheduler (`start/stop/tick/status`) + `--once`/`--force` CLI |
| `services/store.py` | `nifty_telegram_enabled`, `nifty_notify_basis`, `nifty_notify_interval_minutes` defaults + validation |
| `app.py` | `/api/telegram/status`, `/api/telegram/test`, `/api/telegram/check`; settings patch; start scheduler under `__main__` (reloader-safe) |
| `templates/partials/nifty.html` | Telegram strip: on/off, basis, interval, send test, status pill |
| `static/dashboard.js` | Strip wiring + status refresh |
| `static/nifty.css` | Strip styles |
| `tests/test_telegram.py` | Transport: success, missing config, 429, 401, network scrub, parse fallback, test message |
| `tests/test_nifty_notifier.py` | Extraction, formatting, one-per-trigger, dedupe, first-run seeding, send retry, real payload contract |
| `tests/test_scheduler.py` | Market/disabled guards, interval, force, status |
| `tests/test_telegram_api.py` | Status/test/check routes, no secret leakage, settings round-trip |
| `tests/conftest.py` | Isolate notifier state and Telegram log per test |

---

## 4. Message — Option C1 ticket (implemented)

```text
🔴 NIFTY PE · TRIGGER
──────────────────
Entry    25,632.10
Stop     25,649.45
Target   25,606.08
Risk     17.35 pts
R:R      1:1.5
──────────────────
OI gate  BLOCK
Strike   25,650
Diff     3.41L  (min 12.00L)
──────────────────
14:25 IST · Curated
```

The plan and gate rows are sent as aligned monospace rows so the columns stay aligned; the
header and footer are normal HTML text. They default to one inline `<code>` line per row, because
Telegram paints a `<pre>` block with its own header bar and a copy button that a bot cannot switch
off; set `TICKET_BLOCK_MODE = "pre"` in `services/nifty_notifier.py` for the old single code block. The plan values come from the track's signal
(`tracks.<variant>.signals`), falling back to the trace's paper levels. The gate block is shown only
for `PASS` / `BLOCK`; `UNKNOWN`, `NOT_REACHED` and a missing ladder hide the whole block. `Strike`
and `Diff` rows are dropped individually if the desk has no value. `TELEGRAM_DASHBOARD_URL` adds an
“Open NIFTY Live Desk” button.

Design alternatives C2 (compact gate) and C3 (literal one-line gate) are documented in
[`TELEGRAM_MESSAGE_OPTIONS.md`](TELEGRAM_MESSAGE_OPTIONS.md); C1 is what the sender uses.

---

## 5. De-duplication rules

State: `state/nifty_telegram_state.json`

```json
{
  "version": 1,
  "sessions": {
    "2026-11-29": {
      "seen": { "2026-11-29|PE|14:25": {"at": "...", "status": "sent", "price": 24746.98} },
      "last_check": "...",
      "last_sent": "..."
    }
  }
}
```

- A key already in `seen` is never sent again — re-polls, scheduler retries and restarts are safe.
- A trigger is marked `sent` **only after** Telegram confirms success; a failed send is retried on
  the next tick.
- **First observation of a session** (fresh state / first enable): triggers older than
  `FIRST_RUN_GRACE_MINUTES = 10` are marked `seeded` silently, so enabling the feature at 13:00 does
  not replay the whole morning. Recent triggers are sent.
- Only the last 10 sessions are kept (`MAX_SESSIONS`), capped at 500 keys per session.
- The key intentionally excludes the trigger basis: if the same bar triggers under both Intrabar and
  Bar close, it is still one event. A different bar under a different basis is a new event.

---

## 6. Settings and environment

`.env` (secrets; never written to state or returned by APIs):

```ini
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
# TELEGRAM_DASHBOARD_URL=http://192.168.1.10:5000/?page=nifty
# TELEGRAM_TIMEOUT=10
```

`state/settings.json` (behaviour):

| Key | Default | Meaning |
|---|---|---|
| `nifty_telegram_enabled` | `true` | Master switch for trigger alerts |
| `nifty_notify_interval_minutes` | `1` | Scheduler check interval (1–30) |
| `nifty_notify_basis` | `intrabar` | Which desk trigger basis to notify (`intrabar`/`close`) |

Status endpoints return only `configured` / `missing` / `enabled` — never the token or chat id.

---

## 7. Scheduler behaviour

- Daemon thread started by `python app.py` (only in the debug-reloader child when `FLASK_DEBUG=1`).
- Tick every 30 s; the notifier is called only when:
  market open (09:15–15:30 IST, Mon–Fri), `nifty_telegram_enabled`, secrets configured, and at
  least `nifty_notify_interval_minutes` since the last check.
- Single-flight tick lock; overlapping browser polls do not consume extra notification checks.
- `python -m services.scheduler --once` runs one guarded tick for an external scheduler;
  `--force` bypasses the market/interval guards for testing.
- `python -m services.telegram --test` is **not** implemented as a CLI; use the UI button or
  `POST /api/telegram/test`.

Operational notes:

- Run **one** app process; two processes mean two schedulers (state de-dupe still prevents most,
  but not all, duplicates).
- The scheduler needs the machine awake and the Flask process running.
- A Telegram outage never blocks the desk: sends are retried and failures land in
  `state/telegram_log.json`.

---

## 8. Tests

```bash
venv\Scripts\python.exe -m pytest -q tests/test_telegram.py tests/test_nifty_notifier.py ^
  tests/test_scheduler.py tests/test_telegram_api.py
venv\Scripts\python.exe -m pytest -q
```

All tests are offline: the Telegram transport is injected, `nifty_desk.live_payload` is either
injected or run against a deterministic synthetic frame, and state is redirected to `tmp_path`.

---

## 9. Deliberately out of scope

- Watchlist scan alerts / `alert_history.json` → Telegram.
- Breakout/armed/wick/expiry/invalidation notifications.
- Digest/grouped messages, message threading, per-chat routing, quiet hours.
- Discord or other channels (the transport interface makes this a small addition).
- Persistent outbox for crash-safe delivery (the state file makes retries idempotent while the
  process runs; a crash between send and state write can rarely duplicate one message).
