"""Render the 2026-12-11 12:55 CE trigger chart used in the analysis.

    python analysis/nifty_3phase_2026_12_11/make_chart.py
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.patches import Rectangle

from nifty_three_phase import prepare_candles

OUT = Path(__file__).resolve().parent / "friday_1255_ce.png"
BREAK_LEVEL = 25776.10
NEXT_MANUAL = 25864.00
NEXT_AUTO = 25940.10
ENTRY = 25864.55
STOP = 25834.55
TARGET = 25909.55


def draw_candles(ax, frame: pd.DataFrame) -> None:
    width = pd.Timedelta(minutes=3.6)
    for _, bar in frame.iterrows():
        color = "#26a69a" if bar["close"] >= bar["open"] else "#ef5350"
        ax.plot([bar["clock"], bar["clock"]], [bar["low"], bar["high"]], color=color,
                linewidth=0.9, zorder=3)
        low = min(bar["open"], bar["close"])
        high = max(bar["open"], bar["close"])
        if high - low < 0.5:
            high = low + 0.5
        ax.add_patch(Rectangle((bar["clock"] - width / 2, low), width, high - low,
                               facecolor=color, edgecolor=color, linewidth=0.6, zorder=4))


def main() -> None:
    frame = prepare_candles(pd.read_csv(ROOT / "data" / "NIFTY50_minutes5.csv"))
    day = frame[frame["timestamp"].dt.date == date(2026, 12, 11)].copy()
    # naive IST clock so matplotlib does not shift the axis to UTC
    day["clock"] = day["timestamp"].dt.tz_localize(None)
    day = day[(day["clock"] >= "2026-12-11 11:00") & (day["clock"] <= "2026-12-11 15:25")].reset_index(drop=True)

    fig, ax = plt.subplots(figsize=(13.5, 6.6), dpi=150)
    fig.patch.set_facecolor("#0f1419")
    ax.set_facecolor("#0f1419")
    for spine in ax.spines.values():
        spine.set_color("#2a3138")
    ax.tick_params(colors="#9aa7b2", labelsize=9)
    ax.grid(color="#1d252c", linewidth=0.7, zorder=0)

    draw_candles(ax, day)
    t0, t1 = day["clock"].iloc[0], day["clock"].iloc[-1]

    ax.axhline(BREAK_LEVEL, color="#4da3ff", linewidth=1.3, zorder=2)
    ax.text(t0, BREAK_LEVEL - 3.2, f"Broken Phase-1 level  {BREAK_LEVEL:,.2f}",
            color="#4da3ff", fontsize=9, va="top")
    ax.axhline(NEXT_MANUAL, color="#ffb74d", linewidth=1.7, zorder=2)
    ax.text(t0, NEXT_MANUAL + 3.0, f"Next Phase-1 level (manual)  {NEXT_MANUAL:,.2f}",
            color="#ffb74d", fontsize=9, va="bottom")
    ax.axhline(NEXT_AUTO, color="#8d9aa6", linewidth=1.0, linestyle="--", zorder=2)
    ax.text(t0, NEXT_AUTO + 3.0, f"Next auto level  {NEXT_AUTO:,.2f}",
            color="#8d9aa6", fontsize=8.5, va="bottom")

    ax.axhline(ENTRY, color="#ffd54f", linewidth=1.5, zorder=5)
    ax.text(t1, ENTRY + 2.6, f"CE entry  {ENTRY:,.2f}", color="#ffd54f",
            fontsize=9.5, ha="right", va="bottom")
    ax.axhline(TARGET, color="#26a69a", linewidth=1.1, linestyle="-.", zorder=5)
    ax.text(t0, TARGET + 2.6, f"target  {TARGET:,.2f}  (+45 pts = 1.5R)",
            color="#26a69a", fontsize=8.5, va="bottom")
    ax.axhline(STOP, color="#ef5350", linewidth=1.1, linestyle="-.", zorder=5)
    ax.text(t0, STOP - 3.0, f"stop  {STOP:,.2f}  (-30 pts)", color="#ef5350",
            fontsize=8.5, va="top")

    def at(clock: str) -> pd.Timestamp:
        return day.loc[day["clock"].dt.strftime("%H:%M") == clock, "clock"].iloc[0]

    ax.annotate("breakout bar 12:30\nclose 25,790.95 > 25,776.10",
                xy=(at("12:30"), 25795.5), xytext=(-118, -18), textcoords="offset points",
                color="#4da3ff", fontsize=8.5, ha="center", va="top",
                arrowprops=dict(arrowstyle="->", color="#4da3ff", lw=1.0))
    ax.annotate("pullback = first red candle 12:50\nhigh 25,864.55  =  trigger line",
                xy=(at("12:50"), 25864.55), xytext=(-150, 44), textcoords="offset points",
                color="#ffb74d", fontsize=8.5, ha="center",
                arrowprops=dict(arrowstyle="->", color="#ffb74d", lw=1.0))
    ax.annotate("12:55 wick 25,891.30 crosses it,\ngreen close 25,866.50  ->  CE entry 25,864.55",
                xy=(at("12:55"), 25891.3), xytext=(96, 24), textcoords="offset points",
                color="#ffd54f", fontsize=8.5, ha="center",
                arrowprops=dict(arrowstyle="->", color="#ffd54f", lw=1.0))
    ax.annotate("entry sits 0.55 pts above the 25,864 level,\nand the 12:55 bar closed above it (25,866.50)",
                xy=(at("12:55"), ENTRY), xytext=(126, -66), textcoords="offset points",
                color="#ffb74d", fontsize=8.5, ha="center",
                arrowprops=dict(arrowstyle="->", color="#ffb74d", lw=1.0, ls=":"))

    ax.set_xlim(t0 - pd.Timedelta(minutes=4), t1 + pd.Timedelta(minutes=4))
    ax.set_ylim(25740, 25975)
    ax.xaxis.set_major_locator(mdates.MinuteLocator(byminute=range(0, 60, 30)))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    ax.set_ylabel("NIFTY 50 (index points)", color="#9aa7b2", fontsize=9)
    ax.set_title("2026-12-11  -  why the CE printed at the 12:55 candle, on the next Phase-1 level",
                 color="#e6edf3", fontsize=12, pad=12, loc="left")
    fig.text(0.01, 0.012,
             "bar-close replay, production defaults (brk_buf 0, trigger = pullback high, trig_buf 0, stop 30, target 1.5R) "
             "-> target hit 14:00, +1.5R, MAE 11.7",
             color="#6b7885", fontsize=8)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(OUT, facecolor=fig.get_facecolor())
    print(f"saved {OUT}")


if __name__ == "__main__":
    main()
