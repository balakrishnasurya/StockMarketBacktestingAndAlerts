"""Causal candle features and explicitly future-labelled reaction observations.

Timestamps are candle opens. Signals are known at timestamp + five minutes.
Fractals become available only after their right-hand confirmation bar closes.
"""
import numpy as np
import pandas as pd

from config import LEVEL_DNA_DEFAULTS


def prepare_features(bars, daily, options=None):
    cfg = {**LEVEL_DNA_DEFAULTS, **(options or {})}
    f = bars.copy().reset_index(drop=True)
    f["session"] = f.timestamp.dt.date
    f["session_id"] = pd.factorize(f.session, sort=True)[0]
    tr = pd.concat([f.high - f.low, (f.high - f.close.shift()).abs(),
                    (f.low - f.close.shift()).abs()], axis=1).max(axis=1)
    # Prior Wilder ATR: zone width is fixed before the touching candle opens.
    f["atr"] = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean().shift()
    f["fixed_tolerance"] = cfg["fixed_tolerance"]
    f["adaptive_tolerance"] = cfg["atr_multiplier"] * f.atr
    mode = cfg["zone_mode"]
    if mode not in ("fixed", "adaptive", "max"):
        raise ValueError("zone_mode must be fixed, adaptive or max.")
    f["tolerance"] = (f[["fixed_tolerance", "adaptive_tolerance"]].max(axis=1)
                      if mode == "max" else f[f"{mode}_tolerance"])
    body = (f.close - f.open).abs().clip(lower=0.05)
    f["upper_wick_body"] = (f.high - f[["open", "close"]].max(axis=1)) / body
    f["lower_wick_body"] = (f[["open", "close"]].min(axis=1) - f.low) / body
    minute = f.timestamp.dt.hour * 60 + f.timestamp.dt.minute
    f["time_bucket"] = np.select([minute < 600, minute < 810], ["opening", "mid"], default="closing")
    structures = structure_features(f, daily)
    f = pd.concat([f, structures], axis=1)
    for k in cfg["swing_windows"]:
        # Strict fractals: plateaus do not create multiple pivots.
        highs = pd.concat([f.high.shift(j) for j in range(-k, k + 1) if j], axis=1).max(axis=1)
        lows = pd.concat([f.low.shift(j) for j in range(-k, k + 1) if j], axis=1).min(axis=1)
        valid = (np.arange(len(f)) >= k) & (np.arange(len(f)) < len(f) - k)
        for side, mask, price in (("high", (f.high > highs) & valid, f.high),
                                  ("low", (f.low < lows) & valid, f.low)):
            # Pivot value and origin are attached to the CONFIRMATION bar.
            f[f"swing_{side}_{k}"] = price.where(mask).shift(k)
            f[f"swing_origin_{side}_{k}"] = pd.Series(np.arange(len(f)), index=f.index).where(mask).shift(k)
    f.attrs["structures"] = list(structures.columns)
    f.attrs["options"] = cfg
    return f


def structure_features(f, daily):
    """Join previous completed daily bars and release opening ranges at close."""
    d = daily.sort_values("timestamp").copy()
    d["available"] = d.timestamp.dt.normalize() + pd.Timedelta(hours=15, minutes=30)
    s = pd.DataFrame({"available": d.available, "pdh": d.high, "pdl": d.low, "pdc": d.close})
    for n in (5, 20):
        s[f"prev_{n}d_high"] = d.high.rolling(n, min_periods=n).max()
        s[f"prev_{n}d_low"] = d.low.rolling(n, min_periods=n).min()
    p = (d.high + d.low + d.close) / 3
    bc = (d.high + d.low) / 2
    s["pivot"], s["bc"], s["tc"] = p, np.minimum(bc, 2 * p - bc), np.maximum(bc, 2 * p - bc)
    s["s1"], s["r1"] = 2 * p - d.high, 2 * p - d.low
    s["s2"], s["r2"] = p - (d.high - d.low), p + (d.high - d.low)
    s["s3"], s["r3"] = d.low - 2 * (d.high - p), d.high + 2 * (p - d.low)
    # Query at session start: today's daily candle is never joined intraday.
    out = pd.merge_asof(pd.DataFrame({"available": f.timestamp.dt.normalize()}),
                        s.assign(daily_session=d.timestamp.dt.date).sort_values("available"),
                        on="available", direction="backward")
    previous_sessions = f[["session"]].drop_duplicates().session.shift()
    previous_by_day = dict(zip(f.session.drop_duplicates(), previous_sessions))
    expected = f.session.map(previous_by_day)
    stale = ((expected.notna() & (out.daily_session != expected)) |
             ((out.available - pd.to_datetime(out.daily_session).dt.tz_localize(f.timestamp.dt.tz)) > pd.Timedelta(days=4)))
    out = out.drop(columns=["available", "daily_session"])
    out.loc[stale, :] = np.nan
    for name in ("or5_high", "or5_low", "or15_high", "or15_low", "gap_open", "gap_prev_close"):
        out[name] = np.nan
    for _, group in f.groupby("session", sort=False):
        first = group.iloc[0]
        if first.timestamp.hour != 9 or first.timestamp.minute != 15:
            continue  # Partial sessions do not invent opening ranges.
        ix = group.index
        out.loc[ix, "gap_open"] = first.open
        out.loc[ix, "gap_prev_close"] = out.loc[ix, "pdc"].to_numpy()
        out.loc[ix, "or5_high"], out.loc[ix, "or5_low"] = first.high, first.low
        if len(group) >= 3 and group.timestamp.iloc[2] - first.timestamp == pd.Timedelta(minutes=10):
            ready = ix[2:]
            out.loc[ready, "or15_high"] = group.high.iloc[:3].max()
            out.loc[ready, "or15_low"] = group.low.iloc[:3].min()
    return out


