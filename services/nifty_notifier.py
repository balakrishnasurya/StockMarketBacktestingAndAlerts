"""NIFTY Live Desk → Telegram trigger notifications.

The Live Desk evaluates the NIFTY 5-minute chart through the three-phase state
machine and exposes the Phase-2 lifecycle as an event stream.  A *trigger* is
an event with ``kind == "trigger"`` for ``CE`` or ``PE``.  This module turns
each genuinely new trigger into one Telegram message.

De-duplication is persisted per session in ``state/nifty_telegram_state.json``.
The session state also records ``last_check`` on every completed check (quiet
ones included), so the desk status and the external ``python -m
services.scheduler --once`` interval guard see the real check time.
The notification switch and basis live in ``state/settings.json``; the bot
token and chat id live only in ``.env`` (see :mod:`services.telegram`).

The scheduler calls :func:`check`; tests can inject a live-desk payload and a
fake send function, so no network or Upstox access is needed.
"""
from __future__ import annotations

import html
import logging
import math
import threading
from datetime import date, datetime, time as dtime, timedelta

from config import IST, STATE_DIR
from services import telegram
from services.common import StateReadError, iso, ist_now, read_json, write_json
from services.store import load_settings

_LOG = logging.getLogger(__name__)

STATE_FILE = STATE_DIR / "nifty_telegram_state.json"
STATE_VERSION = 3
MAX_SESSIONS = 10
MAX_SEEN_PER_SESSION = 500
FIRST_RUN_GRACE_MINUTES = 10
# A trigger older than this is never sent, even if it is new to the store.
# This suppresses retroactive alerts after a Curated level edit/enable.
STALE_TRIGGER_MINUTES = 15
# ``last_check`` is persisted on every completed check, but a quiet check only
# moves that one field: avoid rewriting the whole store more than once a minute.
MIN_STATE_WRITE_SECONDS = 60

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
    # ``strict``: the de-dupe store is a read-modify-write file, so an
    # existing-but-unreadable state must raise (never look like "no state",
    # which would re-send every trigger and overwrite the store).
    data = read_json(STATE_FILE, None, strict=True)
    if not isinstance(data, dict) or not isinstance(data.get("sessions"), dict):
        return _state_empty()
    # Older builds wrote version-less per-track keys; keep the sessions but
    # stamp the current version so the next save upgrades the file.
    data["version"] = STATE_VERSION
    return data


def _save_state(state: dict) -> bool:
    """Persist the de-dupe state; returns False when the write failed."""
    if write_json(STATE_FILE, state):
        return True
    _LOG.warning(
        "Could not persist Telegram notification state to %s", STATE_FILE
    )
    return False


def _parse_stamp(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value or ""))
    except (TypeError, ValueError):
        return None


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
                "gate": _gate_outcome(trace),
                "event_at": _event_datetime(session, stamp, now).isoformat(),
                "trace": trace,
            }
        )
    return triggers


def _gate_outcome(trace: dict | None) -> str:
    """Lower-case gate outcome: pass / block / unknown."""
    gate = (trace or {}).get("phase3") if isinstance(trace, dict) else None
    name = str((gate or {}).get("gate") or "").strip().upper()
    return name.lower() if name in {"PASS", "BLOCK"} else "unknown"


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


TICKET_SEPARATOR = "─" * 18
TRACK_NAMES = {"auto": "Auto", "curated": "Curated"}


def _track_name(variant: str) -> str:
    key = str(variant or "auto").strip().lower() or "auto"
    return TRACK_NAMES.get(key, key.replace("_", " ").title())


def _rr_text(ratio: float | None) -> str | None:
    """``1:1.5`` from a reward/risk ratio (one decimal, trailing .0 trimmed)."""
    if ratio is None or ratio <= 0:
        return None
    text = f"{float(ratio):.1f}".rstrip("0").rstrip(".")
    return f"1:{text}"


def _ticket_line(label: str, value: str) -> str:
    """One aligned ticket row: labels line up in the 8-character column."""
    return f"{label:<8} {value}"


