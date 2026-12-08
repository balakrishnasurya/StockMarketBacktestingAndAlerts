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
# Armed-setup alerts are only useful while the trigger is still in front of us.
EARLY_STALE_MINUTES = 15
EARLY_KEY_PREFIX = "early|"
# Intrabar preview alerts (still-forming 5-minute bar). A live reclaim alert is
# only useful while that bar is young; an armed alert is suppressed when price
# has already drifted too far from the trigger to be actionable.
RECLAIM_KEY_PREFIX = "reclaim|"
EARLY_MAX_TRIGGER_DISTANCE = 30.0
RECLAIM_STALE_MINUTES = 6
# Two consecutive live polls can move the OI diff by noise; a forming-bar early
# alert tolerates a small give-back versus the breakout snapshot instead of
# requiring strict improvement (the closed-bar alert keeps the strict rule).
EARLY_FORMING_OI_SLACK = 1.0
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


# ── Intrabar preview helpers ─────────────────────────────────────────────


def _preview(payload: dict) -> dict:
    """The desk's forming-bar preview block, or ``{}`` when unavailable."""
    preview = payload.get("preview") if isinstance(payload, dict) else None
    if not isinstance(preview, dict) or not preview.get("ok"):
        return {}
    return preview


def _preview_items(payload: dict) -> list[dict]:
    items = _preview(payload).get("items") or []
    return [item for item in items if isinstance(item, dict)]


def _preview_forming(payload: dict) -> dict:
    forming = _preview(payload).get("forming")
    return forming if isinstance(forming, dict) else {}


def _preview_engine(payload: dict) -> dict:
    engine = _preview(payload).get("engine")
    return engine if isinstance(engine, dict) else {}


def _preview_phase2_raw(payload: dict, variant: str, side: str) -> dict:
    tracks = _preview(payload).get("tracks") or {}
    track = tracks.get(variant) if isinstance(tracks, dict) else None
    raw = track.get("phase2_raw") if isinstance(track, dict) else None
    side_raw = raw.get(str(side or "").lower()) if isinstance(raw, dict) else None
    return side_raw if isinstance(side_raw, dict) else {}


