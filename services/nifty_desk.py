"""Nifty Live Desk service — pure, JSON-safe payload builders.

This module ports the computation of the legacy page module into a headless
service. It imports no web framework and no UI library: every public function
returns plain dictionaries that survive ``json.dumps(..., allow_nan=False)``.

Three layers are reused unchanged:

* :mod:`nifty_three_phase` — Phase-1 level ladder, Phase-2 CE/PE state
  machine, paper trade simulation.
* :mod:`nifty_oi` — option-chain parsing, ATM / step / max-pain helpers.
* :mod:`nifty_scenarios` — Black-Scholes premiums, ATM IV and the synthetic
  path generator used when no candle cache exists.

Live data is read from Upstox when a token is present and the market is open
(or ``force`` is requested). Any network / token / cache failure degrades to
the local 5-minute cache and a clearly-labelled synthetic OI surface instead
of raising. Successful intraday fetches are appended to the local CSV cache
(closed bars only) so a restart keeps the current session.
"""
from __future__ import annotations

import hashlib
import logging
import math
import threading
import time
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd

from config import DATA_DIR, IST, token_status
from data_loader import fetch_intraday, save_intraday_cache
from nifty_oi import (
    NIFTY50_INSTRUMENT,
    OptionChain,
    at_money_strike,
    contract_tick_map,
    fetch_expiries,
    fetch_option_chain,
    fetch_option_contracts,
    infer_strike_step,
    nearest_expiry,
)
from nifty_scenarios import (
    ScenarioSpec,
    atm_iv_from_chain,
    black_scholes_price,
    generate_synthetic_path,
)
from nifty_three_phase import (
    CE,
    PE,
    OI_MODE_LADDER,
    OI_MODE_OFF,
    OPTION_STAGE_ARMED,
    OPTION_STAGE_TRIGGER,
    Ladder,
    LadderBuilder,
    Nifty3PConfig,
    OIRow,
    OptionSelectionConfig,
    OptionSetup,
    PhaseState,
    Signal,
    Trade,
    build_option_trade_plan,
    evaluate_oi_gate,
    option_snapshot_from_chain,
    prepare_candles,
    simulate_patterns,
    simulate_trade_outcomes,
)
from services import nifty_levels, nifty_option_archive, nifty_historical_oi
from services.nifty_trace import (
    build_setup_traces,
    empty_trace_payload,
    merge_live_traces,
    trace_counts,
)
from services.store import load_settings

# ─────────────────────────────────────────────────────────────────────────────
# Constants
# ─────────────────────────────────────────────────────────────────────────────

NIFTY50_SYMBOL = "NIFTY50"
NIFTY50_UNIT = "minutes"
NIFTY50_INTERVAL = 5
CACHE_5M_FILE = DATA_DIR / f"{NIFTY50_SYMBOL}_{NIFTY50_UNIT}{NIFTY50_INTERVAL}.csv"
VIX_DAILY_FILE = DATA_DIR / "INDIAVIX_days1.csv"

UP = "#22c55e"
DOWN = "#ef4444"
AMBER = "#f59e0b"
BLUE = "#38bdf8"
PURPLE = "#a78bfa"
MANUAL = "#f472b6"

TRACK_AUTO = "auto"
TRACK_CURATED = "curated"
TRACK_ORDER = (TRACK_AUTO, TRACK_CURATED)
TRACK_LABELS = {TRACK_AUTO: "Auto", TRACK_CURATED: "Curated"}
TRACK_SHORT = {TRACK_AUTO: "A", TRACK_CURATED: "C"}

DEFAULT_OI_THRESHOLD = 7.0
DEFAULT_OI_BAND = 100.0

DEFAULT_LIVE_OI_THRESHOLD = 12.0
LIVE_OI_THRESHOLD_OPTIONS = (12.0, 15.0)

MAX_EVENTS = 80
MAX_SESSIONS = 60
# Rebuilt replay payloads are reused for half an hour; reload_caches() (Refresh
# now / a level edit) clears them immediately, and the frame signature keeps a
# corrected candle from serving a stale run.
_REPLAY_CACHE_TTL = 1800.0
# 8 sessions of 5-minute bars (75 bars each) plus headroom, so the 4D/8D
# range pills have real data to show instead of repeating the last 2 sessions.
MAX_CHART_BARS = 640
CHAIN_STRIKES_EACH_SIDE = 6
SYNTHETIC_STRIKES_EACH_SIDE = 8

_CHAIN_ERROR_RETRY_SECONDS = 120.0
_EXPIRY_ERROR_RETRY_SECONDS = 120.0
_LIVE_OI_MAX_AGE_SECONDS = 600.0
_LIVE_CANDLE_MAX_AGE_SECONDS = 900.0
_INTRADAY_ERROR_RETRY_SECONDS = 120.0

_SYNTHETIC_DAYS = 5
_SYNTHETIC_SEED = 11
_SYNTHETIC_START_PRICE = 25_000.0

# Public replay scenario id → (label, internal synthetic-OI key)
_SCENARIOS: tuple[tuple[str, str, str], ...] = (
    ("mixed", "Mixed", "mixed"),
    ("put_buildup", "Put buildup", "put_buildup"),
    ("call_buildup", "Call buildup", "call_buildup"),
    ("unwind", "Unwind", "unwind"),
    ("expiry_pin", "Expiry pin", "pin"),
    ("shock", "Shock", "shock"),
)
_SCENARIO_INTERNAL = {key: internal for key, _label, internal in _SCENARIOS}
_SCENARIO_LABEL = {key: label for key, label, _internal in _SCENARIOS}

# Public character id → label
_CHARACTERS: tuple[tuple[str, str], ...] = (
    ("all", "All sessions"),
    ("trend_up", "Trend up"),
    ("trend_down", "Trend down"),
    ("range", "Range"),
    ("gap_up", "Gap up"),
    ("gap_down", "Gap down"),
    ("high_vol", "High volatility"),
)
_CHARACTER_LABEL = dict(_CHARACTERS)

_CHARACTER_ALIASES = {
    "all": "all",
    "any": "all",
    "trend_up": "trend_up",
    "trend up": "trend_up",
    "trend_down": "trend_down",
    "trend down": "trend_down",
    "range": "range",
    "gap_up": "gap_up",
    "gap up": "gap_up",
    "gap_down": "gap_down",
    "gap down": "gap_down",
    "high_vol": "high_vol",
    "high volatility": "high_vol",
    "high_volatility": "high_vol",
}

# ─────────────────────────────────────────────────────────────────────────────
# Module-level caches (cleared by reload_caches)
# ─────────────────────────────────────────────────────────────────────────────

_LOG = logging.getLogger(__name__)

_CACHE_LOCK = threading.RLock()

_FRAME_CACHE: dict[str, tuple[tuple, pd.DataFrame]] = {}
_PATTERN_CACHE: dict[Any, tuple[Any, float]] = {}
_REPLAY_CACHE: dict[str, dict] = {}
_SESSION_META_CACHE: dict[Any, list[dict]] = {}
_SYNTHETIC_FRAME_CACHE: dict[str, pd.DataFrame] = {}
_LADDER_CACHE: dict[Any, Ladder] = {}

# Last successful intraday fetch for the live desk. Keeping it in memory lets
# the desk show the current session after market close (and after a restart)
# instead of falling back to the last row of the CSV cache. ``fetched_at`` is
# the age of the candles; ``attempt_at``/``attempt_failed`` form the negative
# cache that stops every poll re-hitting Upstox while a fetch is failing.
_INTRADAY_STATE: dict[str, Any] = {
    "date": None,
    "frame": None,
    "fetched_at": None,
    "attempt_at": None,
    "attempt_failed": False,
}

_EXPIRY_CACHE: list[str] = []
_EXPIRY_ERROR_AT: datetime | None = None

# Contract tick metadata per expiry (premium-price units). Fetched once per
# process because expiries and tick sizes do not change intraday.
_CHAIN_TICK_CACHE: dict[str, float | None] = {}

_CHAIN_STATE: dict[str, Any] = {
    "chain": None,
    "prev_oi": {},
    "tick": {},
    "expiry": None,
    "error": "",
    "error_at": None,
}


# ─────────────────────────────────────────────────────────────────────────────
# Small helpers
# ─────────────────────────────────────────────────────────────────────────────


