# NIFTY 3-Phase — Testing Plan

**Status:** implemented and executed on 21 Nov 2026
**Scope:** the Pine Script v6 indicator `NIFTY 3-Phase Strategy [P1 Levels + P2 BOS + P3 OI]`, its Python port, the NIFTY 50 OI page, and the historical replay.
**Verdict of the first pass:** the code is testable and deterministic, but the baseline pattern **does not show a positive edge** after the replay assumptions. Do not trade it live on the strength of this sample.

> Research / alert only. Nothing in this project places, modifies or cancels an order.

---

## 1. What is under test

| Artifact | File | Purpose |
|---|---|---|
| Pine indicator | pasted script (v6) | Original strategy definition |
| Python port | `nifty_three_phase.py` | Faithful Phase 1/2/3 engine + replay |
| OI helpers | `nifty_oi.py` | Upstox option contracts / chain, max pain, Pine ladder export |
| NIFTY page | `nifty_live_desk.py` | Live chart, OI chain, 3-phase state, replay desk |
| CLI replay | `run_nifty_backtest.py` | Reproducible historical run, grid, CSV/JSON |
| Unit tests | `tests/test_nifty_three_phase.py` | Levels, patterns, OI gate, exits, no-lookahead |
| OI tests | `tests/test_nifty_oi.py` | Parser, max pain, ladder units, expiry logic |
| UI tests | `tests/test_nifty_live_desk.py` | AppTest live render + replay stepping |

The Python engine is the reference implementation for testing. Pine itself cannot be executed offline; TradingView remains the final runtime check.

---

## 2. Test strategy

Use a pyramid, cheapest and most deterministic first:

```
        ┌──────────────────────────────┐
        │ 9. Paper trading / parity    │  weeks, real alerts
        ├──────────────────────────────┤
        │ 8. Pine vs Python reconcile  │  same session, same bars
        ├──────────────────────────────┤
        │ 7. Live OI page validation   │  snapshot, rollover, errors
        ├──────────────────────────────┤
        │ 6. Statistical robustness    │  IS/OOS, walk-forward, grid
        ├──────────────────────────────┤
        │ 5. Historical replay         │  fixed exits, costs, R metrics
        ├──────────────────────────────┤
        │ 4. Phase 3 OI truth table    │  ladder / two-value / off
        ├──────────────────────────────┤
        │ 3. Phase 2 state machine     │  CE/PE scenarios + edges
        ├──────────────────────────────┤
        │ 2. Phase 1 ladder            │  geometry, merge, spacing, lookahead
        ├──────────────────────────────┤
        │ 1. Static Pine review        │  inputs, security, repaint, units
        └──────────────────────────────┘
```

Every lower layer must stay green before a higher-layer result is believed.

---

## 3. Layer 0 — Static Pine review

This is a code review, not a compile: TradingView is the only Pine runtime.

### 3.1 Confirmed logic

- **Phase 1** builds a geometric bisection tree for weekly/daily/micro anchors, snaps nodes to a pivot histogram, merges confluences inside `mergeTol`, keeps the strongest nodes at least `minGap` apart, then adds pins and AUX midpoints.
- **Phase 2** implements the intended sequence: breakout → pullback that retests the level → break of the pullback candle. `pbTol = 40` is the maximum pullback reclaim for both the **wick** and the **close** (`pb_close_tol = pb_tol = 40`). A valid pullback is evaluated before the `invalBuf` reset. `maxWaitTrig = 0` (default) allows unlimited trigger attempts after the pullback until invalidation/EOD; a positive value caps the attempts.
- **Phase 3** compares `PutOI − CallOI` (CE) or `CallOI − PutOI` (PE), checks the level-to-strike distance, and optionally PCR.
- `request.security` is used without `lookahead`, so historical higher-timeframe values come from completed periods. The Python port mirrors that with completed daily/weekly bars only.
- `varip` is used only for the live state machine; historical replay is not affected.
- `barstate.isconfirmed` / `islastconfirmedhistory` keep the default alerts non-repainting.

### 3.2 Findings / caveats

