"""Seeded placebo levels and exploratory feature discrimination statistics."""
import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu


def generate_controls(levels, count=30, clearance=15, seed=42):
    prices = np.array([x["price"] for x in levels], dtype=float)
    candidates = np.arange(prices.min(), prices.max() + 0.001, 0.25)
    candidates = candidates[np.min(abs(candidates[:, None] - prices), axis=1) >= clearance]
    if len(candidates) < count:
        raise ValueError("Not enough eligible non-level control prices.")
    sample = np.random.default_rng(seed).choice(candidates, size=count, replace=False)
    return [{"price": float(p), "tag": "control"} for p in sorted(sample)]


def rank_features(manual, controls):
    records = []
    for name in manual.select_dtypes(include="number").columns:
        if name == "price":
            continue
        x = manual[name].replace([np.inf, -np.inf], np.nan).dropna().to_numpy()
        y = controls[name].replace([np.inf, -np.inf], np.nan).dropna().to_numpy()
        if len(x) < 3 or len(y) < 3 or len(np.unique(np.r_[x, y])) < 2:
            continue
        u, p = mannwhitneyu(x, y, alternative="two-sided", method="asymptotic")
        delta = 2 * u / (len(x) * len(y)) - 1
        records.append({"feature": name, "manual_n": len(x), "control_n": len(y),
                        "manual_mean": np.mean(x), "control_mean": np.mean(y),
                        "manual_median": np.median(x), "control_median": np.median(y),
                        "mean_ratio": np.mean(x) / np.mean(y) if np.mean(y) != 0 else np.nan,
                        "median_ratio": np.median(x) / np.median(y) if np.median(y) != 0 else np.nan,
                        "mann_whitney_u": u, "p_value": p, "rank_biserial": delta,
                        "discrimination": abs(delta),
                        "feature_role": "future_outcome" if any(t in name for t in
                            ("bounce", "breakout", "mfe", "mae", "win_rate", "setup_n", "reaction_n")) else "historical_descriptor"})
    columns = ["feature", "manual_n", "control_n", "manual_mean", "control_mean", "manual_median",
               "control_median", "mean_ratio", "median_ratio", "mann_whitney_u", "p_value",
               "rank_biserial", "discrimination", "feature_role", "q_value_bh"]
    if not records:
        return pd.DataFrame(columns=columns)
    out = pd.DataFrame(records).sort_values("p_value").reset_index(drop=True)
    adjusted = out.p_value.to_numpy() * len(out) / np.arange(1, len(out) + 1)
    out["q_value_bh"] = np.minimum(1, np.minimum.accumulate(adjusted[::-1])[::-1])
    return out.sort_values(["discrimination", "q_value_bh"], ascending=[False, True]).reset_index(drop=True)


def reaction_signatures(events, horizon=12):
    """Compare available-at-signal features conditional on later bounce/breakout."""
    names = ["atr_prior", "tolerance", "approach_side", "upper_wick_body", "lower_wick_body"]
    names += [c for c in events.columns if c.endswith("_distance")]
    if events.empty:
        return pd.DataFrame(columns=["feature", "bounce_n", "breakout_n", "bounce_median", "breakout_median", "discrimination", "p_value", "q_value_bh"])
    eligible = events.loc[events.independent & events[f"complete_{horizon}"]].copy()
    for bucket in ("opening", "mid", "closing"):
        name = f"time_{bucket}"
        eligible[name] = (eligible.time_bucket == bucket).astype(float)
        names.append(name)
    bounce = eligible.loc[eligible[f"bounce_{horizon}"] == 1, names]
    breakout = eligible.loc[eligible[f"breakout_{horizon}"] == 1, names]
    ranking = rank_features(bounce, breakout)
    ranking["horizon_bars"] = horizon
    return ranking.rename(columns={c: c.replace("manual_", "bounce_").replace("control_", "breakout_") for c in ranking.columns})
