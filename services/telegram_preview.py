"""Deterministic sample messages for the Telegram settings preview gallery.

The gallery must never hit the network or depend on the live desk: it renders
fixed, realistic triggers through the production formatter so the preview is
exactly what Telegram would receive.
"""
from __future__ import annotations

import copy

from services import nifty_notifier as notifier

SESSION = "2026-12-02"

STYLES: tuple[dict[str, str], ...] = (
    {"id": "c1", "label": "C1 · Ticket"},
    {"id": "c2", "label": "C2 · Compact gate"},
    {"id": "c3", "label": "C3 · Literal gate"},
)

SCENARIOS: tuple[dict[str, str], ...] = (
    {
        "id": "pe_block_curated",
        "label": "PE · BLOCK · Curated",
        "description": "A put trigger with the OI gate blocking the setup.",
    },
    {
        "id": "ce_pass_auto",
        "label": "CE · PASS · Auto",
        "description": "A clean call trigger with the OI gate passing.",
    },
    {
        "id": "ce_unknown_auto",
        "label": "CE · UNKNOWN · Auto",
        "description": "Live OI was unavailable, so the gate block is omitted.",
    },
)

EARLY_SCENARIOS: tuple[dict[str, str], ...] = (
    {
        "id": "pe_armed_improving",
        "label": "PE · ARMED · BLOCK → PASS",
        "description": "Pullback complete; OI gate improves from BLOCK to PASS before the trigger.",
    },
    {
        "id": "ce_armed_improving",
        "label": "CE · ARMED · BLOCK → BLOCK",
        "description": "OI improves in the trade direction but stays below the pass threshold.",
    },
)

_SCENARIO_IDS = {item["id"] for item in SCENARIOS}
_EARLY_SCENARIO_IDS = {item["id"] for item in EARLY_SCENARIOS}


def _sample(
    *,
    side: str,
    variant: str,
    entry: float,
    stop: float,
    target: float,
    level: float,
    gate: str,
    strike: float | None,
    diff: float | None,
    threshold: float = 12.0,
) -> dict:
    stamp = "14:25"
    risk = abs(entry - stop)
    track_bits = {
        "enabled": [variant],
        variant: {
            "signals": [
                {
                    "side": side,
                    "time": stamp,
                    "entry": round(entry, 2),
                    "stop": round(stop, 2),
                    "target": round(target, 2),
                    "risk": round(risk, 2),
                    "level": round(level, 2),
                    "variant": variant,
                }
            ]
        },
    }
    trace = {
        "side": side,
        "variant": variant,
        "phase1": {
            "level": round(level, 2),
            "tag": "R3" if side == notifier.CE else "S3",
            "kind": "resistance" if side == notifier.CE else "support",
        },
        "phase2": {
            "trigger": {"time": stamp, "entry": round(entry, 2)},
        },
        "phase3": {
            "gate": gate,
            "strike": strike,
            "diff": diff,
            "threshold": threshold,
            "available": gate != "UNKNOWN",
        },
        "paper": {
            "entry": round(entry, 2),
            "stop": round(stop, 2),
            "target": round(target, 2),
            "state": "open",
        },
    }
    payload = {
        "ok": True,
        "generated_at": f"{SESSION}T{stamp}:00+05:30",
        "trigger": {"basis": "intrabar", "label": "Intrabar"},
        "oi_gate": {"threshold": threshold},
        "events": [
            {
                "time": stamp,
                "kind": "trigger",
                "side": side,
                "phase": 2,
                "status": "trigger",
                "level": round(level, 2),
                "price": round(entry, 2),
                "variant": variant,
            }
        ],
        "traces": {"session_date": SESSION, "items": [trace]},
        "tracks": track_bits,
    }
    return payload


_SAMPLES = {
    "pe_block_curated": _sample(
        side=notifier.PE,
        variant="curated",
        entry=25_632.10,
        stop=25_649.45,
        target=25_606.08,
        level=25_648.0,
        gate="BLOCK",
        strike=25_650,
        diff=3.41,
    ),
    "ce_pass_auto": _sample(
        side=notifier.CE,
        variant="auto",
        entry=25_668.40,
        stop=25_650.10,
        target=25_695.85,
        level=25_660.0,
        gate="PASS",
        strike=25_650,
        diff=14.20,
    ),
    "ce_unknown_auto": _sample(
        side=notifier.CE,
        variant="auto",
        entry=25_672.30,
        stop=25_654.20,
        target=25_699.45,
        level=25_665.0,
        gate="UNKNOWN",
        strike=None,
        diff=None,
    ),
}


def _gate_sample(
    gate: str,
    diff: float,
    put_oi: float,
    call_oi: float,
    *,
    strike: float = 25_650,
    threshold: float = 12.0,
    observed_at: str,
) -> dict:
    return {
        "gate": gate,
        "passed": gate == "PASS",
        "available": True,
        "strike": strike,
        "diff": diff,
        "threshold": threshold,
        "put_oi": put_oi,
        "call_oi": call_oi,
        "pcr": round(put_oi / call_oi, 3) if call_oi else None,
        "reason": "passed" if gate == "PASS" else "below threshold",
        "source": "live",
        "observed_at": observed_at,
    }


