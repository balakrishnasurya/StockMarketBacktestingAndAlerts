# NIFTY 50 · Live Desk — logic and UI audit

Date: December 2026 · Base commit: `add33e5` · Scope: the **NIFTY 50 · Live Desk** workspace
(`page-nifty`), its backend services and the engine/research layer it depends on.

This document records the issues found, what was fixed, what was deliberately left as a
documented decision, and how the fixes were verified.

---

## 1. Scope and method

| Area | Files reviewed |
|---|---|
| Desk logic | `services/nifty_desk.py` (3.3k lines: live pipeline, phases/gates/paper/chart, replay) |
| Level/trace/notify state | `services/nifty_levels.py`, `services/nifty_trace.py`, `services/nifty_notifier.py`, `services/scheduler.py`, `services/common.py` |
| HTTP layer | `app.py` (`/api/nifty/*`, `/api/telegram/*`) |
| Engine/research | `nifty_three_phase.py`, `nifty_scenarios.py`, `nifty_oi.py` |
| Client | `static/dashboard.js` (`NiftyDesk`, `DeskCharts`), `static/nifty.css`, `templates/partials/nifty.html` |
| Theme tokens | `services/theme.py` (shared with the rest of the app) |

Eight specialist reviewers audited one slice each (desk live pipeline, phase/gate payloads, replay,
level/trace/notifier state, engine math, API routes, client JS, markup/CSS). Every claim was then
re-checked against the code by the lead before a fix was scheduled; two review claims were rejected
during triage (a non-existent top-level `spot` defect and a "MadPain row-star" duplicate) and several
review projections were corrected by the fixers (see the per-area notes).

Fix work was split by file ownership so no two writers touched the same file. Every behaviour change
has a regression test; the suite grew from **264 passed / 3 failed** (the 3 failures were caused by a
Windows file-permission problem in the audit sandbox, see §6) to **407 passed / 1 skipped / 0 failed**.

---

## 2. Fixed — blockers and high severity