| # | Finding | Impact | Action |
|---|---|---|---|
| P1 | `buildWindow` only builds the ladder for the **last `buildDays` days** of the chart | On a long chart, earlier signals have no levels | Python replay builds all history by default; `respect_build_window=True` reproduces Pine |
| P2 | `entryTiming = "Intrabar"` alerts on a wick that may close back inside the candle | Repainting alerts | Python research/replay stays on **Bar close**; the live desk exposes an **Intrabar / Bar close** selector (defaults to Intrabar and remembers the choice per browser) |
| P3 | Phase 3 is manual in Pine (ladder or two values); no live option chain | Operationally stale quickly | NIFTY page generates a chain ladder; paste it before the session |
| P4 | OI unit is **lakh contracts** in the Pine tooltip; Upstox returns raw OI | 100,000× mistakes | `nifty_oi.py` divides by 100,000; the page labels everything “L” |
| P5 | The dashboard `P3 Put-Call diff` always shows Put−Call, even for PE | Misleading for PE | Treat the page's side-specific diff as authoritative |
| P6 | The dashboard OI line uses the CE reference strike for both sides | PE reference can differ | Page shows the side-specific gate result |
| P7 | `oiMode = "Two OI values"` ignores PCR | Expected; documented | No change |
| P8 | Session is `0920–1500`; Pine can still hold a state after 15:00 | No new entries after 15:00, existing state resets next day | Keep as is; square-off is a broker/trader decision |
| P9 | No exit engine in Pine — only drawn boxes | Backtest needs explicit assumptions | Fixed stop / R target / 15:15 square-off in Python |

**Pine runtime checklist before trusting it:** load on NIFTY 5m, Asia/Kolkata, extended hours off; verify the first bar of a session rebuilds the ladder once; verify no alert fires outside 09:20–15:00; compare the alert timestamp of a known setup against the Python signal table.

---

## 4. Layer 1 — Translation tests

`tests/test_nifty_three_phase.py`

| Test | What it pins |
|---|---|
| `test_geometric_tree_shape_and_means` | depth-`d` tree has `2**d + 1` points; each midpoint is `sqrt(x*y)`; bad range returns empty |
| `test_tag_merge_and_strength` | W/D/M/P merge order and strength ordering |
| `test_ladder_min_gap_and_confluence` | shared weekly/daily anchors merge; no two kept levels closer than `minGap` |
| `test_pins_and_aux` | `B=` forces a major; `L1=` replaces the nearest level; AUX pin survives |
| `test_no_lookahead_ladder` | a ladder built today is bit-identical when future candles are appended |
| `test_patterns_have_no_lookahead` | appending future candles does not change earlier Phase-2 signals |
| `test_respect_build_window` | Pine's `buildDays` window skips ladder builds before the window |

The no-lookahead test is the most important one: it catches accidental use of future daily/weekly bars or future pivots.

---

## 5. Layer 2 — Phase 1 (ladder)

### 5.1 Determinism

Build the same day twice from the same data. The level list (price, tag, depth, touches, major) must be identical. The test suite covers this implicitly through the replay determinism test.

### 5.2 Inputs that need spot checks

| Input | Check |
|---|---|
| `macroWeeks` | 52 completed weeks, not 52 calendar weeks with a partial current week |
| `dailyDays` | 60 completed sessions, current session excluded |
| `microBars` | includes the current bar, like `ta.highest(high, microBars)` |
| `snapRadius` | a snap only happens when the target bin has ≥ `minSnapTouches` |
| `mergeTol` | two different-timeframe nodes within tolerance merge, tags combine |
| `minGap` | strongest wins; a weaker level inside `minGap` is dropped |
| `pins` | replace inside `pinMaxDist`, otherwise append |
| `viewRange` | levels beyond `viewRange + 500` are dropped |
| `buildDays` | Pine's window; Python default is all history |

### 5.3 Manual reconciliation

Pick 3 sessions. On TradingView, screenshot the lines and labels. Compare the page's table. Any level that exists in one and not the other should be explained by one of the inputs above before moving on.

---

## 6. Layer 3 — Phase 2 (state machine)

Scenario tests already encoded:

