"""Phase 3 Lab — strike-selection evidence and reruns for the NIFTY OI gate.

The Lab answers one question about a NIFTY trigger:

    At this entry, which strike did Phase 3 use for its open-interest check,
    which other strikes were available, and which should the rule have
    considered?

It is deliberately *evidence* software, not a trading tool.  It never makes a
network request and never places an order.  Every result carries one of three
honest provenance labels:

``recorded``
    The Phase 3 gate snapshot that the live desk captured at the time.  The
    setup-trace archive keeps the reference strike's OI and the gate summary,
    but not the full live chain, so reconstructed leg values are labelled as a
    summary reconstruction.
``reconstructed``
    A gate rerun from captured/reconstructed rows over the production
    :func:`nifty_three_phase.evaluate_oi_gate` function.  Same settings, same
    anchor, same ladder — the answer is computed, not recalled.
``synthetic``
    A deterministic practice fixture that exists only in the Lab.

The page provides:

* a frozen captured case from 2026-12-11 (``CUR-2026-12-11-CE-1230-06-25776``)
  plus a no-trigger case from the same session,
* a synthetic CE case whose 25,800 / 25,850 rows make the production gate
  BLOCK at the captured broken-level anchor and PASS under the current rule
  at the entry-price strike,
* the NIFTY 5-minute session bars behind each case,
* a runner around the production gate for the current rule (anchor = Phase-2
  entry price, resolved to the nearest strike) and a captured-evidence replay
  (anchor = broken Phase-1 level),
* frozen runs, run reviews and a run comparison,
* atomic persistence in ``state/phase3_lab.json`` under its own namespace.

Full option-chain history (premium and OI) is deliberately not here yet: a
strike without its own captured observation stays unknown instead of being
invented.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd

from config import BASE_DIR, DATA_DIR, IST, STATE_DIR
from nifty_three_phase import (
    OI_MODE_LADDER,
    Nifty3PConfig,
    OIRow,
    evaluate_oi_gate,
)
from services.common import (
    StateReadError,
    iso,
    ist_now,
    json_safe,
    read_json,
    write_json,
)

# ── Storage / sources ────────────────────────────────────────────────────

STORE_FILE = STATE_DIR / "phase3_lab.json"
SCHEMA_VERSION = 1
INDEX_CSV = DATA_DIR / "NIFTY50_minutes5.csv"
TRACE_FILE = STATE_DIR / "nifty_setup_traces.json"
STRATEGY_FILE = BASE_DIR / "nifty_three_phase.py"

MAX_RUNS = 150
MAX_LADDER_ROWS = 40

# ── Frozen case identity ─────────────────────────────────────────────────

# Phase 3 Lab real-2026-12-11-ce-25776 r1 (38dec2698f5045fa) · #P3TestCase1 · review verdict: change_requested — the reviewed
# rule resolves the reference strike from the Phase-2 entry price
# (25,864.55 -> 25,850), not from the broken Phase-1 level (25,776.10 ->
# 25,800). The captured gate at 13:00 IST used the broken-level strike, so it
# stays as historical evidence; the current-rule run is the one under review.
CASE_REAL_ID = "real-2026-12-11-ce-25776"
# Phase 3 Lab synthetic-ce-25800-vs-25850 r1 (6457e256f5174157) · #P3TestCase2 · review verdict: change_requested — on the same
# practice ladder the current rule resolves the 13:00 IST Phase-2 entry
# 25,864.55 to the 25,850 strike (+16.00L >= 12.00L -> PASS); the captured
# broken-level strike 25,800 (+11.00L < 12.00L -> BLOCK) is kept as evidence.
CASE_SYNTH_ID = "synthetic-ce-25800-vs-25850"
# Phase 3 Lab not-reached-2026-12-11-ce-25776 r1 (8c8f925fb71548db) · #P3TestCase3 · review verdict: correct —
# the 12:25 breakout above 25,776.10 never produced a Phase-2 trigger, so Phase 3
# was never reached; the outcome run is recorded as NOT_REACHED and no OI gate is
# evaluated for this case.
CASE_NOT_REACHED_ID = "not-reached-2026-12-11-ce-25776"

REAL_SETUP_ID = "CUR-2026-12-11-CE-1230-06-25776"
NOT_REACHED_SETUP_ID = "CUR-2026-12-11-CE-1225-06-25776"

# Stable short names for the coding-agent comment convention.  The reviewer
# asked every reviewed Phase 3 condition to carry the full tag, the short name,
# the saved verdict and the reason so a later search finds the whole story.
P3_TEST_CASE_NAMES = {
    CASE_REAL_ID: "#P3TestCase1",
    CASE_SYNTH_ID: "#P3TestCase2",
    CASE_NOT_REACHED_ID: "#P3TestCase3",
}


def p3_test_case_name(case_id: str, data: dict | None = None) -> str:
    """Return the ``#P3TestCase<number>`` comment name for a Lab case.

    Seeded cases use the fixed mapping above.  A future case appended to the
    Lab state is numbered by its catalog position (1-based) so prompts keep the
    same convention without a code change.
    """
    key = str(case_id or "")
    if key in P3_TEST_CASE_NAMES:
        return P3_TEST_CASE_NAMES[key]
    ordered = [str(item) for item in ((data or {}).get("cases") or {})]
    if key in ordered:
        return f"#P3TestCase{ordered.index(key) + 1}"
    return "#P3TestCase<unknown>"

ANCHOR_BROKEN = "broken_level"
ANCHOR_ENTRY = "entry_price"
ANCHOR_LABELS = {
    ANCHOR_BROKEN: "Captured evidence · broken Phase 1 level",
    ANCHOR_ENTRY: "Current rule · strike nearest the Phase-2 entry",
}
ANCHOR_SHORT = {ANCHOR_BROKEN: "captured level", ANCHOR_ENTRY: "current rule"}
# The run under review uses the current production rule. The broken-level
# anchor remains available for replaying what the live capture actually did.
DEFAULT_ANCHOR = ANCHOR_ENTRY

VIEW_BAR_CLOSE = "bar_close"
VIEW_INTRABAR = "intrabar"
VIEW_LABELS = {
    VIEW_BAR_CLOSE: "Bar-close evidence",
    VIEW_INTRABAR: "Intrabar evidence",
}
VIEW_NOTES = {
    VIEW_BAR_CLOSE: (
        "The observation at the trigger bar close is the recorded decision "
        "time (13:00 IST for the 12:55-13:00 candle)."
    ),
    VIEW_INTRABAR: (
        "The 12:55-13:00 candle shows the index crossed the entry, but the "
        "exact crossing second is unknown. This view only uses observations "
        "captured at or before 12:55 IST — the last completed observation "
        "before the trigger bar."
    ),
}

VERDICTS = ("correct", "change_requested", "needs_evidence")
VERDICT_LABELS = {
    "correct": "Correct",
    "change_requested": "Wrong — change requested",
    "needs_evidence": "Need more data",
}

# Default Phase-3 settings for the seeded cases (threshold 12 lakh as recorded).
GATE_SETTINGS = {
    "oi_threshold": 12.0,
    "oi_strike_step": 50,
    "oi_strike_offset": 0,
    "oi_require_near": True,
    "pcr_min_ce": 0.0,
    "pcr_max_pe": 999.0,
}

# Synthetic practice ladder for the 25,800 / 25,850 comparison.  Values are
# lakh contracts and are intentionally chosen so the production gate returns
# BLOCK at the recorded anchor and PASS at the entry-price anchor:
#   25800: 27 - 16 = +11 lakh < 12  -> BLOCK
#   25850: 36 - 20 = +16 lakh >= 12 -> PASS
SYNTH_LADDER = (
    (25750.0, 24.0, 19.0),
    (25800.0, 27.0, 16.0),
    (25850.0, 36.0, 20.0),
    (25900.0, 30.0, 21.0),
    (25950.0, 22.0, 25.0),
)
SYNTH_EXPIRY = "2026-12-15"

_LOCK = threading.RLock()
_LOADED_AT = iso(ist_now())


class LabError(ValueError):
    """A reviewer-facing validation error (answered as HTTP 400)."""


class RestartRequired(LabError):
    """The Flask process imported older strategy code than the disk."""


# ── Small helpers ────────────────────────────────────────────────────────


def _finite(value: Any, name: str, *, minimum: float | None = None) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise LabError(f"{name} must be a number.") from None
    if not math.isfinite(number):
        raise LabError(f"{name} must be a finite number.")
    if minimum is not None and number < minimum:
        raise LabError(f"{name} must be at least {minimum:g}.")
    return number


def _optional_finite(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _text(value: Any, name: str, limit: int, *, required: bool = True) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise LabError(f"{name} is required.")
    if len(text) > limit:
        raise LabError(f"{name} must be at most {limit} characters.")
    return text


def _file_sha(path: Path) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


_LOADED_STRATEGY_SHA = _file_sha(STRATEGY_FILE)


def _canonical(value: Any) -> Any:
    """Canonical JSON shape so hashes survive int/float representations."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, dict):
        return {str(key): _canonical(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    return value


def _hash_payload(payload: Any) -> str:
    encoded = json.dumps(
        _canonical(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _add_minutes(clock: str, minutes: int = 5) -> str:
    hour, minute = (int(part) for part in str(clock).split(":")[:2])
    total = hour * 60 + minute + minutes
    return f"{total // 60:02d}:{total % 60:02d}"


def _round_half_up(value: float) -> float:
    return float(math.floor(float(value) + 0.5))


def _target_strike(level: float, settings: dict) -> float:
    """The production gate's nearest-strike resolver (kept in lock-step)."""
    step = max(1, int(settings.get("oi_strike_step") or 50))
    offset = int(settings.get("oi_strike_offset") or 0)
    return (_round_half_up(float(level) / step) + offset) * step


def _diff_for_side(side: str, put_lakh: float | None, call_lakh: float | None) -> float | None:
    if put_lakh is None or call_lakh is None:
        return None
    return (put_lakh - call_lakh) if str(side).upper() == "CE" else (call_lakh - put_lakh)


def _gate_outcome(gate: dict | None, *, reached: bool) -> str:
    # Phase 3 Lab not-reached-2026-12-11-ce-25776 r1 (8c8f925fb71548db) · #P3TestCase3 · review verdict: correct —
    # record NOT_REACHED — the 12:25 breakout above 25,776.10 never triggered
    # Phase 2, so the run has no Phase-3 gate and no reference row; the system
    # must not evaluate or worry about Phase 3 until Phase 2 is activated.
    if not reached:
        return "NOT_REACHED"
    if not gate or not gate.get("available"):
        return "UNKNOWN"
    return "PASS" if gate.get("passed") else "BLOCK"


# ── Index bars (local NIFTY 50 five-minute CSV) ──────────────────────────


@lru_cache(maxsize=8)
def _session_bars_cached(csv_path: str, session: str) -> tuple[dict, ...]:
    frame = pd.read_csv(csv_path)
    if "timestamp" not in frame.columns:
        raise LabError("The NIFTY 50 candle file has no timestamp column.")
    stamps = pd.to_datetime(frame["timestamp"], errors="coerce", utc=True)
    frame = frame.assign(_stamp=stamps).dropna(subset=["_stamp"])
    frame["_stamp"] = frame["_stamp"].dt.tz_convert(IST)
    frame = frame[frame["_stamp"].dt.strftime("%Y-%m-%d") == str(session)]
    frame = (
        frame.sort_values("_stamp", kind="stable")
        .drop_duplicates(subset=["_stamp"], keep="last")
        .reset_index(drop=True)
    )
    rows: list[dict] = []
    for _, row in frame.iterrows():
        stamp = row["_stamp"]
        try:
            open_v = float(row["open"])
            high_v = float(row["high"])
            low_v = float(row["low"])
            close_v = float(row["close"])
        except (KeyError, TypeError, ValueError):
            continue
        rows.append(
            {
                "time": stamp.strftime("%Y-%m-%d %H:%M"),
                "clock": stamp.strftime("%H:%M"),
                "open": round(open_v, 2),
                "high": round(high_v, 2),
                "low": round(low_v, 2),
                "close": round(close_v, 2),
                "volume": round(_optional_finite(row.get("volume")) or 0.0, 2),
            }
        )
    return tuple(rows)


def session_bars(session: str) -> list[dict]:
    path = Path(INDEX_CSV)
    if not path.is_file():
        raise LabError(
            "The five-minute NIFTY 50 candles are missing from the project "
            f"({path}). Restore data/NIFTY50_minutes5.csv and reload."
        )
    rows = _session_bars_cached(str(path), str(session))
    if not rows:
        raise LabError(f"No five-minute NIFTY 50 candles found for {session}.")
    return [dict(row) for row in rows]


def _index_for_clock(bars: list[dict], clock: str, *, strict: bool = False) -> int | None:
    for index, bar in enumerate(bars):
        if bar["clock"] == clock:
            return index
    if strict:
        return None
    earlier = [index for index, bar in enumerate(bars) if bar["clock"] <= clock]
    return earlier[-1] if earlier else None


def _bar_close_clock(bars: list[dict], index: int) -> str:
    return _add_minutes(bars[index]["clock"], 5)


# ── Captured setup traces ────────────────────────────────────────────────

# Minimal embedded fallback for the two 2026-12-11 curated CE setups.  The
# archive in state/nifty_setup_traces.json is preferred; this keeps the frozen
# case reviewable if that runtime store is trimmed or rotated away.
_CAPTURED: dict[str, dict] = {
    REAL_SETUP_ID: {
        "id": REAL_SETUP_ID,
        "date": "2026-12-11",
        "side": "CE",
        "variant": "curated",
        "result": "PASS",
        "reached_phase3": True,
        "phase1": {
            "level": 25776.1,
            "tag": "WM",
            "kind": "support",
            "depth": 3,
            "touches": 9,
            "major": True,
            "support": 25776.1,
            "resistance": 25795.35,
            "built_at": "09:15",
        },
        "phase2": {
            "breakout": {"time": "12:30", "level": 25776.1, "bar": 39},
            "armed": {"time": "12:50", "pullback": 25864.55, "bar": 43},
            "trigger": {"time": "12:55", "entry": 25864.55, "level": 25864.55, "bar": 44},
            "outcome": "triggered",
        },
        "phase3": {
            "gate": "PASS",
            "passed": True,
            "available": True,
            "strike": 25800.0,
            "diff": 45.73,
            "threshold": 12.0,
            "put_oi": 129.3,
            "call_oi": 83.58,
            "pcr": 1.198,
            "reason": "passed",
            "source": "live",
            "observed_at": "13:00",
        },
        "phase3_breakout": {
            "gate": "BLOCK",
            "passed": False,
            "available": True,
            "strike": 25800.0,
            "diff": -41.14,
            "threshold": 12.0,
            "put_oi": 83.08,
            "call_oi": 124.22,
            "pcr": 0.985,
            "reason": "CE OI diff -41.14L < threshold 12.00L",
            "source": "live",
            "observed_at": "12:35",
        },
        "phase3_armed": {
            "gate": "PASS",
            "passed": True,
            "available": True,
            "strike": 25800.0,
            "diff": 30.8,
            "threshold": 12.0,
            "put_oi": 124.99,
            "call_oi": 94.19,
            "pcr": 1.147,
            "reason": "passed",
            "source": "live",
            "observed_at": "12:55",
        },
        "paper": {
            "entry": 25864.55,
            "stop": 25834.55,
            "target": 25909.55,
            "exit": 25909.55,
            "r": 1.5,
            "reason": "target",
            "state": "closed",
            "bars_held": 13,
            "gate_applied": False,
        },
    },
    NOT_REACHED_SETUP_ID: {
        "id": NOT_REACHED_SETUP_ID,
        "date": "2026-12-11",
        "side": "CE",
        "variant": "curated",
        "result": "PENDING",
        "reached_phase3": False,
        "phase1": {
            "level": 25776.1,
            "tag": "WM",
            "kind": "resistance",
            "depth": 3,
            "touches": 9,
            "major": True,
            "support": 25656.05,
            "resistance": 25776.1,
            "built_at": "09:15",
        },
        "phase2": {
            "breakout": {"time": "12:25", "level": 25776.1, "bar": 38},
            "armed": None,
            "trigger": None,
            "outcome": "pending",
        },
        "phase3": {
            "gate": "NOT_REACHED",
            "passed": None,
            "available": None,
            "strike": None,
            "diff": None,
            "threshold": 12.0,
            "put_oi": None,
            "call_oi": None,
            "pcr": None,
            "reason": "Phase 2 did not trigger",
            "source": "none",
            "observed_at": "",
        },
        "phase3_breakout": {
            "gate": "BLOCK",
            "passed": False,
            "available": True,
            "strike": 25800.0,
            "diff": -47.42,
            "threshold": 12.0,
            "put_oi": 75.6,
            "call_oi": 123.01,
            "pcr": 0.965,
            "reason": "CE OI diff -47.42L < threshold 12.00L",
            "source": "live",
            "observed_at": "12:30",
        },
    },
}


def _trace_payload(setup_id: str) -> dict:
    """Load a setup trace from the archive, falling back to the embedded capture."""
    path = Path(TRACE_FILE)
    try:
        archive = read_json(path, None)
    except (StateReadError, OSError):
        archive = None
    if isinstance(archive, dict):
        sessions = archive.get("sessions")
        if isinstance(sessions, dict):
            for slots in sessions.values():
                if not isinstance(slots, dict):
                    continue
                for slot in slots.values():
                    traces = slot.get("traces") if isinstance(slot, dict) else None
                    for trace in traces if isinstance(traces, list) else []:
                        if isinstance(trace, dict) and str(trace.get("id")) == setup_id:
                            return json.loads(json.dumps(trace))
    fallback = _CAPTURED.get(setup_id)
    if fallback is None:
        raise LabError(f"The recorded setup {setup_id} is not available.")
    return json.loads(json.dumps(fallback))


# ── Captured OI leg reconstruction ───────────────────────────────────────


def _raw_display_window(target_lakh: float) -> tuple[int, int]:
    """Contract counts that round to ``target_lakh`` when divided by 100,000."""
    center = int(round(float(target_lakh) * 100_000))
    # Stay just inside the half-hundred-thousand rounding boundaries so the
    # reconstructed display never depends on banker's rounding at the edge.
    return center - 499, center + 499


def _reconstruct_legs(
    put_lakh: float | None,
    call_lakh: float | None,
    diff_lakh: float | None,
) -> tuple[int | None, int | None, bool]:
    """Recover raw contract counts from a rounded hundred-thousand summary.

    The trace stores OI in lakh contracts rounded to two decimals plus the
    directional difference rounded separately.  NSE open interest is a whole
    number of contracts, so small integer counts around the rounded values can
    reproduce *both* the displayed legs and the recorded difference.  When no
    such pair exists the rounded values are kept and ``exact`` is False so the
    UI can say the reconstruction disagrees with the recorded summary.
    """
    if put_lakh is None or call_lakh is None:
        return (
            None if put_lakh is None else int(round(put_lakh * 100_000)),
            None if call_lakh is None else int(round(call_lakh * 100_000)),
            True,
        )
    base_put = int(round(float(put_lakh) * 100_000))
    base_call = int(round(float(call_lakh) * 100_000))
    if diff_lakh is None:
        return base_put, base_call, True
    target_put = round(float(put_lakh), 2)
    target_call = round(float(call_lakh), 2)
    target_diff = round(float(diff_lakh), 2)
    put_lo, put_hi = _raw_display_window(target_put)
    call_lo, call_hi = _raw_display_window(target_call)
    diff_lo, diff_hi = _raw_display_window(target_diff)
    best: tuple[int, int, int] | None = None
    for put in range(put_lo, put_hi + 1):
        # call = put - diff, so the same interval is shifted per candidate put.
        low = max(call_lo, put - diff_hi)
        high = min(call_hi, put - diff_lo)
        if low > high:
            continue
        # Prefer the call count nearest the displayed value.
        call = min(max(base_call, low), high)
        difference = put - call
        if round(put / 100_000, 2) != target_put:
            continue
        if round(call / 100_000, 2) != target_call:
            continue
        if round(difference / 100_000, 2) != target_diff:
            continue
        score = abs(put - base_put) + abs(call - base_call)
        if best is None or score < best[0]:
            best = (score, put, call)
    if best is not None:
        return best[1], best[2], True
    return base_put, base_call, False


def _row_from_legs(
    strike: float,
    put_raw: int | None,
    call_raw: int | None,
    *,
    source: str,
) -> dict:
    return {
        "strike": round(float(strike), 2),
        "put_raw": None if put_raw is None else int(put_raw),
        "call_raw": None if call_raw is None else int(call_raw),
        "put_lakh": None if put_raw is None else round(put_raw / 100_000, 5),
        "call_lakh": None if call_raw is None else round(call_raw / 100_000, 5),
        "missing": {"put": put_raw is None, "call": call_raw is None},
        "source": source,
    }


def _row_from_lakhs(strike: float, put_lakh: Any, call_lakh: Any, *, source: str) -> dict:
    put = _optional_finite(put_lakh)
    call = _optional_finite(call_lakh)
    put_raw = None if put is None else int(round(put * 100_000))
    call_raw = None if call is None else int(round(call * 100_000))
    return _row_from_legs(float(strike), put_raw, call_raw, source=source)


def _row_gate_values(row: dict) -> tuple[float, float, float]:
    return (
        float(row["strike"]),
        float(row["put_lakh"] or 0.0),
        float(row["call_lakh"] or 0.0),
    )


def _row_diff_lakh(row: dict, side: str) -> float | None:
    return _diff_for_side(side, row.get("put_lakh"), row.get("call_lakh"))


# ── Production gate wrapper ──────────────────────────────────────────────


def gate_config(settings: dict) -> Nifty3PConfig:
    return Nifty3PConfig(
        oi_mode=OI_MODE_LADDER,
        oi_threshold=float(settings.get("oi_threshold") or 0.0),
        oi_strike_step=int(settings.get("oi_strike_step") or 50),
        oi_strike_offset=int(settings.get("oi_strike_offset") or 0),
        oi_require_near=bool(settings.get("oi_require_near", True)),
        pcr_min_ce=float(settings.get("pcr_min_ce") or 0.0),
        pcr_max_pe=float(settings.get("pcr_max_pe") or 999.0),
    )


def _pcr_configured(side: str, settings: dict) -> bool:
    if str(side).upper() == "CE":
        return float(settings.get("pcr_min_ce") or 0.0) > 0.0
    return float(settings.get("pcr_max_pe") or 999.0) < 999.0


def evaluate_gate(side: str, level: float, settings: dict, rows: list[dict]) -> dict:
    """Run the production :func:`evaluate_oi_gate` and label row participation.

    ``rows`` is the *complete* captured ladder.  Nothing here depends on the
    UI's table filters: the production gate always receives every row.
    """
    ladder = [
        OIRow(strike=strike, put_oi=put, call_oi=call)
        for strike, put, call in (_row_gate_values(row) for row in rows)
    ]
    result = evaluate_oi_gate(str(side).upper(), float(level), gate_config(settings), ladder)
    target = _target_strike(float(level), settings)
    pcr_configured = _pcr_configured(side, settings)
    participation: list[dict] = []
    present_strikes = set()
    for row in rows:
        strike = float(row["strike"])
        present_strikes.add(strike)
        roles: list[str] = []
        reasons: list[str] = []
        if abs(strike - target) < 1e-6:
            roles.append("target")
        if result.ref_strike is not None and abs(strike - float(result.ref_strike)) < 1e-6:
            roles.append("reference")
        if pcr_configured:
            roles.append("pcr_input")
        if not roles:
            roles.append("ladder_row")
        if row.get("missing", {}).get("put"):
            reasons.append("put leg missing in the captured row (normalized to 0 for the gate)")
        if row.get("missing", {}).get("call"):
            reasons.append("call leg missing in the captured row (normalized to 0 for the gate)")
        participation.append(
            {
                **row,
                "diff_lakh": _row_diff_lakh(row, side),
                "roles": roles,
                "reasons": reasons,
            }
        )
    if target not in present_strikes:
        participation.append(
            {
                "strike": target,
                "put_raw": None,
                "call_raw": None,
                "put_lakh": None,
                "call_lakh": None,
                "missing": {"put": True, "call": True},
                "source": "not_captured",
                "diff_lakh": None,
                "roles": ["target"],
                "reasons": [
                    f"Target strike {target:.0f} is not in the captured ladder, so the "
                    "exact-match rule has no row to read."
                ],
            }
        )
    threshold = float(settings.get("oi_threshold") or 0.0)
    return {
        "side": str(side).upper(),
        "passed": bool(result.passed),
        "available": bool(result.available),
        "mode": result.mode,
        "reason": result.reason,
        "put_oi": result.put_oi,
        "call_oi": result.call_oi,
        "diff": result.diff,
        "ref_strike": result.ref_strike,
        "pcr": result.pcr,
        "near_ok": result.near_ok,
        "threshold_ok": result.threshold_ok,
        "pcr_ok": result.pcr_ok,
        "threshold": threshold,
        "target_strike": target,
        "require_near": bool(settings.get("oi_require_near", True)),
        "pcr_configured": pcr_configured,
        "ladder_size": len(rows),
        "rows": participation,
    }


# ── Case construction: recorded 2026-12-11 setups ────────────────────────

_ROLE_SPECS = (
    ("breakout_gate", "phase3_breakout", "Breakout gate"),
    ("armed_gate", "phase3_armed", "Armed gate"),
    ("entry_gate", "phase3", "Entry gate"),
)


def _observation_from_snapshot(
    role: str,
    role_label: str,
    snapshot: dict,
    bars: list[dict],
    session: str,
    *,
    expiry: str | None = None,
    source: str = "recorded",
    note: str = "",
) -> dict | None:
    strike = _optional_finite(snapshot.get("strike"))
    if strike is None:
        return None
    put = _optional_finite(snapshot.get("put_oi"))
    call = _optional_finite(snapshot.get("call_oi"))
    diff = _optional_finite(snapshot.get("diff"))
    put_raw, call_raw, exact = _reconstruct_legs(put, call, diff)
    row = _row_from_legs(strike, put_raw, call_raw, source=f"{source}_summary")
    observed_at = str(snapshot.get("observed_at") or "").strip()
    bar_index = _index_for_clock(bars, observed_at) if observed_at else None
    if bar_index is None:
        bar_index = int(snapshot.get("bar") or 0) or 0
    source_ref = str(snapshot.get("source") or "none")
    late = source_ref == "late_snapshot"
    return {
        "id": f"{role}@{observed_at or f'bar-{bar_index}'}",
        "role": role,
        "role_label": role_label,
        "observed_at": observed_at,
        "session": session,
        "expiry": expiry,
        "source": source,
        "source_ref": source_ref,
        "late": late,
        "bar_index": int(bar_index),
        "rows": [row],
        "ladder_source": f"{source}_summary_reconstruction",
        "reconstruction_exact": exact,
        "recorded": {
            "gate": snapshot.get("gate"),
            "passed": snapshot.get("passed"),
            "available": snapshot.get("available"),
            "strike": strike,
            "diff": diff,
            "threshold": snapshot.get("threshold"),
            "put_oi": put,
            "call_oi": call,
            "pcr": snapshot.get("pcr"),
            "reason": snapshot.get("reason"),
            "source": source_ref,
            "observed_at": observed_at,
        },
        "note": note,
    }


def _recorded_summary(snapshot: dict | None, observations: list[dict]) -> dict:
    snapshot = snapshot or {}
    return {
        "gate": snapshot.get("gate"),
        "passed": snapshot.get("passed"),
        "available": snapshot.get("available"),
        "ref_strike": _optional_finite(snapshot.get("strike")),
        "diff": _optional_finite(snapshot.get("diff")),
        "threshold": _optional_finite(snapshot.get("threshold")),
        "put_oi": _optional_finite(snapshot.get("put_oi")),
        "call_oi": _optional_finite(snapshot.get("call_oi")),
        "pcr": _optional_finite(snapshot.get("pcr")),
        "reason": snapshot.get("reason"),
        "source": snapshot.get("source"),
        "observed_at": snapshot.get("observed_at"),
        "observation_id": observations[-1]["id"] if observations else None,
        "ladder_archived": False,
        "note": (
            "The trace archived the gate summary and the reference strike's OI, "
            "not the complete live chain. Neighbouring strikes need their own "
            "observations; the recorded PCR came from the full live ladder."
        )
        if snapshot
        else None,
    }


def _phase3_status(snapshot: dict | None, *, reached: bool) -> dict:
    snapshot = snapshot or {}
    if not reached:
        return {
            "reached": False,
            "status": "NOT_REACHED",
            "reason": str(snapshot.get("reason") or "Phase 2 did not trigger"),
        }
    gate = str(snapshot.get("gate") or "")
    status = gate if gate in {"PASS", "BLOCK", "UNKNOWN"} else "UNKNOWN"
    return {
        "reached": True,
        "status": status,
        "reason": str(snapshot.get("reason") or ""),
    }


def _case_events(phase2: dict, bars: list[dict]) -> list[dict]:
    """Chart/timeline events for the Phase-2 path (breakout, pullback, trigger)."""
    events: list[dict] = []
    for key, kind, label in (
        ("breakout", "breakout", "Breakout"),
        ("armed", "armed", "Pullback armed"),
        ("wick", "wick", "Wick only"),
        ("trigger", "trigger", "Trigger"),
    ):
        node = phase2.get(key)
        if not isinstance(node, dict) or not node.get("time"):
            continue
        clock = str(node.get("time"))
        index = _index_for_clock(bars, clock, strict=True)
        events.append(
            {
                "kind": kind,
                "label": label,
                "time": clock,
                "bar_index": index,
                "text": str(
                    node.get("text")
                    or f"{label} at {clock} IST"
                ),
                "level": _optional_finite(node.get("level")),
                "price": _optional_finite(node.get("entry") or node.get("pullback")),
            }
        )
    return events


def _build_recorded_case(
    case_id: str,
    trace: dict,
    *,
    title: str,
    question: str,
    focus_note: str,
) -> dict:
    session = str(trace.get("date") or "")
    side = str(trace.get("side") or "CE").upper()
    bars = session_bars(session)
    phase1 = trace.get("phase1") or {}
    phase2 = trace.get("phase2") or {}
    trigger = phase2.get("trigger") if isinstance(phase2.get("trigger"), dict) else None
    level = _optional_finite(phase1.get("level"))
    if level is None:
        raise LabError(f"The recorded setup {trace.get('id')} has no Phase-1 level.")
    entry = None
    if trigger is not None:
        entry = _optional_finite(trigger.get("entry"))
        if entry is None:
            entry = _optional_finite((phase2.get("armed") or {}).get("pullback"))
        trigger_clock = str(trigger.get("time") or "").strip()
        trigger_index = _index_for_clock(bars, trigger_clock, strict=True)
        if trigger_index is None:
            raise LabError(
                f"The trigger candle {trigger_clock} for {trace.get('id')} is not "
                "in the five-minute NIFTY 50 series."
            )
        focus_index = trigger_index
        focus_reason = f"trigger candle {trigger_clock}"
        trigger_block = {
            "time": trigger_clock,
            "close_time": _bar_close_clock(bars, trigger_index),
            "bar_index": trigger_index,
            "note": (
                "The candle shows the index crossed the entry, but the exact "
                "second of that crossing is unknown."
            ),
        }
    else:
        breakout = phase2.get("breakout") or {}
        breakout_clock = str(breakout.get("time") or "").strip()
        breakout_index = _index_for_clock(bars, breakout_clock, strict=True)
        focus_index = int(breakout_index or 0)
        focus_reason = f"breakout candle {breakout_clock or 'unknown'}"
        trigger_block = None

    observations: list[dict] = []
    for role, key, role_label in _ROLE_SPECS:
        snapshot = trace.get(key)
        if not isinstance(snapshot, dict):
            continue
        observation = _observation_from_snapshot(
            role,
            role_label,
            snapshot,
            bars,
            session,
            note="",
        )
        if observation is not None:
            observations.append(observation)
    observations = [item for item in observations if item]
    observations.sort(key=lambda item: (str(item.get("observed_at") or ""), item["role"]))
    recorded_gate = trace.get("phase3") if isinstance(trace.get("phase3"), dict) else None
    reached = bool(trace.get("reached_phase3")) and trigger_block is not None
    phase3 = _phase3_status(recorded_gate, reached=reached)
    case = {
        "id": case_id,
        "kind": "recorded",
        "case_version": 1,
        "revision": 1,
        "origin": "seed",
        "frozen": True,
        "editable": False,
        "title": title,
        "question": question,
        "setup_id": str(trace.get("id") or ""),
        "side": side,
        "track": str(trace.get("variant") or "curated"),
        "stage": "entry",
        "session": session,
        "expiry": None,
        "expiry_source": "not captured in the setup-trace archive",
        "created_at": iso(ist_now()),
        "updated_at": iso(ist_now()),
        "anchors": {
            "level": round(level, 2),
            "level_label": f"Broken Phase 1 level · {level:,.2f}",
            "entry": None if entry is None else round(entry, 2),
            "entry_label": (
                "No Phase 2 entry — Phase 3 was not reached"
                if entry is None
                else f"Phase 2 index entry · {entry:,.2f}"
            ),
            "entry_basis": "trace.phase2.trigger.entry",
        },
        "focus": {"bar_index": focus_index, "reason": focus_reason},
        "events": _case_events(phase2, bars),
        "trigger": trigger_block,
        "settings": dict(GATE_SETTINGS),
        "bars": bars,
        "observations": observations,
        "recorded": _recorded_summary(recorded_gate, observations),
        "phase3": phase3,
        "data_sources": {
            "index": {
                "label": "NIFTY 50 · five-minute candles",
                "kind": "local_csv",
                "path": "data/NIFTY50_minutes5.csv",
                "detail": f"{len(bars)} candles for {session} loaded from the project CSV.",
            },
            "oi": {
                "label": "Option-chain OI at the gate",
                "kind": "recorded_summary_reconstruction",
                "detail": (
                    "Reference-strike OI comes from the live desk's captured gate "
                    "summary. The complete ladder was not archived, so the Lab "
                    "reconstructs the recorded row and never invents neighbour OI."
                ),
            },
            "trace": {
                "label": "Setup-trace archive",
                "kind": "state/nifty_setup_traces.json",
                "detail": f"Recorded setup {trace.get('id')}.",
            },
        },
        "notes": [
            focus_note,
            "The trace can substantiate its recorded reference strike and gate "
            "result; a neighbouring strike needs its own observation.",
            "A claim about an option contract actually bought would require "
            "execution evidence, which this Lab does not have.",
        ],
    }
    return case


# ── Case construction: synthetic practice fixture ───────────────────────


def _build_synthetic_case(trace: dict) -> dict:
    session = str(trace.get("date") or "2026-12-11")
    bars = session_bars(session)
    phase1 = trace.get("phase1") or {}
    level = round(float(phase1.get("level") or 25776.1), 2)
    trigger = (trace.get("phase2") or {}).get("trigger") or {}
    trigger_clock = str(trigger.get("time") or "12:55")
    entry = round(float(trigger.get("entry") or 25864.55), 2)
    trigger_index = _index_for_clock(bars, trigger_clock, strict=True)
    if trigger_index is None:
        raise LabError(f"Trigger candle {trigger_clock} is missing from the index series.")
    decision_clock = "13:00"
    rows = [
        _row_from_lakhs(strike, put, call, source="synthetic_fixture")
        for strike, put, call in SYNTH_LADDER
    ]
    side = "CE"
    base_settings = dict(GATE_SETTINGS)
    initial_gate = evaluate_gate(side, level, base_settings, rows)
    observation = {
        "id": f"entry_gate@{decision_clock}",
        "role": "entry_gate",
        "role_label": "Entry gate",
        "observed_at": decision_clock,
        "session": session,
        "expiry": SYNTH_EXPIRY,
        "source": "synthetic_fixture",
        "source_ref": "fixture",
        "late": False,
        "bar_index": int(_index_for_clock(bars, decision_clock) or trigger_index + 1),
        "rows": rows,
        "ladder_source": "synthetic_fixture",
        "reconstruction_exact": True,
        "recorded": {
            "gate": "PASS" if initial_gate["passed"] else "BLOCK",
            "passed": bool(initial_gate["passed"]),
            "available": bool(initial_gate["available"]),
            "strike": initial_gate["ref_strike"],
            "diff": initial_gate["diff"],
            "threshold": initial_gate["threshold"],
            "put_oi": initial_gate["put_oi"],
            "call_oi": initial_gate["call_oi"],
            "pcr": initial_gate["pcr"],
            "reason": initial_gate["reason"],
            "source": "synthetic_fixture",
            "observed_at": decision_clock,
        },
        "note": (
            "Deterministic practice ladder observed at the decision cutoff. "
            "It exists only in the Lab."
        ),
    }
    recorded = _recorded_summary(observation["recorded"], [observation])
    case = {
        "id": CASE_SYNTH_ID,
        "kind": "synthetic",
        "case_version": 1,
        "revision": 1,
        "origin": "seed",
        "frozen": False,
        "editable": True,
        "title": "Synthetic CE: 25,800 blocks, 25,850 would pass",
        "question": (
            "Using the same 11 December anchors and a deterministic practice "
            "ladder, does the strike 50 points from the broken level give the "
            "same Phase 3 answer as the strike nearest the entry?"
        ),
        "setup_id": None,
        "side": side,
        "track": "synthetic",
        "stage": "entry",
        "session": session,
        "expiry": SYNTH_EXPIRY,
        "expiry_source": "synthetic fixture value (not market data)",
        "created_at": iso(ist_now()),
        "updated_at": iso(ist_now()),
        "anchors": {
            "level": level,
            "level_label": f"Broken Phase 1 level · {level:,.2f}",
            "entry": entry,
            "entry_label": f"Phase 2 index entry · {entry:,.2f}",
            "entry_basis": "same anchors as the recorded 11 December setup",
        },
        "focus": {"bar_index": trigger_index, "reason": f"trigger candle {trigger_clock}"},
        "events": _case_events(trace.get("phase2") or {}, bars),
        "trigger": {
            "time": trigger_clock,
            "close_time": _bar_close_clock(bars, trigger_index),
            "bar_index": trigger_index,
            "note": (
                "The candle shows the index crossed the entry, but the exact "
                "second of that crossing is unknown."
            ),
        },
        "settings": base_settings,
        "bars": bars,
        "observations": [observation],
        "recorded": recorded,
        "phase3": {
            "reached": True,
            "status": "PASS" if initial_gate["passed"] else "BLOCK",
            "reason": initial_gate["reason"],
        },
        "data_sources": {
            "index": {
                "label": "NIFTY 50 · five-minute candles",
                "kind": "local_csv",
                "path": "data/NIFTY50_minutes5.csv",
                "detail": f"{len(bars)} candles for {session} loaded from the project CSV.",
            },
            "oi": {
                "label": "Option-chain OI at the gate",
                "kind": "synthetic_fixture",
                "detail": (
                    "Deterministic practice ladder with raw leg values in lakh "
                    "contracts. It is not historical OI."
                ),
            },
            "trace": {
                "label": "Setup-trace archive",
                "kind": "derived anchors",
                "detail": (
                    "Anchors 25,776.10 and 25,864.55 are taken from the recorded "
                    "11 December setup; the OI ladder is synthetic."
                ),
            },
        },
        "notes": [
            "Synthetic practice case: every OI value is a labelled fixture.",
            "At 25,800 the directional difference is +11 lakh, below the 12 lakh "
            "threshold; at 25,850 it is +16 lakh and passes.",
        ],
    }
    return case


def _seed_cases() -> dict[str, dict]:
    real_trace = _trace_payload(REAL_SETUP_ID)
    not_reached_trace = _trace_payload(NOT_REACHED_SETUP_ID)
    cases: dict[str, dict] = {}
    cases[CASE_REAL_ID] = _build_recorded_case(
        CASE_REAL_ID,
        real_trace,
        title="Recorded CE: which strike did Phase 3 actually use?",
        question=(
            "The 12:55 trigger used strike 25,800 — nearest to the broken level. "
            "The entry sits 50 points higher at 25,850. Should the rule have "
            "checked 25,850 too?"
        ),
        focus_note=(
            "Recorded gate: PASS at strike 25,800 with a +45.73 lakh put-minus-call "
            "difference against a 12 lakh threshold, observed at 13:00 IST."
        ),
    )
    cases[CASE_SYNTH_ID] = _build_synthetic_case(real_trace)
    cases[CASE_NOT_REACHED_ID] = _build_recorded_case(
        CASE_NOT_REACHED_ID,
        not_reached_trace,
        title="Recorded CE: Phase 3 was never reached",
        question=(
            "The 12:25 breakout above 25,776.10 never produced a qualifying "
            "pullback and trigger. What should the Lab say about Phase 3 here?"
        ),
        focus_note=(
            "Phase 2 did not trigger, so there is no entry and no Phase 3 gate "
            "to review. The breakout-time OI snapshot is kept for context only."
        ),
    )
    return cases


# ── Persistence ─────────────────────────────────────────────────────────


def _empty() -> dict:
    return {
        "version": SCHEMA_VERSION,
        "cases": {},
        "runs": [],
        "reviews": [],
    }


def _load() -> dict:
    data = read_json(STORE_FILE, _empty(), strict=True)
    if not isinstance(data, dict):
        raise StateReadError("Phase 3 Lab state has an unsupported format.")
    if data.get("version") != SCHEMA_VERSION:
        raise StateReadError("Phase 3 Lab state has an unsupported format.")
    # Older logs kept a reviewer-expectation namespace; it is no longer read.
    if isinstance(data, dict):
        data.pop("expectations", None)
    required = (
        ("cases", dict),
        ("runs", list),
        ("reviews", list),
    )
    if not all(isinstance(data.get(key), kind) for key, kind in required):
        raise StateReadError("Phase 3 Lab state is incomplete.")
    # Cases seeded before the option-premium chart was removed may still carry
    # that unused payload; drop it so responses stay on the documented shape.
    for case in data["cases"].values():
        if isinstance(case, dict):
            case.pop("premium", None)
            sources = case.get("data_sources")
            if isinstance(sources, dict):
                sources.pop("premium", None)
    if not data["cases"]:
        data["cases"] = _seed_cases()
        _write(data)
    return data


def _write(data: dict) -> None:
    if not write_json(STORE_FILE, data):
        raise OSError("Could not save the Phase 3 Lab log.")


def _trim_runs(data: dict) -> None:
    runs = data.get("runs")
    if isinstance(runs, list) and len(runs) > MAX_RUNS:
        data["runs"] = runs[-MAX_RUNS:]


def _case(data: dict, case_id: str) -> dict:
    case = data["cases"].get(str(case_id))
    if not isinstance(case, dict):
        raise LabError("Case not found. Choose a case and reload the page.")
    return case


def _find_run(data: dict, run_id: str) -> dict:
    run = next((item for item in data["runs"] if item.get("id") == str(run_id)), None)
    if not isinstance(run, dict):
        raise LabError("Run not found. Run the case again.")
    return run


# ── Evidence selection ──────────────────────────────────────────────────


def _observation_visible(observation: dict, case: dict, cutoff: str) -> bool:
    """Admit only observations available by ``cutoff`` from this session/expiry.

    An observation that declares an expiry can only be used when the case
    declares the *same* expiry.  When the case expiry is unknown, an explicitly
    different expiry cannot be proven to belong to this decision, so it is not
    admitted; observations that make no expiry claim (the setup-trace archive)
    are admitted on the session alone.
    """
    observed_at = str(observation.get("observed_at") or "")
    if not observed_at or observed_at > str(cutoff):
        return False
    if str(observation.get("session") or case.get("session")) != str(case.get("session")):
        return False
    observation_expiry = observation.get("expiry")
    case_expiry = case.get("expiry")
    if observation_expiry:
        if not case_expiry or str(observation_expiry) != str(case_expiry):
            return False
    if observation.get("late") and observation.get("source") == "none":
        return False
    return True


def eligible_observations(case: dict, cutoff: str) -> list[dict]:
    visible = [
        observation
        for observation in case.get("observations") or []
        if isinstance(observation, dict) and _observation_visible(observation, case, cutoff)
    ]
    visible.sort(key=lambda item: (str(item.get("observed_at") or ""), str(item.get("id"))))
    return visible


def evidence_cutoff(case: dict, view: str) -> str | None:
    trigger = case.get("trigger") or {}
    if view == VIEW_INTRABAR:
        return str(trigger.get("time") or "") or None
    return str(trigger.get("close_time") or trigger.get("time") or "") or None


def _packet(case: dict, view: str) -> dict | None:
    cutoff = evidence_cutoff(case, view)
    if not cutoff:
        return None
    visible = eligible_observations(case, cutoff)
    if not visible:
        return None
    observation = visible[-1]
    return {
        "observation": observation,
        "cutoff": cutoff,
        "view": view,
        "eligible": visible,
    }


def _evaluate_anchor(case: dict, anchor_key: str, view: str) -> dict:
    anchor = str(anchor_key)
    if anchor == ANCHOR_BROKEN:
        level = case.get("anchors", {}).get("level")
    elif anchor == ANCHOR_ENTRY:
        level = case.get("anchors", {}).get("entry")
    else:
        raise LabError("Unknown strike anchor.")
    if level is None:
        return {
            "available": False,
            "gate": None,
            "reason": "This anchor has no price in the captured case.",
            "anchor": anchor_key,
            "target_strike": None,
            "packet": None,
        }
    cutoff = evidence_cutoff(case, view)
    packet = _packet(case, view)
    target = _target_strike(float(level), case.get("settings") or GATE_SETTINGS)
    if packet is None:
        return {
            "available": False,
            "gate": None,
            "reason": (
                f"No OI observation is available by the {view.replace('_', '-')} "
                f"cutoff {cutoff or 'unknown'}; the gate cannot be evaluated."
            ),
            "anchor": anchor_key,
            "target_strike": target,
            "packet": None,
        }
    gate = evaluate_gate(
        case.get("side") or "CE",
        float(level),
        case.get("settings") or GATE_SETTINGS,
        packet["observation"]["rows"],
    )
    return {
        "available": True,
        "gate": gate,
        "reason": gate["reason"],
        "anchor": anchor_key,
        "anchor_level": float(level),
        "target_strike": target,
        "packet": packet,
    }


def _evidence_brief(packet: dict | None) -> dict | None:
    if not packet:
        return None
    observation = packet["observation"]
    return {
        "observation_id": observation.get("id"),
        "role": observation.get("role"),
        "role_label": observation.get("role_label"),
        "observed_at": observation.get("observed_at"),
        "source": observation.get("source"),
        "source_ref": observation.get("source_ref"),
        "late": bool(observation.get("late")),
        "ladder_source": observation.get("ladder_source"),
        "session": observation.get("session"),
        "expiry": observation.get("expiry"),
        "cutoff": packet.get("cutoff"),
        "view": packet.get("view"),
        "eligible_observation_ids": [
            item.get("id") for item in packet.get("eligible") or []
        ],
        "note": observation.get("note") or "",
        "recorded": observation.get("recorded"),
    }


# ── Hash identity ───────────────────────────────────────────────────────


def case_content_hash(case: dict) -> str:
    return _hash_payload(
        {
            "id": case.get("id"),
            "revision": case.get("revision"),
            "side": case.get("side"),
            "session": case.get("session"),
            "expiry": case.get("expiry"),
            "anchors": case.get("anchors"),
            "trigger": case.get("trigger"),
            "events": case.get("events"),
            "settings": case.get("settings"),
            "bars": case.get("bars"),
            "observations": case.get("observations"),
            "phase3": case.get("phase3"),
        }
    )


def gate_input_hash(case: dict, anchor_key: str, view: str, evaluation: dict) -> str:
    """Identity of the exact gate input: anchor level, settings and ladder."""
    packet = evaluation.get("packet")
    rows = []
    if packet:
        rows = [
            {
                "strike": row.get("strike"),
                "put_lakh": row.get("put_lakh"),
                "call_lakh": row.get("call_lakh"),
                "missing": row.get("missing"),
            }
            for row in packet["observation"].get("rows") or []
        ]
    return _hash_payload(
        {
            "case_id": case.get("id"),
            "case_revision": case.get("revision"),
            "side": case.get("side"),
            "anchor": anchor_key,
            "view": view,
            "settings": case.get("settings"),
            "anchor_level": (
                case.get("anchors", {}).get("level")
                if anchor_key == ANCHOR_BROKEN
                else case.get("anchors", {}).get("entry")
            ),
            "observation": (packet or {}).get("observation", {}).get("id")
            if packet
            else None,
            "rows": rows,
        }
    )


# ── Candidate strikes ──────────────────────────────────────────────────


def candidate_strikes(case: dict, reference: float | None = None) -> list[float]:
    """Initial "should have considered" universe for the case.

    Entry ATM plus one strike step either side is always included; the actual
    reference and the recorded target are pinned even when they sit far away.
    """
    settings = case.get("settings") or GATE_SETTINGS
    step = max(1, int(settings.get("oi_strike_step") or 50))
    candidates: set[float] = set()
    entry = _optional_finite(case.get("anchors", {}).get("entry"))
    level = _optional_finite(case.get("anchors", {}).get("level"))
    if entry is not None:
        # Initially: one strike step either side of the entry ATM.
        atm = _target_strike(entry, settings)
        candidates.update({atm, atm - step, atm + step})
        if level is not None:
            candidates.add(_target_strike(level, settings))
    elif level is not None:
        target = _target_strike(level, settings)
        candidates.update({target, target - step, target + step})
    if reference is not None:
        candidates.add(float(reference))
    return sorted(round(strike, 2) for strike in candidates if strike > 0)


def _evidence_by_strike(case: dict, cutoff: str | None) -> dict[float, dict]:
    if not cutoff:
        return {}
    found: dict[float, dict] = {}
    for observation in eligible_observations(case, cutoff):
        for row in observation.get("rows") or []:
            strike = round(float(row.get("strike") or 0.0), 2)
            if strike <= 0:
                continue
            found[strike] = {
                "strike": strike,
                "observation_id": observation.get("id"),
                "role": observation.get("role"),
                "role_label": observation.get("role_label"),
                "observed_at": observation.get("observed_at"),
                "source": observation.get("source"),
                "put_lakh": row.get("put_lakh"),
                "call_lakh": row.get("call_lakh"),
                "missing": row.get("missing"),
            }
    return found


def candidate_rows(case: dict, reference: float | None = None) -> list[dict]:
    """Strike universe with the evidence (or the honest gap) each strike has."""
    settings = case.get("settings") or GATE_SETTINGS
    step = max(1, int(settings.get("oi_strike_step") or 50))
    entry = _optional_finite(case.get("anchors", {}).get("entry"))
    level = _optional_finite(case.get("anchors", {}).get("level"))
    entry_atm = _target_strike(entry, settings) if entry is not None else None
    level_target = _target_strike(level, settings) if level is not None else None
    cutoff = evidence_cutoff(case, VIEW_BAR_CLOSE)
    evidence = _evidence_by_strike(case, cutoff)
    side = str(case.get("side") or "CE").upper()
    rows: list[dict] = []
    for strike in candidate_strikes(case, reference):
        found = evidence.get(round(float(strike), 2))
        roles: list[str] = []
        reasons: list[str] = []
        if reference is not None and abs(float(strike) - float(reference)) < 1e-6:
            roles.append("actual_reference")
        if entry_atm is not None and abs(float(strike) - entry_atm) < 1e-6:
            roles.append("entry_atm")
        if level_target is not None and abs(float(strike) - level_target) < 1e-6:
            roles.append("level_target")
        if not _has_non_nearby_role(roles):
            roles.append("nearby")
        if found is None:
            reasons.append(
                "No captured observation for this strike — its OI and gate "
                "outcome are unknown from this record."
            )
        elif found.get("missing", {}).get("put") or found.get("missing", {}).get("call"):
            reasons.append("One leg is missing in the captured row.")
        row = {
            "strike": round(float(strike), 2),
            "distance_to_entry": None
            if entry is None
            else round(float(strike) - float(entry), 2),
            "distance_to_level": None
            if level is None
            else round(float(strike) - float(level), 2),
            "is_entry_atm": bool(entry_atm is not None and abs(float(strike) - entry_atm) < 1e-6),
            "is_level_target": bool(
                level_target is not None and abs(float(strike) - level_target) < 1e-6
            ),
            "roles": roles,
            "observed": found is not None,
            "observed_at": found.get("observed_at") if found else None,
            "observation_id": found.get("observation_id") if found else None,
            "evidence_role": found.get("role") if found else None,
            "put_lakh": found.get("put_lakh") if found else None,
            "call_lakh": found.get("call_lakh") if found else None,
            "diff_lakh": _diff_for_side(side, found.get("put_lakh"), found.get("call_lakh"))
            if found
            else None,
            "evidence_source": found.get("source") if found else None,
            "reasons": reasons,
            "steps_from_entry_atm": (
                round((float(strike) - entry_atm) / step, 2)
                if entry_atm is not None
                else None
            ),
        }
        rows.append(row)
    return rows


def _has_non_nearby_role(roles: list[str]) -> bool:
    return any(role != "nearby" for role in roles)


# ── Run construction ───────────────────────────────────────────────────


def _recorded_comparison(case: dict, anchor_key: str, view: str, gate: dict | None) -> dict | None:
    recorded = case.get("recorded") or {}
    recorded_gate = recorded.get("gate")
    if not recorded_gate or recorded_gate == "NOT_REACHED":
        return None
    if str(anchor_key) != ANCHOR_BROKEN:
        return None
    if str(view) != VIEW_BAR_CLOSE:
        return None
    computed_gate = _gate_outcome(gate, reached=True)
    ok = True
    checks: list[dict] = []
    recorded_ref = _optional_finite(recorded.get("ref_strike"))
    computed_ref = _optional_finite((gate or {}).get("ref_strike"))
    recorded_diff = _optional_finite(recorded.get("diff"))
    computed_diff = _optional_finite((gate or {}).get("diff"))
    recorded_threshold = _optional_finite(recorded.get("threshold"))
    computed_threshold = _optional_finite((gate or {}).get("threshold"))

    def check(label: str, wanted: Any, got: Any, match: bool) -> None:
        nonlocal ok
        ok = ok and bool(match)
        checks.append(
            {"label": label, "recorded": wanted, "computed": got, "matches": bool(match)}
        )

    check("Gate result", str(recorded_gate), computed_gate, str(recorded_gate) == computed_gate)
    check(
        "Reference strike",
        recorded_ref,
        computed_ref,
        recorded_ref is not None
        and computed_ref is not None
        and abs(recorded_ref - computed_ref) < 1e-6,
    )
    check(
        "Directional difference (lakh)",
        recorded_diff,
        computed_diff,
        recorded_diff is not None
        and computed_diff is not None
        and round(recorded_diff, 2) == round(computed_diff, 2),
    )
    check(
        "Threshold (lakh)",
        recorded_threshold,
        computed_threshold,
        recorded_threshold is not None
        and computed_threshold is not None
        and abs(recorded_threshold - computed_threshold) < 1e-9,
    )
    return {
        "anchor": anchor_key,
        "view": view,
        "matches_recorded": ok,
        "checks": checks,
        "recorded": {
            "gate": recorded_gate,
            "ref_strike": recorded_ref,
            "diff": recorded_diff,
            "threshold": recorded_threshold,
            "pcr": recorded.get("pcr"),
            "observed_at": recorded.get("observed_at"),
            "source": recorded.get("source"),
        },
        "computed": {
            "gate": computed_gate,
            "ref_strike": computed_ref,
            "diff": computed_diff,
            "threshold": computed_threshold,
            "pcr": (gate or {}).get("pcr"),
        },
        "pcr_note": (
            "The recorded PCR used the full live chain; the Lab's ladder PCR is "
            "computed only from the captured/reconstructed rows and is not "
            "comparable unless the whole ladder was archived."
        ),
    }


def anchor_label(anchor_key: str) -> str:
    return ANCHOR_LABELS.get(str(anchor_key), str(anchor_key))


def _run_record(case: dict, anchor_key: str, view: str) -> dict:
    evaluation = _evaluate_anchor(case, anchor_key, view)
    packet = evaluation.get("packet")
    level = evaluation.get("anchor_level")
    if level is None:
        level = (
            case.get("anchors", {}).get("level")
            if anchor_key == ANCHOR_BROKEN
            else case.get("anchors", {}).get("entry")
        )
    gate = evaluation.get("gate")
    reached = bool((case.get("phase3") or {}).get("reached"))
    anchor_level = _optional_finite(level)
    used_reference = (
        (gate or {}).get("ref_strike") if (gate or {}).get("near_ok") is not False else None
    )
    return {
        "id": uuid.uuid4().hex[:16],
        "case_id": case.get("id"),
        "case_revision": int(case.get("revision") or 1),
        "at": iso(ist_now()),
        "reached": reached,
        "status": _gate_outcome(gate, reached=reached),
        "anchor": {
            "key": anchor_key,
            "label": anchor_label(anchor_key),
            "short": ANCHOR_SHORT.get(anchor_key, anchor_key),
            "level": anchor_level,
            "role": (
                "current rule"
                if anchor_key == ANCHOR_ENTRY
                else "captured evidence (historical replay)"
            ),
        },
        "view": {
            "key": view,
            "label": VIEW_LABELS.get(view, view),
            "cutoff": evidence_cutoff(case, view),
            "note": VIEW_NOTES.get(view, ""),
        },
        "settings": dict(case.get("settings") or GATE_SETTINGS),
        "strategy_fingerprint": _LOADED_STRATEGY_SHA,
        "strategy_file": "nifty_three_phase.py",
        "case_hash": case_content_hash(case),
        "input_hash": gate_input_hash(case, anchor_key, view, evaluation),
        "case_snapshot": json_safe(case),
        "gate": gate,
        "target_strike": evaluation.get("target_strike"),
        "reference_strike": used_reference,
        "used_row": used_reference is not None,
        "available": bool(evaluation.get("available")),
        "reason": evaluation.get("reason") or "",
        "evidence": _evidence_brief(packet),
        "candidate_strikes": candidate_strikes(case, (gate or {}).get("ref_strike")),
        "recorded_comparison": _recorded_comparison(case, anchor_key, view, gate),
        "data_sources": case.get("data_sources"),
        "notes": _run_notes(case, anchor_key, view, gate, evaluation),
    }


def _run_notes(
    case: dict,
    anchor_key: str,
    view: str,
    gate: dict | None,
    evaluation: dict,
) -> list[str]:
    notes: list[str] = []
    if not (case.get("phase3") or {}).get("reached"):
        # Phase 3 Lab not-reached-2026-12-11-ce-25776 r1 (8c8f925fb71548db) · #P3TestCase3 · review verdict: correct —
        # record NOT_REACHED — the 12:25 breakout above 25,776.10 never
        # triggered Phase 2, so only the skipped-Phase-3 outcome is recorded
        # and the 12:30 breakout snapshot (25,800, BLOCK) stays context only.
        # The system must not evaluate or worry about Phase 3 until Phase 2 is
        # actually activated.
        notes.append(
            f"Phase 3 not reached: {case.get('phase3', {}).get('reason') or 'Phase 2 did not trigger'}."
        )
        return notes
    if gate is None:
        notes.append(str(evaluation.get("reason") or "No gate result."))
        return notes
    target = evaluation.get("target_strike")
    used_row = gate.get("near_ok") is not False
    if not gate.get("available"):
        notes.append("The gate was unavailable: " + str(gate.get("reason") or ""))
    elif not used_row:
        notes.append(
            f"Target strike {target:.0f} has no row in the captured ladder, so "
            "no OI row supplied the directional difference: "
            f"{gate.get('reason')}."
        )
    elif gate.get("ref_strike") is not None:
        notes.append(
            f"{gate['side']} difference uses {gate['ref_strike']:.0f} "
            f"({gate.get('diff'):+.2f} lakh vs threshold {gate.get('threshold'):.2f} lakh)."
            if gate.get("diff") is not None
            else f"Reference strike {gate['ref_strike']:.0f}."
        )
    if anchor_key == ANCHOR_ENTRY:
        notes.append(
            "Current Phase-3 rule: the reference strike is resolved from the "
            "Phase-2 entry price. The captured gate was evaluated at the "
            "broken level's strike and is kept as historical evidence."
        )
    else:
        notes.append(
            "Historical capture replay: this reruns the broken-level anchor "
            "exactly as the recorded gate did. The current rule anchors the "
            "strike on the Phase-2 entry price instead."
        )
    if str(view) == VIEW_INTRABAR:
        notes.append(VIEW_NOTES[VIEW_INTRABAR])
    notes.append(
        "No option contract was bought: execution evidence is out of scope for "
        "this Lab."
    )
    return notes


def _run_summary(run: dict) -> dict:
    gate = run.get("gate") if isinstance(run.get("gate"), dict) else None
    evidence = run.get("evidence") if isinstance(run.get("evidence"), dict) else {}
    return {
        "id": run.get("id"),
        "case_id": run.get("case_id"),
        "case_revision": run.get("case_revision"),
        "at": run.get("at"),
        "reached": bool(run.get("reached")),
        "status": run.get("status"),
        "anchor": run.get("anchor"),
        "view": run.get("view"),
        "gate": {
            "passed": gate.get("passed"),
            "available": gate.get("available"),
            "near_ok": gate.get("near_ok"),
            "reason": gate.get("reason"),
            "ref_strike": gate.get("ref_strike"),
            "diff": gate.get("diff"),
            "threshold": gate.get("threshold"),
            "target_strike": gate.get("target_strike"),
        }
        if gate
        else None,
        "reference_strike": run.get("reference_strike"),
        "target_strike": run.get("target_strike"),
        "used_row": bool(run.get("used_row")),
        "available": bool(run.get("available")),
        "reason": run.get("reason"),
        "evidence": {
            "observation_id": evidence.get("observation_id"),
            "observed_at": evidence.get("observed_at"),
            "role": evidence.get("role"),
            "role_label": evidence.get("role_label"),
            "source": evidence.get("source"),
            "late": evidence.get("late"),
            "cutoff": evidence.get("cutoff"),
        },
        "input_hash": run.get("input_hash"),
        "case_hash": run.get("case_hash"),
        "strategy_fingerprint": run.get("strategy_fingerprint"),
        "settings": run.get("settings"),
        "recorded_comparison": run.get("recorded_comparison"),
        "notes": run.get("notes") or [],
        "candidate_strikes": run.get("candidate_strikes") or [],
    }


# ── Engine fingerprint ─────────────────────────────────────────────────


def engine_status() -> dict:
    disk = _file_sha(STRATEGY_FILE)
    loaded = _LOADED_STRATEGY_SHA
    restart = bool(loaded and disk and loaded != disk)
    changed = []
    if restart:
        changed.append(
            {
                "file": "nifty_three_phase.py",
                "loaded": loaded,
                "disk": disk,
            }
        )
    return {
        "ok": True,
        "strategy_fingerprint": loaded,
        "disk_fingerprint": disk,
        "loaded_at": _LOADED_AT,
        "restart_required": restart,
        "changed_files": changed,
        "note": (
            "The Flask process is running strategy code loaded earlier. "
            "Restart the server before trusting a new run."
            if restart
            else "Loaded strategy code matches the file on disk."
        ),
    }


# ── Catalog / case detail ──────────────────────────────────────────────


def _latest_review_for_case(data: dict, case: dict) -> dict | None:
    matches = [
        review
        for review in data.get("reviews") or []
        if review.get("case_id") == case.get("id")
        and int(review.get("case_revision") or 0) == int(case.get("revision") or 1)
    ]
    return matches[-1] if matches else None


def _review_for_run(data: dict, run_id: str) -> dict | None:
    matches = [review for review in data.get("reviews") or [] if review.get("run_id") == run_id]
    return matches[-1] if matches else None


def _runs_for_case(data: dict, case_id: str) -> list[dict]:
    return [
        run
        for run in data.get("runs") or []
        if run.get("case_id") == case_id and isinstance(run, dict)
    ]


def _case_summary(data: dict, case: dict) -> dict:
    runs = _runs_for_case(data, case.get("id"))
    revision = int(case.get("revision") or 1)
    revision_runs = [run for run in runs if int(run.get("case_revision") or 0) == revision]
    latest = revision_runs[-1] if revision_runs else (runs[-1] if runs else None)
    review = _latest_review_for_case(data, case)
    recorded = case.get("recorded") or {}
    return {
        "id": case.get("id"),
        "kind": case.get("kind"),
        "title": case.get("title"),
        "question": case.get("question"),
        "side": case.get("side"),
        "track": case.get("track"),
        "stage": case.get("stage"),
        "setup_id": case.get("setup_id"),
        "session": case.get("session"),
        "expiry": case.get("expiry"),
        "expiry_source": case.get("expiry_source"),
        "revision": revision,
        "origin": case.get("origin"),
        "frozen": bool(case.get("frozen")),
        "editable": bool(case.get("editable")),
        "anchors": {
            "level": case.get("anchors", {}).get("level"),
            "level_label": case.get("anchors", {}).get("level_label"),
            "entry": case.get("anchors", {}).get("entry"),
            "entry_label": case.get("anchors", {}).get("entry_label"),
            "entry_atm": (
                _target_strike(
                    float(case["anchors"]["entry"]),
                    case.get("settings") or GATE_SETTINGS,
                )
                if _optional_finite(case.get("anchors", {}).get("entry")) is not None
                else None
            ),
        },
        "phase3": case.get("phase3"),
        "recorded": recorded,
        "latest_run": _run_summary(latest) if latest else None,
        "run_count": len(runs),
        "current_revision_run_count": len(revision_runs),
        "last_run_at": latest.get("at") if latest else None,
        "review_status": (review or {}).get("verdict") or "unreviewed",
        "review": {
            "id": review.get("id"),
            "verdict": review.get("verdict"),
            "notes": review.get("notes"),
            "at": review.get("at"),
            "run_id": review.get("run_id"),
        }
        if review
        else None,
        "content_hash": case_content_hash(case),
    }


def _defaults() -> dict:
    base = Nifty3PConfig()
    return {
        "oi_threshold": base.oi_threshold,
        "oi_strike_step": base.oi_strike_step,
        "oi_strike_offset": base.oi_strike_offset,
        "oi_require_near": base.oi_require_near,
        "pcr_min_ce": base.pcr_min_ce,
        "pcr_max_pe": base.pcr_max_pe,
    }


def catalog() -> dict:
    with _LOCK:
        data = _load()
        cases = [_case_summary(data, case) for case in data["cases"].values()]
        return {
            "ok": True,
            "cases": cases,
            "engine": engine_status(),
            "defaults": _defaults(),
            "threshold_defaults": dict(GATE_SETTINGS),
            "verdicts": {key: VERDICT_LABELS[key] for key in VERDICTS},
            "sources": {
                "index": {
                    "label": "NIFTY 50 · five-minute candles",
                    "kind": "local_csv",
                    "path": "data/NIFTY50_minutes5.csv",
                },
                "trace": {
                    "label": "Setup-trace archive",
                    "kind": "state/nifty_setup_traces.json",
                },
            },
            "notes": [
                "Evidence only: no order is placed and no option contract is claimed.",
                "Recorded gate results come from the live desk's captured snapshot; "
                "synthetic cases are labelled fixtures.",
            ],
        }


def case_detail(case_id: str) -> dict:
    with _LOCK:
        data = _load()
        case = _case(data, case_id)
        runs = _runs_for_case(data, case.get("id"))
        review = _latest_review_for_case(data, case)
        summary = _case_summary(data, case)
    history = []
    for run in runs[-30:]:
        item = _run_summary(run)
        run_review = _review_for_run(data, run.get("id"))
        item["review_status"] = (run_review or {}).get("verdict") or "unreviewed"
        history.append(item)
    return {
        "ok": True,
        "case": case,
        "summary": summary,
        "history": history,
        "runs": history,
        "review": summary.get("review"),
        "engine": engine_status(),
    }


# ── Runs ───────────────────────────────────────────────────────────────


def run_case(case_id: str, anchor: str = DEFAULT_ANCHOR, view: str = VIEW_BAR_CLOSE) -> dict:
    anchor = str(anchor or DEFAULT_ANCHOR)
    view = str(view or VIEW_BAR_CLOSE)
    if anchor not in ANCHOR_LABELS:
        raise LabError("Unknown strike anchor.")
    if view not in VIEW_LABELS:
        raise LabError("Unknown evidence view.")
    status = engine_status()
    if status["restart_required"]:
        raise RestartRequired(
            "Restart required: the Flask process is still running strategy code "
            "loaded before the latest nifty_three_phase.py edit. Restart the "
            "server, refresh this page, then run the case again."
        )
    with _LOCK:
        data = _load()
        case = _case(data, case_id)
        run = _run_record(case, anchor, view)
        data["runs"].append(run)
        _trim_runs(data)
        _write(data)
    return {
        "ok": True,
        "run": _run_summary(run),
        "detail": run,
        "engine": engine_status(),
        "case": _case_summary(data, case),
    }


def get_run(run_id: str) -> dict:
    with _LOCK:
        data = _load()
        run = _find_run(data, run_id)
        review = _review_for_run(data, run_id)
        case_snapshot = run.get("case_snapshot")
        if not isinstance(case_snapshot, dict):
            case_snapshot = data["cases"].get(run.get("case_id"))
        current = data["cases"].get(run.get("case_id"))
        return {
            "ok": True,
            "run": _run_summary(run),
            "detail": run,
            "case": case_snapshot,
            "current_case": _case_summary(data, current) if isinstance(current, dict) else None,
            "review": review,
            "engine": engine_status(),
        }


# ── Case edits (new revision) ──────────────────────────────────────────


def _clean_settings(patch: dict, base: dict) -> dict:
    if not isinstance(patch, dict):
        raise LabError("Settings must be an object.")
    out = dict(base)
    if "oi_threshold" in patch:
        out["oi_threshold"] = round(
            _finite(patch.get("oi_threshold"), "OI threshold", minimum=0.0), 4
        )
    if "oi_strike_step" in patch:
        step = _finite(patch.get("oi_strike_step"), "Strike step", minimum=1.0)
        if step != int(step):
            raise LabError("Strike step must be a whole number.")
        if step > 500:
            raise LabError("Strike step must be 500 points or less.")
        out["oi_strike_step"] = int(step)
    if "oi_strike_offset" in patch:
        offset = _finite(patch.get("oi_strike_offset"), "Strike offset")
        if offset != int(offset):
            raise LabError("Strike offset must be a whole number.")
        if abs(offset) > 1000:
            raise LabError("Strike offset must be within ±1000 points.")
        out["oi_strike_offset"] = int(offset)
    if "oi_require_near" in patch:
        out["oi_require_near"] = bool(patch.get("oi_require_near"))
    if "pcr_min_ce" in patch:
        out["pcr_min_ce"] = round(
            _finite(patch.get("pcr_min_ce"), "CE PCR minimum", minimum=0.0), 4
        )
    if "pcr_max_pe" in patch:
        out["pcr_max_pe"] = round(
            _finite(patch.get("pcr_max_pe"), "PE PCR maximum", minimum=0.0), 4
        )
    return out


def _clean_ladder(rows: Any) -> list[dict]:
    if not isinstance(rows, list) or not rows:
        raise LabError("Enter at least one OI ladder row.")
    if len(rows) > MAX_LADDER_ROWS:
        raise LabError(f"The ladder is limited to {MAX_LADDER_ROWS} rows.")
    cleaned: list[dict] = []
    seen: set[float] = set()
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise LabError(f"Ladder row {index} must be an object.")
        strike = round(
            _finite(row.get("strike"), f"Strike in ladder row {index}", minimum=0.01), 2
        )
        if strike in seen:
            raise LabError(f"Duplicate strike {strike:.0f} in the ladder.")
        seen.add(strike)
        put_raw = row.get("put_lakh")
        call_raw = row.get("call_lakh")
        put = None if put_raw in (None, "") else _finite(
            put_raw, f"Put OI in ladder row {index}", minimum=0.0
        )
        call = None if call_raw in (None, "") else _finite(
            call_raw, f"Call OI in ladder row {index}", minimum=0.0
        )
        if put is None and call is None:
            raise LabError(f"Ladder row {index} needs at least one OI leg.")
        cleaned.append(_row_from_lakhs(strike, put, call, source="reviewer_edit"))
    return sorted(cleaned, key=lambda item: item["strike"])


def _synthetic_observation(case: dict, rows: list[dict]) -> dict:
    decision_clock = "13:00"
    trigger = case.get("trigger") or {}
    bars = case.get("bars") or []
    decision_index = _index_for_clock(bars, decision_clock)
    if decision_index is None:
        decision_index = int(trigger.get("bar_index") or 0) + 1
    gate = evaluate_gate(
        case.get("side") or "CE",
        float(case["anchors"]["level"]) if case.get("anchors", {}).get("level") else 0.0,
        case.get("settings") or GATE_SETTINGS,
        rows,
    )
    return {
        "id": f"entry_gate@{decision_clock}",
        "role": "entry_gate",
        "role_label": "Entry gate",
        "observed_at": decision_clock,
        "session": case.get("session"),
        "expiry": case.get("expiry"),
        "source": "synthetic_fixture",
        "source_ref": "fixture",
        "late": False,
        "bar_index": int(decision_index),
        "rows": rows,
        "ladder_source": "synthetic_fixture",
        "reconstruction_exact": True,
        "recorded": {
            "gate": "PASS" if gate["passed"] else "BLOCK",
            "passed": bool(gate["passed"]),
            "available": bool(gate["available"]),
            "strike": gate["ref_strike"],
            "diff": gate["diff"],
            "threshold": gate["threshold"],
            "put_oi": gate["put_oi"],
            "call_oi": gate["call_oi"],
            "pcr": gate["pcr"],
            "reason": gate["reason"],
            "source": "synthetic_fixture",
            "observed_at": decision_clock,
        },
        "note": (
            "Deterministic practice ladder observed at the decision cutoff. "
            "It exists only in the Lab."
        ),
    }


def save_case(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise LabError("The case payload must be an object.")
    case_id = str(raw.get("case_id") or raw.get("id") or "").strip()
    with _LOCK:
        data = _load()
        case = _case(data, case_id)
        if case.get("frozen") or not case.get("editable"):
            raise LabError(
                "This recorded case is frozen evidence and cannot be edited. "
                "Edit the synthetic practice case, or file the difference as a "
                "review on a run."
            )
        revision = int(case.get("revision") or 1)
        if raw.get("revision") not in (None, ""):
            try:
                requested = int(raw.get("revision"))
            except (TypeError, ValueError):
                raise LabError("The case revision must be a whole number.") from None
            if requested != revision:
                raise LabError(
                    "This case changed in another tab. Reload it before saving a "
                    "new revision."
                )
        base_settings = dict(case.get("settings") or GATE_SETTINGS)
        settings = _clean_settings(raw.get("settings") or {}, base_settings)
        ladder_raw = raw.get("ladder")
        if ladder_raw is None:
            rows = [dict(row) for row in (case.get("observations") or [{}])[-1].get("rows") or []]
        else:
            rows = _clean_ladder(ladder_raw)
        updated = json.loads(json.dumps(case))
        updated["settings"] = settings
        updated["revision"] = revision + 1
        updated["origin"] = "edit"
        updated["updated_at"] = iso(ist_now())
        updated["observations"] = [_synthetic_observation(updated, rows)]
        updated["recorded"] = _recorded_summary(
            updated["observations"][0]["recorded"], updated["observations"]
        )
        updated["phase3"] = {
            "reached": True,
            "status": "PASS" if updated["observations"][0]["recorded"]["passed"] else "BLOCK",
            "reason": updated["observations"][0]["recorded"]["reason"],
        }
        data["cases"][case_id] = updated
        _write(data)
        return {
            "ok": True,
            "case": _case_summary(data, updated),
            "revision": updated["revision"],
            "changed": True,
            "previous_revision": revision,
        }


# ── Reviews ────────────────────────────────────────────────────────────


def _validate_review_notes(verdict: str, notes: str) -> str:
    if verdict in {"change_requested", "needs_evidence"} and len(notes.strip()) < 3:
        raise LabError(
            "Explain what you observed and what should change (or which evidence is missing)."
        )
    if verdict == "correct" and not notes:
        return "Reviewed against the captured evidence."
    return notes


def save_review(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise LabError("The review payload must be an object.")
    run_id = str(raw.get("run_id") or "").strip()
    verdict = str(raw.get("verdict") or "").strip()
    if verdict not in VERDICTS:
        raise LabError("Choose Correct, Wrong, or Need more data.")
    notes = _validate_review_notes(
        verdict, _text(raw.get("notes"), "Review note", 4000, required=False)
    )
    with _LOCK:
        data = _load()
        run = _find_run(data, run_id)
        review = {
            "id": uuid.uuid4().hex[:16],
            "run_id": run.get("id"),
            "case_id": run.get("case_id"),
            "case_revision": int(run.get("case_revision") or 1),
            "at": iso(ist_now()),
            "verdict": verdict,
            "verdict_label": VERDICT_LABELS[verdict],
            "notes": notes,
            "run_input_hash": run.get("input_hash"),
            "strategy_fingerprint": run.get("strategy_fingerprint"),
            "anchor": run.get("anchor"),
            "view": run.get("view"),
            "gate": (run.get("gate") or {}).get("reason"),
        }
        data["reviews"].append(review)
        if len(data["reviews"]) > 500:
            data["reviews"] = data["reviews"][-500:]
        _write(data)
        return {
            "ok": True,
            "review": review,
            "run": _run_summary(run),
        }


# ── Run comparison ─────────────────────────────────────────────────────


def compare_runs(baseline_id: str, comparison_id: str) -> dict:
    baseline_id = str(baseline_id or "").strip()
    comparison_id = str(comparison_id or "").strip()
    if not baseline_id or not comparison_id:
        raise LabError("Choose a baseline run and a comparison run.")
    if baseline_id == comparison_id:
        raise LabError("Choose two different runs to compare.")
    with _LOCK:
        data = _load()
        baseline = _find_run(data, baseline_id)
        comparison = _find_run(data, comparison_id)
        baseline_review = _review_for_run(data, baseline_id)
        comparison_review = _review_for_run(data, comparison_id)
    baseline_gate = baseline.get("gate") or {}
    comparison_gate = comparison.get("gate") or {}
    settings_changed = []
    baseline_settings = baseline.get("settings") or {}
    comparison_settings = comparison.get("settings") or {}
    for key in sorted(set(baseline_settings) | set(comparison_settings)):
        before = baseline_settings.get(key)
        after = comparison_settings.get(key)
        if before != after:
            settings_changed.append({"key": key, "before": before, "after": after})
    baseline_candidates = [float(strike) for strike in baseline.get("candidate_strikes") or []]
    comparison_candidates = [float(strike) for strike in comparison.get("candidate_strikes") or []]
    added = sorted(set(comparison_candidates) - set(baseline_candidates))
    removed = sorted(set(baseline_candidates) - set(comparison_candidates))
    baseline_status = baseline.get("status")
    comparison_status = comparison.get("status")
    baseline_ref = _optional_finite(baseline.get("reference_strike"))
    comparison_ref = _optional_finite(comparison.get("reference_strike"))
    reference_changed = (baseline_ref is None) != (comparison_ref is None) or (
        baseline_ref is not None
        and comparison_ref is not None
        and abs(baseline_ref - comparison_ref) > 1e-9
    )
    notes: list[str] = []
    if baseline.get("case_id") != comparison.get("case_id"):
        notes.append("The runs belong to different cases; compare them only for context.")
    if int(baseline.get("case_revision") or 0) != int(comparison.get("case_revision") or 0):
        notes.append(
            f"Different case revisions (r{baseline.get('case_revision')} → "
            f"r{comparison.get('case_revision')})."
        )
    if baseline.get("input_hash") == comparison.get("input_hash"):
        notes.append("Identical gate inputs: the rerun must reproduce the same answer.")
    else:
        notes.append("Gate inputs differ; the comparison shows what changed.")
    if baseline_status != comparison_status:
        notes.append(f"Gate result changed: {baseline_status} → {comparison_status}.")
    if reference_changed:
        notes.append(
            f"Reference strike changed: {baseline_ref if baseline_ref is not None else 'none'} → "
            f"{comparison_ref if comparison_ref is not None else 'none'}."
        )
    if added or removed:
        notes.append(
            "Candidate set changed"
            + (f"; added {', '.join(f'{x:.0f}' for x in added)}" if added else "")
            + (f"; removed {', '.join(f'{x:.0f}' for x in removed)}" if removed else "")
            + "."
        )
    if settings_changed:
        notes.append(
            "Settings changed: "
            + ", ".join(f"{item['key']} {item['before']} → {item['after']}" for item in settings_changed)
            + "."
        )
    if baseline.get("strategy_fingerprint") != comparison.get("strategy_fingerprint"):
        notes.append("Strategy code fingerprint changed between the runs.")
    return {
        "ok": True,
        "baseline": _run_summary(baseline),
        "comparison": _run_summary(comparison),
        "same_case": baseline.get("case_id") == comparison.get("case_id"),
        "same_revision": int(baseline.get("case_revision") or 0)
        == int(comparison.get("case_revision") or 0),
        "same_inputs": baseline.get("input_hash") == comparison.get("input_hash"),
        "settings_changed": settings_changed,
        "anchor_changed": (baseline.get("anchor") or {}).get("key")
        != (comparison.get("anchor") or {}).get("key"),
        "view_changed": (baseline.get("view") or {}).get("key")
        != (comparison.get("view") or {}).get("key"),
        "result": {
            "changed": baseline_status != comparison_status,
            "baseline_gate": baseline_status,
            "comparison_gate": comparison_status,
        },
        "reference": {
            "baseline": baseline_ref,
            "comparison": comparison_ref,
            "changed": reference_changed,
        },
        "candidate_sets": {
            "baseline": baseline_candidates,
            "comparison": comparison_candidates,
            "added": added,
            "removed": removed,
        },
        "evidence": {
            "baseline": (baseline.get("evidence") or {}).get("observation_id"),
            "comparison": (comparison.get("evidence") or {}).get("observation_id"),
        },
        "reviews": {
            "baseline": (baseline_review or {}).get("verdict") or "unreviewed",
            "comparison": (comparison_review or {}).get("verdict") or "unreviewed",
        },
        "notes": notes,
    }


# ── Coding-agent prompt (parity with the Phase 2 Lab) ─────────────────


PROMPT_TEMPLATE = """Task: Address my Phase 3 Lab review for case {{CASE_ID}} (revision {{CASE_REVISION}}, run {{RUN_ID}}).

Review verdict: {{REVIEW_VERDICT}}                 # correct | change_requested
Case title: {{CASE_TITLE}}
Case comment name: {{P3_TEST_CASE_NAME}}
Question being tested: {{CASE_QUESTION}}
Setup: {{SIDE}} {{TRACK}} · session {{SESSION}} · expiry {{EXPIRY}} · recorded setup {{SETUP_ID}}
Captured broken level (historical anchor): {{LEVEL}} · Phase-2 entry (current rule anchor): {{ENTRY}} · trigger candle: {{TRIGGER}}
Phase-3 settings: {{CASE_SETTINGS_JSON}}
Run under review: {{RUN_SUMMARY}}
Baseline strategy fingerprint (nifty_three_phase.py): {{BASELINE_STRATEGY_SHA}}
Current source hashes: {{CURRENT_HASHES}}

Recorded gate (pinned evidence from the live desk capture — not a rerun):
{{RECORDED_SUMMARY}}

Captured OI ladder the production gate received for this run:
{{RUN_LADDER}}

Candidate strikes and the evidence available at this decision:
{{CANDIDATE_ROWS}}

Captured-anchor comparison (same case, settings and ladder; the recorded gate
anchored the strike on the broken level, the current rule anchors it on the
Phase-2 entry):
{{ENTRY_PRICE_COMPARISON}}

My review and reasoning:
{{REVIEW_TEXT}}

Where to look (current source; line numbers are navigation hints only):
- {{STRATEGY_FILE}}:{{GATE_LINE}} `evaluate_oi_gate` — nearest-strike target, exact-match/fallback branch, directional difference (CE put−call / PE call−put) and threshold comparison. The call sites resolve the target from the Phase-2 entry price.
- {{STRATEGY_FILE}}:{{NEAREST_LINE}} `_nearest_strike` — half-up rounding plus the configured strike offset.
- {{STRATEGY_FILE}}:{{CONVENTION_LINE}} — existing reviewed-case comment convention at the top of the module.
Find the condition by function name and quoted source text, not by line number alone.

In-code comment to add beside the changed or confirmed condition (keep the exact spelling so I can search for it):
# Phase 3 Lab {{CASE_ID}} r{{CASE_REVISION}} ({{RUN_ID}}) · {{P3_TEST_CASE_NAME}} · review verdict: {{REVIEW_VERDICT}} — <my reason from the review, naming the strike and evidence time when relevant>
Every reviewed condition must carry the full tag, the {{P3_TEST_CASE_NAME}} name, the review verdict and the reason. Never leave the placeholder in code; never abbreviate the tag.

Instructions:
1. Inspect the repository and confirm the source hashes above. If they differ from the prompt, identify the changed condition before editing. Treat line numbers as hints; find the condition by function, rule and source text.
2. If verdict is change_requested: use my reasoning and the evidence above to make the smallest strategy change for this exact case. The captured gate used {{LEVEL}} → strike {{RECORDED_REF}}; the current rule resolves the Phase-2 entry {{ENTRY}} → strike {{ENTRY_ATM}}; the threshold is {{THRESHOLD}}. Keep every other Phase-3 setting, the recorded evidence provenance and unrelated branches unchanged. If my note does not clearly say which strike/anchor should be checked and how, ask before changing code.
3. If verdict is correct: preserve the behaviour. Add the case-tagged comment beside the accepted condition using my stated reason. Do not invent reasoning and do not claim that one case proves all market behaviour. If an existing comment already says it clearly, add the case tag there instead of duplicating it.
4. Keep provenance honest. Recorded OI may be a gate-summary reconstruction; a strike without its own observation stays unknown even when the gate needed it; option OI data must not be fabricated. Never place, modify or cancel an order.
5. Add or update a focused regression test (tests/test_phase3_lab.py for Lab behaviour, tests/test_nifty_three_phase.py for gate arithmetic) covering the reviewed anchor, strike resolution and PASS/BLOCK result, and run the Phase 2 + Phase 3 test suites. Do not change historical case data to make a test pass.
6. Return the exact files and conditions changed, a unified diff, tests and results, any behaviour outside this fixture that changed, and any unresolved uncertainty. I will rerun the case and inspect the before/after comparison in the Lab before marking it verified.

Exact reproducible case fixture (frozen case snapshot + gate evidence; the index bars are the project CSV {{INDEX_SOURCE}}):
```json
{{CASE_FIXTURE_JSON}}
```
"""

EVIDENCE_PROMPT_TEMPLATE = """Task: Gather evidence for my Phase 3 Lab review (case {{CASE_ID}}, revision {{CASE_REVISION}}, run {{RUN_ID}}).

Review verdict: needs_evidence
Case title: {{CASE_TITLE}}
Question being tested: {{CASE_QUESTION}}
Setup: {{SIDE}} {{TRACK}} · session {{SESSION}} · expiry {{EXPIRY}} · recorded setup {{SETUP_ID}}
Phase-1 broken level: {{LEVEL}} · Phase-2 index entry: {{ENTRY}} · trigger candle: {{TRIGGER}}
Phase-3 settings: {{CASE_SETTINGS_JSON}}
Run under review: {{RUN_SUMMARY}}
Current source hashes: {{CURRENT_HASHES}}

Recorded gate (pinned evidence from the live desk capture — not a rerun):
{{RECORDED_SUMMARY}}

Captured OI ladder the production gate received for this run:
{{RUN_LADDER}}

Candidate strikes and the evidence available at this decision:
{{CANDIDATE_ROWS}}

Captured-anchor comparison (same case, settings and ladder; the recorded gate
anchored the strike on the broken level, the current rule anchors it on the
Phase-2 entry):
{{ENTRY_PRICE_COMPARISON}}

My review and evidence question:
{{REVIEW_TEXT}}

What the current Lab fixture can and cannot prove:
- It reproduces the production `evaluate_oi_gate` on the captured/synthetic ladder and shows which strike supplied the directional difference.
- The setup-trace archive keeps the reference strike's OI and gate summary, not the complete live chain: strikes without their own observation are unknown and must stay unknown.
- It cannot recover the full option-chain OI for this session/expiry yet; no value may be invented.
- The exact second the index crossed the entry inside the trigger candle is unknown; bar-close and intrabar evidence are labelled separately.

Instructions:
1. Do not change the strategy, the gate logic, the frozen cases or live notification settings for this request.
2. Identify the smallest additional evidence that resolves my question — for example the full option-chain ladder snapshot for the entry observation time with both comparison strikes, the complete option OI history for session {{SESSION}} and expiry {{EXPIRY}}, or a second recorded observation for strike {{ENTRY_ATM}}.
3. Explain what the current fixture proves and what remains unknown, and whether the missing strike would change the PASS/BLOCK decision at the {{THRESHOLD}} threshold.
4. Return the evidence plan, the exact data or commands needed, and any unresolved uncertainty. I will decide the verdict after reviewing the evidence.

Exact reproducible case fixture (frozen case snapshot + gate evidence; the index bars are the project CSV {{INDEX_SOURCE}}):
```json
{{CASE_FIXTURE_JSON}}
```
"""


def _prompt_fmt_strike(value: Any) -> str:
    number = _optional_finite(value)
    return "—" if number is None else f"{number:,.2f}"


def _prompt_fmt_lakh(value: Any) -> str:
    number = _optional_finite(value)
    return "—" if number is None else f"{number:+.2f}L"


def _prompt_fmt_lakh_plain(value: Any) -> str:
    number = _optional_finite(value)
    return "—" if number is None else f"{number:,.2f}L"


def _prompt_hash_lines(items: list[dict]) -> str:
    rows = [
        f"- {item.get('file')}: {item.get('sha256')}"
        for item in items
        if isinstance(item, dict)
    ]
    return "\n" + "\n".join(rows) if rows else "\n- — (missing)"


def _strategy_anchors() -> dict:
    """Line hints for the prompt (navigation only; never treated as stable ids)."""
    path = Path(STRATEGY_FILE)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {"lines": {}, "sha256": None}
    needles = {
        "evaluate_oi_gate": "def evaluate_oi_gate(",
        "nearest_strike": "def _nearest_strike(",
        "exact_match": "elif config.oi_require_near:",
        "fallback": "# No exact nearest-strike row: use the closest available strike.",
        "threshold": "threshold_ok = diff >= float(config.oi_threshold)",
        "pcr": "pcr = (total_put / total_call)",
        "convention": "# Reviewed-rule references use TestCase#",
    }
    found: dict[str, int | None] = {}
    for key, needle in needles.items():
        found[key] = next(
            (index for index, line in enumerate(lines, 1) if needle in line),
            None,
        )
    return {"lines": found, "sha256": _file_sha(path)}


def _prompt_recorded_summary(case: dict) -> str:
    recorded = case.get("recorded") or {}
    phase3 = case.get("phase3") or {}
    lines = [
        f"- Gate: {recorded.get('gate') or '—'} · reference strike "
        f"{_prompt_fmt_strike(recorded.get('ref_strike'))} · difference "
        f"{_prompt_fmt_lakh(recorded.get('diff'))} · threshold "
        f"{_prompt_fmt_lakh_plain(recorded.get('threshold'))} · observed "
        f"{recorded.get('observed_at') or '—'} IST · source {recorded.get('source') or '—'}",
    ]
    if phase3.get("reached") is False:
        lines.append(f"- Phase 3 not reached: {phase3.get('reason') or 'Phase 2 did not trigger'}.")
    if recorded.get("ladder_archived") is False:
        lines.append(
            "- Full live ladder not archived: the reference row is reconstructed "
            "from the captured gate summary; neighbouring strikes are unknown "
            "unless they have their own observation."
        )
    observations = case.get("observations") or []
    if observations:
        lines.append("- Captured observations:")
        for observation in observations:
            snapshot = observation.get("recorded") or {}
            lines.append(
                f"  - {observation.get('role_label') or observation.get('role')} at "
                f"{observation.get('observed_at') or '—'} IST: gate "
                f"{snapshot.get('gate') or '—'} · reference "
                f"{_prompt_fmt_strike(snapshot.get('strike'))} · difference "
                f"{_prompt_fmt_lakh(snapshot.get('diff'))} · source "
                f"{observation.get('source') or '—'}"
                + (" · late observation" if observation.get("late") else "")
            )
    return "\n".join(lines)


def _prompt_run_summary(run: dict) -> str:
    anchor = run.get("anchor") or {}
    view = run.get("view") or {}
    gate = run.get("gate") or {}
    return (
        f"{run.get('id')} · anchor: {anchor.get('label') or anchor.get('key')} "
        f"({_prompt_fmt_strike(anchor.get('level'))}) · timing: "
        f"{view.get('label') or view.get('key')} (cutoff {view.get('cutoff') or '—'} IST) "
        f"· gate: {run.get('status') or '—'} · case revision "
        f"r{run.get('case_revision') or '—'} · run saved at "
        f"{str(run.get('at') or '').replace('T', ' ')[:19]} IST\n"
        f"- Target strike: {_prompt_fmt_strike(run.get('target_strike'))} · reference "
        f"row used: {'none (no row used)' if not run.get('used_row') else _prompt_fmt_strike(run.get('reference_strike'))} "
        f"· difference: {_prompt_fmt_lakh((gate or {}).get('diff'))} · threshold: "
        f"{_prompt_fmt_lakh_plain((gate or {}).get('threshold'))} · PCR: "
        f"{round(float((gate or {}).get('pcr')), 3) if (gate or {}).get('pcr') is not None else '—'}"
        f"{'' if (gate or {}).get('pcr_configured', True) else ' (not configured)'}"
        f"\n- Reason: {run.get('reason') or (gate or {}).get('reason') or '—'}"
    )


def _prompt_ladder_lines(run: dict) -> str:
    gate = run.get("gate") or {}
    rows = gate.get("rows") or []
    if not rows:
        return "- — (missing: this run stored no ladder rows)"
    lines = []
    for row in rows:
        roles = ", ".join(row.get("roles") or []) or "ladder_row"
        missing = row.get("missing") or {}
        missing_bits = [
            leg for leg in ("put", "call") if missing.get(leg)
        ]
        lines.append(
            f"- {_prompt_fmt_strike(row.get('strike'))}: put "
            f"{_prompt_fmt_lakh_plain(row.get('put_lakh')) if row.get('put_lakh') is not None else 'missing'}, call "
            f"{_prompt_fmt_lakh_plain(row.get('call_lakh')) if row.get('call_lakh') is not None else 'missing'}, "
            f"CE difference {_prompt_fmt_lakh(row.get('diff_lakh'))} · roles: {roles}"
            + (f" · missing legs: {', '.join(missing_bits)}" if missing_bits else "")
            + "".join(f" · {reason}" for reason in (row.get("reasons") or []))
        )
    return "\n".join(lines)


_CANDIDATE_ROLE_LABELS = {
    "actual_reference": "actual reference",
    "entry_atm": "current-rule target",
    "level_target": "captured broken-level target",
    "nearby": "nearby",
}


def _prompt_candidate_lines(case: dict, run: dict) -> str:
    reference = _optional_finite(run.get("reference_strike"))
    rows = candidate_rows(case, reference)
    if not rows:
        return "- — (missing: this case stores no candidate strikes)"
    lines = []
    for row in rows:
        evidence = (
            f"observed {row.get('observed_at')} IST ({row.get('evidence_source') or 'captured'})"
            if row.get("observed")
            else "no captured OI row — unknown"
        )
        reasons = " ".join(row.get("reasons") or [])
        roles = ", ".join(
            _CANDIDATE_ROLE_LABELS.get(role, role) for role in row.get("roles") or []
        ) or "nearby"
        lines.append(
            f"- {_prompt_fmt_strike(row.get('strike'))}: distance to entry "
            f"{row.get('distance_to_entry') if row.get('distance_to_entry') is not None else '—'} · "
            f"{evidence} · roles: {roles}"
            + (f" · {reasons}" if reasons else "")
        )
    return "\n".join(lines)


def _prompt_anchor_comparison(case: dict, view: str) -> str:
    lines = []
    for anchor_key in (ANCHOR_BROKEN, ANCHOR_ENTRY):
        evaluation = _evaluate_anchor(case, anchor_key, view)
        gate = evaluation.get("gate") or {}
        lines.append(
            f"- {ANCHOR_LABELS[anchor_key]}: target "
            f"{_prompt_fmt_strike(evaluation.get('target_strike'))} · gate "
            f"{_gate_outcome(gate, reached=True)} · reference "
            f"{'none (no row used)' if gate.get('near_ok') is False else _prompt_fmt_strike(gate.get('ref_strike'))} "
            f"· difference {_prompt_fmt_lakh(gate.get('diff'))} · reason: "
            f"{gate.get('reason') or evaluation.get('reason') or '—'}"
        )
    broken = _evaluate_anchor(case, ANCHOR_BROKEN, view)
    entry = _evaluate_anchor(case, ANCHOR_ENTRY, view)
    broken_outcome = _gate_outcome(broken.get("gate"), reached=True)
    entry_outcome = _gate_outcome(entry.get("gate"), reached=True)
    lines.append(
        f"- The captured gate anchored on the broken level; the current rule "
        f"anchors on the Phase-2 entry price. Gate: {broken_outcome} (captured "
        f"replay) vs {entry_outcome} (current rule)."
    )
    return "\n".join(lines)


def _prompt_review_text(review: dict) -> str:
    return "\n".join(
        [
            f"Verdict: {review.get('verdict_label') or review.get('verdict')}",
            f"Reason: {review.get('notes') or '—'}",
            f"Gate under review: {review.get('gate') or '—'}",
            f"Review recorded: {str(review.get('at') or '').replace('T', ' ')[:19]} IST",
        ]
    )


def _prompt_fixture(case: dict, run: dict, review: dict) -> str:
    payload = {
        "case": {
            key: case.get(key)
            for key in (
                "id",
                "kind",
                "setup_id",
                "title",
                "question",
                "side",
                "track",
                "stage",
                "session",
                "expiry",
                "expiry_source",
                "revision",
                "anchors",
                "trigger",
                "events",
                "settings",
                "phase3",
                "recorded",
                "data_sources",
            )
        },
        "observations": case.get("observations"),
        "index_bars": f"{INDEX_CSV.name} session {case.get('session')} (project CSV, not repeated here)",
        "run": {
            key: run.get(key)
            for key in (
                "id",
                "case_id",
                "case_revision",
                "at",
                "status",
                "reached",
                "anchor",
                "view",
                "settings",
                "strategy_fingerprint",
                "input_hash",
                "case_hash",
                "gate",
                "target_strike",
                "reference_strike",
                "used_row",
                "reason",
                "evidence",
                "candidate_strikes",
                "recorded_comparison",
                "notes",
            )
        },
        "review": {
            key: review.get(key)
            for key in ("id", "verdict", "verdict_label", "notes", "at")
        },
    }
    return json.dumps(json_safe(payload), indent=2, ensure_ascii=False, default=str)


def _render_prompt(template: str, values: dict[str, str]) -> str:
    return re.sub(
        r"\{\{([A-Z0-9_]+)\}\}",
        lambda match: values.get(match.group(1)) or "— (missing)",
        template,
    )


def build_prompt(run_id: str, review_id: str | None = None) -> dict:
    """Render the copy/paste coding-agent prompt from a saved Phase 3 verdict."""
    with _LOCK:
        data = _load()
        run = _find_run(data, run_id)
        reviews = [item for item in data["reviews"] if item.get("run_id") == run_id]
        review = (
            next((item for item in reviews if item.get("id") == review_id), None)
            if review_id
            else (reviews[-1] if reviews else None)
        )
        if not review:
            raise LabError(
                "Save a verdict for this run before generating a coding-agent prompt."
            )
        if review.get("run_id") != run.get("id"):
            raise LabError("The saved review does not belong to this run.")
        case = run.get("case_snapshot")
        if not isinstance(case, dict):
            case = data["cases"].get(run.get("case_id"))
        if not isinstance(case, dict):
            raise LabError("The run's frozen case snapshot is missing.")
        view = str((run.get("view") or {}).get("key") or VIEW_BAR_CLOSE)
        verdict = str(review.get("verdict") or "")
        anchors = case.get("anchors") or {}
        anchors_info = _strategy_anchors()
        line_hints = anchors_info.get("lines") or {}
        recorded_ref = _optional_finite((case.get("recorded") or {}).get("ref_strike"))
        entry_atm = _target_strike(
            float(anchors["entry"]), case.get("settings") or GATE_SETTINGS
        ) if _optional_finite(anchors.get("entry")) is not None else None
        current_hashes = [
            {"file": "nifty_three_phase.py", "sha256": _file_sha(STRATEGY_FILE)},
            {"file": "services/phase3_lab.py", "sha256": _file_sha(Path(__file__))},
        ]
        trigger = case.get("trigger") or {}
        values = {
            "CASE_ID": str(case.get("id") or "—"),
            "CASE_REVISION": str(case.get("revision") or 1),
            "RUN_ID": str(run.get("id") or "—"),
            "REVIEW_VERDICT": verdict or "—",
            "CASE_TITLE": str(case.get("title") or "—"),
            "P3_TEST_CASE_NAME": p3_test_case_name(case.get("id"), data),
            "CASE_QUESTION": str(case.get("question") or "—"),
            "SIDE": str(case.get("side") or "—"),
            "TRACK": str(case.get("track") or "—"),
            "SESSION": str(case.get("session") or "—"),
            "EXPIRY": str(case.get("expiry") or (case.get("expiry_source") or "not captured")),
            "SETUP_ID": str(case.get("setup_id") or "synthetic fixture"),
            "LEVEL": _prompt_fmt_strike(anchors.get("level")),
            "ENTRY": _prompt_fmt_strike(anchors.get("entry")),
            "ENTRY_ATM": _prompt_fmt_strike(entry_atm),
            "RECORDED_REF": _prompt_fmt_strike(recorded_ref),
            "TRIGGER": (
                f"{trigger.get('time') or '—'}"
                f"-{trigger.get('close_time') or '—'} IST"
            ),
            "THRESHOLD": _prompt_fmt_lakh_plain((case.get("settings") or {}).get("oi_threshold")),
            "CASE_SETTINGS_JSON": json.dumps(
                case.get("settings") or {}, ensure_ascii=False, sort_keys=True
            ),
            "RUN_SUMMARY": _prompt_run_summary(run),
            "BASELINE_STRATEGY_SHA": str(run.get("strategy_fingerprint") or "— (missing)"),
            "CURRENT_HASHES": _prompt_hash_lines(current_hashes),
            "RECORDED_SUMMARY": _prompt_recorded_summary(case),
            "RUN_LADDER": _prompt_ladder_lines(run),
            "CANDIDATE_ROWS": _prompt_candidate_lines(case, run),
            "ENTRY_PRICE_COMPARISON": _prompt_anchor_comparison(case, view),
            "REVIEW_TEXT": _prompt_review_text(review),
            "STRATEGY_FILE": "nifty_three_phase.py",
            "GATE_LINE": str(line_hints.get("evaluate_oi_gate") or "?"),
            "NEAREST_LINE": str(line_hints.get("nearest_strike") or "?"),
            "CONVENTION_LINE": str(line_hints.get("convention") or "?"),
            "INDEX_SOURCE": str(INDEX_CSV.name),
            "CASE_FIXTURE_JSON": _prompt_fixture(case, run, review),
        }
        template = (
            EVIDENCE_PROMPT_TEMPLATE if verdict == "needs_evidence" else PROMPT_TEMPLATE
        )
        prompt = _render_prompt(template, values)
        return {
            "ok": True,
            "prompt": prompt,
            "run_id": run.get("id"),
            "review_id": review.get("id"),
            "case_id": case.get("id"),
            "case_revision": int(case.get("revision") or 1),
            "verdict": verdict,
            "verdict_label": review.get("verdict_label") or verdict,
            "strategy_fingerprint": run.get("strategy_fingerprint"),
            "current_hashes": {
                item["file"]: item["sha256"] for item in current_hashes
            },
            "line_hints": line_hints,
            "generated_at": iso(ist_now()),
            "engine": engine_status(),
        }


__all__ = [
    "ANCHOR_BROKEN",
    "ANCHOR_ENTRY",
    "ANCHOR_LABELS",
    "CASE_NOT_REACHED_ID",
    "CASE_REAL_ID",
    "CASE_SYNTH_ID",
    "EVIDENCE_PROMPT_TEMPLATE",
    "GATE_SETTINGS",
    "LabError",
    "PROMPT_TEMPLATE",
    "RestartRequired",
    "SYNTH_LADDER",
    "VERDICTS",
    "VIEW_BAR_CLOSE",
    "VIEW_INTRABAR",
    "candidate_rows",
    "candidate_strikes",
    "build_prompt",
    "case_content_hash",
    "case_detail",
    "catalog",
    "compare_runs",
    "eligible_observations",
    "engine_status",
    "evaluate_gate",
    "evidence_cutoff",
    "gate_config",
    "gate_input_hash",
    "get_run",
    "p3_test_case_name",
    "run_case",
    "save_case",
    "save_review",
    "session_bars",
]
