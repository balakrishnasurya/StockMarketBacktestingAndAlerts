"""
nifty_scenarios.py — scenario and stress simulations for the NIFTY 3-Phase strategy.
=====================================================================================

Four layers, each using live data where it exists and clearly-labelled synthetic
data where it does not:

1. **Live regime analysis** — replay the strategy on actual NIFTY 50 5-minute
   candles, then split the trades by trend regime (bull / bear / range) and
   volatility regime (India VIX high / low).
2. **Synthetic regime paths** — bull, bear, range, gap-shock and expiry-pin
   paths, plus a block-resampled *live* path. Paths are calibrated from the
   live 5-minute volatility profile.
3. **OI gate stress** — historical option-chain OI is unavailable, so a
   scenario-shaped OI surface is centred on each signal level, scaled from the
   live ATM OI. Put-heavy / call-heavy / unwind / pin / extreme scenarios show
   how sensitive the gate is to the OI shape.
4. **Option-premium simulation** — Black-Scholes repricing of each index trade
   as an ATM/OTM CE/PE, using the live chain's ATM IV (or India VIX as a proxy)
   with expiry and IV-shock scenarios. Spread is charged on entry and exit.

Nothing here places an order. Results are simulations; read the caveats in
``docs/NIFTY_3PHASE_SCENARIO_SIM.md``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Sequence

import numpy as np
import pandas as pd

from config import IST
from nifty_oi import (
    OptionChain,
    at_money_strike,
    infer_strike_step,
)
from nifty_three_phase import (
    CE,
    PE,
    Nifty3PConfig,
    OIRow,
    Signal,
    Trade,
    _nearest_strike,
    compute_metrics,
    evaluate_oi_gate,
    prepare_candles,
    run_nifty_three_phase,
)

# ─────────────────────────────────────────────────────────────────────────────
# Live regime analysis
# ─────────────────────────────────────────────────────────────────────────────

REGIME_ORDER = [
    "Bull · Low vol",
    "Bull · High vol",
    "Range · Low vol",
    "Range · High vol",
    "Bear · Low vol",
    "Bear · High vol",
]


def prepare_vix(vix: pd.DataFrame | None) -> pd.DataFrame:
    """Normalise a VIX daily frame to a date-indexed close series."""
    if vix is None or len(vix) == 0:
        return pd.DataFrame(columns=["vix"])
    frame = prepare_candles(vix)
    if frame.empty:
        return pd.DataFrame(columns=["vix"])
    frame["date"] = frame["timestamp"].dt.date
    frame = frame.drop_duplicates("date", keep="last").set_index("date")
    out = frame[["close"]].rename(columns={"close": "vix"})
    return out.sort_index()


def session_table(
    candles: pd.DataFrame,
    vix: pd.DataFrame | None = None,
    *,
    trend_return_pct: float = 2.0,
    trend_window: int = 20,
) -> pd.DataFrame:
    """Build one row per live session with trend/vol regime labels."""
    frame = prepare_candles(candles)
    if frame.empty:
        return pd.DataFrame(
            columns=[
                "date",
                "open",
                "high",
                "low",
                "close",
                "return_pct",
                "intraday_pct",
                "range_pct",
                "realized_vol_pct",
                "vix",
                "trend",
                "vol_regime",
                "regime",
            ]
        )
    frame["date"] = frame["timestamp"].dt.date
    daily = frame.groupby("date").agg(
        open=("open", "first"),
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
    )
    daily["return_pct"] = daily["close"].pct_change() * 100.0
    daily["intraday_pct"] = (daily["close"] - daily["open"]) / daily["open"] * 100.0
    daily["range_pct"] = (daily["high"] - daily["low"]) / daily["open"] * 100.0

    log_ret = np.log(frame["close"] / frame["close"].shift(1))
    by_date = log_ret.groupby(frame["date"]).agg(["std", "count"])
    daily["realized_vol_pct"] = (
        by_date["std"] * np.sqrt(by_date["count"].clip(lower=1)) * 100.0
    ).reindex(daily.index)

    daily["sma20"] = daily["close"].rolling(int(trend_window)).mean()
    daily["ret20"] = daily["close"].pct_change(int(trend_window)) * 100.0
    daily["trend"] = "Range"
    daily.loc[
        (daily["close"] > daily["sma20"]) & (daily["ret20"] > trend_return_pct),
        "trend",
    ] = "Bull"
    daily.loc[
        (daily["close"] < daily["sma20"]) & (daily["ret20"] < -trend_return_pct),
        "trend",
    ] = "Bear"

    vix_frame = prepare_vix(vix)
    if not vix_frame.empty:
        daily["vix"] = vix_frame["vix"].reindex(daily.index).ffill()
        rolling_median = daily["vix"].rolling(60, min_periods=20).median()
        rolling_median = rolling_median.fillna(daily["vix"].median())
        daily["vol_regime"] = np.where(
            daily["vix"] >= rolling_median, "High vol", "Low vol"
        )
    else:
        daily["vix"] = np.nan
        rolling_median = daily["range_pct"].rolling(60, min_periods=20).median()
        rolling_median = rolling_median.fillna(daily["range_pct"].median())
        daily["vol_regime"] = np.where(
            daily["range_pct"] >= rolling_median, "High vol", "Low vol"
        )

    daily["regime"] = daily["trend"] + " · " + daily["vol_regime"]
    daily.index.name = "date"
    return daily.reset_index()


def regime_metrics(trades: Sequence[Trade], sessions: pd.DataFrame) -> pd.DataFrame:
    """Aggregate replay trades by trend/vol regime."""
    if sessions is None or sessions.empty or not trades:
        return pd.DataFrame(
            columns=[
                "regime",
                "days",
                "trades",
                "trades_per_day",
                "win_rate_pct",
                "total_r",
                "expectancy_r",
                "profit_factor",
                "max_drawdown_r",
                "avg_bars_held",
            ]
        )
    regime_by_date = dict(zip(sessions["date"], sessions["regime"]))
    buckets: dict[str, list[Trade]] = {}
    for trade in trades:
        regime = regime_by_date.get(trade.entry_time.date())
        if regime:
            buckets.setdefault(str(regime), []).append(trade)
    day_counts = sessions.groupby("regime")["date"].nunique().to_dict()
    rows = []
    for regime in REGIME_ORDER + sorted(set(buckets) - set(REGIME_ORDER)):
        bucket = buckets.get(regime)
        if not bucket:
            continue
        metrics = compute_metrics(bucket)
        days = int(day_counts.get(regime, 0))
        rows.append(
            {
                "regime": regime,
                "days": days,
                "trades": metrics["trades"],
                "trades_per_day": round(metrics["trades"] / days, 3) if days else 0.0,
                "win_rate_pct": metrics["win_rate_pct"],
                "total_r": metrics["total_r"],
                "expectancy_r": metrics["expectancy_r"],
                "profit_factor": metrics["profit_factor"],
                "max_drawdown_r": metrics["max_drawdown_r"],
                "avg_bars_held": metrics["avg_bars_held"],
            }
        )
    return pd.DataFrame(rows)


# ─────────────────────────────────────────────────────────────────────────────
# Synthetic regime paths
# ─────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ScenarioSpec:
    key: str
    label: str
    daily_drift_pct: float
    daily_vol_pct: float
    mean_reversion: float = 0.0
    gap_prob: float = 0.0
    gap_pct: float = 0.0
    pin: bool = False
    bootstrap: bool = False
    note: str = ""


def scenario_catalog() -> list[ScenarioSpec]:
    """Eight calibrated regimes, including a live 5-minute block bootstrap."""
    return [
        ScenarioSpec(
            "bull_low",
            "Bull · low vol",
            0.35,
            0.55,
            note="Steady grind higher, quiet tape.",
        ),
        ScenarioSpec(
            "bull_high",
            "Bull · high vol",
            0.35,
            1.50,
            note="Strong trend with violent intraday swings.",
        ),
        ScenarioSpec(
            "bear_low",
            "Bear · low vol",
            -0.35,
            0.55,
            note="Slow bleed lower, quiet tape.",
        ),
        ScenarioSpec(
            "bear_high",
            "Bear · high vol",
            -0.35,
            1.50,
            note="Panic trend with wide ranges.",
        ),
        ScenarioSpec(
            "range_low",
            "Range · low vol",
            0.0,
            0.60,
            mean_reversion=0.35,
            note="Mean-reverting, tight range.",
        ),
        ScenarioSpec(
            "range_high",
            "Range · high vol",
            0.0,
            1.50,
            mean_reversion=0.35,
            note="Mean-reverting, wide and whippy.",
        ),
        ScenarioSpec(
            "gap_shock",
            "Gap shocks",
            0.0,
            1.20,
            gap_prob=0.08,
            gap_pct=1.5,
            note="8% of sessions open ±1.5% away from the prior close.",
        ),
        ScenarioSpec(
            "expiry_pin",
            "Expiry pin",
            0.0,
            0.90,
            mean_reversion=0.10,
            pin=True,
            note="Afternoon pull toward the nearest 50 strike.",
        ),
        ScenarioSpec(
            "live_bootstrap",
            "Live 5m bootstrap",
            0.0,
            0.0,
            bootstrap=True,
            note="Sessions resampled from actual live NIFTY 5m candles.",
        ),
    ]


def intraday_vol_profile(candles: pd.DataFrame) -> np.ndarray:
    """Average absolute 5m return by bar-of-day, normalised to mean 1."""
    frame = prepare_candles(candles)
    if frame.empty:
        return _default_profile()
    frame = frame.copy()
    frame["bar"] = frame.groupby(frame["timestamp"].dt.date).cumcount()
    frame["ret"] = np.log(frame["close"] / frame["close"].shift(1)).abs()
    # Drop the first bar of each session (overnight jump, not intraday vol).
    grouped = frame[frame["bar"] > 0].groupby("bar")["ret"].mean()
    profile = grouped.reindex(range(75)).interpolate().bfill().ffill()
    if profile.isna().all() or float(profile.mean()) <= 0:
        return _default_profile()
    values = profile.to_numpy(dtype=float)
    values = np.where(values <= 0, float(np.nanmean(values[values > 0])), values)
    smooth = pd.Series(values).rolling(3, center=True, min_periods=1).mean().to_numpy()
    return smooth / float(smooth.mean())


def _default_profile() -> np.ndarray:
    """Classic U-shape when there is no live data to calibrate from."""
    x = np.linspace(-1.0, 1.0, 75)
    shape = 0.85 + 0.35 * x**2 + 0.25 * np.exp(-((x + 0.9) ** 2) / 0.02)
    return shape / float(shape.mean())


def _live_sessions(candles: pd.DataFrame) -> list[pd.DataFrame]:
    frame = prepare_candles(candles)
    if frame.empty:
        return []
    frame = frame.copy()
    frame["date"] = frame["timestamp"].dt.date
    sessions = []
    for _, group in frame.groupby("date"):
        clean = group.reset_index(drop=True)
        if len(clean) == 75:
            sessions.append(clean[["open", "high", "low", "close"]].copy())
    return sessions


def _session_dates(days: int, start: date | None = None) -> pd.DatetimeIndex:
    start_ts = pd.Timestamp(start or (date.today() - timedelta(days=int(days) * 2)))
    return pd.bdate_range(start=start_ts, periods=int(days))


def generate_synthetic_path(
    spec: ScenarioSpec,
    *,
    days: int = 30,
    seed: int = 1,
    start_price: float = 25_000.0,
    profile: np.ndarray | None = None,
    live_sessions: Sequence[pd.DataFrame] | None = None,
    start_date: date | None = None,
) -> pd.DataFrame:
    """Generate one 5-minute OHLC path for a scenario."""
    rng = np.random.default_rng(int(seed))
    days = max(5, int(days))
    profile = profile if profile is not None else _default_profile()
    profile = np.asarray(profile, dtype=float)
    if len(profile) != 75 or not np.isfinite(profile).all() or profile.mean() <= 0:
        profile = _default_profile()

    if spec.bootstrap:
        return _bootstrap_path(
            live_sessions or [],
            days=days,
            seed=int(seed),
            start_price=float(start_price),
            start_date=start_date,
        )

    dates = _session_dates(days, start_date)
    price = float(start_price)
    anchor = float(start_price)
    daily_vol = float(spec.daily_vol_pct) / 100.0
    bar_weight = profile / math.sqrt(float(np.sum(profile**2)))
    bar_sigma = daily_vol * bar_weight
    bar_drift = (float(spec.daily_drift_pct) / 100.0) / 75.0

    rows: list[dict] = []
    for day_idx, session_date in enumerate(dates):
        gap = 0.0
        if spec.gap_prob > 0 and rng.random() < spec.gap_prob:
            gap = float(rng.normal(0.0, spec.gap_pct / 100.0))
        session_open = price * (1.0 + gap)
        price = session_open
        for bar in range(75):
            sigma = float(bar_sigma[bar])
            mu = bar_drift
            if spec.mean_reversion > 0:
                # Pull a fraction of the deviation back each bar.
                mu += -float(spec.mean_reversion) * (price / anchor - 1.0) / 75.0
            if spec.pin and bar >= 55:
                pin_strike = at_money_strike(price, 50)
                bars_left = max(1, 75 - bar)
                mu += -0.55 * (price - pin_strike) / pin_strike / bars_left
            shock = float(rng.normal(0.0, sigma))
            new_close = price * math.exp(mu + shock)
            noise = abs(float(rng.normal(0.0, sigma))) * price * 0.65
            high = max(price, new_close) + noise
            low = min(price, new_close) - noise
            ts = pd.Timestamp(session_date) + pd.Timedelta(hours=9, minutes=15) + pd.Timedelta(
                minutes=5 * bar
            )
            rows.append(
                {
                    "timestamp": ts.tz_localize(IST),
                    "open": price,
                    "high": high,
                    "low": low,
                    "close": new_close,
                    "volume": 0.0,
                }
            )
            price = new_close
        # Slight re-anchor on a slow trend so range scenarios stay range-bound.
        if spec.mean_reversion > 0:
            anchor += (price - anchor) * 0.02
    return pd.DataFrame(rows)


def _bootstrap_path(
    live_sessions: Sequence[pd.DataFrame],
    *,
    days: int,
    seed: int,
    start_price: float,
    start_date: date | None = None,
) -> pd.DataFrame:
    """Resample complete live sessions and chain them into one path."""
    if not live_sessions:
        # Fall back to a range path rather than returning nothing.
        return generate_synthetic_path(
            ScenarioSpec("live_fallback", "Live fallback", 0.0, 0.8, mean_reversion=0.2),
            days=days,
            seed=seed,
            start_price=start_price,
            start_date=start_date,
        )
    rng = np.random.default_rng(int(seed))
    dates = _session_dates(days, start_date)
    rows: list[dict] = []
    prev_close = float(start_price)
    for session_date in dates:
        sample = live_sessions[int(rng.integers(0, len(live_sessions)))]
        offset = prev_close - float(sample["open"].iloc[0])
        for bar, row in sample.reset_index(drop=True).iterrows():
            ts = pd.Timestamp(session_date) + pd.Timedelta(hours=9, minutes=15) + pd.Timedelta(
                minutes=5 * int(bar)
            )
            rows.append(
                {
                    "timestamp": ts.tz_localize(IST),
                    "open": float(row["open"]) + offset,
                    "high": float(row["high"]) + offset,
                    "low": float(row["low"]) + offset,
                    "close": float(row["close"]) + offset,
                    "volume": 0.0,
                }
            )
        prev_close = float(sample["close"].iloc[-1]) + offset
    return pd.DataFrame(rows)


def run_synthetic_scenarios(
    config: Nifty3PConfig,
    *,
    specs: Sequence[ScenarioSpec] | None = None,
    seeds: int = 5,
    days: int = 30,
    start_price: float = 25_000.0,
    profile: np.ndarray | None = None,
    live_sessions: Sequence[pd.DataFrame] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Run every scenario across ``seeds`` and return (summary, raw)."""
    specs = list(specs or scenario_catalog())
    seeds = max(1, int(seeds))
    raw_rows: list[dict] = []
    for spec in specs:
        for seed in range(seeds):
            path = generate_synthetic_path(
                spec,
                days=days,
                seed=seed + 1,
                start_price=start_price,
                profile=profile,
                live_sessions=live_sessions,
            )
            result = run_nifty_three_phase(path, config)
            metrics = result.metrics
            raw_rows.append(
                {
                    "scenario": spec.key,
                    "label": spec.label,
                    "seed": seed + 1,
                    "trades": metrics["trades"],
                    "win_rate_pct": metrics["win_rate_pct"],
                    "total_r": metrics["total_r"],
                    "expectancy_r": metrics["expectancy_r"],
                    "profit_factor": metrics["profit_factor"],
                    "max_drawdown_r": metrics["max_drawdown_r"],
                }
            )
    raw = pd.DataFrame(raw_rows)
    if raw.empty:
        return pd.DataFrame(), raw
    summary_rows = []
    for spec in specs:
        group = raw[raw["scenario"] == spec.key]
        if group.empty:
            continue
        summary_rows.append(
            {
                "scenario": spec.key,
                "label": spec.label,
                "seeds": len(group),
                "trades_mean": round(float(group["trades"].mean()), 1),
                "win_rate_mean": round(float(group["win_rate_pct"].mean()), 2),
                "total_r_mean": round(float(group["total_r"].mean()), 3),
                "total_r_median": round(float(group["total_r"].median()), 3),
                "total_r_p10": round(float(group["total_r"].quantile(0.10)), 3),
                "total_r_p90": round(float(group["total_r"].quantile(0.90)), 3),
                "pct_positive": round(float((group["total_r"] > 0).mean() * 100.0), 1),
                "profit_factor_mean": round(float(group["profit_factor"].mean()), 3),
                "max_drawdown_mean": round(float(group["max_drawdown_r"].mean()), 3),
                "note": spec.note,
            }
        )
    return pd.DataFrame(summary_rows), raw


