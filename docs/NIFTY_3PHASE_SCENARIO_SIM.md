# NIFTY 3-Phase — Scenario Simulation

**Question:** how does the strategy behave in different market regimes, OI
shapes and option-premium environments, using live data where it exists and
synthetic data only where history is unavailable?

**Short answer:** the live sample and every synthetic regime are negative or
break-even before costs. The OI gate can filter trades but does not create an
edge. Option-premium P&L is dominated by theta and IV, not by the pattern.

> Research only. Nothing here places an order.
>
> **Rule update (Nov 2026, amended Dec 2026):** pullback **wick depth is
> unrestricted**, but the **close** must stay on the broken side of the level.
> A PE pullback may wick above the level but must not close above it (CE mirror:
> must not close below). The Dec 2026 Phase 2 Lab case #5 (`pe_reclaim`)
> revision retired the old 50-point reclaim tolerance; a close through the
> level invalidates the setup. `maxWaitTrig` now defaults to `0` (unlimited
> attempts after the pullback until invalidation/EOD). The numbers below were
> produced before these changes; rerun the simulation before comparing new
> results.

---

## 1. Data used

### Live

| Source | Coverage |
|---|---|
| NIFTY 50 5-minute candles (`NSE_INDEX|Nifty 50`) | **47,715 bars** · 26 Feb 2024 → 20 Nov 2026 · **640 sessions** |
| India VIX daily (`NSE_INDEX|India VIX`) | 815 sessions · Aug 2023 → Nov 2026 |
| Upstox option chain | expiry **23 Nov 2026** · spot **25,800.60** · 158 strikes · ATM IV **11.98%** |

The live 5m file is cached at `data/NIFTY50_LONG_minutes5.csv`; VIX at
`data/INDIAVIX_days1.csv`.

### Synthetic (because history does not exist)

| Missing history | Replacement |
|---|---|
| Historical option-chain OI | Scenario-shaped OI surfaces centred on each signal level, scaled from the live ATM OI |
| Historical implied-vol paths | Constant IV per trade from the live ATM IV, plus −20% / 0 / +20% shocks |
| Markets that did not happen (strong bear, high-vol range, gap shocks) | Paths calibrated from the live 5-minute volatility profile; plus a block-resampled *live* path |

---

## 2. Method

### 2.1 Live regime split

For each live session:

- **Trend** — `Bull` if close > 20-day SMA and 20-day return > +2%; `Bear` if
  close < SMA and 20-day return < −2%; otherwise `Range`.
- **Volatility** — `High vol` if India VIX ≥ its rolling 60-day median,
  otherwise `Low vol`.
- Trades are assigned by **entry date**; metrics are aggregated per regime.

This is an **ex-post** description, not a predictive filter.

### 2.2 Synthetic paths

Nine scenarios, each generated from a live-calibrated 5-minute volatility
profile:

| Scenario | Drift/day | Vol/day | Special |
|---|---:|---:|---|
| Bull · low vol | +0.35% | 0.55% | — |
| Bull · high vol | +0.35% | 1.50% | — |
| Bear · low vol | −0.35% | 0.55% | — |
| Bear · high vol | −0.35% | 1.50% | — |
| Range · low vol | 0% | 0.60% | mean-reverting |
| Range · high vol | 0% | 1.50% | mean-reverting |
| Gap shocks | 0% | 1.20% | 8% of sessions gap ±1.5% |
| Expiry pin | 0% | 0.90% | afternoon pull to nearest 50 strike |
| Live 5m bootstrap | live | live | resamples complete live sessions |

Ten seeds × 30 sessions per scenario (2,250 bars each).

### 2.3 OI gate stress

Historical strike-level OI is not available. For each historical signal:

1. Take the **live ATM OI scale** (median Call/Put OI within four strikes).
2. Build a 17-strike surface centred on the signal's level.
3. Shape it as one of: balanced, mild put, mild call, put-heavy, call-heavy,
   unwind, ATM pin, extreme put, extreme call.
4. Run the Phase-3 gate with a 7-lakh threshold and nearest-strike matching
   (50-point step).
5. Recompute the R metrics of the passed trades.

This measures **gate sensitivity**, not historical OI accuracy.

### 2.4 Option-premium simulation

Each index trade is repriced as a long CE or PE:

