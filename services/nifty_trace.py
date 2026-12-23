"""Correlated Phase-1 → Phase-2 → Phase-3 setup traces for the NIFTY desk.

The event stream answers *"what happened at 12:35?"*; a trace answers
*"what happened to that setup?"*. One trace groups:

* the Phase-1 level that was broken (tag, support/resistance context),
* the Phase-2 breakout → pullback → trigger (or expiry/invalidation) path,
* the Phase-3 OI gate result for the trigger,
* the paper outcome, when a paper trade exists.

Live traces are persisted per session and trigger basis in
``state/nifty_setup_traces.json``. The first gate snapshot captured for a
trigger is kept, because live OI is a snapshot endpoint and cannot be replayed
later. Replay traces use the exact synthetic gate for the replay bar.
"""
from __future__ import annotations

import json
import logging
import math
import threading
from datetime import date, datetime
from typing import Any, Sequence

import pandas as pd

from config import IST, STATE_DIR
from nifty_three_phase import (
    CE,
    PE,
    Ladder,
    Nifty3PConfig,
    OIRow,
    Signal,
    Trade,
    evaluate_oi_gate,
)
from services.common import StateReadError, iso, read_json, write_json

_LOG = logging.getLogger(__name__)

TRACE_STORE_FILE = STATE_DIR / "nifty_setup_traces.json"
TRACE_STORE_VERSION = 1
MAX_TRACE_SESSIONS = 15
MAX_TRACES_PER_SESSION = 500
MAX_TRIGGER_GRACE_BARS = 1

_TRACE_LOCK = threading.RLock()

RESULT_LABELS = {
    "PASS": "PASSED",
    "BLOCK": "BLOCKED",
    "UNKNOWN": "GATE UNKNOWN",
    "EXPIRED": "EXPIRED",
    "INVALIDATED": "INVALIDATED",
    "PENDING": "PENDING",
}

_LIFECYCLE_KINDS = {
    "breakout",
    "armed",
    "wick",
    "trigger",
    "expired",
    "invalidated",
}


# ─────────────────────────────────────────────────────────────────────────────
# Small helpers
# ─────────────────────────────────────────────────────────────────────────────


def _finite(value: Any, default: float | None = None) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _round(value: Any, digits: int = 2) -> float | None:
    number = _finite(value)
    return None if number is None else round(number, digits)


def _date_key(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10]


def _bar_close(bars: pd.DataFrame | None, index: int) -> float | None:
    if bars is None or bars.empty:
        return None
    try:
        return _finite(bars["close"].iloc[int(index)])
    except Exception:  # noqa: BLE001
        return None


def _bar_epoch(bars: pd.DataFrame | None, index: int | None) -> int | None:
    """IST wall-clock epoch seconds for one bar.

    The chart payload uses the same convention as
    :func:`services.nifty_desk._epoch` (IST wall-clock shifted into the epoch),
    so a trace timestamp lines up exactly with its candle.
    """
    if bars is None or index is None:
        return None
    try:
        value = pd.Timestamp(bars["timestamp"].iloc[int(index)])
        offset = value.utcoffset()
        offset_seconds = offset.total_seconds() if offset is not None else 0.0
        return int(value.timestamp() + offset_seconds)
    except Exception:  # noqa: BLE001
        return None


def _nearest_levels(
    ladder: Ladder | None, spot: float | None
) -> tuple[float | None, float | None]:
    support = None
    resistance = None
    if ladder is None or not getattr(ladder, "levels", None):
        return support, resistance
    spot_num = _finite(spot)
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
    if above:
        resistance = float(min(above, key=lambda item: item.price).price)
    return support, resistance


def _level_meta(ladder: Ladder | None, price: float | None) -> dict:
    level_price = _finite(price)
    if ladder is None or level_price is None:
        return {}
    for level in ladder.levels:
        if abs(float(level.price) - level_price) <= 0.011:
            return {
                "tag": str(level.tag or ""),
                "depth": int(level.depth),
                "touches": int(level.touches),
                "major": bool(level.major),
                "id": str(getattr(level, "id", "") or ""),
                "source": str(getattr(level, "source", "auto") or "auto"),
                "origin": str(getattr(level, "origin", "auto") or "auto"),
                "locked": bool(getattr(level, "locked", False)),
                "note": str(getattr(level, "note", "") or ""),
            }
    return {}