# ─────────────────────────────────────────────────────────────────────────────
# OI gate stress
# ─────────────────────────────────────────────────────────────────────────────


def oi_base_from_rows(
    rows: Sequence[OIRow] | pd.DataFrame,
    spot: float,
    *,
    width_strikes: int = 4,
) -> tuple[float, int]:
    """Return (base OI in lakh, strike step) from the live ATM surface."""
    if rows is None or len(rows) == 0:
        return 50.0, 50
    if isinstance(rows, pd.DataFrame):
        frame = rows.copy()
    else:
        frame = pd.DataFrame(
            [
                {"strike": row.strike, "call_oi": row.call_oi, "put_oi": row.put_oi}
                for row in rows
            ]
        )
    for column in ("strike", "call_oi", "put_oi"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=["strike", "call_oi", "put_oi"])
    if frame.empty:
        return 50.0, 50
    step = infer_strike_step(frame["strike"])
    near = frame[(frame["strike"] - float(spot)).abs() <= width_strikes * step]
    values = pd.concat([near["call_oi"], near["put_oi"]]).astype(float)
    values = values[values > 0]
    base = float(values.median()) if len(values) else 50.0
    return max(base, 1.0), step


def scenario_oi_ladder(
    level: float,
    scenario: str,
    *,
    base_oi: float = 50.0,
    step: int = 50,
    width: int = 8,
) -> list[OIRow]:
    """Build a scenario-shaped OI surface centred on a signal level.

    The surface is snapped to the ``step`` strike grid (the same grid the
    Phase-3 gate resolves the level to), so the gate's nearest-strike lookup
    always finds its row. The live chain is used for the **scale** of OI, not
    for its current ATM skew. This keeps the stress test interpretable: a
    put-heavy scenario must actually put more OI below the level, whatever
    today's ATM happens to look like.
    """
    rows: list[OIRow] = []
    # The Phase-3 gate looks up the signal level's *exact* nearest strike, so
    # the stress surface must sit on that same strike grid. Centring it on the
    # raw (off-grid) level put every strike between grid points and made every
    # scenario block with "nearest strike ... not found in OI ladder".
    safe_step = max(1, int(step))
    centre = _nearest_strike(float(level), safe_step)
    # A deterministic per-level scale keeps borderline gates from being
    # uniformly all-pass or all-block across the whole sample.
    jitter = 0.82 + 0.36 * abs(math.sin(float(level) / 37.0))
    for offset in range(-int(width), int(width) + 1):
        strike = centre + offset * safe_step
        decay = 1.0 / (1.0 + 0.55 * abs(offset))
        put = float(base_oi) * decay * jitter
        call = float(base_oi) * decay * jitter
        if scenario in ("live", "balanced"):
            pass
        elif scenario == "mild_put":
            put *= 1.12 if offset <= 0 else 1.02
            call *= 0.92 if offset >= 0 else 0.98
        elif scenario == "mild_call":
            call *= 1.12 if offset >= 0 else 1.02
            put *= 0.92 if offset <= 0 else 0.98
        elif scenario == "put_heavy":
            put *= 1.65 if offset <= 0 else 1.05
            call *= 0.65 if offset >= 0 else 0.95
        elif scenario == "call_heavy":
            call *= 1.65 if offset >= 0 else 1.05
            put *= 0.65 if offset <= 0 else 0.95
        elif scenario == "unwind":
            put *= 0.55
            call *= 0.55
        elif scenario == "pin_atm":
            if abs(offset) <= 1:
                put *= 1.9
                call *= 1.9
            else:
                put *= 0.85
                call *= 0.85
        elif scenario == "extreme_put":
            put *= 2.2
            call *= 0.45
        elif scenario == "extreme_call":
            call *= 2.2
            put *= 0.45
        else:
            raise ValueError(f"unknown OI scenario: {scenario}")
        rows.append(
            OIRow(
                strike=strike,
                put_oi=max(0.1, float(put)),
                call_oi=max(0.1, float(call)),
            )
        )
    return rows


