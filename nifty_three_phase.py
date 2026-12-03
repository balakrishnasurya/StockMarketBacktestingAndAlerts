"""
NIFTY 3-Phase Strategy — pure-Python port of the Pine Script v6 indicator.
==========================================================================

This module mirrors the indicator ``NIFTY 3-Phase Strategy [P1 Levels + P2 BOS
+ P3 OI]`` closely enough to test it offline and to run a historical replay:

Phase 1 — geometric level ladder
    Weekly, daily and micro anchors are bisected with geometric means up to
    the configured depth. Chart pivots are collected into a one-point
    histogram, used to snap tree nodes to pivot clusters and to count touches.
    Nodes from the three timeframes are merged inside ``merge_tol`` and then
    thinned so that no two accepted levels are closer than ``min_gap``.
    Optional exact pins and geometric AUX midpoints are added afterwards.

Phase 2 — breakout → pullback → trigger
    CE: a green candle breaks above a level, a later red candle holds the
    level, and the next candle closes through the red candle's high.
    PE: the mirror image below a level.
    A confirmed trigger puts *its own level* on a ``cooldown_bars`` cooldown;
    cooling levels are filtered out before the breakout scan, so a different
    level's breakdown is still detected and a gate-blocked or min-risk
    rejected trigger never starts one.

Phase 3 — option-chain OI gate
    Manual ladder (``strike:putOI:callOI`` in lakh contracts) or two live OI
    values. CE needs ``PutOI - CallOI >= threshold``; PE needs the reverse.
    The broken level is resolved to its nearest strike using
    ``oi_strike_step`` (plus ``oi_strike_offset``); the gate compares OI at
    that exact strike. The gate can also be switched off for pattern-only
    testing.

Important differences from Pine (documented so tests stay honest):
  * Only **closed candles** are replayed. The Pine "Intrabar" mode is not
    simulated because OHLC data cannot tell us the tick order inside a bar.
  * The ladder is rebuilt on the first bar of each session using completed
    weekly/daily periods only. Pine's ``request.security`` without lookahead
    behaves the same way on historical bars.
  * The backtest uses a fixed stop / R-multiple target and a hard square-off.
    The Pine indicator only draws the trade boxes; it does not define an exit
    engine, so the exit assumptions are explicit here.

No UI and no network imports — every function is testable offline.

Alert only. This module never places orders.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, time as dtime
from typing import Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from config import IST

# ─────────────────────────────────────────────────────────────────────────────
# Constants / small helpers
# ─────────────────────────────────────────────────────────────────────────────

CE = "CE"
PE = "PE"

OI_MODE_OFF = "Off (pattern only)"
OI_MODE_LADDER = "Manual ladder"
OI_MODE_TWO = "Two OI values"
OI_MODES = (OI_MODE_LADDER, OI_MODE_TWO, OI_MODE_OFF)

TAG_ORDER = ("W", "D", "M", "P")


def _ist_timestamp(value: object) -> pd.Timestamp:
    """Parse one value as a tz-aware IST timestamp (naive = IST wall-clock)."""
    try:
        stamp = pd.to_datetime(value, errors="coerce")
    except (TypeError, ValueError):
        return pd.NaT
    if stamp is None or pd.isna(stamp):
        return pd.NaT
    if stamp.tzinfo is None:
        return stamp.tz_localize(IST)
    return stamp.tz_convert(IST)


def _as_ist(series: pd.Series) -> pd.Series:
    """Coerce a timestamp column to timezone-aware IST.

    Naive timestamps are read as IST wall-clock. A column that mixes tz-aware
    and naive values cannot be parsed in one vectorised call: pandas coerces
    one half of those rows to ``NaT`` and ``prepare_candles`` would silently
    delete their bars, so such columns are re-parsed value by value.
    """
    ts = pd.to_datetime(series, errors="coerce")
    if ts.isna().any():
        parsed = [_ist_timestamp(value) for value in series]
        ts = pd.Series(pd.DatetimeIndex(parsed), index=ts.index)
    if getattr(ts.dt, "tz", None) is None:
        return ts.dt.tz_localize(IST)
    return ts.dt.tz_convert(IST)


def prepare_candles(df: pd.DataFrame) -> pd.DataFrame:
    """Return a clean, time-sorted OHLCV frame with IST timestamps.

    Duplicate timestamps keep the **newest** row (input order is oldest →
    newest, the documented live-merge convention); timestamps that cannot be
    parsed raise instead of silently deleting their bars.
    """
    if df is None or len(df) == 0:
        return pd.DataFrame(
            columns=["timestamp", "open", "high", "low", "close", "volume"]
        )
    missing = {"timestamp", "open", "high", "low", "close"} - set(df.columns)
    if missing:
        raise ValueError(f"candles are missing columns: {sorted(missing)}")

    out = df.copy()
    raw_timestamps = out["timestamp"]
    out["timestamp"] = _as_ist(raw_timestamps)
    unparsed = out["timestamp"].isna()
    if bool(unparsed.any()):
        examples = [str(value) for value in raw_timestamps[unparsed].head(3)]
        raise ValueError(
            f"candles have {int(unparsed.sum())} unparseable timestamp(s): "
            f"{examples}"
        )
    for col in ("open", "high", "low", "close"):
        out[col] = pd.to_numeric(out[col], errors="coerce")
    if "volume" in out.columns:
        out["volume"] = pd.to_numeric(out["volume"], errors="coerce").fillna(0.0)
    else:
        out["volume"] = 0.0

    out = (
        out.dropna(subset=["open", "high", "low", "close"])
        # Stable sort keeps the input order (oldest → newest) among duplicate
        # timestamps, so ``keep="last"`` reliably keeps the newest row.
        .sort_values("timestamp", kind="stable")
        .drop_duplicates(subset=["timestamp"], keep="last")
        .reset_index(drop=True)
    )
    return out


def _parse_hhmm(text: str, default: tuple[int, int]) -> tuple[int, int]:
    try:
        clean = str(text).strip().replace(":", "")
        if len(clean) == 4 and clean.isdigit():
            return int(clean[:2]), int(clean[2:])
    except Exception:
        pass
    return default


def in_session(ts: pd.Timestamp, session: str) -> bool:
    """True when ``ts`` falls inside an ``HHMM-HHMM`` IST session."""
    try:
        start_s, end_s = str(session).split("-", 1)
    except ValueError:
        return True
    sh, sm = _parse_hhmm(start_s, (9, 20))
    eh, em = _parse_hhmm(end_s, (15, 0))
    start = dtime(sh, sm)
    end = dtime(eh, em)
    t = ts.timetz().replace(tzinfo=None)
    if end < start:  # overnight session
        return t >= start or t < end
    return start <= t < end


def _round_half_up(value: float) -> float:
    return float(math.floor(value + 0.5))


def _finite_or_none(value: float | None) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _bar_events(wick: dict | None, event: dict | None) -> tuple[dict, ...]:
    """Ordered per-bar lifecycle events: a wick breach, then the transition."""
    ordered: list[dict] = []
    for item in (wick, event):
        if item is not None and item not in ordered:
            ordered.append(item)
    return tuple(ordered)


# ─────────────────────────────────────────────────────────────────────────────
# Configuration (defaults mirror the Pine inputs)
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class Nifty3PConfig:
    """All tunables in one place. Defaults match the Pine indicator."""

    # ── Phase 1 ──────────────────────────────────────────────────────────
    macro_mode: str = "Auto (weekly)"
    macro_high: float = 26392.55
    macro_low: float = 22181.05
    macro_weeks: int = 52
    macro_depth: int = 5

    daily_days: int = 60
    daily_depth: int = 4

    micro_mode: str = "Auto (chart N bars)"
    micro_high: float = 25635.00
    micro_low: float = 24902.15
    micro_days: int = 30
    micro_bars: int = 390
    micro_depth: int = 4

    min_gap: float = 100.0
    merge_tol: float = 30.0
    view_range: float = 800.0
    build_days: int = 180

    enable_snap: bool = True
    snap_radius: float = 20.0
    min_snap_touches: int = 2
    pivot_width: int = 3
    max_pivots: int = 800
    body_tol: float = 5.0
    wick_tol: float = 10.0
    recent_days: int = 2
    recent_weight: float = 1.5
    snap_span: float = 1600.0

    major_min: int = 7
    micro_min_touches: int = 3
    show_aux: bool = True
    aux_gap_min: float = 140.0
    pins: str = ""
    pin_max_dist: float = 25.0

    # ── Phase 2 ──────────────────────────────────────────────────────────
    enable_ce: bool = True
    enable_pe: bool = True
    trade_session: str = "0920-1500"
    entry_timing: str = "Bar close"  # only "Bar close" is honestly backtestable
    brk_buf: float = 3.0
    max_break_dist: float = 80.0
    min_break_body: float = 0.0
    pb_tol: float = 40.0  # max pullback reclaim beyond the level (wick and close)
    require_retest: bool = False
    retest_dist: float = 15.0
    trig_buf: float = 1.0
    require_green_trig: bool = True
    require_red_trig: bool = True
    max_wait_pb: int = 6
    max_wait_trig: int = 0  # 0 = unlimited attempts until triggered/invalidated/EOD
    inval_buf: float = 5.0
    # Bars a *level* must wait after its own confirmed trigger before it can
    # start a new setup. The cooldown is per level, not per side: a breakdown
    # of one level never suppresses a setup on a different level. A trigger
    # rejected by the Phase-3 OI gate or by ``min_risk_pts`` arms nothing.
    cooldown_bars: int = 5
    rr_target: float = 1.5
    min_risk_pts: float = 5.0

    # ── Phase 3 ──────────────────────────────────────────────────────────
    oi_mode: str = OI_MODE_OFF
    oi_ladder: str = ""
    oi_threshold: float = 7.0
    oi_strike_step: int = 50
    oi_strike_offset: int = 0
    # Deprecated: kept so existing callers can still pass it. Phase 3 now
    # resolves the exact nearest strike from ``oi_strike_step`` instead of
    # accepting any strike inside a 100-point band.
    oi_strike_band: float = 100.0
    oi_require_near: bool = True
    pcr_min_ce: float = 0.0
    pcr_max_pe: float = 999.0
    oi_put_now: float = -1.0
    oi_call_now: float = -1.0
    oi_two_strike: float = 0.0

    # ── Backtest (not Pine inputs) ───────────────────────────────────────
    square_off: str = "15:15"
    cost_points_per_side: float = 0.0
    respect_build_window: bool = False


@dataclass(frozen=True)
class Anchors:
    """The three anchor pairs used by the Phase-1 tree builder."""

    weekly_high: float
    weekly_low: float
    daily_high: float
    daily_low: float
    micro_high: float
    micro_low: float


@dataclass
class Level:
    """One accepted Phase-1 level.

    The first five fields are the geometry produced by :class:`LadderBuilder`.
    The optional fields are populated by the curated-level store
    (:mod:`services.nifty_levels`) so a level can carry its identity, its
    origin (``auto`` or ``manual``), a lock and a human note into the chart,
    the Phase-2 stream and the setup traces.
    """

    price: float
    tag: str
    depth: int
    touches: int
    major: bool
    id: str = ""
    source: str = "auto"
    origin: str = "auto"
    origin_id: str | None = None
    origin_price: float | None = None
    locked: bool = False
    note: str = ""


@dataclass
class Ladder:
    """Phase-1 output for one session."""

    levels: list[Level]
    aux: list[float]
    close: float
    built_at: pd.Timestamp
    tree_count: int
    anchors: Anchors

    def prices(self) -> list[float]:
        return [level.price for level in self.levels]

    def to_rows(self) -> list[dict]:
        return [
            {
                "price": round(level.price, 2),
                "tag": level.tag,
                "depth": level.depth,
                "touches": level.touches,
                "major": level.major,
            }
            for level in self.levels
        ]


# ─────────────────────────────────────────────────────────────────────────────
# Phase 1 — anchors, pivots, histogram, snapping, merging
# ─────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Pivot:
    price: float
    body: float
    time: pd.Timestamp


@dataclass
class _Merged:
    price: float
    tag: str
    depth: int
    touches: int


def geometric_tree(lo: float, hi: float, depth: int) -> list[tuple[float, int]]:
    """Return Pine's geometric bisection ladder as ``(price, depth)`` pairs.

    The first two points are the anchors at depth 0. Every pass inserts the
    geometric mean ``sqrt(x*y)`` between adjacent points, so a depth-``d``
    tree holds ``2**d + 1`` points (including both anchors).
    """
    if hi <= lo or depth < 1:
        return []
    current: list[tuple[float, int]] = [(float(lo), 0), (float(hi), 0)]
    for d in range(1, int(depth) + 1):
        nxt: list[tuple[float, int]] = []
        for k in range(len(current) - 1):
            x, xd = current[k]
            y, _ = current[k + 1]
            nxt.append((x, xd))
            product = x * y
            nxt.append((math.sqrt(product) if product > 0 else x, d))
        nxt.append(current[-1])
        current = nxt
    return current


def tag_add(existing: str, extra: str) -> str:
    """Merge timeframe tags without duplicates (W → D → M → P)."""
    result = existing or ""
    for letter in TAG_ORDER:
        if letter in (extra or "") and letter not in result:
            result += letter
    return result


def level_strength(tag: str, touches: int) -> float:
    """Pine's confluence + touch strength used for spacing priority."""
    score = 0.0
    if "W" in tag:
        score += 6.0
    if "D" in tag:
        score += 4.0
    if "M" in tag:
        score += 1.0
    if "P" in tag:
        score += 2.0
    return score + min(int(touches), 20) * 0.15