| Scenario | Expected |
|---|---|
| Green breakout above level → red pullback holds → green trigger breaks pullback high | one CE signal; entry = close; stop = pullback low − `invalBuf`; target = entry + R × risk |
| Red breakdown → green pullback → red trigger breaks pullback low | one PE signal |
| Green PE pullback wick/close reclaims above the level by ≤ `pbTol=40` | valid pullback; next red candle can trigger |
| Green PE pullback closes more than `pbTol=40` above the level | not a pullback; invalidation applies |
| Neutral candle between pullback and trigger with `maxWaitTrig=1` (explicit cap) | no signal |
| Close back beyond level ± `invalBuf` on a non-pullback candle | state resets; no signal |
| Pullback stays too far above the level with `requireRetest=True` | no signal |
| Pattern outside 09:20–15:00 | no signal |
| A second breakout on the *same* level inside `cooldownBars` | suppressed |
| A different level's breakout while another level is cooling | detected (per-level cooldown) |
| A candle crossing two levels where the extreme one is cooling | the eligible level is selected |
| A trigger blocked by the OI gate or by `minRiskPts` | no cooldown armed |
| Cooldown opened on the previous session | cleared on the new session |
| Same bar touches stop and target | stop first (conservative) |
| Gap through stop | fill at the open, worse than −1R |
| Entry near 15:15 | square-off at the next bar open |

**Pullback reclaim rule (updated Nov 2026):** `pbTol = 40` allows both the
pullback **wick** and the pullback **close** to reclaim beyond the broken level
(`pb_close_tol = pb_tol = 40`); a valid pullback is checked before the
invalidation reset. `maxWaitTrig = 0` (the new default) removes the one-bar
trigger deadline: after the pullback, the setup keeps trying until it triggers,
invalidates or the session ends. Example: 26 Nov 2026, PE breakdown below
25,942.45 at 11:05; the 11:10 green candle had a low of 25,929.25, a high of
25,957.15 and a close of 25,956.30 (13.85 above the level, within the 40-point
reclaim allowance), so it is a valid pullback. The 11:15 red candle triggers
the PE at 25,928.25 in intrabar mode. The previous
`min(pb_tol, inval_buf) = 5` close cap invalidated this setup; that cap was
removed. The `maxWaitTrig=0` change matters when the trigger does not arrive on
the first candle after the pullback: the setup stays armed until
invalidation/EOD instead of expiring.

Additional cases to add when the strategy changes:

- Two breakouts on the same candle (highest level for CE, lowest for PE).
- CE and PE armed at the same time.
- Pullback candle that is also a doji (`close == open`).
- A trigger candle that closes exactly at `pbHigh + trigBuf` (strict `>` means no signal).
- Session-end `maxWait` boundaries (`i - pbBar == maxWaitTrig` vs `+1`).

### 6.1 Live desk lifecycle events

`PhaseState` now carries the Phase-2 event for the bar (`breakout`, `armed`,
`trigger`, `blocked`, `wick`, `expired`, `invalidated`). The desk uses those events to
keep the last setup visible after the state machine resets and to build the
collapsible Phase-2 log. `maxWaitTrig` now defaults to `0` (unlimited): an armed
setup keeps trying until it triggers, invalidates or the session ends. Set a
positive value to cap the attempts; the desk then logs
`setup expired · no trigger within N bar(s)` if the cap is exceeded, rather than
showing *Idle* with no trace of the setup.

The **trigger basis** is separate from the wait window:

- **Intrabar (wick break)** — fires when the candle's wick trades through
  `pullbackHigh + trigBuf` / `pullbackLow − trigBuf`; entry is the level. This
  is the default on the live desk and matches the Pine alert behaviour, but it
  can be a false break if the candle closes back inside.
- **Bar close** — fires only when the 5-minute close clears the level (and the
  candle is green/red when that filter is on). Research and replay use this.
  When the wick breaks but the close does not confirm, the desk logs a `WICK`
  event at that bar and keeps the setup armed until it expires or invalidates.

Example: 23 Nov 2026, PE armed at 12:30 with `pbLow = 25,501.75`. The 12:35
candle traded down to 25,497.90 (wick through 25,500.75) but closed at
25,509.80. Bar-close mode logged `wick broke 25,500.75 but close 25,509.80 did
not confirm` and expired at 12:40; intrabar mode generated the PE trigger at
25,500.75 on the 12:35 bar.

### 6.2 Correlated setup traces

The **Setup Trace Log** answers a different question from the per-phase event
log: it follows one setup end to end.

| Layer | Trace data |
|---|---|
| Phase 1 | broken level, tag, support/resistance context, ladder size, build time |
| Phase 2 | breakout, pullback, trigger entry, trigger basis, wick-only break, expiry/invalidation |
| Phase 3 | gate PASS/BLOCK, strike, diff, threshold, reason, capture time and source |
| Paper | entry, exit, R multiple, reason, open/closed state |