def _setup_result(i, direction, arrays, tolerance, horizon=12):
    """Signal at i close; next-open entry; first target/stop wins (ties lose)."""
    opens, highs, lows, closes, stamps = arrays
    end = i + horizon
    if end >= len(opens) or stamps[end] - stamps[i] != horizon * 300_000_000_000:
        return np.nan
    entry = opens[i + 1]
    for j in range(i + 1, end + 1):
        adverse = entry - lows[j] if direction == 1 else highs[j] - entry
        favorable = highs[j] - entry if direction == 1 else entry - lows[j]
        if adverse >= tolerance:
            return 0.0
        if favorable >= 2 * tolerance:
            return 1.0
    return float(direction * (closes[end] - entry) > 0)


def profile_levels(f, levels):
    """Return one row per price plus ALL touches; independent events score reactions."""
    cfg = f.attrs["options"]
    n = len(f)
    if not n:
        raise ValueError("No closed five-minute bars to profile.")
    opens, highs, lows, closes = [f[c].to_numpy(float) for c in ("open", "high", "low", "close")]
    # pandas 3 may store datetime64[us]; enforce nanoseconds before gap checks.
    stamps = f.timestamp.dt.as_unit("ns").astype("int64").to_numpy()
    arrays = opens, highs, lows, closes, stamps
    tolerances = f.tolerance.to_numpy(float)
    rows, all_events = [], []
    final_session = int(f.session_id.iloc[-1])
    for level in levels:
        price, tag = float(level["price"]), level.get("tag", "default")
        touched = (lows <= price + tolerances) & (highs >= price - tolerances)
        indices = np.flatnonzero(touched)
        row = {"price": price, "tag": tag, "touch_count": len(indices),
               "touch_sessions": int(f.loc[touched, "session"].nunique()),
               "round_50_distance": abs(price - round(price / 50) * 50),
               "round_100_distance": abs(price - round(price / 100) * 100)}
        for mode in ("fixed", "adaptive"):
            t = f[f"{mode}_tolerance"].to_numpy()
            row[f"{mode}_touch_count"] = int(((lows <= price + t) & (highs >= price - t)).sum())
        for name in f.attrs["structures"]:
            distances = (f[name] - price).abs()
            row[f"{name}_distance"] = float(distances.iloc[-1])
            row[f"{name}_match"] = float(distances.iloc[-1] <= tolerances[-1]) if pd.notna(distances.iloc[-1]) else np.nan
            row[f"{name}_exact"] = float(distances.iloc[-1] <= 0.05) if pd.notna(distances.iloc[-1]) else np.nan
            valid_touches = touched & distances.notna().to_numpy()
            row[f"{name}_touch_alignment_rate"] = float((distances.loc[valid_touches] <= f.loc[valid_touches, "tolerance"]).mean()) if valid_touches.any() else np.nan
        for half in cfg["half_lives"]:
            age = final_session - f.loc[touched, "session_id"].to_numpy()
            row[f"touch_score_hl_{half}"] = float(np.exp2(-age / half).sum())
        row["bars_since_touch"] = n - 1 - indices[-1] if len(indices) else np.nan
        row["sessions_since_touch"] = final_session - int(f.session_id.iloc[indices[-1]]) if len(indices) else np.nan
        row["days_since_touch"] = (f.session.iloc[-1] - f.session.iloc[indices[-1]]).days if len(indices) else np.nan
        reversal_origins = []
        for k in cfg["swing_windows"]:
            for side in ("high", "low"):
                mask = (f[f"swing_{side}_{k}"] - price).abs() <= f.tolerance
                row[f"swing_{side}_k{k}_count"] = int(mask.sum())
                reversal_origins.extend(f.loc[mask, f"swing_origin_{side}_{k}"].astype(int).tolist())
        last_reversal = max(reversal_origins) if reversal_origins else None
        row["bars_since_swing_reversal"] = n - 1 - last_reversal if last_reversal is not None else np.nan
        row["sessions_since_swing_reversal"] = final_session - int(f.session_id.iloc[last_reversal]) if last_reversal is not None else np.nan
        row["days_since_swing_reversal"] = (f.session.iloc[-1] - f.session.iloc[last_reversal]).days if last_reversal is not None else np.nan
        for wick in ("upper_wick_body", "lower_wick_body"):
            row[f"mean_{wick}"] = f.loc[touched, wick].mean()
        for bucket in ("opening", "mid", "closing"):
            row[f"touch_{bucket}_share"] = (f.loc[touched, "time_bucket"] == bucket).mean() if len(indices) else np.nan
        # Approach side must be known BEFORE this candle; retain last outside close.
        outside = pd.Series(np.where(closes > price + tolerances, 1,
                                     np.where(closes < price - tolerances, -1, np.nan)))
        approach = outside.ffill().shift().to_numpy()
        events, last_independent, roles = [], -100, []
        for i in indices:
            side = approach[i]
            independent = i - last_independent >= cfg["setup_horizon"] + 1
            if independent:
                last_independent = i
            event = {"price": price, "tag": tag, "bar_index": int(i), "timestamp": str(f.timestamp.iloc[i]),
                     "signal_at": str(f.timestamp.iloc[i] + pd.Timedelta(minutes=5)),
                     "tolerance": tolerances[i], "atr_prior": f.atr.iloc[i],
                     "approach_side": side, "independent": independent,
                     "time_bucket": f.time_bucket.iloc[i], "upper_wick_body": f.upper_wick_body.iloc[i],
                     "lower_wick_body": f.lower_wick_body.iloc[i]}
            for name in f.attrs["structures"]:
                event[f"{name}_distance"] = abs(float(f[name].iloc[i]) - price)
            direction = side if np.isfinite(side) else 0
            if direction:
                role = int(np.sign(closes[i] - price))
                if independent and role:
                    roles.append(role)
            for h in (3, 6, 12):
                valid = direction != 0 and i + h < n and stamps[i + h] - stamps[i] == h * 300_000_000_000
                event[f"complete_{h}"] = bool(valid)
                for metric in ("return_pts", "return_pct", "mfe", "mae", "bounce", "breakout"):
                    event[f"{metric}_{h}"] = np.nan
                if valid:
                    event[f"return_pts_{h}"] = closes[i + h] - closes[i]
                    event[f"return_pct_{h}"] = 100 * (closes[i + h] / closes[i] - 1)
                    hi, lo = highs[i + 1:i + h + 1].max(), lows[i + 1:i + h + 1].min()
                    event[f"mfe_{h}"] = max(0, hi - closes[i] if direction == 1 else closes[i] - lo)
                    event[f"mae_{h}"] = max(0, closes[i] - lo if direction == 1 else hi - closes[i])
                    movement = direction * (closes[i + 1:i + h + 1] - price)
                    hits = np.flatnonzero(abs(movement) > tolerances[i])
                    first = movement[hits[0]] if len(hits) else 0
                    event[f"bounce_{h}"], event[f"breakout_{h}"] = float(first > 0), float(first < 0)
            rejection = direction and direction * (closes[i] - price) > tolerances[i] and (
                f.lower_wick_body.iloc[i] >= 1 if direction == 1 else f.upper_wick_body.iloc[i] >= 1)
            event["rejection_signal"] = bool(rejection)
            event["rejection_win"] = _setup_result(i, direction, arrays, tolerances[i], cfg["setup_horizon"]) if rejection else np.nan
            # Retest requires a PRIOR close crossing both zone edges, then first retest.
            retest_direction = 0
            for j in range(max(1, i - 6), i):
                if stamps[i] - stamps[j - 1] != (i - j + 1) * 300_000_000_000:
                    continue
                d = 1 if closes[j] > price + tolerances[j] and closes[j - 1] < price - tolerances[j] else (
                    -1 if closes[j] < price - tolerances[j] and closes[j - 1] > price + tolerances[j] else 0)
                if d and not touched[j + 1:i].any() and d * (closes[i] - price) > tolerances[i]:
                    retest_direction = d
            event["retest_signal"] = bool(retest_direction)
            event["retest_win"] = _setup_result(i, retest_direction, arrays, tolerances[i], cfg["setup_horizon"]) if retest_direction else np.nan
            events.append(event)
        row["polarity_flip_count"] = int(np.count_nonzero(np.diff(roles)))
        row["independent_touch_count"] = sum(e["independent"] for e in events)
        for h in (3, 6, 12):
            eligible = [e for e in events if e["independent"] and e[f"complete_{h}"]]
            row[f"reaction_n_{h}"] = len(eligible)
            for metric in ("bounce", "breakout"):
                row[f"{metric}_rate_{h}"] = np.mean([e[f"{metric}_{h}"] for e in eligible]) if eligible else np.nan
            for metric in ("mfe", "mae"):
                values = [e[f"{metric}_{h}"] for e in eligible]
                for q, label in ((0.5, "median"), (0.75, "p75")):
                    row[f"{metric}_{label}_{h}"] = np.quantile(values, q) if values else np.nan
        for setup in ("rejection", "retest"):
            values = [e[f"{setup}_win"] for e in events if e["independent"] and np.isfinite(e[f"{setup}_win"])]
            row[f"{setup}_setup_n"] = len(values)
            row[f"{setup}_win_rate"] = np.mean(values) if values else np.nan
        rows.append(row)
        all_events.extend(events)
    return pd.DataFrame(rows), pd.DataFrame(all_events)
