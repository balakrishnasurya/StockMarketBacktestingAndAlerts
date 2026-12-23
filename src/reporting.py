"""Portable report artifacts, dark PNG and vendored interactive HTML charts."""
import json
import os

import numpy as np

from config import BASE_DIR


def table(rows, columns):
    def cell(value):
        if value is None or (isinstance(value, float) and not np.isfinite(value)):
            return "NA"
        return f"{value:.4g}" if isinstance(value, float) else str(value)
    return "\n".join(["| " + " | ".join(columns) + " |", "| " + " | ".join(["---"] * len(columns)) + " |"] +
                     ["| " + " | ".join(cell(row.get(c)) for c in columns) + " |" for row in rows])


def write_markdown(path, metadata, profile, ranking, benchmarks, best, reactions):
    descriptors = ranking.loc[ranking.feature_role == "historical_descriptor"].head(12)
    outcomes = ranking.loc[ranking.feature_role == "future_outcome"].head(8)
    text = f"""# Nifty 50 Level DNA — AI Inference Report

## Run and data contract
- Instrument: NSE_INDEX|Nifty 50; priority: 5-minute; timezone: Asia/Kolkata.
- Research as-of close: {metadata['as_of']}. Requested: {metadata['start']} to {metadata['end']}.
- Actual 5m: {metadata['provenance']['minutes']}; daily: {metadata['provenance']['days']}.
- Options: `{json.dumps(metadata['options'], sort_keys=True)}`.
- Warnings: {'; '.join(metadata['warnings']) or 'None detected.'}
- Manual labels: 13 supplied prices; yellow=25274, green=25647; tags are not algorithm inputs.
- Seeded placebo prices: {metadata['control_prices']}.

## Timing, outcomes and denominators
- Bar timestamps denote OPEN; features/signals are available at bar close (+5m). Only closed candles enter.
- Prior Wilder ATR(14) sets the adaptive band. Fixed=8 points, adaptive=0.35*ATR by default;
  the selected zone mode controls primary metrics and both band touch counts are exported.
- Daily structures use the previous available completed daily session; missing/stale daily alignment is NA.
  Rolling 5/20-day extremes require full daily windows. OR5 is known at 09:20; OR15 at 09:30.
- Fractals use strict comparisons with k bars each side, and enter detector inputs only at confirmation.
  Recency is measured in observed trading sessions; time decay is applied to each touching candle.
- Touch: candle high/low intersects the band. Every touch is exported. Summary reaction samples
  are separated by at least 13 bars per level. This reduces overlap; it does not establish independence.
- Approach side is the last outside-zone close strictly before the signal bar. +3/+6/+12 labels
  use future bars only, require consecutive same-session bars, and remain NA when censored/unknown side.
- Bounce/breakout: first future CLOSE outside the signal-time band on the approach/opposite side.
  No outside close is unresolved, so the two rates need not sum to 1. This is a close-through proxy.
- MFE/MAE are nonnegative points from signal CLOSE, oriented toward a bounce, excluding the signal bar.
  Forward returns are raw close-to-close points and percent (not direction-adjusted).
- Rejection: close outside on approach side plus relevant wick/body >=1 (body floor 0.05 points).
  Retest: first touch within six bars after a prior close crosses both zone edges; close must hold new side.
  Both enter at NEXT OPEN, stop=1 tolerance, target=2 tolerances, max 12 bars. Both barriers in one bar
  count as loss; opening stop gaps count as loss; timeout wins only if direction-adjusted close profit >0.
  Full windows are required even for early barrier hits. No fees/slippage. These are paper setup proxies.
- Polarity flips count changes in independently sampled touch-close sides; reversal age uses pivot origin,
  with the right-side confirmation already complete. Wick means and time buckets use all touches.

## Per-level reaction evidence
{table(profile.to_dict('records'), ['price', 'tag', 'touch_count', 'independent_touch_count', 'reaction_n_12', 'bounce_rate_12', 'breakout_rate_12', 'mfe_median_12', 'mae_median_12', 'rejection_setup_n', 'rejection_win_rate', 'retest_setup_n', 'retest_win_rate'])}

## Level-generation descriptors ranked against controls
Rank is absolute rank-biserial effect size, then BH-adjusted q. Ratios with zero denominators are NA.
All tests are two-sided Mann–Whitney U, asymptotic tie correction. BH covers all tested features.
{table(descriptors.to_dict('records'), ['feature', 'manual_n', 'control_n', 'manual_median', 'control_median', 'median_ratio', 'rank_biserial', 'p_value', 'q_value_bh'])}

## Forward outcomes ranked against controls — labels, never live inputs
{table(outcomes.to_dict('records'), ['feature', 'manual_median', 'control_median', 'rank_biserial', 'p_value', 'q_value_bh'])}

## Event-time signatures: later bounce vs. breakout at +12 bars
Only spaced, complete-window manual touch events are compared; unresolved events are excluded here.
All compared features are known at signal close. BH correction is applied within this comparison.
Positive signed effect means higher in later bounces. Thresholds remain exploratory.
{table(reactions.head(12).to_dict('records'), ['feature', 'bounce_n', 'breakout_n', 'bounce_median', 'breakout_median', 'rank_biserial', 'p_value', 'q_value_bh'])}

## Causal as-of detector benchmark
Each detector uses only data closed by as-of; the manual prices are supplied only to scoring.
KDE and DBSCAN use confirmed k=3 fractals over 20 sessions, half-life=5 sessions.
KDE uses weighted Gaussian kernels, >=8 point / 0.35 ATR bandwidth, 3% prominence threshold.
DBSCAN uses eps=max(8,0.35 ATR), min_samples=3, with recency-weighted cluster centers.
Session baseline pools prior OHLC, gap edges, OR5 and OR15 over the same recent sessions.
All use greedy score-priority spacing=max(45,2 ATR), max 30 outputs; parameters are not label-tuned.
Scoring uses one-to-one maximum-cardinality matching within 10 points, then minimum distance.
Best snapshot F1 (ties broken by detector name): **{best}**. This selection is descriptive.
{table([dict(detector=k, **v) for k, v in benchmarks.items()], ['detector', 'precision', 'recall', 'f1', 'mae_to_nearest_manual', 'manual_mae_to_nearest_prediction'])}
Matched, missed and extra predictions are fully enumerated in detector_benchmark.json.

## IF-THEN synthesis instructions
1. Treat the historical descriptors above as candidate level-generation conditions. For each proposed
   threshold, cite the feature, manual/control medians, effect direction, q-value and sample counts.
   Do not claim that an aggregate median is an optimized or validated threshold.
2. Write candidate rules in the form: IF confirmed-pivot/structure conditions known at time t
   AND recency/spacing conditions hold, THEN emit a level at t. Preserve the confirmation delay.
3. For reaction rules, join touch_events.csv to causal event-time structural distances, approach side,
   prior ATR and wick ratios. Compare bounce/breakout labels with their explicit horizon and denominator.
   Never join full-history level scores onto earlier events as if they had been known then.
4. State signal timing, next-open entry, invalidation, stop, target and time exit for each setup.
   Separate available features from future labels. Report unresolved, missing and insufficient samples.
5. These manual levels have no supplied creation timestamp. Snapshot reproduction and historical
   manual/control separation are exploratory, subject to selection bias. They are NOT a walk-forward
   predictive backtest. Controls share the same market path and may cluster; nominal p/q-values do not
   account for that dependence. Two highlighted tags each have n=1; do not infer a color-specific rule.
6. Freeze candidate rules before chronological holdout evaluation on levels dated before their tests.
   Recompute every historical feature as of each signal; purge overlapping forward windows between folds.
   A claim of high probability requires out-of-sample evidence, sample counts and uncertainty intervals.

## Artifact map
- level_dna.csv: full feature matrix, 13 rows and original tags.
- touch_events.csv: all manual-level touches and censored forward labels.
- control_level_dna.csv: identical profiler applied to the 30 reproducible placebo levels.
- control_feature_ranking.csv: all discriminative features, statistics and availability roles.
- reaction_feature_ranking.csv: event-time causal features compared between later bounces and breakouts.
- detector_benchmark.json: one-to-one matches, misses, extra predictions and both nearest-level MAEs.
- chart_levels_overlay.png / .html: same recent prices; manual levels and best snapshot detector side by side.
- run_metadata.json: exact configuration, coverage, controls and provenance for reproducibility.
"""
    path.write_text(text, encoding="utf-8")