def _early_payload(
    *,
    side: str,
    variant: str,
    breakout_level: float,
    pullback: float,
    trigger_level: float,
    breakout_gate: dict,
    armed_gate: dict,
    spot: float,
) -> dict:
    session = SESSION
    breakout_time = "14:05"
    armed_time = "14:20"
    trace_id = f"{session}-{side}-{variant}-EARLY"
    trace = {
        "id": trace_id,
        "date": session,
        "session_date": session,
        "side": side,
        "variant": variant,
        "reached_phase3": False,
        "phase1": {
            "level": round(breakout_level, 2),
            "tag": "R3" if side == notifier.CE else "S3",
            "kind": "resistance" if side == notifier.CE else "support",
        },
        "phase2": {
            "breakout": {
                "time": breakout_time,
                "level": round(breakout_level, 2),
                "text": f"{side} breakout",
            },
            "armed": {
                "time": armed_time,
                "pullback": round(pullback, 2),
                "trigger_level": round(trigger_level, 2),
                "text": f"{side} pullback armed",
            },
            "trigger": None,
            "end": None,
            "outcome": "pending",
            "trigger_level": round(trigger_level, 2),
        },
        "phase3_breakout": dict(breakout_gate),
        "phase3_armed": dict(armed_gate),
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
    }
    return {
        "ok": True,
        "generated_at": f"{session}T{armed_time}:00+05:30",
        "trigger": {"basis": "intrabar", "label": "Intrabar"},
        "ticker": {"spot": round(spot, 2)},
        "events": [],
        "traces": {"session_date": session, "items": [trace]},
        "tracks": {
            "enabled": [variant],
            variant: {
                "variant": variant,
                "signals": [],
                "phases": {"phase3": {side.lower(): armed_gate}},
            },
        },
    }


_EARLY_SAMPLES = {
    "pe_armed_improving": _early_payload(
        side=notifier.PE,
        variant="curated",
        breakout_level=25_648.0,
        pullback=25_640.2,
        trigger_level=25_639.2,
        breakout_gate=_gate_sample(
            "BLOCK", 3.41, 14.79, 18.20, observed_at="14:06"
        ),
        armed_gate=_gate_sample(
            "PASS", 12.80, 13.30, 26.10, observed_at="14:20"
        ),
        spot=25_642.10,
    ),
    "ce_armed_improving": _early_payload(
        side=notifier.CE,
        variant="auto",
        breakout_level=25_655.0,
        pullback=25_663.4,
        trigger_level=25_664.4,
        breakout_gate=_gate_sample(
            "BLOCK", 2.10, 16.30, 14.20, observed_at="13:06"
        ),
        armed_gate=_gate_sample(
            "BLOCK", 5.40, 19.10, 13.70, observed_at="13:20"
        ),
        spot=25_660.30,
    ),
}


def sample_payload(scenario: str) -> dict:
    """Return the deterministic payload for one scenario id.

    Unknown ids fall back to the PE/BLOCK scenario instead of failing the page.
    """
    key = str(scenario or "").strip().lower()
    if key in _EARLY_SCENARIO_IDS:
        return copy.deepcopy(_EARLY_SAMPLES[key])
    return copy.deepcopy(_SAMPLES.get(key, _SAMPLES["pe_block_curated"]))


def scenario_trigger(scenario: str) -> dict:
    payload = sample_payload(scenario)
    triggers = notifier.extract_triggers(payload)
    return triggers[0] if triggers else {}


def preview_message(
    style: str = "c1",
    scenario: str = "pe_block_curated",
    *,
    footer: bool = False,
) -> dict:
    """Render one preview entry the same way the notifier builds a real message."""
    style_id = str(style or "c1").strip().lower()
    if style_id not in {item["id"] for item in STYLES}:
        style_id = "c1"
    scenario_id = str(scenario or "").strip().lower()
    if scenario_id not in _SCENARIO_IDS:
        scenario_id = "pe_block_curated"
    payload = sample_payload(scenario_id)
    trigger = notifier.extract_triggers(payload)[0]
    meta = next(item for item in SCENARIOS if item["id"] == scenario_id)
    return {
        "style": style_id,
        "scenario": scenario_id,
        "label": meta["label"],
        "description": meta["description"],
        "html": notifier.format_trigger(
            trigger, payload, style=style_id, footer=bool(footer)
        ),
    }


def preview_matrix(*, footer: bool = False) -> list[dict]:
    """All style × scenario previews for the gallery."""
    return [
        preview_message(style["id"], scenario["id"], footer=footer)
        for style in STYLES
        for scenario in SCENARIOS
    ]


def early_preview_message(
    scenario: str = "pe_armed_improving", *, footer: bool = False
) -> dict:
    """Render one armed-setup preview through the production formatter."""
    setup_id = str(scenario or "").strip().lower()
    if setup_id not in _EARLY_SCENARIO_IDS:
        setup_id = "pe_armed_improving"
    payload = sample_payload(setup_id)
    setups = notifier.extract_early_setups(payload)
    meta = next(item for item in EARLY_SCENARIOS if item["id"] == setup_id)
    if not setups:
        return {
            "kind": "early",
            "scenario": setup_id,
            "label": meta["label"],
            "description": meta["description"],
            "html": "No early setup preview available.",
        }
    return {
        "kind": "early",
        "scenario": setup_id,
        "label": meta["label"],
        "description": meta["description"],
        "html": notifier.format_early_setup(
            setups[0], payload, footer=bool(footer)
        ),
    }


def early_preview_matrix(*, footer: bool = False) -> list[dict]:
    return [
        early_preview_message(scenario["id"], footer=footer)
        for scenario in EARLY_SCENARIOS
    ]


def options() -> dict:
    return {
        "styles": [dict(item) for item in STYLES],
        "scenarios": [dict(item) for item in SCENARIOS],
        "early_scenarios": [dict(item) for item in EARLY_SCENARIOS],
    }


__all__ = [
    "EARLY_SCENARIOS",
    "SCENARIOS",
    "STYLES",
    "early_preview_matrix",
    "early_preview_message",
    "options",
    "preview_matrix",
    "preview_message",
    "sample_payload",
    "scenario_trigger",
]
