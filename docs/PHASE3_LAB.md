# Phase 3 Lab

**Question the page answers:** *At this NIFTY entry, which strike did Phase 3 use for its
open-interest check, which other strikes were available, and which should the rule have
considered?*

The Phase 3 Lab (`#/phase3_lab`) is a separate, evidence-only workspace. It never places an
order and never makes a network request. It puts one captured NIFTY trigger on trial, shows
the OI evidence the production gate actually consumed, and lets a reviewer save a verdict on
the current-rule run with a written reason.

Full option-chain and premium history is not part of the Lab yet; the current release keeps
the recorded gate, the production run under review, run history and the comparison. The
strike-evidence inspector and the optional expected-strike/expected-gate answer were removed
from the page; the API surface that existed only for them is gone with it.

---

## First case: recorded 11 December 2026 CE setup

Frozen from the setup-trace archive as `CUR-2026-12-11-CE-1230-06-25776`
(case id `real-2026-12-11-ce-25776`):

| Evidence from 11 December 2026 | Value |
| --- | --- |
| Trigger candle | 12:55–13:00 IST |
| Broken Phase 1 level | 25,776.10 |
| Phase 2 index entry | 25,864.55 |
| Strike used by the recorded gate | **25,800** — nearest to the broken level on the 50-point grid |
| Recorded CE gate at 13:00 IST | **PASS**, put OI minus call OI **+45.73 lakh**, threshold **12 lakh** |
| Strike nearest to the entry price | **25,850** |
| What the trace establishes about 25,850 | Its OI and gate outcome are unknown from this record |

The captured gate is replayed by passing the broken level, the CE side, the recorded
settings and the captured ladder to the production `evaluate_oi_gate` in
`nifty_three_phase.py`. The trace archived the reference strike's OI and the gate summary,
not the full live chain, so the Lab rebuilds a whole-contract row that reproduces both the
displayed lakh values and the recorded +45.73 lakh difference. Neighbouring strikes only
appear when they have their own observation.

The reviewed rule (case `real-2026-12-11-ce-25776`, revision 1, run
`38dec2698f5045fa`) resolves the probe strike from the **Phase 2 entry price**
(25,864.55 → 25,850), not from the broken level (25,776.10 → 25,800). The captured gate
at 13:00 IST therefore stays as historical evidence, while the run under review is the
current-rule run.

The page makes the 50-point difference visible in two places:

1. The recorded strip pins the captured gate/ref/difference/threshold next to the
   current-rule strike (25,850) and stays visible when the reviewer opens a frozen run.
2. The quick-facts row above the verdict compares the captured strike with the strike the
   current rule resolves from the Phase 2 entry and shows the current-rule run's gate result.

A second recorded case from the same session (`not-reached-2026-12-11-ce-25776`,
`CUR-2026-12-11-CE-1225-06-25776`) shows **Phase 3 not reached**: the 12:25 breakout of the
same level never produced a Phase 2 trigger, so there is no gate to review. Its breakout-time
OI snapshot is retained for context only. The page still creates that case's single recorded
outcome run (status `NOT_REACHED`) automatically, so the reviewer can record a verdict on the
outcome itself.

## Synthetic practice case

`synthetic-ce-25800-vs-25850` reuses the same two anchor prices and the real index candles
but a **deterministic synthetic OI ladder**:

| Strike | Put OI | Call OI | CE difference | Gate at 12 lakh |
| --- | --- | --- | --- | --- |
| 25,750 | 24 | 19 | +5 | BLOCK |
| **25,800** | **27** | **16** | **+11** | **BLOCK** |
| **25,850** | **36** | **20** | **+16** | **PASS** |
| 25,900 | 30 | 21 | +9 | BLOCK |
| 25,950 | 22 | 25 | −3 | BLOCK |

* Captured broken-level anchor (25,776.10 → strike 25,800): **BLOCK**, +11 lakh.
* Current rule — anchor on the Phase-2 entry (25,864.55 → strike 25,850): **PASS**, +16 lakh.
* Threshold 12 lakh, 50-point grid, exact-match default, PCR not configured.

The recorded-rule capture and the current rule are both asserted in
`tests/test_phase3_lab.py`. The case is editable: changing the threshold, strike grid,
offset, exact-match setting, PCR filter or ladder rows saves a **new case revision**; the
recorded and reviewed runs of earlier revisions are never rewritten.

---

## How the page works

### The screen

The page is deliberately short: after the case header the reviewer gets

1. the pinned **recorded result** strip,
2. the **candle chart** with the broken level, the index entry, the trigger candle and the
   visible OI observation, plus stepping/scrub/play,
