# Early Setup (Armed) Alert — Implemented

**Status:** implemented, then extended by
[NIFTY_LIVE_INTRABAR_ALERTS_PLAN.md](NIFTY_LIVE_INTRABAR_ALERTS_PLAN.md).

> **Update:** the ARMED alert can now also be sent from the **still-forming** pullback bar
> (intrabar preview, labelled `live … bar`) instead of only after its 5-minute close. The
> closed-bar alert described below remains as the confirmation path and shares the same de-dupe
> key, so a setup is never announced twice.

Decisions selected:

- Early alerts **on by default**.
- **Extended ticket** format.
- **No stop/target/R:R** in the early alert.
- Show **put/call OI along with the OI difference**.
- Only send when the OI gate is **improving in the trade direction and positive**, even if it has not
  passed yet.
- Same Auto/Curated duplicate policy as trigger alerts.
- Invalidation/expiry follow-up is a later addition.

The existing trigger alert is unchanged. Early alerts are a second, complementary message sent when
Phase 2 becomes **ARMED** (breakout/breakdown + pullback complete, waiting for the trigger).

---

## 1. Alert example

```text
🟡 NIFTY PE · ARMED
──────────────────
Breakout 14:05 · 25,648.00
Pullback 14:20 · 25,640.20
Trigger  14:25 · 25,639.20 ↓
──────────────────
OI @ breakout  BLOCK · diff 3.41L  (min 12.00L)  🔴
  Put 14.79L · Call 18.20L · Strike 25,650
OI now         PASS  · diff 12.80L  (+9.39L)  🟢
  Put 13.30L · Call 26.10L · Strike 25,650
Gate           BLOCK → PASS · improving  🟢
──────────────────
Spot 25,642.10 · 2.9 pts from trigger
14:25 IST · 14:20–14:25 bar · Curated · waiting for trigger
```

The levels, OI and gate rows stay in one aligned monospace block (sent as inline `<code>` rows, so
there is no code-block header or copy button), while the header and the Spot/time lines stay normal
text. Each level leads with the 5-minute candle it belongs to: **Breakout** is the breakout bar,
**Pullback** the armed bar, and **Trigger** the next candle the trigger would confirm on (the armed bar
closes at 14:25). Both OI reads name the **strike** they were taken at, and each gate state carries an
emoji badge at the end of its row — Telegram messages cannot carry text colours or custom fonts, so
🟢/🔴 is the only colour available, and trailing it keeps the columns aligned.

The footer now shows the **bar close / confirmation time** and the bar range. The armed state is only
known after the 5-minute bar closes; the old footer showed the bar start (14:20), which made a normal
post-close alert look several minutes late.

No stop/target/R:R is shown. The trigger alert, when it fires, remains the existing ticket with the
full plan.

---

## 2. When it fires

For a pending armed setup in `payload["traces"]["items"]`:

- `phase2.armed` exists,
- no `phase2.trigger` and no `phase2.end`,
- `phase2.outcome` is pending,
- the breakout OI snapshot and the armed/current OI snapshot both have a numeric `diff`,
- `armed_diff > breakout_diff` (improving),
- `armed_diff > 0` (positive in the trade direction).

The gate may still be **BLOCK** — the alert is about direction/improvement, not a pass verdict.
If either snapshot is missing or the diff is not positive, no early alert is sent. If the setup
triggers before the next poll, the trigger alert handles it and the early alert is skipped.

Age: measured from the armed bar close; a setup older than **15 minutes** is marked stale and not
sent. The earliest possible alert is therefore just after the armed bar's 5-minute close. The
scheduler also forces a check in the first ~35 seconds after each 5-minute boundary, so it does not
have to wait a full normal poll interval for the fresh bar.

Dedupe key:

```text
early|{session}|{variant}|{side}|{trace_id}
```

One early alert per setup. Trigger keys remain unchanged, so a later trigger alert is still sent.

---

## 3. OI capture

- `services/nifty_trace.py` adds `phase3_breakout` and `phase3_armed` snapshots to each live setup
  trace. They include `gate`, `diff`, `strike`, `threshold`, `put_oi`, `call_oi`, `pcr`, `source`
  and `observed_at`.
- The first **usable** live snapshot is frozen in `merge_live_traces`. If the first capture has no
  usable ladder (`source=none`), a later live capture may fill it; a live snapshot is never
  overwritten by a later one.
- The early ticket appends `first seen HH:MM` when the capture was more than five minutes after the
  breakout/armed event time.
- Replay builds do not capture these snapshots.

**Limitation:** Upstox option OI is a snapshot endpoint. The "breakout OI" is the first observed live
reading, not a historical reconstruction. If the app was not running at the breakout, an exact
breakout-time reading is impossible; the early alert is skipped unless both numeric snapshots exist.

---

## 4. Settings and page

- `nifty_notify_early_enabled` — default **true**; persisted in `state/settings.json`.
- Existing master switch, Telegram config, pause, notification window, track/side filters and
  duplicate policy apply.
- Early alerts do **not** consume the trigger daily cap/cooldown and do not update the trigger
  `last_sent` timestamp.
- Settings page (`/?page=telegram`) adds an **Early setup alerts** switch.
- Preview gallery adds a **Trigger / Early setup** switch with:
  - `PE · ARMED · BLOCK → PASS`
  - `CE · ARMED · BLOCK → BLOCK`
- The activity table has a **Type** column and an **Early** count; dry runs include early
  would-send/suppressed rows.
- API:
  - `GET /api/telegram/preview?kind=early`
  - `POST /api/telegram/sample` with `{"kind": "early", "scenario": "pe_armed_improving"}`
  - `GET/POST /api/telegram/config` includes `nifty_notify_early_enabled` and `early_previews`.

---

## 5. Files

| File | Change |
|---|---|
| `services/nifty_trace.py` | breakout/armed gate snapshots, put/call/pcr fields, first-useful freeze |
| `services/nifty_notifier.py` | `extract_early_setups`, `format_early_setup`, early dedupe/filters/activity |
| `services/store.py` | `nifty_notify_early_enabled` default/validation |
| `services/telegram_service.py` | early settings, preview matrix, sample support |
| `services/telegram_preview.py` | early sample payloads/scenarios |
| `templates/partials/telegram.html` | early switch, message-type tabs, early previews, Type column |
| `static/telegram.js` | early preview/save/sample wiring, activity type |
| `static/telegram.css` | five count cards, early block |
| `tests/test_nifty_trace.py` | snapshot capture/freeze tests |
| `tests/test_nifty_notifier.py` | early extraction/format/filters/dedupe/stale/budget tests |
| `tests/test_telegram_settings.py` | early API/preview/sample/page tests |

---

## 6. Verification

- Full suite: **467 passed, 1 skipped**.
- Early preview API and page controls smoke-tested on a live server.
- No real Telegram message was sent during automated verification.

---

## 7. Later additions

- Invalidation/expiry follow-up for an early alert.
- Optional gate-flip update while armed.
- Lead-time statistics (armed → trigger).
- 5-minute OI snapshot history for a closer breakout reading.
- Optional confidence badge.
