# Phase 3 Lab implementation plan

> **Scope note (current):** the strike-evidence inspector and the optional expected-strike /
> expected-gate answer described in this original plan were removed from the Phase 3 Lab. The
> page now keeps the recorded strip, the candle chart, quick facts, the verdict form, run
> history/comparison and the coding-agent prompt. The plan below is retained as the historical
> design record, not as the current acceptance contract; see
> [`docs/PHASE3_LAB.md`](PHASE3_LAB.md) for the shipped behaviour.

**At this NIFTY entry, which strike did Phase 3 use for its open-interest check, which other strikes were available, and which should the rule have considered?** A reviewer should be able to pick a trigger, inspect the evidence available at the time, and save a verdict with a reason.

## First case to build

Use the curated CE setup `CUR-2026-12-11-CE-1230-06-25776` from the local setup-trace archive. The five-minute NIFTY candles for this session are already in the project.

| Evidence from 11 December 2026 | Value |
| --- | --- |
| Trigger candle | 12:55–13:00 IST |
| Broken Phase 1 level | 25,776.10 |
| Phase 2 index entry | 25,864.55 |
| Strike used by the recorded gate | **25,800**, nearest to the broken level on the 50-point grid |
| Recorded CE gate at 13:00 IST | **PASS**, put OI minus call OI **+45.73 lakh**, threshold **12 lakh** |
| Strike nearest to the entry price | **25,850** |
| What the trace establishes about 25,850 | Its OI and gate outcome are unknown from this record. |

The first screen should make the 50-point difference visible and explain it. The 13:00 observation belongs on the chart at its own time. The candle shows that the index crossed the entry, but the exact second of that crossing is unknown. Let the reviewer ask whether **25,850 should also have been checked** and inspect its evidence if available. Keep the recorded result visible when the reviewer changes the rule.

## Strike comparison

1. **Reproduce the current rule.** Pass the broken level, setup side, original settings and complete input ladder to `evaluate_oi_gate` in `nifty_three_phase.py`. The gate rounds half-up to the strike grid and applies the configured offset. One reference strike supplies the directional OI difference. CE uses put minus call, PE uses call minus put, and equality passes the threshold. The optional put/call ratio (PCR) uses the supplied ladder. An absent target blocks under the default exact-match setting. With fallback enabled the engine uses the closest available strike, choosing the lower strike on a tie.
2. **Show how each row participated.** Display the target, the row actually used for the difference, rows contributing to ladder PCR, and nearby strikes shown for review. A missing target still gets a row with a reason. Keep the full ladder behind the view so filtering the table cannot change the answer. Label the OI reference strike explicitly. A claim about an option contract actually bought would require execution evidence.
3. **Give “should have considered” a testable meaning.** Pin the actual reference and the strike nearest to the index entry, even when far apart. Initially show one strike step on either side of entry ATM (at the money). Let the reviewer select one or more expected strikes, identify a preferred reference if applicable, and record why. Offer a named “use entry price” comparison that changes only the anchor and reruns the same gate. Compare actual and expected sets directly, including missing and extra strikes. Offer “insufficient evidence” when appropriate.

## Delivery sequence

| Milestone | Implementation | Acceptance check |
| --- | --- | --- |
| **1. Offline case and gate** | Add `services/phase3_lab.py` with a versioned case and a runner around the production gate. Import the example trace and its real index bars. Add a separate deterministic synthetic ladder fixture where 25,800 and 25,850 produce opposite decisions. Retain raw leg values, normalized OI in lakh and any missing-leg flags. | The real case reproduces the recorded summary as captured evidence. The synthetic case runs offline, identifies both strikes and explains the changed decision with the two OI differences. |
| **2. Chart and strike inspector** | Add a sibling dashboard page through `app.py` and `templates/index.html`. Follow the Phase 2 Lab case picker, Lightweight Charts playback and candle stepping. Use one cursor for the NIFTY candlesticks, chain table and selected CE/PE premium chart. Mark broken level, entry, trigger candle and OI observation. Show strike, expiry, distance to entry, put/call OI, directional difference, evidence time and role. Plot premium candles when supplied and show a gap when they are missing. | Selecting 25,850 opens that expiry's contract chart. Moving the cursor back before an observation removes it from the table. Index, premiums and OI each show their own data source. |
| **3. Expectations and reruns** | Add Lab endpoints for cases, runs, expectations, reviews and run comparison, following the Phase 2 workflow. Save the reviewer’s expected set, preferred reference, expected gate and rationale. Store the actual output, strategy fingerprint, settings, input-data hash and case revision with each run. Use a Phase 3 state namespace and the existing atomic persistence pattern. | Reopen a saved review and see the same evidence. Compare baseline and rerun on identical inputs. Editing data or settings creates a new case revision. Later market data cannot overwrite the reviewed run. |
| **4. Historical option charts and OI** | Add file import first, then an optional Upstox adapter. Start with one session and expiry, discover actual CE/PE contract keys, fetch one-minute option candles for the comparison strikes, and cache OHLC, volume and OI by contract and interval. Extend coverage to the required ladder when a case uses PCR or nearest-available fallback. | Import a paired CE/PE sample, verify timestamps and units, and replay it offline. Resolve the correct contract across expiry rollover. If provider access or a leg is missing, show exactly which comparison can still be made. |
| **5. Capture future decisions** | At the desk point that already holds the gate rows, optionally persist the input ladder once per snapshot with expiry, source time, capture time, effective settings and a content hash. Link setup ID, track, decision stage and run to that snapshot. | Two setups sharing a snapshot can both replay it. A later desk poll cannot change the chain attached to an earlier decision. |

