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
    #ManualReview 2026-12-13: a fresh trigger is refused when its entry has
    already covered 75% of the broken level -> next level gap
    (``gap_progress_rule``); the refused bar then re-anchors to the highest
    level it freshly closed beyond (``re_anchor_on_refuse``). See the
    ``#ManualReview`` comments below and the README rule-update entry.
    A confirmed trigger puts *its own level* on a ``cooldown_bars`` cooldown;
    cooling levels are filtered out before the breakout scan, so a different
    level's breakdown is still detected and a gate-blocked or min-risk
    rejected trigger never starts one.

Phase 3 — option-chain OI gate
    Manual ladder (``strike:putOI:callOI`` in lakh contracts) or two live OI
    values. CE needs ``PutOI - CallOI >= threshold``; PE needs the reverse.
    The Phase-2 entry price is resolved to its nearest strike using
    ``oi_strike_step`` (plus ``oi_strike_offset``); the gate compares OI at
    that exact strike, i.e. the contract the trade actually takes. The broken
    level stays on the signal for stop/context only. The gate can also be
    switched off for pattern-only testing.

Phase 3 — option contract selection and premium trade plan
    After a real (live, available, passed) OI gate, ``select_option_contract``
    ranks one side of one expiry's option chain and ``build_option_trade_plan``
    converts the chart's 30-point risk / 45-point reward into premium levels
    using the selected contract's delta. For a pending ARMED setup the ask is
    projected forward to the exact pending NIFTY trigger; for TRIGGER the
    observed ask is the entry reference. The returned ``entry`` is one scalar:
    the notifier alone renders the 3-option-point entry buffer. These helpers
    are deliberately pure — no network, no Telegram, no persistence — and take
    ``now`` explicitly so they are deterministic offline. The OI reference
    strike and the traded strike are separate on purpose: a deeper ITM contract
    never moves the OI gate.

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
from datetime import date, datetime, time as dtime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from config import IST

# Reviewed-rule references use TestCase#<number> (<stable Lab ID>): <reason>.
# Phase 3 Lab references use the full case id + run id plus #P3TestCase<number>
# (real-2026-12-11-ce-25776 is #P3TestCase1, synthetic-ce-25800-vs-25850 is
# #P3TestCase2, not-reached-2026-12-11-ce-25776 is #P3TestCase3); every reviewed
# condition also states the saved review verdict and reason. Use a complete tag
# for each case, including grouped references; the Phase 2 numbers match the
# Lab catalog and the IDs preserve the link to review history.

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
    # TestCase#11 (ce_outside_session): the active session runs to
    # 15:15 IST, so a 15:05 trigger still produces the call (PE mirrors it).
    trade_session: str = "0920-1515"
    # TestCase#19 (1d72a4d759a6): no default breakout buffer is
    # required — a close strictly above (CE) / below (PE) the level is enough.
    # Callers can still pass an explicit brk_buf.
    # TestCase#22 (eb2276445ab2): same decision for the PE side — a
    # clear close below the level (97.00 vs 100.00) is a breakdown, no buffer.
    brk_buf: float = 0.0
    max_break_dist: float = 80.0
    min_break_body: float = 0.0
    # TestCase#5 (pe_reclaim): pullback depth is not capped (revised 2026-12-11).
    # A PE pullback may wick above the broken level as far as it
    # likes, but the candle must not close above it; the CE mirror must not
    # close below its level. A close through the level invalidates the setup.
    # Deprecated no-op, kept so older saved Lab cases still validate.
    pb_tol: float = 50.0
    # TestCase#6 (ce_retest): a tight retest distance is not required —
    # a shallow red pullback above the broken level still arms CE (PE mirrored).
    # TestCase#23 (0a25640921e6): confirmed again for an exact-touch
    # pullback carrying legacy retest settings.
    # These two fields are deprecated no-ops, kept so older saved cases and
    # callers can still pass them; arming no longer depends on a pullback retest.
    require_retest: bool = False
    retest_dist: float = 15.0
    # TestCase#10 (ce_exact_buffer): no extra trigger buffer.
    # TestCase#15 (6b828d493ecb): CE triggers at the pullback high itself.
    # TestCase#16 (b4ac290657d9): PE triggers at the pullback low itself.
    trig_buf: float = 0.0
    require_green_trig: bool = True
    require_red_trig: bool = True
    max_wait_pb: int = 6
    # TestCase#24 (3060d781efb1): CE may trigger on a later wick cross.
    # TestCase#25 (db5308a5423b): PE mirrors the unlimited trigger wait.
    # With max_wait_trig = 0 the first post-pullback candle need not cross.
    max_wait_trig: int = 0  # 0 = unlimited attempts until triggered/invalidated/EOD
    inval_buf: float = 5.0  # buffer for pullback-extreme invalidation, not the broken level
    # TestCase#5 (pe_reclaim): pullback depth is not capped.
    # TestCase#9 (ce_invalidated): a close through the broken level invalidates
    # before or after arming (PE mirrored); the wick may pierce the level.
    # Both reviews revised 2026-12-11. Deprecated no-op for older saved cases.
    pre_arm_inval_buf: float = 50.0
    # TestCase#15 (6b828d493ecb): CE uses crossing-price entry and fixed risk.
    # TestCase#16 (b4ac290657d9): PE mirrors that risk plan.
    # Reviewed 2026-12-09: stop 30 points against entry, target 1.5R (45 points).
    stop_pts: float = 30.0
    rr_target: float = 1.5
    # Bars a *level* must wait after its own confirmed trigger before it can
    # start a new setup. The cooldown is per level, not per side: a breakdown
    # of one level never suppresses a setup on a different level.
    # TestCase#14 (pe_other_level_cooldown): each level cools independently.
    # A trigger rejected by the Phase-3 OI gate or ``min_risk_pts`` arms nothing.
    # TestCase#13 (ce_cooldown): the reviewer kept this 5-bar per-level
    # cooldown as is.
    cooldown_bars: int = 5
    min_risk_pts: float = 5.0

    # #ManualReview 2026-12-13 · gap-progress rule (75% cutoff) + design-A
    # re-anchor — requested manual review of the 2026-12-11 curated CE trigger.
    # A fresh setup is refused when its trigger entry has already covered
    # ``gap_progress_max`` of the distance from the broken Phase-1 level to the
    # next Phase-1 level in the trade direction (CE: nearest level above, PE:
    # nearest below). The 0.75 default comes from the 5-minute replay of the
    # current rule (475 measurable trades): 0-25% n=275 +62.30R, 25-50% n=140
    # +45.36R, 50-75% n=43 +12.52R (still profitable), 75-100% n=11 -6.00R and
    # >100% n=6 -1.00R. Refusing only the >75% tail lifts kept R from +113.18R
    # to +120.18R; a 50% cutoff would also cut the profitable 50-75% zone and
    # drop kept R to +107.66R, which is why the review chose 75%.
    # The rule reads whichever ladder the track replays (curated auto+manual
    # levels on the desk, builder levels on the auto track), so both tracks
    # keep their own reference levels; a ladder with no next level in the trade
    # direction cannot judge the setup and never blocks it.
    gap_progress_rule: bool = True
    gap_progress_max: float = 0.75
    # #ManualReview 2026-12-13 · design-A re-anchor. When the gap rule refuses a
    # trigger, the refused bar is re-used as the breakout bar of the highest
    # Phase-1 level it freshly closed beyond (PE: lowest level closed below,
    # kept on the entry side of the refused entry), so the next pullback can
    # arm a valid setup on that new level instead of losing the day. Recorded
    # example: the 2026-12-11 curated 12:55 CE (entry 25,864.55 = 100.6% of the
    # 25,776.10 -> 25,864.00 gap) is refused, re-anchors to 25,864.00, arms on
    # the 13:00 red candle and triggers at 13:05 (entry 25,877.65, stop
    # 25,847.65, target 25,922.65 -> +1.5R at 14:05). A re-anchor needs a level
    # the refused bar actually broke; in the replay only 1 of 60 refused setups
    # had one, so mostly a refusal just removes the trade.
    re_anchor_on_refuse: bool = True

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
# Phase 3 — option contract selection and premium trade plan
# ─────────────────────────────────────────────────────────────────────────────
#
# Scope: given a real (live, available, passed) OI gate and one side of one
# expiry's *full* chain, pick a long CE/PE contract and translate the chart's
# fixed NIFTY risk/reward into option premium levels. Everything here is pure:
# no network, no Telegram, no persistence, and ``now`` is always explicit.
#
# The OI gate keeps its own reference strike. A deeper ITM contract selected
# here never moves or re-evaluates that gate.