def synthetic_oi_rows(spot: float, *, step: int = 50, width: int = 12) -> list[OIRow]:
    """A plausible OI smile around spot when no live chain is available."""
    atm = at_money_strike(spot, step)
    rows: list[OIRow] = []
    for i in range(-width, width + 1):
        strike = atm + i * step
        put = 25.0 + 7.0 * max(0, -i) + 2.0 * abs(i) + 4.0 * math.sin(i / 2.0)
        call = 25.0 + 7.0 * max(0, i) + 2.0 * abs(i) + 4.0 * math.cos(i / 2.0)
        rows.append(
            OIRow(
                strike=float(strike),
                put_oi=max(1.0, float(put)),
                call_oi=max(1.0, float(call)),
            )
        )
    return rows


def oi_gate_stress(
    signals: Sequence[Signal],
    trades: Sequence[Trade],
    rows: Sequence[OIRow] | pd.DataFrame,
    spot: float,
    config: Nifty3PConfig,
    *,
    scenarios: Sequence[str] = (
        "off",
        "balanced",
        "mild_put",
        "mild_call",
        "put_heavy",
        "call_heavy",
        "unwind",
        "pin_atm",
        "extreme_put",
        "extreme_call",
    ),
) -> pd.DataFrame:
    """Replay the Phase-3 gate over the live signals under OI scenarios."""
    empty_rows = rows is None or (
        getattr(rows, "empty", False) if isinstance(rows, pd.DataFrame) else len(rows) == 0
    )
    if empty_rows or not signals or not trades:
        return pd.DataFrame(
            columns=[
                "scenario",
                "signals",
                "passed",
                "pass_rate_pct",
                "passed_trades",
                "total_r",
                "expectancy_r",
                "profit_factor",
                "delta_r_vs_off",
            ]
        )
    base_oi, step = oi_base_from_rows(rows, spot)
    # Build the stress surface on the gate's own strike grid: evaluate_oi_gate
    # resolves the level with ``config.oi_strike_step`` and then requires that
    # exact strike, so a surface on the chain's inferred step would only match
    # by accident.
    gate_step = max(1, int(getattr(config, "oi_strike_step", step)))
    ladder_cache: dict[tuple[str, float], list[OIRow]] = {}
    records = []
    off_total_r = None
    for scenario in scenarios:
        if scenario == "off":
            metrics = compute_metrics(list(trades))
            off_total_r = metrics["total_r"]
            records.append(
                {
                    "scenario": "off (Phase 3 off)",
                    "signals": len(signals),
                    "passed": len(signals),
                    "ce_passed": sum(1 for signal in signals if signal.side == CE),
                    "pe_passed": sum(1 for signal in signals if signal.side == PE),
                    "pass_rate_pct": 100.0,
                    "passed_trades": metrics["trades"],
                    "total_r": metrics["total_r"],
                    "expectancy_r": metrics["expectancy_r"],
                    "profit_factor": metrics["profit_factor"],
                    "delta_r_vs_off": 0.0,
                }
            )
            continue
        passed_trades: list[Trade] = []
        passed_count = 0
        ce_pass = pe_pass = 0
        for signal, trade in zip(signals, trades):
            # Phase 3 Lab real-2026-12-11-ce-25776 r1 (38dec2698f5045fa) · #P3TestCase1 · review verdict: change_requested — the
            # gate resolves the scenario ladder around the Phase-2 entry price,
            # matching the reviewed rule (not the broken level's strike; the
            # reviewed CE strike was 25,850 vs 25,800 at 13:00 IST).
            anchor = round(float(signal.entry), 2)
            cache_key = (scenario, anchor)
            if cache_key not in ladder_cache:
                ladder_cache[cache_key] = scenario_oi_ladder(
                    float(anchor),
                    scenario,
                    base_oi=base_oi,
                    step=gate_step,
                )
            result = evaluate_oi_gate(
                signal.side,
                float(anchor),
                config,
                ladder_cache[cache_key],
            )
            if result.passed:
                passed_count += 1
                passed_trades.append(trade)
                if signal.side == CE:
                    ce_pass += 1
                else:
                    pe_pass += 1
        metrics = compute_metrics(passed_trades)
        records.append(
            {
                "scenario": scenario,
                "signals": len(signals),
                "passed": passed_count,
                "ce_passed": ce_pass,
                "pe_passed": pe_pass,
                "pass_rate_pct": round(passed_count / len(signals) * 100.0, 1),
                "passed_trades": metrics["trades"],
                "total_r": metrics["total_r"],
                "expectancy_r": metrics["expectancy_r"],
                "profit_factor": metrics["profit_factor"],
                "delta_r_vs_off": None,
            }
        )
    result_frame = pd.DataFrame(records)
    if off_total_r is not None:
        result_frame["delta_r_vs_off"] = (
            result_frame["total_r"] - float(off_total_r)
        ).round(3)
    return result_frame


