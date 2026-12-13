# Decision brief: remove the Intrabar / Bar close fill setting

**Status: DECIDED — Option B implemented on 2026-12-09.** The reviewer chose one
global rule: enter at the crossing price (trigger level), no close fill, and use
the fixed 30-point stop / 45-point target. The Intrabar / Bar close selector,
`nifty_notify_basis`, `entry_timing`, trace `trigger_basis` fields, and the Lab
`basis` case field were removed. The analysis below is retained as the
pre-decision record. For the exact Lab case → change → test mapping, see
[LAB_CASE_TRACEABILITY.md](LAB_CASE_TRACEABILITY.md).

## Pre-decision analysis

## What the setting does today

The trigger is identical in both modes (`trig = wick_break`). The setting only
chooses:

| Mode | Entry price | Live alert timing |
|---|---|---|
| `Intrabar` | trigger level | can evaluate the still-forming 5-minute bar |
| `Bar close` | that candle's close | after the candle closes |

## The three end states

| Option | Trigger | Research / replay / Lab fill | Live desk / notifier fill | Forming-bar alerts |
|---|---|---|---|---|
| **A. Context-aware, no user choice** (recommended) | wick | candle close | trigger level | kept for live alerts |
| **B. Always trigger level** | wick | trigger level | trigger level | kept for live alerts |
| **C. Always candle close** | wick | candle close | candle close | removed |

Options A and C look **identical in the Lab** (the Lab is research/replay).
They differ only in live/notifier behaviour.

## Exact outcomes on the reviewed fixtures

CE fixture (`ce_wick`): trigger candle 09:30, high 105.6, close 104.0;
trigger line 105.0; pullback low 101.0; stop 96.0.

| Option | Event at 09:30 | Signal | Entry | Stop | Risk | Target |
|---|---|---|---|---|---|---|
| A research / Lab | trigger | CE | **104.0** (close) | 96.0 | 8.0 | 116.0 |
| B | trigger | CE | **105.0** (trigger level) | 96.0 | 9.0 | 118.5 |
| C | trigger | CE | **104.0** (close) | 96.0 | 8.0 | 116.0 |
| A live | trigger (forming possible) | CE | **105.0** | 96.0 | 9.0 | 118.5 |

PE fixture (`pe_wick`): trigger candle 09:30, low 94.6, close 96.0;
trigger line 95.2; pullback high 99.0; stop 104.0.

| Option | Event at 09:30 | Signal | Entry | Stop | Risk | Target |
|---|---|---|---|---|---|---|
| A research / Lab | trigger | PE | **96.0** (close) | 104.0 | 8.0 | 84.0 |
| B | trigger | PE | **95.2** (trigger level) | 104.0 | 8.8 | 82.0 |
| C | trigger | PE | **96.0** (close) | 104.0 | 8.0 | 84.0 |
| A live | trigger (forming possible) | PE | **95.2** | 104.0 | 8.8 | 82.0 |

Event timeline is identical for all options: `breakout → armed → trigger` at
09:20 / 09:25 / 09:30. **The Lab's before/after table compares events and
signals, not entry prices** — so for A vs C the Lab shows no change; review the
signal ticket's `Entry` value to see the fill difference.

## What removal actually touches

| Surface | Remove / change |
|---|---|
| Engine | `Nifty3PConfig.entry_timing`; `intrabar = ...`; `Signal.entry_timing`; fill chosen by the single rule |
| Desk | `TRIGGER_BASIS_*`, `_normalise_trigger_basis`, `trigger_basis` params/fields/query, `preview` policy, trace `trigger_basis` |
| Notifier | `nifty_notify_basis` setting, `_normalise_basis`, `use_live_preview` condition, dedupe key/format basis field |
| Settings/UI | Telegram basis setting, live/replay selectors, `niftyTriggerBasis` localStorage |
| Lab | case `basis` field + editor selector, `CASE_FIXTURE_FIELDS`, `_config` mapping, prompt “Trigger basis”, code-check basis key, exact-case expected entries |
| Docs/scripts | README/testing-plan wording, `run_nifty_backtest.py`, `run_nifty_research.py` |

## Tests to review / resolve (by option)

Common to all options: delete or rewrite every test that only exists to prove
the two choices. Main files:

- `tests/test_nifty_three_phase.py`: `base_config(entry_timing=...)`, `test_wick_break_triggers_with_either_entry_timing`, the intrabar tests, and the ce/pe clean expected entries.
- `tests/test_nifty_desk.py`: `test_normalise_trigger_basis`, `test_replay_honours_the_trigger_basis_and_oi_threshold`, `test_live_payload_intrabar_basis`, basis/trace field assertions, preview tests, three `entry_timing="Bar close"` tests.
- `tests/test_nifty_notifier.py`: basis helper/settings, forming-preview/forming-armed tests, `nifty_notify_basis`.
- `tests/test_nifty_routes.py`, `tests/test_nifty_trace.py`, `tests/test_nifty_ui.py`, `tests/test_telegram_api.py`, `tests/test_scheduler.py`, `tests/test_nifty_levels.py`, `tests/test_nifty_scenarios.py`.
- Lab tests: `test_wick_cases_trigger_with_bar_close_entry`, the `entry = ...` source anchor, fixture/prompt basis strings.

| Option | Specific rewrite focus | New tests |
|---|---|---|
| A | Keep both internal conventions; rewrite tests to assert them **without** mode args/fields; remove selector/setting tests | research fill = close; live fill = trigger; no basis settings/selectors |
| B | All entry expectations become trigger level; remove preview-vs-closed distinction in fills (preview timing still a live alert policy) | single fill = trigger level for CE/PE; no mode anywhere |
| C | All entry expectations become close; remove forming-preview tests or convert them to “no preview” assertions | single fill = close for CE/PE; no forming preview/settings |

## Recommended option

**A — context-aware, no user choice.** It keeps research/backtest fills honest
(close) and live alerts actionable (trigger level + forming bar), while deleting
every user-facing choice. The two conventions become fixed and documented, so no
one can accidentally compare unlike results.

## Historical review notes

The two review cases (`15 · Decision B …` / `16 · Decision B …`) and
`tests/test_fill_basis_candidates.py` were removed after the decision. The
chosen rule is covered by the production regression tests instead:
`test_ce_wick_review_case_triggers_at_crossing_price`,
`test_pe_wick_review_case_triggers_at_crossing_price`, and
`test_wick_cases_trigger_at_the_crossing_price`. The target-state rule is
**Option B**: trigger on the wick, enter at the crossing price, fixed 30-point
stop and 45-point target.

## Consequences to accept before removal

- Every old **Lab baseline and verification becomes stale** when the `basis`
  field is removed from the case fixture; affected cases need a new revision and
  a fresh baseline run.
- Option B invalidates historical backtest numbers; Option C removes live
  forming-bar alerts; Option A changes no production fills but still needs the
  Lab/schema re-baseline.
- Old saved settings (`nifty_notify_basis`) must be ignored or migrated.
