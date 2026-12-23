"""One reproducible entry point shared by CLI and Flask background jobs."""
import json
import os
from pathlib import Path
import tempfile
import threading
from datetime import date, timedelta

import numpy as np
import pandas as pd

from config import BASE_DIR, IST, LEVELS, LEVEL_DNA_DEFAULTS
from src.market_data import load_data
from src.level_dna import prepare_features, profile_levels
from src.control_comparison import generate_controls, rank_features, reaction_signatures
from src.detectors import detect, benchmark
from src.reporting import write_charts, write_markdown

REPORTS_DIR = BASE_DIR / "reports"
RUN_LOCK = threading.Lock()
REPORT_LOCK = threading.Lock()
ARTIFACTS = (
    "level_dna.csv", "touch_events.csv", "control_level_dna.csv",
    "control_feature_ranking.csv", "reaction_feature_ranking.csv", "detector_benchmark.json", "chart_levels_overlay.png",
    "chart_levels_overlay.html", "AI_INFERENCE_REPORT.md", "run_metadata.json", "summary.json",
)


def validate_request(start=None, end=None, options=None):
    today = pd.Timestamp.now(tz=IST).date()
    end = date.fromisoformat(str(end)) if end else today
    start = date.fromisoformat(str(start)) if start else end - timedelta(days=90)
    if start > end or end > today or (end - start).days > 730:
        raise ValueError("Choose a date range of up to 730 days ending today or earlier.")
    cfg = dict(LEVEL_DNA_DEFAULTS)
    allowed = {"fixed_tolerance", "atr_multiplier", "zone_mode"}
    supplied = options or {}
    if not isinstance(supplied, dict) or set(supplied) - allowed:
        raise ValueError("Only fixed_tolerance, atr_multiplier and zone_mode can be overridden.")
    cfg.update(supplied)
    for key, low, high in (("fixed_tolerance", 0.1, 100), ("atr_multiplier", 0.01, 5)):
        try:
            cfg[key] = float(cfg[key])
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be numeric.") from None
        if not np.isfinite(cfg[key]) or not low <= cfg[key] <= high:
            raise ValueError(f"{key} must be between {low} and {high}.")
    if cfg["zone_mode"] not in ("fixed", "adaptive", "max"):
        raise ValueError("zone_mode must be fixed, adaptive or max.")
    return start, end, cfg


def _records(frame):
    return json.loads(frame.to_json(orient="records"))


def run_research(start=None, end=None, *, offline=False, options=None, output_dir=None, as_of=None, progress=None):
    start, end, cfg = validate_request(start, end, options)
    if not RUN_LOCK.acquire(blocking=False):
        raise ValueError("A Level DNA run is already active. Wait for it to finish.")
    progress = progress or (lambda percent, message: None)
    try:
        progress(5, "Loading closed 5-minute and daily Upstox candles…")
        clock = pd.Timestamp(as_of) if as_of is not None else pd.Timestamp.now(tz=IST)
        clock = clock.tz_localize(IST) if clock.tzinfo is None else clock.tz_convert(IST)
        clock = min(clock, pd.Timestamp(end, tz=IST) + pd.Timedelta(hours=23, minutes=59, seconds=59))
        bars, daily, provenance = load_data(start, end, offline=offline, as_of=clock)
        if len(bars) < 30:
            raise ValueError("At least 30 closed five-minute candles are required.")
        progress(20, "Preparing causal structures, prior ATR and confirmed fractals…")
        f = prepare_features(bars, daily, cfg)
        progress(30, "Profiling the 13 manual levels and forward reaction labels…")
        profile, events = profile_levels(f, LEVELS)
        controls = generate_controls(LEVELS, cfg["control_count"], cfg["control_clearance"], cfg["seed"])
        progress(50, "Running the identical profiler on 30 non-level controls…")
        control_profile, _ = profile_levels(f, controls)
        ranking = rank_features(profile, control_profile)
        reactions = reaction_signatures(events)
        progress(75, "Benchmarking three causal level detectors…")
        predictions = detect(f)
        scores = benchmark(predictions, LEVELS, cfg["match_tolerance"])
        best = sorted(scores, key=lambda name: (-scores[name]["f1"], name))[0]
        warnings = []
        if bars.timestamp.iloc[0].date() > start:
            warnings.append("5m coverage starts after the requested start (holiday or missing data).")
        if (end - bars.timestamp.iloc[-1].date()).days > 3:
            warnings.append("5m cache/API coverage ends more than three calendar days before requested end.")
        if (bars.timestamp.iloc[-1].date() - daily.timestamp.iloc[-1].date()).days > 4:
            warnings.append("Daily coverage is stale relative to 5m data; unavailable structures are NA.")
        intraday_gaps = (bars.timestamp.diff() != pd.Timedelta(minutes=5)) & (bars.timestamp.dt.date == bars.timestamp.shift().dt.date)
        if intraday_gaps.any():
            warnings.append(f"{int(intraday_gaps.sum())} intraday data gaps; affected forward windows are censored.")
        if profile.touch_count.sum() == 0:
            warnings.append("No manual levels were touched in this date range.")
        metadata = {"instrument": "NSE_INDEX|Nifty 50", "start": str(start), "end": str(end),
                    "as_of": str(bars.timestamp.iloc[-1] + pd.Timedelta(minutes=5)), "run_clock": str(clock),
                    "options": cfg, "provenance": provenance, "warnings": warnings,
                    "control_prices": [x["price"] for x in controls], "best_detector": best,
                    "manual_label_creation_time": None}
        summary = {"metadata": metadata, "levels": _records(profile), "ranking": _records(ranking),
                   "reaction_ranking": _records(reactions),
                   "benchmarks": scores, "touch_events": len(events), "files": list(ARTIFACTS[:-1])}
        out = Path(output_dir) if output_dir else REPORTS_DIR
        out.mkdir(parents=True, exist_ok=True)
        # Stage everything before publishing so a failed run preserves the previous reports.
        with tempfile.TemporaryDirectory(prefix=".level-dna-", dir=out) as tmp:
            stage = Path(tmp)
            profile.to_csv(stage / "level_dna.csv", index=False)
            # Keep a parseable schema even for a no-touch research window.
            if events.empty:
                events = pd.DataFrame(columns=["price", "tag", "bar_index", "timestamp", "signal_at", "independent"] +
                    [f"{key}_{h}" for h in (3, 6, 12) for key in ("complete", "return_pts", "return_pct", "mfe", "mae", "bounce", "breakout")])
            events.to_csv(stage / "touch_events.csv", index=False)
            control_profile.to_csv(stage / "control_level_dna.csv", index=False)
            ranking.to_csv(stage / "control_feature_ranking.csv", index=False)
            reactions.to_csv(stage / "reaction_feature_ranking.csv", index=False)
            (stage / "detector_benchmark.json").write_text(json.dumps(scores, indent=2, allow_nan=False), encoding="utf-8")
            (stage / "run_metadata.json").write_text(json.dumps(metadata, indent=2, allow_nan=False), encoding="utf-8")
            progress(85, "Rendering dark overlay, interactive charts and AI inference report…")
            write_charts(stage, f, events, LEVELS, predictions, best)
            write_markdown(stage / "AI_INFERENCE_REPORT.md", metadata, profile, ranking, scores, best, reactions)
            (stage / "summary.json").write_text(json.dumps(summary, allow_nan=False), encoding="utf-8")
            with REPORT_LOCK:
                for name in ARTIFACTS:
                    os.replace(stage / name, out / name)
        progress(100, "Level DNA reports are ready.")
        return summary
    finally:
        RUN_LOCK.release()