def parse_pins(text: str) -> list[tuple[str, float]]:
    """Parse ``KEY=PRICE,...`` pins. Bad tokens are ignored."""
    result: list[tuple[str, float]] = []
    for raw in str(text or "").split(","):
        part = raw.replace(" ", "")
        if not part:
            continue
        key = ""
        value = part
        if "=" in part:
            key, value = part.split("=", 1)
            key = key.strip().upper()
        try:
            price = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(price):
            result.append((key, price))
    return result


class LadderBuilder:
    """Incremental, lookahead-safe Phase-1 ladder builder.

    Pre-computes daily and weekly aggregates from the frame it is given, but
    only ever consumes *completed* periods before the bar being built. Pivots
    are scanned once, as they confirm, exactly like Pine's persistent arrays.
    """

    def __init__(self, df: pd.DataFrame, config: Nifty3PConfig | None = None):
        self.frame = prepare_candles(df)
        self.config = config or Nifty3PConfig()
        if self.frame.empty:
            self.ts = pd.Series(dtype="datetime64[ns, Asia/Kolkata]")
            self._daily = pd.DataFrame(columns=["high", "low", "close"])
            self._weekly = pd.DataFrame(columns=["high", "low", "close", "week_end"])
        else:
            self.ts = self.frame["timestamp"]
            day_keys = self.ts.dt.normalize()
            daily = self.frame.groupby(day_keys).agg(
                high=("high", "max"), low=("low", "min"), close=("close", "last")
            )
            daily.index = [item.date() for item in daily.index]
            self._daily = daily

            weekly = (
                self.frame.set_index("timestamp")
                .resample("W-FRI")
                .agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
                .dropna(subset=["high", "low"])
            )
            weekly["week_end"] = [item.date() for item in weekly.index]
            self._weekly = weekly

        self._pivots: list[Pivot] = []
        self._last_pivot_scan = int(self.config.pivot_width) - 1

    # ── pivots ───────────────────────────────────────────────────────────
    def _scan_pivots(self, idx: int) -> None:
        width = max(1, int(self.config.pivot_width))
        start = max(width, self._last_pivot_scan + 1)
        end = idx - width
        if end < start or self.frame.empty:
            return

        highs = self.frame["high"].to_numpy(dtype=float)
        lows = self.frame["low"].to_numpy(dtype=float)
        opens = self.frame["open"].to_numpy(dtype=float)
        closes = self.frame["close"].to_numpy(dtype=float)
        times = self.ts

        found: list[Pivot] = []
        for j in range(start, end + 1):
            left_hi = highs[j - width : j]
            right_hi = highs[j + 1 : j + width + 1]
            if len(left_hi) == width and len(right_hi) == width:
                if highs[j] > float(np.max(left_hi)) and highs[j] > float(
                    np.max(right_hi)
                ):
                    found.append(
                        Pivot(
                            price=float(highs[j]),
                            body=float(max(opens[j], closes[j])),
                            time=times.iloc[j],
                        )
                    )
            left_lo = lows[j - width : j]
            right_lo = lows[j + 1 : j + width + 1]
            if len(left_lo) == width and len(right_lo) == width:
                if lows[j] < float(np.min(left_lo)) and lows[j] < float(
                    np.min(right_lo)
                ):
                    found.append(
                        Pivot(
                            price=float(lows[j]),
                            body=float(min(opens[j], closes[j])),
                            time=times.iloc[j],
                        )
                    )

        if found:
            self._pivots.extend(found)
            keep = max(1, int(self.config.max_pivots))
            if len(self._pivots) > keep:
                self._pivots = self._pivots[-keep:]
        self._last_pivot_scan = end

    # ── anchors ──────────────────────────────────────────────────────────
    def anchors_at(self, idx: int) -> Anchors:
        cfg = self.config
        if self.frame.empty:
            raise ValueError("cannot build anchors from an empty frame")
        idx = min(max(int(idx), 0), len(self.frame) - 1)
        close = float(self.frame["close"].iloc[idx])
        current_date = self.ts.iloc[idx].date()

        completed_daily = self._daily[self._daily.index < current_date]
        completed_weekly = self._weekly[
            self._weekly["week_end"].apply(lambda d: d < current_date)
        ]

        # Weekly -----------------------------------------------------------
        weekly_high = cfg.macro_high
        weekly_low = cfg.macro_low
        if cfg.macro_mode == "Auto (weekly)" and len(completed_weekly):
            recent = completed_weekly.tail(max(1, int(cfg.macro_weeks)))
            weekly_high = float(recent["high"].max())
            weekly_low = float(recent["low"].min())

        # Daily ------------------------------------------------------------
        if len(completed_daily):
            recent_d = completed_daily.tail(max(1, int(cfg.daily_days)))
            daily_high = float(recent_d["high"].max())
            daily_low = float(recent_d["low"].min())
        else:
            daily_high = close * 1.03
            daily_low = close * 0.97

        # Micro ------------------------------------------------------------
        if cfg.micro_mode == "Manual":
            micro_high = cfg.micro_high
            micro_low = cfg.micro_low
        elif cfg.micro_mode == "Auto (recent N days)":
            if len(completed_daily):
                recent_m = completed_daily.tail(max(1, int(cfg.micro_days)))
                micro_high = float(recent_m["high"].max())
                micro_low = float(recent_m["low"].min())
            else:
                micro_high, micro_low = cfg.micro_high, cfg.micro_low
        elif cfg.micro_mode == "Auto (chart N bars)":
            bars = max(20, int(cfg.micro_bars))
            start = max(0, idx - bars + 1)
            window = self.frame.iloc[start : idx + 1]
            micro_high = float(window["high"].max())
            micro_low = float(window["low"].min())
        else:
            micro_high, micro_low = cfg.micro_high, cfg.micro_low

        # Guards -----------------------------------------------------------
        # Pine swaps inverted anchors for weekly/micro and only falls back to
        # close-based defaults for the daily pair.
        if weekly_high <= weekly_low:
            weekly_high, weekly_low = weekly_low, weekly_high
        if daily_high <= daily_low:
            daily_high, daily_low = close * 1.03, close * 0.97
        if micro_high <= micro_low:
            micro_high, micro_low = micro_low, micro_high

        return Anchors(
            weekly_high=weekly_high,
            weekly_low=weekly_low,
            daily_high=daily_high,
            daily_low=daily_low,
            micro_high=micro_high,
            micro_low=micro_low,
        )

    # ── histogram / snaps ────────────────────────────────────────────────
    def _histogram(self, idx: int) -> tuple[float, int, np.ndarray, np.ndarray, np.ndarray]:
        cfg = self.config
        close = float(self.frame["close"].iloc[idx])
        span = max(float(cfg.snap_span), float(cfg.view_range) + 800.0)
        base = close - span
        size = int(span * 2.0) + 1
        bin_w = np.zeros(size, dtype=float)
        bin_c = np.zeros(size, dtype=int)
        bin_b = np.zeros(size, dtype=int)

        if self._pivots:
            now = self.ts.iloc[idx]
            recent_cut = now - pd.Timedelta(days=max(0, int(cfg.recent_days)))
            for pivot in self._pivots[-max(1, int(cfg.max_pivots)) :]:
                bi = int(math.floor(pivot.price - base))
                if 0 <= bi < size:
                    weight = (
                        float(cfg.recent_weight)
                        if pivot.time >= recent_cut
                        else 1.0
                    )
                    bin_w[bi] += weight
                    bin_c[bi] += 1
                bj = int(math.floor(pivot.body - base))
                if 0 <= bj < size:
                    bin_b[bj] += 1
        return base, size, bin_w, bin_c, bin_b

    @staticmethod
    def _touch_count(
        price: float,
        bin_c: np.ndarray,
        bin_b: np.ndarray,
        base: float,
        body_tol: float,
        wick_tol: float,
    ) -> int:
        size = len(bin_c)
        if size == 0:
            return 0
        l1 = max(0, int(math.floor(price - wick_tol - base)))
        h1 = min(size - 1, int(math.ceil(price + wick_tol - base)))
        count = int(bin_c[l1 : h1 + 1].sum()) if h1 >= l1 else 0
        l2 = max(0, int(math.floor(price - body_tol - base)))
        h2 = min(size - 1, int(math.ceil(price + body_tol - base)))
        count += int(bin_b[l2 : h2 + 1].sum()) if h2 >= l2 else 0
        return count

    def _snap(
        self,
        raw: float,
        depth: int,
        base: float,
        size: int,
        bin_w: np.ndarray,
        bin_c: np.ndarray,
        bin_b: np.ndarray,
    ) -> float:
        cfg = self.config
        if not cfg.enable_snap or depth < 1 or float(cfg.snap_radius) <= 0:
            return raw
        lo = max(0, int(math.floor(raw - cfg.snap_radius - base)))
        hi = min(size - 1, int(math.ceil(raw + cfg.snap_radius - base)))
        if hi < lo:
            return raw
        window = bin_w[lo : hi + 1]
        best_bin = int(np.argmax(window)) + lo
        if bin_w[best_bin] <= 0:
            return raw
        if (
            self._touch_count(
                base + best_bin,
                bin_c,
                bin_b,
                base,
                float(cfg.body_tol),
                float(cfg.wick_tol),
            )
            < int(cfg.min_snap_touches)
        ):
            return raw
        s_lo = max(0, best_bin - 3)
        s_hi = min(size - 1, best_bin + 3)
        weights = bin_w[s_lo : s_hi + 1]
        total = float(weights.sum())
        if total <= 0:
            return raw
        prices = base + np.arange(s_lo, s_hi + 1, dtype=float)
        return float((weights * prices).sum() / total)

    # ── main build ───────────────────────────────────────────────────────
    def build(self, idx: int) -> Ladder:
        cfg = self.config
        if self.frame.empty:
            raise ValueError("cannot build a ladder from an empty frame")
        idx = min(max(int(idx), 0), len(self.frame) - 1)
        self._scan_pivots(idx)

        close = float(self.frame["close"].iloc[idx])
        anchors = self.anchors_at(idx)
        base, size, bin_w, bin_c, bin_b = self._histogram(idx)

        seeds: list[tuple[float, str, int]] = []
        tree_count = 0
        for lo, hi, tag, depth in (
            (anchors.weekly_low, anchors.weekly_high, "W", cfg.macro_depth),
            (anchors.daily_low, anchors.daily_high, "D", cfg.daily_depth),
            (anchors.micro_low, anchors.micro_high, "M", cfg.micro_depth),
        ):
            tree = geometric_tree(lo, hi, depth)
            if not tree:
                continue
            tree_count += len(tree)
            for price, node_depth in tree:
                seeds.append((price, tag, node_depth))

        merged: list[_Merged] = []
        for raw, tag, depth in seeds:
            price = (
                self._snap(raw, depth, base, size, bin_w, bin_c, bin_b)
                if cfg.enable_snap and depth >= 1
                else raw
            )
            touches = self._touch_count(
                price, bin_c, bin_b, base, float(cfg.body_tol), float(cfg.wick_tol)
            )
            found = -1
            for j, item in enumerate(merged):
                if abs(item.price - price) <= float(cfg.merge_tol):
                    found = j
                    break
            if found >= 0:
                item = merged[found]
                item.tag = tag_add(item.tag, tag)
                item.touches = max(item.touches, touches)
            else:
                merged.append(_Merged(price=price, tag=tag, depth=depth, touches=touches))

        # Enforce minimum spacing, strongest first.
        order = sorted(
            range(len(merged)),
            key=lambda j: (-level_strength(merged[j].tag, merged[j].touches), j),
        )
        kept: list[Level] = []
        for j in order:
            item = merged[j]
            if item.tag == "M" and item.touches < int(cfg.micro_min_touches):
                continue
            if abs(item.price - close) > float(cfg.view_range) + 500.0:
                continue
            if any(abs(other.price - item.price) < float(cfg.min_gap) for other in kept):
                continue
            kept.append(
                Level(
                    price=float(item.price),
                    tag=item.tag,
                    depth=int(item.depth),
                    touches=int(item.touches),
                    major=(
                        item.touches >= int(cfg.major_min)
                        or ("W" in item.tag and "D" in item.tag)
                    ),
                )
            )

        # Exact pins, replacing the nearest accepted level when close enough.
        pin_aux: list[float] = []
        for key, pin_price in parse_pins(cfg.pins):
            if abs(pin_price - close) > float(cfg.view_range) + 500.0:
                continue
            if key == "AUX":
                pin_aux.append(pin_price)
                continue
            best_j = -1
            best_dist = float("inf")
            for j, level in enumerate(kept):
                dist = abs(level.price - pin_price)
                if dist < best_dist:
                    best_dist = dist
                    best_j = j
            if best_j >= 0 and best_dist <= float(cfg.pin_max_dist):
                level = kept[best_j]
                level.price = float(pin_price)
                level.tag = tag_add(level.tag, "P")
                level.touches = self._touch_count(
                    pin_price,
                    bin_c,
                    bin_b,
                    base,
                    float(cfg.body_tol),
                    float(cfg.wick_tol),
                )
                if key == "B":
                    level.major = True
            else:
                kept.append(
                    Level(
                        price=float(pin_price),
                        tag="P",
                        depth=-1,
                        touches=self._touch_count(
                            pin_price,
                            bin_c,
                            bin_b,
                            base,
                            float(cfg.body_tol),
                            float(cfg.wick_tol),
                        ),
                        major=(key == "B"),
                    )
                )

        # AUX geometric midpoints (no entries on AUX).
        aux: list[float] = []
        if cfg.show_aux:
            for level in kept:
                above: float | None = None
                for other in kept:
                    if other.price > level.price and (
                        above is None or other.price < above
                    ):
                        above = other.price
                if above is None or above - level.price < float(cfg.aux_gap_min):
                    continue
                mid = math.sqrt(level.price * above)
                if abs(mid - close) > float(cfg.view_range):
                    continue
                if any(abs(existing - mid) < 1.0 for existing in aux):
                    continue
                aux.append(mid)
            aux.extend(pin_aux)

        return Ladder(
            levels=kept,
            aux=aux,
            close=close,
            built_at=self.ts.iloc[idx],
            tree_count=tree_count,
            anchors=anchors,
        )