def _gate_snapshot(
    result: Any,
    threshold: float,
    *,
    source: str,
    observed_at: str,
) -> dict:
    if result is None:
        return {
            "gate": "UNKNOWN",
            "passed": None,
            "available": None,
            "strike": None,
            "diff": None,
            "threshold": round(float(threshold), 2),
            "put_oi": None,
            "call_oi": None,
            "pcr": None,
            "reason": "OI snapshot unavailable",
            "source": str(source or "none"),
            "observed_at": observed_at or "",
        }
    available = bool(getattr(result, "available", True))
    passed = bool(getattr(result, "passed", False))
    if not available:
        gate = "UNKNOWN"
        passed_value = None
    else:
        gate = "PASS" if passed else "BLOCK"
        passed_value = passed
    return {
        "gate": gate,
        "passed": passed_value,
        "available": available,
        "strike": _round(getattr(result, "ref_strike", None), 0),
        "diff": _round(getattr(result, "diff", None), 2),
        "threshold": round(float(threshold), 2),
        "put_oi": _round(getattr(result, "put_oi", None), 2),
        "call_oi": _round(getattr(result, "call_oi", None), 2),
        "pcr": _round(getattr(result, "pcr", None), 3),
        "reason": str(getattr(result, "reason", "") or ""),
        "source": str(source),
        "observed_at": observed_at or "",
    }


def _live_gate_snapshot(
    side: str,
    level: Any,
    gate_rows: Sequence[OIRow] | None,
    gate_cfg: Nifty3PConfig | None,
    *,
    observed_at: str,
) -> dict | None:
    """Evaluate the OI gate at ``level`` with the current live ladder.

    Only live/desk builds pass ``gate_rows``; replay builds do not, so no
    breakout/armed snapshots are fabricated for replay sessions.
    """
    price = _finite(level)
    if price is None or gate_rows is None or gate_cfg is None:
        return None
    result = None
    try:
        result = evaluate_oi_gate(side, price, gate_cfg, list(gate_rows))
    except Exception:  # noqa: BLE001 - a snapshot must never break the trace
        result = None
    threshold = float(getattr(gate_cfg, "oi_threshold", 7.0))
    available = bool(result is not None and getattr(result, "available", False))
    return _gate_snapshot(
        result,
        threshold,
        # A missing ladder is not a usable breakout reading; leave it
        # unfrozen so a later live poll can fill it.
        source="live" if available else "none",
        observed_at=observed_at or "",
    )


def _not_reached_gate(threshold: float) -> dict:
    return {
        "gate": "NOT_REACHED",
        "passed": None,
        "available": None,
        "strike": None,
        "diff": None,
        "threshold": round(float(threshold), 2),
        "put_oi": None,
        "call_oi": None,
        "pcr": None,
        "reason": "Phase 2 did not trigger",
        "source": "none",
        "observed_at": "",
    }


def _result_for(gate: dict, outcome: str) -> str:
    if outcome == "triggered":
        gate_name = str(gate.get("gate") or "")
        if gate_name == "PASS":
            return "PASS"
        if gate_name == "BLOCK":
            return "BLOCK"
        return "UNKNOWN"
    if outcome == "expired":
        return "EXPIRED"
    if outcome == "invalidated":
        return "INVALIDATED"
    return "PENDING"


def _result_tone(result: str) -> str:
    if result == "PASS":
        return "pass"
    if result == "BLOCK":
        return "block"
    if result in {"EXPIRED"}:
        return "expired"
    if result in {"INVALIDATED"}:
        return "invalidated"
    if result == "UNKNOWN":
        return "unknown"
    return "pending"


# ─────────────────────────────────────────────────────────────────────────────
# Trace building
# ─────────────────────────────────────────────────────────────────────────────


def _empty_phase2() -> dict:
    return {
        "breakout": None,
        "armed": None,
        "wick": None,
        "trigger": None,
        "end": None,
        "outcome": "pending",
        "trigger_level": None,
        "events": [],
    }


def _position_plan(side: str, entry: Any, config: Nifty3PConfig | None) -> dict | None:
    """Index-price plan at this ARM; no option premium or simulated fill."""
    price = _finite(entry)
    risk = _finite(getattr(config, "stop_pts", None))
    rr = _finite(getattr(config, "rr_target", None))
    if price is None or price <= 0 or risk is None or risk <= 0 or rr is None or rr <= 0:
        return None
    direction = 1 if side == CE else -1
    return {
        "entry": _round(price),
        "stop": _round(price - direction * risk),
        "target": _round(price + direction * risk * rr),
        "basis": "nifty_index",
    }