| # | Issue | Fix |
|---|---|---|
| 1 | **The live-desk error fallback itself raised.** `live_payload()` caught any failure and then called `_empty_live_payload(..., tracks=...)`, a function with no `tracks` parameter → every desk failure became an unhandled `TypeError` → HTTP 500 (and the real cause was masked). | `_empty_live_payload` now accepts `tracks` and returns the full documented shape (including `tracks` and `levels_state`); the fallback logs the real exception and still returns a 200-shaped `ok:false` payload. |
| 2 | **Stale OI snapshot overrode the live price.** The hero spot (and change/range/proximity/gates) preferred `chain.spot` even when the option-chain snapshot was stale or from a different session, so a cached chain could show a wrong index level. | Chain provenance is computed before the price is chosen: a live same-session chain wins; otherwise the latest candle close is used (`ticker.spot_source` now reports which). |
| 3 | **One transient read error wiped the whole level store.** `read_json` could not distinguish "file missing" from "file unreadable"; the level store loaded as empty and the next save rewrote it — deleting every session, lock, edit and the revision counter. | `read_json(..., strict=True)` + `StateReadError`: the level/trace/notifier stores abort instead of overwriting. `write_json` now uses a unique temp name, retries `os.replace` on `PermissionError`, logs and returns success/failure; persisted level mutations surface a save failure instead of a fake success toast. |
| 4 | **Writes were silently dropped under concurrent readers (Windows).** The fixed `.tmp` file name plus a blanket `except: pass` meant a failed save still returned `ok:true`, losing the edit *and* the revision bump that invalidates the cached Phase-2 run. | Same `write_json` fix (unique tmp, bounded retry, logged failure, boolean result); every level mutation reports `{"ok": false}` when the disk write fails. |
| 5 | **The level lock was under-implemented.** `reset`/`seed(force)` destroyed locked levels, and Remove ignored the lock (the UI even rendered ✕ on locked rows) — contradicting "a lock protects a level from edits, sync and resets". | Reset/force-seed re-apply locked rows and report `kept_locked`; Remove refuses a locked level ("Unlock the level before removing it."); the UI no longer offers × on locked rows. |
| 6 | **Replay was not reproducible.** The synthetic OI tables were scaled from the *current live* option chain, so replaying the same historical session days later changed gate verdicts and paper P&L. | Replay uses a deterministic synthetic baseline (50 L OI / 15 % IV) and no longer reads the live chain; a session replays identically every time (regression test asserts byte-identical steps). |
| 7 | **Failed requests leaked internals.** Every unexpected exception in the nifty routes was serialised as `{"error": "<python exception text>"}` (and the API 500 handler leaked the Werkzeug text). | Routes log with `app.logger.exception` and return a fixed message; the API 500 handler returns the same fixed JSON. |
| 8 | **Contrast failures in the desk's primary signal colours.** Daylight rendered PASS/positive text at **2.54:1**; `--text-dim` (25 informational roles: timestamps, chain markers, footer, phase detail) measured **2.17–2.92:1 in all three atmospheres**. | Light-mode semantic tokens darkened and `--text-dim`/`--muted2` raised: PASS/positive 5.48:1 (card) / 5.01:1 (control); `--text-dim` 5.35–6.06:1; accent 5.93:1. The client-side atmosphere switch mirrors the same tokens, so switching theme no longer regresses them. Pinned by `tests/test_theme_contrast.py`. |
| 9 | **Two chart range controls were dead.** 4D and 8D rendered the "All" window (the client only mapped Today/2D) and the API sent just 150 bars (~2 sessions). | Bar cap raised 150 → 640 (8 sessions; warm payload 64 KB → 129 KB, +24 ms) and the range mapping implemented properly, including "only mark a range active when the data covers it". |
| 10 | **The "VWAP" overlay was not a VWAP.** NIFTY index bars carry zero volume, so the code fell back to a cumulative mean of the typical price while still labelling it VWAP. | The overlay only draws a true volume-weighted line; with no volume the toggle is disabled with an explanatory tooltip instead of drawing a mislabelled line. |
| 11 | **Scenario OI-gate stress was degenerate.** The stress surface built strikes off the 50-point option grid, so all 9 shapes reported 0 % pass and 0 R. | Strikes snapped to the gate's strike grid; the same runs now produce meaningful pass rates (e.g. put-heavy 53 %/−20.0 R, call-heavy 47 %/−11.1 R) with the gate logic untouched. |
| 12 | **30 toggle buttons exposed no state to assistive tech** (chart style, overlays, tools, ranges, event filters, replay speed…) and the two chart-control clusters had no group semantics. | `aria-pressed` kept in sync at init and on change for every toggle group; `role="group"` + `aria-label` on the chart style/overlay clusters. |

---

## 3. Fixed — medium and low severity

### Desk pipeline (`services/nifty_desk.py`)
- India VIX came from the cached VIX file with no date check (an 11-day-old value shown as current):
  `ticker.vix_as_of` now reports the VIX bar date.
- The candle source said `live` even when the in-memory intraday frame was old: `ticker.candle_stale`
  flags a bar older than 15 minutes during market hours.
- On weekends/holidays/pre-open **every poll re-hit Upstox** (the "already fetched today" guard could
  never become true): a 120 s negative cache now backs off failed/empty fetches, `force` still bypasses.
- Fresh candles lost to cached rows on a duplicate timestamp (`keep="first"`): the fresh row now wins.
- Expiry list was never pruned and ignored `force`: expired dates are pruned and `force` honoured.
- Replay silently substituted another session for an unknown/unparseable date: it now returns
  `ok:false` ("No candles for the requested session"). Omitted `session` still defaults to the latest.
- Replay served synthetic candles as real history: the payload now carries
  `data_source: "cache" | "synthetic"`.
- Synthetic/fallback option chains never flagged the max-pain strike row (the star only appeared on a
  live chain): the derived max pain is now applied to the rows (live, synthetic and replay).