`services/nifty_trace.py` groups the Phase-2 lifecycle events by side into
setups, joins the Phase-1 ladder metadata and evaluates the Phase-3 gate for
every trigger. Replay traces use the exact synthetic gate for the replay bar
(`source = replay`). Live traces use the live snapshot and mark it `live` when
the trigger is fresh, or `late_snapshot` when the page was opened later.
Because Upstox OI is a snapshot endpoint, the first captured gate for a trigger
is persisted and reused; a later recomputation is not allowed to overwrite it.
The store is `state/nifty_setup_traces.json`, keyed by session date, trigger
basis and OI threshold, trimmed to the last 15 sessions. The UI exports the
current day's traces to CSV.

Each lifecycle node carries `bar` (the session-local 5-minute bar index) and
`epoch` (the IST wall-clock epoch used by the chart payload), so the trace row
can be located precisely in time. On the live desk **View** zooms the chart to
the setup and overlays its Phase-1 level, pullback/trigger level, trigger entry
and gate strike plus BO/AR/TR markers. Replay Mode Studio renders the same
three-phase cards for the selected replay bar and its own Setup Trace Log:
**View** jumps the replay to the setup's completion bar and applies the same
highlight to the replay chart.

---

## 7. Layer 4 — Phase 3 (OI gate)

Truth table implemented in `test_oi_gate_*`:

| Ladder | Level | Side | Nearest strike? | Diff | Expected |
|---|---|---|---|---|---|
| 25500:60:40, 25550:55:38, 25600:30:70 | 25520 | CE | yes (25500) | +20 | PASS |
| same | 25520 | PE | yes (25500) | −20 | BLOCK |
| same | 25600 | PE | yes (25600) | +40 | PASS |
| same | 25750 | CE | no (25750 absent) | — | BLOCK (nearest strike not found) |
| same, `requireNear=False` | 25750 | CE | fallback (25600) | −40 | depends on threshold only |
| same, offset +1 | 25520 | CE | yes (25550) | +17 | PASS, ref 25550 |
| total PCR 0.98, `pcrMinCE=1.2` | 25520 | CE | yes (25500) | +20 | BLOCK (PCR) |
| two values 50/40, strike 25500 | 25520 | CE | yes (25500) | +10 | PASS |
| two values 50/40 | 25520 | PE | yes (25500) | −10 | BLOCK |
| unset two values | any | any | n/a | n/a | BLOCK, unavailable |
| off | any | any | n/a | n/a | PASS |

Operational checks:

- The ladder must be refreshed before the session; a 30-minute-old chain is a different market.
- The ladder string must contain the **exact nearest strikes** for the levels you want to trade (`oi_strike_step`, plus `oi_strike_offset`); a 100-point band is no longer used.
- Confirm Upstox OI units against NSE before changing `OI_DIVISOR`.
- Log every **BLOCK** decision. A gate that blocks winners is as important as one that blocks losers.

**Nearest-strike matching:** `_nearest_strike(level, step, offset)` rounds the
broken level to the nearest strike with half-up rounding. For example, with
`step=50`: 25018→25000, 25025→25050, 25074→25050, 25076→25100. Phase 3 looks
for that exact strike in the ladder (or matches the manual two-value strike to
it) and computes the OI diff there. `oi_strike_band` is deprecated; it is kept
on `Nifty3PConfig` so existing callers still initialise, but it no longer
affects pass/fail. Historical gate-stress tables produced with the old
100-point band must be rerun.

**Live desk threshold selector:** the 03 OI Gate Validation card exposes a
**12L / 15L** dropdown, default **12L**. The selected value is sent as
`oi_threshold` to `/api/nifty/live` and applies to live gate evaluations, the
Phase-3 event log and the correlated setup traces. Research/replay CLI defaults
remain **7L**; the live desk default is intentionally stricter.

---

## 8. Layer 5 — Historical replay methodology

### 8.1 Execution assumptions

| Assumption | Value |
|---|---|
| Signal timing | confirmed 5-minute close |
| Entry | signal candle close |
| Stop | pullback low − 5 (CE) / pullback high + 5 (PE) |
| Target | entry ± `rr_target` × risk |
| Same-bar stop & target | stop first |
| Gap through stop/target | fill at the bar open |
| Square-off | 15:15 IST (first bar at/after 15:15, at its open) |
| Overnight | no positions carried |
| Costs | 0 points by default; add `cost_points_per_side` for sensitivity |
| P&L unit | R multiple in NIFTY index points, **not option premium** |

