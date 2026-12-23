"""Three deterministic as-of detectors. Manual labels enter ONLY benchmark()."""
import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.signal import find_peaks
from scipy.stats import gaussian_kde
from sklearn.cluster import DBSCAN


def spaced(candidates, spacing, limit=30):
    chosen = []
    for price, score in sorted(candidates, key=lambda x: (-x[1], x[0])):
        if np.isfinite(price) and all(abs(price - p) >= spacing for p in chosen):
            chosen.append(float(price))
            if len(chosen) >= limit:
                break
    return sorted(chosen)


def detect(f):
    cfg = f.attrs["options"]
    last = int(f.session_id.iloc[-1])
    recent = f.loc[f.session_id > last - cfg["detector_sessions"]]
    points, weights = [], []
    # Single k prevents counting the same pivot repeatedly across window sizes.
    for side in ("high", "low"):
        col = f"swing_{side}_3"
        valid = recent.loc[recent[col].notna()]
        points.extend(valid[col].tolist())
        weights.extend(np.exp2(-(last - valid.session_id.to_numpy()) / 5).tolist())
    points, weights = np.array(points), np.array(weights)
    atr = float(f.atr.iloc[-1])
    atr = atr if np.isfinite(atr) else cfg["fixed_tolerance"] / cfg["atr_multiplier"]
    spacing = max(cfg["detector_spacing"], 2 * atr)
    candidates = {"recency_kde": [], "pivot_dbscan": [], "session_structure": []}
    if len(points) >= 3 and np.ptp(points) > 0:
        grid = np.arange(points.min() - spacing, points.max() + spacing + 1, 1.0)
        # Fixed minimum bandwidth in points, independent of the manual labels.
        kde = gaussian_kde(points, weights=weights)
        kde.set_bandwidth(max(kde.factor, max(8, atr * 0.35) / np.std(points, ddof=1)))
        density = kde(grid)
        peaks, props = find_peaks(density, distance=max(1, int(spacing)), prominence=density.max() * 0.03)
        candidates["recency_kde"] = list(zip(grid[peaks], props["prominences"]))
        labels = DBSCAN(eps=max(8, atr * 0.35), min_samples=3).fit_predict(points[:, None])
        for label in sorted(set(labels) - {-1}):
            mask = labels == label
            candidates["pivot_dbscan"].append((np.average(points[mask], weights=weights[mask]), weights[mask].sum()))
    names = ["pdh", "pdl", "pdc", "gap_open", "gap_prev_close", "or5_high", "or5_low", "or15_high", "or15_low"]
    for _, group in recent.groupby("session_id"):
        row = group.iloc[-1]
        weight = float(np.exp2(-(last - row.session_id) / 5))
        for name in names:
            if np.isfinite(row[name]):
                candidates["session_structure"].append((float(row[name]), weight))
    return {name: spaced(values, spacing) for name, values in candidates.items()}


def benchmark(predictions, levels, tolerance=10):
    truth = np.array([x["price"] for x in levels], dtype=float)
    output = {}
    for name, values in predictions.items():
        pred = np.asarray(values, dtype=float)
        matches, used_pred, used_truth = [], set(), set()
        distances = abs(pred[:, None] - truth) if len(pred) else np.empty((0, len(truth)))
        if len(pred):
            # Large invalid penalty maximizes match cardinality before error.
            cost = np.where(distances <= tolerance, distances, 1e6)
            ii, jj = linear_sum_assignment(cost)
            for i, j in zip(ii, jj):
                if distances[i, j] <= tolerance:
                    used_pred.add(int(i))
                    used_truth.add(int(j))
                    matches.append({"predicted": float(pred[i]), "manual": float(truth[j]), "error": float(distances[i, j])})
        tp = len(matches)
        precision, recall = tp / len(pred) if len(pred) else 0, tp / len(truth)
        output[name] = {"predicted_levels": values, "precision": precision, "recall": recall,
                        "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0,
                        "mae_to_nearest_manual": float(distances.min(axis=1).mean()) if len(pred) else None,
                        "manual_mae_to_nearest_prediction": float(distances.min(axis=0).mean()) if len(pred) else None,
                        "matched": matches, "missed": [float(p) for j, p in enumerate(truth) if j not in used_truth],
                        "unmatched_predictions": [float(p) for i, p in enumerate(pred) if i not in used_pred]}
    return output
