# Level DNA Profiler

Open the **Level DNA Profiler** sidebar page (`/?page=level_dna` or `#/level_dna`).
Select dates, the zone mode and data source, then click **Profile levels**. A background
job generates the research package. Existing results remain available if a run fails
before publication. The interactive chart supports synchronized pan/zoom and IST OHLC inspection.

## Run from the terminal

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe main.py
```

The default is 90 calendar days through today IST, using the project's Upstox token,
chunked historical loader and intraday endpoint. Instrument: `NSE_INDEX|Nifty 50`.
The existing adapter can return partial data after failed requests, so inspect actual
coverage and warnings in `run_metadata.json`. There is no synthetic fallback.

```powershell
# Reproduce research without contacting Upstox
.\venv\Scripts\python.exe main.py --offline

# Historical candle-close cutoff; naive timestamps mean IST
.\venv\Scripts\python.exe main.py --start 2026-10-01 --end 2026-11-20 --as-of "2026-11-20T12:00:00+05:30" --offline

# Alternative band and artifact folder
.\venv\Scripts\python.exe main.py --offline --zone-mode adaptive --atr-multiplier 0.35 --output-dir reports/adaptive
```

`config.py` contains the exact 13 `LEVELS` and their tags, plus `LEVEL_DNA_DEFAULTS`.
Default bands are ±8 points and ±0.35 times prior Wilder ATR(14). The primary zone
is the wider band by default; fixed and adaptive touch counts are always exported.
Both individual bands can be selected to rerun the full comparison. Adaptive ATR
warmup bars are unavailable, rather than filled using future volatility.

## Modules and artifacts

| Module | Responsibility |
| --- | --- |
| `src/market_data.py` | Existing Upstox adapter, OHLC validation, IST, closed-candle cutoff |
| `src/level_dna.py` | Causal structures, confirmed fractals, event-time features, forward labels |
| `src/control_comparison.py` | Seeded placebo prices, identical feature comparison, Mann–Whitney / effect sizes / BH |
| `src/detectors.py` | Weighted KDE and prominence, DBSCAN, session structure; one-to-one benchmark |
| `src/reporting.py` | Dark PNG, self-contained interactive HTML, structured inference Markdown |
| `src/pipeline.py` | Shared runner, reproducibility metadata, staged report publication |
| `services/level_dna_web.py` | Background jobs, latest results, allowlisted artifact downloads |

`reports/` contains all six requested outputs plus the standalone interactive HTML,
control feature matrix, exact run metadata and UI summary. The HTML embeds the project's
vendored Lightweight Charts library, so it needs no CDN. Generated reports are local artifacts.
`reaction_feature_ranking.csv` also compares signal-time wick, volatility, time-of-day
and structural distances between subsequent bounces and breakouts at +12 bars.

## Research contracts

- Candle timestamps denote opens. A touch signal exists at the five-minute close.
  Prior ATR determines tolerance before that bar; OR5 / OR15 appear at 09:20 / 09:30.
  Daily structures never use today's incomplete daily bar. Stale/missing daily sessions are NA.
- Strict fractals at `k=3,5,8,12` need `k` right-hand candles and only enter detectors
  after confirmation. Detector inputs never receive manual prices, colors or the control range.
- All touching candles are exported. Aggregate reactions use events spaced at least
  13 bars per level, with explicit horizon-specific sample counts. Contiguous, same-session
  forward windows are required; missing bars and end-of-session windows are censored.
- Bounce/breakout labels use the first future close outside the signal band on the
  approach/opposite side. Unresolved outcomes remain in the denominator. MFE/MAE use future
  high/low, measured from signal close and oriented toward the bounce. No signal-bar excursion.
- Rejection and breakout-retest setup signals enter at the next open, with stop=one band
  tolerance, target=two tolerances and a 12-bar timeout. Both barriers touched in one bar
  count as loss. Fees/slippage are omitted. See the generated report for exact definitions.
- Benchmark precision/recall/F1 use one-to-one matching within ±10 points; extra predictions
  reduce precision. Both nearest-manual and nearest-prediction MAEs are included.
- Feature ranks use absolute rank-biserial effect size followed by BH q-values. Placebos
  are sampled without replacement, at least 15 points from all manual prices. Shared-path
  dependence and hand-selection of ground truth limit formal p-value interpretation.
- No manual level creation dates were supplied. These are historical profiles and causal
  as-of generation baselines, not a validated predictive backtest. The report gives LLMs
  explicit IF-THEN synthesis instructions and chronological holdout requirements.

Source for the reused API contract: [Upstox Historical Candle V3](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/)
and [Intraday Candle V3](https://upstox.com/developer/api-documentation/v3/get-intra-day-candle-data/).

## Validation

```powershell
.\venv\Scripts\python.exe -m pytest tests/test_level_dna.py -q
node --check static/level_dna.js
```

The tests cover future-perturbation invariance, fractal confirmation, opening-range
release, stale daily inputs, gap/end censoring, directional excursions, next-open
entries, conservative ambiguous bars, deterministic controls, one-to-one scoring,
statistical outputs, no-touch windows, artifact generation and Flask validation.
