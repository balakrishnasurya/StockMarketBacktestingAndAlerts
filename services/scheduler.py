"""In-process scheduler for NIFTY Live Desk Telegram notifications.

The browser already polls ``/api/nifty/live`` while the desk is open, but
notifications must keep working when the tab is closed.  This daemon thread
polls the live-desk service at a fixed interval during market hours and lets
:mod:`services.nifty_notifier` de-duplicate and send new CE/PE triggers.

Only one process should run the scheduler (the Flask app started with
``python app.py`` does).  For an external scheduler, use::

    python -m services.scheduler --once

Set ``NIFTY_SCHEDULER=off`` (or ``0``/``false``/``no``) to disable the
in-process thread — e.g. in ``.env`` or the shell that starts the app — so an
external scheduler can replace it instead of running a second copy.

The scheduler is deliberately tiny: a guarded tick, a status payload and a
start/stop pair.  It imports no Flask and never raises out of its thread.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import threading
import time
import traceback
from datetime import datetime

from config import IST, token_status
from services import nifty_notifier, telegram
from services.common import iso, ist_now, market_is_open
from services.nifty_notifier import is_paused, is_within_window
from services.store import load_settings

TICK_SECONDS = 30
SCHEDULER_ENV = "NIFTY_SCHEDULER"
SCHEDULER_OFF_VALUES = {"0", "false", "no", "off"}
RESTART_JOIN_SECONDS = 2.0

_LOG = logging.getLogger(__name__)

_LOCK = threading.Lock()
_TICK_LOCK = threading.Lock()
_STOP = threading.Event()
_THREAD: threading.Thread | None = None
_STARTED = False
_LAST_TICK: datetime | None = None
_LAST_RESULT: dict | None = None


# ── Due logic ────────────────────────────────────────────────────────────


def _interval_seconds(settings: dict) -> int:
    try:
        minutes = int(settings.get("nifty_notify_interval_minutes") or 1)
    except (TypeError, ValueError):
        minutes = 1
    return max(1, min(30, minutes)) * 60


def _last_check_at() -> datetime | None:
    """Latest check time from memory or the persisted notifier state."""
    if _LAST_TICK is not None:
        return _LAST_TICK
    try:
        stamp = nifty_notifier.status().get("last_check")
        return datetime.fromisoformat(str(stamp)) if stamp else None
    except Exception:  # noqa: BLE001
        return None


def _bar_close_check_due(now: datetime, last: datetime | None) -> bool:
    """True in the first ~35s after a 5-minute boundary since the last check.

    The desk confirms Phase-2 state on closed 5-minute bars. Without this, a
    1-minute poll can land just before the close and the next poll lands almost
    a minute after it; this lets the scheduler pick up the fresh bar promptly.
    """
    if now.minute % 5 != 0 or now.second > 35:
        return False
    if last is None:
        return True
    boundary = now.replace(second=0, microsecond=0)
    try:
        return last < boundary
    except TypeError:  # naive/aware mismatch from a hand-edited state file
        return False


def _due(now: datetime, *, force: bool = False) -> tuple[bool, str]:
    settings = load_settings()
    if not settings.get("nifty_telegram_enabled"):
        return False, "disabled"
    if not telegram.telegram_status().get("configured"):
        return False, "not_configured"
    if not force and token_status() != "found":
        # Without an Upstox token the desk can only replay stale cache; do not
        # present an old bar as a live trigger.
        return False, "no_token"
    if not force and not market_is_open(now):
        return False, "market_closed"
    if force:
        return True, ""
    if is_paused(settings, now):
        return False, "paused"
    if not is_within_window(now, settings):
        return False, "window_closed"
    interval = _interval_seconds(settings)
    last = _last_check_at()
    # A fresh 5-minute bar is worth a check even if the normal interval has not
    # elapsed (only for intervals at or below 5 minutes).
    if interval <= 300 and _bar_close_check_due(now, last):
        return True, ""
    if last is not None:
        try:
            if (now - last).total_seconds() < interval:
                return False, "not_due"
        except TypeError:  # naive/aware mismatch from a hand-edited state file
            pass
    return True, ""


def tick(
    *,
    now: datetime | None = None,
    payload: dict | None = None,
    send=None,
    force: bool = False,
) -> dict:
    """One guarded scheduler decision. ``payload``/``send`` are test hooks."""
    global _LAST_TICK, _LAST_RESULT
    now = now or ist_now()
    if not _TICK_LOCK.acquire(blocking=False):
        return {
            "ok": True,
            "skipped": "busy",
            "at": iso(now),
            "notified": None,
        }
    try:
        due, reason = _due(now, force=force)
        if not due:
            result = {
                "ok": True,
                "skipped": reason,
                "at": iso(now),
                "notified": None,
            }
            _LAST_RESULT = result
            return result

        notified = nifty_notifier.check(
            now=now, payload=payload, send=send, force=force
        )
        _LAST_TICK = now
        result = {
            "ok": bool(notified.get("ok")),
            "skipped": "",
            "at": iso(now),
            "notified": notified,
        }
        _LAST_RESULT = result
        return result
    finally:
        _TICK_LOCK.release()


def status() -> dict:
    """Scheduler + notifier status for ``/api/telegram/status``."""
    settings = load_settings()
    last = _LAST_TICK
    interval = _interval_seconds(settings)
    next_due = None
    if last is not None:
        try:
            next_due = iso(
                datetime.fromtimestamp(last.timestamp() + interval, tz=IST)
            )
        except Exception:  # noqa: BLE001
            next_due = None
    return {
        "running": bool(_THREAD and _THREAD.is_alive()),
        "mode": _scheduler_mode(),
        "tick_seconds": TICK_SECONDS,
        "market_open": market_is_open(),
        "interval_minutes": interval // 60,
        "last_tick": iso(last),
        "next_due": next_due,
        "last_result": _LAST_RESULT,
    }


# ── Thread lifecycle ─────────────────────────────────────────────────────


def _scheduler_mode() -> str:
    """``inproc`` (default) or ``off`` from the ``NIFTY_SCHEDULER`` env var."""
    raw = str(os.environ.get(SCHEDULER_ENV, "") or "").strip().lower()
    if raw in SCHEDULER_OFF_VALUES:
        return "off"
    if raw and raw != "inproc":
        _LOG.warning(
            "Unknown %s=%r — expected 'inproc' or 'off'; keeping the "
            "in-process scheduler.",
            SCHEDULER_ENV,
            raw,
        )
    return "inproc"


def _loop() -> None:
    while not _STOP.is_set():
        try:
            tick()
        except Exception:  # noqa: BLE001 - the scheduler must never die
            traceback.print_exc()
        if _STOP.wait(TICK_SECONDS):
            break


def start() -> bool:
    """Start the daemon thread once; returns True when a new thread started."""
    global _THREAD, _STARTED
    if _scheduler_mode() == "off":
        _LOG.warning(
            "%s=off — in-process scheduler disabled; run "
            "`python -m services.scheduler --once` from an external scheduler.",
            SCHEDULER_ENV,
        )
        return False
    with _LOCK:
        previous = _THREAD
        if previous is not None and previous.is_alive():
            if _STARTED and not _STOP.is_set():
                return False
            # A previous stop() timed out: the old loop is still winding down.
            # Wait for it to exit before clearing _STOP, otherwise it would
            # never stop and a second loop would poll the desk.
            previous.join(timeout=RESTART_JOIN_SECONDS)
            if previous.is_alive():
                _LOG.warning(
                    "Previous scheduler thread is still alive; not starting "
                    "a second loop."
                )
                _STARTED = True
                return False
        _STOP.clear()
        _THREAD = threading.Thread(
            target=_loop, name="dsh-nifty-telegram-scheduler", daemon=True
        )
        _THREAD.start()
        _STARTED = True
        return True


def stop(timeout: float = 2.0) -> bool:
    """Signal the thread to stop; returns True when it is no longer alive."""
    global _STARTED
    with _LOCK:
        _STOP.set()
        thread = _THREAD
    if thread is not None and thread.is_alive():
        thread.join(timeout=timeout)
    with _LOCK:
        alive = bool(thread is not None and thread.is_alive())
        if _THREAD is thread:
            # Keep the "is a loop running?" flag honest: a failed join means
            # the old loop is still ticking, so start() must not spawn another.
            _STARTED = alive
        if alive:
            _LOG.warning(
                "Scheduler thread did not stop within %.2fs; it will finish "
                "its current tick.",
                timeout,
            )
        return not alive


def _cli(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="NIFTY Live Desk → Telegram notification scheduler"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="run one tick and exit (for Windows Task Scheduler / cron)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="ignore the market-hours and interval guards (testing)",
    )
    args = parser.parse_args(argv)
    if args.once:
        result = tick(force=args.force)
        print(json.dumps(result, indent=2, default=str))
        return 0 if result.get("ok") else 1

    if not start():
        print(
            f"Scheduler did not start (already running or "
            f"{SCHEDULER_ENV}=off)"
        )
        return 1
    print(f"NIFTY Telegram scheduler started · tick {TICK_SECONDS}s · Ctrl+C stops")
    try:
        while _THREAD is not None and _THREAD.is_alive():
            time.sleep(1)
    except KeyboardInterrupt:
        stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())


__all__ = ["TICK_SECONDS", "start", "status", "stop", "tick"]