def _plan_rows(trigger: dict, payload: dict) -> list[tuple[str, str]]:
    """Entry / stop / target / risk / R:R from the track signal, paper fallback."""
    side = str(trigger.get("side") or "").upper()
    stamp = str(trigger.get("time") or "")
    variant = str(trigger.get("variant") or "auto").strip().lower() or "auto"
    entry = _finite(trigger.get("price"))
    stop = target = risk = None

    tracks = payload.get("tracks") or {}
    track = tracks.get(variant) if isinstance(tracks, dict) else None
    signals = (track or {}).get("signals") if isinstance(track, dict) else []
    for signal in signals or []:
        if not isinstance(signal, dict):
            continue
        if str(signal.get("side") or "").upper() != side:
            continue
        if str(signal.get("time") or "") != stamp:
            continue
        entry = entry if entry is not None else _finite(signal.get("entry"))
        stop = _finite(signal.get("stop"))
        target = _finite(signal.get("target"))
        risk = _finite(signal.get("risk"))
        break

    if stop is None or target is None:
        trace = trigger.get("trace") or {}
        paper = trace.get("paper") if isinstance(trace, dict) else None
        if isinstance(paper, dict):
            entry = entry if entry is not None else _finite(paper.get("entry"))
            if stop is None:
                stop = _finite(paper.get("stop"))
            if target is None:
                target = _finite(paper.get("target"))

    if risk is None and entry is not None and stop is not None:
        risk = abs(entry - stop)

    rows: list[tuple[str, str]] = []
    if entry is not None:
        rows.append(("Entry", f"{entry:,.2f}"))
    if stop is not None:
        rows.append(("Stop", f"{stop:,.2f}"))
    if target is not None:
        rows.append(("Target", f"{target:,.2f}"))
    if risk is not None and risk > 0:
        rows.append(("Risk", f"{risk:,.2f} pts"))

    ratio = None
    if (
        entry is not None
        and stop is not None
        and target is not None
        and abs(entry - stop) > 0
    ):
        ratio = abs(target - entry) / abs(entry - stop)
    rr = _rr_text(ratio)
    if rr:
        rows.append(("R:R", rr))
    return rows


def _gate_details(trigger: dict, payload: dict) -> dict | None:
    """Normalised Phase-3 gate details for the ticket, or None when hidden."""
    trace = trigger.get("trace") or {}
    gate = trace.get("phase3") if isinstance(trace, dict) else None
    gate = gate if isinstance(gate, dict) else {}
    name = str(gate.get("gate") or "").strip().upper()
    if name not in {"PASS", "BLOCK"}:
        # UNKNOWN / NOT_REACHED / no live ladder: hide the whole block.
        return None

    threshold = _finite(gate.get("threshold"))
    if threshold is None:
        oi_gate = payload.get("oi_gate") or {}
        threshold = _finite(oi_gate.get("threshold"))
    return {
        "name": name,
        "strike": _finite(gate.get("strike")),
        "diff": _finite(gate.get("diff")),
        "threshold": threshold,
    }


def _gate_diff_text(diff: float, threshold: float | None) -> str:
    value = f"{diff:,.2f}L"
    if threshold is not None:
        value += f"  (min {threshold:,.2f}L)"
    return value


def _gate_rows(
    trigger: dict, payload: dict, style: str = "c1"
) -> list[tuple[str, str]] | None:
    """Aligned gate rows for C1/C2; ``None`` hides the block."""
    info = _gate_details(trigger, payload)
    if info is None:
        return None
    name = info["name"]
    if style == "c2":
        first = name
        if info["strike"] is not None:
            first += f" · strike {info['strike']:,.0f}"
        rows = [("OI gate", first)]
        if info["diff"] is not None:
            rows.append(
                ("Diff", _gate_diff_text(info["diff"], info["threshold"]))
            )
        return rows

    rows = [("OI gate", name)]
    if info["strike"] is not None:
        rows.append(("Strike", f"{info['strike']:,.0f}"))
    if info["diff"] is not None:
        rows.append(("Diff", _gate_diff_text(info["diff"], info["threshold"])))
    return rows


