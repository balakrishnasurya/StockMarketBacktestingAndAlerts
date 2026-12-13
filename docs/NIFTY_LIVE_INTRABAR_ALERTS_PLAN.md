# Intrabar (Live) Early Alerts — Implemented

**Status:** implemented.

**Update (2026-12-09):** the Intrabar / Bar close selector was removed. Forming-bar
alerts remain a live switch (`nifty_notify_live_enabled`); the trigger is always the
wick through the pullback high/low and the fill is that crossing price. The rest of
this document describes the original design and is retained as history.

The 2026-12-03 CE example exposed how late the "early" ARMED alert really was: the
pullback bottomed at **09:55**, the level was reclaimed at **09:58**, and the alert
arrived at **10:06:06** — after the setup had already failed. This change introduces
an intrabar preview of the Phase-2 state machine so the notifier can alert while the
5-minute bar is still forming instead of after it closes.

The closed-bar pipeline is unchanged (charts, replay, traces, paper trades). The live
preview is an additional, clearly-labelled, unconfirmed view used for notifications.

---

## 1. What happened on 2026-12-03 (1-minute tape)

| Time (IST) | Price action | Engine state |
|---|---|---|
| 09:50–09:55 | pullback bottoms at **25,622.20**; price is still **below** MAN 25,646 | idle |
| **09:58** | first 1-minute close reclaims the level: **25,659.30** (high 25,660.75) | closed-bar breakout only knowable at the 10:00 close |
| 10:00 | 10:00–10:05 bar opens 25,654.75 and collapses to 25,606.85 | closed engine **detects the breakout at 10:00:00**; pullback bar not finished |
| 10:01 | price 25,632, 24 pts below the would-be trigger | intrabar preview would already show **ARMED** |
| 10:05 | 10:00 bar closes 25,611.20 → archived as the pullback bar | closed engine **detects ARMED at 10:05:00** |
| 10:06:06 | alert actually sent | spot 25,607.10, **48.7 pts from trigger** — already dead |

So:

- A 09:55/09:56 alert was not physically possible: at 09:55/09:56 price was
  25,622–25,640, still **below** 25,646. The earliest truthful level alert is
  **09:58**.
- The 10:06 ARMED message was not "five minutes late" for its own definition — the
  desk deliberately waits for the pullback bar to close. It was late relative to the
  trade: by the time it arrived the price was almost through the pullback low.

Reconstruction scripts (kept for reference):

- `docs/analysis/reconstruct_2026_12_03.py` — closed vs intrabar event timing.
- `docs/analysis/replay_live_alerts_2026_12_03.py` — end-to-end replay through the
  real desk preview + notifier over the recorded 1-minute tape.
- `docs/analysis/nifty50_1m_2026-12-03.csv` — the 1-minute tape used by both.

---

## 2. When alerts fire now

One new desk payload section (`payload["preview"]`) evaluates the **still-forming
5-minute bar** by running the same Phase-2 state machine over finished bars + the
partial bar (aggregated from the intraday feed). Only events that belong to that
partial bar are exposed, tagged `forming`.

| Alert | Trigger | Example timing (2026-12-03) |
|---|---|---|
| **Level reclaim** (`👀 … RECLAIMED`) | forming-bar `breakout`/breakdown event; price still on the reclaimed side, inside the engine's `max_break_dist`, and the forming bar did not gap through the level | **09:59** (cross 09:58) |
| **ARMED** (`🟡 … ARMED`, now also live) | forming-bar `armed` event; OI diff positive in the trade direction and not materially worse than the breakout snapshot; spot within 30 pts of the trigger and not through the invalidation | **10:01** (was 10:06) |
| **TRIGGER** (`🟢/🔴 … TRIGGER`) | forming-bar `trigger` event (wick through the trigger level on the Intrabar basis) | **10:31** for the 10:30 PE trigger (was 10:36) |

The closed-bar alerts remain as the fallback/confirmation path and de-duplicate
against the live ones (same trace id for ARMED, same bar time for TRIGGER).

### 2.1 Replay evidence

The replay script drives the real `_build_track_preview` + `nifty_notifier.check`
minute by minute over the recorded tape (OI interpolated between the two real frozen
snapshots: 10:00 diff 2.80L → 10:06 3.22L, then the PE arm 10:21 +6.22L):

```text
09:59  👀 NIFTY CE · 25,646.00 RECLAIMED      live 09:55 bar · BLOCK 2.80L
10:01  🟡 NIFTY CE · ARMED                    live 10:00–10:05 bar · spot 25,632 · 23.8 pts from trigger
10:11  🟡 NIFTY PE · ARMED                    live 10:10–10:15 bar · spot 25,604.60 · 5.2 pts from trigger
10:31  🔴 NIFTY PE · TRIGGER                  live bar · entry 25,596.20
       (PE reclaim at 10:01 was suppressed: oi_against — puts were unwinding)
```

vs. actually sent: CE ARMED 10:06:06, PE ARMED 10:21:04, PE TRIGGER 10:36:05.

---

## 3. Guards (why it does not become noise)

