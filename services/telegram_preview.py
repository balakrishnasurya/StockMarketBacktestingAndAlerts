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
        "tab": "PE · BLOCK",
        "description": "A put trigger with the OI gate blocking the setup.",
    },
    {
        "id": "ce_pass_auto",
        "label": "CE · PASS · Auto",
        "tab": "CE · PASS",
        "description": "A clean call trigger with the OI gate passing.",
    },
    {
        "id": "ce_unknown_auto",
        "label": "CE · UNKNOWN · Auto",
        "tab": "Gate UNKNOWN",
        "description": "Live OI was unavailable, so the gate block is omitted.",
    },
    {
        "id": "ce_option_plan_auto",
        "label": "CE · PASS · Option plan",
        "tab": "CE · Plan",
        "description": (
            "A passing call trigger with its selected contract and "
            "estimated option entry/SL/TP."
        ),
    },
)

EARLY_SCENARIOS: tuple[dict[str, str], ...] = (
    {
        "id": "pe_armed_improving",
        "label": "PE · ARMED · BLOCK → PASS",
        "tab": "PE · improving",
        "description": "Pullback complete; OI gate improves from BLOCK to PASS before the trigger.",
    },
    {
        "id": "ce_armed_improving",
        "label": "CE · ARMED · BLOCK → BLOCK",
        "tab": "CE · improving",
        "description": "OI improves in the trade direction but stays below the pass threshold.",
    },
    {
        "id": "ce_armed_pass",
        "label": "CE · ARMED · OI PASS",
        "tab": "CE · OI PASS",
        "description": (
            "The pending setup's live gate passes; an estimated call plan "
            "is attached and announced once."
        ),
    },
    {
        "id": "pe_armed_pass",
        "label": "PE · ARMED · OI PASS",
        "tab": "PE · OI PASS",
        "description": "The put mirror: same estimated premium, opposite contract side.",
    },
    {
        "id": "ce_armed_pass_update",
        "label": "CE · ARMED · OI PASS UPDATE",
        "tab": "PASS update",
        "description": "A BLOCK early warning was already sent; this is the one PASS update.",
    },
    {
        "id": "ce_armed_block_no_plan",
        "label": "CE · ARMED · OI BLOCK (no plan)",
        "tab": "OI BLOCK",
        "description": "The gate is still blocked, so the ticket carries levels and OI only.",
    },
    {
        "id": "pe_armed_pass_unavailable",
        "label": "PE · ARMED · PASS · plan unavailable",
        "tab": "Plan unavailable",
        "description": "The OI gate passes but no eligible option survived; the setup alert remains.",
    },
)

_SCENARIO_IDS = {item["id"] for item in SCENARIOS}
_EARLY_SCENARIO_IDS = {item["id"] for item in EARLY_SCENARIOS}
# Scenarios that render a previously-BLOCK ARMED ticket as its PASS update.
_EARLY_PASS_UPDATE_IDS = {"ce_armed_pass_update"}