# ─────────────────────────────────────────────────────────────────────────────
# Phase 3 — OI gate
# ─────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class OIRow:
    strike: float
    put_oi: float  # lakh contracts
    call_oi: float  # lakh contracts


@dataclass
class OIResult:
    side: str
    passed: bool
    available: bool
    mode: str
    reason: str
    put_oi: float | None = None
    call_oi: float | None = None
    diff: float | None = None
    ref_strike: float | None = None
    pcr: float | None = None
    near_ok: bool | None = None
    threshold_ok: bool | None = None
    pcr_ok: bool | None = None

    def to_dict(self) -> dict:
        return {
            "side": self.side,
            "passed": self.passed,
            "available": self.available,
            "mode": self.mode,
            "reason": self.reason,
            "put_oi": self.put_oi,
            "call_oi": self.call_oi,
            "diff": self.diff,
            "ref_strike": self.ref_strike,
            "pcr": self.pcr,
        }


def parse_oi_ladder(text: str) -> list[OIRow]:
    """Parse ``strike:putOI:callOI,...`` (values in lakh contracts).

    A missing (``nan``) or negative leg is a data gap, not a reason to delete
    the strike: such legs are read as 0 so the strike survives for the
    nearest-strike lookup and the gate can evaluate the available OI.
    """
    rows: list[OIRow] = []
    for raw in str(text or "").split(","):
        part = raw.replace(" ", "")
        if not part:
            continue
        pieces = part.split(":")
        if len(pieces) < 3:
            continue
        try:
            strike = float(pieces[0])
            put_oi = float(pieces[1])
            call_oi = float(pieces[2])
        except (TypeError, ValueError):
            continue
        if not math.isfinite(strike) or strike <= 0:
            continue
        put_oi = put_oi if math.isfinite(put_oi) and put_oi >= 0 else 0.0
        call_oi = call_oi if math.isfinite(call_oi) and call_oi >= 0 else 0.0
        rows.append(OIRow(strike=strike, put_oi=put_oi, call_oi=call_oi))
    return rows


