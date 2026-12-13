# NIFTY option strike selection — implementation notes

Companion to `docs/NIFTY_OPTION_STRIKE_SELECTION_PLAN.md`. The plan is the
specification; this note records what the code does, where it deliberately
deviates, and how each rule is tested. No live Telegram message, broker order or
production setting was changed while building it.

**Status:** sections 1–4 of the plan's §10 sequence are implemented and covered by
offline tests. The strategy helper, quote adapter, desk wiring, trace persistence
and notifier formatting share one plan dictionary; nothing in the notifier picks
a strike or recalculates a price.

## 1. Where the code lives

| Layer | Location | Responsibility |
|---|---|---|
| Quote adapter | `nifty_oi.py` | Retain instrument IDs, bid/ask prices and quantities, spot provenance, exchange quote time; normalize contract tick metadata to premium-price units. |
| Selection + pricing | `nifty_three_phase.py` | `OptionQuote`, `OptionSnapshot`, `OptionSelectionConfig`, `OptionCandidate`, `OptionSelectionResult`, `OptionSetup`, `OptionTradePlan`, `select_option_contract()`, `build_option_trade_plan()`, `option_snapshot_from_chain()`, `round_to_tick()`. Pure: no network, no Telegram, no persistence, `now` explicit. |
| Live orchestration | `services/nifty_desk.py` | `_attach_option_plans()` called after the real gate evaluation, in both the closed-bar trace path and the intrabar preview path; `_attach_chain_tick()` joins contract tick metadata once per expiry. |
| Persistence | `services/nifty_trace.py` | `phase3_current` and `option_plan_armed_current` refresh for a pending setup; first observed `option_plan_armed` / `option_plan_trigger` remain in history. The notifier stores the actual delivered ARMED plan in its successful PASS marker. |
| Presentation | `services/nifty_notifier.py`, `services/telegram_preview.py` | One shared option-plan formatter, the +3 entry buffer, and the `armed_pass|…` once-per-setup marker. |

## 2. As-implemented API

```python
round_to_tick(value, tick) -> float

select_option_contract(snapshot, side, selection_config=None, *,
                       now=None, expiry=None) -> OptionSelectionResult

build_option_trade_plan(setup, gate, snapshot,
                        strategy_config=None, selection_config=None,
                        now=None) -> OptionTradePlan

option_snapshot_from_chain(chain, side=None, *,
                           session_date=None, snapshot_id="") -> OptionSnapshot
```

`OptionTradePlan.to_dict()` is the JSON-safe payload carried on the trace. Its
`entry` is one scalar; the notifier owns the 3-option-point entry buffer.

Statuses: `selected`, `unavailable` (expected a plan, data/config prevented it),
`not_applicable` (no plan is appropriate: gate off/blocked, setup inactive,
invalid stage). Every non-selected result carries a stable `reason_code` and, for
selection, `rejection_counts` (`{reason_code: count}`) so strict thresholds can be
reviewed against recorded chains.

## 3. Decisions and deviations from the draft

1. **Tick metadata fallback.** The contract endpoint supplies the NIFTY tick, but
   a metadata failure must not disable the whole feature. The selector resolves
   tick as *quote → chain → `OptionSelectionConfig.default_tick_size` (0.05)* and
   records `tick_size_source` (`contract_metadata` or `nifty_default`) in the
   plan. Set `require_tick_metadata=True` to reject candidates that lack provider
   metadata instead (`missing_tick_size`). The desk caches contract metadata per
   expiry per process, so the extra request happens once a day per expiry.