OPTION_SELECTION_VERSION = "nifty-option-select-v1"
OPTION_PLAN_VERSION = "nifty-option-plan-v1"

OPTION_STATUS_SELECTED = "selected"
OPTION_STATUS_UNAVAILABLE = "unavailable"
OPTION_STATUS_NOT_APPLICABLE = "not_applicable"

OPTION_STAGE_ARMED = "armed"
OPTION_STAGE_TRIGGER = "trigger"

OPTION_ENTRY_BASIS_PROJECTED = "projected_ask_at_trigger"
OPTION_ENTRY_BASIS_OBSERVED = "observed_ask"

OPTION_TICK_SIZE_SOURCE = "contract_metadata"
OPTION_TICK_SIZE_DEFAULT = "nifty_default"

# A negative extrinsic smaller than one premium tick is a rounding artefact of
# a mid built from two tick-quantised quotes; anything larger is a stale or
# model-incompatible quote and must not be silently clamped to zero.
OPTION_NEGATIVE_EXTRINSIC_TOLERANCE = 0.05

# Snapshot sources that are illustrative only and can never confirm a live
# trade plan (demo/lab fixtures, synthetic chains and replay data).
OPTION_NON_LIVE_SOURCES = ("synthetic", "replay", "lab", "demo", "backtest")


def round_to_tick(value: float, tick: float) -> float:
    """Nearest contract tick, half up, using Decimal arithmetic.

    A non-positive or missing ``tick`` returns the value unchanged (the caller
    is responsible for rejecting an unusable tick before pricing a plan).
    """
    number = _finite_or_none(value)
    if number is None:
        raise ValueError(f"cannot round a non-finite value to a tick: {value!r}")
    step = _finite_or_none(tick)
    if step is None or step <= 0.0:
        return float(number)
    steps = (Decimal(str(number)) / Decimal(str(step))).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    return float(steps * Decimal(str(step)))


def _iso_opt(value: datetime | None) -> str | None:
    if value is None:
        return None
    try:
        return value.isoformat()
    except Exception:  # noqa: BLE001 - a weird tzinfo must not break a plan
        return None


def _expiry_date(value: object) -> date | None:
    """Parse ``YYYY-MM-DD`` (or an ISO datetime) into a date, else ``None``."""
    text = str(value or "").strip()[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _source_is_live(source: object) -> bool:
    text = str(source or "").strip().lower()
    if not text:
        return False
    return not any(marker in text for marker in OPTION_NON_LIVE_SOURCES)


def _aware(moment: datetime | None, reference: datetime | None = None) -> datetime | None:
    """Best-effort tz alignment so a naive test timestamp still compares."""
    if moment is None:
        return None
    if moment.tzinfo is None and reference is not None and reference.tzinfo is not None:
        return moment.replace(tzinfo=reference.tzinfo)
    return moment


@dataclass(frozen=True)
class OptionQuote:
    """One option contract's displayed quote and Greeks at one observation.

    Unknown fields stay NaN or empty rather than becoming 0, so a missing bid,
    quantity or delta can never masquerade as a usable quote. ``delta_signed``
    follows the projection convention (CE positive, PE negative) regardless of
    how the provider signed it; ``delta_abs`` is the magnitude.
    """

    instrument_key: str = ""
    expiry: str = ""
    option_type: str = ""
    strike: float = float("nan")
    spot: float = float("nan")
    spot_is_genuine: bool = True
    ltp: float = float("nan")
    bid: float = float("nan")
    ask: float = float("nan")
    bid_qty: float = float("nan")
    ask_qty: float = float("nan")
    delta_signed: float = float("nan")
    tick_size: float | None = None
    fetched_at: datetime | None = None
    quote_at: datetime | None = None
    source: str = "upstox_option_chain"
    trading_symbol: str = ""
    lot_size: float | None = None

    @property
    def delta_abs(self) -> float:
        value = _finite_or_none(self.delta_signed)
        return abs(value) if value is not None else float("nan")

    def __post_init__(self) -> None:
        """Enforce the projection's sign convention: CE positive, PE negative."""
        delta = _finite_or_none(self.delta_signed)
        if delta is None:
            return
        normalized = -abs(delta) if str(self.option_type).upper() == PE else abs(delta)
        if normalized != self.delta_signed:
            object.__setattr__(self, "delta_signed", normalized)

    @property
    def midpoint(self) -> float:
        bid = _finite_or_none(self.bid)
        ask = _finite_or_none(self.ask)
        if bid is None or ask is None:
            return float("nan")
        return (bid + ask) / 2.0

    @property
    def spread(self) -> float:
        bid = _finite_or_none(self.bid)
        ask = _finite_or_none(self.ask)
        if bid is None or ask is None:
            return float("nan")
        return ask - bid

    @property
    def depth(self) -> float:
        """Displayed two-sided depth: the thinner side of the top of book."""
        bid_qty = _finite_or_none(self.bid_qty)
        ask_qty = _finite_or_none(self.ask_qty)
        if bid_qty is None or ask_qty is None:
            return 0.0
        return min(bid_qty, ask_qty)

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "OptionQuote":
        """Build a quote from the adapter's normalized record, normalising sign."""
        raw = record or {}
        option_type = str(raw.get("option_type") or "").upper()
        delta = _finite_or_none(raw.get("delta_signed"))
        if delta is not None:
            # Upstox signs puts negative; a provider that signs both sides
            # positively must not silently flip the projection's direction.
            delta = -abs(delta) if option_type == PE else abs(delta)
        return cls(
            instrument_key=str(raw.get("instrument_key") or ""),
            expiry=str(raw.get("expiry") or ""),
            option_type=option_type,
            strike=_option_nan(raw.get("strike")),
            spot=_option_nan(raw.get("spot")),
            spot_is_genuine=bool(raw.get("spot_is_genuine", True)),
            ltp=_option_nan(raw.get("ltp")),
            bid=_option_nan(raw.get("bid")),
            ask=_option_nan(raw.get("ask")),
            bid_qty=_option_nan(raw.get("bid_qty")),
            ask_qty=_option_nan(raw.get("ask_qty")),
            delta_signed=delta if delta is not None else float("nan"),
            tick_size=_finite_or_none(raw.get("tick_size")),
            fetched_at=raw.get("fetched_at"),
            quote_at=raw.get("quote_at"),
            source=str(raw.get("source") or "upstox_option_chain"),
            trading_symbol=str(raw.get("trading_symbol") or ""),
            lot_size=_finite_or_none(raw.get("lot_size")),
        )


def _option_nan(value: object) -> float:
    number = _finite_or_none(value)
    return number if number is not None else float("nan")


@dataclass(frozen=True)
class OptionSnapshot:
    """One side of one expiry's chain, plus genuine-spot provenance.

    ``spot`` is the underlying quoted by the same chain response. A substituted
    spot (``spot_is_genuine=False``) cannot support intrinsic value or entry
    projection, so selection reports unavailable instead of guessing.
    """

    expiry: str = ""
    spot: float = float("nan")
    quotes: tuple[OptionQuote, ...] = ()
    spot_is_genuine: bool = True
    fetched_at: datetime | None = None
    quote_at: datetime | None = None
    source: str = "upstox_option_chain"
    tick_size: float | None = None
    session_date: date | None = None
    snapshot_id: str = ""

    def side_quotes(self, side: str) -> tuple[OptionQuote, ...]:
        wanted = str(side or "").upper()
        return tuple(
            quote for quote in self.quotes if str(quote.option_type).upper() == wanted
        )


@dataclass(frozen=True)
class OptionSelectionConfig:
    """Explicit, configurable filters and ranking for contract selection.

    Defaults are the reviewed proposal (section 4 of the option-strike plan):
    0.65 delta floor, 0.30 extrinsic cap, 1.00 point spread cap, 30-second
    local snapshot age. ``max_relative_spread`` is opt-in and, when set, both
    the absolute and the relative cap must hold (never OR).
    """

    min_delta: float = 0.65
    max_extrinsic_ratio: float = 0.30
    max_spread_points: float = 1.00
    max_relative_spread: float | None = None
    max_snapshot_age_s: float | None = 30.0
    require_itm: bool = True
    default_tick_size: float = 0.05
    require_tick_metadata: bool = False
    negative_extrinsic_tolerance: float = OPTION_NEGATIVE_EXTRINSIC_TOLERANCE
    elbow_filter: bool = False

    @property
    def version(self) -> str:
        """Stable identifier for the exact thresholds used by one selection."""
        relative = (
            "-" if self.max_relative_spread is None else f"{self.max_relative_spread:g}"
        )
        age = (
            "-"
            if self.max_snapshot_age_s is None
            else format(self.max_snapshot_age_s, "g")
        )
        return (
            f"d{self.min_delta:g}|x{self.max_extrinsic_ratio:g}"
            f"|s{self.max_spread_points:g}|r{relative}|age{age}"
            f"|tick{self.default_tick_size:g}"
            f"|meta{int(bool(self.require_tick_metadata))}"
        )

    def to_dict(self) -> dict:
        return {
            "min_delta": self.min_delta,
            "max_extrinsic_ratio": self.max_extrinsic_ratio,
            "max_spread_points": self.max_spread_points,
            "max_relative_spread": self.max_relative_spread,
            "max_snapshot_age_s": self.max_snapshot_age_s,
            "require_itm": self.require_itm,
            "default_tick_size": self.default_tick_size,
            "require_tick_metadata": self.require_tick_metadata,
            "negative_extrinsic_tolerance": self.negative_extrinsic_tolerance,
            "elbow_filter": self.elbow_filter,
            "version": self.version,
        }


@dataclass(frozen=True)
class OptionCandidate:
    """A contract that survived every filter, with its ranking inputs."""

    quote: OptionQuote
    delta_abs: float
    intrinsic: float
    extrinsic: float
    extrinsic_ratio: float
    score: float
    tick_size: float
    tick_size_source: str = OPTION_TICK_SIZE_SOURCE

    @property
    def spread(self) -> float:
        return self.quote.spread

    @property
    def depth(self) -> float:
        return self.quote.depth

    @property
    def midpoint(self) -> float:
        return self.quote.midpoint

    def to_dict(self) -> dict:
        return {
            "instrument_key": self.quote.instrument_key,
            "strike": self.quote.strike,
            "option_type": self.quote.option_type,
            "tick_size": self.tick_size,
            "tick_size_source": self.tick_size_source,
            "delta_abs": round(float(self.delta_abs), 4),
            "intrinsic": round(float(self.intrinsic), 2),
            "extrinsic": round(float(self.extrinsic), 2),
            "extrinsic_ratio": round(float(self.extrinsic_ratio), 4),
            "score": round(float(self.score), 6),
            "spread": round(float(self.spread), 2),
            "midpoint": round(float(self.midpoint), 2),
        }


@dataclass
class OptionSelectionResult:
    """Outcome of one deterministic contract selection."""

    status: str
    reason_code: str
    reason: str
    side: str = ""
    expiry: str = ""
    spot: float = float("nan")
    spot_is_genuine: bool = True
    selected: OptionCandidate | None = None
    rejection_counts: dict[str, int] = field(default_factory=dict)
    evaluated: int = 0
    eligible: int = 0
    selection_version: str = OPTION_SELECTION_VERSION
    config_version: str = ""

    @property
    def ok(self) -> bool:
        return self.status == OPTION_STATUS_SELECTED and self.selected is not None

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "side": self.side,
            "expiry": self.expiry,
            "spot": _finite_or_none(self.spot),
            "spot_is_genuine": bool(self.spot_is_genuine),
            "selection": self.selected.to_dict() if self.selected else None,
            "rejection_counts": dict(self.rejection_counts),
            "evaluated": int(self.evaluated),
            "eligible": int(self.eligible),
            "selection_version": self.selection_version,
            "config_version": self.config_version,
        }