## Historical data and time alignment

- **Start with the local chart.** Use `data/NIFTY50_minutes5.csv` for the underlying and import trigger context from `services/nifty_trace.py`. Existing traces store gate summaries and observation times. A summary can substantiate its recorded reference and result, while neighboring strikes need their own observations. The desk's existing replay in `services/nifty_desk.py` also provides deterministic synthetic OI for labeled practice cases.
- **Keep option OI during import.** The generic loader in `data_loader.py` drops the OI column. Use an option-specific import path and keep the existing equity candle format intact. Upstox documents expired-contract lookup by expiry and per-contract historical candles with OHLC, volume and OI. Its expired-instrument endpoints require Upstox Plus. Validate access and coverage with one CE/PE pair before expanding the adapter. A timestamped CSV fixture can use the same schema. [Expired option contracts](https://upstox.com/developer/api-documentation/get-expired-option-contracts/) · [Expired historical candles](https://upstox.com/developer/api-documentation/get-expired-historical-candle-data/)
- **Freeze the decision time.** Store session, expiry, side, track, stage, index entry and both candle boundaries in IST. For reconstructed evidence, admit only observations available by the cutoff from the same session and expiry. Upstox timestamps identify the start of a candle, so its closing premium and OI become eligible only after the interval completes. If only a trigger bar is known, use the last completed observation before that bar for an intrabar comparison, and offer a separately labeled bar-close comparison. Display the age of each reading. [Candle timestamp and fields](https://upstox.com/developer/api-documentation/get-expired-historical-candle-data/)
- **Identify where each result came from.** Use explicit labels for recorded gate, reconstructed historical result and synthetic experiment. Retain the source trace’s late-observation flag. Keep missing OI distinct from a genuine zero even when the production adapter normalizes a missing leg to zero. With a partial historical chain, report exact-strike arithmetic where supported and mark any fallback or PCR conclusion requiring unseen rows as indeterminate.

## Release checks

- Seed a separate synthetic CE case using the two anchor prices from the first case. At 25,800, put OI of 27 lakh and call OI of 16 lakh give **+11 lakh → BLOCK**. At 25,850, 36 lakh and 20 lakh give **+16 lakh → PASS** at the same 12 lakh threshold. These expected outputs were checked against the current engine. Include a short, labeled synthetic premium series for each strike so clicking between the two exercises the chart offline.
- Check CE and PE arithmetic, threshold equality, half-step rounding, nonzero offset, an absent target with exact matching, a fallback tie, and PCR enabled with zero or incomplete call OI. Compare computed baseline results directly with the production gate.
- Verify that a future candle, late snapshot, different expiry or later session cannot supply entry-time evidence. Scrubbing forward and backward must restore the same rows and chart values.
- Save a verdict with two expected strikes, rerun the frozen case, and show whether the selected reference, candidate set or PASS/BLOCK result changed. Show “Phase 3 not reached” for a setup with no trigger.

**First usable release:** milestones 1–3. A reviewer can already investigate the real 12:55 setup, see exactly where its evidence ends, and test a different strike rule on a repeatable fixture. Milestone 4 adds historical premium and OI comparisons for past entries. Milestone 5 makes future entries reproducible from the desk’s own inputs.