def _finite(value: Any, default: float | None = None) -> float | None:
    """Coerce to a finite float, or return ``default``."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _round_or_none(value: Any, digits: int = 2) -> float | None:
    number = _finite(value)
    return None if number is None else round(number, digits)


def _normalise_live_oi_threshold(value: Any) -> float:
    """Return one of the live-desk OI thresholds (default 12L)."""
    number = _finite(value)
    if number is None or number not in LIVE_OI_THRESHOLD_OPTIONS:
        return DEFAULT_LIVE_OI_THRESHOLD
    return float(number)


def _iso(value: Any) -> str | None:
    """ISO string for a date/datetime, or None."""
    if value is None:
        return None
    try:
        if isinstance(value, pd.Timestamp):
            if pd.isna(value):
                return None
            value = value.to_pydatetime()
        if isinstance(value, datetime):
            if value.tzinfo is not None:
                value = value.astimezone(IST)
            return value.isoformat()
        if isinstance(value, date):
            return value.isoformat()
    except Exception:  # noqa: BLE001 - serialisation must never fail
        pass
    return str(value)


def _json_safe(value: Any) -> Any:
    """Recursively convert pandas/numpy/datetime/NaN values into JSON types."""
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return value
    if isinstance(value, (pd.Timestamp, datetime)):
        return _iso(value)
    if isinstance(value, date):
        return value.isoformat()
    try:
        if isinstance(value, np.generic):
            return _json_safe(value.item())
    except Exception:  # noqa: BLE001
        pass
    if isinstance(value, np.ndarray):
        return [_json_safe(item) for item in value.tolist()]
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(item) for item in value]
    if isinstance(value, pd.DataFrame):
        return [_json_safe(row) for row in value.to_dict(orient="records")]
    if isinstance(value, pd.Series):
        return [_json_safe(item) for item in value.tolist()]
    try:
        if hasattr(value, "item"):
            return _json_safe(value.item())
    except Exception:  # noqa: BLE001
        pass
    return str(value)


def _cache_put(cache: dict, key: Any, value: Any, limit: int = 8) -> None:
    cache[key] = value
    while len(cache) > int(limit):
        cache.pop(next(iter(cache)))


def _market_open(now: datetime | None = None) -> bool:
    """NSE session clock: Mon-Fri 09:15-15:30 IST."""
    now = now or datetime.now(IST)
    if now.weekday() >= 5:
        return False
    return (
        now.replace(hour=9, minute=15, second=0, microsecond=0)
        <= now
        <= now.replace(hour=15, minute=30, second=0, microsecond=0)
    )


def _empty_frame() -> pd.DataFrame:
    return prepare_candles(pd.DataFrame())


def _epoch(ts: Any) -> int:
    """IST wall-clock epoch seconds (the charting convention used before)."""
    value = pd.Timestamp(ts)
    offset = value.utcoffset().total_seconds() if value.utcoffset() else 0.0
    return int(value.timestamp() + offset)


def _frame_signature(frame: pd.DataFrame | None) -> tuple:
    if frame is None or len(frame) == 0:
        return ("empty",)
    # Upstox may revise a bar without changing its timestamp or the number of
    # rows. Include OHLCV content so cached phases and ladders cannot survive
    # a corrected candle.
    columns = [key for key in ("timestamp", "open", "high", "low", "close", "volume") if key in frame]
    row_hashes = pd.util.hash_pandas_object(frame[columns], index=False).to_numpy()
    content_hash = hashlib.blake2b(row_hashes.tobytes(), digest_size=16).hexdigest()
    return (
        str(frame["timestamp"].iloc[0]),
        str(frame["timestamp"].iloc[-1]),
        int(len(frame)),
        content_hash,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Phase-1 tracks
# ─────────────────────────────────────────────────────────────────────────────


def _normalise_tracks(value: Any = None) -> list[str]:
    """Enabled Phase-1 tracks; read from settings when not supplied."""
    if value is None:
        value = load_settings().get("nifty_level_tracks")
    return nifty_levels.normalise_tracks(value)


def _empty_levels_state() -> dict:
    return {
        "session": None,
        "revision": 0,
        "seeded": False,
        "seeded_at": None,
        "spot": None,
        # Additive: set when the level store could not be read; the desk keeps
        # serving the auto track instead of blanking the whole payload.
        "note": None,
        "auto": {"count": 0, "items": []},
        "curated": {
            "count": 0,
            "items": [],
            "removed": [],
            "seeded": False,
        },
        "counts": {
            "auto": 0,
            "curated": 0,
            "manual": 0,
            "locked": 0,
            "edited": 0,
            "removed": 0,
        },
    }


def _auto_ladder_for(frame: pd.DataFrame | None, session_date: date | None) -> Ladder | None:
    """Build (and cache) the Auto ladder at a session's first bar.

    This mirrors what ``simulate_patterns`` builds on the date change, so the
    curated store can seed from the exact ladder the Auto track uses.
    """
    if frame is None or frame.empty or session_date is None:
        return None
    key = (_frame_signature(frame), str(session_date))
    with _CACHE_LOCK:
        hit = _LADDER_CACHE.get(key)
        if hit is not None:
            return hit
    positions = np.flatnonzero(
        (frame["timestamp"].dt.date == session_date).to_numpy()
    )
    if not len(positions):
        return None
    cfg = Nifty3PConfig(oi_mode=OI_MODE_OFF)
    builder = LadderBuilder(frame, cfg)
    ladder = builder.build(int(positions[0]))
    with _CACHE_LOCK:
        _cache_put(_LADDER_CACHE, key, ladder, limit=8)
    return ladder


# ─────────────────────────────────────────────────────────────────────────────
# Local candle cache
# ─────────────────────────────────────────────────────────────────────────────


def _load_cache_file(path: Path) -> pd.DataFrame:
    """Read one local CSV cache; an empty prepared frame on any failure."""
    if not path.exists():
        return _empty_frame()
    try:
        return prepare_candles(pd.read_csv(path))
    except Exception:  # noqa: BLE001
        _LOG.warning("Could not parse candle cache %s", path, exc_info=True)
        return _empty_frame()


def _file_signature(path: Path) -> tuple:
    try:
        stat = path.stat()
    except OSError:
        return ("missing",)
    return (int(stat.st_mtime_ns), int(stat.st_size))


def _read_cached_frame(path: Path) -> pd.DataFrame:
    # A replaced loader (tests / alternate data sources) always wins over the
    # mtime-keyed cache.
    if _load_cache_file is not _ORIGINAL_LOAD_CACHE_FILE:
        return _load_cache_file(path)
    key = str(path)
    signature = _file_signature(path)
    with _CACHE_LOCK:
        hit = _FRAME_CACHE.get(key)
        if hit is not None and hit[0] == signature:
            return hit[1]
    frame = _load_cache_file(path)
    with _CACHE_LOCK:
        _cache_put(_FRAME_CACHE, key, (signature, frame), limit=12)
    return frame


def _cached_5m() -> pd.DataFrame:
    return _read_cached_frame(CACHE_5M_FILE)


_ORIGINAL_LOAD_CACHE_FILE = _load_cache_file


def _cached_vix_bar() -> tuple[float | None, str | None]:
    """Last India VIX close and its ISO bar date; ``(None, None)`` on failure."""
    try:
        frame = _read_cached_frame(VIX_DAILY_FILE)
    except Exception:  # noqa: BLE001 - VIX is decorative, never fatal
        _LOG.warning("Could not read the India VIX cache", exc_info=True)
        return None, None
    if frame is None or frame.empty:
        return None, None
    try:
        as_of = pd.Timestamp(frame["timestamp"].iloc[-1]).date().isoformat()
    except Exception:  # noqa: BLE001 - a date-less VIX bar is still usable
        as_of = None
    return _finite(frame["close"].iloc[-1]), as_of


def _cached_vix_close() -> float | None:
    return _cached_vix_bar()[0]


def _cached_vix_as_of() -> str | None:
    """ISO date of the cached India VIX bar, so the desk can age it."""
    return _cached_vix_bar()[1]


def _merge_frames(base: pd.DataFrame, extra: pd.DataFrame) -> pd.DataFrame:
    if extra is None or extra.empty:
        return base
    if base is None or base.empty:
        return prepare_candles(extra)
    combined = pd.concat([base, extra], ignore_index=True)
    combined["timestamp"] = pd.to_datetime(combined["timestamp"], errors="coerce")
    # The fresh fetch wins on a duplicate timestamp: ``base`` is concatenated
    # first, so keeping the last row of each timestamp keeps Upstox's revision
    # instead of the cached bar.
    combined = combined.dropna(subset=["timestamp"]).drop_duplicates(
        subset=["timestamp"], keep="last"
    )
    return prepare_candles(combined)


def _live_frame(fetch: bool, *, force: bool = False) -> tuple[pd.DataFrame, str]:
    """Return (candles, source) where source is 'live', 'cache' or 'none'.

    A successful intraday fetch is kept in memory for the process so the desk
    can still show the current session after the market closes. The same bars
    are appended to the local CSV cache (closed bars only) so a restart sees
    the session instead of falling back to stale history. If the desk is
    started after the close, the first poll fetches once instead of falling
    back to the last row of the CSV cache (which may be yesterday's session).

    A failed/empty fetch is negatively cached for
    ``_INTRADAY_ERROR_RETRY_SECONDS`` so a closed market or an outage does not
    re-hit Upstox on every poll; ``force=True`` always bypasses that backoff.
    While backed off, the last in-memory frame may still be yesterday's, so the
    returned source only says ``live`` when that frame is from today (D4).
    """
    try:
        base = _cached_5m()
    except Exception:  # noqa: BLE001 - fall through to an empty frame
        _LOG.warning("Could not load the local 5-minute cache", exc_info=True)
        base = _empty_frame()

    now = datetime.now(IST)
    today = now.date()
    with _CACHE_LOCK:
        state_date = _INTRADAY_STATE.get("date")
        state_frame = _INTRADAY_STATE.get("frame")
        attempt_at = _INTRADAY_STATE.get("attempt_at")
        attempt_failed = bool(_INTRADAY_STATE.get("attempt_failed"))

    need_fetch = (
        bool(fetch) or state_date != today or state_frame is None
    ) and token_status() == "found"
    if (
        need_fetch
        and not force
        and attempt_failed
        and attempt_at is not None
        and (now - attempt_at).total_seconds() < _INTRADAY_ERROR_RETRY_SECONDS
    ):
        need_fetch = False
    intra = None
    intra_source = "live"
    if need_fetch:
        try:
            fetched = fetch_intraday(
                NIFTY50_INSTRUMENT,
                NIFTY50_SYMBOL,
                NIFTY50_UNIT,
                NIFTY50_INTERVAL,
            )
        except Exception:  # noqa: BLE001
            _LOG.warning("Intraday candle fetch failed", exc_info=True)
            fetched = _empty_frame()
        if fetched is not None and not fetched.empty:
            intra = fetched
            with _CACHE_LOCK:
                _INTRADAY_STATE["date"] = today
                _INTRADAY_STATE["frame"] = fetched
                _INTRADAY_STATE["fetched_at"] = now
                _INTRADAY_STATE["attempt_at"] = now
                _INTRADAY_STATE["attempt_failed"] = False
            # Keep the CSV cache in sync with the live session. Closed bars
            # only, so a half-built current candle never enters history; a
            # restart then sees the same candles as the desk did.
            try:
                save_intraday_cache(
                    fetched,
                    NIFTY50_SYMBOL,
                    NIFTY50_UNIT,
                    NIFTY50_INTERVAL,
                )
            except Exception:  # noqa: BLE001 - persistence must not break the desk
                _LOG.warning("Could not persist the intraday cache", exc_info=True)
        else:
            with _CACHE_LOCK:
                _INTRADAY_STATE["attempt_at"] = now
                _INTRADAY_STATE["attempt_failed"] = True
                if _INTRADAY_STATE.get("date") == today:
                    intra = _INTRADAY_STATE.get("frame")
    else:
        intra = state_frame
        if state_date != today:
            # The 120 s fetch backoff can reuse the previous session's in-memory
            # frame; it is history, not a live feed (D4).
            intra_source = "cache"

    if intra is not None and not intra.empty:
        try:
            return _merge_frames(base, intra), intra_source
        except Exception:  # noqa: BLE001 - malformed network frame
            _LOG.warning("Could not merge the intraday frame", exc_info=True)
    if base is None or base.empty:
        return _empty_frame(), "none"
    return base, "cache"


# ─────────────────────────────────────────────────────────────────────────────
# Expiries / live chain snapshot
# ─────────────────────────────────────────────────────────────────────────────


def _future_expiries(expiries: Sequence[Any], today: date) -> list[str]:
    """Drop parseable expiries that are already in the past."""
    kept: list[str] = []
    for item in expiries:
        text = str(item)
        try:
            day = date.fromisoformat(text.strip()[:10])
        except ValueError:
            kept.append(text)
            continue
        if day >= today:
            kept.append(text)
    return kept


def _ensure_expiries(force: bool = False) -> list[str]:
    """Active expiries, fetched when a token exists and the cache is stale.

    The cached list is pruned of expired dates on every call so a long-running
    process never asks for a contract that has already expired, and ``force``
    refetches it (the desk's Refresh-button contract). Never raises.
    """
    global _EXPIRY_CACHE, _EXPIRY_ERROR_AT
    now = datetime.now(IST)
    today = now.date()
    with _CACHE_LOCK:
        cached = _future_expiries(_EXPIRY_CACHE, today)
        if len(cached) != len(_EXPIRY_CACHE):
            _EXPIRY_CACHE = cached
    if cached and not force:
        return list(cached)
    if token_status() != "found":
        return list(cached)
    if (
        not force
        and _EXPIRY_ERROR_AT is not None
        and (now - _EXPIRY_ERROR_AT).total_seconds() < _EXPIRY_ERROR_RETRY_SECONDS
    ):
        return list(cached)
    try:
        expiries = _future_expiries(list(fetch_expiries()), today)
    except Exception:  # noqa: BLE001
        _LOG.warning("Expiry fetch failed", exc_info=True)
        _EXPIRY_ERROR_AT = now
        return list(cached)
    if expiries:
        with _CACHE_LOCK:
            _EXPIRY_CACHE = expiries
            _EXPIRY_ERROR_AT = None
        return list(expiries)
    # A successful-but-empty answer must still back off, like a failure.
    _EXPIRY_ERROR_AT = now
    return list(cached)


def _current_chain() -> OptionChain | None:
    with _CACHE_LOCK:
        return _CHAIN_STATE.get("chain")


def _chain_error_at() -> datetime | None:
    with _CACHE_LOCK:
        return _CHAIN_STATE.get("error_at")


def _attach_chain_tick(chain: OptionChain) -> None:
    """Join the contract endpoint's tick size onto a freshly fetched chain.

    Upstox reports the tick in paise; ``fetch_option_contracts`` normalises it
    to premium-price units. A metadata failure is non-fatal — the selector then
    falls back to its documented 0.05 NIFTY default and records that provenance
    in the plan — but it is fetched only once per expiry per process.
    """
    expiry = str(getattr(chain, "expiry", "") or "")
    if not expiry:
        return
    with _CACHE_LOCK:
        cached = _CHAIN_TICK_CACHE.get(expiry, "miss")
    if cached == "miss":
        value: float | None = None
        try:
            ticks = [
                float(tick)
                for tick in contract_tick_map(
                    fetch_option_contracts(expiry)
                ).values()
                if tick and float(tick) > 0
            ]
            if ticks:
                value = max(set(ticks), key=ticks.count)
        except Exception:  # noqa: BLE001 - metadata is optional, chains are not
            _LOG.warning(
                "Option contract metadata fetch failed (%s)", expiry, exc_info=True
            )
            value = None
        with _CACHE_LOCK:
            _CHAIN_TICK_CACHE[expiry] = value
        cached = value
    if cached:
        chain.tick_size = float(cached)


def _fetch_chain(expiry: str | None = None) -> OptionChain | None:
    """Fetch one expiry's chain and keep tick-to-tick OI deltas.

    Returns None on failure; the previously cached chain is kept so the desk
    can keep showing the last snapshot.
    """
    if token_status() != "found":
        with _CACHE_LOCK:
            _CHAIN_STATE["error"] = "UPSTOX_ACCESS_TOKEN missing"
            _CHAIN_STATE["error_at"] = None
        return None
    requested = str(expiry or "current_month")
    try:
        chain = fetch_option_chain(requested)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("Option-chain fetch failed (%s)", requested, exc_info=True)
        with _CACHE_LOCK:
            _CHAIN_STATE["error"] = str(exc)
            _CHAIN_STATE["error_at"] = datetime.now(IST)
        return None
    _attach_chain_tick(chain)

    with _CACHE_LOCK:
        previous = _CHAIN_STATE.get("prev_oi") or {}
        if _CHAIN_STATE.get("expiry") != chain.expiry:
            previous = {}
        tick: dict[float, tuple[float, float]] = {}
        current_map: dict[float, tuple[float, float]] = {}
        for _, row in chain.rows.iterrows():
            strike = float(row["strike"])
            call_oi = _finite(row["call_oi"], 0.0) or 0.0
            put_oi = _finite(row["put_oi"], 0.0) or 0.0
            current_map[strike] = (call_oi, put_oi)
            old = previous.get(strike)
            tick[strike] = (
                (0.0, 0.0) if old is None else (call_oi - old[0], put_oi - old[1])
            )
        _CHAIN_STATE.update(
            {
                "chain": chain,
                "prev_oi": current_map,
                "tick": tick,
                "expiry": chain.expiry,
                "error": "",
                "error_at": None,
            }
        )
    # Archive only a fresh market-hours API result. The recorder and browser
    # may both fetch during a minute; the archive's primary key deduplicates it.
    captured_at = chain.fetched_at.astimezone(IST)
    if _market_open(captured_at) and captured_at.date() == datetime.now(IST).date():
        try:
            archived = _chain_payload(
                chain.rows,
                spot=chain.spot,
                expiry=chain.expiry,
                note="Recorded option chain · OI in lakh contracts",
                call_total=chain.total_call_oi,
                put_total=chain.total_put_oi,
                pcr=chain.pcr,
                max_pain=chain.max_pain,
                strikes_each_side=3,
            )
            archived["source"] = "recorded"
            archived["as_of"] = captured_at.isoformat()
            nifty_option_archive.record(archived, captured_at)
        except Exception:  # noqa: BLE001 - archive failure must not hide live OI
            _LOG.warning("Could not archive the option-chain snapshot", exc_info=True)
    return chain


def _live_chain_view(chain: OptionChain | None) -> pd.DataFrame:
    """Chain rows + tick-to-tick OI deltas since the previous poll."""
    if chain is None or len(chain.rows) == 0:
        return _empty_frame()
    with _CACHE_LOCK:
        tick = dict(_CHAIN_STATE.get("tick") or {})
    frame = chain.rows.copy()
    frame["call_tick"] = [
        tick.get(float(row["strike"]), (0.0, 0.0))[0] for _, row in frame.iterrows()
    ]
    frame["put_tick"] = [
        tick.get(float(row["strike"]), (0.0, 0.0))[1] for _, row in frame.iterrows()
    ]
    return frame


# ─────────────────────────────────────────────────────────────────────────────
# Synthetic / scenario OI
# ─────────────────────────────────────────────────────────────────────────────


def _base_oi(chain: OptionChain | None) -> tuple[float, float]:
    """Return (base OI in lakh, base IV) from the live chain.

    The IV is clamped to a plausible NIFTY band: Upstox occasionally reports
    near-expiry IVs of 200 %+ (or 0 %), which would turn the synthetic option
    premiums into nonsense.
    """
    if chain is None or len(chain.rows) == 0:
        return 50.0, 0.15
    atm = chain.atm_strike
    step = infer_strike_step(chain.rows["strike"])
    near = chain.rows[(chain.rows["strike"] - atm).abs() <= 2 * step]
    values = pd.concat([near["call_oi"], near["put_oi"]]).astype(float)
    values = values[values > 0]
    base = float(values.median()) if len(values) else 50.0
    iv = float(atm_iv_from_chain(chain, fallback=0.15))
    iv = min(max(iv, 0.05), 1.2)
    return max(base, 1.0), iv


def _synthetic_oi_raw(
    spot: float,
    *,
    base_oi: float,
    base_iv: float,
    scenario: str,
    step: int,
    strikes_each_side: int = SYNTHETIC_STRIKES_EACH_SIDE,
    expiry_days: float = 1.0,
) -> pd.DataFrame:
    """Scenario-shaped OI/premium rows without the tick columns.

    Same formulas as the legacy simulator: OI in lakh, Black-Scholes LTP with
    the live ATM IV (or 15% when no chain is available).
    """
    atm = at_money_strike(float(spot), 50)
    t = float(step) / 75.0
    rows: list[dict] = []
    for offset in range(-int(strikes_each_side), int(strikes_each_side) + 1):
        strike = atm + offset * 50.0
        decay = 1.0 / (1.0 + 0.35 * abs(offset))
        put = float(base_oi) * decay
        call = float(base_oi) * decay
        if scenario == "put_buildup":
            put *= 1.0 + 1.30 * t * (1.2 if offset <= 0 else 0.45)
            call *= 1.0 + 0.20 * t
        elif scenario == "call_buildup":
            call *= 1.0 + 1.30 * t * (1.2 if offset >= 0 else 0.45)
            put *= 1.0 + 0.20 * t
        elif scenario == "unwind":
            put *= max(0.35, 1.25 - 0.90 * t)
            call *= max(0.35, 1.25 - 0.90 * t)
        elif scenario == "pin":
            near = 1.0 if abs(offset) <= 1 else 0.55
            put *= (1.0 + 0.70 * t) * near
            call *= (1.0 + 0.70 * t) * near
        elif scenario == "mixed":
            phase = math.sin(step * 0.22 + offset * 0.8)
            put *= 1.0 + 0.45 * t + 0.18 * phase
            call *= 1.0 + 0.45 * t - 0.18 * phase
        elif scenario == "shock":
            shock = 2.4 if 34 <= step <= 42 else 1.0
            put *= (1.0 + 0.80 * t) * shock
            call *= (1.0 + 0.40 * t) * (1.0 + (shock - 1.0) * 0.35)
        noise = 1.0 + 0.10 * math.sin(step * 0.9 + offset * 1.7) + 0.05 * math.cos(
            step * 0.31 + offset
        )
        put = max(0.1, put * noise)
        call = max(0.1, call * noise)
        t_years = max(float(expiry_days), 0.5) / 365.0
        call_ltp = black_scholes_price(
            float(spot), float(strike), t_years, float(base_iv), CE
        )
        put_ltp = black_scholes_price(
            float(spot), float(strike), t_years, float(base_iv), PE
        )
        rows.append(
            {
                "strike": float(strike),
                "call_oi": call,
                "put_oi": put,
                "call_ltp": call_ltp,
                "put_ltp": put_ltp,
                "pcr": put / call if call > 0 else np.nan,
            }
        )
    return pd.DataFrame(rows)


def _oi_with_ticks(
    frame: pd.DataFrame, previous: pd.DataFrame | None
) -> pd.DataFrame:
    """Attach tick/day OI change columns, mirroring the legacy simulator."""
    out = frame.copy()
    if previous is None or previous.empty:
        out["call_tick"] = 0.0
        out["put_tick"] = 0.0
    else:
        prev_map = {
            float(row["strike"]): (float(row["call_oi"]), float(row["put_oi"]))
            for _, row in previous.iterrows()
        }
        out["call_tick"] = [
            float(row["call_oi"])
            - prev_map.get(float(row["strike"]), (float(row["call_oi"]), 0.0))[0]
            for _, row in out.iterrows()
        ]
        out["put_tick"] = [
            float(row["put_oi"])
            - prev_map.get(float(row["strike"]), (0.0, float(row["put_oi"])))[1]
            for _, row in out.iterrows()
        ]
    out["call_oi_change"] = out["call_tick"]
    out["put_oi_change"] = out["put_tick"]
    return out


def _synthetic_oi_table(
    spot: float,
    *,
    base_oi: float,
    base_iv: float,
    scenario: str,
    step: int,
    strikes_each_side: int = SYNTHETIC_STRIKES_EACH_SIDE,
    expiry_days: float = 1.0,
) -> pd.DataFrame:
    """A visible, scenario-driven OI chain around the current price.

    This is a simulation, not historical OI. It is shaped by the scenario and
    the replay step so the chain visibly builds, unwinds or pins.
    """
    frame = _synthetic_oi_raw(
        spot,
        base_oi=base_oi,
        base_iv=base_iv,
        scenario=scenario,
        step=step,
        strikes_each_side=strikes_each_side,
        expiry_days=expiry_days,
    )
    if step <= 0:
        frame["call_tick"] = 0.0
        frame["put_tick"] = 0.0
        frame["call_oi_change"] = 0.0
        frame["put_oi_change"] = 0.0
        return frame
    previous = _synthetic_oi_raw(
        spot,
        base_oi=base_oi,
        base_iv=base_iv,
        scenario=scenario,
        step=max(0, int(step) - 1),
        strikes_each_side=strikes_each_side,
        expiry_days=expiry_days,
    )
    return _oi_with_ticks(frame, previous)


def _synthetic_max_pain(frame: pd.DataFrame) -> float | None:
    if frame is None or frame.empty:
        return None
    strikes = frame["strike"].to_numpy(dtype=float)
    call = frame["call_oi"].to_numpy(dtype=float)
    put = frame["put_oi"].to_numpy(dtype=float)
    best = None
    best_loss = float("inf")
    for candidate in strikes:
        loss = float(np.sum(call * np.maximum(0, candidate - strikes))) + float(
            np.sum(put * np.maximum(0, strikes - candidate))
        )
        if loss < best_loss:
            best_loss = loss
            best = float(candidate)
    return best


def _rows_from_frame(frame: pd.DataFrame) -> list[OIRow]:
    if frame is None or frame.empty:
        return []
    rows: list[OIRow] = []
    for _, row in frame.iterrows():
        strike = _finite(row.get("strike"))
        if strike is None or strike <= 0:
            continue
        rows.append(
            OIRow(
                strike=float(strike),
                put_oi=_finite(row.get("put_oi"), 0.0) or 0.0,
                call_oi=_finite(row.get("call_oi"), 0.0) or 0.0,
            )
        )
    return rows


# ─────────────────────────────────────────────────────────────────────────────
# Chain / phase / paper payloads
# ─────────────────────────────────────────────────────────────────────────────


def _chain_near(frame: pd.DataFrame, spot: float, count: int = 6) -> pd.DataFrame:
    if frame is None or frame.empty:
        return _empty_frame()
    step = infer_strike_step(frame["strike"])
    atm = at_money_strike(float(spot), step)
    near = frame.copy()
    near["_distance"] = (near["strike"] - atm).abs()
    near = near.sort_values(["_distance", "strike"]).head(max(3, count * 2 + 1))
    return near.sort_values("strike").reset_index(drop=True)


def _empty_chain(
    spot: float | None = None,
    expiry: str | None = None,
    note: str = "",
) -> dict:
    atm = at_money_strike(float(spot), 50) if spot is not None else None
    return {
        "spot": _round_or_none(spot),
        "step": 50,
        "expiry": expiry,
        "rows": [],
        "totals": {"call_oi": 0.0, "put_oi": 0.0},
        "pcr": None,
        "max_pain": None,
        "atm": atm,
        "note": str(note),
    }


def _chain_payload(
    chain_frame: pd.DataFrame,
    *,
    spot: float | None,
    expiry: str | None,
    note: str,
    step: int | None = None,
    call_total: float | None = None,
    put_total: float | None = None,
    pcr: float | None = None,
    max_pain: float | None = None,
    default_iv_pct: float | None = None,
    strikes_each_side: int = CHAIN_STRIKES_EACH_SIDE,
) -> dict:
    """JSON chain ladder around the ATM strike (same shape for live/replay)."""
    if chain_frame is None or chain_frame.empty:
        return _empty_chain(spot=spot, expiry=expiry, note=note)

    spot_num = _finite(spot)
    step = int(step) if step else int(infer_strike_step(chain_frame["strike"]))
    atm = at_money_strike(spot_num, step) if spot_num is not None else None
    near = (
        _chain_near(chain_frame, spot_num, count=strikes_each_side)
        if spot_num is not None
        else chain_frame.sort_values("strike")
    )

    # Derive the max-pain strike *before* the rows are built: the synthetic
    # fallback (and replay) does not pass one in, and the per-row marker has to
    # point at the same strike as the chain-level ``max_pain`` value.
    pain = _finite(max_pain)
    if pain is None:
        pain = _synthetic_max_pain(chain_frame)

    rows: list[dict] = []
    for _, row in near.iterrows():
        strike = _finite(row.get("strike"))
        if strike is None:
            continue
        call_oi = _finite(row.get("call_oi"), 0.0) or 0.0
        put_oi = _finite(row.get("put_oi"), 0.0) or 0.0
        call_chg = _finite(row.get("call_tick"))
        if call_chg is None:
            call_chg = _finite(row.get("call_oi_change"))
        put_chg = _finite(row.get("put_tick"))
        if put_chg is None:
            put_chg = _finite(row.get("put_oi_change"))
        call_iv = _finite(row.get("call_iv"))
        put_iv = _finite(row.get("put_iv"))
        if call_iv is None and default_iv_pct is not None:
            call_iv = _finite(default_iv_pct)
        if put_iv is None and default_iv_pct is not None:
            put_iv = _finite(default_iv_pct)
        rows.append(
            {
                "strike": round(float(strike), 2),
                "call_oi": round(call_oi, 2),
                "put_oi": round(put_oi, 2),
                "call_oi_chg": None if call_chg is None else round(call_chg, 2),
                "put_oi_chg": None if put_chg is None else round(put_chg, 2),
                "call_ltp": _round_or_none(row.get("call_ltp"), 2),
                "put_ltp": _round_or_none(row.get("put_ltp"), 2),
                "call_iv": _round_or_none(call_iv, 2),
                "put_iv": _round_or_none(put_iv, 2),
                "atm": bool(atm is not None and abs(float(strike) - float(atm)) <= 0.01),
                "max_pain": bool(
                    pain is not None and abs(float(strike) - float(pain)) <= 0.01
                ),
            }
        )

    total_call = _finite(call_total)
    if total_call is None:
        try:
            total_call = float(pd.to_numeric(chain_frame["call_oi"], errors="coerce").fillna(0.0).sum())
        except Exception:  # noqa: BLE001
            total_call = 0.0
    total_put = _finite(put_total)
    if total_put is None:
        try:
            total_put = float(pd.to_numeric(chain_frame["put_oi"], errors="coerce").fillna(0.0).sum())
        except Exception:  # noqa: BLE001
            total_put = 0.0

    pcr_value = _finite(pcr)
    if pcr_value is None:
        pcr_value = (total_put / total_call) if total_call > 0 else None

    return {
        "spot": _round_or_none(spot_num),
        "step": step,
        "expiry": None if expiry is None else str(expiry),
        "rows": rows,
        "totals": {
            "call_oi": round(total_call, 2),
            "put_oi": round(total_put, 2),
        },
        "pcr": _round_or_none(pcr_value, 3),
        "max_pain": _round_or_none(pain),
        "atm": _round_or_none(atm),
        "note": str(note),
    }


def _level_color(level: Any) -> str:
    if str(getattr(level, "origin", "auto") or "auto") == "manual":
        return MANUAL
    if bool(getattr(level, "major", False)):
        return AMBER
    tag = str(getattr(level, "tag", ""))
    if "W" in tag:
        return BLUE
    if "D" in tag:
        return PURPLE
    return "#14b8a6"


def _level_dicts(
    ladder: Ladder | None,
    spot: float | None,
    *,
    variant: str = TRACK_AUTO,
    show_variant: bool = False,
) -> list[dict]:
    if ladder is None or not getattr(ladder, "levels", None):
        return []
    spot_num = _finite(spot)
    levels: list[dict] = []
    for level in ladder.levels:
        price = _finite(getattr(level, "price", None))
        if price is None:
            continue
        if spot_num is not None and abs(price - spot_num) > 500.0:
            continue
        tag = str(getattr(level, "tag", "") or "")
        title = f"{tag} {price:,.2f}".strip()
        if show_variant:
            title = f"{TRACK_SHORT.get(variant, '')}·{title}"
        if bool(getattr(level, "locked", False)):
            title = f"{title} 🔒"
        levels.append(
            {
                "price": round(price, 2),
                "color": _level_color(level),
                "title": title,
                "style": "dashed" if variant == TRACK_CURATED else "solid",
                "variant": variant,
                "locked": bool(getattr(level, "locked", False)),
                "source": str(getattr(level, "source", variant) or variant),
                "origin": str(getattr(level, "origin", "auto") or "auto"),
            }
        )
    levels.sort(key=lambda item: item["price"])
    return levels


def _trade_levels(
    open_trade: Trade | None,
    *,
    variant: str = TRACK_AUTO,
    show_variant: bool = False,
) -> list[dict]:
    if open_trade is None:
        return []
    prefix = f"{TRACK_SHORT.get(variant, '')}·" if show_variant else ""
    levels: list[dict] = []
    for value, color, title in (
        (open_trade.entry, BLUE, f"{prefix}{open_trade.side} entry"),
        (open_trade.stop, DOWN, f"{prefix}SL"),
        (open_trade.target, UP, f"{prefix}Target"),
    ):
        price = _finite(value)
        if price is None:
            continue
        levels.append(
            {
                "price": round(price, 2),
                "color": color,
                "title": title,
                "style": "dashed",
                "variant": variant,
            }
        )
    return levels


def _markers_for_signals(
    signals: Sequence[Signal],
    times: set[int],
    *,
    variant: str = TRACK_AUTO,
    show_variant: bool = False,
) -> list[dict]:
    markers: list[dict] = []
    label = TRACK_SHORT.get(variant, "")
    for signal in signals or []:
        try:
            stamp = _epoch(signal.signal_time)
        except Exception:  # noqa: BLE001
            continue
        if stamp not in times:
            continue
        if variant == TRACK_CURATED:
            shape = "circle" if signal.side == CE else "square"
        else:
            shape = "arrowUp" if signal.side == CE else "arrowDown"
        markers.append(
            {
                "time": int(stamp),
                "position": "belowBar" if signal.side == CE else "aboveBar",
                "color": UP if signal.side == CE else DOWN,
                "shape": shape,
                "text": (
                    f"{signal.side}·{label}" if show_variant and label else str(signal.side)
                ),
                "variant": variant,
            }
        )
    markers.sort(key=lambda item: item["time"])
    return markers


def _chart_payload(
    candles: pd.DataFrame,
    tracks: Sequence[dict],
    *,
    spot: float | None = None,
    multi: bool = False,
) -> dict:
    """Lightweight chart payload shared by the enabled Phase-1 tracks.

    ``tracks`` is a sequence of ``{variant, ladder, signals, open_trade}``
    dictionaries; every level and marker is tagged with its track so the UI
    can style or filter them.
    """
    empty = {
        "candles": [],
        "volume": [],
        "levels": [],
        "markers": [],
        "meta": {"tf": "5m", "bars": 0},
    }
    if candles is None or candles.empty:
        return empty

    candle_rows: list[dict] = []
    volume_rows: list[dict] = []
    seen: set[int] = set()
    for row in candles.itertuples(index=False):
        try:
            stamp = _epoch(row.timestamp)
        except Exception:  # noqa: BLE001
            continue
        open_ = _finite(row.open)
        high = _finite(row.high)
        low = _finite(row.low)
        close = _finite(row.close)
        if None in (open_, high, low, close) or stamp in seen:
            continue
        seen.add(stamp)
        candle_rows.append(
            {
                "time": int(stamp),
                "open": round(float(open_), 2),
                "high": round(float(high), 2),
                "low": round(float(low), 2),
                "close": round(float(close), 2),
            }
        )
        volume = _finite(getattr(row, "volume", 0.0), 0.0) or 0.0
        volume_rows.append(
            {
                "time": int(stamp),
                "value": round(max(float(volume), 0.0), 2),
                "color": UP if float(close) >= float(open_) else DOWN,
            }
        )
    candle_rows.sort(key=lambda item: item["time"])
    volume_rows.sort(key=lambda item: item["time"])

    times = {item["time"] for item in candle_rows}
    levels: list[dict] = []
    markers: list[dict] = []
    for spec in tracks or []:
        variant = str(spec.get("variant") or TRACK_AUTO)
        levels.extend(
            _level_dicts(
                spec.get("ladder"),
                spot,
                variant=variant,
                show_variant=multi,
            )
        )
        levels.extend(
            _trade_levels(
                spec.get("open_trade"),
                variant=variant,
                show_variant=multi,
            )
        )
        markers.extend(
            _markers_for_signals(
                spec.get("signals") or [],
                times,
                variant=variant,
                show_variant=multi,
            )
        )
    levels.sort(key=lambda item: (item["variant"], item["price"]))
    markers.sort(key=lambda item: (item["time"], item["variant"]))

    return {
        "candles": candle_rows,
        "volume": volume_rows,
        "levels": levels,
        "markers": markers,
        "meta": {"tf": "5m", "bars": len(candle_rows)},
    }


def _phase_label(state: PhaseState | None, side: str) -> tuple[str, str]:
    """Return (human label, state id) for one Phase-2 side."""
    if state is None:
        return "Idle", "idle"
    if side == CE:
        value = int(getattr(state, "ce_state", 0) or 0)
        level = _finite(getattr(state, "ce_level", None))
        pullback = _finite(getattr(state, "ce_pb_high", None))
        fired = bool(getattr(state, "ce_signal", False))
    else:
        value = int(getattr(state, "pe_state", 0) or 0)
        level = _finite(getattr(state, "pe_level", None))
        pullback = _finite(getattr(state, "pe_pb_low", None))
        fired = bool(getattr(state, "pe_signal", False))
    if fired:
        return "Trigger fired", "triggered"
    if value == 1 and level is not None:
        return f"Breakout @ {level:,.2f}", "breakout"
    if value == 2 and pullback is not None:
        return f"Armed @ {pullback:,.2f}", "armed"
    return "Idle", "idle"


def _phase2_event_text(side: str, event: dict) -> str:
    """Human text for one Phase-2 lifecycle event."""
    kind = str(event.get("kind") or "").strip().lower()
    level = _finite(event.get("level"))
    price = _finite(event.get("price"))
    reason = str(event.get("reason") or "").strip()
    if kind == "breakout":
        if side == CE:
            return (
                f"CE breakout above {level:,.2f}"
                if level is not None
                else "CE breakout"
            )
        return (
            f"PE breakdown below {level:,.2f}"
            if level is not None
            else "PE breakdown"
        )
    if kind == "armed":
        return (
            f"{side} pullback armed @ {price:,.2f}"
            if price is not None
            else f"{side} pullback armed"
        )
    if kind == "trigger":
        return (
            f"{side} trigger @ {price:,.2f}"
            if price is not None
            else f"{side} trigger"
        )
    if kind == "blocked":
        return (
            f"{side} trigger blocked · {reason}"
            if reason
            else f"{side} trigger blocked"
        )
    if kind == "wick":
        return f"{side} {reason}" if reason else f"{side} wick break"
    if kind == "expired":
        base = f"{side} setup expired"
        return f"{base} · {reason}" if reason else base
    if kind == "invalidated":
        base = f"{side} setup invalidated"
        return f"{base} · {reason}" if reason else base
    return f"{side} {kind}".strip()


def _phase2_side(
    state: PhaseState | None,
    side: str,
    last_event: dict | None = None,
    *,
    trig_buf: float = 1.0,
) -> dict:
    """Current Phase-2 state plus the latest lifecycle event for one side.

    The state machine resets to idle when a setup expires, invalidates or
    triggers, so the latest event is what keeps the desk honest: after the
    reset the card can say *"Expired 12:40"* instead of snapping back to
    *"Idle / no active breakout"* with no trace of the armed setup.

    ``trig_buf`` is the engine's trigger buffer: an armed CE setup fires above
    ``pullback + trig_buf`` (PE below ``pullback - trig_buf``), so the card
    quotes that actual trigger level, not the raw pullback price.
    """
    label, state_id = _phase_label(state, side)
    detail = ""
    if state is None:
        detail = "No Phase-2 state yet"
    elif state_id == "breakout":
        level = _finite(getattr(state, "ce_level" if side == CE else "pe_level", None))
        detail = (
            f"Level {level:,.2f} · waiting for pullback"
            if level is not None
            else "Breakout level unavailable"
        )
    elif state_id == "armed":
        pullback = _finite(
            getattr(state, "ce_pb_high" if side == CE else "pe_pb_low", None)
        )
        # The engine triggers above pullback + trig_buf (CE) / below
        # pullback - trig_buf (PE); quote the level the alert actually fires on.
        buffer = float(trig_buf)
        trigger = (
            None
            if pullback is None
            else (pullback + buffer if side == CE else pullback - buffer)
        )
        if side == CE:
            detail = (
                f"Trigger above {trigger:,.2f}" if trigger is not None else "Armed"
            )
        else:
            detail = (
                f"Trigger below {trigger:,.2f}" if trigger is not None else "Armed"
            )
    elif state_id == "triggered":
        detail = f"{side} signal fired on the latest closed bar"
    else:
        detail = "No active breakout"

    last = None
    if last_event is not None:
        last = {
            "kind": str(last_event.get("kind") or ""),
            "status": str(
                last_event.get("status") or last_event.get("kind") or ""
            ),
            "time": str(last_event.get("time") or ""),
            "text": str(last_event.get("text") or ""),
            "level": _round_or_none(last_event.get("level")),
            "price": _round_or_none(last_event.get("price")),
        }

    active = state_id in {"breakout", "armed"}
    if not active and last is not None:
        kind = last["kind"]
        if kind == "trigger":
            label, state_id = "Trigger fired", "triggered"
            detail = f"{last['text']} · {last['time']}".strip(" ·")
        elif kind == "blocked":
            label, state_id = "Trigger blocked", "blocked"
            detail = f"{last['text']} · {last['time']}".strip(" ·")
        elif kind == "expired":
            label, state_id = "Expired", "expired"
            detail = f"{last['text']} · {last['time']}".strip(" ·")
        elif kind == "invalidated":
            label, state_id = "Invalidated", "invalidated"
            detail = f"{last['text']} · {last['time']}".strip(" ·")
        elif kind == "wick":
            label, state_id = "Wick only", "wick"
            detail = f"{last['text']} · {last['time']}".strip(" ·")
        elif kind in {"breakout", "armed"}:
            # No current state but the latest event is still an opening one
            # (for example a frame that ended before the next transition).
            label = "Last " + kind.capitalize()
            state_id = kind
            detail = f"{last['text']} · {last['time']}".strip(" ·")

    return {
        "label": label,
        "state": state_id,
        "detail": detail,
        "active": bool(active),
        "since": (
            last["time"]
            if active and last and last["kind"] in {"breakout", "armed"}
            else None
        ),
        "last": last,
    }


def _gate_for_state(
    state: PhaseState | None,
    rows: Sequence[OIRow],
    config: Nifty3PConfig,
    spot: float | None,
) -> tuple[Any, Any]:
    """Evaluate the Phase-3 OI gate for whichever sides are armed."""
    if state is None or not rows:
        return None, None
    ce_gate = None
    pe_gate = None
    ce_level = _finite(getattr(state, "ce_level", None))
    pe_level = _finite(getattr(state, "pe_level", None))
    # Phase 3 Lab real-2026-12-11-ce-25776 r1 (38dec2698f5045fa) · #P3TestCase1 · review verdict: change_requested — once a side is
    # armed the gate reading resolves the strike from the Phase-2 entry price
    # (pullback extreme plus the trigger buffer), not from the broken level
    # (reviewed CE strike was 25,850 vs 25,800 at 13:00 IST). A breakout that
    # has no entry yet stays on the broken level as pre-entry context.
    trig_buf = float(getattr(config, "trig_buf", 0.0) or 0.0)
    ce_entry = ce_level
    if int(getattr(state, "ce_state", 0) or 0) == 2:
        ce_pb_high = _finite(getattr(state, "ce_pb_high", None))
        if ce_pb_high is not None:
            ce_entry = ce_pb_high + trig_buf
    pe_entry = pe_level
    if int(getattr(state, "pe_state", 0) or 0) == 2:
        pe_pb_low = _finite(getattr(state, "pe_pb_low", None))
        if pe_pb_low is not None:
            pe_entry = pe_pb_low - trig_buf
    if int(getattr(state, "ce_state", 0) or 0) in (1, 2) and ce_entry is not None:
        ce_gate = evaluate_oi_gate(CE, ce_entry, config, rows)
    if int(getattr(state, "pe_state", 0) or 0) in (1, 2) and pe_entry is not None:
        pe_gate = evaluate_oi_gate(PE, pe_entry, config, rows)
    return ce_gate, pe_gate


def _last_setup_gate_anchor(
    side: str, event: dict | None, config: Nifty3PConfig
) -> float | None:
    """Strike anchor for a finished setup's last Phase-3 reading.

    Phase 3 Lab real-2026-12-11-ce-25776 r1 (38dec2698f5045fa) · #P3TestCase1 · review verdict: change_requested — once the setup
    reached an entry (trigger/blocked event) the reading uses that entry price,
    matching the reviewed rule's Phase-2 entry anchor; expired or invalidated
    setups never had an entry, so the broken level is the only context left.
    """
    if not isinstance(event, dict):
        return None
    kind = str(event.get("kind") or "").lower()
    price = _finite(event.get("price"))
    if kind in {"trigger", "blocked"}:
        return price
    if kind == "armed" and price is not None:
        trig_buf = float(getattr(config, "trig_buf", 0.0) or 0.0)
        return price + trig_buf if str(side).upper() == CE else price - trig_buf
    return _finite(event.get("level"))


def _nearest_levels(
    ladder: Ladder | None,
    spot: float | None,
) -> tuple[float | None, float | None, float | None, float | None]:
    """Nearest support / resistance in a ladder and their distances."""
    spot_num = _finite(spot)
    support = None
    resistance = None
    support_distance = None
    resistance_distance = None
    if ladder is not None and getattr(ladder, "levels", None):
        below = [
            level
            for level in ladder.levels
            if spot_num is None or float(level.price) <= spot_num
        ]
        above = [
            level
            for level in ladder.levels
            if spot_num is not None and float(level.price) > spot_num
        ]
        if below:
            support = float(max(below, key=lambda item: item.price).price)
            if spot_num is not None:
                support_distance = abs(spot_num - support)
        if above:
            resistance = float(min(above, key=lambda item: item.price).price)
            if spot_num is not None:
                resistance_distance = abs(spot_num - resistance)
    return support, resistance, support_distance, resistance_distance


def _gate_payload(
    gate: Any,
    side: str,
    threshold: float,
    state: PhaseState | None,
    has_rows: bool,
    *,
    last_event: dict | None = None,
    scope: str = "none",
) -> dict:
    setup_time = str(last_event.get("time") or "") if last_event else ""
    setup_state = str(last_event.get("kind") or "") if last_event else ""
    if gate is None:
        if state is None and last_event is None:
            detail = "No Phase-2 state yet"
        elif not has_rows:
            detail = "OI ladder empty"
        else:
            detail = f"{side} waiting for a Phase-2 level"
        return {
            "gate": "WAITING",
            "strike": None,
            "diff": None,
            "threshold": round(float(threshold), 2),
            "detail": detail,
            "scope": "none",
            "setup_time": setup_time or None,
            "setup_state": setup_state or None,
        }
    available = bool(getattr(gate, "available", True))
    passed = bool(getattr(gate, "passed", False))
    strike = _round_or_none(getattr(gate, "ref_strike", None))
    diff = _round_or_none(getattr(gate, "diff", None))
    detail = str(getattr(gate, "reason", "") or "")
    if available and passed:
        bits = []
        if strike is not None:
            bits.append(f"strike {strike:,.0f}")
        if diff is not None:
            bits.append(f"diff {diff:,.2f}L")
        bits.append(f"min {float(threshold):.2f}L")
        detail = "passed · " + " · ".join(bits)
    if scope == "last" and last_event is not None:
        detail = (
            f"{side} last setup {setup_time} ({setup_state}) · "
            + (detail or "no reason")
        )
    payload = {
        "gate": ("WAITING" if not available else ("PASS" if passed else "BLOCK")),
        "strike": strike,
        "diff": diff,
        "threshold": round(float(threshold), 2),
        "detail": detail,
        "scope": str(scope),
        "setup_time": setup_time or None,
        "setup_state": setup_state or None,
    }
    return payload


def _phases_payload(
    ladder: Ladder | None,
    state: PhaseState | None,
    rows: Sequence[OIRow],
    spot: float | None,
    gate_cfg: Nifty3PConfig,
    build_ms: float,
    ce_gate: Any = None,
    pe_gate: Any = None,
    last_events: dict[str, dict] | None = None,
) -> dict:
    spot_num = _finite(spot)
    level_count = len(getattr(ladder, "levels", None) or [])
    support, resistance, support_distance, resistance_distance = _nearest_levels(
        ladder, spot_num
    )

    threshold = float(getattr(gate_cfg, "oi_threshold", DEFAULT_OI_THRESHOLD))
    has_rows = bool(rows)
    last_events = last_events or {}

    def _scope(side: str, gate: Any) -> str:
        if gate is None:
            return "none"
        value = 0
        if state is not None:
            value = int(getattr(state, side.lower() + "_state", 0) or 0)
        return "live" if value in (1, 2) else "last"

    ce_side = _phase2_side(
        state, CE, last_events.get(CE), trig_buf=float(getattr(gate_cfg, "trig_buf", 1.0))
    )
    pe_side = _phase2_side(
        state, PE, last_events.get(PE), trig_buf=float(getattr(gate_cfg, "trig_buf", 1.0))
    )
    active_sides = [
        side for side, payload in ((CE, ce_side), (PE, pe_side)) if payload["active"]
    ]
    return {
        "phase1": {
            "support": _round_or_none(support),
            "resistance": _round_or_none(resistance),
            "level_count": int(level_count),
            "build_ms": round(float(build_ms), 2),
            "support_distance": _round_or_none(support_distance),
            "resistance_distance": _round_or_none(resistance_distance),
        },
        "phase2": {
            "ce": ce_side,
            "pe": pe_side,
            "active_sides": active_sides,
        },
        "phase3": {
            "ce": _gate_payload(
                ce_gate,
                CE,
                threshold,
                state,
                has_rows,
                last_event=last_events.get(CE),
                scope=_scope(CE, ce_gate),
            ),
            "pe": _gate_payload(
                pe_gate,
                PE,
                threshold,
                state,
                has_rows,
                last_event=last_events.get(PE),
                scope=_scope(PE, pe_gate),
            ),
        },
    }


def _replay_open_mark(open_trade: Trade | None, current_price: float) -> float:
    if open_trade is None or open_trade.risk <= 0:
        return 0.0
    points = (
        current_price - open_trade.entry
        if open_trade.side == CE
        else open_trade.entry - current_price
    )
    return points / open_trade.risk


def _paper_payload(
    open_trade: Trade | None,
    realized_r: float,
    closed: Sequence[Trade],
    current_price: float | None,
) -> dict:
    price = _finite(current_price, 0.0) or 0.0
    open_dict = None
    if open_trade is not None:
        open_dict = {
            "side": str(open_trade.side),
            "entry": round(_finite(open_trade.entry, 0.0) or 0.0, 2),
            "stop": round(_finite(open_trade.stop, 0.0) or 0.0, 2),
            "target": round(_finite(open_trade.target, 0.0) or 0.0, 2),
            "r": round(float(_replay_open_mark(open_trade, price)), 3),
            "state": "open",
        }
    trades = [
        {
            "side": str(trade.side),
            "entry": round(_finite(trade.entry, 0.0) or 0.0, 2),
            "exit": _round_or_none(trade.exit),
            "r": round(float(trade.r_multiple), 3),
            "reason": str(trade.reason),
        }
        for trade in closed or []
    ]
    return {
        "open_trade": open_dict,
        "realized_r": round(float(_finite(realized_r, 0.0) or 0.0), 3),
        "closed_trades": len(trades),
        "trades": trades,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Event stream
# ─────────────────────────────────────────────────────────────────────────────


def _event(
    index: int,
    stamp: str,
    kind: str,
    side: str,
    text: str,
    *,
    phase: int = 2,
    status: str = "",
    level: Any = None,
    price: Any = None,
    variant: str = TRACK_AUTO,
) -> dict:
    return {
        "i": int(index),
        "time": str(stamp),
        "kind": str(kind),
        "side": str(side),
        "text": str(text),
        "phase": int(phase),
        "status": str(status or kind),
        "level": _round_or_none(level),
        "price": _round_or_none(price),
        "variant": str(variant or TRACK_AUTO),
    }


def _last_phase2_event(events: Sequence[dict], side: str) -> dict | None:
    """Latest Phase-2 event of one side, preferring a transition over a wick.

    A single bar can carry both a wick-only breach and the state transition
    (expiry/invalidation) that replaced it; the Phase-2 card must quote the
    transition, while a bar that produced only a wick still surfaces it.
    """
    chosen: dict | None = None
    wick: dict | None = None
    for event in events or []:
        if int(event.get("phase") or 0) != 2:
            continue
        if str(event.get("side") or "") != side:
            continue
        if str(event.get("kind") or "").strip().lower() == "wick":
            wick = event
        else:
            chosen = event
    return chosen if chosen is not None else wick


def _events_for_states(
    states: Sequence[PhaseState],
    bars: pd.DataFrame,
    signals: Sequence[Signal] | None = None,
    gate_map: dict[int, Any] | None = None,
    *,
    start_local: int = 0,
    ladder: Ladder | None = None,
    variant: str = TRACK_AUTO,
) -> list[dict]:
    """Turn state snapshots into a phase-tagged event stream.

    Phase-2 lifecycle events now live on :class:`PhaseState` (breakout,
    armed, trigger, blocked, expired, invalidated), so a setup that expires
    or is rejected is still visible after the state machine resets. Events
    carry their local bar index (``i``) so the replay can reveal them step by
    step; the live payload strips it before returning.

    ``PhaseState.ce_events``/``pe_events`` keep every event a bar produced, in
    evaluation order (a wick-only breach first, then the same-bar transition
    that overwrote it); older or hand-built snapshots only carry the legacy
    single ``ce_event``/``pe_event`` slot, which is used as a fallback.
    """
    events: list[dict] = []
    total_bars = len(bars)
    signals = list(signals or [])

    def stamp_at(local: int) -> str:
        try:
            return bars["timestamp"].iloc[local].strftime("%H:%M")
        except Exception:  # noqa: BLE001
            return ""

    if ladder is not None and getattr(ladder, "levels", None) and total_bars:
        first_close = None
        try:
            first_close = _finite(bars["close"].iloc[0])
        except Exception:  # noqa: BLE001
            first_close = None
        support, resistance, _, _ = _nearest_levels(ladder, first_close)
        bits = [f"{len(ladder.levels)} active"]
        if support is not None:
            bits.append(f"S {support:,.2f}")
        if resistance is not None:
            bits.append(f"R {resistance:,.2f}")
        events.append(
            _event(
                0,
                stamp_at(0),
                "levels",
                "",
                "Levels built · " + " · ".join(bits),
                phase=1,
                status="built",
                variant=variant,
            )
        )

    for state in states:
        local = int(state.idx) - int(start_local)
        if local < 0 or local >= total_bars:
            continue
        stamp = stamp_at(local)
        for side, slot, bar_events in (
            (CE, state.ce_event, getattr(state, "ce_events", ())),
            (PE, state.pe_event, getattr(state, "pe_events", ())),
        ):
            # Newer snapshots keep every event of the bar in an ordered tuple
            # (a wick-only breach followed by the same-bar transition, E9);
            # older/hand-built snapshots only carry the legacy single slot.
            lifecycles = tuple(bar_events or ()) or ((slot,) if slot else ())
            for lifecycle in lifecycles:
                if not lifecycle:
                    continue
                kind = str(lifecycle.get("kind") or "").strip().lower()
                if not kind:
                    continue
                events.append(
                    _event(
                        local,
                        stamp,
                        kind,
                        side,
                        _phase2_event_text(side, lifecycle),
                        phase=2,
                        status=kind,
                        level=lifecycle.get("level"),
                        price=lifecycle.get("price"),
                        variant=variant,
                    )
                )

    if gate_map:
        for signal in signals:
            local = int(signal.signal_idx) - int(start_local)
            if local < 0 or local >= total_bars:
                continue
            gate = gate_map.get(signal.signal_idx)
            if gate is None:
                continue
            stamp = stamp_at(local)
            verdict = ("UNKNOWN" if not bool(getattr(gate, "available", True))
                       else "PASS" if bool(getattr(gate, "passed", False)) else "BLOCK")
            reason = str(getattr(gate, "reason", "") or "")
            events.append(
                _event(
                    local,
                    stamp,
                    "gate",
                    str(signal.side),
                    f"{signal.side} OI gate {verdict}"
                    + (f" · {reason}" if reason else ""),
                    phase=3,
                    status=verdict,
                    variant=variant,
                )
            )
    events.sort(key=lambda item: (item["i"], item["time"], item.get("variant", "")))
    return events


def _wire_events(events: Sequence[dict], limit: int = MAX_EVENTS) -> list[dict]:
    rows = [
        {
            "time": str(event["time"]),
            "kind": str(event["kind"]),
            "side": str(event["side"]),
            "text": str(event["text"]),
            "phase": int(event.get("phase", 2) or 2),
            "status": str(event.get("status") or event["kind"]),
            "level": _round_or_none(event.get("level")),
            "price": _round_or_none(event.get("price")),
            "variant": str(event.get("variant") or TRACK_AUTO),
        }
        for event in list(events)[-int(limit):]
    ]
    return rows


# ─────────────────────────────────────────────────────────────────────────────
# Session metadata / character classification
# ─────────────────────────────────────────────────────────────────────────────


def _session_character_table(df: pd.DataFrame) -> pd.DataFrame:
    """Per-session return, gap and range for the replay character filter."""
    if df is None or df.empty:
        return pd.DataFrame()
    frame = df.copy()
    frame["date"] = frame["timestamp"].dt.date
    daily = frame.groupby("date").agg(
        open=("open", "first"),
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
    )
    daily["return_pct"] = (daily["close"] / daily["open"] - 1.0) * 100.0
    daily["gap_pct"] = (daily["open"] / daily["close"].shift(1) - 1.0) * 100.0
    daily["range_pct"] = (daily["high"] - daily["low"]) / daily["open"] * 100.0
    return daily


def _normalise_character(character: Any) -> str:
    key = str(character or "all").strip().lower()
    return _CHARACTER_ALIASES.get(key, "all")


def _classify_character(row: pd.Series, high_vol_threshold: float) -> str:
    ret = _finite(row.get("return_pct"), 0.0) or 0.0
    gap = _finite(row.get("gap_pct"))
    rng = _finite(row.get("range_pct"), 0.0) or 0.0
    if ret >= 0.35:
        return "trend_up"
    if ret <= -0.35:
        return "trend_down"
    if gap is not None and gap >= 0.30:
        return "gap_up"
    if gap is not None and gap <= -0.30:
        return "gap_down"
    if rng >= high_vol_threshold:
        return "high_vol"
    return "range"


def _filter_sessions(daily: pd.DataFrame, character: Any) -> list[date]:
    """Session dates matching a character id (or legacy display name)."""
    if daily is None or daily.empty:
        return []
    key = _normalise_character(character)
    if key == "trend_up":
        selected = daily[daily["return_pct"] >= 0.35]
    elif key == "trend_down":
        selected = daily[daily["return_pct"] <= -0.35]
    elif key == "range":
        selected = daily[daily["return_pct"].abs() < 0.35]
    elif key == "gap_up":
        selected = daily[daily["gap_pct"] >= 0.30]
    elif key == "gap_down":
        selected = daily[daily["gap_pct"] <= -0.30]
    elif key == "high_vol":
        threshold = daily["range_pct"].quantile(0.70)
        selected = daily[daily["range_pct"] >= threshold]
    else:
        selected = daily
    return list(selected.index)


def _session_meta(frame: pd.DataFrame) -> list[dict]:
    """Cached session picker rows: date / label / character / bar count."""
    if frame is None or frame.empty:
        return []
    key = _frame_signature(frame)
    with _CACHE_LOCK:
        hit = _SESSION_META_CACHE.get(key)
        if hit is not None:
            return [dict(item) for item in hit]
    daily = _session_character_table(frame)
    if daily.empty:
        return []
    counts = frame.groupby(frame["timestamp"].dt.date).size()
    threshold = float(daily["range_pct"].quantile(0.70))
    entries: list[dict] = []
    for day, row in daily.iterrows():
        entries.append(
            {
                "date": day.isoformat(),
                "label": day.strftime("%a %d %b %Y"),
                "character": _classify_character(row, threshold),
                "bars": int(counts.get(day, 0)),
            }
        )
    entries = entries[-MAX_SESSIONS:]
    with _CACHE_LOCK:
        _cache_put(_SESSION_META_CACHE, key, entries, limit=8)
    return [dict(item) for item in entries]


def _select_day(
    daily: pd.DataFrame, session_date: Any, character: str
) -> date | None:
    if daily is None or daily.empty:
        return None
    dates = sorted(daily.index)
    requested: date | None = None
    if session_date:
        try:
            requested = date.fromisoformat(str(session_date).strip()[:10])
        except ValueError:
            requested = None
    if requested is not None and requested in daily.index:
        return requested
    key = _normalise_character(character)
    recent = dates[-MAX_SESSIONS:]
    threshold = float(daily["range_pct"].quantile(0.70))
    # Prefer sessions whose picker label is exactly the requested character so
    # the selected payload matches what the client shows in the session list.
    labelled = [
        day
        for day in recent
        if _classify_character(daily.loc[day], threshold) == key
    ]
    if labelled:
        return labelled[-1]
    selected = set(_filter_sessions(daily, key))
    pool = [day for day in recent if day in selected] or recent
    return pool[-1] if pool else None


# ─────────────────────────────────────────────────────────────────────────────
# Replay engine (ported from the legacy page)
# ─────────────────────────────────────────────────────────────────────────────


def _scenario_key(
    date_value: Any,
    scenario: str,
    threshold: float,
    band: float,
) -> str:
    return f"{date_value}|{scenario}|{threshold:.2f}|{band:.2f}"


def _normalise_scenario(scenario: Any) -> tuple[str, str]:
    key = str(scenario or "mixed").strip().lower()
    if key not in _SCENARIO_INTERNAL:
        key = "mixed"
    return key, _SCENARIO_INTERNAL[key]


def _replay_oi_rows(chain: dict) -> list[OIRow]:
    """Real replay gates require both genuine legs, including genuine zeros."""
    rows = []
    for item in chain.get("rows") or []:
        strike, call, put = (_finite(item.get(key)) for key in ("strike", "call_oi", "put_oi"))
        if strike is not None and strike > 0 and call is not None and put is not None and min(call, put) >= 0:
            rows.append(OIRow(strike=strike, call_oi=call, put_oi=put))
    return rows


def _replay_gate_available(gate):
    # The strategy core's missing-strike BLOCK is a coverage gap for actual
    # history. Do not count an absent CE/PE observation as a measured rejection.
    if gate is not None and getattr(gate, "near_ok", None) is False:
        gate.available = False
        gate.passed = False
        gate.reason = "OI unavailable at the required strike (missing CE/PE observation)"
    return gate


def _build_replay(
    df: pd.DataFrame,
    day: date,
    scenario: str,
    threshold: float,
    band: float,
    cfg: Nifty3PConfig,
    pattern: Any = None,
    *,
    variant: str = TRACK_AUTO,
    oi_chains: list[dict] | None = None,
) -> dict:
    """Precompute one session's states, signals, gates and paper trades.

    Actual OI chains are aligned to completed bars before the build. Synthetic
    mode retains its deterministic, session-independent baseline. ``variant``
    tags every signal/event with its Phase-1 track (``auto``/``curated``).
    """
    if df is None or df.empty:
        return {}
    mask = df["timestamp"].dt.date == day
    positions = np.flatnonzero(mask.to_numpy())
    if len(positions) == 0:
        return {}
    start = int(positions[0])
    end = int(positions[-1])
    session = df.iloc[start : end + 1].reset_index(drop=True)
    if pattern is None:
        truncated = df.iloc[: end + 1].reset_index(drop=True)
        pattern = simulate_patterns(truncated, cfg, track_states=True)
    states = pattern.states[start : end + 1]
    signals = [signal for signal in pattern.signals if signal.signal_time.date() == day]
    trades = simulate_trade_outcomes(signals, df, cfg)
    base_oi, base_iv = _base_oi(None)
    gate_cfg = Nifty3PConfig(
        oi_mode=OI_MODE_LADDER,
        oi_threshold=float(threshold),
        oi_strike_band=float(band),
    )
    gate_map: dict[int, Any] = {}
    gate_passed: dict[int, bool] = {}
    for signal in signals:
        local = max(0, min(len(session) - 1, int(signal.signal_idx) - start))
        price = float(session["close"].iloc[local])
        rows = _replay_oi_rows(oi_chains[local]) if oi_chains is not None else _rows_from_frame(
            _synthetic_oi_table(
                price,
                base_oi=base_oi,
                base_iv=base_iv,
                scenario=scenario,
                step=local,
            )
        )
        # Phase 3 Lab real-2026-12-11-ce-25776 r1 (38dec2698f5045fa) · #P3TestCase1 · review verdict: change_requested — the replay
        # gate resolves the strike from the signal's Phase-2 entry, not the
        # broken level (reviewed CE strike was 25,850 vs 25,800 at 13:00 IST).
        gate = evaluate_oi_gate(signal.side, signal.entry, gate_cfg, rows)
        if oi_chains is not None:
            gate = _replay_gate_available(gate)
        gate_map[signal.signal_idx] = gate
        gate_passed[signal.signal_idx] = bool(gate.passed)
    events = _events_for_states(
        states,
        session,
        signals,
        gate_map,
        start_local=start,
        ladder=pattern.ladders.get(day),
        variant=variant,
    )
    return {
        "day": day,
        "start": start,
        "end": end,
        "session": session,
        "ladder": pattern.ladders.get(day),
        "states": states,
        "signals": signals,
        "trades": trades,
        "gate_map": gate_map,
        "gate_passed": gate_passed,
        "events": events,
        "base_oi": base_oi,
        "base_iv": base_iv,
    }


def _replay_open_trade(
    payload: dict, local_idx: int, current_price: float
) -> tuple[Trade | None, float, list[Trade]]:
    if not payload:
        return None, 0.0, []
    start = payload["start"]
    current_global = start + local_idx
    realized = 0.0
    closed: list[Trade] = []
    open_trade: Trade | None = None
    for signal, trade in zip(payload["signals"], payload["trades"]):
        local = int(signal.signal_idx) - int(start)
        if local > local_idx or not payload["gate_passed"].get(signal.signal_idx, False):
            continue
        # ``end_of_data`` is the engine's mark-to-market sentinel: the position
        # never reached a real stop/target, so it is still open on this replay
        # bar. Mirror the live desk: do not realise its mark as a closed trade
        # (the replay trace log already reports it as open).
        if trade.reason == "end_of_data":
            if open_trade is None:
                open_trade = trade
            continue
        if trade.exit_idx <= current_global:
            realized += trade.r_multiple
            closed.append(trade)
        elif open_trade is None:
            open_trade = trade
    return open_trade, realized, closed


def _ladder_overrides_signature(overrides: Any) -> tuple:
    """Cheap stable signature of the curated ladders used as overrides.

    ``_pattern_for`` caches by revision, but the curated ladder is read
    separately from the revision counter, so an edit committed between the two
    reads could otherwise be served the pre-edit cached run. Hashing the
    override rows makes the cache key follow the ladder content itself.
    """
    if not overrides:
        return ()
    try:
        signature: list[tuple] = []
        for key in sorted(overrides, key=str):
            ladder = overrides[key]
            rows = tuple(
                (
                    round(float(getattr(level, "price", 0.0) or 0.0), 2),
                    str(getattr(level, "tag", "") or ""),
                    str(getattr(level, "note", "") or ""),
                    bool(getattr(level, "locked", False)),
                )
                for level in (getattr(ladder, "levels", None) or [])
            )
            signature.append((str(key), rows))
        return tuple(signature)
    except Exception:  # noqa: BLE001 - the cache key must never break the desk
        return ()


def _pattern_for(
    frame: pd.DataFrame,
    purpose: str,
    *,
    variant: str = TRACK_AUTO,
    revision: int = 0,
    ladder_overrides: Any = None,
) -> tuple[Any, float]:
    """Cached Phase-1/2 pattern run; returns (pattern, elapsed milliseconds).

    The live desk only displays the latest session, so its pattern run is
    limited to the most recent ladder windows. ``LadderBuilder`` still sees the
    whole frame for weekly/daily anchors and pivots, so the latest ladder and
    the latest session's Phase-2 states are identical to a full-history run
    while the refresh is several times cheaper.

    ``variant``/``revision`` keep the Auto and Curated runs in separate cache
    entries; the curated revision bumps on every level edit, so the next poll
    re-runs that track with the new ladder. ``ladder_overrides`` supplies the
    curated ladder for the session being replayed.
    """
    track = str(variant or TRACK_AUTO).strip().lower()
    key = (
        str(purpose),
        track,
        int(revision or 0),
        _frame_signature(frame),
        _ladder_overrides_signature(ladder_overrides),
    )
    with _CACHE_LOCK:
        hit = _PATTERN_CACHE.get(key)
        if hit is not None:
            return hit
    if purpose in {"live", "live-preview"}:
        # ``live-preview`` runs the same cheap configuration over a frame that
        # also contains the still-forming 5-minute bar (live early alerts).
        cfg = Nifty3PConfig(
            oi_mode=OI_MODE_OFF,
            respect_build_window=True,
            build_days=1,
        )
    else:
        cfg = Nifty3PConfig(oi_mode=OI_MODE_OFF)
    started = time.perf_counter()
    pattern = simulate_patterns(
        frame,
        cfg,
        track_states=True,
        variant=track,
        ladder_overrides=ladder_overrides,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    result = (pattern, float(elapsed_ms))
    with _CACHE_LOCK:
        _cache_put(_PATTERN_CACHE, key, result, limit=8)
    return result


def _synthetic_replay_frame() -> pd.DataFrame:
    """Deterministic offline 5-minute path used when no candle cache exists."""
    with _CACHE_LOCK:
        hit = _SYNTHETIC_FRAME_CACHE.get("replay")
        if hit is not None:
            return hit
    try:
        spec = ScenarioSpec(
            "range_low",
            "Range · low vol",
            0.0,
            0.60,
            mean_reversion=0.35,
        )
        frame = prepare_candles(
            generate_synthetic_path(
                spec,
                days=_SYNTHETIC_DAYS,
                seed=_SYNTHETIC_SEED,
                start_price=_SYNTHETIC_START_PRICE,
            )
        )
    except Exception:  # noqa: BLE001
        frame = _empty_frame()
    with _CACHE_LOCK:
        _cache_put(_SYNTHETIC_FRAME_CACHE, "replay", frame, limit=4)
    return frame


def _replay_frame() -> tuple[pd.DataFrame, str]:
    """Replay candles plus their provenance ('cache' or 'synthetic')."""
    try:
        frame = _cached_5m()
    except Exception:  # noqa: BLE001 - synthetic fallback below
        _LOG.warning("Could not load replay candles", exc_info=True)
        frame = _empty_frame()
    if frame is not None and not frame.empty:
        return frame, "cache"
    return _synthetic_replay_frame(), "synthetic"


# ─────────────────────────────────────────────────────────────────────────────
# Public payloads
# ─────────────────────────────────────────────────────────────────────────────


def _empty_tracks_payload(tracks: Any = None) -> dict:
    """Enabled-track block for the degraded payload (never raises)."""
    try:
        enabled = _normalise_tracks(tracks)
    except Exception:  # noqa: BLE001 - the degrade path must never raise again
        enabled = list(TRACK_ORDER)
    return {"enabled": list(enabled), "order": list(enabled)}


def _empty_live_payload(
    error: str,
    *,
    market_open: bool = False,
    token_found: bool = False,
    oi_threshold: Any = DEFAULT_LIVE_OI_THRESHOLD,
    tracks: Any = None,
) -> dict:
    threshold = _normalise_live_oi_threshold(oi_threshold)
    return {
        "ok": False,
        "error": str(error),
        "generated_at": _iso(datetime.now(IST)),
        "source": "cache",
        "market_open": bool(market_open),
        "token_found": bool(token_found),
        "oi_gate": {
            "threshold": threshold,
            "options": [float(item) for item in LIVE_OI_THRESHOLD_OPTIONS],
            "default": DEFAULT_LIVE_OI_THRESHOLD,
            "label": "OI diff threshold (L)",
            "usable": False,
        },
        "ticker": {
            "spot": None,
            "change": None,
            "change_pct": None,
            "day_high": None,
            "day_low": None,
            "vix": None,
            "vix_as_of": None,
            "pcr": None,
            "max_pain": None,
            "expiry": None,
            "expiries": [],
            "as_of": "",
            "candle_as_of": None,
            "candle_source": "none",
            "candle_stale": False,
            "spot_source": None,
            "oi_as_of": None,
            "oi_source": "none",
            "status": "CACHE",
        },
        "chart": {
            "candles": [],
            "volume": [],
            "levels": [],
            "markers": [],
            "meta": {"tf": "5m", "bars": 0},
        },
        "chain": _empty_chain(note="No OI snapshot yet."),
        "phases": _phases_payload(
            None,
            None,
            [],
            None,
            Nifty3PConfig(
                oi_mode=OI_MODE_LADDER,
                oi_threshold=threshold,
                oi_strike_band=DEFAULT_OI_BAND,
            ),
            0.0,
        ),
        "paper": {
            "open_trade": None,
            "realized_r": 0.0,
            "closed_trades": 0,
            "trades": [],
        },
        "events": [],
        "traces": empty_trace_payload(
            session_date=None,
            oi_threshold=threshold,
        ),
        "preview": None,
        "tracks": _empty_tracks_payload(tracks),
        "levels_state": _empty_levels_state(),
        "sessions": [],
    }


# Engine knobs the intrabar preview exposes so the notifier can apply the same
# breakout / invalidation geometry without importing the engine config.
_PREVIEW_ENGINE = Nifty3PConfig()


def _preview_engine_params() -> dict:
    return {
        "brk_buf": float(_PREVIEW_ENGINE.brk_buf),
        "max_break_dist": float(_PREVIEW_ENGINE.max_break_dist),
        "trig_buf": float(_PREVIEW_ENGINE.trig_buf),
        "inval_buf": float(_PREVIEW_ENGINE.inval_buf),
        "retest_dist": float(_PREVIEW_ENGINE.retest_dist),
        "require_retest": bool(_PREVIEW_ENGINE.require_retest),
        "max_wait_pb": int(_PREVIEW_ENGINE.max_wait_pb),
    }


def _preview_phase2_raw(state: PhaseState | None) -> dict:
    """Raw Phase-2 geometry for the notifier's invalidation guard."""
    if state is None:
        return {
            "ce": {"state": 0, "level": None, "pb_high": None, "pb_low": None},
            "pe": {"state": 0, "level": None, "pb_high": None, "pb_low": None},
        }
    return {
        "ce": {
            "state": int(getattr(state, "ce_state", 0) or 0),
            "level": _round_or_none(getattr(state, "ce_level", None)),
            "pb_high": _round_or_none(getattr(state, "ce_pb_high", None)),
            "pb_low": _round_or_none(getattr(state, "ce_pb_low", None)),
        },
        "pe": {
            "state": int(getattr(state, "pe_state", 0) or 0),
            "level": _round_or_none(getattr(state, "pe_level", None)),
            "pb_high": _round_or_none(getattr(state, "pe_pb_high", None)),
            "pb_low": _round_or_none(getattr(state, "pe_pb_low", None)),
        },
    }


def _chart_levels(
    side: str, trigger: float | None, config: Nifty3PConfig
) -> tuple[float | None, float | None]:
    """The pending setup's chart stop/target, mirroring the engine's fixed exit."""
    price = _finite(trigger)
    risk = _finite(getattr(config, "stop_pts", None))
    rr = _finite(getattr(config, "rr_target", None))
    if price is None or risk is None or risk <= 0.0 or rr is None or rr <= 0.0:
        return None, None
    reward = risk * rr
    if str(side).upper() == CE:
        return price - risk, price + reward
    return price + risk, price - reward


class _GateView:
    """Minimal OI-gate view rebuilt from a persisted trace gate snapshot.

    ``build_option_trade_plan`` only needs the gate's mode, availability and
    verdict; the trace keeps the remaining OI context for display.
    """

    __slots__ = ("mode", "available", "passed", "ref_strike", "reason")

    def __init__(self, snapshot: Any, mode: str) -> None:
        gate = snapshot if isinstance(snapshot, dict) else {}
        self.mode = mode
        self.available = bool(gate.get("available"))
        self.passed = bool(gate.get("passed"))
        self.ref_strike = _finite(gate.get("strike"))
        self.reason = str(gate.get("reason") or "")


def _attach_option_plans(
    trace_payload: dict,
    *,
    chain: Any,
    session_date: date | None,
    variant: str,
    now: datetime,
    gate_cfg: Nifty3PConfig,
) -> None:
    """Attach ARMED/TRIGGER option plans to the freshly built traces.

    Rules (see docs/NIFTY_OPTION_STRIKE_SELECTION_PLAN.md §3/§8):

    * ARMED plans exist only while the setup is still pending *and* its
      current OI gate passes; the frozen breakout/armed snapshots are never
      used as a live confirmation.
    * TRIGGER plans exist only for a trigger whose gate was captured live in
      this poll. A historical trigger never receives a plan built from a
      later chain.
    * The current ARMED draft refreshes on every poll, separately from the
      first-observed plan. The notifier saves the plan actually delivered.
      TRIGGER plans retain their existing event-history behavior.
    """
    items = trace_payload.get("items")
    if not isinstance(items, list) or not items:
        return
    mode = str(getattr(gate_cfg, "oi_mode", OI_MODE_LADDER) or OI_MODE_LADDER)
    selection_cfg = OptionSelectionConfig()
    snapshots: dict[str, Any] = {}

    def snapshot_for(side: str) -> Any:
        if side not in snapshots:
            value = None
            if chain is not None:
                try:
                    fetched = getattr(chain, "fetched_at", None)
                    stamp = fetched.isoformat() if fetched is not None else "unknown"
                    value = option_snapshot_from_chain(
                        chain,
                        side,
                        session_date=session_date,
                        snapshot_id=f"{getattr(chain, 'expiry', '')}|{stamp}",
                    )
                except Exception:  # noqa: BLE001 - a bad chain must not break traces
                    _LOG.warning("Option quote snapshot failed", exc_info=True)
                    value = None
            snapshots[side] = value
        return snapshots[side]

    for trace in items:
        if not isinstance(trace, dict):
            continue
        side = str(trace.get("side") or "").upper()
        if side not in (CE, PE):
            continue
        phase2 = trace.get("phase2") or {}
        outcome = str(phase2.get("outcome") or "pending")
        setup_id = str(trace.get("id") or "")
        trigger = _finite(phase2.get("trigger_level"))
        chart_stop, chart_target = _chart_levels(side, trigger, gate_cfg)

        if outcome == "pending" and isinstance(phase2.get("armed"), dict):
            current = trace.get("phase3_current")
            if isinstance(current, dict) and str(current.get("gate") or "") == "PASS":
                gate = _GateView(current, mode)
                plan = build_option_trade_plan(
                    OptionSetup(
                        setup_id=setup_id,
                        side=side,
                        stage=OPTION_STAGE_ARMED,
                        trigger=trigger,
                        session=str(trace.get("date") or ""),
                        variant=variant,
                        chart_stop=chart_stop,
                        chart_target=chart_target,
                        active=True,
                        gate_source=str(current.get("source") or "none"),
                        gate_snapshot_id=(
                            f"{setup_id}|armed|{current.get('observed_at') or ''}"
                        ),
                        oi_reference_strike=gate.ref_strike,
                    ),
                    gate,
                    snapshot_for(side),
                    gate_cfg,
                    selection_cfg,
                    now,
                )
                trace["option_plan_armed"] = plan.to_dict()
                trace["option_plan_armed_current"] = plan.to_dict()

        gate_snapshot = trace.get("phase3")
        if (
            outcome == "triggered"
            and isinstance(gate_snapshot, dict)
            and str(gate_snapshot.get("gate") or "") == "PASS"
            and str(gate_snapshot.get("source") or "") == "live"
        ):
            gate = _GateView(gate_snapshot, mode)
            paper = trace.get("paper") or {}
            plan = build_option_trade_plan(
                OptionSetup(
                    setup_id=setup_id,
                    side=side,
                    stage=OPTION_STAGE_TRIGGER,
                    trigger=trigger,
                    session=str(trace.get("date") or ""),
                    variant=variant,
                    chart_stop=_finite(paper.get("stop")) or chart_stop,
                    chart_target=_finite(paper.get("target")) or chart_target,
                    active=True,
                    gate_source=str(gate_snapshot.get("source") or "none"),
                    gate_snapshot_id=(
                        f"{setup_id}|trigger|{gate_snapshot.get('observed_at') or ''}"
                    ),
                    oi_reference_strike=gate.ref_strike,
                ),
                gate,
                snapshot_for(side),
                gate_cfg,
                selection_cfg,
                now,
            )
            trace["option_plan_trigger"] = plan.to_dict()


def _build_track_preview(
    *,
    frame: pd.DataFrame,
    session_start: int,
    last_date: date | None,
    ladder: Ladder | None,
    variant: str,
    revision: int,
    ladder_overrides: Any,
    gate_rows: Sequence[OIRow],
    gate_cfg: Nifty3PConfig,
    forming: dict,
    now: datetime,
    chain: Any = None,
) -> dict | None:
    """Run the Phase-2 machine on the forming bar for intrabar early alerts.

    The live desk normally drops the still-forming 5-minute candle; this run
    keeps it (as if it had closed at the current price) and returns only the
    lifecycle events/traces that belong to that bar, tagged ``forming``. It is
    an *unconfirmed preview*: the forming bar can still close differently.
    """
    if frame is None or frame.empty or ladder is None or last_date is None:
        return None
    try:
        preview_pattern, build_ms = _pattern_for(
            frame,
            "live-preview",
            variant=variant,
            revision=int(revision or 0),
            ladder_overrides=ladder_overrides,
        )
    except Exception:  # noqa: BLE001 - preview failures must not break the desk
        _LOG.warning("Intrabar preview run failed", exc_info=True)
        return None
    bars_session = frame.iloc[int(session_start):].reset_index(drop=True)
    if bars_session.empty:
        return None
    states_session = [
        state for state in preview_pattern.states if int(state.idx) >= int(session_start)
    ]
    if len(states_session) > len(bars_session):
        states_session = states_session[: len(bars_session)]
    state = states_session[-1] if states_session else None
    forming_index = len(bars_session) - 1

    try:
        signals_today = [
            signal
            for signal in preview_pattern.signals
            if signal.signal_time.date() == last_date
        ]
    except Exception:  # noqa: BLE001
        signals_today = []
    trades_today: list[Trade] = []
    if signals_today:
        try:
            cfg = Nifty3PConfig(oi_mode=OI_MODE_OFF)
            trades_today = simulate_trade_outcomes(signals_today, frame, cfg)
        except Exception:  # noqa: BLE001
            _LOG.warning("Intrabar preview trade simulation failed", exc_info=True)
            trades_today = []

    events = _events_for_states(
        states_session,
        bars_session,
        signals_today,
        start_local=int(session_start),
        ladder=ladder,
        variant=variant,
    )
    forming_events = [
        event
        for event in events
        if int(event.get("i") or 0) == forming_index
        and int(event.get("phase") or 0) == 2
        and str(event.get("side") or "") in {CE, PE}
    ]

    trace_payload = empty_trace_payload(
        session_date=last_date,
        oi_threshold=float(getattr(gate_cfg, "oi_threshold", 0.0) or 0.0),
        variant=variant,
    )
    built_ids: set[str] = set()
    try:
        trace_payload = build_setup_traces(
            events,
            bars_session,
            ladder,
            session_date=last_date,
            gate_rows=gate_rows,
            gate_cfg=gate_cfg,
            signals=signals_today,
            trades=trades_today,
            start_local=int(session_start),
            latest_local=forming_index,
            trig_buf=float(getattr(gate_cfg, "trig_buf", 0.0)),
            variant=variant,
        )
        built_ids = {
            str(item.get("id") or "")
            for item in trace_payload.get("items") or []
            if isinstance(item, dict)
        }
        trace_payload["oi_threshold"] = float(
            getattr(gate_cfg, "oi_threshold", 0.0) or 0.0
        )
        # Inherit the already-frozen breakout/armed OI snapshots from the
        # session store so the early alert can compare "at breakout" with
        # "now" even though this preview run just captured both.
        _attach_option_plans(
            trace_payload,
            chain=chain,
            session_date=last_date,
            variant=variant,
            now=now,
            gate_cfg=gate_cfg,
        )
        trace_payload = merge_live_traces(
            trace_payload, persist=False, variant=variant
        )
    except Exception:  # noqa: BLE001
        _LOG.warning("Intrabar preview trace build failed", exc_info=True)

    forming_items: list[dict] = []
    observed_at = _iso(now)
    for item in trace_payload.get("items") or []:
        if not isinstance(item, dict):
            continue
        # ``merge_live_traces`` can append stored traces that this preview run
        # did not build (e.g. an older session slot). They are closed-bar
        # evidence, never a forming-bar preview: skip them or a bar-index
        # coincidence could mislabel an old setup as "forming".
        if str(item.get("id") or "") not in built_ids:
            continue
        phase2 = item.get("phase2") or {}
        stage = ""
        for key in ("trigger", "armed", "breakout"):
            node = phase2.get(key)
            if isinstance(node, dict) and node.get("bar") == forming_index:
                stage = key
                break
        if not stage:
            continue
        item["forming"] = stage
        item["forming_of"] = str(forming.get("time") or "")
        item["observed_at"] = observed_at
        forming_items.append(item)

    phase2_view: dict[str, dict] = {}
    last_events: dict[str, dict] = {}
    for side in (CE, PE):
        side_event = None
        for event in forming_events:
            if str(event.get("side") or "") == side:
                side_event = event
        if side_event is not None:
            last_events[side] = side_event
        phase2_view[side.lower()] = _phase2_side(
            state,
            side,
            side_event,
            trig_buf=float(getattr(gate_cfg, "trig_buf", 1.0)),
        )

    signal_rows = []
    for signal in signals_today:
        if int(getattr(signal, "signal_idx", -1)) != forming_index:
            continue
        signal_rows.append(
            {
                "side": signal.side,
                "time": signal.signal_time.strftime("%H:%M"),
                "level": round(float(signal.level), 2),
                "entry": round(float(signal.entry), 2),
                "stop": round(float(signal.stop), 2),
                "target": round(float(signal.target), 2),
                "risk": round(float(signal.risk), 2),
                "variant": variant,
            }
        )

    return {
        "variant": variant,
        "build_ms": round(float(build_ms), 2),
        "forming": dict(forming),
        "events": _wire_events(forming_events, limit=MAX_EVENTS),
        "phase2": phase2_view,
        "phase2_raw": _preview_phase2_raw(state),
        "signals": signal_rows,
        "items": forming_items,
        "counts": trace_counts(forming_items),
    }


def live_payload(
    force: bool = False,
    oi_threshold: Any = DEFAULT_LIVE_OI_THRESHOLD,
    tracks: Any = None,
    *,
    preview: bool = False,
) -> dict:
    """Current live-desk snapshot: ticker, chart, chain, phases, paper, events.

    Args:
        force: force a network refresh even outside market hours.
        oi_threshold: live Phase-3 OI diff threshold in lakh contracts
            (12 or 15; default 12).
        tracks: enabled Phase-1 tracks (``auto`` / ``curated``); defaults to
            ``settings.nifty_level_tracks``.
        preview: also evaluate the still-forming 5-minute bar and return the
            Phase-2 preview under ``preview`` (used by the notifier for live
            alerts; the chatty UI path leaves it off).

    Never raises; failures are reported as ``{"ok": False, "error": ...}`` with
    the rest of the shape intact.
    """
    threshold = _normalise_live_oi_threshold(oi_threshold)
    try:
        return _json_safe(
            _live_payload(
                bool(force),
                threshold,
                tracks=tracks,
                preview_enabled=bool(preview),
            )
        )
    except Exception as exc:  # noqa: BLE001 - the API must never 500 on data
        _LOG.exception("Live desk payload failed; returning the degraded payload")
        payload = _empty_live_payload(
            f"{type(exc).__name__}: {exc}",
            market_open=_market_open(),
            token_found=token_status() == "found",
            oi_threshold=threshold,
            tracks=tracks,
        )
        return _json_safe(payload)


def _live_payload(
    force: bool,
    oi_threshold: Any = DEFAULT_LIVE_OI_THRESHOLD,
    *,
    tracks: Any = None,
    preview_enabled: bool = False,
) -> dict:
    threshold = _normalise_live_oi_threshold(oi_threshold)
    now = datetime.now(IST)
    market_open = _market_open(now)
    token_found = token_status() == "found"
    fetch = bool(force or market_open)

    frame, frame_source = _live_frame(fetch, force=bool(force))

    expiry_candidates = _ensure_expiries(force=force) if token_found else []
    expiry = nearest_expiry(expiry_candidates) if expiry_candidates else None

    chain_live = False
    chain = _current_chain()
    error_at = _chain_error_at()
    retry_ok = (
        force
        or error_at is None
        or (now - error_at).total_seconds() >= _CHAIN_ERROR_RETRY_SECONDS
    )
    if token_found and retry_ok and (fetch or chain is None):
        fetched_chain = _fetch_chain(expiry)
        if fetched_chain is not None:
            chain = fetched_chain
            chain_live = True
        else:
            chain = _current_chain()
    if (frame is None or frame.empty) and chain is None:
        payload = _empty_live_payload(
            "No NIFTY candle cache or option-chain snapshot is available yet.",
            market_open=market_open,
            token_found=token_found,
            oi_threshold=threshold,
            tracks=tracks,
        )
        payload["sessions"] = _session_meta(frame)
        return payload

    last_close = None
    if frame is not None and len(frame):
        last_close = _finite(frame["close"].iloc[-1])

    closed_frame = frame
    if frame is not None and len(frame) and market_open:
        last_ts = frame["timestamp"].iloc[-1]
        try:
            if last_ts + pd.Timedelta(minutes=5) > now:
                closed_frame = frame.iloc[:-1].reset_index(drop=True)
        except Exception:  # noqa: BLE001
            closed_frame = frame
    if closed_frame is None or closed_frame.empty:
        closed_frame = frame

    last_date: date | None = None
    if closed_frame is not None and len(closed_frame):
        last_date = closed_frame["timestamp"].iloc[-1].date()

    # The still-forming 5-minute bar is normally dropped from the state machine
    # (``closed_frame`` above), which is why a bar-close alert is always at
    # least one bar late. When ``preview`` is requested we also evaluate that
    # forming bar so the notifier can alert intrabar.
    forming: dict[str, Any] | None = None
    if (
        preview_enabled
        and market_open
        and frame is not None
        and len(frame)
        and last_date is not None
        and last_date == now.date()
        and closed_frame is not None
        and len(closed_frame) < len(frame)
    ):
        try:
            bar_ts = frame["timestamp"].iloc[-1]
            bar_row = frame.iloc[-1]
            minutes_in = max(
                0.0, min(300.0, (now - bar_ts).total_seconds())
            )
            forming = {
                "time": bar_ts.strftime("%H:%M"),
                "epoch": _epoch(bar_ts),
                "open": _finite(bar_row["open"]),
                "high": _finite(bar_row["high"]),
                "low": _finite(bar_row["low"]),
                "close": _finite(bar_row["close"]),
                "observed_at": _iso(now),
                "progress": round(minutes_in / 300.0, 3),
            }
        except Exception:  # noqa: BLE001 - a preview must never break the desk
            forming = None

    session = _empty_frame()
    day_high = None
    day_low = None
    prev_close = None
    if frame is not None and len(frame) and last_date is not None:
        session = frame[frame["timestamp"].dt.date == last_date]
        if len(session):
            day_high = _finite(session["high"].max())
            day_low = _finite(session["low"].min())
        prior = closed_frame[closed_frame["timestamp"].dt.date < last_date]
        if len(prior):
            prev_close = _finite(prior["close"].iloc[-1])

    # Decide the provenance of the OI snapshot before picking the hero spot: a
    # stale or cross-session cached chain must never override the trusted
    # candle feed (it is only a fallback when no candle close exists).
    chain_at = chain.fetched_at if chain is not None else None
    chain_age = (now - chain_at).total_seconds() if chain_at is not None else None
    chain_stale = bool(
        market_open
        and chain_age is not None
        and chain_age > _LIVE_OI_MAX_AGE_SECONDS
    )
    chain_session_mismatch = bool(
        chain_at is not None
        and last_date is not None
        and chain_at.date() != last_date
    )
    chain_spot = _finite(chain.spot) if chain is not None else None
    spot: float | None = None
    spot_source: str | None = None
    if chain_spot is not None and not chain_stale and not chain_session_mismatch:
        spot, spot_source = chain_spot, "chain"
    elif last_close is not None:
        spot, spot_source = last_close, "candle"
    elif chain_spot is not None:
        spot, spot_source = chain_spot, "chain"

    candle_stale = False
    if market_open and frame is not None and len(frame):
        try:
            candle_age = (now - frame["timestamp"].iloc[-1]).total_seconds()
            candle_stale = candle_age > _LIVE_CANDLE_MAX_AGE_SECONDS
        except Exception:  # noqa: BLE001 - a mixed-clock frame must not break the desk
            candle_stale = False

    enabled_tracks = _normalise_tracks(tracks)
    multi_track = len(enabled_tracks) > 1
    auto_ladder = _auto_ladder_for(closed_frame, last_date)

    track_data: dict[str, dict] = {}
    if closed_frame is not None and len(closed_frame) and last_date is not None:
        for variant in enabled_tracks:
            overrides = None
            revision = 0
            if variant == TRACK_CURATED:
                # The level store is a strict read (S1/S14): a corrupt or
                # newer-version file must fail closed for mutations, but a desk
                # read only loses the curated track - never the whole payload.
                try:
                    curated = nifty_levels.curated_ladder(last_date, auto_ladder, persistent=True)
                    if curated is not None:
                        # Read the revision *after* a possible seed so the cached
                        # run matches the ladder the UI receives.
                        revision = nifty_levels.current_revision()
                except Exception:  # noqa: BLE001 - degrade to the auto track
                    _LOG.warning(
                        "Curated level store unavailable; omitting the curated track",
                        exc_info=True,
                    )
                    curated = None
                if curated is None:
                    continue
                overrides = {last_date: curated}
            pattern, build_ms = _pattern_for(
                closed_frame,
                "live",
                variant=variant,
                revision=revision,
                ladder_overrides=overrides,
            )
            state = pattern.states[-1] if pattern.states else None
            ladder = pattern.ladders.get(last_date)
            signals_today: list[Signal] = [
                signal
                for signal in pattern.signals
                if signal.signal_time.date() == last_date
            ]

            trades_today: list[Trade] = []
            if signals_today:
                try:
                    trades_today = simulate_trade_outcomes(
                        signals_today,
                        closed_frame,
                        Nifty3PConfig(oi_mode=OI_MODE_OFF),
                    )
                except Exception:  # noqa: BLE001
                    _LOG.warning("Live trade simulation failed", exc_info=True)
                    trades_today = []

            realized = 0.0
            open_trade: Trade | None = None
            closed_trades: list[Trade] = []
            last_global = len(closed_frame) - 1
            for trade in trades_today:
                # ``end_of_data`` is the engine's mark-to-market sentinel for a
                # position that never hit its stop/target; it is still open, so
                # it belongs on the "Open Trade" card and not in realised R.
                if trade.exit_idx <= last_global and trade.reason != "end_of_data":
                    realized += trade.r_multiple
                    closed_trades.append(trade)
                elif open_trade is None:
                    open_trade = trade

            events: list[dict] = []
            bars_session = _empty_frame()
            session_start = 0
            positions = np.flatnonzero(
                (closed_frame["timestamp"].dt.date == last_date).to_numpy()
            )
            if len(positions):
                session_start = int(positions[0])
                # The pattern cache may hold only the latest build windows, so
                # select states by their global bar index rather than position.
                states_session = [
                    item for item in pattern.states if int(item.idx) >= session_start
                ]
                bars_session = closed_frame.iloc[session_start:].reset_index(drop=True)
                if len(states_session) > len(bars_session):
                    states_session = states_session[: len(bars_session)]
                events = _events_for_states(
                    states_session,
                    bars_session,
                    signals_today,
                    start_local=session_start,
                    ladder=ladder,
                    variant=variant,
                )

            last_phase2_events: dict[str, dict] = {}
            for side in (CE, PE):
                chosen = _last_phase2_event(events, side)
                if chosen is not None:
                    last_phase2_events[side] = chosen

            track_data[variant] = {
                "variant": variant,
                "pattern": pattern,
                "build_ms": float(build_ms),
                "state": state,
                "ladder": ladder,
                "signals": signals_today,
                "trades": trades_today,
                "open_trade": open_trade,
                "realized": realized,
                "closed_trades": closed_trades,
                "events": events,
                "bars_session": bars_session,
                "session_start": session_start,
                "last_phase2_events": last_phase2_events,
                # Reused by the intrabar preview run (same ladder/revision).
                "preview_overrides": overrides,
                "preview_revision": revision,
            }

    chart_session = frame.tail(MAX_CHART_BARS) if frame is not None else _empty_frame()
    chart = _chart_payload(
        chart_session,
        [
            {
                "variant": variant,
                "ladder": data["ladder"],
                "signals": data["signals"],
                "open_trade": data["open_trade"],
            }
            for variant, data in track_data.items()
        ],
        spot=spot,
        multi=multi_track,
    )

    chain_frame = _live_chain_view(chain)
    chain_note = ""
    chain_expiry = chain.expiry if chain is not None else expiry
    chain_source = "none"
    gate_frame = _empty_frame()
    if chain is not None and not chain_frame.empty:
        chain_source = "stale" if chain_stale else ("live" if chain_live else "cache")
        if not chain_stale and not chain_session_mismatch:
            gate_frame = chain_frame
        chain_note = (
            ("Stale chain" if chain_stale else "Live chain" if chain_live else "Cached chain")
            + f" · {chain.expiry} · OI in lakh contracts"
        )
        if chain_session_mismatch:
            chain_note += " · candle session differs"
    elif spot is not None:
        step_now = 37
        if len(session):
            step_now = max(0, min(74, len(session) - 1))
        synthetic_frame = _synthetic_oi_table(
            spot,
            base_oi=50.0,
            base_iv=0.15,
            scenario="mixed",
            step=step_now,
        )
        chain_source = "synthetic"
        chain_expiry = expiry
        chain_note = "Synthetic OI · Mixed (live chain unavailable)"
    else:
        chain_note = "No OI snapshot yet."

    if chain is not None and not chain_frame.empty:
        chain_payload = _chain_payload(
            chain_frame,
            # The ladder is anchored to the snapshot's own underlying, not the
            # hero spot: a stale/mismatched chain still has to mark its own ATM
            # strike against the strikes it actually carries.
            spot=chain_spot if chain_spot is not None else spot,
            expiry=chain.expiry,
            note=chain_note,
            call_total=chain.total_call_oi,
            put_total=chain.total_put_oi,
            pcr=chain.pcr,
            max_pain=chain.max_pain,
        )
    elif spot is not None and chain_source == "synthetic":
        chain_payload = _chain_payload(
            synthetic_frame,
            spot=spot,
            expiry=None,
            note=chain_note,
            default_iv_pct=15.0,
        )
    else:
        chain_payload = _empty_chain(spot=None, expiry=expiry, note=chain_note)

    chain_payload["source"] = chain_source
    chain_payload["as_of"] = _iso(chain_at)

    gate_rows = _rows_from_frame(gate_frame)
    gate_cfg = Nifty3PConfig(
        oi_mode=OI_MODE_LADDER,
        oi_threshold=threshold,
        oi_strike_band=DEFAULT_OI_BAND,
    )
    for variant, data in track_data.items():
        state = data["state"]
        ladder = data["ladder"]
        pattern = data["pattern"]
        last_phase2_events = data["last_phase2_events"]
        ce_gate, pe_gate = _gate_for_state(state, gate_rows, gate_cfg, spot)
        # After a setup expires / invalidates / triggers, the state machine is
        # idle but the desk still wants to know what Phase 3 thinks about that
        # last level. Evaluate the same live ladder against it and mark the
        # payload as a "last setup" reading.
        if ce_gate is None:
            ce_anchor = _last_setup_gate_anchor(CE, last_phase2_events.get(CE), gate_cfg)
            if ce_anchor is not None and gate_rows:
                ce_gate = evaluate_oi_gate(CE, ce_anchor, gate_cfg, gate_rows)
        if pe_gate is None:
            pe_anchor = _last_setup_gate_anchor(PE, last_phase2_events.get(PE), gate_cfg)
            if pe_anchor is not None and gate_rows:
                pe_gate = evaluate_oi_gate(PE, pe_anchor, gate_cfg, gate_rows)

        # ``build_ms`` is reported per session so the figure does not grow with
        # the length of the local cache.
        session_count = len(getattr(pattern, "ladders", {}) or {})
        build_ms_per_session = data["build_ms"] / float(session_count or 1)
        data["build_ms_per_session"] = build_ms_per_session
        phases = _phases_payload(
            ladder,
            state,
            gate_rows,
            spot,
            gate_cfg,
            build_ms_per_session,
            ce_gate,
            pe_gate,
            last_events=last_phase2_events,
        )
        if chain_source in {"synthetic", "stale", "none"} or chain_session_mismatch:
            if chain_session_mismatch:
                reason = "OI and candle sessions differ; Phase-3 validation paused."
            elif chain_source == "stale":
                reason = "OI snapshot is stale; Phase-3 validation paused."
            elif chain_source == "synthetic":
                reason = "Live OI unavailable; synthetic chain is illustrative."
            else:
                reason = "OI snapshot unavailable."
            for side in (CE, PE):
                phases["phase3"][side.lower()]["detail"] = reason
        data["phases"] = phases

        if preview_enabled and forming is not None:
            data["preview"] = _build_track_preview(
                frame=frame,
                session_start=int(data.get("session_start") or 0),
                last_date=last_date,
                ladder=data["ladder"],
                variant=variant,
                revision=int(data.get("preview_revision") or 0),
                ladder_overrides=data.get("preview_overrides"),
                gate_rows=gate_rows,
                gate_cfg=gate_cfg,
                forming=forming,
                now=now,
                chain=chain,
            )

        # A compact live-gate snapshot gives Phase 3 its own log section even
        # when no signal fired today (live OI is only available as a snapshot).
        events = data["events"]
        bars_session = data["bars_session"]
        if len(bars_session):
            latest_local = len(bars_session) - 1
            try:
                latest_stamp = bars_session["timestamp"].iloc[-1].strftime("%H:%M")
            except Exception:  # noqa: BLE001
                latest_stamp = ""
            for side in (CE, PE):
                gate_payload = phases["phase3"][side.lower()]
                if (
                    gate_payload.get("scope") == "none"
                    and side not in last_phase2_events
                ):
                    continue
                text = (
                    f"{side} live OI gate {gate_payload['gate']}"
                    f" · {gate_payload['detail']}"
                )
                events.append(
                    _event(
                        latest_local,
                        latest_stamp,
                        "gate",
                        side,
                        text,
                        phase=3,
                        status=str(gate_payload["gate"]),
                        variant=variant,
                    )
                )
            events.sort(
                key=lambda item: (item["i"], item["time"], item.get("variant", ""))
            )

    # Intrabar preview: lifecycle events that only exist on the still-forming
    # 5-minute bar, per track. This is what lets the notifier alert seconds
    # after a level reclaim / pullback instead of waiting for the bar to close.
    preview_payload: dict[str, Any] | None = None
    if preview_enabled:
        preview_tracks: dict[str, dict] = {}
        preview_items: list[dict] = []
        for variant, data in track_data.items():
            track_preview = data.get("preview")
            if not isinstance(track_preview, dict):
                continue
            preview_tracks[variant] = track_preview
            preview_items.extend(track_preview.get("items") or [])
        preview_items.sort(
            key=lambda item: (
                str(
                    ((item.get("phase2") or {}).get("breakout") or {}).get("time")
                    or ""
                ),
                int(item.get("seq") or 0),
                str(item.get("id") or ""),
            )
        )
        preview_payload = {
            "ok": bool(forming is not None and preview_tracks),
            "session_date": last_date.isoformat() if last_date else None,
            "forming": forming,
            "observed_at": _iso(now),
            "engine": _preview_engine_params(),
            "tracks": preview_tracks,
            "items": preview_items,
            "counts": trace_counts(preview_items),
        }

    # Correlated Phase 1 → 2 → 3 traces, per track. The trace store keeps the
    # first live gate snapshot captured for each trigger; live OI is a
    # snapshot endpoint, so a later recomputation would not be the trigger-time
    # gate. Auto and Curated persist in separate slots.
    for variant, data in track_data.items():
        events = data["events"]
        bars_session = data["bars_session"]
        trace_payload = empty_trace_payload(
            session_date=last_date,
            oi_threshold=threshold,
            variant=variant,
        )
        if len(bars_session) and last_date is not None:
            trace_payload = build_setup_traces(
                events,
                bars_session,
                data["ladder"],
                session_date=last_date,
                gate_rows=gate_rows,
                gate_cfg=gate_cfg,
                signals=data["signals"],
                trades=data["trades"],
                start_local=data["session_start"],
                latest_local=len(bars_session) - 1,
                trig_buf=float(getattr(gate_cfg, "trig_buf", 0.0)),
                variant=variant,
            )
            trace_payload["oi_threshold"] = threshold
            trace_payload["data_source"] = frame_source
            persist_traces = frame_source == "live" or (
                last_date is not None
                and last_date == now.date()
                and bool(len(bars_session))
            )
            _attach_option_plans(
                trace_payload,
                chain=chain,
                session_date=last_date,
                variant=variant,
                now=now,
                gate_cfg=gate_cfg,
            )
            trace_payload = merge_live_traces(
                trace_payload,
                persist=persist_traces,
                variant=variant,
            )
        data["traces"] = trace_payload

    combined_items: list[dict] = []
    by_variant: dict[str, dict] = {}
    updated_at: str | None = None
    for variant, data in track_data.items():
        trace_payload = data["traces"]
        combined_items.extend(trace_payload.get("items") or [])
        by_variant[variant] = trace_payload.get("counts") or trace_counts([])
        if trace_payload.get("updated_at"):
            updated_at = str(trace_payload["updated_at"])
    combined_items.sort(
        key=lambda item: (
            str(((item.get("phase2") or {}).get("breakout") or {}).get("time") or ""),
            int(item.get("seq") or 0),
            str(item.get("id") or ""),
        )
    )
    traces_payload = empty_trace_payload(
        session_date=last_date,
        oi_threshold=threshold,
        variant="combined",
    )
    traces_payload.update(
        {
            "items": combined_items,
            "counts": trace_counts(combined_items),
            "by_variant": by_variant,
            "updated_at": updated_at or _iso(now),
            "data_source": frame_source,
        }
    )

    # The ticker mirrors the chain ladder (live snapshot or synthetic fallback).
    pcr = chain_payload.get("pcr")
    max_pain = chain_payload.get("max_pain")

    change = None
    change_pct = None
    if spot is not None and prev_close is not None and prev_close != 0:
        change = spot - prev_close
        change_pct = change / prev_close * 100.0

    source = "live" if (frame_source == "live" or chain_live) else "cache"
    if market_open:
        status = "LIVE" if source == "live" else "CACHE"
    else:
        status = "CLOSED"

    as_of_source: Any = None
    if chain is not None:
        as_of_source = chain.fetched_at
    elif frame is not None and len(frame):
        as_of_source = frame["timestamp"].iloc[-1]
    if as_of_source is None:
        as_of_source = now
    try:
        as_of = as_of_source.strftime("%H:%M:%S") + " IST"
    except Exception:  # noqa: BLE001
        as_of = now.strftime("%H:%M:%S") + " IST"

    try:
        levels_state = (
            nifty_levels.levels_state(last_date, auto_ladder, spot, persistent=True)
            if last_date is not None and auto_ladder is not None
            else _empty_levels_state()
        )
    except Exception:  # noqa: BLE001 - a corrupt store must not blank the desk
        _LOG.warning(
            "Curated level state unavailable; sending an empty level state",
            exc_info=True,
        )
        levels_state = _empty_levels_state()
        levels_state["note"] = (
            "Level store unreadable; curated levels are unavailable."
        )

    combined_events: list[dict] = []
    for data in track_data.values():
        combined_events.extend(list(data["events"])[-MAX_EVENTS:])
    combined_events.sort(
        key=lambda item: (item["i"], item["time"], item.get("variant", ""))
    )

    primary_variant = next(
        (item for item in TRACK_ORDER if item in track_data),
        next(iter(track_data), None),
    )
    primary = track_data.get(primary_variant) if primary_variant else None
    empty_gate_cfg = Nifty3PConfig(
        oi_mode=OI_MODE_LADDER,
        oi_threshold=threshold,
        oi_strike_band=DEFAULT_OI_BAND,
    )
    phases = (
        primary["phases"]
        if primary is not None
        else _phases_payload(None, None, [], spot, empty_gate_cfg, 0.0)
    )
    paper = (
        _paper_payload(
            primary["open_trade"],
            primary["realized"],
            primary["closed_trades"],
            spot,
        )
        if primary is not None
        else _paper_payload(None, 0.0, [], spot)
    )

    tracks_payload: dict[str, Any] = {
        "enabled": [item for item in TRACK_ORDER if item in track_data],
        "order": [item for item in TRACK_ORDER if item in track_data],
    }
    for variant, data in track_data.items():
        ladder = data["ladder"]
        tracks_payload[variant] = {
            "variant": variant,
            "label": TRACK_LABELS.get(variant, variant),
            "enabled": True,
            "build_ms": round(float(data.get("build_ms_per_session") or 0.0), 2),
            "levels": {
                "count": len(getattr(ladder, "levels", []) or []),
                "items": [
                    {
                        "price": round(float(level.price), 2),
                        "tag": str(level.tag or ""),
                        "title": (
                            f"{str(level.tag or '').strip()} "
                            f"{float(level.price):,.2f}"
                        ).strip(),
                        "touches": int(level.touches),
                        "major": bool(level.major),
                        "locked": bool(getattr(level, "locked", False)),
                        "source": str(
                            getattr(level, "source", variant) or variant
                        ),
                        "origin": str(
                            getattr(level, "origin", "auto") or "auto"
                        ),
                    }
                    for level in (getattr(ladder, "levels", []) or [])
                ],
            },
            "signals": [
                {
                    "side": signal.side,
                    "time": signal.signal_time.strftime("%H:%M"),
                    "idx": int(signal.signal_idx),
                    "level": round(float(signal.level), 2),
                    "entry": round(float(signal.entry), 2),
                    "stop": round(float(signal.stop), 2),
                    "target": round(float(signal.target), 2),
                    "risk": round(float(signal.risk), 2),
                    "variant": variant,
                }
                for signal in data["signals"]
            ],
            "phases": data["phases"],
            "paper": _paper_payload(
                data["open_trade"],
                data["realized"],
                data["closed_trades"],
                spot,
            ),
            "trace_counts": data["traces"].get("counts") or trace_counts([]),
        }

    return {
        "ok": True,
        "generated_at": _iso(now),
        "source": source,
        "market_open": bool(market_open),
        "token_found": bool(token_found),
        "oi_gate": {
            "threshold": threshold,
            "options": [float(item) for item in LIVE_OI_THRESHOLD_OPTIONS],
            "default": DEFAULT_LIVE_OI_THRESHOLD,
            "label": "OI diff threshold (L)",
            "usable": bool(gate_rows),
        },
        "ticker": {
            "spot": _round_or_none(spot),
            "spot_source": spot_source,
            "change": _round_or_none(change),
            "change_pct": _round_or_none(change_pct),
            "day_high": _round_or_none(day_high),
            "day_low": _round_or_none(day_low),
            "vix": _round_or_none(_cached_vix_close()),
            "vix_as_of": _cached_vix_as_of(),
            "pcr": _round_or_none(pcr, 3),
            "max_pain": _round_or_none(max_pain),
            "expiry": None if chain_expiry is None else str(chain_expiry),
            "expiries": [str(item) for item in expiry_candidates],
            "as_of": as_of,
            "candle_as_of": _iso(frame["timestamp"].iloc[-1]) if frame is not None and len(frame) else None,
            "candle_source": frame_source,
            "candle_stale": bool(candle_stale),
            "oi_as_of": _iso(chain_at),
            "oi_source": chain_source,
            "status": status,
        },
        "chart": chart,
        "chain": chain_payload,
        "phases": phases,
        "paper": paper,
        "events": _wire_events(combined_events, limit=MAX_EVENTS * 2),
        "traces": traces_payload,
        "preview": preview_payload,
        "tracks": tracks_payload,
        "levels_state": levels_state,
        "sessions": _session_meta(frame),
    }


def levels_context(
    session_date: Any = None,
    spot: float | None = None,
    force: bool = False,
    source: str = "live",
) -> dict:
    """Auto ladder + spot for the Phase-1 level editor API.

    Returns the ``Ladder`` object (not JSON) under ``ladder``; the routes hand
    it to :mod:`services.nifty_levels` and serialise the resulting state.

    ``source="replay"`` reads the replay candle frame instead of the live desk
    feed, so Auto import candidates and new/edited price validation use the
    same candles the Replay Studio is showing. The price band
    anchor is that session's own last close, never the current live spot.
    """
    replay_source = str(source or "").strip().lower() == "replay"
    try:
        if replay_source:
            frame, data_source = _replay_frame()
        else:
            frame, data_source = _live_frame(bool(force), force=bool(force))
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "ladder": None,
            "session": None,
            "spot": spot,
            "source": "synthetic" if replay_source else "cache",
        }
    if frame is None or frame.empty:
        return {
            "ok": False,
            "error": "No NIFTY candles are available.",
            "ladder": None,
            "session": None,
            "spot": spot,
            "source": data_source,
        }
    last_date = frame["timestamp"].iloc[-1].date()
    session = (
        nifty_levels.normalise_session(session_date)
        if session_date
        else last_date.isoformat()
    )
    try:
        day = date.fromisoformat(session)
    except ValueError:
        return {
            "ok": False,
            "error": "Session must be YYYY-MM-DD.",
            "ladder": None,
            "session": session,
            "spot": spot,
            "source": data_source,
        }
    ladder = _auto_ladder_for(frame, day)
    if ladder is None:
        return {
            "ok": False,
            "error": "No auto ladder is available for that session.",
            "ladder": None,
            "session": session,
            "spot": spot,
            "source": data_source,
        }
    # A historical session must use its own close as the ±10 % band anchor;
    # the live close would reject levels that belong to that day's range.
    day_close: float | None = None
    try:
        day_rows = frame[frame["timestamp"].dt.date == day]
        if len(day_rows):
            day_close = _finite(day_rows["close"].iloc[-1])
    except Exception:  # noqa: BLE001 - fall back to the live close
        day_close = None
    reference = day_close if day_close is not None else _finite(frame["close"].iloc[-1])
    return {
        "ok": True,
        "session": session,
        "ladder": ladder,
        "spot": spot if spot is not None else reference,
        "source": data_source,
    }


def _options_payload(frame: pd.DataFrame, data_source: str = "cache") -> dict:
    return {
        "sessions": _session_meta(frame),
        "characters": [
            {"id": key, "label": label} for key, label in _CHARACTERS
        ],
        "scenarios": [
            {"id": key, "label": label} for key, label, _internal in _SCENARIOS
        ],
        "data_source": str(data_source),
    }


def replay_options() -> dict:
    """Session / character / scenario choices for the replay desk."""
    try:
        frame, data_source = _replay_frame()
        options = _options_payload(frame, data_source)
        if not options["sessions"]:
            return _json_safe(
                {
                    "ok": False,
                    "error": "No NIFTY 5-minute candles are available for replay.",
                    **options,
                }
            )
        return _json_safe({"ok": True, **options})
    except Exception as exc:  # noqa: BLE001
        return _json_safe(
            {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "sessions": [],
                "characters": [
                    {"id": key, "label": label} for key, label in _CHARACTERS
                ],
                "scenarios": [
                    {"id": key, "label": label} for key, label, _internal in _SCENARIOS
                ],
                "data_source": "cache",
            }
        )


def _replay_tracks(value: Any = None) -> list[str]:
    """Enabled Phase-1 tracks for a replay.

    Unlike the live desk, an omitted value does not read the saved settings:
    replay is a research view and defaults to the Auto ladder so simply opening
    it never seeds a curated level store for a historical session.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return [TRACK_AUTO]
    return nifty_levels.normalise_tracks(value)


def _replay_error(
    error: str,
    character: str,
    scenario: str,
    options: dict,
    *,
    oi_threshold: Any = DEFAULT_LIVE_OI_THRESHOLD,
    tracks: Any = None,
) -> dict:
    threshold = _normalise_live_oi_threshold(oi_threshold)
    enabled = _replay_tracks(tracks)
    return {
        "ok": False,
        "error": str(error),
        "session": None,
        "session_label": None,
        "character": character,
        "scenario": scenario,
        "oi_gate": {
            "threshold": threshold,
            "options": [float(item) for item in LIVE_OI_THRESHOLD_OPTIONS],
            "default": DEFAULT_LIVE_OI_THRESHOLD,
            "label": "OI diff threshold (L)",
            "usable": False,
        },
        "tracks": {"enabled": enabled, "order": enabled},
        "bars": [],
        "steps": [],
        "summary": {"trades": 0, "realized_r": 0.0, "bars": 0},
        "traces": empty_trace_payload(
            oi_threshold=threshold,
        ),
        "options": {"ok": False, **options},
        "data_source": options.get("data_source"),
    }


def _session_bar_rows(session: pd.DataFrame) -> list[dict]:
    rows: list[dict] = []
    seen: set[int] = set()
    for row in session.itertuples(index=False):
        try:
            stamp = _epoch(row.timestamp)
        except Exception:  # noqa: BLE001
            continue
        open_ = _finite(row.open)
        high = _finite(row.high)
        low = _finite(row.low)
        close = _finite(row.close)
        if None in (open_, high, low, close) or stamp in seen:
            continue
        seen.add(stamp)
        rows.append(
            {
                "time": int(stamp),
                "open": round(float(open_), 2),
                "high": round(float(high), 2),
                "low": round(float(low), 2),
                "close": round(float(close), 2),
            }
        )
    rows.sort(key=lambda item: item["time"])
    return rows


def _replay_marker_rows(
    built: dict,
    time_set: set[int],
    *,
    variant: str,
    show_variant: bool,
) -> list[tuple[int, dict]]:
    """``(local_bar, marker)`` pairs for one track's replay signals."""
    start = int(built["start"])
    bar_count = int(len(built["session"]))
    rows: list[tuple[int, dict]] = []
    for signal in built["signals"]:
        local = int(signal.signal_idx) - start
        if local < 0 or local >= bar_count:
            continue
        try:
            stamp = _epoch(signal.signal_time)
        except Exception:  # noqa: BLE001
            continue
        if stamp not in time_set:
            continue
        marker = _markers_for_signals(
            [signal], {stamp}, variant=variant, show_variant=show_variant
        )
        if marker:
            rows.append((local, marker[0]))
    rows.sort(key=lambda item: item[0])
    return rows


def _cached_replay_build(
    frame: pd.DataFrame,
    day: date,
    scenario_key: str,
    threshold: float,
    band: float,
    variant: str,
    revision: int,
    overrides: Any,
    pattern: Any,
    cfg: Nifty3PConfig,
    oi_chains: list[dict] | None = None,
    oi_signature: str = "synthetic",
) -> dict:
    """Per-track replay build, cached on every knob that changes the result."""
    key = (
        str(day),
        str(scenario_key),
        round(float(threshold), 2),
        round(float(band), 2),
        str(variant),
        int(revision or 0),
        _ladder_overrides_signature(overrides),
        _frame_signature(frame),
        oi_signature,
    )
    with _CACHE_LOCK:
        hit = _REPLAY_CACHE.get(key)
    if hit is not None and time.time() - hit.get("_cached_at", 0.0) < _REPLAY_CACHE_TTL:
        return hit
    built = _build_replay(
        frame,
        day,
        scenario_key,
        threshold,
        band,
        cfg,
        pattern=pattern,
        variant=variant,
        oi_chains=oi_chains,
    )
    if built:
        built["_cached_at"] = time.time()
        with _CACHE_LOCK:
            _cache_put(_REPLAY_CACHE, key, built, limit=16)
    return built


def replay_payload(
    session_date: str | None = None,
    character: str = "all",
    scenario: str = "mixed",
    *,
    oi_threshold: Any = DEFAULT_LIVE_OI_THRESHOLD,
    tracks: Any = None,
    oi_source: str = "auto",
    oi_expiry: str | None = None,
    oi_refresh: bool = False,
) -> dict:
    """Bar-by-bar replay payload for one session.

    Mirrors the live desk's Phase-1/2/3 configuration: ``tracks`` selects the
    Phase-1 ladders (curated edits for the replayed session are honoured) and
    ``oi_threshold`` the Phase-3 OI gate. ``steps`` always has one entry per bar
    in ``bars``; the client appends ``bars[: i + 1]`` to the chart as the replay
    advances.
    """
    try:
        return _json_safe(
            _replay_payload(
                session_date,
                character,
                scenario,
                oi_threshold=oi_threshold,
                tracks=tracks,
                oi_source=oi_source, oi_expiry=oi_expiry, oi_refresh=oi_refresh,
            )
        )
    except Exception as exc:  # noqa: BLE001
        character_id = _normalise_character(character)
        scenario_id, _internal = _normalise_scenario(scenario)
        try:
            options = _options_payload(_empty_frame(), "cache")
        except Exception:  # noqa: BLE001
            options = {
                "sessions": [],
                "characters": [
                    {"id": key, "label": label} for key, label in _CHARACTERS
                ],
                "scenarios": [
                    {"id": key, "label": label} for key, label, _internal in _SCENARIOS
                ],
            }
        payload = _replay_error(
            f"{type(exc).__name__}: {exc}",
            character_id,
            scenario_id,
            options,
            oi_threshold=oi_threshold,
            tracks=tracks,
        )
        return _json_safe(payload)


def _replay_payload(
    session_date: str | None,
    character: str,
    scenario: str,
    *,
    oi_threshold: Any = DEFAULT_LIVE_OI_THRESHOLD,
    tracks: Any = None,
    oi_source: str = "auto",
    oi_expiry: str | None = None,
    oi_refresh: bool = False,
) -> dict:
    character_id = _normalise_character(character)
    scenario_id, scenario_key = _normalise_scenario(scenario)
    threshold = _normalise_live_oi_threshold(oi_threshold)
    enabled_tracks = _replay_tracks(tracks)
    frame, data_source = _replay_frame()
    options = _options_payload(frame, data_source)
    error_kwargs = {
        "oi_threshold": threshold,
        "tracks": enabled_tracks,
    }
    if frame is None or frame.empty:
        return _replay_error(
            "No NIFTY 5-minute candles are available for replay.",
            character_id,
            scenario_id,
            options,
            **error_kwargs,
        )

    daily = _session_character_table(frame)
    if session_date:
        # An explicitly requested session must exist: silently replaying a
        # different day would present the wrong history as the answer (a
        # rolled-out bookmark or stale tab must fail loudly, not substitute).
        try:
            requested_day = date.fromisoformat(str(session_date).strip()[:10])
        except ValueError:
            return _replay_error(
                f"Session must be a YYYY-MM-DD date (got {session_date!r}).",
                character_id,
                scenario_id,
                options,
                **error_kwargs,
            )
        if requested_day not in set(daily.index):
            return _replay_error(
                f"No candles for the requested session ({requested_day.isoformat()}).",
                character_id,
                scenario_id,
                options,
                **error_kwargs,
            )
        day = requested_day
    else:
        day = _select_day(daily, None, character_id)
    if day is None:
        return _replay_error(
            "No session matched the requested date / character.",
            character_id,
            scenario_id,
            options,
            **error_kwargs,
        )

    replay_session = frame[frame["timestamp"].dt.date == day].reset_index(drop=True)
    try:
        recorded_oi = nifty_option_archive.session_snapshots(day)
    except Exception:  # a missing/corrupt recording archive must not blank history
        _LOG.warning("Could not read recorded OI for %s", day, exc_info=True)
        recorded_oi = []
    try:
        replay_oi = nifty_historical_oi.resolve(
            day, replay_session, source=oi_source, expiry=oi_expiry,
            refresh=oi_refresh, recorded=recorded_oi,
            allow_network=token_status() == "found", genuine_candles=data_source != "synthetic",
        )
    except nifty_historical_oi.HistoryError as exc:
        return _replay_error(str(exc), character_id, scenario_id, options, **error_kwargs)
    real_chains = ([replay_oi.chain_for_bar(stamp) for stamp in replay_session["timestamp"]]
                   if replay_oi.source != "synthetic" else None)

    band = DEFAULT_OI_BAND
    auto_ladder = _auto_ladder_for(frame, day)
    cfg = Nifty3PConfig(oi_mode=OI_MODE_OFF)
    try:
        shared_levels = nifty_levels.levels_state(
            day, auto_ladder, float(replay_session["close"].iloc[-1]), persistent=True,
        )
    except Exception:  # noqa: BLE001 - Auto replay survives an unreadable store
        shared_levels = _empty_levels_state()
        shared_levels["note"] = "Saved Curated levels are unavailable."
    track_data: dict[str, dict] = {}
    for variant in enabled_tracks:
        overrides = None
        revision = 0
        if variant == TRACK_CURATED:
            # The level store is a strict read: a corrupt file must fail closed
            # for mutations, while a replay read only loses the curated track.
            try:
                curated = nifty_levels.curated_ladder(day, auto_ladder, persistent=True)
                if curated is not None:
                    # Read the revision *after* a possible seed so the cached
                    # run matches the ladder the editor receives.
                    revision = nifty_levels.current_revision()
            except Exception:  # noqa: BLE001 - degrade to the auto track
                _LOG.warning(
                    "Curated level store unavailable; omitting the curated replay track",
                    exc_info=True,
                )
                curated = None
            if curated is None:
                continue
            overrides = {day: curated}
        try:
            pattern, pattern_ms = _pattern_for(
                frame,
                "replay",
                variant=variant,
                revision=revision,
                ladder_overrides=overrides,
            )
        except Exception:  # noqa: BLE001 - one track must not blank the replay
            _LOG.warning(
                "Replay pattern run failed for the %s track", variant, exc_info=True
            )
            continue
        built = _cached_replay_build(
            frame,
            day,
            scenario_key,
            threshold,
            band,
            variant,
            revision,
            overrides,
            pattern,
            cfg,
            oi_chains=real_chains, oi_signature=replay_oi.signature,
        )
        if not built:
            continue
        track_data[variant] = {
            "variant": variant,
            "pattern": pattern,
            "pattern_ms": float(pattern_ms),
            "built": built,
            "ladder": built["ladder"],
            "revision": int(revision),
            "overrides": overrides,
        }
    if not track_data:
        return _replay_error(
            f"No candles for the selected session ({day.isoformat()}).",
            character_id,
            scenario_id,
            options,
            **error_kwargs,
        )

    primary_variant = next(
        (item for item in TRACK_ORDER if item in track_data),
        next(iter(track_data)),
    )
    multi_track = len(track_data) > 1
    primary_built = track_data[primary_variant]["built"]
    session: pd.DataFrame = primary_built["session"]
    bar_count = int(len(session))
    if bar_count < 1:
        return _replay_error(
            f"No candles for the selected session ({day.isoformat()}).",
            character_id,
            scenario_id,
            options,
            **error_kwargs,
        )

    bars = _session_bar_rows(session)
    time_set = {item["time"] for item in bars}
    base_oi = primary_built["base_oi"]
    base_iv = primary_built["base_iv"]

    gate_cfg = Nifty3PConfig(
        oi_mode=OI_MODE_LADDER,
        oi_threshold=float(threshold),
        oi_strike_band=float(band),
    )
    chain_label = _SCENARIO_LABEL.get(scenario_id, scenario_id)
    chain_note = f"Synthetic OI · {chain_label}"

    contexts: dict[str, dict] = {}
    for variant, data in track_data.items():
        built = data["built"]
        ladder_count = len(getattr(data["pattern"], "ladders", {}) or {}) or 1
        events_by_idx: dict[int, list[dict]] = {}
        for event in built["events"]:
            events_by_idx.setdefault(int(event["i"]), []).append(event)
        contexts[variant] = {
            "data": data,
            "built": built,
            "events_by_idx": events_by_idx,
            "markers": _replay_marker_rows(
                built,
                time_set,
                variant=variant,
                show_variant=multi_track,
            ),
            "last_events": {},
            "per_session_ms": float(data["pattern_ms"]) / float(ladder_count),
        }

    steps: list[dict] = []
    for index in range(bar_count):
        price = _finite(session["close"].iloc[index], 0.0) or 0.0
        try:
            stamp_text = session["timestamp"].iloc[index].strftime("%H:%M")
        except Exception:  # noqa: BLE001
            stamp_text = ""

        if real_chains is not None:
            chain_payload = real_chains[index]
            rows = _replay_oi_rows(chain_payload)
        else:
            # The synthetic OI ladder is session/scenario/price shaped and shared
            # by every track: a curated ladder only changes Phase 1/2, never Phase 3.
            raw = _synthetic_oi_raw(
                price,
                base_oi=base_oi,
                base_iv=base_iv,
                scenario=scenario_key,
                step=index,
            )
            previous = (
                _synthetic_oi_raw(
                    price,
                    base_oi=base_oi,
                    base_iv=base_iv,
                    scenario=scenario_key,
                    step=index - 1,
                )
                if index > 0
                else None
            )
            chain_frame = _oi_with_ticks(raw, previous)
            rows = _rows_from_frame(chain_frame)
            chain_payload = _chain_payload(
                chain_frame,
                spot=price,
                expiry=None,
                note=chain_note,
                default_iv_pct=base_iv * 100.0,
            )
            # Only explicit/fallback Synthetic mode builds illustrated OI.
            chain_payload["source"] = "synthetic"
        chain_payload["source_label"] = replay_oi.label
        chain_payload["available_at"] = chain_payload.get("as_of")

        track_steps: dict[str, dict] = {}
        combined_levels: list[dict] = []
        combined_markers: list[dict] = []
        combined_events: list[dict] = []
        for variant in TRACK_ORDER:
            context = contexts.get(variant)
            if context is None:
                continue
            built = context["built"]
            ladder = context["data"]["ladder"]
            states: list[PhaseState] = built["states"]
            state = states[index] if index < len(states) else None
            open_trade, realized, closed = _replay_open_trade(built, index, price)
            last_events = context["last_events"]

            bar_events = context["events_by_idx"].get(index, [])
            for side in (CE, PE):
                chosen = _last_phase2_event(bar_events, side)
                if chosen is not None:
                    last_events[side] = chosen

            ce_gate, pe_gate = _gate_for_state(state, rows, gate_cfg, price)
            # The state machine resets after a trigger/expiry. Mirror the live
            # desk: keep the last setup visible in Phase 2 and evaluate the OI
            # gate against its Phase-2 entry (or its broken level when the setup
            # never reached an entry) with the OI ladder of this replay bar.
            if ce_gate is None and rows:
                ce_anchor = _last_setup_gate_anchor(CE, last_events.get(CE), gate_cfg)
                if ce_anchor is not None:
                    ce_gate = evaluate_oi_gate(CE, ce_anchor, gate_cfg, rows)
            if pe_gate is None and rows:
                pe_anchor = _last_setup_gate_anchor(PE, last_events.get(PE), gate_cfg)
                if pe_anchor is not None:
                    pe_gate = evaluate_oi_gate(PE, pe_anchor, gate_cfg, rows)
            if real_chains is not None:
                ce_gate = _replay_gate_available(ce_gate)
                pe_gate = _replay_gate_available(pe_gate)
            phases = _phases_payload(
                ladder,
                state,
                rows,
                price,
                gate_cfg,
                context["per_session_ms"],
                ce_gate,
                pe_gate,
                last_events=last_events,
            )
            phases["phase3"].update(oi_source=replay_oi.source, oi_source_label=replay_oi.label,
                                    observed_at=chain_payload.get("as_of"))
            levels = _level_dicts(
                ladder,
                price,
                variant=variant,
                show_variant=multi_track,
            )
            levels.extend(
                _trade_levels(
                    open_trade,
                    variant=variant,
                    show_variant=multi_track,
                )
            )
            paper = _paper_payload(open_trade, realized, closed, price)
            markers = [
                marker for local, marker in context["markers"] if local <= index
            ]
            step_events = [
                {
                    "time": str(event["time"]),
                    "kind": str(event["kind"]),
                    "side": str(event["side"]),
                    "text": str(event["text"]),
                    "phase": int(event.get("phase", 2) or 2),
                    "status": str(event.get("status") or event["kind"]),
                    "variant": variant,
                    "level": _round_or_none(event.get("level")),
                    "price": _round_or_none(event.get("price")),
                }
                for event in bar_events
            ]
            track_steps[variant] = {
                "variant": variant,
                "label": TRACK_LABELS.get(variant, variant),
                "phases": phases,
                "paper": paper,
                "levels": levels,
                "level_count": len(getattr(ladder, "levels", None) or []),
                "build_ms": round(float(context["per_session_ms"]), 2),
            }
            combined_levels.extend(levels)
            combined_markers.extend(markers)
            combined_events.extend(step_events)

        combined_levels.sort(key=lambda item: (item["variant"], item["price"]))
        combined_markers.sort(
            key=lambda item: (item["time"], str(item.get("variant") or ""))
        )
        combined_events.sort(
            key=lambda item: (
                str(item["time"]),
                int(item["phase"]),
                str(item.get("variant") or ""),
            )
        )
        primary = track_steps[primary_variant]
        steps.append(
            {
                "i": int(index),
                "time": stamp_text,
                "price": round(float(price), 2),
                "levels": combined_levels,
                "markers": combined_markers,
                "chain": chain_payload,
                "oi_source": replay_oi.source,
                "oi_source_label": replay_oi.label,
                "phases": primary["phases"],
                "paper": primary["paper"],
                "events": combined_events,
                "tracks": track_steps,
            }
        )

    final_paper = steps[-1]["paper"] if steps else {"realized_r": 0.0}
    executed = int(final_paper.get("closed_trades", 0) or 0)
    if final_paper.get("open_trade") is not None:
        executed += 1
    summary = {
        "trades": executed,
        "realized_r": round(float(final_paper.get("realized_r", 0.0) or 0.0), 3),
        "bars": int(len(bars)),
    }

    # Correlated Phase 1 → 2 → 3 traces, kept per track so the replay trace log
    # can filter exactly like the live desk. The gate snapshots are the ones
    # frozen at each replay trigger bar (``gate_map``).
    track_traces: dict[str, dict] = {}
    combined_items: list[dict] = []
    by_variant: dict[str, dict] = {}
    for variant in TRACK_ORDER:
        context = contexts.get(variant)
        if context is None:
            continue
        built = context["built"]
        trace_payload = build_setup_traces(
            built["events"],
            session,
            context["data"]["ladder"],
            session_date=day,
            gate_map=built["gate_map"],
            gate_cfg=replace(cfg, oi_threshold=threshold),
            signals=built["signals"],
            trades=[trade for signal, trade in zip(built["signals"], built["trades"])
                    if built["gate_passed"].get(signal.signal_idx, False)],
            paper_gate_applied=True,
            gate_metadata={signal.signal_idx: {
                "source": replay_oi.source, "source_label": replay_oi.label,
                "observed_at": (real_chains[int(signal.signal_idx) - built["start"]].get("as_of")
                                if real_chains is not None else signal.signal_time.strftime("%H:%M")),
                "expiry": replay_oi.expiry,
            } for signal in built["signals"]},
            start_local=built["start"],
            latest_local=bar_count - 1,
            trig_buf=0.0,
            variant=variant,
        )
        trace_payload["oi_threshold"] = float(threshold)
        trace_payload["data_source"] = "replay"
        trace_payload["oi_source"] = replay_oi.source
        trace_payload["oi_source_label"] = replay_oi.label
        track_traces[variant] = trace_payload
        combined_items.extend(trace_payload.get("items") or [])
        by_variant[variant] = trace_payload.get("counts") or trace_counts([])
    combined_items.sort(
        key=lambda item: (
            str(((item.get("phase2") or {}).get("breakout") or {}).get("time") or ""),
            int(item.get("seq") or 0),
            str(item.get("id") or ""),
        )
    )
    traces_payload = empty_trace_payload(
        session_date=day,
        oi_threshold=threshold,
        variant="combined",
    )
    traces_payload.update(
        {
            "items": combined_items,
            "counts": trace_counts(combined_items),
            "by_variant": by_variant,
            "data_source": "replay",
            "oi_source": replay_oi.source, "oi_source_label": replay_oi.label,
        }
    )

    tracks_payload: dict[str, Any] = {
        "enabled": [item for item in TRACK_ORDER if item in track_data],
        "order": [item for item in TRACK_ORDER if item in track_data],
    }
    for variant in TRACK_ORDER:
        data = track_data.get(variant)
        if data is None:
            continue
        ladder = data["ladder"]
        final_track_paper = steps[-1]["tracks"][variant]["paper"] if steps else {}
        tracks_payload[variant] = {
            "variant": variant,
            "label": TRACK_LABELS.get(variant, variant),
            "enabled": True,
            "build_ms": round(float(steps[-1]["tracks"][variant]["build_ms"]), 2)
            if steps
            else 0.0,
            "levels": {
                "count": len(getattr(ladder, "levels", None) or []),
                "items": [
                    {
                        "price": round(float(level.price), 2),
                        "tag": str(level.tag or ""),
                        "title": (
                            f"{str(level.tag or '').strip()} "
                            f"{float(level.price):,.2f}"
                        ).strip(),
                        "touches": int(level.touches),
                        "major": bool(level.major),
                        "locked": bool(getattr(level, "locked", False)),
                        "source": str(getattr(level, "source", variant) or variant),
                        "origin": str(getattr(level, "origin", "auto") or "auto"),
                    }
                    for level in (getattr(ladder, "levels", None) or [])
                ],
            },
            "paper": final_track_paper,
            "trace_counts": track_traces[variant].get("counts")
            or trace_counts([]),
        }

    return {
        "ok": True,
        "session": day.isoformat(),
        "session_label": day.strftime("%a %d %b %Y"),
        "character": character_id,
        "scenario": scenario_id,
        "data_source": data_source,
        "oi_gate": {
            "threshold": threshold,
            "options": [float(item) for item in LIVE_OI_THRESHOLD_OPTIONS],
            "default": DEFAULT_LIVE_OI_THRESHOLD,
            "label": "OI diff threshold (L)",
            "usable": bool(bars) and (real_chains is None or any(_replay_oi_rows(chain) for chain in real_chains)),
        },
        "tracks": tracks_payload,
        "bars": bars,
        "levels_state": shared_levels,
        "steps": steps,
        "oi_source": {
            "requested": replay_oi.requested, "selected": replay_oi.source,
            "label": replay_oi.label, "message": replay_oi.message,
            "expiry": replay_oi.expiry, "snapshot_count": len(replay_oi.snapshots),
            "covered_bars": sum(bool(_replay_oi_rows(chain)) for chain in real_chains) if real_chains is not None else bar_count,
            "total_bars": bar_count,
        },
        "oi_snapshots": replay_oi.snapshots,
        "oi_recording": {
            "available": bool(recorded_oi),
            "count": len(recorded_oi),
            "message": ("Recorded OI available for this day" if recorded_oi
                        else "No recorded OI for this day; the option chain shown is synthetic."),
            "snapshots": recorded_oi,
        },
        "summary": summary,
        "traces": traces_payload,
        "options": {"ok": True, **options},
    }


def reload_caches() -> None:
    """Clear every module-level cache (candles, patterns, replay, chain state)."""
    global _EXPIRY_CACHE, _EXPIRY_ERROR_AT
    with _CACHE_LOCK:
        _FRAME_CACHE.clear()
        _PATTERN_CACHE.clear()
        _REPLAY_CACHE.clear()
        _SESSION_META_CACHE.clear()
        _SYNTHETIC_FRAME_CACHE.clear()
        _LADDER_CACHE.clear()
        _INTRADAY_STATE["date"] = None
        _INTRADAY_STATE["frame"] = None
        _INTRADAY_STATE["fetched_at"] = None
        _INTRADAY_STATE["attempt_at"] = None
        _INTRADAY_STATE["attempt_failed"] = False
        _EXPIRY_CACHE = []
        _EXPIRY_ERROR_AT = None
        _CHAIN_STATE.clear()
        _CHAIN_STATE.update(
            {
                "chain": None,
                "prev_oi": {},
                "tick": {},
                "expiry": None,
                "error": "",
                "error_at": None,
            }
        )


__all__ = [
    "TRACK_AUTO",
    "TRACK_CURATED",
    "TRACK_LABELS",
    "levels_context",
    "live_payload",
    "replay_options",
    "replay_payload",
    "reload_caches",
]
