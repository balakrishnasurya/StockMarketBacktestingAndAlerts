"""NIFTY Live Desk → Telegram trigger notifications.

The Live Desk evaluates the NIFTY 5-minute chart through the three-phase state
machine and exposes the Phase-2 lifecycle as an event stream.  A *trigger* is
an event with ``kind == "trigger"`` for ``CE`` or ``PE``.  This module turns
each genuinely new trigger into one Telegram message.

De-duplication is persisted per session in ``state/nifty_telegram_state.json``.
The notification switch and basis live in ``state/settings.json``; the bot
token and chat id live only in ``.env`` (see :mod:`services.telegram`).

The scheduler calls :func:`check`; tests can inject a live-desk payload and a
fake send function, so no network or Upstox access is needed.
"""
from __future__ import annotations

import html
import math
import threading
from datetime import date, datetime, time as dtime, timedelta

from config import IST, STATE_DIR
from services import telegram
from services.common import iso, ist_now, read_json, write_json
from services.store import load_settings

STATE_FILE = STATE_DIR / "nifty_telegram_state.json"
STATE_VERSION = 2
MAX_SESSIONS = 10
MAX_SEEN_PER_SESSION = 500
FIRST_RUN_GRACE_MINUTES = 10
# A trigger older than this is never sent, even if it is new to the store.
# This suppresses retroactive alerts after a Curated level edit/enable.
STALE_TRIGGER_MINUTES = 15

_CHECK_LOCK = threading.Lock()

CE = "CE"
PE = "PE"
SIDES = {CE, PE}

TRACK_LABELS = {"auto": "AUTO", "curated": "CURATED"}


# ── Small helpers ────────────────────────────────────────────────────────


