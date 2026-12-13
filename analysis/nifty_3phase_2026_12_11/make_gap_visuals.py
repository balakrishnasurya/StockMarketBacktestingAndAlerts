"""Visuals explaining the 50% vs 75% gap cutoff.

    python analysis/nifty_3phase_2026_12_11/make_gap_visuals.py

Produces two files next to this script:
  gap_rule_concept.png  - diagram: what "50% of the gap" and "75% cutoff" mean,
                          using the 2026-12-11 numbers.
  gap_rule_data.png     - the 475-trade replay: each trade by progress vs its R,
                          R per bucket, and kept R as a function of the cutoff.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
BG = "#0f1419"
PANEL = "#131a21"
GRID = "#243039"
TEXT = "#e6edf3"
MUTED = "#9aa7b2"
GREEN = "#26a69a"
AMBER = "#ffb74d"
RED = "#ef5350"
ORANGE = "#ff8f4d"
BLUE = "#4da3ff"

BUCKETS = ["0-25%", "25-50%", "50-75%", "75-100%", ">100%"]
BUCKET_COUNTS = [275, 140, 43, 11, 6]
BUCKET_TOTAL_R = [62.30, 45.36, 12.52, -6.00, -1.00]
BUCKET_AVG_R = [0.227, 0.324, 0.291, -0.545, -0.167]


def style(ax) -> None:
    ax.set_facecolor(PANEL)
    for spine in ax.spines.values():
        spine.set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=9)
    ax.grid(color=GRID, linewidth=0.7, alpha=0.7)


def concept() -> None:
    broken, next_level = 25776.10, 25864.00
    gap = next_level - broken
    half = broken + 0.5 * gap
    three_quarter = broken + 0.75 * gap
    entry = 25864.55
    progress = (entry - broken) / gap

    fig, ax = plt.subplots(figsize=(13.2, 7.0), dpi=150)
    fig.patch.set_facecolor(BG)
    style(ax)
    ax.set_xlim(0, 10)
    ax.set_ylim(25766, 25893)
    ax.set_xticks([])

    # price bands
    ax.axhspan(broken, half, color=GREEN, alpha=0.13, lw=0)
    ax.axhspan(half, three_quarter, color=AMBER, alpha=0.13, lw=0)
    ax.axhspan(three_quarter, next_level, color=RED, alpha=0.15, lw=0)
    ax.axhspan(next_level, 25882, color="#5c1a1a", alpha=0.35, lw=0)

    # level lines
    ax.axhline(broken, color=BLUE, linewidth=1.7)
    ax.axhline(half, color=ORANGE, linewidth=1.6, linestyle="--")
    ax.axhline(three_quarter, color=RED, linewidth=2.1)
    ax.axhline(next_level, color=BLUE, linewidth=1.7)

    # left-side level labels
    left = 0.18
    ax.text(left, broken + 1.6, "BROKEN PHASE-1 LEVEL   25,776.10", color=BLUE,
            fontsize=10, va="bottom", fontweight="bold")
    ax.text(left, half + 1.4, f"50% of gap   {half:,.2f}", color=ORANGE, fontsize=9.5, va="bottom")
    ax.text(left, three_quarter + 1.4, f"75% of gap   {three_quarter:,.2f}", color=RED,
            fontsize=9.5, va="bottom")
    ax.text(left, next_level + 1.6, "NEXT PHASE-1 LEVEL   25,864.00", color=BLUE,
            fontsize=10, va="bottom", fontweight="bold")

    # gap arrow
    ax.annotate("", xy=(0.75, next_level), xytext=(0.75, broken),
                arrowprops=dict(arrowstyle="<->", color=MUTED, lw=1.1))
    ax.text(0.9, 25801, f"gap {gap:,.2f} pts", color=MUTED,
            fontsize=9, va="center", ha="center", rotation=90)

    # right-side zone labels
    right = 9.82
    ax.text(right, (broken + half) / 2, "0-50%  ·  your rule: setup allowed", color=GREEN,
            fontsize=10, ha="right", va="center", fontweight="bold")
    ax.text(right, (half + three_quarter) / 2, "50-75%  ·  data says still profitable\n(+12.52R over 43 trades)",
            color=AMBER, fontsize=9, ha="right", va="center")
    ax.text(right, (three_quarter + next_level) / 2, "75-100%  ·  losing zone\n(-6.00R over 11 trades)",
            color=RED, fontsize=9, ha="right", va="center", fontweight="bold")
    ax.text(left, 25870.5, ">100%  ·  already past the next level  (-1.00R over 6 trades)",
            color="#ff8a80", fontsize=9, ha="left", va="center")

    # example entries
    for frac, label, color, dy in (
        (0.18, f"entry at 18% of the gap  ({broken + 0.18 * gap:,.2f})", GREEN, 2.2),
        (0.62, f"entry at 62% of the gap  ({broken + 0.62 * gap:,.2f})", AMBER, 2.2),
        (0.90, f"entry at 90% of the gap  ({broken + 0.90 * gap:,.2f})", RED, -6.4),
    ):
        price = broken + frac * gap
        ax.plot(3.55, price, marker="o", markersize=7, color=color, zorder=5, markeredgecolor=BG)
        ax.text(3.75, price + dy, label, color=color, fontsize=9, va="center")
        ax.text(3.55, price + (2.1 if dy > 0 else -2.1), f"{frac:.0%}", color=color,
                fontsize=7.5, ha="center", va="center")

    # Friday trade
    ax.plot(7.6, entry, marker="D", markersize=11, color="#ffd54f", zorder=6, markeredgecolor=BG)
    ax.annotate(
        f"2026-12-11  12:55 CE\nentry {entry:,.2f} = {entry - broken:,.2f} pts\n"
        f"= {progress * 100:.1f}% of the gap\n→ refused by both 50% and 75% rules",
        xy=(7.6, entry), xytext=(6.05, 25891.5),
        color="#ffd54f", fontsize=9.5, ha="left", va="top",
        arrowprops=dict(arrowstyle="->", color="#ffd54f", lw=1.2),
    )

    ax.set_ylabel("NIFTY price (Fri 11 Dec 2026 levels)", color=MUTED, fontsize=9.5)
    ax.set_title("What “50% of the gap” means, and where the 75% cutoff comes from",
                 color=TEXT, fontsize=13, loc="left", pad=12)
    fig.text(0.01, 0.012,
             "Your rule: no fresh setup once the entry is in the upper half of the gap. "
             "75% cutoff: keep setups until the entry has covered three quarters of the gap — "
             "the replay shows that is where the losing tail starts.",
             color="#6b7885", fontsize=8.5)
    fig.tight_layout(rect=(0, 0.035, 1, 1))
    fig.savefig(HERE / "gap_rule_concept.png", facecolor=fig.get_facecolor())
    print("saved gap_rule_concept.png")


def data() -> None:
    df = pd.read_csv(HERE / "half_gap_trades.csv").dropna(subset=["progress_pct"]).reset_index(drop=True)
    progress = df["progress_pct"].to_numpy()
    r = df["R"].to_numpy()

    fig = plt.figure(figsize=(13.8, 9.6), dpi=150)
    fig.patch.set_facecolor(BG)
    gs = fig.add_gridspec(2, 2, height_ratios=[1.15, 1.0], hspace=0.40, wspace=0.22,
                          left=0.07, right=0.98, top=0.91, bottom=0.09)

    # ── scatter ───────────────────────────────────────────────────────────
    ax = fig.add_subplot(gs[0, 0])
    style(ax)
    ax.axvspan(0, 50, color=GREEN, alpha=0.10, lw=0)
    ax.axvspan(50, 75, color=AMBER, alpha=0.10, lw=0)
    ax.axvspan(75, 160, color=RED, alpha=0.12, lw=0)
    rng = np.random.default_rng(7)
    jx = rng.normal(0, 1.1, len(progress))
    jy = rng.normal(0, 0.045, len(r))
    ce = df["side"].to_numpy() == "CE"
    ax.scatter(progress[ce] + jx[ce], r[ce] + jy[ce], s=17, color=BLUE, alpha=0.55,
               linewidths=0, label="CE")
    ax.scatter(progress[~ce] + jx[~ce], r[~ce] + jy[~ce], s=17, color="#ce93d8", alpha=0.55,
               linewidths=0, label="PE")
    ax.axhline(0, color=MUTED, linewidth=0.9)
    ax.axvline(50, color=ORANGE, linewidth=1.5, linestyle="--")
    ax.axvline(75, color=RED, linewidth=1.8)
    ax.set_xlim(0, 160)
    ax.set_ylim(-1.7, 2.25)
    ax.set_xlabel("entry progress through the gap (%)", color=MUTED, fontsize=9.5)
    ax.set_ylabel("trade result (R)", color=MUTED, fontsize=9.5)
    ax.set_title("Every trade of the 5-min replay (n=475)", color=TEXT, fontsize=11, loc="left")
    ax.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=MUTED, fontsize=8, loc="lower left")
    ax.text(46, 2.05, "0-50%  allowed", color=GREEN, fontsize=8.5, ha="right", fontweight="bold")
    ax.text(62.5, 2.05, "50-75%  still +R", color=AMBER, fontsize=8.5, ha="center", fontweight="bold")
    ax.text(79, 2.05, "75%+  the losing tail (flat / negative R)", color=RED, fontsize=8.5,
            ha="left", fontweight="bold")
    ax.text(158, -1.5, "+1.5R = target hit  ·  -1.0R = stop hit", color=MUTED, fontsize=7.5,
            ha="right", va="bottom")

    # ── bucket bars ───────────────────────────────────────────────────────
    ax2 = fig.add_subplot(gs[0, 1])
    style(ax2)
    x = np.arange(len(BUCKETS))
    colors = [GREEN if value > 0 else RED for value in BUCKET_TOTAL_R]
    bars = ax2.bar(x, BUCKET_TOTAL_R, color=colors, alpha=0.85, width=0.62)
    ax2.axhline(0, color=MUTED, linewidth=0.9)
    ax2.set_xticks(x)
    ax2.set_xticklabels(BUCKETS, color=MUTED, fontsize=9)
    ax2.set_ylabel("total R of the bucket", color=MUTED, fontsize=9.5)
    ax2.set_title("Total R by entry progress", color=TEXT, fontsize=11, loc="left")
    for bar, count, total, avg in zip(bars, BUCKET_COUNTS, BUCKET_TOTAL_R, BUCKET_AVG_R):
        y = bar.get_height()
        va = "bottom" if y >= 0 else "top"
        offset = 1.8 if y >= 0 else -1.8
        ax2.text(bar.get_x() + bar.get_width() / 2, y + offset,
                 f"n={count}\n{total:+.2f}R · avg {avg:+.2f}",
                 color=TEXT, fontsize=8, ha="center", va=va)
    ax2.set_ylim(-14, 82)
    ax2.set_xlim(-0.55, 4.75)
    ax2.text(0.98, 0.97, "cut at 50% → keeps n=415  (+107.66R)\ncut at 75% → keeps n=458 (+120.18R)",
             transform=ax2.transAxes, color=TEXT, fontsize=8.5, va="top", ha="right")

    # ── kept R vs cutoff ──────────────────────────────────────────────────
    ax3 = fig.add_subplot(gs[1, :])
    style(ax3)
    cutoffs = np.arange(0, 161)
    kept = [r[progress < cutoff].sum() for cutoff in cutoffs]
    neutral = r.sum()
    ax3.plot(cutoffs, kept, color=BLUE, linewidth=2.2, zorder=4)
    ax3.axhline(neutral, color=MUTED, linewidth=1.0, linestyle=":")
    ax3.text(160, neutral - 3.5, f"current rule: {neutral:+.2f}R (all trades)", color=MUTED,
             fontsize=8.5, ha="right", va="top")
    for cutoff, color, label, tx, ty in ((50, ORANGE, "50% cutoff", 36, 88), (75, RED, "75% cutoff", 84, 103)):
        value = r[progress < cutoff].sum()
        ax3.plot(cutoff, value, marker="o", markersize=9, color=color, zorder=5)
        ax3.annotate(f"{label} → kept {value:+.2f}R", xy=(cutoff, value), xytext=(tx, ty),
                     color=color, fontsize=9.5, ha="left",
                     arrowprops=dict(arrowstyle="->", color=color, lw=1.0))
    ax3.set_xlim(0, 160)
    ax3.set_ylim(-6, 132)
    ax3.set_xlabel("refuse every setup whose entry progress is above this % of the gap",
                   color=MUTED, fontsize=9.5)
    ax3.set_ylabel("total R of the trades kept", color=MUTED, fontsize=9.5)
    ax3.set_title("Why 75% and not 50% — kept R peaks when the losing tail is cut, "
                  "not when the profitable 50-75% zone is also cut",
                  color=TEXT, fontsize=11, loc="left")

    fig.suptitle("The gap-progress rule, visualised", color=TEXT, fontsize=14, x=0.07, ha="left", y=0.985)
    fig.text(0.07, 0.02,
             "Data: current-rule 5-min replay (485 trades, 475 with a measurable next Phase-1 level), auto Phase-1 ladders. "
             "Progress = (entry − broken level) / (next level − broken level); PE mirrored. Shadow analysis, no re-anchor modelled.",
             color="#6b7885", fontsize=8)
    fig.savefig(HERE / "gap_rule_data.png", facecolor=fig.get_facecolor())
    print("saved gap_rule_data.png")


if __name__ == "__main__":
    concept()
    data()