### 8.2 Metrics

`compute_metrics` reports trades, wins/losses, win rate, total R, expectancy R, average win/loss R, profit factor, max drawdown in R, average bars held, and CE/PE counts.

### 8.3 Why R, not rupees

The strategy signals the index but trades options. Without a historical option-premium model, rupee P&L would be fiction. R answers “did the pattern pay for its risk?”; option P&L needs delta, IV, theta and slippage — a separate study.

### 8.4 Sample

- NIFTY 50 5-minute index candles: **17 Oct 2025 → 20 Nov 2026**
- 18,776 bars, 252 sessions
- Phase 3 off (no historical OI)
- Default Pine-like config: target 1.5R, max wait 1 bar, cooldown 5 bars, min gap 100

---

## 9. Baseline result (first pass)

| Metric | Value |
|---|---|
| Trades | **190** |
| Win rate | **39.0%** |
| Total R | **−3.69R** |
| Expectancy | **−0.019R / trade** |
| Profit factor | **0.966** |
| Max drawdown | **17.54R** |
| CE / PE | 99 / 91 |
| First half | +4.17R |
| Second half | **−7.87R** |

**Interpretation:** at a 1.5R target the break-even win rate is 40%. The sample delivered 39.0%, so the edge is negative before costs, and the second half deteriorated. This is a *falsification* result, not a green light.

### 9.1 Robustness grid

| Target R | Max wait | Trades | Win % | Total R | Expectancy | PF |
|---:|---:|---:|---:|---:|---:|---:|
| 1.5 | 1 | 190 | 39.0 | −3.69 | −0.019 | 0.966 |
| 1.5 | 2 | 318 | 38.7 | −7.00 | −0.022 | 0.962 |
| 2.0 | 1 | 190 | 32.6 | −10.43 | −0.055 | 0.913 |
| 2.0 | 2 | 318 | 34.0 | −2.48 | −0.008 | 0.987 |
| 2.5 | 1 | 190 | 31.1 | −0.14 | −0.001 | 0.999 |
| 2.5 | 2 | 318 | 30.8 | −1.68 | −0.005 | 0.992 |

No variant clears a credible edge. The grid also shows how sensitive the result is to the exit assumption — a warning against fitting the target to this sample.

### 9.2 What this does not prove

- It does not prove the Pine alerts are wrong; the replay assumes bar-close entries and fixed exits.
- It does not model option premiums, bid/ask, IV crush, theta or lot-size granularity.
- The sample covers one broadly trending year; regime dependence is likely.
- Phase 3 was off. A gate can only remove trades; it cannot create an edge.

### 9.3 Layer-6 results (implemented)

`run_nifty_research.py` adds the in-sample/out-of-sample split, bootstrap, walk-forward and cost sensitivity.

| Check | Result |
|---|---|
| **In-sample 60%** (114 trades) | +7.07R · win 43.0% · expectancy +0.062R · PF 1.113 |
| **Out-of-sample 40%** (76 trades) | **−10.76R** · win 32.9% · expectancy −0.142R · PF 0.767 |
| Bootstrap 90% CI, total R | **[−29.89R, +23.05R]** |
| Bootstrap P(total R > 0) | **40.9%** |
| Walk-forward OOS aggregate (163 trades) | +0.18R · expectancy +0.001R · PF 1.002 |
| Cost 0 pts/side | −3.69R |
| Cost 1 pt/side | **−16.95R** |
| Cost 2 pts/side | −30.21R |
| Cost 3 pts/side | −43.46R |

**Reading:** the in-sample edge does not survive out-of-sample; the bootstrap
interval comfortably straddles zero; walk-forward selection churns between
configurations and lands at break-even before real costs. One point per side of
slippage (very optimistic for NIFTY options) is enough to turn the sample
clearly negative. There is no statistical basis to call this an edge.

Walk-forward folds also show the selection problem: the best training
configuration often flips, and several test months are negative. That is what
overfitting looks like, not what a robust edge looks like.

The research script is reproducible with:

```bash
python run_nifty_research.py --days 400 --walk-forward
```

It writes `results/NIFTY50_3phase_research.json`.

### 9.4 Scenario simulation (live 2.7-year sample)

`run_nifty_scenarios.py` extends the sample to the full cached 2.7 years and
splits it by trend/VIX regime, then runs synthetic regimes, OI gate stress and
an option-premium simulation.

