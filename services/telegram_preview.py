"""Deterministic sample messages for the Telegram settings preview gallery.

The gallery must never hit the network or depend on the live desk: it renders
fixed, realistic triggers through the production formatter so the preview is
exactly what Telegram would receive.
"""
from __future__ import annotations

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

_SCENARIO_IDS = {item["id"] for item in SCENARIOS}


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


def sample_payload(scenario: str) -> dict:
    """Return the deterministic payload for one scenario id.

    Unknown ids fall back to the PE/BLOCK scenario instead of failing the page.
    """
    key = str(scenario or "").strip().lower()
    return _SAMPLES.get(key, _SAMPLES["pe_block_curated"])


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


def options() -> dict:
    return {
        "styles": [dict(item) for item in STYLES],
        "scenarios": [dict(item) for item in SCENARIOS],
    }


__all__ = [
    "SCENARIOS",
    "STYLES",
    "options",
    "preview_matrix",
    "preview_message",
    "sample_payload",
    "scenario_trigger",
]