def write_charts(directory, f, events, levels, predictions, best):
    cache = BASE_DIR / ".tmp" / "level_dna_matplotlib"
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(cache))
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    recent = f.tail(600)
    colors = {"default": "#8595b7", "yellow": "#facc15", "green": "#4ade80"}
    fig = Figure(figsize=(17, 7), facecolor="#0b1220", layout="constrained")
    FigureCanvasAgg(fig)
    axes = fig.subplots(1, 2, sharey=True)
    for ax, title in zip(axes, ("Manual Level DNA | Nifty 50 · 5m", f"Detector | {best}")):
        ax.set_facecolor("#101b2e")
        ax.plot(np.arange(len(recent)), recent.close, color="#60a5fa", linewidth=0.9)
        ax.set_title(title, color="#e2e8f0")
        ax.tick_params(colors="#94a3b8")
        ax.grid(alpha=0.12)
        positions = np.linspace(0, len(recent) - 1, min(5, len(recent))).astype(int)
        ax.set_xticks(positions, recent.timestamp.iloc[positions].dt.strftime("%d %b\n%H:%M IST"))
        for spine in ax.spines.values():
            spine.set_color("#334155")
    for item in levels:
        axes[0].axhline(item["price"], color=colors[item["tag"]], alpha=0.75, linewidth=0.8)
        axes[0].annotate(str(item["price"]), (len(recent) - 1, item["price"]), color=colors[item["tag"]], fontsize=7)
    if not events.empty:
        touches = events.loc[events.bar_index >= recent.index[0]]
        axes[0].scatter(touches.bar_index - recent.index[0], touches.price, s=7, color="#e2e8f0", alpha=0.5)
    for p in predictions[best]:
        axes[1].axhline(p, color="#a78bfa", linestyle="--", linewidth=0.8)
        axes[1].annotate(f"{p:.1f}", (len(recent) - 1, p), color="#c4b5fd", fontsize=7)
    fig.savefig(directory / "chart_levels_overlay.png", dpi=150)
    candles = [{"time": int(row.timestamp.timestamp()), **{k: float(getattr(row, k)) for k in ("open", "high", "low", "close")}}
               for row in recent.itertuples()]
    touch_indices = sorted(set(events.loc[events.bar_index >= recent.index[0], "bar_index"].astype(int))) if not events.empty else []
    payload = {"candles": candles, "levels": levels, "predicted": predictions[best], "best": best,
               "markers": [{"time": int(f.timestamp.iloc[i].timestamp()), "position": "belowBar", "color": "#f8fafc", "shape": "circle", "text": "touch"} for i in touch_indices]}
    vendor = (BASE_DIR / "static/vendor/lightweight-charts.standalone.v4.1.3.js").read_text(encoding="utf-8")
    html = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Level DNA · Interactive comparison</title><style>body{margin:0;background:#0b1220;color:#dbeafe;font:14px system-ui}header{padding:16px}main{display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:0 16px}h3{font-size:14px}.chart{height:560px}p{color:#94a3b8}button{padding:6px 12px}@media(max-width:800px){main{grid-template-columns:1fr}.chart{height:400px}}</style>
<header><b>NIFTY 50 / Level DNA</b><p>Drag to pan · Scroll to zoom · Crosshair for OHLC · Times in IST · Lines are as-of snapshots, not historical signals</p><button id="fit">Fit all bars</button></header>
<main><section><h3>13 manual levels · yellow & green tags</h3><div id="manual" class="chart"></div></section><section><h3 id="best"></h3><div id="detector" class="chart"></div></section></main>
<script>__VENDOR__</script><script>const data=__DATA__;document.getElementById('best').textContent='Detector: '+data.best;
const colors={default:'#8595b7',yellow:'#facc15',green:'#4ade80'};
const charts=[];for(const id of ['manual','detector']){const el=document.getElementById(id);const c=LightweightCharts.createChart(el,{autoSize:true,layout:{background:{color:'#101b2e'},textColor:'#94a3b8'},grid:{vertLines:{color:'#1e293b'},horzLines:{color:'#1e293b'}},timeScale:{timeVisible:true,tickMarkFormatter:t=>new Date(t*1000).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit'})},localization:{timeFormatter:t=>new Date(t*1000).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})}});
const s=c.addCandlestickSeries({upColor:'#34d399',downColor:'#fb7185',borderVisible:false,wickUpColor:'#34d399',wickDownColor:'#fb7185',autoscaleInfoProvider:original=>{const info=original();if(info){const values=id==='manual'?data.levels.map(x=>x.price):data.predicted;if(values.length){info.priceRange.minValue=Math.min(info.priceRange.minValue,...values);info.priceRange.maxValue=Math.max(info.priceRange.maxValue,...values);}}return info;}});s.setData(data.candles);
if(id==='manual'){for(const l of data.levels)s.createPriceLine({price:l.price,color:colors[l.tag],lineWidth:l.tag==='default'?1:2,lineStyle:0,title:String(l.price)});s.setMarkers(data.markers);}else{for(const p of data.predicted)s.createPriceLine({price:p,color:'#a78bfa',lineWidth:1,lineStyle:2,title:p.toFixed(1)});}c.timeScale().fitContent();charts.push(c);}
let syncing=false;charts.forEach((c,i)=>c.timeScale().subscribeVisibleLogicalRangeChange(r=>{if(syncing||!r)return;syncing=true;charts[1-i].timeScale().setVisibleLogicalRange(r);syncing=false;}));document.getElementById('fit').onclick=()=>charts.forEach(c=>c.timeScale().fitContent());</script></html>"""
    html = html.replace("__VENDOR__", vendor).replace("__DATA__", json.dumps(payload).replace("</", "<\\/"))
    (directory / "chart_levels_overlay.html").write_text(html, encoding="utf-8")