| Layer | Result |
|---|---|
| Live 2.7 years (47,715 bars, 640 sessions) | **491 trades · 37.3% win · −43.40R · PF 0.852** |
| Best live regime (Range · Low vol) | −1.81R · expectancy −0.014R |
| Worst live regime (Bear · Low vol) | **−15.56R · expectancy −0.362R · PF 0.477** |
| Synthetic regimes | 8 of 9 negative on the mean; live bootstrap positive mean / negative median |
| OI gate stress | every passed subset still negative; gate only reduces the loss |
| Option P&L, 1-day ATM at live IV | +₹19.9k per lot over 491 trades |
| Option P&L, 2-day ATM | −₹11.7k per lot |
| Option P&L, 5-day ATM | **−₹51.4k per lot** |

The full methodology, tables and caveats are in
[`docs/NIFTY_3PHASE_SCENARIO_SIM.md`](NIFTY_3PHASE_SCENARIO_SIM.md).

**Combined conclusion:** no live regime, synthetic regime, OI shape or option
expiry produces a robust positive result. The pattern is not ready for capital.

```bash
python run_nifty_scenarios.py --seeds 10 --synth-days 30
```

---

## 10. Layer 6 — Statistical robustness

Implemented in `nifty_research.py` / `run_nifty_research.py`:

- [x] **Out-of-sample split** (60/40 chronological)
- [x] **Bootstrap** (10,000 resamples, 90% interval)
- [x] **Walk-forward** (120-day train / 30-day test, config selected from a 4-cell set)
- [x] **Cost sensitivity** (0/1/2/3 points per side)

Still to do before any capital decision:

1. **Walk-forward variants.** The current walk-forward selects from only four exit/wait configurations. Add entry filters (breakout buffer, pullback tolerance) and a proper nested selection.
2. **Multiple-testing correction.** The 4–6-cell grid is small, but every extra variant increases the chance of a false positive. Pre-register the primary configuration (Pine defaults) and treat the rest as diagnostics.
3. **Regime analysis.** Split by trend/range, volatility buckets, day-of-week, and expiry week. A pattern that only works in one regime is a regime bet.
4. **Option-premium study.** Use a Black–Scholes approximation or historical option candles (if available) to translate index R into premium P&L. Include delta and IV changes.
5. **Trade overlap accounting.** CE and PE can both fire; decide whether capital is shared. Report capital-normalised return, not only R sums.
6. **Longer sample / more instruments.** One year of one index is a small sample. Extend to 3–5 years and to BANKNIFTY as a robustness check (the Pine anchors are NIFTY-specific, so use the same rules with adjusted anchors).

---

## 11. Layer 7 — Live desk validation

`tests/test_nifty_live_desk.py` renders the real `app.py` with live loading disabled, then injects a fixture chain.

Checks:

- Live page renders with cached candles and a fixture chain: ticker strip, CALLS/PUTS chain table, all three phase cards, event log and paper panel.
- Replay page renders and the **Step** button advances the bar index; the chart, synthetic OI and phase state update.
- Scenario OI is deterministic and directionally correct (put-buildup makes Put OI > Call OI at ATM, and vice versa).
- The replay builder produces 75 state snapshots for a session.
- No `st.exception`.
- Live smoke (`NIFTY_OI_LIVE=1` in `tests/test_nifty_oi.py`) fetches the nearest expiry and asserts >20 strikes, positive spot, PCR, max pain.

Operational checks before relying on the page:

- **Forming candle:** the current 5-minute candle must be excluded from Phase 2/3; the page drops it until the interval closes.
- **Expiry rollover:** after expiry, the old chain disappears; the page must fetch a new expiry, not keep stale rows.
- **Token failure:** missing/expired token shows a warning, not a traceback; the chart and phase cards still render from cache.
- **Unit sanity:** total Put OI should be in the same order of magnitude as the NSE chain; a 100× jump means the divisor is wrong.
- **Max pain sanity:** max pain should usually sit near spot, not at the far edge of the chain. If it is at an edge, the OI payload is probably incomplete.
- **Time stamp:** the page shows the chain fetch time and last closed candle; a stale timestamp is a red flag.
- **No auto-retry storm:** a failed chain fetch waits 120 s before retrying (unless the user clicks Refresh now).
- **OI Δ semantics:** the table's Δ is tick-to-tick between polls, not every exchange tick; the hover title also shows the day change.

---