def build_setup_traces(
    events: Sequence[dict],
    bars: pd.DataFrame | None,
    ladder: Ladder | None,
    *,
    session_date: Any,
    gate_rows: Sequence[OIRow] | None = None,
    gate_cfg: Nifty3PConfig | None = None,
    gate_map: dict[int, Any] | None = None,
    gate_metadata: dict[int, dict] | None = None,
    paper_gate_applied: bool = False,
    signals: Sequence[Signal] | None = None,
    trades: Sequence[Trade] | None = None,
    start_local: int = 0,
    latest_local: int | None = None,
    trig_buf: float = 0.0,
    max_traces: int = MAX_TRACES_PER_SESSION,
    variant: str = "auto",
) -> dict:
    """Group the Phase-2 event stream into per-setup Phase 1/2/3 traces."""
    date_key = _date_key(session_date)
    variant_key = str(variant or "auto").strip().lower() or "auto"
    id_prefix = "" if variant_key == "auto" else f"{variant_key[:3].upper()}-"
    threshold = float(
        getattr(gate_cfg, "oi_threshold", 7.0) if gate_cfg is not None else 7.0
    )
    bar_count = int(len(bars)) if bars is not None else 0
    latest_index = (
        int(latest_local)
        if latest_local is not None
        else max(0, bar_count - 1)
    )
    phase1_time = ""
    for event in events or []:
        if int(event.get("phase") or 0) == 1:
            phase1_time = str(event.get("time") or "")
            break

    lifecycle = [
        event
        for event in (events or [])
        if int(event.get("phase") or 0) == 2
        and str(event.get("side") or "") in {CE, PE}
        and str(event.get("kind") or "").lower() in _LIFECYCLE_KINDS
    ]
    lifecycle.sort(
        key=lambda item: (
            int(item.get("i") or 0),
            str(item.get("time") or ""),
            str(item.get("side") or ""),
        )
    )

    signals = list(signals or [])
    trades = list(trades or [])
    signals_by_key = {
        (str(signal.side), int(signal.signal_idx)): signal for signal in signals
    }
    trades_by_key = {
        (str(trade.side), int(trade.signal_idx)): trade for trade in trades
    }
    latest_global = int(start_local) + latest_index

    setup_items: list[dict] = []
    active: dict[str, dict | None] = {CE: None, PE: None}

    def _spot_for(index: int) -> float | None:
        spot = _bar_close(bars, max(0, int(index) - 1))
        if spot is None:
            spot = _bar_close(bars, index)
        return spot

    def _new_setup(side: str, event: dict) -> dict:
        index = int(event.get("i") or 0)
        level = _finite(event.get("level"))
        spot = _spot_for(index)
        support, resistance = _nearest_levels(ladder, spot)
        meta = _level_meta(ladder, level)
        if level is not None and spot is not None:
            level_kind = "support" if level <= spot else "resistance"
        else:
            level_kind = "support" if side == PE else "resistance"
        seq = len(setup_items) + 1
        breakout_time = str(event.get("time") or "")
        trace_id = (
            f"{id_prefix}{date_key}-{side}-{breakout_time.replace(':', '')}-"
            f"{seq:02d}-{int(round(level or 0))}"
        )
        setup = {
            "id": trace_id,
            "seq": seq,
            "date": date_key,
            "side": side,
            "variant": variant_key,
            "result": "PENDING",
            "result_label": RESULT_LABELS["PENDING"],
            "result_tone": _result_tone("PENDING"),
            "reached_phase3": False,
            "phase1": {
                "level": _round(level),
                "tag": meta.get("tag", ""),
                "kind": level_kind,
                "depth": meta.get("depth"),
                "touches": meta.get("touches"),
                "major": bool(meta.get("major", False)),
                "source": str(meta.get("source", "auto") or "auto"),
                "origin": str(meta.get("origin", "auto") or "auto"),
                "locked": bool(meta.get("locked", False)),
                "note": str(meta.get("note", "") or ""),
                "support": _round(support),
                "resistance": _round(resistance),
                "level_count": int(len(ladder.levels)) if ladder else 0,
                "built_at": phase1_time,
                "spot": _round(spot),
            },
            "phase2": _empty_phase2(),
            "phase3": _not_reached_gate(threshold),
            "paper": None,
        }
        setup["phase2"]["breakout"] = {
            "time": breakout_time,
            "level": _round(level),
            "text": str(event.get("text") or ""),
            "i": index,
            "bar": index,
            "epoch": _bar_epoch(bars, index),
        }
        breakout_gate = _live_gate_snapshot(
            side,
            level,
            gate_rows,
            gate_cfg,
            observed_at=datetime.now(IST).strftime("%H:%M"),
        )
        if breakout_gate is not None:
            setup["phase3_breakout"] = breakout_gate
        setup["phase2"]["events"].append(
            {
                "time": breakout_time,
                "kind": "breakout",
                "text": str(event.get("text") or ""),
                "bar": index,
                "epoch": _bar_epoch(bars, index),
            }
        )
        setup_items.append(setup)
        return setup

    for event in lifecycle:
        side = str(event.get("side") or "")
        kind = str(event.get("kind") or "").lower()
        index = int(event.get("i") or 0)
        stamp = str(event.get("time") or "")
        text = str(event.get("text") or "")
        price = _finite(event.get("price"))

        if kind == "breakout":
            setup = _new_setup(side, event)
            active[side] = setup
            continue

        setup = active.get(side)
        if setup is None:
            # A late-arriving event without its breakout (e.g. a trimmed
            # stream). Keep the information instead of dropping it.
            setup = _new_setup(side, event)
            active[side] = setup

        phase2 = setup["phase2"]
        if kind == "armed":
            trigger_level = None
            if price is not None:
                trigger_level = (
                    price + float(trig_buf)
                    if side == CE
                    else price - float(trig_buf)
                )
            phase2["armed"] = {
                "time": stamp,
                "pullback": _round(price),
                "trigger_level": _round(trigger_level),
                "text": text,
                "bar": index,
                "epoch": _bar_epoch(bars, index),
            }
            # The state machine re-arms on the newest pullback bar, so every
            # ARM moves the trigger (CE above the latest pullback high, PE
            # below the latest pullback low). Keep the setup-level trigger in
            # step with the armed node instead of freezing the first pullback,
            # otherwise the trace reports a trigger the engine never used.
            phase2["trigger_level"] = _round(trigger_level)
            phase2["armed"]["position_plan"] = _position_plan(side, trigger_level, gate_cfg)
            setup["position_plan"] = phase2["armed"]["position_plan"]
            # Phase 3 Lab real-2026-12-11-ce-25776 r1 (38dec2698f5045fa) · #P3TestCase1 · review verdict: change_requested — the
            # armed preview reads the strike nearest the Phase-2 entry
            # (25,864.55 -> 25,850), not the broken level's strike
            # (25,776.10 -> 25,800).
            armed_gate = _live_gate_snapshot(
                side,
                trigger_level if trigger_level is not None else setup["phase1"].get("level"),
                gate_rows,
                gate_cfg,
                observed_at=datetime.now(IST).strftime("%H:%M"),
            )
            if armed_gate is not None:
                setup["phase3_armed"] = armed_gate
        elif kind == "wick":
            phase2["wick"] = {
                "time": stamp,
                "level": _round(price),
                "text": text,
                "bar": index,
                "epoch": _bar_epoch(bars, index),
            }
        elif kind == "trigger":
            phase2["trigger"] = {
                "time": stamp,
                "entry": _round(price),
                "text": text,
                "i": index,
                "bar": index,
                "epoch": _bar_epoch(bars, index),
            }
            phase2["outcome"] = "triggered"
            if phase2["trigger_level"] is None:
                phase2["trigger_level"] = _round(price)
            active[side] = None
        elif kind in {"expired", "invalidated"}:
            phase2["end"] = {
                "time": stamp,
                "kind": kind,
                "text": text,
                "bar": index,
                "epoch": _bar_epoch(bars, index),
            }
            phase2["outcome"] = kind
            active[side] = None

        phase2["events"].append(
            {
                "time": stamp,
                "kind": kind,
                "text": text,
                "bar": index,
                "epoch": _bar_epoch(bars, index),
                **({
                    "pullback": phase2["armed"].get("pullback"),
                    "trigger_level": phase2["armed"].get("trigger_level"),
                    "position_plan": phase2["armed"].get("position_plan"),
                } if kind == "armed" else {}),
            }
        )

    # Finalize traces: gate, result, paper.
    for setup in setup_items:
        side = setup["side"]
        phase1 = setup["phase1"]
        phase2 = setup["phase2"]
        trigger = phase2.get("trigger")
        setup["reached_phase3"] = bool(trigger)
        signal = None
        trigger_index = None
        if trigger is not None:
            trigger_index = int(trigger.get("i") or 0)
            global_idx = int(start_local) + trigger_index
            signal = signals_by_key.get((side, global_idx))
            if signal is None:
                for candidate in signals:
                    if (
                        str(candidate.side) == side
                        and candidate.signal_time.strftime("%H:%M")
                        == str(trigger.get("time") or "")
                    ):
                        signal = candidate
                        break

        if trigger is not None:
            if signal is not None:
                trigger["stop"] = _round(signal.stop)
                trigger["target"] = _round(signal.target)
            else:
                trigger_plan = _position_plan(side, trigger.get("entry"), gate_cfg)
                if trigger_plan is not None:
                    trigger["stop"] = trigger_plan["stop"]
                    trigger["target"] = trigger_plan["target"]
            gate_result = None
            gate_source = "none"
            observed_at = ""
            if gate_map is not None and signal is not None:
                gate_result = gate_map.get(signal.signal_idx)
                gate_source = "replay"
                observed_at = str(trigger.get("time") or "")
            elif gate_map is not None:
                gate_source = "replay"
                observed_at = str(trigger.get("time") or "")
            elif gate_rows is not None:
                # Phase 3 Lab real-2026-12-11-ce-25776 r1 (38dec2698f5045fa) · #P3TestCase1 · review verdict: change_requested —
                # the 13:00 IST entry gate reads the strike nearest the
                # Phase-2 entry (25,864.55 -> 25,850), not the broken level's
                # strike (25,776.10 -> 25,800). An unknown entry stays unknown
                # instead of falling back to the level.
                entry_price = _finite((trigger or {}).get("entry"))
                if entry_price is None and signal is not None:
                    entry_price = _finite(signal.entry)
                if entry_price is not None and gate_cfg is not None:
                    try:
                        gate_result = evaluate_oi_gate(
                            side, entry_price, gate_cfg, list(gate_rows)
                        )
                    except Exception:  # noqa: BLE001
                        gate_result = None
                gate_source = (
                    "live"
                    if trigger_index is not None
                    and trigger_index >= latest_index - MAX_TRIGGER_GRACE_BARS
                    else "late_snapshot"
                )
                observed_at = datetime.now(IST).strftime("%H:%M")

            setup["phase3"] = _gate_snapshot(
                gate_result,
                threshold,
                source=gate_source,
                observed_at=observed_at,
            )
            if gate_metadata is not None and signal is not None:
                setup["phase3"].update(gate_metadata.get(signal.signal_idx) or {})
            setup["result"] = _result_for(setup["phase3"], "triggered")

            trade = None
            if signal is not None:
                trade = trades_by_key.get((side, int(signal.signal_idx)))
            if trade is not None:
                # ``end_of_data`` is the engine's mark-to-market sentinel for a
                # position that never hit its stop/target: it is still open, so
                # its R is an unrealised mark and never a closed result.
                marked_open = (
                    str(getattr(trade, "reason", "") or "") == "end_of_data"
                )
                state = (
                    "open"
                    if marked_open or int(trade.exit_idx) > latest_global
                    else "closed"
                )
                setup["paper"] = {
                    "entry": _round(trade.entry),
                    "stop": _round(trade.stop),
                    "target": _round(trade.target),
                    "exit": _round(trade.exit),
                    "r": round(float(trade.r_multiple), 3),
                    "reason": str(trade.reason),
                    "state": state,
                    "bars_held": int(trade.bars_held),
                    "gate_applied": bool(paper_gate_applied),
                    "entry_bar": int(trade.entry_idx) - int(start_local),
                    "entry_epoch": _bar_epoch(bars, int(trade.entry_idx) - int(start_local)),
                    "entry_time": trade.entry_time.strftime("%H:%M"),
                    "exit_bar": int(trade.exit_idx) - int(start_local),
                    "exit_epoch": _bar_epoch(bars, int(trade.exit_idx) - int(start_local)),
                    "exit_time": trade.exit_time.strftime("%H:%M"),
                }
        else:
            setup["phase3"] = _not_reached_gate(threshold)
            setup["result"] = _result_for(
                setup["phase3"], str(phase2.get("outcome") or "pending")
            )
            # A pending ARMED setup keeps a *current* gate reading separate from
            # the frozen breakout/armed snapshots: the OI gate can still turn
            # from BLOCK to PASS while the setup waits, and the option plan is
            # built from that live observation, not from the frozen history.
            if (
                str(phase2.get("outcome") or "pending") == "pending"
                and phase2.get("armed") is not None
                and gate_rows is not None
                and gate_cfg is not None
            ):
                armed_trigger = _finite(phase2.get("trigger_level"))
                if armed_trigger is not None:
                    current = _live_gate_snapshot(
                        side,
                        armed_trigger,
                        gate_rows,
                        gate_cfg,
                        observed_at=datetime.now(IST).strftime("%H:%M"),
                    )
                    if current is not None:
                        current["trigger"] = _round(armed_trigger)
                        current["setup_id"] = str(setup.get("id") or "")
                        current["side"] = side
                        current["observed_bar"] = int(latest_index)
                        setup["phase3_current"] = current

        setup["result_label"] = RESULT_LABELS.get(
            setup["result"], setup["result"]
        )
        setup["result_tone"] = _result_tone(setup["result"])
        # Keep chart-friendly coordinates on every lifecycle node. ``i`` is an
        # internal local bar index; ``bar`` and ``epoch`` survive into JSON so
        # the browser can zoom and place the setup markers precisely.
        for node_key in ("breakout", "armed", "wick", "trigger", "end"):
            node = phase2.get(node_key)
            if not isinstance(node, dict):
                continue
            bar_index = node.get("bar", node.get("i"))
            if bar_index is not None:
                try:
                    node["bar"] = int(bar_index)
                except (TypeError, ValueError):
                    node["bar"] = None
                node["epoch"] = _bar_epoch(bars, node["bar"])
            node.pop("i", None)
        event_bars = [
            int(event["bar"])
            for event in phase2.get("events", [])
            if isinstance(event, dict) and event.get("bar") is not None
        ]
        if event_bars:
            first_bar = min(event_bars)
            last_bar = max(event_bars)
            phase2["window"] = {
                "start_bar": first_bar,
                "end_bar": last_bar,
                "start_epoch": _bar_epoch(bars, first_bar),
                "end_epoch": _bar_epoch(bars, last_bar),
            }

    setup_items = setup_items[-int(max_traces):] if max_traces else []
    payload = {
        "date": date_key,
        "session_date": date_key,
        "variant": variant_key,
        "generated_at": iso(datetime.now(IST)),
        "counts": trace_counts(setup_items),
        "items": setup_items,
    }
    return payload