def _finite(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _num(value, digits: int = 2) -> str | None:
    number = _finite(value)
    return None if number is None else f"{number:,.{digits}f}"


def _normalise_basis(value) -> str:
    return "close" if str(value or "").strip().lower() == "close" else "intrabar"


def _session_date(payload: dict, now: datetime) -> str:
    traces = payload.get("traces") or {}
    for value in (traces.get("session_date"), traces.get("date")):
        text = str(value or "").strip()
        if len(text) >= 10:
            return text[:10]
    generated = str(payload.get("generated_at") or "").strip()
    if len(generated) >= 10:
        return generated[:10]
    return now.date().isoformat()


def _event_datetime(session: str, text: str, now: datetime) -> datetime:
    """Combine a session date and a ``HH:MM`` bar label into an IST datetime."""
    try:
        day = date.fromisoformat(session)
    except ValueError:
        day = now.date()
    try:
        hour, minute = (int(part) for part in str(text).split(":")[:2])
        return datetime.combine(day, dtime(hour, minute), tzinfo=IST)
    except (TypeError, ValueError):
        return now


def _state_empty() -> dict:
    return {"version": STATE_VERSION, "sessions": {}}


def _load_state() -> dict:
    data = read_json(STATE_FILE, None)
    if not isinstance(data, dict) or not isinstance(data.get("sessions"), dict):
        return _state_empty()
    # Older builds wrote version-less per-track keys; keep the sessions but
    # stamp the current version so the next save upgrades the file.
    data["version"] = STATE_VERSION
    return data


def _save_state(state: dict) -> None:
    write_json(STATE_FILE, state)


def _prune(state: dict) -> None:
    sessions = state.get("sessions") or {}
    for key in sorted(sessions)[:-MAX_SESSIONS]:
        sessions.pop(key, None)
    for session_state in sessions.values():
        seen = session_state.get("seen") if isinstance(session_state, dict) else None
        if isinstance(seen, dict) and len(seen) > MAX_SEEN_PER_SESSION:
            def _seen_at(item) -> str:
                value = item[1]
                return str(value.get("at") or "") if isinstance(value, dict) else ""

            keep = sorted(seen.items(), key=_seen_at)[-MAX_SEEN_PER_SESSION:]
            session_state["seen"] = dict(keep)


# ── Trigger extraction ───────────────────────────────────────────────────


def extract_triggers(payload: dict, now: datetime | None = None) -> list[dict]:
    """Return the CE/PE trigger events in a live-desk payload (newest last)."""
    if not isinstance(payload, dict) or not payload.get("ok"):
        return []
    now = now or ist_now()
    session = _session_date(payload, now)
    traces = payload.get("traces") or {}
    trace_items = traces.get("items") if isinstance(traces, dict) else []
    if not isinstance(trace_items, list):
        trace_items = []

    triggers: list[dict] = []
    for event in payload.get("events") or []:
        if not isinstance(event, dict):
            continue
        if str(event.get("kind") or "").strip().lower() != "trigger":
            continue
        side = str(event.get("side") or "").strip().upper()
        if side not in SIDES:
            continue
        variant = str(event.get("variant") or "auto").strip().lower() or "auto"
        stamp = str(event.get("time") or "").strip()
        price = _finite(event.get("price"))
        level = _finite(event.get("level"))
        trace = _match_trace(trace_items, side, stamp, price, variant)
        triggers.append(
            {
                "side": side,
                "variant": variant,
                "time": stamp,
                "session": session,
                "price": price,
                "level": level,
                "event_at": _event_datetime(session, stamp, now).isoformat(),
                "trace": trace,
            }
        )
    return triggers


def trigger_key(trigger: dict) -> str:
    variant = str(trigger.get("variant") or "auto")
    return (
        f"{trigger.get('session')}|{variant}|"
        f"{trigger.get('side')}|{trigger.get('time')}"
    )


def _legacy_trigger_key(trigger: dict) -> str:
    """Pre-variant dedupe key, still consulted so an upgrade cannot resend."""
    return f"{trigger.get('session')}|{trigger.get('side')}|{trigger.get('time')}"


def _match_trace(
    items: list[dict],
    side: str,
    stamp: str,
    price: float | None,
    variant: str = "auto",
) -> dict | None:
    """Find the trace item for a trigger event (same variant, side, bar, entry)."""
    candidates = []
    for item in items:
        if not isinstance(item, dict) or str(item.get("side") or "") != side:
            continue
        item_variant = str(item.get("variant") or "auto").strip().lower() or "auto"
        if item_variant != variant:
            continue
        phase2 = item.get("phase2") or {}
        trigger = phase2.get("trigger") if isinstance(phase2, dict) else None
        if not isinstance(trigger, dict):
            continue
        if str(trigger.get("time") or "") != stamp:
            continue
        entry = _finite(trigger.get("entry"))
        if price is not None and entry is not None and abs(entry - price) > 0.02:
            continue
        candidates.append(item)
    return candidates[-1] if candidates else None


def _tag(trigger: dict) -> str:
    trace = trigger.get("trace") or {}
    phase1 = trace.get("phase1") or {}
    bits = []
    tag = str(phase1.get("tag") or "").strip()
    if tag:
        bits.append(tag)
    kind = str(phase1.get("kind") or "").strip()
    if kind:
        bits.append(kind)
    return " · ".join(bits)


def _gate_line(trigger: dict) -> str | None:
    trace = trigger.get("trace") or {}
    gate = trace.get("phase3") or {}
    name = str(gate.get("gate") or "").strip().upper()
    if name not in {"PASS", "BLOCK", "UNKNOWN"}:
        return None
    bits = [name]
    strike = _num(gate.get("strike"), 0)
    diff = _num(gate.get("diff"))
    threshold = _num(gate.get("threshold"))
    if strike:
        bits.append(f"strike {strike}")
    if diff:
        bits.append(f"diff {diff}L")
    if threshold and name != "PASS":
        bits.append(f"min {threshold}L")
    return "OI gate " + " · ".join(bits)


def _paper_line(trigger: dict) -> str | None:
    trace = trigger.get("trace") or {}
    paper = trace.get("paper") or {}
    if not isinstance(paper, dict) or not paper:
        return None
    entry = _num(paper.get("entry"))
    stop = _num(paper.get("stop"))
    target = _num(paper.get("target"))
    if not (entry or stop or target):
        return None
    state = str(paper.get("state") or "").strip().lower()
    r_value = _finite(paper.get("r"))
    bits = []
    if entry:
        bits.append(f"entry {entry}")
    if stop:
        bits.append(f"stop {stop}")
    if target:
        bits.append(f"target {target}")
    line = "Paper " + " · ".join(bits)
    if state == "open":
        line += " · open"
    elif state == "closed" and r_value is not None:
        line += f" · closed {r_value:+.2f}R"
    return line


def format_trigger(trigger: dict, payload: dict | None = None) -> str:
    """HTML message for one CE/PE trigger (safe for Telegram parse_mode=HTML)."""
    payload = payload or {}
    side = str(trigger.get("side") or "").upper()
    emoji = "🟢" if side == CE else "🔴"
    variant = str(trigger.get("variant") or "auto").strip().lower() or "auto"
    track_label = TRACK_LABELS.get(variant, variant.upper())
    stamp = str(trigger.get("time") or "")
    price = _num(trigger.get("price"))
    level = _num(trigger.get("level"))
    tag = _tag(trigger)

    lines = [f"{emoji} <b>NIFTY {side} TRIGGER · {track_label}</b>"]
    head = []
    if price:
        head.append(f"Entry <b>{price}</b>")
    if level:
        head.append(f"Level {level}")
    if head:
        lines.append(" · ".join(head))
    if tag:
        lines.append(f"<i>{html.escape(tag, quote=False)}</i>")

    gate = _gate_line(trigger)
    if gate:
        lines.append(gate)
    paper = _paper_line(trigger)
    if paper:
        lines.append(paper)

    ticker = payload.get("ticker") or {}
    context = []
    spot = _num(ticker.get("spot"))
    if spot:
        context.append(f"Spot {spot}")
    change_pct = _finite(ticker.get("change_pct"))
    if change_pct is not None:
        context.append(f"{change_pct:+.2f}%")
    pcr = _finite(ticker.get("pcr"))
    if pcr is not None:
        context.append(f"PCR {pcr:.2f}")
    vix = _num(ticker.get("vix"), 1)
    if vix:
        context.append(f"VIX {vix}")
    if context:
        lines.append(" · ".join(context))

    basis = _normalise_basis((payload.get("trigger") or {}).get("basis"))
    basis_label = "Intrabar" if basis == "intrabar" else "Bar close"
    lines.append(f"Bar {stamp} IST · {basis_label}")
    lines.append("<i>NIFTY Live Desk · alert only, no auto-order.</i>")
    return "\n".join(lines)[: telegram.MAX_TEXT]


# ── Check / notify ────────────────────────────────────────────────────────


def check(
    *,
    now: datetime | None = None,
    payload: dict | None = None,
    send=None,
    transport=None,
    force: bool = False,
) -> dict:
    """Find new CE/PE triggers and send one Telegram message each.

    ``payload`` and ``send`` are injection points for offline tests.  The
    function never raises; it returns a small JSON-safe summary.
    """
    now = now or ist_now()
    settings = load_settings()
    basis = _normalise_basis(settings.get("nifty_notify_basis"))
    result = {
        "ok": True,
        "checked_at": iso(now),
        "basis": basis,
        "triggers": 0,
        "sent": 0,
        "seeded": 0,
        "stale": 0,
        "skipped": "",
        "error": None,
    }

    if not settings.get("nifty_telegram_enabled"):
        result["skipped"] = "disabled"
        return result
    if not telegram.telegram_status().get("configured"):
        result["skipped"] = "not_configured"
        return result

    if not _CHECK_LOCK.acquire(blocking=False):
        result["skipped"] = "busy"
        return result
    try:
        if payload is None:
            try:
                from services import nifty_desk

                payload = nifty_desk.live_payload(
                    force=bool(force), trigger_basis=basis
                )
            except Exception as exc:  # noqa: BLE001 - desk must never crash the caller
                result.update(ok=False, error=f"{type(exc).__name__}: {exc}")
                return result

        if not isinstance(payload, dict) or not payload.get("ok"):
            result.update(
                ok=False,
                error=str(payload.get("error") if isinstance(payload, dict) else "")
                or "Live desk payload unavailable.",
            )
            return result

        triggers = extract_triggers(payload, now=now)
        result["triggers"] = len(triggers)
        if not triggers:
            return result

        session = triggers[-1]["session"]
        state = _load_state()
        sessions = state.setdefault("sessions", {})
        session_state = sessions.get(session)
        first_run = not isinstance(session_state, dict)
        if first_run:
            session_state = {"seen": {}, "last_check": None, "last_sent": None}
            sessions[session] = session_state
        seen = session_state.setdefault("seen", {})
        if not isinstance(seen, dict):
            seen = {}
            session_state["seen"] = seen

        sender = send or telegram.send_message
        for trigger in triggers:
            key = trigger_key(trigger)
            if key in seen or _legacy_trigger_key(trigger) in seen:
                continue
            # ``time`` is the bar's start label; the desk confirms on the close.
            confirmed_at = datetime.fromisoformat(trigger["event_at"]) + timedelta(
                minutes=5
            )
            age_minutes = (now - confirmed_at).total_seconds() / 60.0
            if first_run and age_minutes > FIRST_RUN_GRACE_MINUTES:
                # First observation of this session (fresh state / first enable):
                # remember old triggers silently instead of replaying the day.
                seen[key] = {
                    "at": iso(now),
                    "status": "seeded",
                    "price": trigger.get("price"),
                }
                result["seeded"] += 1
                continue
            if age_minutes > STALE_TRIGGER_MINUTES:
                # A retroactive re-simulation (curated edit / track enable) can
                # surface triggers from earlier bars. Mark them seen, never send.
                seen[key] = {
                    "at": iso(now),
                    "status": "stale",
                    "price": trigger.get("price"),
                }
                result["stale"] += 1
                continue

            text = format_trigger(trigger, payload)
            try:
                if transport is not None and send is None:
                    outcome = sender(text, transport=transport)
                else:
                    outcome = sender(text)
            except Exception as exc:  # noqa: BLE001 - one bad send must not stop the tick
                outcome = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            if not isinstance(outcome, dict):
                outcome = {"ok": False, "error": "Unexpected send result."}

            if outcome.get("ok"):
                seen[key] = {
                    "at": iso(now),
                    "status": "sent",
                    "price": trigger.get("price"),
                }
                session_state["last_sent"] = iso(now)
                result["sent"] += 1
            else:
                result["ok"] = False
                result["error"] = str(outcome.get("error") or "Telegram send failed")

        session_state["last_check"] = iso(now)
        _prune(state)
        _save_state(state)
        return result
    except Exception as exc:  # noqa: BLE001 - a background tick must never crash
        result.update(ok=False, error=f"{type(exc).__name__}: {exc}")
        return result
    finally:
        _CHECK_LOCK.release()


def status() -> dict:
    """Notifier state for the API/UI (no secrets)."""
    try:
        settings = load_settings()
        state = _load_state()
        sessions = state.get("sessions") or {}
        latest = sessions.get(max(sessions) if sessions else "", {}) if sessions else {}
        return {
            "configured": telegram.telegram_status().get("configured", False),
            "enabled": bool(settings.get("nifty_telegram_enabled")),
            "interval_minutes": int(settings.get("nifty_notify_interval_minutes") or 1),
            "basis": _normalise_basis(settings.get("nifty_notify_basis")),
            "tracks": list(settings.get("nifty_level_tracks") or ["auto"]),
            "last_check": (latest or {}).get("last_check"),
            "last_sent": (latest or {}).get("last_sent"),
            "session": max(sessions) if sessions else None,
            "seen": len((latest or {}).get("seen") or {}),
        }
    except Exception:  # noqa: BLE001 - status is decorative
        return {
            "configured": False,
            "enabled": False,
            "interval_minutes": 1,
            "basis": "intrabar",
            "tracks": ["auto"],
            "last_check": None,
            "last_sent": None,
            "session": None,
            "seen": 0,
        }


__all__ = [
    "FIRST_RUN_GRACE_MINUTES",
    "STALE_TRIGGER_MINUTES",
    "STATE_FILE",
    "TRACK_LABELS",
    "check",
    "extract_triggers",
    "format_trigger",
    "status",
    "trigger_key",
]