def _gate_literal_line(trigger: dict, payload: dict) -> str | None:
    """C3: the gate detail as one literal line (no column alignment)."""
    info = _gate_details(trigger, payload)
    if info is None:
        return None
    bits = [f"OI gate {info['name']}"]
    if info["strike"] is not None:
        bits.append(f"strike {info['strike']:,.0f}")
    if info["diff"] is not None:
        diff = f"diff {info['diff']:,.2f}L"
        if info["threshold"] is not None:
            diff += f" (min {info['threshold']:,.2f}L)"
        bits.append(diff)
    return " · ".join(bits)


def format_trigger(
    trigger: dict,
    payload: dict | None = None,
    *,
    style: str = "c1",
    footer: bool = False,
) -> str:
    """HTML ticket for one CE/PE trigger (C1 default, C2/C3 alternatives).

    The plan and gate blocks are rendered inside ``<pre>`` so the columns stay
    aligned in Telegram. The header, footer and optional disclaimer stay
    normal HTML text.
    """
    payload = payload or {}
    style = str(style or "c1").strip().lower()
    if style not in {"c1", "c2", "c3"}:
        style = "c1"
    side = str(trigger.get("side") or "").upper()
    emoji = "🟢" if side == CE else "🔴"
    variant = str(trigger.get("variant") or "auto").strip().lower() or "auto"
    stamp = str(trigger.get("time") or "").strip()

    plan_rows = _plan_rows(trigger, payload)

    block: list[str] = []
    if plan_rows:
        block.append(TICKET_SEPARATOR)
        block.extend(_ticket_line(label, value) for label, value in plan_rows)
        block.append(TICKET_SEPARATOR)

    if style == "c3":
        literal_gate = _gate_literal_line(trigger, payload)
        if literal_gate:
            block.append(literal_gate)
            block.append(TICKET_SEPARATOR)
    else:
        gate_rows = _gate_rows(trigger, payload, style)
        if gate_rows:
            block.extend(_ticket_line(label, value) for label, value in gate_rows)
            block.append(TICKET_SEPARATOR)

    lines = [f"{emoji} <b>NIFTY {html.escape(side)} · TRIGGER</b>"]
    if block:
        lines.append("<pre>" + html.escape("\n".join(block), quote=False) + "</pre>")

    meta = []
    if stamp:
        meta.append(f"{stamp} IST")
    meta.append(_track_name(variant))
    lines.append(" · ".join(meta))
    if footer:
        lines.append("<i>Alert only — no auto-order.</i>")
    return "\n".join(lines)[: telegram.MAX_TEXT]


# ── Notification rules / state helpers ───────────────────────────────────


def _clock_parts(value, default: tuple[int, int]) -> tuple[int, int]:
    try:
        hour, minute = (int(part) for part in str(value).split(":")[:2])
    except (TypeError, ValueError):
        return default
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return default
    return hour, minute


def notification_window(settings: dict | None = None) -> dict:
    """Configured notification window as ``{"start": "HH:MM", "end": "HH:MM"}``."""
    settings = settings or load_settings()
    return {
        "start": str(settings.get("nifty_notify_window_start") or "09:20"),
        "end": str(settings.get("nifty_notify_window_end") or "15:05"),
    }


def is_within_window(now: datetime, settings: dict | None = None) -> bool:
    """True when ``now`` falls inside the configured notification window."""
    settings = settings or load_settings()
    window = notification_window(settings)
    start = _clock_parts(window["start"], (9, 20))
    end = _clock_parts(window["end"], (15, 5))
    try:
        current = now.astimezone(IST).time() if now.tzinfo else now.time()
    except Exception:  # noqa: BLE001
        return False
    return (start[0], start[1]) <= (current.hour, current.minute) <= (
        end[0],
        end[1],
    )


def is_paused(settings: dict | None = None, now: datetime | None = None) -> bool:
    """True when ``nifty_notify_paused_until`` is in the future."""
    settings = settings or load_settings()
    until = settings.get("nifty_notify_paused_until")
    if not until:
        return False
    try:
        paused_until = datetime.fromisoformat(str(until))
    except ValueError:
        return False
    now = now or ist_now()
    try:
        return paused_until > now
    except TypeError:
        return False