2. **The plan's illustrative TRIGGER quote fails its own extrinsic cap.** The
   §6/§9 example reuses the 25600 CE at an ask of 108. At spot 25,675 that quote
   has `mid = 107.75`, `intrinsic = 75`, `extrinsic ratio = 0.3039 > 0.30`, so a
   strict 30 % cap rejects it and re-selection moves to another contract. This is
   correct behaviour under §3 ("do not silently reuse a contract that now fails
   the filters"), not a bug; `test_trigger_reselection_never_reuses_a_now_ineligible_contract`
   pins it. If that example is meant to be deliverable, the cap or the example
   must change — that is a strategy decision, not an implementation detail.
3. **ARMED drafts and delivered history.** `option_plan_armed_current` is rebuilt
   from each poll's chain and pending trigger. It is never inherited from a
   previous trace, and an unavailable current result takes precedence over an
   older selected contract. `option_plan_armed` preserves the first observation
   for history only. Immediately before sending or retrying, the notifier checks
   the selected plan's `quote_fetched_at` against the 30-second limit and verifies
   its trigger still matches. Old, unknown-age or mismatched plans are deferred
   without consuming the PASS marker. A successful send freezes the exact plan
   under that marker's `option_plan` field. Once a PASS ticket was actually sent,
   a later quote recovery never causes a second automatic ARMED ticket.
4. **`phase3_current` exists only for pending ARMED setups.** A triggered setup
   already has an event-specific `phase3`; adding a "current" gate there would
   invite the historical rewrite §8 forbids.
5. **Trigger plans are never backfilled.** A plan is attached only when the
   trace's trigger gate was captured live in the current poll
   (`source == "live"`, i.e. within `MAX_TRIGGER_GRACE_BARS`). A trigger read
   later (`late_snapshot`), a replay build, or a synthetic chain yields no plan.
6. **Signed delta convention.** `OptionQuote.__post_init__` normalizes to
   CE-positive / PE-negative, so the single projection formula
   `ask + delta_signed * (trigger - spot)` raises the premium for a CE moving up
   and for a PE moving down. A provider that signs both sides positively cannot
   silently flip the projection.
7. **Sub-tick negative extrinsic.** Values within one premium tick (0.05) are
   treated as a rounding artefact and clamped to zero; anything worse is rejected
   as `negative_extrinsic`. There is no blanket clamp.
8. **No new settings or UI in version 1.** Thresholds live in
   `OptionSelectionConfig` and are identified by `config_version` in every plan.
   The plan document's §10.4 "settings/UI only where necessary" is satisfied by
   changing nothing user-facing yet.
9. **Session and age guards.** The chain's local `fetched_at` must be within
   `max_snapshot_age_s` (30 s) of the build time; a missing timestamp is
   `unknown_snapshot_age`, not "assume fresh". A chain from another session is
   rejected, and an expiry before today is rejected while today's expiry remains
   selectable all session. The exchange timestamp, when the provider sends one,
   is carried separately as `exchange_quote_at` — a fresh HTTP response is not
   treated as proof that every quote is fresh.

## 4. Filter and reason codes

Selection-level: `invalid_side`, `snapshot_missing`, `non_live_snapshot`,
`spot_not_genuine`, `invalid_spot`, `expiry_unresolved`, `expired_contract`,
`cross_session_snapshot`, `unknown_snapshot_age`, `stale_snapshot`,
`no_quotes_for_side`, `no_eligible_contract`.

Candidate-level: `invalid_strike`, `missing_delta`, `invalid_delta`,
`missing_tick_size`, `invalid_tick_size`, `missing_quote`, `crossed_quote`,
`missing_depth`, `invalid_quote`, `not_itm`, `delta_below_floor`,
`negative_extrinsic`, `extrinsic_too_high`, `spread_too_wide`,
`relative_spread_too_wide`, `invalid_score`.

Plan-level: `gate_missing`, `gate_off`, `gate_unknown`, `oi_blocked`,
`gate_not_live`, `invalid_stage`, `setup_not_active`, `trigger_unavailable`,
`trigger_not_ahead`, `invalid_risk_plan`, `invalid_levels`.

## 5. Test map (§10 acceptance list)

| Requirement | Test |
|---|---|
| CE ARMED projection fixture (107.00 / 86.00 / 138.50) | `test_nifty_option_pricing.py::test_armed_ce_projection_matches_plan_fixture` |
| PE mirror and signed delta | `test_armed_pe_projection_mirrors_ce`, `test_pe_delta_sign_is_normalized_from_either_convention` |
| TRIGGER observed ask; re-selection may change contract | `test_trigger_uses_observed_ask_not_projection`, `test_trigger_reselection_never_reuses_a_now_ineligible_contract` |
| Reference-entry R:R and +3 buffer arithmetic | `test_reference_entry_rr_and_buffer_arithmetic` |
| OI reference strike ≠ traded strike | `test_oi_strike_and_traded_strike_are_independent` (core), `test_selected_strike_differs_from_oi_reference_strike` (desk) |
| Threshold boundaries, malformed quotes, negative extrinsic, no survivors | `test_delta_floor_boundary_is_inclusive`, `test_extrinsic_ratio_boundary_is_inclusive`, `test_spread_cap_boundaries_and_relative_mode`, `test_missing_and_malformed_quotes_are_rejected_not_zeroed`, `test_negative_extrinsic_tolerance_is_bounded`, `test_no_survivors_reports_rejection_counts` |
| Deterministic ties | `test_deterministic_tie_breaks` |
| Tick rounding and SL ordering | `test_tick_rounding_half_up_and_validation`, `test_nonpositive_sl_is_rejected` |
| Snapshot hygiene, expiry rollover, gate states | `test_snapshot_hygiene_rejections`, `test_expiry_mismatch_and_side_mismatch`, `test_gate_eligibility_paths`, `test_trigger_not_ahead_is_unavailable` |
| Desk attachment: PASS-only, live-only, unavailable reasons | `test_nifty_desk_option_plans.py` |
| `phase3_current` vs frozen gates, frozen plans | `test_nifty_trace.py::test_pending_armed_setup_exposes_a_current_gate`, `test_current_gate_refreshes_while_frozen_gates_stay`; `test_first_plan_is_frozen_across_polls` |
| Quote adapter fields, spot provenance, tick units | `test_nifty_oi.py` (extended) |
| Notifier: PASS/UPDATE/dedupe/buffer/unavailable/dry-run/failed send | `tests/test_nifty_notifier_option_plans.py`, `tests/test_telegram_preview_option_plans.py` |
| Trailing re-arm waits for an estimate for the new trigger | `test_moved_trigger_defers_the_old_estimate`, `test_matching_trigger_needs_no_estimate_note` |
| Failed-send retry uses current prices and preserves sent history | `test_failed_send_retries_latest_desk_draft_and_preserves_sent_snapshot` |
| Delivery quote-age boundary, missing timestamps, elapsed build time and dry runs | `test_selected_armed_quote_age_is_checked_at_delivery`, `test_selected_armed_plan_without_known_quote_time_is_deferred`, `test_armed_delivery_rechecks_clock_after_building_payload`, `test_dry_run_with_stale_armed_plan_does_not_consume_or_audit_state` |
| Temporary distance suppression and legacy-marker recovery | `test_distance_suppression_retries_when_price_approaches_trigger` |

## 6. Telegram presentation

`format_option_plan()` is the one renderer used by the ARMED ticket and every
trigger style. It only lays out the plan's numbers — entry (one scalar), TP, SL,
tick, R:R — and adds the 3-option-point entry buffer exactly once:

```text
upper = floor((entry + 3) / tick) * tick     # Decimal, ROUND_FLOOR
```

so the upper bound can never exceed `entry + 3` (entry 100.02 / tick 0.05 →
`100.02-103.00`). A non-selected plan renders one line,
`Option plan unavailable: <reason>`, and never any numbers.

### ARMED PASS (first notification at PASS)

```text
🟢 NIFTY CE · ARMED · OI PASS
──────────────────
Breakout 14:05 · 25,655.00
Pullback 14:20 · 25,663.40
Trigger  14:25 · 25,684.40 ↑
──────────────────
OI @ breakout  BLOCK · diff 3.10L  (min 12.00L)  🔴
  Put 16.30L · Call 14.20L · OI strike 25,650
OI now         PASS  · diff 13.20L  (+10.10L)  🟢
  Put 26.40L · Call 12.10L · OI strike 25,650
Gate           BLOCK → PASS · improving  🟢
──────────────────
NIFTY 15 DEC 25600 CALL

Estimated entry: 107.00-110.00
Estimated TP: 138.50
Estimated SL: 86.00
R:R 1:1.5 at reference entry
──────────────────
Spot 25,675.30 · 9.1 pts from trigger
Ready above NIFTY 25,684 — waiting for trigger
14:25 IST · 14:20–14:25 bar · Auto
```

The `OI now` row is the *current* live gate (`phase3_current`), not the frozen
armed snapshot; the `OI strike` label keeps the gate's reference strike distinct
from the traded contract in the heading.

### ARMED PASS UPDATE

A setup whose BLOCK ticket was already sent gets exactly one extra message: the
same body with the heading `NIFTY CE · ARMED · OI PASS UPDATE`. Only the new
`armed_pass|…` marker is written, so the original BLOCK message is never
repeated.

### TRIGGER (same option block in every style)

```text
🟢 NIFTY CE · TRIGGER
──────────────────
Entry    25,668.40
Stop     25,650.10
Target   25,695.85
Risk     18.30 pts
R:R      1:1.5
──────────────────
OI gate PASS · strike 25,650 · diff 14.20L (min 12.00L)
──────────────────
NIFTY 15 DEC 25600 CALL

Entry: 108.00-111.00
TP (est.): 139.50
SL (est.): 87.00
R:R 1:1.5 at reference entry
──────────────────
14:25 IST · Auto
```

`Entry:`, not `Estimated entry:`, because the TRIGGER reference is the observed
ask; TP/SL remain delta-converted estimates. A PASS trigger with no captured
trigger plan says `Option plan unavailable: …` instead of borrowing the ARMED
plan.

### Deduplication

* Legacy early key: `early|session|variant|side|trace_id` (unchanged).
* New once-per-setup key: `armed_pass|session|variant|side|stable_setup_id`,
  where a forming preview id is normalised to the confirmed trace id via
  `(variant, side, breakout bar, armed bar)`.
* First notification at PASS satisfies both markers; BLOCK→PASS writes only the
  new one; a failed send writes neither and is retried while the setup is still
  pending with a fresh quote; a same-poll TRIGGER suppresses the ARMED message; dry runs render and
  report without touching state.
* Temporary distance/quote suppressions use a separate
  `armed_pass_deferred|…` audit row. They never consume the real PASS marker.
  A session containing an old `far_from_trigger` suppression under the real
  marker is adopted automatically, allowing the still-pending setup to retry.
* Freshness is measured from the new PASS observation, so a setup that passes
  after the old armed-age window still alerts — but a genuinely old PASS
  observation does not.
* If a trailing pullback re-arms the setup before delivery, the notifier waits
  for a draft priced at the new trigger. The delivered snapshot remains in the
  successful marker even as subsequent desk drafts change.

## 7. Telegram alerts page

The alert families exist on the page, not only in the notifier:

* **Scenario tabs are data-driven.** `templates/partials/telegram.html` renders
  its trigger and ARMED tabs from `telegram_preview.SCENARIOS` /
  `EARLY_SCENARIOS` (injected by the app context processor), so a new scenario
  cannot appear in the preview API and go missing from the page. The trigger
  row gained `CE · Plan`; the early row gained `CE · OI PASS`, `PE · OI PASS`,
  `PASS update`, `OI BLOCK` and `Plan unavailable`. Each scenario now carries a
  short `tab` label plus a description used as the button tooltip.
* **Option plan rules panel.** A read-only panel shows the live thresholds —
  30/45 NIFTY points, minimum |delta| 0.65, max extrinsic 30 %, max spread 1.0
  point, max quote age 30 s, 3-point entry buffer — with the versioned rule
  string from `OptionSelectionConfig`, so an operator can see why a contract
  was or was not chosen. Served by `telegram_service.option_plan_rules()` in
  both the page model (`/api/telegram/config` → `option_plan`) and the page.
* **Copy and hints.** The ARMED switch now says it also controls the one-time
  OI PASS ticket; the page explains that the ARMED entry is an estimate of the
  premium at the pending trigger, that the Telegram range adds the 3-point
  buffer while SL/TP stay at the reference entry, and how a BLOCK warning is
  followed by exactly one `OI PASS UPDATE`.
* **Today's plan.** `armed_pass` activity rows are labelled `ARMED PASS` (not
  `Trigger`), a dedicated `ARMED PASS` counter joins the day's counts, and
  `trigger_priority` / `already_announced` suppressions render as readable
  reasons. Dry runs mark PASS returns as `OI PASS + option plan` or
  `PASS update`.
* **Preview note.** The entry-range/buffer note under the phone preview only
  shows when the rendered ticket actually contains a contract heading.

## 8. Deliberately deferred

* **Marginal-cost elbow filter** — disabled, as specified. Adjacent-delta gaps and
  small/zero increments make the ratio unstable; it needs a defined jump rule
  validated on recorded snapshots before it can gate anything.
* **Multiple targets** — the chart's single 45-point NIFTY reward is the only
  target. `120-140-160+` needs separately defined underlying distances.
* **Per-contract tick variation** — the chain carries one tick; NIFTY options are
  uniform. Per-contract metadata is already available from the adapter if a
  future segment needs it.
* **Quote/Greek history** — option performance cannot be evaluated from today's
  chain; that requires recorded historical quotes and Greeks.
