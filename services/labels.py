"""Presentation labels shared by the templates and JSON payloads.

Keeping these mappings in one module means the Alerts table, the Journal and
Today's P&L colour a status the same way.
"""
from __future__ import annotations

from typing import Any

# ── Status / outcome tiers ──────────────────────────────────────────────

STATUS_PRIORITY = {
    "NEW": 0,
    "ARMED": 1,
    "already_alerted": 2,
    "MISSED": 3,
    "none": 4,
    "insufficient_data": 5,
    "no_candles": 6,
    "error": 7,
}

STATUS_TIERS = {
    "NEW": "new",
    "ARMED": "armed",
    "already_alerted": "profit",
    "MISSED": "missed",
    "none": "none",
    "insufficient_data": "none",
    "no_candles": "none",
    "error": "loss",
}

STATUS_LABELS = {
    "NEW": "NEW",
    "ARMED": "ARMED",
    "already_alerted": "ALERTED",
    "MISSED": "MISSED",
    "none": "NO SIGNAL",
    "insufficient_data": "LOW DATA",
    "no_candles": "NO CANDLES",
    "error": "ERROR",
}

OUTCOME_TIERS = {
    "TP2_HIT": "tp2",
    "TP2": "tp2",
    "TP1_HIT": "tp1",
    "TARGETS": "tp1",
    "TP1_TRAIL": "trail",
    "EOD_PROFIT": "profit",
    "PROFIT": "profit",
    "CLOSED IN PROFIT": "profit",
    "SL_HIT": "sl",
    "SL": "sl",
    "STOP_LOSS": "sl",
    "EOD_LOSS": "loss",
    "LOSS": "loss",
    "CLOSED IN LOSS": "loss",
    "FLAT": "flat",
    "BREAKEVEN": "flat",
    "NEUTRAL": "flat",
    "OPEN": "open",
    "AWAITING RESULT": "open",
    "AWAITING": "open",
    "INCOMPLETE LEVELS": "open",
}

JOURNAL_TARGET_OUTCOMES = ("TP1_HIT", "TP2_HIT", "TP1_TRAIL")

JOURNAL_PRESETS = ["Today", "This week", "Last 7 days", "Last 30 days", "All", "Custom"]


def scan_status_meta(status: Any, counts: dict | None = None) -> dict:
    """Label + CSS tier for a scanner status."""
    key = str(status or "none")
    label = STATUS_LABELS.get(key, key.replace("_", " ").upper())
    if counts is not None and key in counts:
        label = f"{label} · {counts[key]}"
    return {"key": key, "label": label, "tier": STATUS_TIERS.get(key, "none")}


def scan_status_tier(status: Any) -> str:
    return STATUS_TIERS.get(str(status or "none"), "none")


def status_priority(status: Any) -> int:
    return STATUS_PRIORITY.get(str(status or "none"), 8)


def outcome_tier(
    outcome: Any,
    settled: bool = True,
    net_pnl: Any = None,
    exit_reason: str = "",
) -> str:
    """Map a journal outcome onto a visual success tier."""
    key = str(outcome or "").upper()
    reason = str(exit_reason or "").upper()
    if key in ("TP2_HIT", "TP2"):
        return "tp2"
    if key == "TP1_TRAIL" or (key == "TP1_HIT" and reason == "TRAILING_SL"):
        return "trail"
    if key in ("TP1_HIT", "TARGETS"):
        return "tp1"
    if key in ("EOD_PROFIT", "PROFIT", "CLOSED IN PROFIT"):
        return "profit"
    if key in ("SL_HIT", "SL", "STOP_LOSS"):
        return "sl"
    if key in ("EOD_LOSS", "LOSS", "CLOSED IN LOSS"):
        return "loss"
    if key in ("FLAT", "BREAKEVEN", "NEUTRAL"):
        return "flat"
    if key in ("OPEN", "AWAITING RESULT", "AWAITING", "INCOMPLETE LEVELS"):
        return "open"
    if not settled:
        return "open"
    try:
        pnl = float(net_pnl)
    except (TypeError, ValueError):
        return "open"
    return "profit" if pnl > 0 else ("loss" if pnl < 0 else "flat")


def side_chip(side: Any) -> dict:
    """Chip class + label for a BUY / SELL / ARMED signal."""
    text = str(side or "—").upper()
    if "BUY" in text or "LONG" in text or "BULL" in text:
        return {"css": "buy", "label": text}
    if "SELL" in text or "SHORT" in text or "BEAR" in text:
        return {"css": "sell", "label": text}
    if "ARMED" in text:
        return {"css": "armed", "label": text}
    return {"css": "neutral", "label": text}


def outcome_chip(label: Any) -> dict:
    text = str(label or "Awaiting result")
    key = text.upper()
    if "TP2" in key:
        css = "tp2"
    elif "TRAIL" in key:
        css = "trail"
    elif "TP1" in key:
        css = "tp1"
    elif "SL" in key or "STOP" in key:
        css = "sl"
    elif "PROFIT" in key:
        css = "profit"
    elif "LOSS" in key:
        css = "loss"
    elif "FLAT" in key:
        css = "flat"
    else:
        css = "open"
    return {"css": css, "label": text}


def zone_chip(zone: Any) -> dict:
    key = str(zone or "").upper()
    if key == "PROFIT":
        return {"css": "profit", "label": "PROFIT"}
    if key == "LOSS":
        return {"css": "loss", "label": "LOSS"}
    if key == "FLAT":
        return {"css": "flat", "label": "FLAT"}
    return {"css": "neutral", "label": "—"}


def role_meta(role: Any) -> dict:
    key = str(role or "").lower()
    return {
        "active": {"label": "ACTIVE", "css": "new"},
        "duplicate": {"label": "DUPLICATE", "css": "missed"},
        "confirmation": {"label": "CONFIRM", "css": "armed"},
    }.get(key, {"label": "—", "css": "neutral"})


def hit_kind(entry: dict) -> str:
    """TP2 / TP1 / TRAIL / SL for a journal row ('' when no level hit)."""
    if entry.get("tp2_hit"):
        return "TP2"
    if entry.get("tp1_hit"):
        if str(entry.get("exit_reason") or "").upper() == "TRAILING_SL":
            return "TRAIL"
        return "TP1"
    if entry.get("sl_hit"):
        return "SL"
    return {
        "TP2_HIT": "TP2",
        "TP1_TRAIL": "TRAIL",
        "TP1_HIT": "TP1",
        "SL_HIT": "SL",
    }.get(str(entry.get("outcome") or "").upper(), "")


HIT_LABELS = {
    "TP2": "TP2 hit",
    "TP1": "TP1 hit",
    "TRAIL": "TP1 trailed",
    "SL": "SL hit",
}


__all__ = [
    "JOURNAL_PRESETS",
    "JOURNAL_TARGET_OUTCOMES",
    "scan_status_meta",
    "scan_status_tier",
    "status_priority",
    "outcome_tier",
    "side_chip",
    "outcome_chip",
    "zone_chip",
    "role_meta",
    "hit_kind",
    "HIT_LABELS",
]