def _selection_failure(
    status: str,
    reason_code: str,
    reason: str,
    *,
    side: str = "",
    expiry: str = "",
    spot: float = float("nan"),
    spot_is_genuine: bool = True,
    rejection_counts: Mapping[str, int] | None = None,
    evaluated: int = 0,
    eligible: int = 0,
    config_version: str = "",
) -> OptionSelectionResult:
    return OptionSelectionResult(
        status=status,
        reason_code=reason_code,
        reason=reason,
        side=side,
        expiry=expiry,
        spot=spot,
        spot_is_genuine=spot_is_genuine,
        rejection_counts=dict(rejection_counts or {}),
        evaluated=evaluated,
        eligible=eligible,
        config_version=config_version,
    )


def _evaluate_candidate(
    quote: OptionQuote,
    *,
    snapshot: OptionSnapshot,
    side: str,
    config: OptionSelectionConfig,
) -> tuple[OptionCandidate | None, str | None]:
    """Validate one contract; return the candidate or the first rejection code."""
    strike = _finite_or_none(quote.strike)
    spot = _finite_or_none(snapshot.spot)
    if strike is None or strike <= 0.0:
        return None, "invalid_strike"
    if spot is None or spot <= 0.0:
        return None, "invalid_spot"

    delta_abs = quote.delta_abs
    if not math.isfinite(delta_abs):
        return None, "missing_delta"
    if not (0.0 < delta_abs <= 1.0):
        return None, "invalid_delta"

    tick = _finite_or_none(quote.tick_size)
    tick_source = OPTION_TICK_SIZE_SOURCE
    if tick is None:
        tick = _finite_or_none(snapshot.tick_size)
    if tick is None:
        if config.require_tick_metadata:
            return None, "missing_tick_size"
        tick = _finite_or_none(config.default_tick_size)
        tick_source = OPTION_TICK_SIZE_DEFAULT
    if tick is None or tick <= 0.0:
        return None, "invalid_tick_size"

    bid = _finite_or_none(quote.bid)
    ask = _finite_or_none(quote.ask)
    if bid is None or ask is None or bid <= 0.0 or ask <= 0.0:
        return None, "missing_quote"
    if ask < bid:
        return None, "crossed_quote"
    bid_qty = _finite_or_none(quote.bid_qty)
    ask_qty = _finite_or_none(quote.ask_qty)
    if bid_qty is None or ask_qty is None or bid_qty <= 0.0 or ask_qty <= 0.0:
        return None, "missing_depth"

    mid = (bid + ask) / 2.0
    if not math.isfinite(mid) or mid <= 0.0:
        return None, "invalid_quote"

    if side == CE:
        if config.require_itm and not spot > strike:
            return None, "not_itm"
        intrinsic = max(0.0, spot - strike)
    else:
        if config.require_itm and not spot < strike:
            return None, "not_itm"
        intrinsic = max(0.0, strike - spot)

    if delta_abs < float(config.min_delta):
        return None, "delta_below_floor"

    extrinsic = mid - intrinsic
    if extrinsic < -float(config.negative_extrinsic_tolerance):
        return None, "negative_extrinsic"
    if extrinsic < 0.0:
        # A sub-tick rounding artefact, explicitly bounded and treated as zero.
        extrinsic = 0.0
    extrinsic_ratio = extrinsic / mid
    if extrinsic_ratio > float(config.max_extrinsic_ratio):
        return None, "extrinsic_too_high"

    spread = ask - bid
    if spread > float(config.max_spread_points):
        return None, "spread_too_wide"
    if config.max_relative_spread is not None:
        if spread / mid > float(config.max_relative_spread):
            return None, "relative_spread_too_wide"

    score = (delta_abs**2 / mid) * (1.0 - extrinsic_ratio)
    if not math.isfinite(score) or score <= 0.0:
        return None, "invalid_score"

    return (
        OptionCandidate(
            quote=quote,
            delta_abs=delta_abs,
            intrinsic=intrinsic,
            extrinsic=extrinsic,
            extrinsic_ratio=extrinsic_ratio,
            score=score,
            tick_size=tick,
            tick_size_source=tick_source,
        ),
        None,
    )