3. a **quick-facts** row (what the captured gate did, what the current rule targets and what
   its run returned, and the question to judge),
4. **Give your verdict**: pick Correct / Wrong — change requested / Need more data, write
   the reason, save.

Below that sit two collapsed disclosures: **Run history and comparison** and
**How the Lab decides**. The current-rule run is loaded automatically (or created once per
case revision) so the verdict card is usable immediately; there is no manual run button on
the page.

### Evidence timing is frozen

Each case stores its session, side, broken level, index entry, trigger candle (start and
close), expiry (or "*not captured*") and the original settings in IST. Two labelled views
exist in the run model:

* **Bar close** — evidence captured by the trigger candle close (13:00 IST for the recorded
  12:55–13:00 candle). This reproduces the recorded decision time and is the timing the page
   uses for its automatic run.
* **Intrabar** — only observations captured at or before 12:55 IST, the last completed
   observation before the trigger bar. The candle shows the index crossed the entry, but the
   exact crossing second is unknown; the model says so rather than pretending to know.

An observation is admitted only when it is from the same session (and the same expiry when
an expiry is declared) and its observation time is not after the cutoff. Runs freeze their
case snapshot, settings, strategy fingerprint, input-data hash and evidence packet, and a
later rerun never overwrites an earlier run.

### Strike participation

The complete captured ladder is always passed to the production gate. Rows carry explicit
roles in the stored gate evidence: `target` — the strike the nearest-strike resolver picked
for the anchor, `reference` — the row that actually supplied the directional difference,
`pcr_input` — a row contributing to ladder PCR when the case configures PCR, and
`ladder_row`. An absent target under the default exact-match setting blocks the gate with
`nearest strike <strike> not found in OI ladder`. With fallback enabled the production engine
uses the closest available strike and chooses the lower strike on a tie; the Lab inherits that
behaviour and the tests compare it directly with `evaluate_oi_gate`.

### Verdicts and runs

The primary action is a **verdict on the current-rule run**: **Correct**, **Wrong — change
requested**, or **Need more data**, with a reason. The run is loaded automatically, so the
reviewer does not have to press a run button first. For the not-reached case that run has status
`NOT_REACHED` and no gate, so the verdict judges whether skipping Phase 3 was the right outcome;
the agent prompt is still generated from the saved review.

Every run stores its frozen case snapshot, the strategy fingerprint (`nifty_three_phase.py`
SHA-256), effective settings, input-data hash, case revision and evidence packet. A later
rerun (or a later revision) never overwrites an earlier run; compare any two runs to see
whether the reference, candidate set, settings or PASS/BLOCK result changed. The run API also
accepts the historical broken-level anchor and the intrabar timing for API clients and stored
history; the page itself only creates the current-rule, bar-close run.

### Copy agent prompt (same behaviour as the Phase 2 Lab)

**Copy agent prompt** in the verdict card is enabled as soon as this case revision has a saved
verdict — you do not have to re-run the case or hunt for the run you reviewed. It prefers the
verdict saved on the loaded run, otherwise it uses the latest saved verdict for the case
revision (the card says which run that is), and it always builds the prompt from that verdict's
own run. The prompt is built only from the saved verdict, the frozen run snapshot and the
captured evidence, and it contains:

* the case identity (case id, revision, recorded setup id, session, side, broken level, index
  entry, trigger candle, Phase-3 settings),
* the pinned recorded gate and every captured OI observation,
* the complete input ladder the production gate received, with target/reference/PCR roles and
  candidate strikes whose OI is unknown,
* the captured-anchor comparison (the recorded gate used the broken-level strike; the current
  rule uses the Phase-2 entry strike),
* the reviewer's verdict and reasoning, plus the baseline/current SHA-256 hashes and the
  `evaluate_oi_gate` / `_nearest_strike` navigation hints,
* the exact comment format to add in code —
  `# Phase 3 Lab <case-id> r<revision> (<run-id>) · #P3TestCase<number> · review verdict:
  <verdict> — <reason>` — so the reviewed condition stays
  searchable, in the same spirit as the Phase 2 `TestCase#` convention,
* explicit guardrails: smallest change only, keep provenance honest (missing strike OI stays
  unknown, no invented option data), never place/modify/cancel an order, add regression tests
  and run the Phase 2 + Phase 3 suites,
* the exact reproducible case fixture as JSON.

For a **Need more data** verdict the prompt switches to an evidence-gathering task instead
(no code changes; name the missing ladder data and what it would prove). For **Correct**
it asks the agent to preserve the behaviour and only add the case-tagged comment plus a
regression test. Generate it from the verdict card, then copy it with the button.

### Provenance labels