def ladder_from_pairs(pairs: Iterable[tuple[float, float, float]]) -> list[OIRow]:
    """Build ladder rows from ``(strike, put, call)`` triplets."""
    return [
        OIRow(float(k), float(p), float(c))
        for k, p, c in pairs
        if math.isfinite(float(k)) and float(k) > 0
    ]


def _nearest_strike(level: float, step: int, offset: int = 0) -> float:
    """Round a level to the nearest option strike for a fixed strike step.

    Examples with ``step=50, offset=0``::

        25018.0 -> 25000.0
        25025.0 -> 25050.0
        25074.0 -> 25050.0
        25076.0 -> 25100.0
    """
    safe_step = max(1, int(step))
    return (
        _round_half_up(float(level) / safe_step) + int(offset)
    ) * safe_step


def evaluate_oi_gate(
    side: str,
    level: float,
    config: Nifty3PConfig,
    ladder: Sequence[OIRow] | None = None,
) -> OIResult:
    """Evaluate Phase 3 for one armed level at its nearest strike."""
    side = side.upper()
    mode = config.oi_mode
    rows = list(ladder or [])

    if mode == OI_MODE_OFF:
        return OIResult(
            side=side,
            passed=True,
            available=True,
            mode=mode,
            reason="Phase 3 off (pattern only)",
        )

    if mode == OI_MODE_LADDER:
        if not rows:
            return OIResult(
                side=side,
                passed=False,
                available=False,
                mode=mode,
                reason="OI ladder empty",
            )
        target_strike = _nearest_strike(
            level,
            int(config.oi_strike_step),
            int(config.oi_strike_offset),
        )
        exact = next(
            (
                row
                for row in rows
                if abs(float(row.strike) - target_strike) < 1e-6
            ),
            None,
        )
        if exact is not None:
            ref = exact
            near_ok = True
        elif config.oi_require_near:
            return OIResult(
                side=side,
                passed=False,
                available=True,
                mode=mode,
                reason=(
                    f"nearest strike {target_strike:.0f} "
                    "not found in OI ladder"
                ),
                ref_strike=target_strike,
                near_ok=False,
            )
        else:
            # No exact nearest-strike row: use the closest available strike.
            ref = min(
                rows,
                key=lambda row: (
                    abs(float(row.strike) - target_strike),
                    float(row.strike),
                ),
            )
            near_ok = True
        total_put = sum(row.put_oi for row in rows)
        total_call = sum(row.call_oi for row in rows)
        pcr = (total_put / total_call) if total_call > 0 else None
        diff = (ref.put_oi - ref.call_oi) if side == CE else (ref.call_oi - ref.put_oi)
        threshold_ok = diff >= float(config.oi_threshold)
        pcr_configured = (
            float(config.pcr_min_ce) > 0.0
            if side == CE
            else float(config.pcr_max_pe) < 999.0
        )
        pcr_ok = True
        if pcr is not None:
            pcr_ok = (
                pcr >= float(config.pcr_min_ce)
                if side == CE
                else pcr <= float(config.pcr_max_pe)
            )
        elif pcr_configured:
            # A configured PCR filter that cannot be evaluated (no call OI in
            # the ladder) must not fall open: the ratio is unknown, so block.
            pcr_ok = False
        passed = bool(near_ok and threshold_ok and pcr_ok)
        reasons = []
        if not threshold_ok:
            reasons.append(
                f"{side} OI diff {diff:.2f}L < threshold {config.oi_threshold:.2f}L"
            )
        if not pcr_ok and pcr is not None:
            reasons.append(f"PCR {pcr:.2f} fails filter")
        elif not pcr_ok:
            reasons.append("PCR unavailable (no call OI in OI ladder)")
        return OIResult(
            side=side,
            passed=passed,
            available=True,
            mode=mode,
            reason="passed" if passed else "; ".join(reasons),
            put_oi=ref.put_oi,
            call_oi=ref.call_oi,
            diff=diff,
            ref_strike=ref.strike,
            pcr=pcr,
            near_ok=near_ok,
            threshold_ok=threshold_ok,
            pcr_ok=pcr_ok,
        )

    if mode == OI_MODE_TWO:
        if config.oi_put_now < 0 or config.oi_call_now < 0:
            return OIResult(
                side=side,
                passed=False,
                available=False,
                mode=mode,
                reason="Two OI values not set",
            )
        put_oi = float(config.oi_put_now)
        call_oi = float(config.oi_call_now)
        nearest = _nearest_strike(
            level,
            int(config.oi_strike_step),
            int(config.oi_strike_offset),
        )
        ref_strike = (
            float(config.oi_two_strike)
            if config.oi_two_strike > 0
            else nearest
        )
        near_ok = (
            abs(ref_strike - nearest) < 1e-6
            if config.oi_require_near
            else True
        )
        diff = (put_oi - call_oi) if side == CE else (call_oi - put_oi)
        threshold_ok = diff >= float(config.oi_threshold)
        passed = bool(near_ok and threshold_ok)
        reasons = []
        if not near_ok:
            reasons.append(
                f"provided OI strike {ref_strike:.0f} does not match nearest "
                f"strike {nearest:.0f} for level {level:.2f}"
            )
        if not threshold_ok:
            reasons.append(
                f"{side} OI diff {diff:.2f}L < threshold {config.oi_threshold:.2f}L"
            )
        return OIResult(
            side=side,
            passed=passed,
            available=True,
            mode=mode,
            reason="passed" if passed else "; ".join(reasons),
            put_oi=put_oi,
            call_oi=call_oi,
            diff=diff,
            ref_strike=ref_strike,
            near_ok=near_ok,
            threshold_ok=threshold_ok,
        )

    return OIResult(
        side=side,
        passed=False,
        available=False,
        mode=str(mode),
        reason=f"unknown OI mode: {mode}",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Phase 2 — breakout / pullback / trigger state machines
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class Signal:
    side: str
    signal_idx: int
    signal_time: pd.Timestamp
    level: float
    entry: float
    stop: float
    target: float
    risk: float
    breakout_idx: int
    pullback_idx: int
    entry_timing: str
    oi: OIResult | None = None
    variant: str = "auto"

    def to_dict(self) -> dict:
        return {
            "side": self.side,
            "signal_idx": self.signal_idx,
            "signal_time": self.signal_time,
            "level": round(self.level, 2),
            "entry": round(self.entry, 2),
            "stop": round(self.stop, 2),
            "target": round(self.target, 2),
            "risk": round(self.risk, 2),
            "breakout_idx": self.breakout_idx,
            "pullback_idx": self.pullback_idx,
            "entry_timing": self.entry_timing,
            "oi": self.oi.to_dict() if self.oi else None,
            "variant": self.variant,
        }


@dataclass
class PhaseState:
    """Snapshot of the Phase-2 state machine after one closed bar."""

    idx: int
    time: pd.Timestamp
    ce_state: int
    ce_level: float | None
    ce_pb_high: float | None
    ce_pb_low: float | None
    pe_state: int
    pe_level: float | None
    pe_pb_high: float | None
    pe_pb_low: float | None
    ce_signal: bool = False
    pe_signal: bool = False
    # Optional lifecycle event for this bar. ``kind`` is one of breakout,
    # armed, trigger, blocked, expired or invalidated. Keeping the event on
    # the state snapshot lets the desk show (and log) a setup after the
    # machine has already reset to idle.
    ce_event: dict | None = None
    pe_event: dict | None = None
    # Every lifecycle event recorded on this bar, in evaluation order. A
    # wick-only breach that the state machine then expires/invalidates on the
    # same bar stays here instead of being overwritten in the slot above.
    ce_events: tuple[dict, ...] = ()
    pe_events: tuple[dict, ...] = ()


@dataclass
class PatternResult:
    signals: list[Signal]
    blocked_ce: int
    blocked_pe: int
    ladders: dict[date, Ladder]
    last_ladder: Ladder | None
    bars: int
    states: list[PhaseState] = field(default_factory=list)

    @property
    def blocked_total(self) -> int:
        return self.blocked_ce + self.blocked_pe


def _find_break_up(
    open_: float,
    close: float,
    prev_close: float,
    levels: Sequence[float],
    cfg: Nifty3PConfig,
) -> float | None:
    if close <= open_ or (close - open_) < float(cfg.min_break_body):
        return None
    best: float | None = None
    for level in levels:
        if (
            prev_close <= level + float(cfg.brk_buf)
            and close > level + float(cfg.brk_buf)
            and (close - level) <= float(cfg.max_break_dist)
        ):
            if best is None or level > best:
                best = float(level)
    return best


def _find_break_down(
    open_: float,
    close: float,
    prev_close: float,
    levels: Sequence[float],
    cfg: Nifty3PConfig,
) -> float | None:
    if close >= open_ or (open_ - close) < float(cfg.min_break_body):
        return None
    best: float | None = None
    for level in levels:
        if (
            prev_close >= level - float(cfg.brk_buf)
            and close < level - float(cfg.brk_buf)
            and (level - close) <= float(cfg.max_break_dist)
        ):
            if best is None or level < best:
                best = float(level)
    return best


def _level_key(price: float) -> float:
    """Stable per-level cooldown key (two-decimal prices hash consistently)."""
    return round(float(price), 2)


def _eligible_levels(
    levels: Sequence[float],
    cooldowns: Mapping[float, int],
    idx: int,
) -> list[float]:
    """Levels whose per-level cooldown has expired on bar ``idx``.

    Cooling levels are removed *before* the breakout scan, so a candle that
    crosses both a cooling level and an eligible one still arms the eligible
    level instead of handing the setup to the cooling (more extreme) level.
    A level without an entry is always eligible.
    """
    return [
        float(price)
        for price in levels
        if idx >= int(cooldowns.get(_level_key(price), 0))
    ]


def simulate_patterns(
    df: pd.DataFrame,
    config: Nifty3PConfig | None = None,
    builder: LadderBuilder | None = None,
    *,
    track_states: bool = False,
    variant: str = "auto",
    ladder_overrides: Mapping[date, Ladder] | None = None,
) -> PatternResult:
    """Replay Phase 1 + Phase 2 (+ Phase 3) bar by bar over closed candles.

    ``variant`` tags every :class:`Signal` (``auto`` or ``curated``) so the
    desk can run two independent tracks over the same candles. ``ladder_overrides``
    replaces the builder's ladder for a session date, which is how the curated
    track re-simulates a day with user-edited levels.
    """
    cfg = config or Nifty3PConfig()
    builder = builder or LadderBuilder(df, cfg)
    overrides = ladder_overrides or {}
    frame = builder.frame
    if frame.empty:
        return PatternResult([], 0, 0, {}, None, 0)

    opens = frame["open"].to_numpy(dtype=float)
    highs = frame["high"].to_numpy(dtype=float)
    lows = frame["low"].to_numpy(dtype=float)
    closes = frame["close"].to_numpy(dtype=float)
    times = frame["timestamp"]
    oi_rows = parse_oi_ladder(cfg.oi_ladder) if cfg.oi_mode == OI_MODE_LADDER else []
    pb_close_tol = float(cfg.pb_tol)  # close may reclaim as far as the wick

    signals: list[Signal] = []
    states: list[PhaseState] = []
    ladders: dict[date, Ladder] = {}
    blocked_ce = 0
    blocked_pe = 0
    last_ladder: Ladder | None = None

    # CE state
    ce_state = 0
    ce_level = float("nan")
    ce_pb_high = float("nan")
    ce_pb_low = float("nan")
    ce_brk_bar = -1
    ce_pb_bar = -1
    # Per-level cooldown: price -> first bar index that may start a new setup.
    ce_cool: dict[float, int] = {}

    # PE state
    pe_state = 0
    pe_level = float("nan")
    pe_pb_high = float("nan")
    pe_pb_low = float("nan")
    pe_brk_bar = -1
    pe_pb_bar = -1
    pe_cool: dict[float, int] = {}

    current_date: date | None = None
    build_window_start: pd.Timestamp | None = None
    if cfg.respect_build_window and cfg.build_days > 0:
        build_window_start = times.iloc[-1] - pd.Timedelta(days=int(cfg.build_days))

    ladder: Ladder | None = None
    for i in range(len(frame)):
        bar_date = times.iloc[i].date()
        if bar_date != current_date:
            current_date = bar_date
            ce_state = pe_state = 0
            ce_level = pe_level = float("nan")
            ce_pb_high = ce_pb_low = float("nan")
            pe_pb_high = pe_pb_low = float("nan")
            ce_cool.clear()
            pe_cool.clear()
            override = overrides.get(bar_date)
            if override is not None:
                ladder = override
                ladders[bar_date] = ladder
                last_ladder = ladder
            elif build_window_start is None or times.iloc[i] >= build_window_start:
                ladder = builder.build(i)
                ladders[bar_date] = ladder
                last_ladder = ladder
            else:
                ladder = None

        if ladder is None:
            # Pine skips the ladder build outside its "last N days" window.
            if build_window_start is not None and times.iloc[i] < build_window_start:
                continue
            override = overrides.get(bar_date)
            ladder = override if override is not None else builder.build(i)
            ladders[bar_date] = ladder
            last_ladder = ladder

        session_ok = in_session(times.iloc[i], cfg.trade_session)
        bar_open = opens[i]
        bar_high = highs[i]
        bar_low = lows[i]
        bar_close = closes[i]
        prev_close = closes[i - 1] if i > 0 else float("nan")
        ce_fired = False
        pe_fired = False
        ce_signal_this = False
        pe_signal_this = False
        ce_event: dict | None = None
        pe_event: dict | None = None
        ce_wick_event: dict | None = None
        pe_wick_event: dict | None = None

        # ── CE trigger (runs before transitions, like the Pine block) ─────
        ce_in_trig_window = (
            int(cfg.max_wait_trig) <= 0
            or (i - ce_pb_bar) <= int(cfg.max_wait_trig)
        )
        if ce_state == 2 and i > ce_pb_bar and ce_in_trig_window:
            intrabar = str(cfg.entry_timing).lower().startswith("intrabar")
            trigger_level = ce_pb_high + float(cfg.trig_buf)
            wick_break = bar_high > trigger_level
            if intrabar:
                trig = wick_break
                entry = trigger_level
            else:
                trig = bar_close > trigger_level
                entry = bar_close
            if cfg.require_green_trig:
                trig = trig and bar_close > bar_open
            if not trig and wick_break and session_ok and cfg.enable_ce:
                if bar_close <= trigger_level:
                    reason = (
                        f"wick broke {trigger_level:,.2f} but close "
                        f"{bar_close:,.2f} did not confirm"
                    )
                else:
                    reason = (
                        f"wick broke {trigger_level:,.2f} but close "
                        f"{bar_close:,.2f} was not green"
                    )
                ce_event = {
                    "kind": "wick",
                    "level": _finite_or_none(ce_level),
                    "price": float(trigger_level),
                    "reason": reason,
                }
                ce_wick_event = ce_event
            if trig and session_ok and cfg.enable_ce:
                stop = ce_pb_low - float(cfg.inval_buf)
                risk = entry - stop
                if risk >= float(cfg.min_risk_pts):
                    oi = evaluate_oi_gate(CE, ce_level, cfg, oi_rows)
                    if oi.passed:
                        signals.append(
                            Signal(
                                side=CE,
                                signal_idx=i,
                                signal_time=times.iloc[i],
                                level=float(ce_level),
                                entry=float(entry),
                                stop=float(stop),
                                target=float(entry + float(cfg.rr_target) * risk),
                                risk=float(risk),
                                breakout_idx=ce_brk_bar,
                                pullback_idx=ce_pb_bar,
                                entry_timing=str(cfg.entry_timing),
                                oi=oi if cfg.oi_mode != OI_MODE_OFF else None,
                                variant=variant,
                            )
                        )
                        ce_signal_this = True
                        ce_event = {
                            "kind": "trigger",
                            "level": _finite_or_none(ce_level),
                            "price": float(entry),
                        }
                        # Only a confirmed signal starts this level's
                        # cooldown; a blocked/rejected trigger arms nothing.
                        ce_cool[_level_key(ce_level)] = i + int(cfg.cooldown_bars)
                    else:
                        blocked_ce += 1
                        ce_event = {
                            "kind": "blocked",
                            "level": _finite_or_none(ce_level),
                            "price": float(entry),
                            "reason": f"OI gate: {oi.reason}",
                        }
                else:
                    ce_event = {
                        "kind": "blocked",
                        "level": _finite_or_none(ce_level),
                        "price": float(entry),
                        "reason": (
                            f"risk {risk:.2f} pts < "
                            f"{float(cfg.min_risk_pts):.2f} pts"
                        ),
                    }
                ce_state = 0
                ce_level = ce_pb_high = ce_pb_low = float("nan")
                ce_fired = True

        # ── PE trigger ────────────────────────────────────────────────────
        pe_in_trig_window = (
            int(cfg.max_wait_trig) <= 0
            or (i - pe_pb_bar) <= int(cfg.max_wait_trig)
        )
        if pe_state == 2 and i > pe_pb_bar and pe_in_trig_window:
            intrabar = str(cfg.entry_timing).lower().startswith("intrabar")
            trigger_level = pe_pb_low - float(cfg.trig_buf)
            wick_break = bar_low < trigger_level
            if intrabar:
                trig = wick_break
                entry = trigger_level
            else:
                trig = bar_close < trigger_level
                entry = bar_close
            if cfg.require_red_trig:
                trig = trig and bar_close < bar_open
            if not trig and wick_break and session_ok and cfg.enable_pe:
                if bar_close >= trigger_level:
                    reason = (
                        f"wick broke {trigger_level:,.2f} but close "
                        f"{bar_close:,.2f} did not confirm"
                    )
                else:
                    reason = (
                        f"wick broke {trigger_level:,.2f} but close "
                        f"{bar_close:,.2f} was not red"
                    )
                pe_event = {
                    "kind": "wick",
                    "level": _finite_or_none(pe_level),
                    "price": float(trigger_level),
                    "reason": reason,
                }
                pe_wick_event = pe_event
            if trig and session_ok and cfg.enable_pe:
                stop = pe_pb_high + float(cfg.inval_buf)
                risk = stop - entry
                if risk >= float(cfg.min_risk_pts):
                    oi = evaluate_oi_gate(PE, pe_level, cfg, oi_rows)
                    if oi.passed:
                        signals.append(
                            Signal(
                                side=PE,
                                signal_idx=i,
                                signal_time=times.iloc[i],
                                level=float(pe_level),
                                entry=float(entry),
                                stop=float(stop),
                                target=float(entry - float(cfg.rr_target) * risk),
                                risk=float(risk),
                                breakout_idx=pe_brk_bar,
                                pullback_idx=pe_pb_bar,
                                entry_timing=str(cfg.entry_timing),
                                oi=oi if cfg.oi_mode != OI_MODE_OFF else None,
                                variant=variant,
                            )
                        )
                        pe_signal_this = True
                        pe_event = {
                            "kind": "trigger",
                            "level": _finite_or_none(pe_level),
                            "price": float(entry),
                        }
                        # Only a confirmed signal starts this level's
                        # cooldown; a blocked/rejected trigger arms nothing.
                        pe_cool[_level_key(pe_level)] = i + int(cfg.cooldown_bars)
                    else:
                        blocked_pe += 1
                        pe_event = {
                            "kind": "blocked",
                            "level": _finite_or_none(pe_level),
                            "price": float(entry),
                            "reason": f"OI gate: {oi.reason}",
                        }
                else:
                    pe_event = {
                        "kind": "blocked",
                        "level": _finite_or_none(pe_level),
                        "price": float(entry),
                        "reason": (
                            f"risk {risk:.2f} pts < "
                            f"{float(cfg.min_risk_pts):.2f} pts"
                        ),
                    }
                pe_state = 0
                pe_level = pe_pb_high = pe_pb_low = float("nan")
                pe_fired = True

        # ── CE state transitions (skipped on a CE trigger bar) ───────────
        if not ce_fired:
            if ce_state == 0:
                if cfg.enable_ce and i > 0:
                    broken = _find_break_up(
                        bar_open,
                        bar_close,
                        prev_close,
                        _eligible_levels(ladder.prices(), ce_cool, i),
                        cfg,
                    )
                    if broken is not None:
                        ce_state = 1
                        ce_level = broken
                        ce_brk_bar = i
                        ce_pb_high = ce_pb_low = float("nan")
                        ce_event = {
                            "kind": "breakout",
                            "level": float(broken),
                            "price": None,
                        }
            elif ce_state == 1:
                if (i - ce_brk_bar) > int(cfg.max_wait_pb):
                    ce_event = {
                        "kind": "expired",
                        "level": _finite_or_none(ce_level),
                        "price": None,
                        "reason": (
                            f"no pullback within "
                            f"{int(cfg.max_wait_pb)} bar(s)"
                        ),
                    }
                    ce_state = 0
                    ce_level = float("nan")
                elif (
                    bar_close < bar_open
                    and bar_low >= ce_level - float(cfg.pb_tol)
                    and bar_close >= ce_level - pb_close_tol
                ):
                    if (
                        not cfg.require_retest
                        or bar_low <= ce_level + float(cfg.retest_dist)
                    ):
                        ce_state = 2
                        ce_pb_high = bar_high
                        ce_pb_low = bar_low
                        ce_pb_bar = i
                        ce_event = {
                            "kind": "armed",
                            "level": _finite_or_none(ce_level),
                            "price": float(bar_high),
                        }
                elif bar_close < ce_level - float(cfg.inval_buf):
                    ce_event = {
                        "kind": "invalidated",
                        "level": _finite_or_none(ce_level),
                        "price": _finite_or_none(bar_close),
                        "reason": (
                            f"close {bar_close:,.2f} below "
                            f"{ce_level - float(cfg.inval_buf):,.2f}"
                        ),
                    }
                    ce_state = 0
                    ce_level = float("nan")
            elif ce_state == 2:
                invalid_reason = ""
                if bar_close < ce_pb_low - float(cfg.inval_buf):
                    invalid_reason = (
                        f"close {bar_close:,.2f} below pullback low "
                        f"{ce_pb_low - float(cfg.inval_buf):,.2f}"
                    )
                elif bar_close < ce_level - float(cfg.inval_buf):
                    invalid_reason = (
                        f"close {bar_close:,.2f} below level "
                        f"{ce_level - float(cfg.inval_buf):,.2f}"
                    )
                if invalid_reason:
                    ce_event = {
                        "kind": "invalidated",
                        "level": _finite_or_none(ce_level),
                        "price": _finite_or_none(bar_close),
                        "reason": invalid_reason,
                    }
                    ce_state = 0
                    ce_level = ce_pb_high = ce_pb_low = float("nan")
                elif (
                    bar_close < bar_open
                    and bar_high <= ce_pb_high
                    and bar_low >= ce_level - float(cfg.pb_tol)
                    and (i - ce_brk_bar) <= int(cfg.max_wait_pb)
                ):
                    ce_pb_high = bar_high
                    ce_pb_low = min(ce_pb_low, bar_low)
                    ce_pb_bar = i
                    ce_event = {
                        "kind": "armed",
                        "level": _finite_or_none(ce_level),
                        "price": float(bar_high),
                    }
                elif (
                    int(cfg.max_wait_trig) > 0
                    and (i - ce_pb_bar) >= int(cfg.max_wait_trig)
                ):
                    ce_event = {
                        "kind": "expired",
                        "level": _finite_or_none(ce_level),
                        "price": None,
                        "reason": (
                            f"no trigger within "
                            f"{int(cfg.max_wait_trig)} bar(s)"
                        ),
                    }
                    ce_state = 0
                    ce_level = ce_pb_high = ce_pb_low = float("nan")

        # ── PE state transitions (skipped on a PE trigger bar) ───────────
        if not pe_fired:
            if pe_state == 0:
                if cfg.enable_pe and i > 0:
                    broken = _find_break_down(
                        bar_open,
                        bar_close,
                        prev_close,
                        _eligible_levels(ladder.prices(), pe_cool, i),
                        cfg,
                    )
                    if broken is not None:
                        pe_state = 1
                        pe_level = broken
                        pe_brk_bar = i
                        pe_pb_high = pe_pb_low = float("nan")
                        pe_event = {
                            "kind": "breakout",
                            "level": float(broken),
                            "price": None,
                        }
            elif pe_state == 1:
                if (i - pe_brk_bar) > int(cfg.max_wait_pb):
                    pe_event = {
                        "kind": "expired",
                        "level": _finite_or_none(pe_level),
                        "price": None,
                        "reason": (
                            f"no pullback within "
                            f"{int(cfg.max_wait_pb)} bar(s)"
                        ),
                    }
                    pe_state = 0
                    pe_level = float("nan")
                elif (
                    bar_close > bar_open
                    and bar_high <= pe_level + float(cfg.pb_tol)
                    and bar_close <= pe_level + pb_close_tol
                ):
                    if (
                        not cfg.require_retest
                        or bar_high >= pe_level - float(cfg.retest_dist)
                    ):
                        pe_state = 2
                        pe_pb_high = bar_high
                        pe_pb_low = bar_low
                        pe_pb_bar = i
                        pe_event = {
                            "kind": "armed",
                            "level": _finite_or_none(pe_level),
                            "price": float(bar_low),
                        }
                elif bar_close > pe_level + float(cfg.inval_buf):
                    pe_event = {
                        "kind": "invalidated",
                        "level": _finite_or_none(pe_level),
                        "price": _finite_or_none(bar_close),
                        "reason": (
                            f"close {bar_close:,.2f} above "
                            f"{pe_level + float(cfg.inval_buf):,.2f}"
                        ),
                    }
                    pe_state = 0
                    pe_level = float("nan")
            elif pe_state == 2:
                invalid_reason = ""
                if bar_close > pe_pb_high + float(cfg.inval_buf):
                    invalid_reason = (
                        f"close {bar_close:,.2f} above pullback high "
                        f"{pe_pb_high + float(cfg.inval_buf):,.2f}"
                    )
                elif bar_close > pe_level + float(cfg.inval_buf):
                    invalid_reason = (
                        f"close {bar_close:,.2f} above level "
                        f"{pe_level + float(cfg.inval_buf):,.2f}"
                    )
                if invalid_reason:
                    pe_event = {
                        "kind": "invalidated",
                        "level": _finite_or_none(pe_level),
                        "price": _finite_or_none(bar_close),
                        "reason": invalid_reason,
                    }
                    pe_state = 0
                    pe_level = pe_pb_high = pe_pb_low = float("nan")
                elif (
                    bar_close > bar_open
                    and bar_low >= pe_pb_low
                    and bar_high <= pe_level + float(cfg.pb_tol)
                    and (i - pe_brk_bar) <= int(cfg.max_wait_pb)
                ):
                    pe_pb_low = bar_low
                    pe_pb_high = max(pe_pb_high, bar_high)
                    pe_pb_bar = i
                    pe_event = {
                        "kind": "armed",
                        "level": _finite_or_none(pe_level),
                        "price": float(bar_low),
                    }
                elif (
                    int(cfg.max_wait_trig) > 0
                    and (i - pe_pb_bar) >= int(cfg.max_wait_trig)
                ):
                    pe_event = {
                        "kind": "expired",
                        "level": _finite_or_none(pe_level),
                        "price": None,
                        "reason": (
                            f"no trigger within "
                            f"{int(cfg.max_wait_trig)} bar(s)"
                        ),
                    }
                    pe_state = 0
                    pe_level = pe_pb_high = pe_pb_low = float("nan")

        if track_states:
            states.append(
                PhaseState(
                    idx=i,
                    time=times.iloc[i],
                    ce_state=int(ce_state),
                    ce_level=_finite_or_none(ce_level),
                    ce_pb_high=_finite_or_none(ce_pb_high),
                    ce_pb_low=_finite_or_none(ce_pb_low),
                    pe_state=int(pe_state),
                    pe_level=_finite_or_none(pe_level),
                    pe_pb_high=_finite_or_none(pe_pb_high),
                    pe_pb_low=_finite_or_none(pe_pb_low),
                    ce_signal=bool(ce_signal_this),
                    pe_signal=bool(pe_signal_this),
                    ce_event=ce_event,
                    pe_event=pe_event,
                    ce_events=_bar_events(ce_wick_event, ce_event),
                    pe_events=_bar_events(pe_wick_event, pe_event),
                )
            )

    return PatternResult(
        signals=signals,
        blocked_ce=blocked_ce,
        blocked_pe=blocked_pe,
        ladders=ladders,
        last_ladder=last_ladder,
        bars=len(frame),
        states=states,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Backtest — fixed stop / R target / square-off
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class Trade:
    side: str
    signal_idx: int
    signal_time: pd.Timestamp
    entry_idx: int
    entry_time: pd.Timestamp
    entry: float
    stop: float
    target: float
    exit_idx: int
    exit_time: pd.Timestamp
    exit: float
    reason: str
    risk: float
    points: float
    r_multiple: float
    mfe_points: float
    mae_points: float
    bars_held: int
    level: float
    variant: str = "auto"

    def to_dict(self) -> dict:
        return {
            "side": self.side,
            "signal_time": self.signal_time,
            "entry_time": self.entry_time,
            "entry": round(self.entry, 2),
            "stop": round(self.stop, 2),
            "target": round(self.target, 2),
            "exit_time": self.exit_time,
            "exit": round(self.exit, 2),
            "reason": self.reason,
            "risk": round(self.risk, 2),
            "points": round(self.points, 2),
            "r_multiple": round(self.r_multiple, 3),
            "mfe_points": round(self.mfe_points, 2),
            "mae_points": round(self.mae_points, 2),
            "bars_held": self.bars_held,
            "level": round(self.level, 2),
            "variant": self.variant,
        }


@dataclass
class BacktestResult:
    trades: list[Trade]
    metrics: dict
    signals: list[Signal]
    blocked_ce: int
    blocked_pe: int
    bars: int
    ladders: dict[date, Ladder] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "metrics": self.metrics,
            "trades": [trade.to_dict() for trade in self.trades],
            "signals": [signal.to_dict() for signal in self.signals],
            "blocked_ce": self.blocked_ce,
            "blocked_pe": self.blocked_pe,
            "bars": self.bars,
        }


def _exit_for_signal(
    signal: Signal,
    frame: pd.DataFrame,
    cfg: Nifty3PConfig,
) -> Trade:
    opens = frame["open"].to_numpy(dtype=float)
    highs = frame["high"].to_numpy(dtype=float)
    lows = frame["low"].to_numpy(dtype=float)
    closes = frame["close"].to_numpy(dtype=float)
    times = frame["timestamp"]
    entry_i = signal.signal_idx
    entry_date = times.iloc[entry_i].date()
    exit_i = len(frame) - 1
    exit_price = float(closes[exit_i])
    reason = "end_of_data"
    mfe = 0.0
    mae = 0.0

    square_t = dtime(*_parse_hhmm(str(cfg.square_off).replace(":", ""), (15, 15)))

    for j in range(entry_i + 1, len(frame)):
        bar_time = times.iloc[j]
        if bar_time.date() != entry_date:
            exit_i = j - 1
            exit_price = float(closes[exit_i])
            reason = "session_end"
            break
        if bar_time.time() >= square_t:
            exit_i = j
            exit_price = float(opens[j])
            reason = "square_off"
            break

        bar_open = opens[j]
        bar_high = highs[j]
        bar_low = lows[j]

        if signal.side == CE:
            mfe = max(mfe, bar_high - signal.entry)
            mae = max(mae, signal.entry - bar_low)
            if bar_low <= signal.stop:
                exit_i = j
                exit_price = (
                    float(bar_open) if bar_open <= signal.stop else float(signal.stop)
                )
                reason = "stop"
                break
            if bar_high >= signal.target:
                exit_i = j
                exit_price = (
                    float(bar_open) if bar_open >= signal.target else float(signal.target)
                )
                reason = "target"
                break
        else:
            mfe = max(mfe, signal.entry - bar_low)
            mae = max(mae, bar_high - signal.entry)
            if bar_high >= signal.stop:
                exit_i = j
                exit_price = (
                    float(bar_open) if bar_open >= signal.stop else float(signal.stop)
                )
                reason = "stop"
                break
            if bar_low <= signal.target:
                exit_i = j
                exit_price = (
                    float(bar_open) if bar_open <= signal.target else float(signal.target)
                )
                reason = "target"
                break

    gross = (
        exit_price - signal.entry
        if signal.side == CE
        else signal.entry - exit_price
    )
    cost = 2.0 * float(cfg.cost_points_per_side)
    points = gross - cost
    return Trade(
        side=signal.side,
        signal_idx=signal.signal_idx,
        signal_time=signal.signal_time,
        entry_idx=entry_i,
        entry_time=times.iloc[entry_i],
        entry=signal.entry,
        stop=signal.stop,
        target=signal.target,
        exit_idx=exit_i,
        exit_time=times.iloc[exit_i],
        exit=exit_price,
        reason=reason,
        risk=signal.risk,
        points=points,
        r_multiple=points / signal.risk if signal.risk > 0 else 0.0,
        mfe_points=float(mfe),
        mae_points=float(mae),
        bars_held=max(0, exit_i - entry_i),
        level=signal.level,
        variant=str(getattr(signal, "variant", "auto") or "auto"),
    )


def compute_metrics(trades: Sequence[Trade]) -> dict:
    """Aggregate R-multiple performance metrics."""
    if not trades:
        return {
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate_pct": 0.0,
            "total_r": 0.0,
            "expectancy_r": 0.0,
            "avg_r": 0.0,
            "avg_win_r": 0.0,
            "avg_loss_r": 0.0,
            "profit_factor": 0.0,
            "max_drawdown_r": 0.0,
            "avg_bars_held": 0.0,
            "ce_trades": 0,
            "pe_trades": 0,
        }
    rs = np.array([trade.r_multiple for trade in trades], dtype=float)
    wins = rs[rs > 0]
    losses = rs[rs <= 0]
    equity = np.cumsum(rs)
    peak = np.maximum.accumulate(np.concatenate([[0.0], equity]))
    drawdown = peak[1:] - equity
    gross_win = float(wins.sum())
    gross_loss = float(-losses.sum())
    return {
        "trades": len(trades),
        "wins": int(len(wins)),
        "losses": int(len(losses)),
        "win_rate_pct": round(len(wins) / len(trades) * 100.0, 2),
        "total_r": round(float(rs.sum()), 3),
        "expectancy_r": round(float(rs.mean()), 3),
        "avg_r": round(float(rs.mean()), 3),
        "avg_win_r": round(float(wins.mean()), 3) if len(wins) else 0.0,
        "avg_loss_r": round(float(losses.mean()), 3) if len(losses) else 0.0,
        "profit_factor": (
            round(gross_win / gross_loss, 3)
            if gross_loss > 0
            else (float("inf") if gross_win > 0 else 0.0)
        ),
        "max_drawdown_r": round(float(drawdown.max()) if len(drawdown) else 0.0, 3),
        "avg_bars_held": round(
            float(np.mean([trade.bars_held for trade in trades])), 2
        ),
        "ce_trades": sum(1 for trade in trades if trade.side == CE),
        "pe_trades": sum(1 for trade in trades if trade.side == PE),
    }


def run_nifty_three_phase(
    df: pd.DataFrame,
    config: Nifty3PConfig | None = None,
) -> BacktestResult:
    """Run Phase 1 + 2 + 3 and the fixed-exit replay in one call."""
    cfg = config or Nifty3PConfig()
    builder = LadderBuilder(df, cfg)
    pattern = simulate_patterns(df, cfg, builder=builder)
    trades = [_exit_for_signal(signal, builder.frame, cfg) for signal in pattern.signals]
    metrics = compute_metrics(trades)
    metrics["blocked_ce"] = pattern.blocked_ce
    metrics["blocked_pe"] = pattern.blocked_pe
    metrics["blocked_total"] = pattern.blocked_total
    return BacktestResult(
        trades=trades,
        metrics=metrics,
        signals=pattern.signals,
        blocked_ce=pattern.blocked_ce,
        blocked_pe=pattern.blocked_pe,
        bars=pattern.bars,
        ladders=pattern.ladders,
    )


def simulate_trade_outcomes(
    signals: Sequence[Signal],
    df: pd.DataFrame,
    config: Nifty3PConfig | None = None,
) -> list[Trade]:
    """Apply the fixed-exit replay to a list of Phase-2 signals."""
    cfg = config or Nifty3PConfig()
    frame = prepare_candles(df)
    return [_exit_for_signal(signal, frame, cfg) for signal in signals]


# ─────────────────────────────────────────────────────────────────────────────
# Presentation helpers shared by the page and the CLI
# ─────────────────────────────────────────────────────────────────────────────


def nearest_level(ladder: Ladder, price: float) -> Level | None:
    if not ladder.levels:
        return None
    return min(ladder.levels, key=lambda level: abs(level.price - price))


def levels_above(ladder: Ladder, price: float) -> list[Level]:
    return sorted(
        [level for level in ladder.levels if level.price > price],
        key=lambda level: level.price,
    )


def levels_below(ladder: Ladder, price: float) -> list[Level]:
    return sorted(
        [level for level in ladder.levels if level.price < price],
        key=lambda level: level.price,
        reverse=True,
    )


def ladder_to_table(ladder: Ladder | None) -> pd.DataFrame:
    if ladder is None:
        return pd.DataFrame(columns=["price", "tag", "depth", "touches", "major"])
    return pd.DataFrame(ladder.to_rows())


def format_metrics(metrics: dict) -> str:
    """Compact human-readable metric summary (CLI / captions)."""
    if not metrics or not metrics.get("trades"):
        return (
            f"No trades · {metrics.get('blocked_total', 0)} OI-blocked · "
            f"{metrics.get('bars', 0)} bars"
        )
    return (
        f"{metrics['trades']} trades · win {metrics['win_rate_pct']:.1f}% · "
        f"total {metrics['total_r']:+.2f}R · expectancy {metrics['expectancy_r']:+.3f}R · "
        f"PF {metrics['profit_factor']} · maxDD {metrics['max_drawdown_r']:.2f}R"
    )


__all__ = [
    "CE",
    "PE",
    "OI_MODE_OFF",
    "OI_MODE_LADDER",
    "OI_MODE_TWO",
    "Nifty3PConfig",
    "Anchors",
    "Level",
    "Ladder",
    "Pivot",
    "LadderBuilder",
    "OIRow",
    "OIResult",
    "Signal",
    "PhaseState",
    "PatternResult",
    "Trade",
    "BacktestResult",
    "geometric_tree",
    "tag_add",
    "level_strength",
    "parse_pins",
    "parse_oi_ladder",
    "ladder_from_pairs",
    "_nearest_strike",
    "evaluate_oi_gate",
    "in_session",
    "prepare_candles",
    "simulate_patterns",
    "compute_metrics",
    "run_nifty_three_phase",
    "simulate_trade_outcomes",
    "nearest_level",
    "levels_above",
    "levels_below",
    "ladder_to_table",
    "format_metrics",
]