def _selected_tracks(settings: dict) -> set[str]:
    return {
        str(item or "").strip().lower()
        for item in (settings.get("nifty_level_tracks") or ["auto"])
        if str(item or "").strip()
    } or {"auto"}


def _selected_sides(settings: dict) -> set[str]:
    return {
        str(item or "").strip().lower()
        for item in (settings.get("nifty_notify_sides") or ["ce", "pe"])
        if str(item or "").strip()
    } or {"ce", "pe"}


def _selected_gates(settings: dict) -> set[str]:
    return {
        str(item or "").strip().lower()
        for item in (
            settings.get("nifty_notify_gate_outcomes")
            or ["pass", "block", "unknown"]
        )
        if str(item or "").strip()
    } or {"pass", "block", "unknown"}


def _notify_style(settings: dict) -> str:
    style = str(settings.get("nifty_notify_style") or "c1").strip().lower()
    return style if style in {"c1", "c2", "c3"} else "c1"


def _includes_footer(settings: dict) -> bool:
    return bool(settings.get("nifty_notify_include_footer"))


def _seen_entry(
    trigger: dict,
    now: datetime,
    status: str,
    reason: str | None = None,
) -> dict:
    entry = {
        "at": iso(now),
        "status": str(status),
        "price": trigger.get("price"),
        "side": trigger.get("side"),
        "variant": trigger.get("variant"),
        "gate": trigger.get("gate"),
        "time": trigger.get("time"),
    }
    if reason:
        entry["reason"] = str(reason)
    return entry


def _suppress_trigger(
    seen: dict,
    result: dict,
    trigger: dict,
    now: datetime,
    reason: str,
    *,
    persist: bool = True,
    records: list | None = None,
) -> None:
    """Count and (unless dry-run) persist a filtered trigger."""
    result["suppressed"][reason] = result["suppressed"].get(reason, 0) + 1
    if records is not None:
        records.append(
            {
                "side": trigger.get("side"),
                "variant": trigger.get("variant"),
                "time": trigger.get("time"),
                "gate": trigger.get("gate"),
                "price": trigger.get("price"),
                "reason": reason,
            }
        )
    if persist:
        seen[trigger_key(trigger)] = _seen_entry(
            trigger, now, "suppressed", reason
        )


def _filter_reason(trigger: dict, settings: dict) -> str | None:
    """Return the first rule that excludes this trigger, or None."""
    if str(trigger.get("variant") or "").lower() not in _selected_tracks(settings):
        return "track_filter"
    if str(trigger.get("side") or "").lower() not in _selected_sides(settings):
        return "side_filter"
    if str(trigger.get("gate") or "unknown").lower() not in _selected_gates(
        settings
    ):
        return "gate_filter"
    return None


def _entry_for_seen(key: str, value) -> dict:
    """Normalise one ``seen`` row, including state written by older builds."""
    entry = value if isinstance(value, dict) else {}
    parts = str(key).split("|")
    session = parts[0] if len(parts) >= 1 else ""
    variant = parts[1] if len(parts) >= 2 else ""
    side = parts[2] if len(parts) >= 3 else ""
    stamp = parts[3] if len(parts) >= 4 else ""
    return {
        "at": str(entry.get("at") or ""),
        "session": session,
        "status": str(entry.get("status") or "seen"),
        "reason": str(entry.get("reason") or "") or None,
        "side": str(entry.get("side") or side),
        "variant": str(entry.get("variant") or variant),
        "gate": str(entry.get("gate") or ""),
        "time": str(entry.get("time") or stamp),
        "price": _finite(entry.get("price")),
    }