- **Dead setup guard**: an armed alert is suppressed when the live spot is more than
  `EARLY_MAX_TRIGGER_DISTANCE` (30 pts) from the trigger, already beyond the
  pullback-low/high − `inval_buf` invalidation, or already through the trigger
  (the trigger ticket owns it). This directly prevents a repeat of the 10:06 message
  ("48.7 pts from trigger").
- **Forming OI tolerance**: consecutive live polls can move the OI diff by noise, so a
  forming-bar ARMED alert accepts a give-back of up to `EARLY_FORMING_OI_SLACK`
  (1.0 L) versus the breakout snapshot and always requires a positive diff. The
  closed-bar early alert keeps the strict "strictly improving" rule.
- **Reclaim OI direction**: a reclaim alert whose live OI diff is negative for the
  trade direction is suppressed as `oi_against` (the ARMED alert can still fire
  later once the gate improves).
- **Gap-through filter**: a forming bar that *opened* beyond the level (and merely
  closed back through it) is not a reclaim; it is rejected, which removes the
  first-bar-of-day flicker.
- **One watch per level/bar/track**: reclaim dedupe key
  `reclaim|{session}|{variant}|{side}|{bar}|{level}`; ARMED reuses the closed-bar
  `early|…|{trace_id}` key so an intrabar arm can never be re-sent when the bar
  closes; TRIGGER keeps the existing `{session}|{variant}|{side}|{bar}` key.
- **Unconfirmed is labelled**: live alerts say `live HH:MM–HH:MM bar` / `live bar`
  instead of quoting a bar-close time. Near-close alerts can still be contradicted by
  the bar's close; the alert is a watch/early warning, not a confirmed signal.
- Track/side filters, the duplicate policy (prefer Curated default), the notification
  window, master switch, pause and the "no auto-order" footer apply as before.
  Live/reclaim alerts do **not** consume the trigger daily cap/cooldown.

---

## 4. Settings

| Key | Default | Meaning |
|---|---|---|
| `nifty_notify_live_enabled` | `true` | master switch for forming-bar alerts (ARMED/TRIGGER and the preview feed) |
| `nifty_notify_reclaim_enabled` | `true` | level-reclaim watch messages |
| `nifty_notify_early_enabled` | `true` | ARMED (closed and live) alerts |

The Telegram page adds two switches under the early-setup block and a **Reclaim**
count card / activity type. Live alerts only run on the **Intrabar** trigger basis;
with *Bar close* the desk keeps the closed-bar behaviour.

API additions:

- `payload["preview"]` on the live desk payload when `preview=True`
  (`forming`, `engine`, per-track `events`/`phase2`/`phase2_raw`/`signals`/`items`).
- `check()` result adds `live_preview`, `reclaim_candidates`, `reclaim_sent`,
  `reclaim_stale`, `reclaim_would_send`, `reclaim_suppressed`.
- `/api/telegram/config` includes both switches and `live_enabled`/`reclaim_enabled`
  in the notifier status; the activity table labels `reclaim` rows.

---

## 5. Files

| File | Change |
|---|---|
| `services/nifty_desk.py` | forming-bar detection, `_build_track_preview`, `preview` payload, `live_payload(preview=)` |
| `services/nifty_notifier.py` | reclaim extraction/format/processing, live ARMED and TRIGGER extraction, geometry/ OI guards, counters |
| `services/store.py` | `nifty_notify_live_enabled`, `nifty_notify_reclaim_enabled` |
| `services/telegram_service.py` | config keys + validation |
| `templates/partials/telegram.html`, `static/telegram.js`, `static/telegram.css` | switches, Reclaim card, activity type |
| `tests/test_nifty_desk.py` | preview payload tests |
| `tests/test_nifty_notifier.py` | live ARMED/TRIGGER/reclaim tests + guards/dedupe |
| `tests/test_telegram_settings.py` | live-alert settings/UI tests |
| `docs/analysis/*` | 2026-12-03 forensic reconstruction + replay |

---

## 6. Verification

- Full suite: 484 passed, 1 skipped (plus the three pre-existing
  `test_scanner`/`test_multi_strategy` failures unrelated to these changes).
- `docs/analysis/replay_live_alerts_2026_12_03.py` reproduces the timings printed
  in §2.1 over the recorded 1-minute tape.

---

## 7. Limitations / later additions

- **The forming bar can still close differently.** A live ARMED or reclaim alert may
  be contradicted by the bar close. Live alerts are labelled accordingly; the
  closed-bar alert/trigger pipeline remains the confirmation path.
- **OI snapshots are live-only.** The preview captures whatever OI exists at poll
  time; it cannot reconstruct an OI reading from earlier in the forming bar. When the
  breakout snapshot is missing the forming ARMED alert still requires a positive
  diff, but no improvement comparison is possible.
- **Invalidation follow-up is not sent yet.** If a live ARMED alert is followed by a
  close-based invalidation, the user only sees the setup silently fail (the plan's
  "later additions" list still applies).
- **Polling latency**: the scheduler checks about once a minute (or 30 s ticks when a
  5-minute boundary just passed); an intrabar alert therefore lands within roughly a
  minute of the price event. Alert delivery itself depends on Upstox candle/chain
  freshness.
- **Replay is not intrabar**: the replay payloads remain bar-close because historical
  OHLC cannot prove intrabar order.