## 12. Layer 8 — Pine vs Python reconciliation

Do this on 20 sessions with known alerts.

1. Export Pine alert timestamps and prices (TradingView alert log).
2. Export Python signals: `results/NIFTY50_3phase_trades.csv`.
3. Match on session + side + level (tolerance 0.01).
4. Classify mismatches:
   - **Missing in Pine** → build-window, session, or `maxWait` difference.
   - **Missing in Python** → data gap, anchor difference, or bar timestamp alignment.
   - **Different level** → weekly/daily anchor or snap/merge difference.
   - **Different entry** → bar-close vs intrabar mode.
5. Acceptance: ≥95% of signals match on timestamp and side; 100% of unmatched signals have a documented cause.

Do not proceed to paper trading with unexplained mismatches.

---

## 13. Layer 9 — Paper-trading protocol

- 4–6 weeks, no orders, alerts only.
- Keep a daily log: signal time, side, level, entry/SL/target, gate result, whether you would have taken it, outcome.
- Record every **blocked** signal. Compare blocked vs passed outcomes.
- Re-run the replay on the same period and compare the trade list.
- Track alert latency (Pine alert → your decision) and data staleness.
- Stop the experiment if a parity bug is found; fix and restart the clock.

---

## 14. Acceptance criteria

### Engineering (must all pass)

- [x] `tests/test_nifty_three_phase.py` all green
- [x] `tests/test_nifty_oi.py` all green (live smoke optional)
- [x] `tests/test_nifty_live_desk.py` all green
- [x] No-lookahead ladder test green
- [x] Deterministic replay (same data → same trades)
- [x] OI gate truth table green
- [x] Page renders without network and with a fixture chain
- [x] No order endpoint imported or called

### Research (not yet met)

- [x] 60/40 in-sample / out-of-sample split reported
- [x] Bootstrap confidence interval reported
- [x] Walk-forward selection run
- [x] Cost sensitivity run
- [ ] Positive **out-of-sample** expectancy after costs
- [ ] Profit factor > 1.2 out-of-sample
- [ ] Max drawdown within the risk budget
- [ ] Results stable across the parameter grid (not one lucky cell)
- [ ] ≥95% Pine/Python signal parity
- [ ] 4–6 weeks of paper trading with a complete log
- [ ] Option-premium P&L study completed

**Current status: engineering green, research red.** The baseline is slightly negative before costs, clearly negative out-of-sample, and materially negative once 1 point per side is charged. Keep this as an alert/research tool until the research gates are met.

---

## 15. Commands

```bash
# Offline engine + OI tests
python tests/test_nifty_three_phase.py
python tests/test_nifty_oi.py

# Real read-only OI smoke test (PowerShell)
$env:NIFTY_OI_LIVE="1"
python tests/test_nifty_oi.py

# UI render + replay test (AppTest)
python tests/test_nifty_live_desk.py

# Historical replay on NIFTY 50 5m
python run_nifty_backtest.py --days 400

# Robustness grid
python run_nifty_backtest.py --days 400 --grid

# In-sample / out-of-sample, bootstrap, walk-forward, costs
python run_nifty_research.py --days 400 --walk-forward

# Multi-regime simulation: live regimes, synthetic paths, OI stress, option P&L
python run_nifty_scenarios.py --seeds 10 --synth-days 30

# Offline synthetic smoke test
python run_nifty_backtest.py --synthetic

# The app (new page: 🇮🇳 Nifty Live Desk)
python app.py
```

Outputs:

- `results/NIFTY50_3phase_trades.csv`
- `results/NIFTY50_3phase_summary.json`
- `results/NIFTY50_3phase_grid.csv`
- `results/NIFTY50_3phase_research.json`

---

## 16. Open questions

1. Does the user intend to trade **index futures**, **options**, or only use this as a directional filter? The exit model changes completely.
2. Which Pine inputs are considered fixed doctrine, and which may be optimised? `minGap=100` looks doctrinal; `maxWaitTrig` now defaults to `0` (unlimited) and may need tuning; `rrTarget` is an exit assumption, not part of the original pattern.
3. Is the Phase-3 gate intended as a **veto** or as a **ranking score**? The current code is a hard veto.
4. Should CE and PE share capital? The current replay treats each signal independently.
5. Can historical option-chain snapshots be sourced elsewhere (NSE bhavcopy / vendor)? Without them, Phase 3 can never be backtested honestly.