def _session_activity(session_state: dict | None) -> dict:
    """Today's notification counts and recent seen/suppressed events."""
    session_state = session_state if isinstance(session_state, dict) else {}
    seen = session_state.get("seen") if isinstance(session_state.get("seen"), dict) else {}
    events: list[dict] = []
    counts = {
        "total": 0,
        "sent": 0,
        "seeded": 0,
        "stale": 0,
        "suppressed": {},
    }
    for key, value in seen.items():
        event = _entry_for_seen(key, value)
        counts["total"] += 1
        status = event["status"]
        if status in {"sent", "seeded", "stale"}:
            counts[status] += 1
        elif status == "suppressed":
            reason = event["reason"] or "unspecified"
            counts["suppressed"][reason] = (
                counts["suppressed"].get(reason, 0) + 1
            )
        events.append(event)
    events.sort(key=lambda item: item.get("at") or "")
    counts["suppressed_total"] = sum(counts["suppressed"].values())
    return {
        "counts": counts,
        "events": events[-30:][::-1],
        "last_check": session_state.get("last_check"),
        "last_sent": session_state.get("last_sent"),
    }


def _sent_count(session_state: dict | None) -> int:
    activity = _session_activity(session_state)
    return int(activity["counts"]["sent"])


def _status_value(settings: dict, activity: dict) -> dict:
    budget_max = int(settings.get("nifty_notify_max_per_day") or 0)
    used = int(activity["counts"]["sent"])
    return {
        "configured": telegram.telegram_status().get("configured", False),
        "enabled": bool(settings.get("nifty_telegram_enabled")),
        "interval_minutes": int(settings.get("nifty_notify_interval_minutes") or 1),
        "basis": _normalise_basis(settings.get("nifty_notify_basis")),
        "tracks": list(settings.get("nifty_level_tracks") or ["auto"]),
        "sides": list(_selected_sides(settings)),
        "gate_outcomes": list(_selected_gates(settings)),
        "duplicate_mode": str(
            settings.get("nifty_notify_duplicate_mode") or "prefer_curated"
        ),
        "style": _notify_style(settings),
        "include_footer": _includes_footer(settings),
        "window": notification_window(settings),
        "max_per_day": budget_max,
        "cooldown_minutes": int(
            settings.get("nifty_notify_cooldown_minutes") or 0
        ),
        "paused_until": settings.get("nifty_notify_paused_until"),
        "paused": is_paused(settings),
        "budget": {"used": used, "max": budget_max},
    }


def _last_sent_datetime(session_state: dict | None) -> datetime | None:
    if not isinstance(session_state, dict):
        return None
    parsed = _parse_stamp(session_state.get("last_sent"))
    if parsed is not None:
        return parsed
    # Older / hand-edited stores may only have the seen rows.
    activity = _session_activity(session_state)
    for event in activity["events"]:
        if event.get("status") == "sent":
            candidate = _parse_stamp(event.get("at"))
            if candidate is not None:
                return candidate
    return None


# ── Check / notify ────────────────────────────────────────────────────────


