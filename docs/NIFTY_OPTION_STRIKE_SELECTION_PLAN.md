# NIFTY option strike selection and Telegram trade plans

Draft implementation plan · 12 December 2026 · No production code changed.

## 1. Agreed behavior

When a NIFTY three-phase setup has a real Phase-3 OI PASS, select a long CE or PE contract and calculate its option entry, SL and TP. The selection and pricing rules belong in `nifty_three_phase.py`. The desk supplies market data and carries the result to Telegram, which formats it like the existing strategy data.

User-confirmed requirements:

- Cover both ARMED and TRIGGER notifications, on Auto and Curated tracks.
- Use 30 NIFTY points of risk and 45 NIFTY points of reward: baseline R:R 1:1.5.
- Translate those distances into option premium using the selected contract's absolute delta.
- The strategy returns one exact numeric entry reference. Only the notifier adds the 3 option-point entry buffer.
- **ARMED entry is an estimate of the option premium at the pending NIFTY trigger**, to help prepare for entry. It is not an instruction to enter immediately.
- If an ARMED alert was already sent with OI BLOCKED, send one OI PASS update with the selected contract and estimated levels when that same pending setup passes.

The default proposal is long-option buying, one TP, and the same nearest active expiry already used by the live OI chain. The example `TARGETS 120-140-160+` does not define three target rules; this version uses the requested single 45-point NIFTY target. Additional targets need separately defined underlying distances or R multiples.

## 2. Existing code and integration implications

| Area | Observed behavior | Planned extension |
|---|---|---|
| `nifty_three_phase.py::Nifty3PConfig` | `stop_pts=30.0`, `rr_target=1.5` already exist. | Read these values for premium calculations rather than duplicating them. |
| `nifty_three_phase.py::OIRow` | Contains strike and the two OI values only. | Introduce separate option quote/plan types; keep the OI gate input focused on OI. |
| `nifty_oi.py::parse_option_chain` | Retains LTP and delta; drops contract IDs, bid/ask prices and quantities. It also substitutes a median strike if spot is invalid. | Retain execution-related quote fields and spot provenance. A substituted spot cannot support contract selection. |
| `services/nifty_desk.py::_pattern_for` | Live Phase-1/2 calculations deliberately run with OI OFF; actual live gates are evaluated later. | Invoke the core selection function after the real live gate result. Adding selection only inside `simulate_patterns` would miss the live behavior. |
| `services/nifty_trace.py::merge_live_traces` | Freezes first usable breakout/armed OI and first recorded trigger gate. | Preserve historical snapshots; add a separately identified current armed gate and event-specific option plans. |
| `services/nifty_notifier.py` | ARMED requires improving OI, which can still be BLOCK; the setup is then deduplicated. Trigger and ARMED formatters are separate. | Share option-plan formatting and add a distinct once-per-setup armed PASS notification state. |

The OI reference strike and the selected trading strike have different purposes. Keep `oi_reference_strike` and `selected_strike` separate. Selecting a deeper ITM contract must not move or re-evaluate the OI gate at that contract's strike.

## 3. Event rules

| Setup state | Option-plan behavior | Telegram behavior |
|---|---|---|
| Pending ARMED, OI BLOCK/UNKNOWN | No eligible option plan. | Existing early-warning behavior continues. |
| Pending ARMED, current OI PASS | Select an eligible contract and project its entry to the pending NIFTY trigger. | Send the ARMED ticket with an estimated option plan once. |
| Previously announced ARMED/BLOCK becomes PASS | Create a plan using the new PASS observation and current chain. | Send one `ARMED · OI PASS UPDATE`. |
| ARMED already PASS when first observed | Select immediately, even if OI has not improved relative to the breakout snapshot. | Send one PASS ticket; do not require the old improvement filter for this new path. |
| TRIGGER with event-specific OI PASS | Re-run selection with the latest usable chain and calculate a fresh entry reference. | Send the normal TRIGGER ticket with its option plan. |
| TRIGGER with OI BLOCK/UNKNOWN | No option plan. | Existing gate-based notification preferences still apply. |
| PASS but no eligible contract/data | Return a structured unavailable result and rejection counts. | Show `Option plan unavailable: <reason>`; retain the underlying setup alert. |
| Invalidated, expired or already triggered setup | Stop pending ARMED selection. | No later ARMED PASS update. |