def _option_plan_sample(
    *,
    side: str,
    stage: str,
    strike: float,
    entry: float = 107.0,
    sl: float = 86.0,
    tp: float = 138.5,
    status: str = "selected",
    reason: str = "",
    reason_code: str = "",
    variant: str = "auto",
    expiry: str = "2026-12-15",
    underlying_trigger: float = 25_685.0,
) -> dict:
    """A synthetic desk plan; arithmetic fixtures, not observed quotes."""
    selected = status == "selected"
    return {
        "status": status,
        "reason_code": reason_code or ("selected" if selected else "unavailable"),
        "reason": reason or ("selected" if selected else "no eligible contract"),
        "setup_id": f"{SESSION}-{side}-{variant}-OPTION",
        "session": SESSION,
        "variant": variant,
        "side": side,
        "stage": stage,
        "instrument_key": f"NSE_FO|{int(strike)}{side}",
        "trading_symbol": f"NIFTY{expiry.replace('-', '')}{int(strike)}{side}",
        "expiry": expiry,
        "strike": strike,
        "option_type": side,
        "tick_size": 0.05,
        "tick_size_source": "nifty_default",
        "entry": entry if selected else None,
        "sl": sl if selected else None,
        "tp": tp if selected else None,
        "entry_raw": entry if selected else None,
        "sl_raw": sl if selected else None,
        "tp_raw": tp if selected else None,
        "risk_points": 30.0 if selected else None,
        "reward_points": 45.0 if selected else None,
        "baseline_rr": 1.5 if selected else None,
        "rounded_rr": 1.5 if selected else None,
        "entry_basis": (
            "projected_ask_at_trigger" if stage == "armed" else "observed_ask"
        ),
        "estimated": True,
        "delta_signed": 0.70 if side == notifier.CE else -0.70,
        "delta_abs": 0.70,
        "intrinsic": 75.0 if selected else None,
        "extrinsic": 31.75 if selected else None,
        "extrinsic_ratio": 0.297 if selected else None,
        "spread": 0.50 if selected else None,
        "score": 0.003226 if selected else None,
        "bid": entry - 0.50 if selected else None,
        "ask": entry if selected else None,
        "midpoint": entry - 0.25 if selected else None,
        "ltp": entry if selected else None,
        "bid_qty": 750 if selected else None,
        "ask_qty": 825 if selected else None,
        "underlying_spot_at_quote": 25_675.0,
        "underlying_trigger": underlying_trigger,
        "underlying_chart_stop": 25_655.0,
        "underlying_chart_target": 25_730.0,
        "oi_reference_strike": 25_650.0,
        "gate_mode": "ladder",
        "gate_snapshot_id": f"preview-gate-{stage}",
        "quote_snapshot_id": f"preview-quote-{stage}",
        "quote_fetched_at": f"{SESSION}T14:25:00+05:30",
        "exchange_quote_at": None,
        "quote_age_s": 4.0,
        "observed_at": f"{SESSION}T14:25:00+05:30",
        "trigger_displacement": None,
        "source": "upstox_option_chain",
        "rejection_counts": {} if selected else {"no_candidate": 3},
        "selection_version": "nifty-option-select-v1",
        "plan_version": "nifty-option-plan-v1",
        "config_version": "nifty-option-config-v1",
    }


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
    option_plan: dict | None = None,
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
    if option_plan is not None:
        trace["option_plan_trigger"] = copy.deepcopy(option_plan)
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
    "ce_option_plan_auto": _sample(
        side=notifier.CE,
        variant="auto",
        entry=25_668.40,
        stop=25_650.10,
        target=25_695.85,
        level=25_660.0,
        gate="PASS",
        strike=25_650,
        diff=14.20,
        option_plan=_option_plan_sample(
            side=notifier.CE,
            stage="trigger",
            strike=25_600,
            entry=108.0,
            sl=87.0,
            tp=139.5,
        ),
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
    current_gate: dict | None = None,
    option_plan: dict | None = None,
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
    if current_gate is not None:
        current = copy.deepcopy(current_gate)
        current.update(
            {
                "trigger": round(trigger_level, 2),
                "setup_id": trace_id,
                "side": side,
                "observed_bar": 99,
            }
        )
        trace["phase3_current"] = current
    if option_plan is not None:
        trace["option_plan_armed"] = copy.deepcopy(option_plan)
    return {
        "ok": True,
        "generated_at": f"{session}T{armed_time}:00+05:30",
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
    "ce_armed_pass": _early_payload(
        side=notifier.CE,
        variant="auto",
        breakout_level=25_655.0,
        pullback=25_663.4,
        trigger_level=25_684.4,
        breakout_gate=_gate_sample(
            "BLOCK", 3.10, 16.30, 14.20, observed_at="14:06"
        ),
        armed_gate=_gate_sample(
            "BLOCK", 5.40, 19.10, 13.70, observed_at="14:20"
        ),
        spot=25_675.30,
        current_gate=_gate_sample(
            "PASS", 13.20, 26.40, 12.10, observed_at="14:25"
        ),
        option_plan=_option_plan_sample(
            side=notifier.CE,
            stage="armed",
            strike=25_600,
            entry=107.00,
            sl=86.00,
            tp=138.50,
            variant="auto",
            underlying_trigger=25_684.4,
        ),
    ),
    "pe_armed_pass": _early_payload(
        side=notifier.PE,
        variant="curated",
        breakout_level=25_648.0,
        pullback=25_640.2,
        trigger_level=25_629.2,
        breakout_gate=_gate_sample(
            "BLOCK", 3.41, 14.79, 18.20, observed_at="14:06"
        ),
        armed_gate=_gate_sample(
            "BLOCK", 6.20, 13.30, 26.10, observed_at="14:20"
        ),
        spot=25_642.10,
        current_gate=_gate_sample(
            "PASS", 12.80, 13.30, 26.10, observed_at="14:25"
        ),
        option_plan=_option_plan_sample(
            side=notifier.PE,
            stage="armed",
            strike=25_750,
            entry=107.00,
            sl=86.00,
            tp=138.50,
            variant="curated",
            underlying_trigger=25_629.2,
        ),
    ),
    "ce_armed_pass_update": _early_payload(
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
        current_gate=_gate_sample(
            "PASS", 13.20, 26.40, 12.10, observed_at="14:25"
        ),
        option_plan=_option_plan_sample(
            side=notifier.CE,
            stage="armed",
            strike=25_600,
            entry=107.00,
            sl=86.00,
            tp=138.50,
            variant="auto",
            underlying_trigger=25_664.4,
        ),
    ),
    "ce_armed_block_no_plan": _early_payload(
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
    "pe_armed_pass_unavailable": _early_payload(
        side=notifier.PE,
        variant="curated",
        breakout_level=25_648.0,
        pullback=25_640.2,
        trigger_level=25_639.2,
        breakout_gate=_gate_sample(
            "BLOCK", 3.41, 14.79, 18.20, observed_at="14:06"
        ),
        armed_gate=_gate_sample(
            "BLOCK", 6.20, 13.30, 26.10, observed_at="14:20"
        ),
        spot=25_642.10,
        current_gate=_gate_sample(
            "PASS", 12.80, 13.30, 26.10, observed_at="14:25"
        ),
        option_plan=_option_plan_sample(
            side=notifier.PE,
            stage="armed",
            strike=25_750,
            status="unavailable",
            reason="No eligible ITM contract survived the filters",
            reason_code="no_candidates",
            variant="curated",
        ),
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
            setups[0],
            payload,
            footer=bool(footer),
            pass_update=setup_id in _EARLY_PASS_UPDATE_IDS,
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