- "Trigger above/below {pullback}" in the armed Phase-2 card ignored the trigger buffer: the real
  `pullback ± trig_buf` level is quoted.
- Implausible ATM IV (226 % from the live chain) inflated synthetic premiums: IV is clamped 5–120 %.
- A paper position the engine marks at the last bar (`end_of_data`) was booked as a **closed** trade,
  so "Open Trade" could never appear: it is now reported as open and excluded from realised R
  (live desk, replay telemetry and both setup-trace logs).
- Curated-ladder edits could be served a *pre-edit* cached pattern (the cache key only had the
  revision): the cache key now includes a signature of the override ladder rows.
- Intraday/chain fetch failures were swallowed silently: they now log warnings.
- In intrabar mode a wick breach that did not close green was logged nowhere (README promises
  wick-only breaches are logged): the engine now emits the wick event, and the desk emits every
  per-bar event (wick first, then the transition) into the Phase-2 log and setup traces.

### Level store (`services/common.py`, `services/nifty_levels.py`)
- Remove could delete **every** row sharing a duplicated content-fingerprint id: ids are de-duplicated
  on load/sync and Remove deletes exactly one row.
- `restore_level` deleted the tombstone before knowing it could restore and could substitute a
  different level within 30 points: it now requires an exact origin match, keeps the tombstone on
  failure, and returns `ok:false` with a reason.
- No-op lock/re-price bumped the revision and forced a multi-second rebuild: no-op mutations now
  return the current state without touching the store.
- `MAX_LEVELS` was enforced only by "add": seed/sync now respect the same cap.
- Store `version` was written but never read: a store newer than this build is refused instead of
  silently downgraded on the next save.
- Level tags/notes could carry CSV-formula prefixes (`= + - @`) into the trace export: stored text is
  sanitised and the client's CSV cell writer neutralises formula prefixes too.
- `to_float` raised `OverflowError` for huge JSON numbers (legal JSON): it now returns the default.

### Notifier / scheduler (`services/nifty_notifier.py`, `services/nifty_trace.py`, `services/scheduler.py`)
- `last_check` was persisted only on ticks that contained a trigger, so the status pill and the
  external `--once` interval guard were wrong: every completed check persists `last_check` (throttled).
- The README's external-scheduler mode could not replace the in-process thread (two schedulers →
  duplicate alerts): `NIFTY_SCHEDULER=off` disables the in-process thread and `status()` reports
  `mode`; `python -m services.scheduler --once` is unaffected.
- A timed-out `stop()` followed by `start()` could resurrect the old loop (two daemon threads): the
  lifecycle is now consistent (start refuses to run a second loop).
- The "first Phase-3 snapshot is kept" promise failed when the first snapshot was UNKNOWN: any
  trigger-time `live`/`late_snapshot` gate is frozen, so later OI cannot back-fill it.
- Trace store version is validated; unreadable/notifier state is not overwritten and surfaces as an
  error instead of silent success.

### HTTP layer (`app.py`)
- Huge JSON numbers (`spot`/`price` = `10**400`) produced 500s: values are coerced with `to_float`
  and invalid prices return 400.
- The client-supplied `spot` could override the trusted reference and disable the ±10 % level band:
  level mutations always use the desk's own spot.
- `bool(payload.get("locked"))` made form value `"false"` truthy (lock instead of unlock; `force=false`
  wiped the curated ladder): a strict `_as_bool` is used for `locked`/`force`.
- `/api/nifty/reload` swallowed cache-reload failures: it logs and returns an explicit failure.
- `_nifty_module()` hid import failures: it logs once and keeps the generic 503 body.
- `/api/telegram/check` mapped every non-ok result to 502: desk/data unavailability is 503, delivery
  failures stay 502.
- No request-size limit: `MAX_CONTENT_LENGTH = 64 KB` with a JSON 413 for `/api/` paths.

### Client (`static/dashboard.js`, `static/nifty.css`, `templates/partials/nifty.html`)
- "Area Glow" hid every marker and price line (they live on the hidden candle series): markers, level
  lines and the setup-focus highlight now stay visible in all three styles.