def check(
    *,
    now: datetime | None = None,
    payload: dict | None = None,
    send=None,
    transport=None,
    force: bool = False,
    dry_run: bool = False,
) -> dict:
    """Find new CE/PE triggers, apply notification rules and send messages.

    ``payload``/``send`` are injection points for tests. ``dry_run`` evaluates
    the rules and returns ``would_send`` without sending or writing state.

    Never raises; returns a small JSON-safe summary.
    """
    now = now or ist_now()
    settings = load_settings()
    basis = _normalise_basis(settings.get("nifty_notify_basis"))
    result = {
        "ok": True,
        "checked_at": iso(now),
        "basis": basis,
        "dry_run": bool(dry_run),
        "triggers": 0,
        "sent": 0,
        "seeded": 0,
        "stale": 0,
        "suppressed": {},
        "would_send": [],
        "suppressed_events": [],
        "skipped": "",
        "error": None,
        "paused": is_paused(settings, now),
        "window": notification_window(settings),
    }

    if not dry_run:
        if not settings.get("nifty_telegram_enabled"):
            result["skipped"] = "disabled"
            return result
        if not telegram.telegram_status().get("configured"):
            result["skipped"] = "not_configured"
            return result
        if result["paused"] and not force:
            result["skipped"] = "paused"
            return result
        if not force and not is_within_window(now, settings):
            result["skipped"] = "window_closed"
            return result

    if not _CHECK_LOCK.acquire(blocking=False):
        result["skipped"] = "busy"
        return result
    try:
        tracks = list(settings.get("nifty_level_tracks") or ["auto"])
        if payload is None:
            try:
                from services import nifty_desk

                payload = nifty_desk.live_payload(
                    force=bool(force),
                    trigger_basis=basis,
                    tracks=tracks,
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

        session = _session_date(payload, now)
        try:
            state = _load_state()
        except StateReadError as exc:
            _LOG.warning("Telegram de-dupe state unreadable: %s", exc)
            raise
        sessions = state.setdefault("sessions", {})
        session_state = sessions.get(session)
        created = not isinstance(session_state, dict)
        if created:
            session_state = {
                "seen": {},
                "last_check": None,
                "last_sent": None,
                "awaiting_first_trigger": True,
            }
            sessions[session] = session_state
        first_run = created or bool(session_state.get("awaiting_first_trigger"))
        seen = session_state.setdefault("seen", {})
        if not isinstance(seen, dict):
            seen = {}
            session_state["seen"] = seen

        sender = send or telegram.send_message
        records = result["suppressed_events"]
        candidates: list[dict] = []

        for trigger in triggers:
            key = trigger_key(trigger)
            if key in seen or _legacy_trigger_key(trigger) in seen:
                continue
            confirmed_at = datetime.fromisoformat(trigger["event_at"]) + timedelta(
                minutes=5
            )
            age_minutes = (now - confirmed_at).total_seconds() / 60.0
            if first_run and age_minutes > FIRST_RUN_GRACE_MINUTES:
                result["seeded"] += 1
                if dry_run:
                    records.append(
                        {**_event_record(trigger), "status": "seeded", "reason": "seeded"}
                    )
                else:
                    seen[key] = _seen_entry(trigger, now, "seeded")
                continue
            if age_minutes > STALE_TRIGGER_MINUTES:
                result["stale"] += 1
                if dry_run:
                    records.append(
                        {**_event_record(trigger), "status": "stale", "reason": "stale"}
                    )
                else:
                    seen[key] = _seen_entry(trigger, now, "stale")
                continue

            reason = _filter_reason(trigger, settings)
            if reason:
                _suppress_trigger(
                    seen,
                    result,
                    trigger,
                    now,
                    reason,
                    persist=not dry_run,
                    records=records if dry_run else None,
                )
                continue
            candidates.append(trigger)

        # Same-bar Auto + Curated duplicate policy (only among eligible rows).
        mode = str(
            settings.get("nifty_notify_duplicate_mode") or "prefer_curated"
        ).lower()
        if mode in {"prefer_curated", "prefer_auto"} and candidates:
            preferred = "curated" if mode == "prefer_curated" else "auto"
            eligible_groups: dict[tuple, set[str]] = {}
            for candidate in candidates:
                group_key = (candidate.get("side"), candidate.get("time"))
                eligible_groups.setdefault(group_key, set()).add(
                    str(candidate.get("variant") or "")
                )
            kept: list[dict] = []
            reason = f"duplicate_prefer_{preferred}"
            for candidate in candidates:
                group_key = (candidate.get("side"), candidate.get("time"))
                group = eligible_groups.get(group_key, set())
                if candidate.get("variant") != preferred and preferred in group:
                    _suppress_trigger(
                        seen,
                        result,
                        candidate,
                        now,
                        reason,
                        persist=not dry_run,
                        records=records if dry_run else None,
                    )
                    continue
                kept.append(candidate)
            candidates = kept

        sent_today = _sent_count(session_state)
        max_per_day = int(settings.get("nifty_notify_max_per_day") or 0)
        cooldown_minutes = int(
            settings.get("nifty_notify_cooldown_minutes") or 0
        )
        current_sent = sent_today
        current_last = _last_sent_datetime(session_state)
        style = _notify_style(settings)
        include_footer = _includes_footer(settings)

        for trigger in candidates:
            key = trigger_key(trigger)
            reason = None
            if max_per_day > 0 and current_sent >= max_per_day:
                reason = "daily_cap"
            elif cooldown_minutes > 0 and current_last is not None:
                try:
                    gap = (now - current_last).total_seconds() / 60.0
                except TypeError:
                    gap = cooldown_minutes
                if gap < cooldown_minutes:
                    reason = "cooldown"
            if reason:
                _suppress_trigger(
                    seen,
                    result,
                    trigger,
                    now,
                    reason,
                    persist=not dry_run,
                    records=records if dry_run else None,
                )
                continue

            text = format_trigger(
                trigger, payload, style=style, footer=include_footer
            )
            if dry_run:
                result["would_send"].append(
                    {
                        **_event_record(trigger),
                        "status": "would_send",
                        "text": text,
                    }
                )
                current_sent += 1
                current_last = now
                continue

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
                seen[key] = _seen_entry(trigger, now, "sent")
                session_state["last_sent"] = iso(now)
                result["sent"] += 1
                current_sent += 1
                current_last = now
            else:
                result["ok"] = False
                result["error"] = str(
                    outcome.get("error") or "Telegram send failed"
                )

        if dry_run:
            result["budget"] = {"used": current_sent, "max": max_per_day}
            return result

        previous = _parse_stamp(session_state.get("last_check"))
        if triggers:
            session_state.pop("awaiting_first_trigger", None)
        session_state["last_check"] = iso(now)
        try:
            elapsed = (
                (now - previous).total_seconds() if previous is not None else None
            )
        except TypeError:  # naive stamp from a hand-edited state file
            elapsed = None
        write_due = elapsed is None or not 0 <= elapsed < MIN_STATE_WRITE_SECONDS
        if created or triggers or write_due:
            _prune(state)
            if not _save_state(state):
                result["ok"] = False
                result["error"] = (
                    result["error"] or "Could not save notification state."
                )
        return result
    except Exception as exc:  # noqa: BLE001 - a background tick must never crash
        result.update(ok=False, error=f"{type(exc).__name__}: {exc}")
        return result
    finally:
        _CHECK_LOCK.release()


def _event_record(trigger: dict) -> dict:
    """Small JSON-safe trigger summary for dry-run / activity responses."""
    return {
        "side": trigger.get("side"),
        "variant": trigger.get("variant"),
        "time": trigger.get("time"),
        "gate": trigger.get("gate"),
        "price": trigger.get("price"),
    }


def status() -> dict:
    """Notifier state for the API/UI (no secrets)."""
    try:
        settings = load_settings()
        state = _load_state()
        sessions = state.get("sessions") or {}
        session_key = max(sessions) if sessions else None
        session_state = sessions.get(session_key) if session_key else None
        activity = _session_activity(session_state)
        payload = _status_value(settings, activity)
        payload.update(
            {
                "last_check": activity.get("last_check"),
                "last_sent": activity.get("last_sent"),
                "session": session_key,
                "seen": activity["counts"]["total"],
                "today": activity["counts"],
                "events": activity["events"],
            }
        )
        return payload
    except Exception:  # noqa: BLE001 - status is decorative
        return {
            "configured": False,
            "enabled": False,
            "interval_minutes": 1,
            "basis": "intrabar",
            "tracks": ["auto"],
            "sides": ["ce", "pe"],
            "gate_outcomes": ["pass", "block", "unknown"],
            "duplicate_mode": "prefer_curated",
            "style": "c1",
            "include_footer": False,
            "window": {"start": "09:20", "end": "15:05"},
            "max_per_day": 0,
            "cooldown_minutes": 0,
            "paused_until": None,
            "paused": False,
            "budget": {"used": 0, "max": 0},
            "last_check": None,
            "last_sent": None,
            "session": None,
            "seen": 0,
            "today": {
                "total": 0,
                "sent": 0,
                "seeded": 0,
                "stale": 0,
                "suppressed": {},
                "suppressed_total": 0,
            },
            "events": [],
        }


__all__ = [
    "FIRST_RUN_GRACE_MINUTES",
    "STALE_TRIGGER_MINUTES",
    "STATE_FILE",
    "TRACK_LABELS",
    "check",
    "extract_triggers",
    "format_trigger",
    "is_paused",
    "is_within_window",
    "notification_window",
    "status",
    "trigger_key",
]