def select_option_contract(
    snapshot: OptionSnapshot | None,
    side: str,
    selection_config: OptionSelectionConfig | None = None,
    *,
    now: datetime | None = None,
    expiry: str | None = None,
) -> OptionSelectionResult:
    """Pick one long CE/PE contract from a single-expiry quote snapshot.

    Deterministic: maximum score, then tighter spread, then greater displayed
    two-sided depth, then ``instrument_key``. The score is a ranking heuristic,
    not a claim of optimality.
    """
    config = selection_config or OptionSelectionConfig()
    side = str(side or "").upper()
    expiry_key = str(expiry or (snapshot.expiry if snapshot is not None else "") or "")
    now_dt = now or datetime.now(IST)
    config_version = config.version

    def fail(status: str, code: str, reason: str, **kwargs) -> OptionSelectionResult:
        return _selection_failure(
            status,
            code,
            reason,
            side=side,
            expiry=expiry_key,
            spot=(_option_nan(snapshot.spot) if snapshot is not None else float("nan")),
            spot_is_genuine=(
                bool(snapshot.spot_is_genuine) if snapshot is not None else True
            ),
            config_version=config_version,
            **kwargs,
        )

    if side not in (CE, PE):
        return fail(
            OPTION_STATUS_NOT_APPLICABLE,
            "invalid_side",
            f"unsupported option side: {side or '(empty)'}",
        )
    if snapshot is None:
        return fail(
            OPTION_STATUS_UNAVAILABLE, "snapshot_missing", "option chain unavailable"
        )
    if not _source_is_live(snapshot.source):
        return fail(
            OPTION_STATUS_UNAVAILABLE,
            "non_live_snapshot",
            f"{snapshot.source or 'unknown'} chain cannot confirm a live plan",
        )
    spot = _finite_or_none(snapshot.spot)
    if not snapshot.spot_is_genuine:
        return fail(
            OPTION_STATUS_UNAVAILABLE,
            "spot_not_genuine",
            "chain spot is missing or substituted; intrinsic value is unusable",
        )
    if spot is None or spot <= 0.0:
        return fail(
            OPTION_STATUS_UNAVAILABLE, "invalid_spot", "chain spot is unusable"
        )
    expiry_date = _expiry_date(expiry_key or snapshot.expiry)
    if expiry_date is None:
        return fail(
            OPTION_STATUS_UNAVAILABLE,
            "expiry_unresolved",
            f"cannot resolve contract expiry {expiry_key or '(empty)'}",
        )
    if expiry_date < now_dt.date():
        return fail(
            OPTION_STATUS_UNAVAILABLE,
            "expired_contract",
            f"expiry {expiry_date.isoformat()} is in the past",
        )
    if snapshot.session_date is not None and snapshot.session_date != now_dt.date():
        return fail(
            OPTION_STATUS_UNAVAILABLE,
            "cross_session_snapshot",
            "option snapshot belongs to a different session",
        )
    max_age = config.max_snapshot_age_s
    fetched_at = _aware(snapshot.fetched_at, now_dt)
    if max_age is not None:
        if fetched_at is None:
            return fail(
                OPTION_STATUS_UNAVAILABLE,
                "unknown_snapshot_age",
                "option snapshot has no local fetch timestamp",
            )
        age = (now_dt - fetched_at).total_seconds()
        if age > float(max_age):
            return fail(
                OPTION_STATUS_UNAVAILABLE,
                "stale_snapshot",
                f"option snapshot is {age:.0f}s old (limit {float(max_age):g}s)",
            )

    quotes = tuple(
        quote
        for quote in snapshot.side_quotes(side)
        if _same_expiry(quote.expiry, expiry_key or snapshot.expiry)
    )
    if not quotes:
        return fail(
            OPTION_STATUS_UNAVAILABLE,
            "no_quotes_for_side",
            f"chain has no {side} quotes for expiry {expiry_key or '(unknown)'}",
        )

    rejection_counts: dict[str, int] = {}
    candidates: list[OptionCandidate] = []
    for quote in quotes:
        candidate, reason = _evaluate_candidate(
            quote,
            snapshot=snapshot,
            side=side,
            config=config,
        )
        if candidate is None:
            code = reason or "rejected"
            rejection_counts[code] = rejection_counts.get(code, 0) + 1
        else:
            candidates.append(candidate)

    if not candidates:
        total = sum(rejection_counts.values())
        return fail(
            OPTION_STATUS_UNAVAILABLE,
            "no_eligible_contract",
            f"no {side} contract survived the filters ({total} rejected)",
            rejection_counts=rejection_counts,
            evaluated=len(quotes),
        )

    candidates.sort(
        key=lambda item: (
            -item.score,
            item.spread,
            -item.depth,
            item.quote.instrument_key,
        )
    )
    best = candidates[0]
    return OptionSelectionResult(
        status=OPTION_STATUS_SELECTED,
        reason_code="selected",
        reason=(
            f"{side} {best.quote.strike:g} selected "
            f"(delta {best.delta_abs:.2f}, score {best.score:.4f})"
        ),
        side=side,
        expiry=expiry_key or snapshot.expiry,
        spot=spot,
        spot_is_genuine=True,
        selected=best,
        rejection_counts=rejection_counts,
        evaluated=len(quotes),
        eligible=len(candidates),
        config_version=config_version,
    )


def _same_expiry(candidate: object, expected: object) -> bool:
    """Compare expiry labels by date when both parse, else by normalized text."""
    left = _expiry_date(candidate)
    right = _expiry_date(expected)
    if left is not None and right is not None:
        return left == right
    return str(candidate or "").strip()[:10] == str(expected or "").strip()[:10]


@dataclass(frozen=True)
class OptionSetup:
    """Strategy-side identity and chart levels needed to price one option plan.

    ``trigger`` is the exact pending NIFTY trigger the engine would use,
    including any configured trigger buffer. ``gate_source`` must be ``live``:
    an OI gate evaluated from replay, synthetic or lab data can never confirm a
    delivered plan.
    """

    setup_id: str = ""
    side: str = CE
    stage: str = OPTION_STAGE_ARMED
    trigger: float | None = None
    session: str = ""
    variant: str = "auto"
    chart_stop: float | None = None
    chart_target: float | None = None
    active: bool = True
    gate_source: str = "live"
    gate_snapshot_id: str = ""
    oi_reference_strike: float | None = None