# ─────────────────────────────────────────────────────────────────────────────
# Option-premium simulation (Black-Scholes, live IV where available)
# ─────────────────────────────────────────────────────────────────────────────


def _norm_cdf(value: float) -> float:
    return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))


def black_scholes_price(
    spot: float,
    strike: float,
    t_years: float,
    iv: float,
    side: str,
    rate: float = 0.065,
) -> float:
    """European option price; ``side`` is CE or PE."""
    spot = float(spot)
    strike = float(strike)
    t_years = max(float(t_years), 0.0)
    iv = max(float(iv), 1e-6)
    side = side.upper()
    if t_years <= 0:
        return max(0.0, spot - strike) if side == CE else max(0.0, strike - spot)
    sqrt_t = math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (rate + 0.5 * iv * iv) * t_years) / (iv * sqrt_t)
    d2 = d1 - iv * sqrt_t
    if side == CE:
        return spot * _norm_cdf(d1) - strike * math.exp(-rate * t_years) * _norm_cdf(d2)
    return strike * math.exp(-rate * t_years) * _norm_cdf(-d2) - spot * _norm_cdf(-d1)


def atm_iv_from_chain(chain: OptionChain | None, fallback: float = 0.15) -> float:
    """Average ATM IV from a live chain, or a fallback."""
    if chain is None or len(chain.rows) == 0:
        return float(fallback)
    frame = chain.rows
    atm = chain.atm_strike
    near = frame[(frame["strike"] - atm).abs() <= 2 * infer_strike_step(frame["strike"])]
    values = []
    for column in ("call_iv", "put_iv"):
        if column in near.columns:
            series = pd.to_numeric(near[column], errors="coerce")
            for value in series.dropna():
                iv = float(value)
                # Upstox reports IV in percent (e.g. 11.35), while BS wants 0.1135.
                if iv > 3.0:
                    iv /= 100.0
                if 0.01 <= iv <= 3.0:
                    values.append(iv)
    if not values:
        return float(fallback)
    return float(np.median(values))