- Black–Scholes, `r = 6.5%`, European.
- Strike = ATM ± `strike_offset × 50` (CE above, PE below).
- Expiry scenarios: 1 / 2 / 5 days.
- IV scenarios: live ATM IV × (1 − 20%), live, × (1 + 20%).
- Entry at ask, exit at bid; 1% spread; **1 lot = 75**.
- IV is constant per trade; historical IV paths are unavailable.
- P&L is per lot and is **not** capital-normalised; trades can overlap.

---

## 3. Live results

### Overall

| Metric | Value |
|---|---:|
| Trades | 491 |
| Win rate | 37.3% |
| Total R | **−43.40R** |
| Expectancy | **−0.088R** |
| Profit factor | **0.852** |
| Max drawdown | 49.67R |
| CE / PE | 256 / 235 |

### By trend and VIX regime

| Regime | Days | Trades | Win % | Total R | Expectancy | PF |
|---|---:|---:|---:|---:|---:|---:|
| Bull · Low vol | 80 | 46 | 37.0 | −3.91 | −0.085 | 0.857 |
| Bull · High vol | 89 | 72 | 36.1 | −10.20 | −0.142 | 0.778 |
| Range · Low vol | 207 | 133 | 39.1 | −1.81 | −0.014 | 0.976 |
| Range · High vol | 121 | 101 | 42.6 | −1.99 | −0.020 | 0.964 |
| **Bear · Low vol** | 44 | 43 | **25.6** | **−15.56** | **−0.362** | **0.477** |
| Bear · High vol | 99 | 96 | 35.4 | −9.93 | −0.103 | 0.828 |

**No regime is positive.** The worst cell is a low-volatility bear tape: the
pattern keeps buying failed breakouts while the index bleeds.

---

## 4. OI gate stress

| Scenario | Passed | Pass rate | Passed R | Expectancy | PF | Δ vs Phase 3 off |
|---|---:|---:|---:|---:|---:|---:|
| **Off** | 491 | 100% | **−43.40** | −0.088 | 0.852 | 0.00 |
| Balanced | 0 | 0% | 0.00 | 0.000 | — | +43.40 (no trades) |
| Mild put | 179 | 36.5% | −14.37 | −0.080 | 0.865 | +29.03 |
| Mild call | 167 | 34.0% | −14.61 | −0.087 | 0.853 | +28.79 |
| Put-heavy | 256 | 52.1% | −26.13 | −0.102 | 0.830 | +17.27 |
| Call-heavy | 235 | 47.9% | −17.27 | −0.073 | 0.875 | +26.13 |
| Unwind / pin | 0 | 0% | 0.00 | 0.000 | — | +43.40 |
| Extreme put | 256 | 52.1% | −26.13 | −0.102 | 0.830 | +17.27 |
| Extreme call | 235 | 47.9% | −17.27 | −0.073 | 0.875 | +26.13 |

**Reading:** every filtered subset is still negative. The gate's apparent
"improvement" is simply that it removes losing trades; it never produces a
positive subset. A balanced or pin-shaped book blocks everything, and a
one-sided book selects one direction that is also losing.

---

## 5. Synthetic regime paths

10 seeds × 30 sessions per scenario.

| Scenario | Trades (mean) | Win % | Mean R | Median R | P10 | P90 | % positive | PF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Bull · low vol | 24.4 | 39.4 | −0.46 | −0.24 | −6.00 | +2.30 | 50% | 0.975 |
| Bull · high vol | 39.3 | 38.5 | −2.00 | −1.52 | −11.36 | +6.77 | 30% | 0.951 |
| Bear · low vol | 22.2 | 38.3 | −1.21 | −2.05 | −4.88 | +3.10 | 40% | 0.949 |
| Bear · high vol | 41.0 | 36.2 | −5.28 | −3.98 | −14.95 | +2.54 | 20% | 0.851 |
| Range · low vol | 25.4 | 34.6 | −4.02 | −3.80 | −8.88 | +0.01 | 10% | 0.773 |
| Range · high vol | 45.1 | 34.3 | −6.66 | −6.76 | −17.68 | +2.19 | 30% | 0.782 |
| Gap shocks | 40.5 | 41.0 | −1.40 | −0.36 | −12.05 | +7.01 | 50% | 1.074 |
| Expiry pin | 35.3 | 38.3 | −2.03 | −1.78 | −8.45 | +4.90 | 30% | 0.948 |
| **Live 5m bootstrap** | 20.3 | 42.2 | **+0.40** | **−2.08** | −6.86 | +9.76 | 40% | 1.251 |