Use a real, available, enabled OI gate. `passed=True` from OI OFF is not sufficient. Never use synthetic/replay OI as live confirmation.

Re-selection at TRIGGER can choose a different contract from ARMED. Record the earlier selection and make a contract change explicit in the trigger ticket. Do not silently reuse a contract that now fails the filters.

## 4. Selection inputs and defaults

Normalize one side of one expiry's **full chain**, not the small chain slice shown in the dashboard:

`instrument_key, expiry, option_type, strike, spot, ltp, bid, ask, bid_qty, ask_qty, delta_signed, fetched_at, source`

Also retain `delta_abs`, normalized premium tick size, and available contract metadata. Use the chain's genuine underlying spot from the same response for intrinsic value and entry projection; the future trigger price must not be substituted into the current intrinsic calculation.

Upstox documents the bid/ask prices, quantities, instrument IDs and delta in its [option-chain response](https://upstox.com/developer/api-documentation/get-pc-option-chain/). Its [contract endpoint](https://upstox.com/developer/api-documentation/get-option-contracts/) supplies expiry and contract metadata, including tick size. Confirm provider tick units in the adapter and convert them into premium-price units before arithmetic.

Proposed defaults, subject to observed candidate availability:

| Parameter | Initial proposal |
|---|---|
| Expiry | Same nearest active expiry as the OI chain; expiry-day contracts allowed while active. |
| Side | CE for bullish CE setups; PE for bearish PE setups. |
| Minimum absolute delta | 0.65, matching the supplied selector. |
| Maximum extrinsic ratio | 0.30. |
| Spread cap | 1.00 option point, matching the supplied code. |
| Optional relative spread mode | Require both `spread <= 1.00` and `spread / mid <= 0.005`; do not ambiguously combine them with OR. |
| Ranking price | Midpoint of a valid bid/ask pair. |
| Buy entry reference | Ask; projected from ask for ARMED. |
| Marginal-cost elbow filter | Disabled in version 1. |
| Maximum local snapshot age | Proposed 30 seconds when building/sending a new option plan; configurable and separate from the existing 600-second OI tolerance. |

Do not assume a particular expiry weekday or hard-code `15 DEC`. Resolve the actual returned contract date, including its year internally. If expiry discovery or matching fails, report unavailable rather than silently switching to another expiry.

The local fetch timestamp measures when the app received the chain, not when each quote or Greek changed at the exchange. Preserve exchange timestamps when available and label unknown quote age honestly. A fresh HTTP response alone cannot prove that every quote is fresh.

## 5. Selection calculation and suggested corrections

For each candidate:

```text
mid = (bid + ask) / 2
delta_abs = abs(delta_signed)
intrinsic_CE = max(0, spot - strike)
intrinsic_PE = max(0, strike - spot)
extrinsic = mid - intrinsic
extrinsic_ratio = extrinsic / mid
score = (delta_abs ** 2 / mid) * (1 - extrinsic_ratio)
```

Apply validation before ranking:

1. Require finite, positive spot/strike/prices, a matching contract/expiry/side, valid tick metadata, and `0 < delta_abs <= 1`. Normalize the provider's signed CE/PE delta consistently; a PE's negative sign is needed for projection.
2. Require positive bid and ask, `ask >= bid`, and positive displayed quantities on both sides. Do not turn missing quotes or delta into zero. These checks establish a usable displayed quote, not a fill guarantee for any order size.
3. Require ITM status, `delta_abs >= 0.65`, and `0 <= extrinsic_ratio <= 0.30`.
4. Reject materially negative extrinsic as an inconsistent/model-incompatible candidate for this selector, recording the reason. A tiny explicitly bounded rounding discrepancy may be treated as zero. Do not silently clamp every negative value to zero: that could reward a stale quote. This is a conservative selection rule, not a claim that every European option below spot intrinsic violates arbitrage bounds.
5. Apply the configured spread rule and data freshness/session checks.
6. Reject candidates whose resulting entry/SL/TP are nonfinite, nonpositive, or incorrectly ordered after tick rounding.

Choose maximum score. Break exact ties by tighter spread, greater displayed two-sided depth, then stable instrument ID so repeated evaluation is deterministic.

The proposed score is a useful **ranking heuristic**, not evidence that a contract is mathematically optimal or more profitable. Algebraically it equals `delta_abs ** 2 * intrinsic / mid ** 2`, so it strongly penalizes premium cost. Review its choices on recorded chains before treating the thresholds as established strategy parameters.

The 30% filter limits the proportion of premium above spot intrinsic; it is not a measured theta/time-decay cap. It can remove moderately ITM contracts and leave expensive deep-ITM candidates, or no candidate at all. Keep the initial threshold explicit and log rejection reasons; do not silently lower it, reduce the delta floor, or choose ATM when nothing survives.

Keep the elbow check for a later experiment. Small, zero or negative adjacent delta changes make the ratio unstable, and filtered gaps change what “adjacent” means. If later enabled, sort by increasing ITM depth (CE strikes descending, PE ascending), require a meaningful positive delta increment, and test a defined jump rule on recorded snapshots first.

## 6. Entry, SL and TP arithmetic

Let:

- `S` = genuine current chain spot.
- `T` = the exact pending NIFTY trigger supplied by the strategy, including any configured trigger buffer.
- `A` = current ask of the selected option.
- `d` = signed delta; `D = abs(d)`.
- `risk = cfg.stop_pts`, currently 30.
- `reward = risk * cfg.rr_target`, currently 45.

For ARMED:

```text
entry_raw = A + d * (T - S)
entry = round_to_contract_tick(entry_raw)
SL_raw = entry - risk * D
TP_raw = entry + reward * D
```

This correctly increases the projected premium for either a CE moving up toward its trigger or a PE moving down toward its trigger. Only project while the setup is pending and the trigger remains ahead according to the existing strict crossing rules. Equality must follow the engine's existing semantics; do not add a new trigger buffer. Respect the existing armed distance/geometry limits. A trailing pullback changes `T`, so recompute the unsent/current projection against the new trigger and retain the sent snapshot as history.

Hypothetical CE example:

```text
Current NIFTY spot = 25,675
Pending trigger   = 25,685
Current ask       = 100.00
Signed delta      = +0.70
Estimated entry   = 100 + 0.70 * 10 = 107.00
Estimated SL      = 107 - 30 * 0.70 = 86.00
Estimated TP      = 107 + 45 * 0.70 = 138.50
Telegram range    = 107.00-110.00
```

A PE with spot 25,675, trigger 25,665, ask 100 and delta -0.70 gives the same premium entry, SL and TP. For a 25,600 CE or 25,750 PE at this spot, intrinsic is 75; a midpoint close to 100 also satisfies the 30% extrinsic cap. These are arithmetic fixtures, not observed market quotes.

For TRIGGER, use the selected contract's fresh ask as the entry reference and apply the same SL/TP distances. This is an observed quote, not a broker-confirmed fill. Keep both the chart trigger and quote-time spot in the plan: if the alert is delayed and spot has already moved, a quote-based plan is not an exact reconstruction of premium at the earlier chart trigger. Show the observation time and price displacement in the audit data. Do not attach a new live quote to an old trigger and label it a historical fill.

Keep the unrounded arithmetic for audit. Use Decimal-based tick rounding; proposed policy is nearest tick, half up, for entry/SL/TP. Recalculate and store actual displayed R:R after rounding; it can differ slightly from 1.5. Validate `0 < SL < entry < TP` after rounding. Normalize the notifier's range upper bound to tick size without exceeding the intended entry-plus-3 limit.

Delta is a local sensitivity estimate; delta itself changes with the underlying and other pricing inputs. Both the ARMED projection and the SL/TP conversion are estimates, with greater uncertainty farther from the quote spot. See [Options Industry Council: Delta](https://www.optionseducation.org/advancedconcepts/delta). Gamma, volatility, time and spread effects are outside the requested linear model.

### Buffer and R:R

The strategy supplies only `entry`; it never adds the 3-point premium buffer. Telegram renders `entry` through `entry + 3`, leaving the strategy's SL and TP fixed.

For entry 100 and absolute delta 0.70:

```text
SL = 79.00
TP = 131.50
R:R at 100 = 31.50 / 21.00 = 1.50
R:R at 103 = 28.50 / 24.00 = 1.1875
```

Therefore describe 1:1.5 as the baseline R:R at the reference entry, not a promise for every price in the range. Do not raise the target to preserve 1.5 at the upper range: that would change the requested 45-point NIFTY conversion. The original illustrative entry 100 / SL 80 / TP 120 is 1:1, so those numbers should not be used as an acceptance fixture for this feature.

## 7. Core output and ownership

Add pure functions in `nifty_three_phase.py`, for example:

```text
select_option_contract(snapshot, side, selection_config)
build_option_trade_plan(setup, gate, snapshot, strategy_config, selection_config, now)
```

The orchestration helper checks setup/gate eligibility and calls the selector/calculator. It returns a typed result serializable to JSON, with no network calls, Telegram dependencies or persistence. Pass time explicitly for deterministic tests.

Suggested output:

```text
status: selected | unavailable | not_applicable
reason_code, rejection_counts, selection_version, config_version
setup_id, session, variant, side, stage: armed | trigger
instrument_key, expiry, strike, option_type, tick_size
entry, sl, tp, risk_points, reward_points, baseline_rr, rounded_rr
entry_basis: projected_ask_at_trigger | observed_ask
estimated: true
delta_signed, delta_abs, intrinsic, extrinsic_ratio, spread, score
underlying_spot_at_quote, underlying_trigger, underlying_chart_stop, underlying_chart_target
bid, ask, midpoint, ltp, bid_qty, ask_qty
gate_snapshot_id, quote_snapshot_id, quote_fetched_at, exchange_quote_at
observed_at, trigger_displacement, source
```

`entry` is one scalar, never an entry range. Use explicit option field names/nesting so existing NIFTY entry/stop/target fields retain their meaning. Distinguish estimated prices from mathematical precision: a scalar can be exact as an output number while still being a market estimate.

The desk calls this core helper after real gate evaluation, using the same chain snapshot for a newly captured gate and plan where possible. Both closed-bar and forming-bar paths receive the result. Never mutate the cached Phase-1/2 pattern objects to add changing quote data; enrich copies or trace payloads outside the pattern cache.

## 8. Snapshot persistence and notification deduplication

Preserve the frozen `phase3_breakout` and `phase3_armed` records. Add `phase3_current` for the active pending setup, including its exact setup identity, trigger anchor and observation timestamp. A generic last-side gate is insufficient when several historical setups exist.

Persist separate `option_plan_armed` and `option_plan_trigger` records. Keep the first announced ARMED plan and first event-specific TRIGGER plan immutable for audit/retries. A changing live draft must not overwrite a sent plan. Trigger plans must be associated with their recorded trigger gate; later OI cannot rewrite BLOCK/UNKNOWN into a historical PASS.

The current normal early key is `early|session|variant|side|trace_id`. Add a distinct notification marker such as:

```text
armed_pass|session|variant|side|stable_setup_id
```

Rules:

- First ARMED notification already at PASS: send one combined ticket and satisfy both early and armed-PASS markers.
- Previously sent BLOCK ticket: send one additional PASS ticket.
- PASS path must not be hidden by the old early key, frozen armed gate, old improvement rule, or age of the original armed candle. Measure update freshness from the new PASS observation while verifying that the setup remains active.
- Forming and confirmed observations of the same setup share identity. Normalize identity across that transition rather than deriving a new key from a changed preview ID.
- Repeated polls, price/score changes, PASS/BLOCK/PASS oscillations, or restarts do not create repeated PASS messages for the same lifecycle.
- A genuinely new setup after invalidation gets its own identity.
- If ARMED PASS and TRIGGER are discovered together, prioritize TRIGGER and suppress the obsolete ARMED notification.
- Apply existing master enable, pause, schedule, side/track preferences, and Auto/Curated preference consistently. The update follows the existing early-alert cap/cooldown policy.
- A failed send must not mark the notification sent. Preserve failed-send audit, but revalidate active state and freshness before a retry; an obsolete quote must not be retried as a new entry opportunity.
- Dry runs format and report candidates without consuming state or sending Telegram messages.

If the first PASS has no valid option plan, send the underlying PASS update with an unavailable reason. Proposed version-1 policy: do not create another automatic ARMED message merely because quotes recover; retry contract selection for the eventual TRIGGER. This keeps the requested once-per-setup PASS behavior explicit.

Persist observation time separately from candle labels. No backfilling historical plans from today's chain. Existing replay remains an underlying-price backtest; option performance claims require recorded historical quotes/Greeks. Demo/lab fixtures must be identified as synthetic and cannot enter production delivery.

## 9. Telegram presentation

Add one shared option-plan formatter used by the existing trigger styles and the ARMED formatter. Keep the NIFTY trigger condition visible, and label the OI reference strike distinctly from the traded contract. The contract expiry appears once in the contract heading.

Illustrative ARMED message, assuming the returned contract is the example expiry/strike:

```text
NIFTY CE · ARMED · OI PASS
NIFTY 15 DEC 25600 CALL

Estimated entry: 107.00-110.00
Estimated TP: 138.50
Estimated SL: 86.00

Ready above NIFTY 25,685 — waiting for trigger
R:R 1:1.5 at reference entry
```

Illustrative later TRIGGER, if the fresh selected ask is now 108:

```text
NIFTY CE · TRIGGER · OI PASS
NIFTY 15 DEC 25600 CALL

Entry: 108.00-111.00
TP (est.): 139.50
SL (est.): 87.00

R:R 1:1.5 at reference entry
```

Retain the existing timing, track and OI context around this block. The notifier reads the plan's entry/SL/TP; it never picks a strike, fetches market data or recalculates delta projections. Missing option fields must not fall back to NIFTY index values in the option block.

## 10. Implementation sequence and validation

1. **Quote adapter:** extend `nifty_oi.py` and offline parser fixtures with IDs, bid/ask prices/quantities, metadata, and genuine-spot provenance. Verify units and missing-field handling.
2. **Core strategy helper:** implement typed inputs/results, filters, deterministic ranking, ARMED projection, and SL/TP arithmetic in `nifty_three_phase.py`. Keep the requested thresholds explicit and configurable.
3. **Live integration and trace storage:** wire the helper into `services/nifty_desk.py` for both active ARMED and fresh TRIGGER, including previews. Extend `services/nifty_trace.py` persistence and backward-compatible loading. Preserve setup identity, frozen history and current-gate separation.
4. **Notifier and previews:** update extraction, shared formatting and armed-PASS deduplication in `services/nifty_notifier.py`. Extend `services/telegram_preview.py` with CE/PE, PASS update, blocked and unavailable samples. Update settings/UI only where necessary for new configuration or activity labels.
5. **Regression and dry-run review:** run focused offline tests and inspect actual generated messages. Record candidate rejection counts to assess the strict filters before production enablement.

Acceptance tests must cover:

- CE/PE mirror cases, including the signed-delta ARMED example above and the fresh TRIGGER calculation.
- Correct side/expiry and full-chain selection; OI reference strike differs legitimately from selected contract.
- Exact threshold boundaries, missing/NaN/infinite fields, crossed/zero quotes, missing quantities, invalid delta, negative extrinsic, and no survivors.
- Both spread policies, stable ties, tick normalization/rounding, and nonpositive SL rejection.
- Unavailable/substituted spot, old/cross-session/synthetic chains, expiry rollover, gate OFF/UNKNOWN/BLOCK, and snapshot age boundaries.
- ARMED already PASS without OI improvement; BLOCK-to-PASS after a sent early warning; PASS after the old armed-age limit while still active.
- Forming-to-confirmed identity, trailing trigger changes, repeat polls, restarts, simultaneous trigger, failed sends, dry runs, and Auto/Curated preference.
- Frozen ARMED and TRIGGER history; later quotes or OI cannot rewrite an earlier decision; no historical option plan synthesized from current data.
- Every Telegram format receives the same core plan; +3 is added exactly once; no index-price fallback into option fields.
- Existing NIFTY signal counts, 30/45 chart levels, cooldowns, trigger dedupe, and replay outcomes remain valid.

This document defines the implementation and review cases. No live Telegram messages, broker orders, strategy changes or option-performance tests were performed while preparing it.