def simulate_option_trades(
    trades: Sequence[Trade],
    *,
    base_iv: float = 0.15,
    lot_size: int = 75,
    expiry_days: float = 2.0,
    iv_shock: float = 0.0,
    strike_offset: int = 0,
    spread_pct: float = 0.01,
    rate: float = 0.065,
) -> pd.DataFrame:
    """Reprice each index trade as a long CE/PE; P&L is per lot."""
    records = []
    for trade in trades:
        side = trade.side
        atm = at_money_strike(float(trade.entry), 50)
        if side == CE:
            strike = atm + int(strike_offset) * 50
        else:
            strike = atm - int(strike_offset) * 50
        elapsed_days = max(
            (trade.exit_time - trade.entry_time).total_seconds() / 86_400.0, 0.0
        )
        t_entry = max(float(expiry_days), 0.5) / 365.0
        t_exit = max((float(expiry_days) - elapsed_days) / 365.0, 0.5 / 365.0)
        iv = max(float(base_iv) * (1.0 + float(iv_shock)) + 0.01 * abs(int(strike_offset)), 0.01)
        entry_mid = black_scholes_price(
            float(trade.entry), strike, t_entry, iv, side, rate=rate
        )
        exit_mid = black_scholes_price(
            float(trade.exit), strike, t_exit, iv, side, rate=rate
        )
        entry_premium = entry_mid * (1.0 + float(spread_pct) / 2.0)
        exit_premium = exit_mid * (1.0 - float(spread_pct) / 2.0)
        pnl = (exit_premium - entry_premium) * int(lot_size)
        records.append(
            {
                "side": side,
                "entry_time": trade.entry_time,
                "exit_time": trade.exit_time,
                "underlying_entry": float(trade.entry),
                "underlying_exit": float(trade.exit),
                "strike": float(strike),
                "iv": round(iv, 4),
                "entry_premium": round(entry_premium, 2),
                "exit_premium": round(exit_premium, 2),
                "premium_outlay": round(entry_premium * int(lot_size), 2),
                "pnl": round(pnl, 2),
                "return_pct": round(
                    (exit_premium / entry_premium - 1.0) * 100.0, 2
                )
                if entry_premium > 0
                else 0.0,
                "r_multiple_index": trade.r_multiple,
            }
        )
    return pd.DataFrame(records)