**Reading:** the central estimate is negative everywhere except the live
bootstrap, whose **mean is positive but median is negative** — a few good paths
pull the average up. That is not a robust edge; it is path luck. High-vol range
and bear regimes are consistently worse.

---

## 6. Option-premium simulation

ATM strike, 1% spread, 1 lot (75), live ATM IV 11.98%.

| Expiry | IV shock | Total P&L | Return on premium | PF |
|---:|---:|---:|---:|---:|
| 1 day | −20% | **+₹57,183** | +3.16% | 1.16 |
| 1 day | 0 | +₹19,897 | +0.88% | 1.05 |
| 1 day | +20% | −₹9,788 | −0.36% | 0.97 |
| 2 days | −20% | +₹19,191 | +0.75% | 1.05 |
| 2 days | 0 | −₹11,661 | −0.37% | 0.97 |
| 2 days | +20% | −₹36,521 | −0.96% | 0.91 |
| 5 days | −20% | −₹25,133 | −0.62% | 0.94 |
| 5 days | 0 | **−₹51,394** | −1.02% | 0.87 |
| 5 days | +20% | −₹73,491 | −1.22% | 0.82 |

**Reading:** the index pattern's small negative R becomes a large negative
rupee result as expiry lengthens and theta accumulates. The only positive cell
is a 1-day option with a 20% IV markdown — a very narrow, fragile assumption.
This is not a viable option-selling/buying edge on its own.

---

## 7. What the simulation says

1. **The pattern is not regime-independent.** It loses in every live regime;
   the least-bad cells are quiet ranges, and the worst is a low-vol bear.
2. **The OI gate is a filter, not an edge.** It can cut the loss by removing
   trades, but every surviving subset is negative.
3. **Synthetic regimes agree with live data**: no robust positive scenario.
   The live bootstrap's positive mean is a path-luck artifact (negative median).
4. **Option P&L is dominated by theta and IV**, not by the signal. A 1-day
   option hides the negative edge; a 5-day option compounds it.
5. **Do not promote this to live trading.** It is suitable as an alert/research
   tool and as a test bed for the OI gate, not as a stand-alone strategy.

---

## 8. Caveats

- Synthetic paths are **simulations, not forecasts**. They preserve the live
  volatility profile and some fat tails, but not real news, gaps or liquidity.
- OI stress shapes are **synthetic**. Historical strike-level OI is unavailable
  from Upstox; the test measures sensitivity, not what actually happened.
- Option pricing uses a **constant IV per trade**, no skew term structure, no
  early exercise, no dividend, and a fixed 1% spread. Real option P&L will
  differ.
- Rupee P&L is **per lot**, not capital-normalised; overlapping trades are not
  netted and no position sizing is applied.
- Regime labels are **ex-post**; using them as a live filter would introduce
  look-ahead unless the classification is frozen at the prior close.
- The live sample is one index over ~2.7 years, a mostly trending period. A
  longer sample and other indices are still needed.

---

## 9. How to run

```bash
# Full CLI simulation (the live desk's Replay mode is separate and interactive)
python run_nifty_scenarios.py --seeds 10 --synth-days 30

# Interactive live chart + OI + phase desk
python app.py
# → 🇮🇳 Nifty Live Desk
```

Outputs:

- `results/NIFTY50_scenarios_regimes.csv`
- `results/NIFTY50_scenarios_synthetic.csv`
- `results/NIFTY50_scenarios_synthetic_raw.csv`
- `results/NIFTY50_scenarios_oi_gate.csv`
- `results/NIFTY50_scenarios_option_pnl.csv`
- `results/NIFTY50_scenarios_summary.json`

The live desk's **Replay** mode uses the cached 400-day 5m file for speed; the
CLI uses the full 2.7-year `NIFTY50_LONG` cache when present.

---

## 10. Next experiments

- Freeze the regime classifier at the prior close and test it as a **live
  filter** (does avoiding bear/low-vol improve OOS?).
- Use actual option candles or a vendor IV surface to replace the constant-IV
  assumption.
- Add a capital model: fixed risk per trade, shared CE/PE capital, margin.
- Test the OI gate with **historical OI from NSE bhavcopy** if a reliable
  strike-level source can be found.
- Extend the regime sample to BANKNIFTY and to 2019–2023.