def empty_trace_payload(
    *,
    session_date: Any = None,
    oi_threshold: float | None = None,
    variant: str = "auto",
) -> dict:
    date_key = _date_key(session_date)
    return {
        "date": date_key or None,
        "session_date": date_key or None,
        "oi_threshold": (
            round(float(oi_threshold), 2)
            if _finite(oi_threshold) is not None
            else None
        ),
        "variant": str(variant or "auto"),
        "generated_at": iso(datetime.now(IST)),
        "counts": trace_counts([]),
        "items": [],
        "updated_at": None,
    }


def trace_counts(items: Sequence[dict]) -> dict:
    counts = {
        "total": 0,
        "passed": 0,
        "blocked": 0,
        "unknown": 0,
        "expired": 0,
        "invalidated": 0,
        "pending": 0,
        "not_triggered": 0,
    }
    for item in items or []:
        counts["total"] += 1
        result = str(item.get("result") or "PENDING")
        if result == "PASS":
            counts["passed"] += 1
        elif result == "BLOCK":
            counts["blocked"] += 1
        elif result == "UNKNOWN":
            counts["unknown"] += 1
        elif result == "EXPIRED":
            counts["expired"] += 1
        elif result == "INVALIDATED":
            counts["invalidated"] += 1
        else:
            counts["pending"] += 1
        if not item.get("reached_phase3"):
            counts["not_triggered"] += 1
    return counts