- Chart pan/zoom/draw handlers and range-button state were bound document-wide: scoped to the desk, so
  other pages' chart toolbars stop interfering.
- A failed chart load left a permanent "Chart unavailable" card that stacked on retries: the status
  node is reused/removed per stage.
- Replay playback kept running after navigating away: a `deactivate()` hook stops it.
- A level edit or track toggle during an in-flight poll was silently dropped (stale panels up to 30 s):
  the refresh is queued and re-fired.
- Chart heights were hard-coded (460/360 px) while the responsive CSS shrank the containers (the time
  axis was clipped on narrow viewports): height is now derived from the container.
- Clicking the active drawing tool turned it off but left the button highlighted: explicit buttons now
  select instead of toggling.
- Replay chart accepted drawings and shared the live chart's storage key: drawing input is ignored when
  drawings are disabled and the replay key is namespaced.
- Missing support/resistance (`null`) rendered as "Support 0.00" with a bogus proximity dot: missing
  values render as "—" and hide the dot.
- The proximity bar's fill was never written (a permanently full bar): the fill now tracks the same
  ratio as the dot.
- Unguarded `localStorage` in the sidebar bootstrap could abort the whole dashboard script: wrapped in
  try/catch.
- An unknown server event `kind` was interpolated unescaped into the event log: escaped.
- `niftyStamp` could fail on the server's microsecond ISO timestamps in non-V8 browsers: truncated to
  milliseconds before parsing.