| Label | Meaning |
| --- | --- |
| **Recorded gate** | Live desk Phase-3 snapshot from `state/nifty_setup_traces.json`. The trace has no full ladder, so only the reference row is reconstructable. |
| **Reconstructed** | A gate rerun over captured/reconstructed rows through the production function. |
| **Synthetic** | A deterministic fixture that exists only in the Lab. |
| **Missing / not captured** | No observation exists; the page shows a gap and a reason instead of a number. Missing OI is never silently rendered as a genuine zero, even though the production adapter normalizes a missing leg to zero for the gate. |

---

## Data and state

| Input | Source |
| --- | --- |
| Index candles | `data/NIFTY50_minutes5.csv` (5-minute NIFTY 50, session 2026-12-11) |
| Captured gate + reference strike | `state/nifty_setup_traces.json`, with an embedded fallback capture for the two recorded cases |
| Synthetic OI ladder | Deterministic fixture in `services/phase3_lab.py` |
| Lab log | `state/phase3_lab.json` — its own namespace: `cases`, `runs`, `reviews` |

All writes go through the existing atomic `read_json`/`write_json` helpers. A corrupt or
unsupported-format log raises `StateReadError` instead of being silently reset; a failed write
raises instead of losing state.

The recorded cases are immutable. Editing the synthetic case creates a new revision; a
recorded case edit is refused with an explanation. Cases are seeded once into the log, so a
later market-data refresh cannot change a previously reviewed case or run.

---

## JSON API

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/phase3-lab` | catalog: cases, recorded summaries, engine fingerprint, defaults |
| GET | `/api/phase3-lab/cases/<case_id>` | frozen case, summary, run history, saved review |
| POST | `/api/phase3-lab/cases` | save a new revision of the synthetic case (settings + ladder) |
| POST | `/api/phase3-lab/runs` | run the current rule (`anchor=entry_price`, the default) or replay the captured broken-level anchor (`anchor=broken_level`) |
| GET | `/api/phase3-lab/runs/<run_id>` | frozen run + case snapshot + review |
| POST | `/api/phase3-lab/reviews` | save a verdict on a run |
| GET | `/api/phase3-lab/runs/<run_id>/prompt?review_id=…` | copy/paste coding-agent prompt generated from a saved verdict |
| GET | `/api/phase3-lab/compare?baseline=…&comparison=…` | compare two stored runs |

Responses follow the app's normal envelope: `{"ok": true, …}`, errors are HTTP 400 (validation)
or 409 (restart required) with `{"ok": false, "error": "…"}`. The frontend contract with full
payload examples is in [`docs/PHASE3_LAB_API.md`](PHASE3_LAB_API.md).

---

## Tests

`tests/test_phase3_lab.py` (40 tests) covers:

* the recorded summary reproduction (gate, reference, +45.73 lakh, threshold, PCR provenance),
* three captured observation times and whole-contract leg reconstruction,
* the synthetic BLOCK-at-25,800 / PASS-at-25,850 flip and raw ladder retention,
* "Phase 3 not reached", including the outcome run that carries a saved verdict and the
  coding-agent prompt (no gate is invented for it),
* frozen cases, revisioning, edit validation and missing-leg flags,
* later market data not rewriting a reviewed case or run,
* session/expiry admissibility and retained `late_snapshot` flags,
* CE/PE arithmetic, threshold equality, half-step rounding, nonzero offset, absent target with
  exact matching, fallback tie, and PCR enabled with zero/incomplete call OI — all compared
  directly with the production `evaluate_oi_gate`,
* deterministic run identity fields, review validation, revision comparison and corrupt-state
  handling,
* the coding-agent prompt: change-request, need-more-data and correct variants, the
  case-tagged comment format, source hashes, frozen-snapshot behaviour after a case edit, and
  the error when no verdict has been saved yet.

`tests/test_phase3_lab_api.py` (14 tests) covers the page shell, every JSON endpoint,
error envelopes, the restart guard, the coding-agent prompt endpoint, the not-reached outcome
review flow, the removed evidence/expectation routes returning 404 and the static script
contract.

---

## Not yet implemented

* **Historical option data.** File import first, then an optional Upstox expired-contract
  adapter; cache OHLC/volume/OI by contract and interval. Until then, a strike without its
  own captured observation stays unknown in the Lab.
* **Capture future decisions.** Persist the desk's input ladder once per snapshot
  (expiry, source time, capture time, settings, content hash) and link setup/track/stage/run to
  it, so future entries replay from the desk's own inputs.

The current structure already reserves those seams: observations carry `session`, `expiry`,
`source`, `source_ref`, `late`, and normalized `rows`; runs carry `data_sources`, and the
evidence selection helpers are the single place that decides admissibility.