# ─────────────────────────────────────────────────────────────────────────────
# Per-session persistence
# ─────────────────────────────────────────────────────────────────────────────


def _store_version(value: Any) -> float:
    """Numeric schema version; anything malformed counts as a corrupt store."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        # ``10**400`` overflows float(); a string/dict/list/null is not a version.
        raise StateReadError(
            f"{TRACE_STORE_FILE.name} has an invalid schema version."
        )
    if not math.isfinite(number):
        # e.g. a JSON ``1e999`` literal decodes to ``inf``.
        raise StateReadError(
            f"{TRACE_STORE_FILE.name} has an invalid schema version."
        )
    return number


def _load_store() -> dict:
    # ``strict``: an existing-but-unreadable store raises instead of looking
    # empty, so a merge can never overwrite it with an empty view.
    data = read_json(TRACE_STORE_FILE, {}, strict=True)
    if isinstance(data, dict) and "version" in data:
        # Parse defensively: a hand-edited store must raise only StateReadError
        # here (never OverflowError/TypeError into the desk read path), and an
        # unknown or absurd version is treated like an unreadable store.
        version = _store_version(data.get("version"))
        if version > TRACE_STORE_VERSION:
            # A newer build owns this file: refuse to merge (and rewrite) it.
            raise StateReadError(
                f"{TRACE_STORE_FILE.name} has version {version:g} > "
                f"{TRACE_STORE_VERSION}; written by a newer build."
            )
    sessions = data.get("sessions") if isinstance(data, dict) else None
    if not isinstance(sessions, dict):
        sessions = {}
    return {
        "version": TRACE_STORE_VERSION,
        "sessions": sessions,
    }


def _trim_store(store: dict) -> None:
    sessions = store.get("sessions")
    if not isinstance(sessions, dict):
        store["sessions"] = {}
        return
    dates = sorted(sessions)
    for old_date in dates[:-MAX_TRACE_SESSIONS]:
        sessions.pop(old_date, None)
    for day in sessions.values():
        if not isinstance(day, dict):
            continue
        for slot in day.values():
            if not isinstance(slot, dict):
                continue
            traces = slot.get("traces")
            if isinstance(traces, list):
                slot["traces"] = traces[-MAX_TRACES_PER_SESSION:]


def _sort_key(trace: dict) -> tuple:
    phase2 = trace.get("phase2") or {}
    breakout = phase2.get("breakout") or {}
    return (
        str(breakout.get("time") or ""),
        int(trace.get("seq") or 0),
        str(trace.get("id") or ""),
    )


def _freeze_optional_gate(trace: dict, previous: dict, key: str) -> None:
    """Keep the first useful breakout/armed OI snapshot across merges.

    A first capture with no usable ladder (``source=none``) may be replaced by
    a later live read, so a restart or quiet first poll does not permanently
    lose the comparison. Once a live/late snapshot exists, it is frozen.
    """
    previous_gate = previous.get(key)
    if not isinstance(previous_gate, dict):
        return
    current_gate = trace.get(key)
    current_source = (
        str(current_gate.get("source") or "") if isinstance(current_gate, dict) else ""
    )
    previous_source = str(previous_gate.get("source") or "")
    if previous_source in {"live", "late_snapshot"}:
        trace[key] = previous_gate
    elif current_source not in {"live", "late_snapshot"}:
        trace[key] = previous_gate


def _keep_first_option_plan(trace: dict, previous: dict, key: str) -> None:
    """Keep the first observed plan as history, independent of delivery.

    The current ARMED draft (``option_plan_armed_current``) is deliberately not
    copied from the previous trace. The notifier uses that refreshed draft and
    saves the actual sent plan in its successful armed-PASS marker. TRIGGER
    plans keep their existing event-history semantics.
    """
    kept = previous.get(key)
    if isinstance(kept, dict) and kept:
        trace[key] = kept


def merge_live_traces(payload: dict, *, persist: bool, variant: str = "auto") -> dict:
    """Merge freshly built traces with the session store.

    The first captured Phase-3 gate for a setup is kept: live OI cannot be
    replayed, and a snapshot captured at 12:35 is more useful than one
    recomputed at 18:40. Paper outcomes and Phase-2 state are always refreshed.
    Traces are stored per variant so the Auto and Curated tracks never
    overwrite each other.
    """
    date_key = str(payload.get("date") or "")
    variant_key = str(variant or payload.get("variant") or "auto").strip().lower() or "auto"
    threshold = _finite(payload.get("oi_threshold"))
    if not date_key:
        return payload

    with _TRACE_LOCK:
        try:
            store = _load_store()
        except StateReadError as exc:
            # Never merge into (and then write back) a store we could not read:
            # that would replace it with this process's view.
            _LOG.warning("Setup-trace store left untouched: %s", exc)
            return payload
        sessions = store["sessions"]
        day = sessions.get(date_key)
        if not isinstance(day, dict):
            day = {}
            sessions[date_key] = day
        slot_key = (
            f"th={threshold:g}|lv={variant_key}"
            if threshold is not None
            else f"lv={variant_key}"
        )
        slot = day.get(slot_key)
        if variant_key == "auto" and not isinstance(slot, dict):
            # Adopt an older auto slot (written before the fill-basis setting
            # was removed) so today's frozen live-OI snapshots survive the
            # upgrade. Prefer a matching threshold, then any variant slot.
            legacy_candidates = []
            for legacy_basis in ("intrabar", "close"):
                if threshold is not None:
                    legacy_candidates.append(
                        f"{legacy_basis}|th={threshold:g}|lv={variant_key}"
                    )
                legacy_candidates.append(f"{legacy_basis}|lv={variant_key}")
                if threshold is not None:
                    legacy_candidates.append(f"{legacy_basis}|th={threshold:g}")
                legacy_candidates.append(legacy_basis)
            for legacy_key in legacy_candidates:
                legacy = day.get(legacy_key)
                if isinstance(legacy, dict):
                    slot = legacy
                    day.pop(legacy_key, None)
                    day[slot_key] = slot
                    break
        if not isinstance(slot, dict):
            slot = {"traces": []}
            day[slot_key] = slot
        slot["oi_threshold"] = threshold
        slot["variant"] = variant_key
        traces_raw = slot.get("traces")
        stored = [
            trace
            for trace in (traces_raw if isinstance(traces_raw, list) else [])
            if isinstance(trace, dict)
        ]
        before = json.dumps(
            slot.get("traces", []), sort_keys=True, default=str
        )
        stored_by_id = {str(trace.get("id")): trace for trace in stored}
        merged: list[dict] = []
        current_ids: set[str] = set()
        current_raw = payload.get("items")
        current_items = current_raw if isinstance(current_raw, list) else []
        for trace in current_items:
            if not isinstance(trace, dict):
                continue
            trace_id = str(trace.get("id"))
            current_ids.add(trace_id)
            previous = stored_by_id.get(trace_id)
            if previous is not None:
                previous_gate = previous.get("phase3") or {}
                # Keep the first trigger-time snapshot whatever it says: an
                # UNKNOWN gate (live OI unavailable at trigger time) is the
                # honest record and must not be back-filled by a later OI read.
                if previous_gate.get("source") in {"live", "late_snapshot"}:
                    trace["phase3"] = previous_gate
                    trace["result"] = previous.get(
                        "result", trace.get("result")
                    )
                    trace["result_label"] = previous.get(
                        "result_label", trace.get("result_label")
                    )
                    trace["result_tone"] = previous.get(
                        "result_tone", trace.get("result_tone")
                    )
                    trace["reached_phase3"] = bool(
                        previous.get(
                            "reached_phase3", trace.get("reached_phase3")
                        )
                    )
                    trace["gate_locked"] = True
                _freeze_optional_gate(trace, previous, "phase3_breakout")
                _freeze_optional_gate(trace, previous, "phase3_armed")
                _keep_first_option_plan(trace, previous, "option_plan_armed")
                _keep_first_option_plan(trace, previous, "option_plan_trigger")
            merged.append(trace)
        for previous in stored:
            if str(previous.get("id")) not in current_ids:
                merged.append(previous)
        merged.sort(key=_sort_key)
        merged = merged[-MAX_TRACES_PER_SESSION:]
        slot["traces"] = merged
        slot["updated_at"] = iso(datetime.now(IST))
        _trim_store(store)
        payload["items"] = merged
        payload["counts"] = trace_counts(merged)
        payload["updated_at"] = slot["updated_at"]
        after = json.dumps(
            slot.get("traces", []), sort_keys=True, default=str
        )
        if persist and after != before:
            if not write_json(TRACE_STORE_FILE, store):
                _LOG.warning(
                    "Could not persist setup traces to %s", TRACE_STORE_FILE
                )
    return payload


def clear_trace_store() -> None:
    """Remove persisted traces. Used by maintenance/tests, never by the UI."""
    with _TRACE_LOCK:
        try:
            TRACE_STORE_FILE.unlink()
        except FileNotFoundError:
            return
        except OSError:
            return


__all__ = [
    "build_setup_traces",
    "clear_trace_store",
    "empty_trace_payload",
    "merge_live_traces",
    "trace_counts",
    "TRACE_STORE_FILE",
]