def _preview_observed_stamp(item: dict) -> str:
    """``HH:MM`` of a preview item's capture time (falls back to '')."""
    parsed = _parse_stamp(item.get("observed_at"))
    return parsed.strftime("%H:%M") if parsed is not None else ""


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
    """Return the CE/PE trigger events in a live-desk payload (newest last).

    When the desk supplies an intrabar preview, a trigger that only exists on
    the still-forming 5-minute bar is included with ``forming=True`` so the
    alert can go out at the wick instead of after the bar close. Its de-dupe
    key is unchanged (bar time), so the later closed-bar trigger can never
    re-send the same alert.
    """
    if not isinstance(payload, dict) or not payload.get("ok"):
        return []
    now = now or ist_now()
    session = _session_date(payload, now)
    traces = payload.get("traces") or {}
    trace_items = traces.get("items") if isinstance(traces, dict) else []
    if not isinstance(trace_items, list):
        trace_items = []
    preview_items = _preview_items(payload)
    forming_items = [
        item for item in preview_items if str(item.get("forming") or "") == "trigger"
    ]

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
                "forming": False,
            }
        )

    for item in forming_items:
        side = str(item.get("side") or "").strip().upper()
        if side not in SIDES:
            continue
        variant = str(item.get("variant") or "auto").strip().lower() or "auto"
        phase2 = item.get("phase2") or {}
        trigger = phase2.get("trigger") if isinstance(phase2, dict) else None
        if not isinstance(trigger, dict):
            continue
        stamp = str(trigger.get("time") or "").strip()
        if not stamp:
            continue
        breakout = phase2.get("breakout") if isinstance(phase2, dict) else None
        level = _finite((breakout or {}).get("level"))
        if level is None:
            phase1 = item.get("phase1") or {}
            level = _finite(phase1.get("level"))
        triggers.append(
            {
                "side": side,
                "variant": variant,
                "time": stamp,
                "session": session,
                "price": _finite(trigger.get("entry")),
                "level": level,
                "gate": _gate_outcome(item),
                "event_at": _event_datetime(session, stamp, now).isoformat(),
                "trace": item,
                "forming": True,
                "observed_at": str(item.get("observed_at") or ""),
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
# Telegram messages cannot carry custom fonts or text colours; emoji is the only
# colour channel there is, so gate states are badged instead of coloured.
GATE_BADGES = {"PASS": "🟢", "BLOCK": "🔴"}
# Telegram paints a ``<pre>`` block with its own header bar and a "copy" button,
# which a bot cannot switch off. Inline ``<code>`` keeps the monospace columns
# without that chrome, so the ticket body ships one ``<code>`` line at a time.
# Set to "pre" to go back to a single code block (copy button included).
TICKET_BLOCK_MODE = "code"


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


def _gate_badge(name: str) -> str:
    """🟢/🔴 for one gate state — the only colour a Telegram message has."""
    return GATE_BADGES.get(str(name or "").strip().upper(), "⚪")


def _ticket_block(block: list[str]) -> str:
    """HTML for one aligned ticket body (levels, OI and gate rows).

    ``<pre>`` holds the columns but Telegram adds a code-block header with a
    copy button to it; inline ``<code>`` keeps the same monospace columns
    without the header. ``TICKET_BLOCK_MODE`` chooses between the two.
    """
    rows = [html.escape(row, quote=False) for row in block]
    if str(TICKET_BLOCK_MODE).strip().lower() == "pre":
        return "<pre>" + "\n".join(rows) + "</pre>"
    return "\n".join(f"<code>{row}</code>" for row in rows)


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

    The plan and gate blocks are written in monospace rows (``TICKET_BLOCK_MODE``)
    so the columns stay aligned in Telegram without a code-block copy header.
    The header, footer and optional disclaimer stay normal HTML text.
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
        lines.append(_ticket_block(block))

    meta = []
    if stamp:
        meta.append(f"{stamp} IST")
    if trigger.get("forming"):
        # The wick-trigger fired while the bar is still open; say so instead of
        # passing the bar time off as a confirmed close.
        meta.append("live bar")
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
    kind: str = "trigger",
) -> dict:
    entry = {
        "at": iso(now),
        "kind": str(kind),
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
    if parts and parts[0] == "early":
        session = parts[1] if len(parts) >= 2 else ""
        variant = parts[2] if len(parts) >= 3 else ""
        side = parts[3] if len(parts) >= 4 else ""
        stamp = parts[4] if len(parts) >= 5 else ""
        default_kind = "early"
    elif parts and parts[0] == "reclaim":
        session = parts[1] if len(parts) >= 2 else ""
        variant = parts[2] if len(parts) >= 3 else ""
        side = parts[3] if len(parts) >= 4 else ""
        stamp = parts[4] if len(parts) >= 5 else ""
        default_kind = "reclaim"
    else:
        session = parts[0] if len(parts) >= 1 else ""
        variant = parts[1] if len(parts) >= 2 else ""
        side = parts[2] if len(parts) >= 3 else ""
        stamp = parts[3] if len(parts) >= 4 else ""
        default_kind = "trigger"
    return {
        "at": str(entry.get("at") or ""),
        "kind": str(entry.get("kind") or default_kind),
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
        "trigger_sent": 0,
        "early_total": 0,
        "early_sent": 0,
        "early_suppressed": {},
        "reclaim_total": 0,
        "reclaim_sent": 0,
        "reclaim_suppressed": {},
    }
    for key, value in seen.items():
        event = _entry_for_seen(key, value)
        counts["total"] += 1
        status = event["status"]
        is_early = event.get("kind") == "early"
        is_reclaim = event.get("kind") == "reclaim"
        if is_early:
            counts["early_total"] += 1
            if status == "sent":
                counts["early_sent"] += 1
        elif is_reclaim:
            counts["reclaim_total"] += 1
            if status == "sent":
                counts["reclaim_sent"] += 1
        elif status == "sent":
            counts["trigger_sent"] += 1
        if status in {"sent", "seeded", "stale"}:
            counts[status] += 1
        elif status == "suppressed":
            reason = event["reason"] or "unspecified"
            counts["suppressed"][reason] = (
                counts["suppressed"].get(reason, 0) + 1
            )
            if is_early:
                counts["early_suppressed"][reason] = (
                    counts["early_suppressed"].get(reason, 0) + 1
                )
            elif is_reclaim:
                counts["reclaim_suppressed"][reason] = (
                    counts["reclaim_suppressed"].get(reason, 0) + 1
                )
        events.append(event)
    events.sort(key=lambda item: item.get("at") or "")
    counts["suppressed_total"] = sum(counts["suppressed"].values())
    counts["early_suppressed_total"] = sum(counts["early_suppressed"].values())
    counts["reclaim_suppressed_total"] = sum(
        counts["reclaim_suppressed"].values()
    )
    sent_stamps = [
        stamp
        for stamp in (
            _parse_stamp(session_state.get("last_sent")),
            _parse_stamp(session_state.get("last_early_sent")),
            _parse_stamp(session_state.get("last_reclaim_sent")),
        )
        if stamp is not None
    ]
    last_sent = iso(max(sent_stamps)) if sent_stamps else session_state.get("last_sent")
    return {
        "counts": counts,
        "events": events[-30:][::-1],
        "last_check": session_state.get("last_check"),
        "last_sent": last_sent,
    }


def _sent_count(session_state: dict | None) -> int:
    """Trigger sends only — early alerts must not consume the trigger budget."""
    activity = _session_activity(session_state)
    return int(activity["counts"].get("trigger_sent", 0))


def _status_value(settings: dict, activity: dict) -> dict:
    budget_max = int(settings.get("nifty_notify_max_per_day") or 0)
    used = int(activity["counts"].get("trigger_sent", 0))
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
        "early_enabled": bool(settings.get("nifty_notify_early_enabled", True)),
        "live_enabled": bool(settings.get("nifty_notify_live_enabled", True)),
        "reclaim_enabled": bool(
            settings.get("nifty_notify_reclaim_enabled", True)
        ),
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


# ── Early setup (armed) alerts ───────────────────────────────────────────


def _oi_lakh(value) -> str | None:
    number = _finite(value)
    return None if number is None else f"{number:,.2f}L"


def _snapshot_note(observed_at, event_time) -> str:
    """Mark a late OI capture instead of pretending it was the event-time read."""
    try:
        observed = datetime.strptime(str(observed_at or ""), "%H:%M")
        event = datetime.strptime(str(event_time or ""), "%H:%M")
    except ValueError:
        return ""
    if (observed - event).total_seconds() > 5 * 60:
        return f" · first seen {observed.strftime('%H:%M')}"
    return ""


def _bar_close_label(bar_start) -> str | None:
    """``HH:MM`` five minutes after a 5-minute bar's start label."""
    try:
        start = datetime.strptime(str(bar_start or ""), "%H:%M")
    except ValueError:
        return None
    return (start + timedelta(minutes=5)).strftime("%H:%M")


def _early_key(setup: dict) -> str:
    return (
        f"{EARLY_KEY_PREFIX}{setup.get('session')}|{setup.get('variant')}|"
        f"{setup.get('side')}|{setup.get('trace_id')}"
    )


def _early_filter_reason(setup: dict, settings: dict) -> str | None:
    if str(setup.get("variant") or "").lower() not in _selected_tracks(settings):
        return "track_filter"
    if str(setup.get("side") or "").lower() not in _selected_sides(settings):
        return "side_filter"
    return None


def _gate_fallback(payload: dict, setup: dict) -> dict | None:
    """Current gate for an armed setup when the trace snapshot is missing."""
    tracks = payload.get("tracks") or {}
    track = tracks.get(setup.get("variant")) if isinstance(tracks, dict) else None
    phases = (track or {}).get("phases") if isinstance(track, dict) else None
    phase3 = (phases or {}).get("phase3") if isinstance(phases, dict) else None
    gate = (phase3 or {}).get(str(setup.get("side") or "").lower())
    return gate if isinstance(gate, dict) else None


def extract_early_setups(
    payload: dict, now: datetime | None = None
) -> list[dict]:
    """Pending armed setups whose OI gate has improved in the trade direction.

    Improvement means both the breakout snapshot and the armed/current snapshot
    have a numeric OI diff, the armed diff is larger than the breakout diff, and
    the armed diff is positive for that side. A gate may still be BLOCK — this
    is deliberately an early warning, not a pass filter.

    Armed setups that only exist on the still-forming 5-minute bar (intrabar
    preview) are returned with ``forming=True``; they are explicitly
    unconfirmed and tolerate a small OI give-back instead of demanding strict
    improvement, because both snapshots then come from consecutive live polls.
    """
    if not isinstance(payload, dict) or not payload.get("ok"):
        return []
    now = now or ist_now()
    session = _session_date(payload, now)
    traces = payload.get("traces") or {}
    items = traces.get("items") if isinstance(traces, dict) else []
    if not isinstance(items, list):
        items = []
    spot = _finite((payload.get("ticker") or {}).get("spot"))
    engine = _preview_engine(payload)
    inval_buf = _finite(engine.get("inval_buf"))

    sources: list[tuple[dict, bool]] = [
        (item, False) for item in items if isinstance(item, dict)
    ]
    sources.extend(
        (item, True)
        for item in _preview_items(payload)
        if str(item.get("forming") or "") == "armed"
    )

    setups: list[dict] = []
    seen_setups: set[tuple] = set()
    for item, forming in sources:
        item_date = str(item.get("date") or session)
        if item_date != session:
            continue
        side = str(item.get("side") or "").strip().upper()
        if side not in SIDES:
            continue
        phase2 = item.get("phase2") or {}
        if not isinstance(phase2, dict):
            continue
        armed = phase2.get("armed")
        breakout = phase2.get("breakout")
        if not isinstance(armed, dict) or not isinstance(breakout, dict):
            continue
        if phase2.get("trigger") is not None or phase2.get("end") is not None:
            continue
        outcome = str(phase2.get("outcome") or "pending").strip().lower()
        if outcome not in {"", "pending"}:
            continue

        armed_time = str(armed.get("time") or "").strip()
        if not armed_time:
            continue
        variant = str(item.get("variant") or "auto").strip().lower() or "auto"
        trace_id = str(item.get("id") or "")
        dedupe = (variant, side, trace_id or armed_time)
        if dedupe in seen_setups:
            continue
        seen_setups.add(dedupe)
        trigger_level = _finite(armed.get("trigger_level")) or _finite(
            phase2.get("trigger_level")
        )
        setup = {
            "kind": "early",
            "trace_id": trace_id,
            "session": session,
            "variant": variant,
            "side": side,
            "breakout_time": str(breakout.get("time") or ""),
            "armed_time": armed_time,
            "breakout_level": _finite(breakout.get("level")),
            "pullback": _finite(armed.get("pullback")),
            "trigger_level": trigger_level,
            "gate_breakout": item.get("phase3_breakout")
            if isinstance(item.get("phase3_breakout"), dict)
            else None,
            "gate_armed": item.get("phase3_armed")
            if isinstance(item.get("phase3_armed"), dict)
            else None,
            "forming": bool(forming),
            "forming_of": str(item.get("forming_of") or ""),
            "observed_at": str(item.get("observed_at") or ""),
            "spot": spot,
            "spot_distance": (
                abs(trigger_level - spot)
                if trigger_level is not None and spot is not None
                else None
            ),
            "invalidation": None,
        }
        if forming:
            raw = _preview_phase2_raw(payload, variant, side)
            if inval_buf is not None:
                if side == CE and _finite(raw.get("pb_low")) is not None:
                    setup["invalidation"] = _finite(raw.get("pb_low")) - inval_buf
                elif side == PE and _finite(raw.get("pb_high")) is not None:
                    setup["invalidation"] = _finite(raw.get("pb_high")) + inval_buf
            setup["event_at"] = now.isoformat()
        else:
            setup["event_at"] = _event_datetime(session, armed_time, now).isoformat()
        if setup["gate_armed"] is None:
            setup["gate_armed"] = _gate_fallback(payload, setup)
        breakout_gate = setup["gate_breakout"]
        armed_gate = setup["gate_armed"]
        if not isinstance(breakout_gate, dict) or not isinstance(armed_gate, dict):
            continue
        breakout_diff = _finite(breakout_gate.get("diff"))
        armed_diff = _finite(armed_gate.get("diff"))
        if forming:
            if armed_diff is None or armed_diff <= 0:
                continue
            if (
                breakout_diff is not None
                and armed_diff < breakout_diff - EARLY_FORMING_OI_SLACK
            ):
                continue
        else:
            if breakout_diff is None or armed_diff is None:
                continue
            if not (armed_diff > breakout_diff and armed_diff > 0):
                continue

        setup["diff_breakout"] = breakout_diff
        setup["diff_armed"] = armed_diff
        setup["diff_delta"] = (
            None if breakout_diff is None else armed_diff - breakout_diff
        )
        setup["gate"] = str(armed_gate.get("gate") or "").upper()
        setups.append(setup)
    return setups


def format_early_setup(
    setup: dict,
    payload: dict | None = None,
    *,
    footer: bool = False,
) -> str:
    """Extended armed-setup ticket: candle-timed levels, OI with strike, spot."""
    payload = payload or {}
    side = str(setup.get("side") or "").upper()
    emoji = "🟡"
    variant = str(setup.get("variant") or "auto").strip().lower() or "auto"
    breakout_level = _finite(setup.get("breakout_level"))
    pullback = _finite(setup.get("pullback"))
    trigger = _finite(setup.get("trigger_level"))
    armed_time = str(setup.get("armed_time") or "").strip()
    direction = "↑" if side == CE else "↓"

    breakout_time = str(setup.get("breakout_time") or "").strip()
    # The trigger cannot confirm before the candle after the armed bar closes;
    # that candle is the one the trader should be watching.
    trigger_time = _bar_close_label(armed_time)

    breakout_gate = setup.get("gate_breakout") or {}
    armed_gate = setup.get("gate_armed") or {}
    breakout_diff = _finite(setup.get("diff_breakout"))
    armed_diff = _finite(setup.get("diff_armed"))
    delta = _finite(setup.get("diff_delta"))
    threshold = _finite(
        breakout_gate.get("threshold") or armed_gate.get("threshold")
    )
    breakout_name = str(breakout_gate.get("gate") or "").upper()
    armed_name = str(armed_gate.get("gate") or "").upper()

    def oi_depth(gate: dict) -> str | None:
        """Put/Call OI in lakhs, plus the strike both legs were read at."""
        put_text = _oi_lakh(gate.get("put_oi"))
        call_text = _oi_lakh(gate.get("call_oi"))
        if not (put_text or call_text):
            return None
        line = "  Put " + (put_text or "—") + " · Call " + (call_text or "—")
        strike = _finite(gate.get("strike"))
        if strike is not None:
            line += f" · Strike {strike:,.0f}"
        return line

    def level_row(stamp: str, level: float, suffix: str = "") -> str:
        """``14:05 · 25,648.00`` — candle time first, then the exact level."""
        when = f"{stamp:<5}" if stamp else f"{'—':<5}"
        row = f"{when} · {level:,.2f}"
        return f"{row} {suffix}".rstrip()

    def oi_line(label: str, value: str) -> str:
        # OI labels are longer than the 8-character level column; align them in
        # their own 14-character column so both reads line up.
        return f"{label:<14} {value}"

    # The ticket keeps the aligned monospace block (it is what makes the numbers
    # scan), but every row now carries the candle time and the OI strike.
    block: list[str] = []
    level_rows: list[str] = []
    if breakout_level is not None:
        level_rows.append(_ticket_line("Breakout", level_row(breakout_time, breakout_level)))
    if pullback is not None:
        level_rows.append(_ticket_line("Pullback", level_row(armed_time, pullback)))
    if trigger is not None:
        level_rows.append(
            _ticket_line("Trigger", level_row(trigger_time or "", trigger, direction))
        )
    if level_rows:
        block.append(TICKET_SEPARATOR)
        block.extend(level_rows)
        block.append(TICKET_SEPARATOR)

    oi_rows: list[str] = []
    if breakout_diff is not None:
        # Gate names are padded to the 5-character column so "diff" and the
        # threshold/delta columns line up between BLOCK and PASS.
        value = f"{breakout_name or '?':<5} · diff {breakout_diff:,.2f}L"
        if threshold is not None:
            value += f"  (min {threshold:,.2f}L)"
        value += _snapshot_note(
            breakout_gate.get("observed_at"), setup.get("breakout_time")
        )
        oi_rows.append(oi_line("OI @ breakout", f"{value}  {_gate_badge(breakout_name)}"))
        depth = oi_depth(breakout_gate)
        if depth:
            oi_rows.append(depth)
    if armed_diff is not None:
        value = f"{armed_name or '?':<5} · diff {armed_diff:,.2f}L"
        if delta is not None:
            value += f"  ({delta:+,.2f}L)"
        value += _snapshot_note(
            armed_gate.get("observed_at"), setup.get("armed_time")
        )
        oi_rows.append(oi_line("OI now", f"{value}  {_gate_badge(armed_name)}"))
        depth = oi_depth(armed_gate)
        if depth:
            oi_rows.append(depth)
    if breakout_name or armed_name:
        transition = f"{breakout_name or '?'} → {armed_name or '?'}"
        if delta is not None and delta > 0:
            transition += " · improving"
        oi_rows.append(oi_line("Gate", f"{transition}  {_gate_badge(armed_name)}"))
    if oi_rows:
        block.extend(oi_rows)
        block.append(TICKET_SEPARATOR)

    lines = [f"{emoji} <b>NIFTY {html.escape(side)} · ARMED</b>"]
    if block:
        lines.append(_ticket_block(block))

    ticker = payload.get("ticker") or {}
    spot = _finite(ticker.get("spot"))
    if spot is not None and trigger is not None:
        distance = abs(trigger - spot)
        lines.append(
            f"Spot {spot:,.2f} · {distance:,.1f} pts from trigger"
        )
    meta = []
    if setup.get("forming"):
        # The armed state exists only on the still-forming bar: show when it
        # was observed and which bar is still open, never a fake close time.
        observed = _preview_observed_stamp(setup)
        if observed:
            meta.append(f"{observed} IST")
        close_label = _bar_close_label(armed_time)
        meta.append(
            f"live {armed_time}–{close_label} bar"
            if armed_time and close_label
            else "live bar"
        )
    else:
        confirmed = _bar_close_label(armed_time)
        if confirmed:
            # The armed event is only known when the bar closes; showing the
            # bar start alone made the message look several minutes late.
            meta.append(f"{confirmed} IST")
            meta.append(f"{armed_time}–{confirmed} bar")
        elif armed_time:
            meta.append(f"{armed_time} IST")
    meta.append(_track_name(variant))
    meta.append("waiting for trigger")
    lines.append(" · ".join(meta))
    if footer:
        lines.append("<i>Alert only — no auto-order.</i>")
    return "\n".join(lines)[: telegram.MAX_TEXT]


def _early_geometry_reason(setup: dict) -> str | None:
    """Filter armed alerts whose price is no longer actionable.

    Without this, a late tick can announce an ARMED setup whose spot is already
    dozens of points away from the trigger (the 2026-12-03 CE alert armed at
    25,655.75 was sent with spot 25,607 — useless by the time it arrived).
    """
    side = str(setup.get("side") or "").upper()
    spot = _finite(setup.get("spot"))
    trigger = _finite(setup.get("trigger_level"))
    if spot is None or trigger is None:
        return None
    distance = abs(trigger - spot)
    setup["spot_distance"] = distance
    if distance > EARLY_MAX_TRIGGER_DISTANCE:
        return "far_from_trigger"
    invalidation = _finite(setup.get("invalidation"))
    if invalidation is not None:
        if (side == CE and spot <= invalidation) or (
            side == PE and spot >= invalidation
        ):
            return "invalidated"
    if (side == CE and spot > trigger) or (side == PE and spot < trigger):
        # The trigger already traded; the trigger alert owns this setup.
        return "triggered"
    return None


# ── Intrabar level-reclaim alerts ────────────────────────────────────────


def _reclaim_key(setup: dict) -> str:
    return (
        f"{RECLAIM_KEY_PREFIX}{setup.get('session')}|{setup.get('variant')}|"
        f"{setup.get('side')}|{setup.get('bar_time')}|{setup.get('level')}"
    )


def extract_reclaim_setups(
    payload: dict, now: datetime | None = None
) -> list[dict]:
    """Level reclaims / breakdowns visible on the still-forming 5-minute bar.

    This is the intrabar version of the engine's Phase-2 ``breakout`` event: it
    fires as soon as the forming bar closes beyond a Phase-1 level, i.e. while
    the bar is still open. It is a watch alert (no entry plan); the later ARMED
    and TRIGGER tickets carry the trade levels.
    """
    if not isinstance(payload, dict) or not payload.get("ok"):
        return []
    now = now or ist_now()
    preview = _preview(payload)
    if not preview:
        return []
    forming = _preview_forming(payload)
    session = str(preview.get("session_date") or _session_date(payload, now))
    spot = _finite((payload.get("ticker") or {}).get("spot"))
    engine = _preview_engine(payload)
    brk_buf = _finite(engine.get("brk_buf"))
    if brk_buf is None:
        brk_buf = 3.0
    max_break_dist = _finite(engine.get("max_break_dist"))
    if max_break_dist is None:
        max_break_dist = 80.0
    inval_buf = _finite(engine.get("inval_buf"))
    if inval_buf is None:
        inval_buf = 5.0
    forming_open = _finite(forming.get("open"))
    setups: list[dict] = []
    for item in _preview_items(payload):
        if str(item.get("forming") or "") != "breakout":
            continue
        side = str(item.get("side") or "").strip().upper()
        if side not in SIDES:
            continue
        phase2 = item.get("phase2") or {}
        breakout = phase2.get("breakout") if isinstance(phase2, dict) else None
        if not isinstance(breakout, dict):
            continue
        level = _finite(breakout.get("level"))
        bar_time = str(breakout.get("time") or "").strip()
        if level is None or not bar_time or spot is None:
            continue
        # Only alert while price is still on the reclaimed side, inside the
        # engine's own breakout distance band, and not already invalidated.
        if side == CE:
            if spot < level or spot - level > float(max_break_dist or 80.0):
                continue
            if forming_open is not None and brk_buf is not None and forming_open > level + brk_buf:
                continue
            if inval_buf is not None and spot <= level - inval_buf:
                continue
        else:
            if spot > level or level - spot > float(max_break_dist or 80.0):
                continue
            if forming_open is not None and brk_buf is not None and forming_open < level - brk_buf:
                continue
            if inval_buf is not None and spot >= level + inval_buf:
                continue
        gate = item.get("phase3_breakout")
        gate = gate if isinstance(gate, dict) else {}
        observed = str(item.get("observed_at") or forming.get("observed_at") or "")
        setups.append(
            {
                "kind": "reclaim",
                "trace_id": str(item.get("id") or ""),
                "session": session,
                "variant": str(item.get("variant") or "auto").strip().lower()
                or "auto",
                "side": side,
                "level": level,
                "spot": spot,
                "bar_time": bar_time,
                "breakout_time": bar_time,
                "distance": abs(spot - level),
                "gate": str(gate.get("gate") or "").upper(),
                "gate_data": gate,
                "gate_diff": _finite(gate.get("diff")),
                "forming": True,
                "observed_at": observed,
                "event_at": now.isoformat(),
                "price": spot,
                "time": bar_time,
            }
        )
    return setups


def format_reclaim(
    setup: dict,
    payload: dict | None = None,
    *,
    footer: bool = False,
) -> str:
    """Compact "level reclaimed" watch ticket for an intrabar breakout."""
    payload = payload or {}
    side = str(setup.get("side") or "").upper()
    variant = str(setup.get("variant") or "auto").strip().lower() or "auto"
    level = _finite(setup.get("level"))
    spot = _finite(setup.get("spot"))
    bar_time = str(setup.get("bar_time") or "").strip()
    gate = setup.get("gate_data") or {}
    gate_name = str(gate.get("gate") or "").upper()

    rows: list[tuple[str, str]] = []
    if level is not None:
        rows.append(("Level", f"{level:,.2f}"))
    if spot is not None:
        rows.append(("Spot", f"{spot:,.2f}"))
    if spot is not None and level is not None:
        rows.append(("Moved", f"{abs(spot - level):,.1f} pts"))
    if bar_time:
        rows.append(("Bar", f"{bar_time} (live)"))

    oi_lines: list[str] = []
    if gate_name in {"PASS", "BLOCK"}:
        value = gate_name
        strike = _finite(gate.get("strike"))
        if strike is not None:
            value += f" · strike {strike:,.0f}"
        diff = _finite(gate.get("diff"))
        if diff is not None:
            value += f" · diff {diff:,.2f}L"
            threshold = _finite(gate.get("threshold"))
            if threshold is not None:
                value += f"  (min {threshold:,.2f}L)"
        oi_lines.append(f"{'OI gate':<14} {value}")

    block: list[str] = []
    if rows:
        block.append(TICKET_SEPARATOR)
        block.extend(_ticket_line(label, value) for label, value in rows)
        block.append(TICKET_SEPARATOR)
    if oi_lines:
        block.extend(oi_lines)
        block.append(TICKET_SEPARATOR)

    title = (
        f"👀 <b>NIFTY {html.escape(side)} · {level:,.2f} RECLAIMED</b>"
        if level is not None
        else f"👀 <b>NIFTY {html.escape(side)} · RECLAIM</b>"
    )
    lines = [title]
    if block:
        lines.append(_ticket_block(block))
    meta: list[str] = []
    observed = _preview_observed_stamp(setup)
    if observed:
        meta.append(f"{observed} IST")
    if bar_time:
        meta.append(f"live {bar_time} bar")
    meta.append(_track_name(variant))
    meta.append("waiting for pullback → trigger")
    lines.append(" · ".join(meta))
    if footer:
        lines.append("<i>Alert only — no auto-order.</i>")
    return "\n".join(lines)[: telegram.MAX_TEXT]


def _suppress_reclaim(
    seen: dict,
    result: dict,
    setup: dict,
    now: datetime,
    reason: str,
    *,
    persist: bool = True,
    records: list | None = None,
) -> None:
    result["reclaim_suppressed"][reason] = (
        result["reclaim_suppressed"].get(reason, 0) + 1
    )
    if records is not None:
        records.append(
            {
                "kind": "reclaim",
                "side": setup.get("side"),
                "variant": setup.get("variant"),
                "time": setup.get("bar_time"),
                "gate": setup.get("gate"),
                "price": setup.get("level"),
                "reason": reason,
            }
        )
    if persist:
        seen[_reclaim_key(setup)] = _seen_entry(
            setup, now, "suppressed", reason, kind="reclaim"
        )


def _process_reclaim_setups(
    *,
    payload: dict,
    settings: dict,
    session_state: dict,
    seen: dict,
    now: datetime,
    sender,
    send,
    transport,
    dry_run: bool,
    result: dict,
) -> bool:
    """Send/filter intrabar level-reclaim alerts. Returns True on state change."""
    if not settings.get("nifty_notify_reclaim_enabled", True):
        return False
    setups = extract_reclaim_setups(payload, now=now)
    result["reclaim_candidates"] = len(setups)
    if not setups:
        return False

    records = result["suppressed_events"]
    changed = False
    eligible: list[dict] = []
    for setup in setups:
        key = _reclaim_key(setup)
        if key in seen:
            continue
        reason = _early_filter_reason(setup, settings)
        if reason is None:
            gate_diff = _finite(setup.get("gate_diff"))
            if gate_diff is not None and gate_diff < 0:
                # The live OI is outright against the breakout; an "early"
                # watch would fight the option flow. The ARMED alert can still
                # fire later once the gate improves.
                reason = "oi_against"
        if reason:
            _suppress_reclaim(
                seen,
                result,
                setup,
                now,
                reason,
                persist=not dry_run,
                records=records if dry_run else None,
            )
            changed = True
            continue
        try:
            age_minutes = (
                now - datetime.fromisoformat(str(setup.get("event_at") or ""))
            ).total_seconds() / 60.0
        except (TypeError, ValueError):
            age_minutes = 0.0
        if age_minutes > RECLAIM_STALE_MINUTES:
            result["reclaim_stale"] += 1
            if dry_run:
                records.append(
                    {
                        "kind": "reclaim",
                        "side": setup.get("side"),
                        "variant": setup.get("variant"),
                        "time": setup.get("bar_time"),
                        "reason": "stale",
                    }
                )
            else:
                seen[key] = _seen_entry(setup, now, "stale", kind="reclaim")
            changed = True
            continue
        eligible.append(setup)

    mode = str(
        settings.get("nifty_notify_duplicate_mode") or "prefer_curated"
    ).lower()
    if mode in {"prefer_curated", "prefer_auto"} and eligible:
        preferred = "curated" if mode == "prefer_curated" else "auto"
        groups: dict[tuple, set[str]] = {}
        for setup in eligible:
            groups.setdefault(
                (setup.get("side"), setup.get("bar_time"), setup.get("level")),
                set(),
            ).add(str(setup.get("variant") or ""))
        kept: list[dict] = []
        reason = f"duplicate_prefer_{preferred}"
        for setup in eligible:
            group = groups.get(
                (setup.get("side"), setup.get("bar_time"), setup.get("level")),
                set(),
            )
            if setup.get("variant") != preferred and preferred in group:
                _suppress_reclaim(
                    seen,
                    result,
                    setup,
                    now,
                    reason,
                    persist=not dry_run,
                    records=records if dry_run else None,
                )
                changed = True
                continue
            kept.append(setup)
        eligible = kept

    include_footer = _includes_footer(settings)
    for setup in eligible:
        key = _reclaim_key(setup)
        text = format_reclaim(setup, payload, footer=include_footer)
        if dry_run:
            result["would_send"].append(
                {
                    "kind": "reclaim",
                    "side": setup.get("side"),
                    "variant": setup.get("variant"),
                    "time": setup.get("bar_time"),
                    "gate": setup.get("gate"),
                    "price": setup.get("level"),
                    "status": "would_send",
                    "text": text,
                }
            )
            result["reclaim_would_send"] += 1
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
            seen[key] = _seen_entry(setup, now, "sent", kind="reclaim")
            session_state["last_reclaim_sent"] = iso(now)
            result["reclaim_sent"] += 1
            changed = True
        else:
            result["ok"] = False
            result["error"] = str(
                outcome.get("error") or "Telegram reclaim-alert send failed"
            )
    return changed


def _suppress_early(
    seen: dict,
    result: dict,
    setup: dict,
    now: datetime,
    reason: str,
    *,
    persist: bool = True,
    records: list | None = None,
) -> None:
    result["early_suppressed"][reason] = (
        result["early_suppressed"].get(reason, 0) + 1
    )
    if records is not None:
        records.append(
            {
                "kind": "early",
                "side": setup.get("side"),
                "variant": setup.get("variant"),
                "time": setup.get("armed_time"),
                "gate": setup.get("gate"),
                "price": setup.get("trigger_level"),
                "reason": reason,
            }
        )
    if persist:
        seen[_early_key(setup)] = _seen_entry(
            setup,
            now,
            "suppressed",
            reason,
            kind="early",
        )


def _process_early_setups(
    *,
    payload: dict,
    settings: dict,
    session_state: dict,
    seen: dict,
    now: datetime,
    sender,
    send,
    transport,
    dry_run: bool,
    result: dict,
) -> bool:
    """Send/filter armed-setup alerts. Returns True when state changed."""
    if not settings.get("nifty_notify_early_enabled", True):
        return False
    setups = extract_early_setups(payload, now=now)
    result["early_candidates"] = len(setups)
    if not setups:
        return False

    records = result["suppressed_events"]
    changed = False
    eligible: list[dict] = []
    for setup in setups:
        key = _early_key(setup)
        if key in seen:
            continue
        reason = _early_filter_reason(setup, settings)
        if reason is None:
            reason = _early_geometry_reason(setup)
        if reason:
            _suppress_early(
                seen,
                result,
                setup,
                now,
                reason,
                persist=not dry_run,
                records=records if dry_run else None,
            )
            changed = True
            continue
        if setup.get("forming"):
            # The forming bar is still open: the setup is seconds old, never
            # stale, and the alert is explicitly labelled as live.
            eligible.append(setup)
            continue
        try:
            confirmed_at = datetime.fromisoformat(
                str(setup.get("event_at") or "")
            ) + timedelta(minutes=5)
            age_minutes = (now - confirmed_at).total_seconds() / 60.0
        except (TypeError, ValueError):
            age_minutes = 0.0
        if age_minutes > EARLY_STALE_MINUTES:
            result["early_stale"] += 1
            if dry_run:
                records.append(
                    {
                        "kind": "early",
                        "side": setup.get("side"),
                        "variant": setup.get("variant"),
                        "time": setup.get("armed_time"),
                        "reason": "stale",
                    }
                )
            else:
                seen[key] = _seen_entry(setup, now, "stale", kind="early")
            changed = True
            continue
        eligible.append(setup)

    # Same-bar Auto + Curated duplicate policy, matching trigger alerts.
    mode = str(
        settings.get("nifty_notify_duplicate_mode") or "prefer_curated"
    ).lower()
    if mode in {"prefer_curated", "prefer_auto"} and eligible:
        preferred = "curated" if mode == "prefer_curated" else "auto"
        groups: dict[tuple, set[str]] = {}
        for setup in eligible:
            key = (setup.get("side"), setup.get("breakout_time"))
            groups.setdefault(key, set()).add(str(setup.get("variant") or ""))
        kept: list[dict] = []
        reason = f"duplicate_prefer_{preferred}"
        for setup in eligible:
            group_key = (setup.get("side"), setup.get("breakout_time"))
            group = groups.get(group_key, set())
            if setup.get("variant") != preferred and preferred in group:
                _suppress_early(
                    seen,
                    result,
                    setup,
                    now,
                    reason,
                    persist=not dry_run,
                    records=records if dry_run else None,
                )
                changed = True
                continue
            kept.append(setup)
        eligible = kept

    include_footer = _includes_footer(settings)
    for setup in eligible:
        key = _early_key(setup)
        text = format_early_setup(setup, payload, footer=include_footer)
        if dry_run:
            result["would_send"].append(
                {
                    "kind": "early",
                    "side": setup.get("side"),
                    "variant": setup.get("variant"),
                    "time": setup.get("armed_time"),
                    "gate": setup.get("gate"),
                    "price": setup.get("trigger_level"),
                    "status": "would_send",
                    "text": text,
                }
            )
            result["early_would_send"] += 1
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
            seen[key] = _seen_entry(setup, now, "sent", kind="early")
            session_state["last_early_sent"] = iso(now)
            result["early_sent"] += 1
            changed = True
        else:
            result["ok"] = False
            result["error"] = str(
                outcome.get("error") or "Telegram early-alert send failed"
            )
    return changed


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
    live_enabled = bool(settings.get("nifty_notify_live_enabled", True))
    use_live_preview = bool(live_enabled and basis == "intrabar")
    result = {
        "ok": True,
        "checked_at": iso(now),
        "basis": basis,
        "live_preview": use_live_preview,
        "dry_run": bool(dry_run),
        "triggers": 0,
        "sent": 0,
        "seeded": 0,
        "stale": 0,
        "suppressed": {},
        "early_candidates": 0,
        "early_sent": 0,
        "early_stale": 0,
        "early_would_send": 0,
        "early_suppressed": {},
        "reclaim_candidates": 0,
        "reclaim_sent": 0,
        "reclaim_stale": 0,
        "reclaim_would_send": 0,
        "reclaim_suppressed": {},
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
                    preview=use_live_preview,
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

        reclaim_changed = _process_reclaim_setups(
            payload=payload,
            settings=settings,
            session_state=session_state,
            seen=seen,
            now=now,
            sender=sender,
            send=send,
            transport=transport,
            dry_run=dry_run,
            result=result,
        )

        early_changed = _process_early_setups(
            payload=payload,
            settings=settings,
            session_state=session_state,
            seen=seen,
            now=now,
            sender=sender,
            send=send,
            transport=transport,
            dry_run=dry_run,
            result=result,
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
        if created or triggers or early_changed or reclaim_changed or write_due:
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
            "early_enabled": True,
            "live_enabled": True,
            "reclaim_enabled": True,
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
                "trigger_sent": 0,
                "early_total": 0,
                "early_sent": 0,
                "early_suppressed": {},
                "early_suppressed_total": 0,
                "reclaim_total": 0,
                "reclaim_sent": 0,
                "reclaim_suppressed": {},
                "reclaim_suppressed_total": 0,
            },
            "events": [],
        }


__all__ = [
    "EARLY_KEY_PREFIX",
    "EARLY_MAX_TRIGGER_DISTANCE",
    "EARLY_STALE_MINUTES",
    "FIRST_RUN_GRACE_MINUTES",
    "RECLAIM_KEY_PREFIX",
    "RECLAIM_STALE_MINUTES",
    "STALE_TRIGGER_MINUTES",
    "STATE_FILE",
    "TRACK_LABELS",
    "check",
    "extract_early_setups",
    "extract_reclaim_setups",
    "extract_triggers",
    "format_early_setup",
    "format_reclaim",
    "format_trigger",
    "is_paused",
    "is_within_window",
    "notification_window",
    "status",
    "trigger_key",
]