@dataclass
class OptionTradePlan:
    """Serializable option ticket for one ARMED or TRIGGER event.

    ``entry`` is one scalar reference price, never a range; the notifier adds
    its 3-point entry buffer. ``entry_raw`` / ``sl_raw`` / ``tp_raw`` keep the
    unrounded arithmetic for audit while ``entry`` / ``sl`` / ``tp`` are
    tick-rounded.
    """

    status: str
    reason_code: str
    reason: str
    setup_id: str = ""
    session: str = ""
    variant: str = "auto"
    side: str = ""
    stage: str = ""
    instrument_key: str = ""
    trading_symbol: str = ""
    expiry: str = ""
    strike: float | None = None
    option_type: str = ""
    tick_size: float | None = None
    tick_size_source: str = ""
    entry: float | None = None
    sl: float | None = None
    tp: float | None = None
    entry_raw: float | None = None
    sl_raw: float | None = None
    tp_raw: float | None = None
    risk_points: float | None = None
    reward_points: float | None = None
    baseline_rr: float | None = None
    rounded_rr: float | None = None
    entry_basis: str = ""
    estimated: bool = True
    delta_signed: float | None = None
    delta_abs: float | None = None
    intrinsic: float | None = None
    extrinsic: float | None = None
    extrinsic_ratio: float | None = None
    spread: float | None = None
    score: float | None = None
    bid: float | None = None
    ask: float | None = None
    midpoint: float | None = None
    ltp: float | None = None
    bid_qty: float | None = None
    ask_qty: float | None = None
    underlying_spot_at_quote: float | None = None
    underlying_trigger: float | None = None
    underlying_chart_stop: float | None = None
    underlying_chart_target: float | None = None
    oi_reference_strike: float | None = None
    gate_mode: str = ""
    gate_snapshot_id: str = ""
    quote_snapshot_id: str = ""
    quote_fetched_at: str | None = None
    exchange_quote_at: str | None = None
    quote_age_s: float | None = None
    observed_at: str | None = None
    trigger_displacement: float | None = None
    source: str = ""
    rejection_counts: dict[str, int] = field(default_factory=dict)
    selection_version: str = OPTION_SELECTION_VERSION
    plan_version: str = OPTION_PLAN_VERSION
    config_version: str = ""

    @property
    def ok(self) -> bool:
        return self.status == OPTION_STATUS_SELECTED and self.entry is not None

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "setup_id": self.setup_id,
            "session": self.session,
            "variant": self.variant,
            "side": self.side,
            "stage": self.stage,
            "instrument_key": self.instrument_key,
            "trading_symbol": self.trading_symbol,
            "expiry": self.expiry,
            "strike": self.strike,
            "option_type": self.option_type,
            "tick_size": self.tick_size,
            "tick_size_source": self.tick_size_source,
            "entry": _round_opt(self.entry, 2),
            "sl": _round_opt(self.sl, 2),
            "tp": _round_opt(self.tp, 2),
            "entry_raw": _round_opt(self.entry_raw, 6),
            "sl_raw": _round_opt(self.sl_raw, 6),
            "tp_raw": _round_opt(self.tp_raw, 6),
            "risk_points": self.risk_points,
            "reward_points": self.reward_points,
            "baseline_rr": _round_opt(self.baseline_rr, 4),
            "rounded_rr": _round_opt(self.rounded_rr, 4),
            "entry_basis": self.entry_basis,
            "estimated": bool(self.estimated),
            "delta_signed": _round_opt(self.delta_signed, 4),
            "delta_abs": _round_opt(self.delta_abs, 4),
            "intrinsic": _round_opt(self.intrinsic, 2),
            "extrinsic": _round_opt(self.extrinsic, 2),
            "extrinsic_ratio": _round_opt(self.extrinsic_ratio, 4),
            "spread": _round_opt(self.spread, 2),
            "score": _round_opt(self.score, 6),
            "bid": _round_opt(self.bid, 2),
            "ask": _round_opt(self.ask, 2),
            "midpoint": _round_opt(self.midpoint, 2),
            "ltp": _round_opt(self.ltp, 2),
            "bid_qty": self.bid_qty,
            "ask_qty": self.ask_qty,
            "underlying_spot_at_quote": _round_opt(self.underlying_spot_at_quote, 2),
            "underlying_trigger": _round_opt(self.underlying_trigger, 2),
            "underlying_chart_stop": _round_opt(self.underlying_chart_stop, 2),
            "underlying_chart_target": _round_opt(self.underlying_chart_target, 2),
            "oi_reference_strike": _round_opt(self.oi_reference_strike, 2),
            "gate_mode": self.gate_mode,
            "gate_snapshot_id": self.gate_snapshot_id,
            "quote_snapshot_id": self.quote_snapshot_id,
            "quote_fetched_at": self.quote_fetched_at,
            "exchange_quote_at": self.exchange_quote_at,
            "quote_age_s": _round_opt(self.quote_age_s, 1),
            "observed_at": self.observed_at,
            "trigger_displacement": _round_opt(self.trigger_displacement, 2),
            "source": self.source,
            "rejection_counts": dict(self.rejection_counts),
            "selection_version": self.selection_version,
            "plan_version": self.plan_version,
            "config_version": self.config_version,
        }


def _round_opt(value: float | None, digits: int) -> float | None:
    number = _finite_or_none(value)
    return None if number is None else round(number, digits)


def _plan_from_setup(
    setup: OptionSetup,
    *,
    status: str,
    reason_code: str,
    reason: str,
    selection: OptionSelectionResult | None = None,
    gate: Any = None,
    spot: float | None = None,
    now: datetime | None = None,
) -> OptionTradePlan:
    """Build an empty/explanatory plan while preserving the setup identity."""
    now_dt = now or datetime.now(IST)
    return OptionTradePlan(
        status=status,
        reason_code=reason_code,
        reason=reason,
        setup_id=setup.setup_id,
        session=setup.session,
        variant=setup.variant,
        side=str(setup.side or "").upper(),
        stage=setup.stage,
        expiry=(selection.expiry if selection is not None else ""),
        underlying_spot_at_quote=_finite_or_none(spot),
        underlying_trigger=_finite_or_none(setup.trigger),
        underlying_chart_stop=_finite_or_none(setup.chart_stop),
        underlying_chart_target=_finite_or_none(setup.chart_target),
        oi_reference_strike=_finite_or_none(setup.oi_reference_strike),
        gate_mode=str(getattr(gate, "mode", "") or ""),
        gate_snapshot_id=setup.gate_snapshot_id,
        observed_at=_iso_opt(now_dt),
        rejection_counts=dict(selection.rejection_counts) if selection else {},
        config_version=(selection.config_version if selection is not None else ""),
    )