def _pnl_drawdown(pnl: pd.Series) -> float:
    if pnl is None or len(pnl) == 0:
        return 0.0
    equity = np.cumsum(pnl.to_numpy(dtype=float))
    peak = np.maximum.accumulate(np.concatenate([[0.0], equity]))
    return float(np.max(peak[1:] - equity))


def option_scenario_table(
    trades: Sequence[Trade],
    *,
    base_iv: float = 0.15,
    lot_size: int = 75,
    expiry_days: Sequence[float] = (1.0, 2.0, 5.0),
    iv_shocks: Sequence[float] = (-0.2, 0.0, 0.2),
    strike_offsets: Sequence[int] = (0, 1),
    spread_pct: float = 0.01,
) -> pd.DataFrame:
    """Aggregate premium P&L across expiry / IV / moneyness scenarios."""
    rows = []
    for expiry in expiry_days:
        for shock in iv_shocks:
            for offset in strike_offsets:
                frame = simulate_option_trades(
                    trades,
                    base_iv=base_iv,
                    lot_size=lot_size,
                    expiry_days=float(expiry),
                    iv_shock=float(shock),
                    strike_offset=int(offset),
                    spread_pct=float(spread_pct),
                )
                if frame.empty:
                    continue
                pnl = frame["pnl"]
                wins = pnl[pnl > 0]
                losses = pnl[pnl <= 0]
                gross_win = float(wins.sum())
                gross_loss = float(-losses.sum())
                rows.append(
                    {
                        "expiry_days": float(expiry),
                        "iv_shock_pct": round(float(shock) * 100.0, 1),
                        "strike_offset": int(offset),
                        "trades": len(frame),
                        "win_rate_pct": round(len(wins) / len(frame) * 100.0, 1),
                        "total_pnl": round(float(pnl.sum()), 0),
                        "avg_pnl": round(float(pnl.mean()), 0),
                        "median_pnl": round(float(pnl.median()), 0),
                        "max_drawdown": round(_pnl_drawdown(pnl), 0),
                        "total_premium": round(float(frame["premium_outlay"].sum()), 0),
                        "return_on_premium_pct": round(
                            float(pnl.sum() / frame["premium_outlay"].sum() * 100.0), 2
                        )
                        if frame["premium_outlay"].sum() > 0
                        else 0.0,
                        "profit_factor": round(gross_win / gross_loss, 2)
                        if gross_loss > 0
                        else (float("inf") if gross_win > 0 else 0.0),
                    }
                )
    return pd.DataFrame(rows)