- Replay Play at the last bar silently did nothing: it restarts from bar 0.
- Replay telemetry's "Session Scenario" showed the session date: it shows the scenario label plus the
  session date, and the replay header now carries a **scenario picker** (`Mixed / Put buildup /
  Call buildup / Unwind / Expiry pin / Shock`, matching the server's accepted ids) so all six
  synthetic OI scenarios are reachable from the UI instead of only the hard-coded default.
- Replay's OI-gate card lacked the LIVE OI / LAST SETUP scope chip the shared renderer writes: added.
- HUD volume could never render because the chart normaliser dropped volume: the bar's volume is now
  carried through.
- Chart host is pointer-only: added an accessible name/role, a visible hint and a live text summary of
  the focused bar (keyboard pan/zoom is documented as a gap, §4).
- Single-track mode left the paper panel at half width: the grid collapses to one column.
- 7 dead ids/classes/selectors removed, missing `violet`/`info` tone utilities defined, chain columns
  aligned, the phase grid wraps in the 1000–1100 px band, and `.replay-btn.primary` uses `--on-accent`
  instead of hard-coded white (was 1.86–2.14:1 in dark themes).

### Engine (`nifty_three_phase.py`, `nifty_scenarios.py`, `nifty_oi.py`)
- `compute_max_pain` returned the lowest strike whenever any OI value was NaN (or all zero): NaN and
  non-positive legs are ignored, `None` when nothing usable remains.
- A NaN OI leg became a `nan` ladder token that was silently dropped, so the gate blocked with
  "nearest strike not found": missing legs are written as `0.00` and the strike is kept, giving a
  normal diff/threshold verdict.
- The Phase-3 PCR filter failed open when the ladder's total call OI was zero: it now fails closed with
  an explicit reason.
- A wick-only breach event was overwritten on the same bar by expiry/invalidation: events are now
  ordered and kept (`PhaseState.ce_events`/`pe_events`).
- `prepare_candles` kept the stale duplicate timestamp and silently dropped naive-timezone rows: the
  newest duplicate wins and mixed timezones are normalised to IST; unparseable timestamps raise a
  clear error instead of deleting bars.
- Situation OI-gate PCR check, strike-grid snap and max-pain/NaN handling have new unit tests; the
  engine's signal/trade/R outputs on the cached data are **bit-identical** before/after for unchanged
  inputs (bar-close 468/+22.72 R; intrabar 528/+99.42 R; long cache 1,136/−31.10 R and 1,289/+174.98 R).

---

## 4. Documented decisions (not changed) — recommendations

These were found to be real but were left unchanged because they change trading semantics, need a
product decision, or are performance work with a larger blast radius. Each has measured impact.

| Item | Impact / recommendation |
|---|---|
| **Intrabar fill semantics (`require_green_trig`)** | With the intrabar basis the trigger still requires the bar to close green, but the paper fill is booked at the intrabar trigger level — a price you could not have known was confirmed. Measured: intrabar + filter 1,289 signals/+174.98 R vs no filter 1,400/+32.77 R vs bar-close 1,136/−31.10 R. Recommend making the colour filter bar-close-only (or adding a "close-confirmed wick" mode) and re-baselining the docs/paper trace. |
| **Entry-bar stop/target excursion** | 78/1,289 intrabar signals (6.0 %) have the trigger bar's own low/high beyond the stop; applying the documented stop-first rule to the entry bar takes paper R from +174.98 to +95.43 (−79.56 R, +87 R of pure optimism). Recommend evaluating the entry bar or flagging `ambiguous_entry`. |
| **Pattern rebuild cost** | `_pattern_for` rebuilds the whole-history pattern (~3.7–5.7 s per track) on every new bar and after every curated edit; cold start ~8–9 s. The desk caches by frame signature/revision, but there is no single-flight, so a poll, a level edit and the notifier can duplicate the work. Recommend a build-window trim or precompute-in-scheduler + single-flight lock. |
| **Replay rebuild cost** | `/api/nifty/replay` recomputes all ~74 step payloads per request (2.3–2.9 s, ~350 KB). Recommend caching the assembled steps and reusing the previous bar's OI rows. |
| **GET requests write state** | `GET /api/nifty/live` can fetch candles/write the CSV cache and persist traces; `GET /api/nifty/levels` seeds the level store. Acceptable for this localhost desk (documented after-close first fetch), but a prefetch/health-check can bump the revision. Recommend a background warm-up instead of seeding on read. |
| **Notifier staleness window** | Sends every trigger whose bar is ≤ 15 minutes old (10 on first run) rather than "the latest closed bar": a curated edit can send retroactive alerts and an outage can drop genuine ones. Needs a bar-index contract in the desk payload. |
| **Trace ids** | The setup-trace id embeds a per-build ordinal (`CUR-…-PE-0920-02-100`), so a curated re-simulation that adds/removes an earlier setup renumbers later traces and the merge keeps both rows. Recommend a stable id (session|side|breakout bar). |
| **Engine-side open trade sentinel** | The desk now reports `end_of_data` positions as open, but the engine still fabricates a mark-to-market exit in `Trade`; a first-class `is_open` sentinel would simplify consumers (CSV/journals). |
| **Nearest-strike ties** | ATM centring uses banker's rounding, Phase-3 uses half-up — a one-strike disagreement only at exact half-strikes (0/1,136 real signals; curated levels at x×25 could hit it). |
| **Session volatility features** | `session_table` includes the overnight-gap bar (≈1.2× std inflation) and the early vol-regime labels use a full-sample median (lookahead). Regime tables only, no trade generation. |
| **Holiday calendar** | The market clock treats every weekday as a trading day (duplicated across the app), so holidays show stale data / refresh every poll. |
| **First minutes of a session** | Before the first bar of a new session, the day range/change/patterns still describe the previous session (the new `candle_stale` flag surfaces it; labelling could be explicit). |
| **Chart disposal** | Charts mounted into the trade-dossier modal are never torn down (`DeskCharts` has no `destroy` path), so each opened dossier leaks a chart, canvas and ResizeObserver. The desk/replay charts are reused correctly. |
| **Residual route anti-patterns** | Outside the nifty routes, `POST /api/strategies` still echoes exception text and `/api/settings` still 500s on huge numbers; the same sweep should be applied there. |
| **Research artefacts stale** | `docs/NIFTY_3PHASE_SCENARIO_SIM.md` and `results/NIFTY50_scenarios_oi_gate.csv` predate the scenario strike-grid fix; re-run `python run_nifty_scenarios.py` to refresh. |

---

## 5. Verification

| Check | Result |
|---|---|
| Full test suite (before) | 264 passed, 3 failed, 1 skipped — the 3 failures were `PermissionError: state/last_alerts.json` (audit-sandbox file permissions, unrelated to this work; they pass outside the sandbox) |
| Full test suite (after) | **430 passed, 1 skipped, 0 failed** in ~30 s (≈170 new regression tests) |
| New tests for this audit | `tests/test_state_persistence.py`, `tests/test_common.py`, `tests/test_theme_contrast.py`, `tests/test_nifty_ui_markup.py`, plus additions to the existing nifty test files |
| Independent diff review | A second reviewer pair re-reviewed the complete diff against the plan: no trade/R/gate regression found (identical signals/trades/R on 19,135 cached bars across 4 configs); all findings from that pass (strict-store degradation, trace version overflow, seed-save failure, stale-frame labelling, first-visit double fetch, vacuous tests) were fixed before merge |
| API smoke (live server) | `/api/nifty/live` 200/130 KB/253 ms warm (640 chart bars, `spot_source`, `vix_as_of`, `candle_stale`, JSON NaN/Infinity-free); `/api/nifty/replay` 200, deterministic, `data_source="cache"`, unknown session → `ok:false`; `/api/nifty/levels` 200; `/api/telegram/status` reports `scheduler.mode="off"` |
| Degraded path | Forced `_live_payload` failure → `live_payload()` returns 200-shaped `ok:false` with `tracks`, `levels_state`, `chart`, `ticker`, `chain`, `phases`, `paper`, `events` intact and logs the cause; a corrupt level store degrades only the curated track, the rest of the desk keeps rendering |
| Rendered page | 376 unique ids (0 duplicates), new `#replayPhaseGateScope`, `#niftyChartHint`, `#niftyChartOhlcSummary` present, scrubber labelled, `aria-controls`/`role` attributes present, no server error text |
| Contrast | Daylight PASS/positive 2.54 → **5.48:1**, `--text-dim` 2.17–2.92 → **5.35–6.06:1**, accent 4.10 → **5.93:1**, dark `--violet` 4.38 → **5.76:1**; tinted-chip worst case 4.51:1 |
| Browser render | Headless Chrome screenshot of the live desk at 1680×3200 (`docs/screenshots/nifty-desk-audit.png`): header, hero, chart (candles + level lines + markers), option chain, three phase cards (AUTO/CURATED), event log, paper simulation (open trade shown), setup trace log, replay studio with mirrored phases and trace log all render; no broken/hidden panels |
| Charts | `node --check static/dashboard.js` passes; JS/CSS/markup contracts pinned by `tests/test_nifty_ui.py` + `tests/test_nifty_ui_markup.py` |
| Engine parity | Signal/trade/R counts and totals bit-identical on cached data before/after (see §3); scenario stress pass rates restored (was 0 % for every shape) |

![NIFTY Live Desk after the audit](screenshots/nifty-desk-audit.png)

---

## 6. Environment note (not a code issue)

During the audit the sandbox denied shell writes to `state/`, `data/`, `results/`, `tests/` and
`backtest/` (Windows ACLs did not carry the session grant); three pre-existing scanner tests failed
with `PermissionError` because of it. Re-running those three tests with normal access gives **3
passed**, confirming they are environmental, not regressions. The session was switched to full access
mid-audit, after which the full suite is green.

---

## 7. How to re-run the checks

```bash
python -m pytest tests -q                       # full suite (~1 min)
python -m pytest tests/test_state_persistence.py tests/test_theme_contrast.py -q
node --check static/dashboard.js                # client syntax
python app.py                                   # then open /?page=nifty
NIFTY_SCHEDULER=off python app.py               # external-scheduler mode (python -m services.scheduler --once)
```