def build_option_trade_plan(
    setup: OptionSetup,
    gate: Any,
    snapshot: OptionSnapshot | None,
    strategy_config: Nifty3PConfig | None = None,
    selection_config: OptionSelectionConfig | None = None,
    now: datetime | None = None,
) -> OptionTradePlan:
    """Select a contract and price one ARMED or TRIGGER option ticket.

    Eligibility is checked before any pricing: a gate that is off, unknown,
    blocked or not live yields ``not_applicable`` / ``unavailable`` with an
    explicit reason instead of an option ticket. ARMED projects the ask to the
    pending NIFTY trigger with signed delta; TRIGGER uses the observed ask.
    """
    strategy = strategy_config or Nifty3PConfig()
    selection_cfg = selection_config or OptionSelectionConfig()
    now_dt = now or datetime.now(IST)
    side = str(setup.side or "").upper()
    stage = str(setup.stage or "").lower()

    if stage not in (OPTION_STAGE_ARMED, OPTION_STAGE_TRIGGER):
        return _plan_from_setup(
            setup,
            status=OPTION_STATUS_NOT_APPLICABLE,
            reason_code="invalid_stage",
            reason=f"unsupported setup stage: {setup.stage or '(empty)'}",
            now=now_dt,
        )
    if not setup.active:
        return _plan_from_setup(
            setup,
            status=OPTION_STATUS_NOT_APPLICABLE,
            reason_code="setup_not_active",
            reason="setup is no longer active",
            now=now_dt,
        )
    if gate is None:
        return _plan_from_setup(
            setup,
            status=OPTION_STATUS_NOT_APPLICABLE,
            reason_code="gate_missing",
            reason="no Phase-3 OI gate for this setup",
            now=now_dt,
        )
    gate_mode = str(getattr(gate, "mode", "") or "")
    if gate_mode == OI_MODE_OFF:
        return _plan_from_setup(
            setup,
            status=OPTION_STATUS_NOT_APPLICABLE,
            reason_code="gate_off",
            reason="Phase-3 OI gate is off; no live confirmation",
            gate=gate,
            now=now_dt,
        )
    if not bool(getattr(gate, "available", False)):
        return _plan_from_setup(
            setup,
            status=OPTION_STATUS_UNAVAILABLE,
            reason_code="gate_unknown",
            reason="Phase-3 OI gate is unavailable",
            gate=gate,
            now=now_dt,
        )
    if not bool(getattr(gate, "passed", False)):
        return _plan_from_setup(
            setup,
            status=OPTION_STATUS_NOT_APPLICABLE,
            reason_code="oi_blocked",
            reason="Phase-3 OI has not passed",
            gate=gate,
            now=now_dt,
        )
    if not _source_is_live(setup.gate_source):
        return _plan_from_setup(
            setup,
            status=OPTION_STATUS_UNAVAILABLE,
            reason_code="gate_not_live",
            reason=(
                f"{setup.gate_source or 'unknown'} OI gate cannot confirm "
                "a live option plan"
            ),
            gate=gate,
            now=now_dt,
        )

    selection = select_option_contract(
        snapshot,
        side,
        selection_cfg,
        now=now_dt,
        expiry=(snapshot.expiry if snapshot is not None else None),
    )
    if selection.selected is None:
        return _plan_from_setup(
            setup,
            status=selection.status,
            reason_code=selection.reason_code,
            reason=selection.reason,
            selection=selection,
            gate=gate,
            spot=(snapshot.spot if snapshot is not None else None),
            now=now_dt,
        )

    risk = _finite_or_none(getattr(strategy, "stop_pts", None))
    rr = _finite_or_none(getattr(strategy, "rr_target", None))
    if risk is None or risk <= 0.0 or rr is None or rr <= 0.0:
        return _plan_from_setup(
            setup,
            status=OPTION_STATUS_UNAVAILABLE,
            reason_code="invalid_risk_plan",
            reason=(
                f"strategy risk/reward unusable: stop_pts={risk} rr_target={rr}"
            ),
            selection=selection,
            gate=gate,
            now=now_dt,
        )
    reward = risk * rr

    candidate = selection.selected
    quote = candidate.quote
    spot = _finite_or_none(snapshot.spot if snapshot is not None else None)
    ask = _finite_or_none(quote.ask)
    delta_abs = candidate.delta_abs
    delta_signed = _finite_or_none(quote.delta_signed)
    if spot is None or ask is None or delta_signed is None:
        return _plan_from_setup(
            setup,
            status=OPTION_STATUS_UNAVAILABLE,
            reason_code="invalid_quote",
            reason="selected contract lost its quote or delta",
            selection=selection,
            gate=gate,
            now=now_dt,
        )

    trigger = _finite_or_none(setup.trigger)
    if stage == OPTION_STAGE_ARMED:
        if trigger is None:
            return _plan_from_setup(
                setup,
                status=OPTION_STATUS_UNAVAILABLE,
                reason_code="trigger_unavailable",
                reason="pending ARMED setup has no trigger price",
                selection=selection,
                gate=gate,
                now=now_dt,
            )
        if (side == CE and not trigger > spot) or (side == PE and not trigger < spot):
            return _plan_from_setup(
                setup,
                status=OPTION_STATUS_UNAVAILABLE,
                reason_code="trigger_not_ahead",
                reason=(
                    f"NIFTY {spot:.2f} is not still before the "
                    f"{side} trigger {trigger:.2f}"
                ),
                selection=selection,
                gate=gate,
                now=now_dt,
            )
        # Signed delta keeps the projection direction correct for both sides:
        # a CE premium rises with the index, a PE premium rises against it.
        entry_raw = ask + delta_signed * (trigger - spot)
        entry_basis = OPTION_ENTRY_BASIS_PROJECTED
    else:
        entry_raw = ask
        entry_basis = OPTION_ENTRY_BASIS_OBSERVED

    tick = candidate.tick_size
    entry = round_to_tick(entry_raw, tick)
    sl_raw = entry - risk * delta_abs
    tp_raw = entry + reward * delta_abs
    sl = round_to_tick(sl_raw, tick)
    tp = round_to_tick(tp_raw, tick)

    if not (
        math.isfinite(entry)
        and math.isfinite(sl)
        and math.isfinite(tp)
        and 0.0 < sl < entry < tp
    ):
        return _plan_from_setup(
            setup,
            status=OPTION_STATUS_UNAVAILABLE,
            reason_code="invalid_levels",
            reason=(
                "tick-rounded levels are not ordered "
                f"(SL {sl:g} < entry {entry:g} < TP {tp:g} required)"
            ),
            selection=selection,
            gate=gate,
            now=now_dt,
        )

    fetched_at = _aware(quote.fetched_at or (snapshot.fetched_at if snapshot else None), now_dt)
    quote_age = None
    if fetched_at is not None:
        quote_age = (now_dt - fetched_at).total_seconds()

    return OptionTradePlan(
        status=OPTION_STATUS_SELECTED,
        reason_code="selected",
        reason=(
            f"{side} {quote.strike:g} {quote.option_type} "
            f"{'estimated' if stage == OPTION_STAGE_ARMED else 'reference'} entry "
            f"{entry:.2f}"
        ),
        setup_id=setup.setup_id,
        session=setup.session,
        variant=setup.variant,
        side=side,
        stage=stage,
        instrument_key=quote.instrument_key,
        trading_symbol=quote.trading_symbol,
        expiry=str(quote.expiry or selection.expiry),
        strike=quote.strike,
        option_type=quote.option_type,
        tick_size=tick,
        tick_size_source=candidate.tick_size_source,
        entry=entry,
        sl=sl,
        tp=tp,
        entry_raw=entry_raw,
        sl_raw=sl_raw,
        tp_raw=tp_raw,
        risk_points=risk,
        reward_points=reward,
        baseline_rr=reward / risk,
        rounded_rr=(tp - entry) / (entry - sl),
        entry_basis=entry_basis,
        estimated=True,
        delta_signed=delta_signed,
        delta_abs=delta_abs,
        intrinsic=candidate.intrinsic,
        extrinsic=candidate.extrinsic,
        extrinsic_ratio=candidate.extrinsic_ratio,
        spread=quote.spread,
        score=candidate.score,
        bid=_finite_or_none(quote.bid),
        ask=ask,
        midpoint=candidate.midpoint,
        ltp=_finite_or_none(quote.ltp),
        bid_qty=_finite_or_none(quote.bid_qty),
        ask_qty=_finite_or_none(quote.ask_qty),
        underlying_spot_at_quote=spot,
        underlying_trigger=trigger,
        underlying_chart_stop=_finite_or_none(setup.chart_stop),
        underlying_chart_target=_finite_or_none(setup.chart_target),
        oi_reference_strike=_finite_or_none(setup.oi_reference_strike),
        gate_mode=gate_mode,
        gate_snapshot_id=setup.gate_snapshot_id,
        quote_snapshot_id=str(
            (snapshot.snapshot_id if snapshot is not None else "")
            or f"{selection.expiry}|{_iso_opt(fetched_at) or 'unknown'}|{quote.source}"
        ),
        quote_fetched_at=_iso_opt(fetched_at),
        exchange_quote_at=_iso_opt(quote.quote_at or (snapshot.quote_at if snapshot else None)),
        quote_age_s=quote_age,
        observed_at=_iso_opt(now_dt),
        trigger_displacement=(spot - trigger) if trigger is not None else None,
        source=quote.source,
        rejection_counts=dict(selection.rejection_counts),
        config_version=selection.config_version,
    )