# ─────────────────────────────────────────────────────────────────────────────
# Summary helpers
# ─────────────────────────────────────────────────────────────────────────────


def scenario_report(
    live_result,
    sessions: pd.DataFrame,
    *,
    frame: pd.DataFrame | None = None,
    base_iv: float = 0.15,
    chain: OptionChain | None = None,
    rows: Sequence[OIRow] | None = None,
    spot: float | None = None,
    config: Nifty3PConfig | None = None,
    seeds: int = 3,
    synth_days: int = 24,
    lot_size: int = 75,
) -> dict:
    """Run the four scenario layers and return a JSON-friendly bundle."""
    config = config or Nifty3PConfig()
    profile = intraday_vol_profile(frame) if frame is not None else _default_profile()
    sessions_live = _live_sessions(frame) if frame is not None else []
    if spot is not None and float(spot) > 0:
        start_price = float(spot)
    elif frame is not None and len(frame):
        start_price = float(frame["close"].iloc[-1])
    else:
        start_price = 25_000.0
    synth_summary, synth_raw = run_synthetic_scenarios(
        config,
        seeds=seeds,
        days=synth_days,
        start_price=start_price,
        profile=profile,
        live_sessions=sessions_live,
    )
    oi_rows = list(rows or [])
    if not oi_rows and chain is not None:
        oi_rows = [
            OIRow(
                strike=float(row["strike"]),
                put_oi=float(row["put_oi"]),
                call_oi=float(row["call_oi"]),
            )
            for _, row in chain.rows.iterrows()
        ]
    if not oi_rows and start_price:
        oi_rows = synthetic_oi_rows(float(start_price))
    oi_table = (
        oi_gate_stress(
            list(getattr(live_result, "signals", [])),
            list(getattr(live_result, "trades", [])),
            oi_rows,
            float(spot or start_price),
            config,
        )
        if oi_rows
        else pd.DataFrame()
    )
    option_table = option_scenario_table(
        list(getattr(live_result, "trades", [])),
        base_iv=base_iv,
        lot_size=lot_size,
    )
    return {
        "regime": regime_metrics(getattr(live_result, "trades", []), sessions),
        "synthetic": synth_summary,
        "synthetic_raw": synth_raw,
        "oi_stress": oi_table,
        "option_premium": option_table,
    }


__all__ = [
    "REGIME_ORDER",
    "ScenarioSpec",
    "scenario_catalog",
    "prepare_vix",
    "session_table",
    "regime_metrics",
    "intraday_vol_profile",
    "generate_synthetic_path",
    "run_synthetic_scenarios",
    "oi_base_from_rows",
    "scenario_oi_ladder",
    "synthetic_oi_rows",
    "oi_gate_stress",
    "black_scholes_price",
    "atm_iv_from_chain",
    "simulate_option_trades",
    "option_scenario_table",
    "scenario_report",
]