def option_snapshot_from_chain(
    chain: Any,
    side: str | Sequence[str] | None = None,
    *,
    session_date: date | None = None,
    snapshot_id: str = "",
) -> OptionSnapshot:
    """Wrap an :class:`nifty_oi.OptionChain` as a strategy quote snapshot.

    The adapter owns payload normalisation; this helper only converts its
    records into the strategy's frozen types. Imported lazily so the pure
    strategy module keeps no module-level dependency on the network layer.
    """
    from nifty_oi import iter_quote_records

    sides: list[str] = []
    if side is None:
        sides = [CE, PE]
    elif isinstance(side, str):
        sides = [side]
    else:
        sides = [str(item) for item in side]
    records: list[dict] = []
    for item in sides:
        records.extend(iter_quote_records(chain, item))
    return OptionSnapshot(
        expiry=str(getattr(chain, "expiry", "") or ""),
        spot=_option_nan(getattr(chain, "spot", None)),
        quotes=tuple(OptionQuote.from_record(record) for record in records),
        spot_is_genuine=bool(getattr(chain, "spot_is_genuine", True)),
        fetched_at=getattr(chain, "fetched_at", None),
        quote_at=getattr(chain, "quote_at", None),
        source=str(getattr(chain, "source", "upstox_option_chain") or "upstox_option_chain"),
        tick_size=_finite_or_none(getattr(chain, "tick_size", None)),
        session_date=session_date,
        snapshot_id=snapshot_id,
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
        # TestCase#17 (7d45d13a8b0d): a wick touch is not a CE breakout.
        # TestCase#18 (e15e4f2c695a): a crossing wick is not enough either;
        # the candle must close strictly beyond the level (+ brk_buf).
        if (
            prev_close <= level + float(cfg.brk_buf)
            and close > level + float(cfg.brk_buf)
            and (close - level) <= float(cfg.max_break_dist)
        ):
            # TestCase#12 (ce_two_levels): when one candle closes beyond
            # several eligible levels, the highest (latest) one owns the setup.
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
        # TestCase#20 (b6990bcbb2c0): a wick touch is not a PE breakout.
        # TestCase#21 (213d1743acb5): a crossing wick is not enough either;
        # the candle must close strictly below the level (- brk_buf).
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


def _gap_progress(
    side: str,
    level: float,
    entry: float,
    prices: Sequence[float],
) -> tuple[float | None, float | None]:
    """#ManualReview 2026-12-13 · fraction of the level-to-level gap used by the entry.

    Phase 1 gives the broken level and the next level in the trade direction
    (CE: nearest level above the broken level; PE: nearest below). ``progress``
    is how much of that gap the trigger entry has already covered, so 0.75
    means "three quarters of the way to the next level". Returns
    ``(next_level, progress)``; ``(None, None)`` when the ladder has no next
    level in that direction — the rule cannot judge and must not block.
    """
    if str(side).upper() == CE:
        above = [float(price) for price in prices if float(price) > float(level)]
        if not above:
            return None, None
        next_level = min(above)
        gap = next_level - float(level)
        if gap <= 0:
            return next_level, None
        return next_level, (float(entry) - float(level)) / gap
    below = [float(price) for price in prices if float(price) < float(level)]
    if not below:
        return None, None
    next_level = max(below)
    gap = float(level) - next_level
    if gap <= 0:
        return next_level, None
    return next_level, (float(level) - float(entry)) / gap


def _gap_progress_refused(config: Nifty3PConfig, progress: float | None) -> bool:
    """#ManualReview 2026-12-13 · True when the 75% gap-progress rule refuses.

    ``Nifty3PConfig.gap_progress_rule`` turns the check off (legacy replays and
    saved Lab settings keep their old behaviour that way); a missing next level
    never refuses.
    """
    if progress is None or not bool(config.gap_progress_rule):
        return False
    return float(progress) >= float(config.gap_progress_max)


def _re_anchor_level(
    side: str,
    previous_close: float,
    close: float,
    entry: float,
    prices: Sequence[float],
    *,
    exclude: float | None = None,
) -> float | None:
    """#ManualReview 2026-12-13 · design-A re-anchor level for a refused trigger.

    The refused bar already broke a new Phase-1 level when its previous close
    was on the old side and its close is on the new side — the same condition
    :func:`_find_break_up` / :func:`_find_break_down` use. The highest such
    level (PE: lowest) that still sits on the entry side of the refused entry
    becomes the new broken level, and the refused bar becomes its breakout bar,
    so the next pullback can arm a valid setup on it. ``exclude`` drops the
    level that was just refused. Returns ``None`` when the bar broke no new
    level (the setup then simply ends).

    Kept on the entry side of the refused entry: the review's design A describes
    re-anchoring to the next level *below* the refused entry price (PE mirrored),
    not to a level the move has already left far behind.
    """
    best: float | None = None
    for price in prices:
        price = float(price)
        if exclude is not None and abs(price - float(exclude)) < 1e-9:
            continue
        if str(side).upper() == CE:
            fresh = float(previous_close) <= price < float(close) and price < float(entry)
            better = best is None or price > best
        else:
            fresh = float(previous_close) >= price > float(close) and price > float(entry)
            better = best is None or price < best
        if fresh and better:
            best = price
    return best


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
            trigger_level = ce_pb_high + float(cfg.trig_buf)
            wick_break = bar_high > trigger_level
            # TestCase#1 (ce_clean): a valid CE sequence produces a call.
            # TestCase#3 (ce_wick): a crossing wick triggers without a close wait.
            # TestCase#10 (ce_exact_buffer): no +1 trigger buffer is required.
            # TestCase#15 (6b828d493ecb): enter at the pullback-high crossing;
            # reviewed 2026-12-09 with the fixed stop/target from cfg.stop_pts.
            trig = wick_break
            entry = trigger_level
            if cfg.require_green_trig:
                trig = trig and bar_close > bar_open
            if not trig and wick_break and session_ok and cfg.enable_ce:
                # The wick is a valid trigger now, so only the optional
                # candle-colour filter can reject it on this bar.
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
                risk = float(cfg.stop_pts)
                stop = entry - risk
                # #ManualReview 2026-12-13 · 75% gap-progress rule + design-A
                # re-anchor. Refuse the trigger when the entry has already used
                # >= 75% of the broken level -> next Phase-1 level gap: that is
                # where the replay's losing tail starts (75-100% n=11 -6.00R,
                # >100% n=6 -1.00R) while the 50-75% zone is still profitable
                # (n=43 +12.52R). Design A then re-anchors the refused bar to the
                # highest level it freshly closed beyond, so the next pullback
                # can arm a proper setup there (2026-12-11 curated: the 12:55
                # CE at 100.6% of the 25,776.10 -> 25,864.00 gap is refused,
                # arms on 25,864.00 at 13:00 and triggers at 13:05, +1.5R).
                gap_next, gap_progress = _gap_progress(
                    CE, float(ce_level), float(entry), ladder.prices()
                )
                re_anchored = False
                if _gap_progress_refused(cfg, gap_progress):
                    re_anchor = (
                        _re_anchor_level(
                            CE,
                            float(prev_close),
                            float(bar_close),
                            float(entry),
                            ladder.prices(),
                            exclude=float(ce_level),
                        )
                        if cfg.re_anchor_on_refuse
                        else None
                    )
                    refusal = (
                        f"entry {entry:,.2f} covered {gap_progress * 100:.1f}% of the "
                        f"{ce_level:,.2f} -> {gap_next:,.2f} gap "
                        f"(>= {float(cfg.gap_progress_max) * 100:.0f}%)"
                    )
                    if re_anchor is None:
                        ce_event = {
                            "kind": "blocked",
                            "level": _finite_or_none(ce_level),
                            "price": float(entry),
                            "reason": refusal,
                        }
                        ce_state = 0
                        ce_level = ce_pb_high = ce_pb_low = float("nan")
                    else:
                        # The refused bar owns the new level's breakout, so the
                        # normal state-1 pullback scan can arm it on later bars.
                        ce_state = 1
                        ce_level = float(re_anchor)
                        ce_brk_bar = i
                        ce_pb_high = ce_pb_low = float("nan")
                        ce_event = {
                            "kind": "breakout",
                            "level": float(re_anchor),
                            "price": None,
                            "reason": f"{refusal}; re-anchored to {re_anchor:,.2f}",
                        }
                        re_anchored = True
                elif risk >= float(cfg.min_risk_pts):
                    # Phase 3 Lab real-2026-12-11-ce-25776 r1 (38dec2698f5045fa) · #P3TestCase1 · review verdict: change_requested —
                    # the 13:00 IST entry gate reads the strike nearest the
                    # Phase-2 entry (25,864.55 -> 25,850), not the broken
                    # level's strike (25,776.10 -> 25,800); 25,850 had no
                    # captured OI row, so that run blocks on the missing row.
                    # Phase 3 Lab synthetic-ce-25800-vs-25850 r1 (6457e256f5174157) · #P3TestCase2 · review verdict: change_requested —
                    # the same 13:00 IST entry anchor passes on the practice
                    # ladder — 25,850 shows +16.00L >= 12.00L — while the
                    # captured broken-level strike 25,800 (+11.00L < 12.00L)
                    # stays historical evidence only.
                    # Phase 3 Lab not-reached-2026-12-11-ce-25776 r1 (8c8f925fb71548db) · #P3TestCase3 · review verdict: correct —
                    # Phase 3 is only evaluated after the Phase-2 trigger above;
                    # the 12:25 breakout above 25,776.10 never produced a
                    # qualifying pullback and trigger, so this gate is never
                    # reached and the Lab records NOT_REACHED with no gate OI.
                    oi = evaluate_oi_gate(CE, entry, cfg, oi_rows)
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
                if not re_anchored:
                    ce_state = 0
                    ce_level = ce_pb_high = ce_pb_low = float("nan")
                ce_fired = True

        # ── PE trigger ────────────────────────────────────────────────────
        pe_in_trig_window = (
            int(cfg.max_wait_trig) <= 0
            or (i - pe_pb_bar) <= int(cfg.max_wait_trig)
        )
        if pe_state == 2 and i > pe_pb_bar and pe_in_trig_window:
            trigger_level = pe_pb_low - float(cfg.trig_buf)
            wick_break = bar_low < trigger_level
            # TestCase#2 (pe_clean): a valid PE sequence produces a call.
            # TestCase#4 (pe_wick): a crossing wick triggers without a close wait.
            # TestCase#16 (b4ac290657d9): enter at the pullback-low crossing,
            # without a -1 buffer; reviewed 2026-12-09 with fixed stop/target.
            # TestCase#26 (0c4ed35e0d82): a wick that only equals the
            # pullback low is not a trigger; the wick must move strictly below it.
            trig = wick_break
            entry = trigger_level
            if cfg.require_red_trig:
                trig = trig and bar_close < bar_open
            if not trig and wick_break and session_ok and cfg.enable_pe:
                # The wick is a valid trigger now, so only the optional
                # candle-colour filter can reject it on this bar.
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
                risk = float(cfg.stop_pts)
                stop = entry + risk
                # #ManualReview 2026-12-13 · 75% gap-progress rule + design-A
                # re-anchor, PE mirror of the CE block above: refuse when the
                # entry has already covered >= 75% of the broken level -> next
                # lower Phase-1 level gap, then re-anchor the refused bar to the
                # lowest level it freshly closed below so the next pullback can
                # arm a proper setup there.
                gap_next, gap_progress = _gap_progress(
                    PE, float(pe_level), float(entry), ladder.prices()
                )
                re_anchored = False
                if _gap_progress_refused(cfg, gap_progress):
                    re_anchor = (
                        _re_anchor_level(
                            PE,
                            float(prev_close),
                            float(bar_close),
                            float(entry),
                            ladder.prices(),
                            exclude=float(pe_level),
                        )
                        if cfg.re_anchor_on_refuse
                        else None
                    )
                    refusal = (
                        f"entry {entry:,.2f} covered {gap_progress * 100:.1f}% of the "
                        f"{pe_level:,.2f} -> {gap_next:,.2f} gap "
                        f"(>= {float(cfg.gap_progress_max) * 100:.0f}%)"
                    )
                    if re_anchor is None:
                        pe_event = {
                            "kind": "blocked",
                            "level": _finite_or_none(pe_level),
                            "price": float(entry),
                            "reason": refusal,
                        }
                        pe_state = 0
                        pe_level = pe_pb_high = pe_pb_low = float("nan")
                    else:
                        # The refused bar owns the new level's breakdown, so the
                        # normal state-1 pullback scan can arm it on later bars.
                        pe_state = 1
                        pe_level = float(re_anchor)
                        pe_brk_bar = i
                        pe_pb_high = pe_pb_low = float("nan")
                        pe_event = {
                            "kind": "breakout",
                            "level": float(re_anchor),
                            "price": None,
                            "reason": f"{refusal}; re-anchored to {re_anchor:,.2f}",
                        }
                        re_anchored = True
                elif risk >= float(cfg.min_risk_pts):
                    # Phase 3 Lab real-2026-12-11-ce-25776 r1 (38dec2698f5045fa) · #P3TestCase1 · review verdict: change_requested —
                    # PE mirror of the reviewed CE rule: the entry gate reads
                    # the strike nearest the Phase-2 entry, not the broken
                    # level's strike (reviewed CE strike was 25,850 vs 25,800
                    # at 13:00 IST).
                    # Phase 3 Lab synthetic-ce-25800-vs-25850 r1 (6457e256f5174157) · #P3TestCase2 · review verdict: change_requested —
                    # PE mirror of the confirmed entry anchor: 25,850 passes at
                    # +16.00L >= 12.00L, not the captured broken level's 25,800
                    # (+11.00L < 12.00L) at the 13:00 IST decision.
                    oi = evaluate_oi_gate(PE, entry, cfg, oi_rows)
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
                if not re_anchored:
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
                # TestCase#8 (ce_expiry): reviewer confirmed the breakout
                # expires after the configured max_wait_pb pullback wait (no call).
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
                # TestCase#5 (pe_reclaim): CE mirror, revised 2026-12-11 —
                # the wick may retrace any depth, but the candle must not close
                # below the broken level.
                elif (
                    bar_close < bar_open
                    and bar_close >= ce_level
                ):
                    # TestCase#6 (ce_retest): a tight retest distance is
                    # not required; a shallow red pullback above the level arms
                    # TestCase#23 (0a25640921e6): an exact level touch arms too.
                    ce_state = 2
                    ce_pb_high = bar_high
                    ce_pb_low = bar_low
                    ce_pb_bar = i
                    ce_event = {
                        "kind": "armed",
                        "level": _finite_or_none(ce_level),
                        "price": float(bar_high),
                    }
                # TestCase#9 (ce_invalidated): revised 2026-12-11 — a close
                # through the level invalidates CE at that candle; a wick may
                # pierce the level but the close may not.
                elif bar_close < ce_level:
                    ce_event = {
                        "kind": "invalidated",
                        "level": _finite_or_none(ce_level),
                        "price": _finite_or_none(bar_close),
                        "reason": f"close {bar_close:,.2f} below level {ce_level:,.2f}",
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
                # TestCase#5 (pe_reclaim): the level must also hold after arming.
                # TestCase#9 (ce_invalidated): the pullback-extreme buffer
                # cannot allow a close through the broken level.
                elif bar_close < ce_level:
                    invalid_reason = (
                        f"close {bar_close:,.2f} below level "
                        f"{ce_level:,.2f}"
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
                # TestCase#7 (ce_rearm): a second lower-high red pullback
                # trails the trigger line down to its high and keeps the same
                # breakout setup.
                # TestCase#5 (pe_reclaim): the CE re-arm must still close at
                # or above the level.
                elif (
                    bar_close < bar_open
                    and bar_high <= ce_pb_high
                    and bar_close >= ce_level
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
                # TestCase#5 (pe_reclaim): revised 2026-12-11 — a green
                # pullback may wick above the broken level as far as it
                # likes, but a close above the level invalidates the idea —
                # there is no 50-point reclaim tolerance.
                elif (
                    bar_close > bar_open
                    and bar_close <= pe_level
                ):
                    # TestCase#6 (ce_retest): PE mirror — a shallow green
                    # pullback below the level arms without a tight retest.
                    pe_state = 2
                    pe_pb_high = bar_high
                    pe_pb_low = bar_low
                    pe_pb_bar = i
                    pe_event = {
                        "kind": "armed",
                        "level": _finite_or_none(pe_level),
                        "price": float(bar_low),
                    }
                # TestCase#9 (ce_invalidated): PE mirror, revised 2026-12-11 —
                # a close through the level invalidates the idea at that candle;
                # the wick may pierce the level.
                elif bar_close > pe_level:
                    pe_event = {
                        "kind": "invalidated",
                        "level": _finite_or_none(pe_level),
                        "price": _finite_or_none(bar_close),
                        "reason": f"close {bar_close:,.2f} above level {pe_level:,.2f}",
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
                # TestCase#5 (pe_reclaim): PE must hold the level after arming.
                # TestCase#9 (ce_invalidated): a close above the level invalidates
                # an armed PE setup with no reclaim allowance.
                elif bar_close > pe_level:
                    invalid_reason = (
                        f"close {bar_close:,.2f} above level "
                        f"{pe_level:,.2f}"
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
                # TestCase#5 (pe_reclaim): revised 2026-12-11 — the re-arm
                # keeps the close rule; the higher-low pullback must still close
                # at or below the broken level.
                elif (
                    bar_close > bar_open
                    and bar_low >= pe_pb_low
                    and bar_close <= pe_level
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
    "round_to_tick",
    "OptionQuote",
    "OptionSnapshot",
    "OptionSelectionConfig",
    "OptionCandidate",
    "OptionSelectionResult",
    "OptionSetup",
    "OptionTradePlan",
    "select_option_contract",
    "build_option_trade_plan",
    "option_snapshot_from_chain",
    "OPTION_STATUS_SELECTED",
    "OPTION_STATUS_UNAVAILABLE",
    "OPTION_STATUS_NOT_APPLICABLE",
    "OPTION_STAGE_ARMED",
    "OPTION_STAGE_TRIGGER",
    "OPTION_ENTRY_BASIS_PROJECTED",
    "OPTION_ENTRY_BASIS_OBSERVED",
    "OPTION_SELECTION_VERSION",
    "OPTION_PLAN_VERSION",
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
