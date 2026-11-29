"""In-process scheduler for NIFTY Live Desk Telegram notifications.

The browser already polls ``/api/nifty/live`` while the desk is open, but
notifications must keep working when the tab is closed.  This daemon thread
polls the live-desk service at a fixed interval during market hours and lets
:mod:`services.nifty_notifier` de-duplicate and send new CE/PE triggers.

Only one process should run the scheduler (the Flask app started with
``python app.py`` does).  For an external scheduler, use::

    python -m services.scheduler --once

The scheduler is deliberately tiny: a guarded tick, a status payload and a
start/stop pair.  It imports no Flask and never raises out of its thread.
"""
from __future__ import annotations

import argparse
import json
import threading
import time
import traceback
from datetime import datetime

from config import IST, token_status
from services import nifty_notifier, telegram
from services.common import iso, ist_now, market_is_open
from services.store import load_settings

TICK_SECONDS = 30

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
    last = _last_check_at()
    if last is not None:
        try:
            if (now - last).total_seconds() < _interval_seconds(settings):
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
        "tick_seconds": TICK_SECONDS,
        "market_open": market_is_open(),
        "interval_minutes": interval // 60,
        "last_tick": iso(last),
        "next_due": next_due,
        "last_result": _LAST_RESULT,
    }


# ── Thread lifecycle ─────────────────────────────────────────────────────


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
    with _LOCK:
        if _STARTED and _THREAD is not None and _THREAD.is_alive():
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
    _STOP.set()
    thread = _THREAD
    if thread is not None and thread.is_alive():
        thread.join(timeout=timeout)
    with _LOCK:
        _STARTED = False
        return not (thread is not None and thread.is_alive())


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

    print(f"NIFTY Telegram scheduler started · tick {TICK_SECONDS}s · Ctrl+C stops")
    start()
    try:
        while _THREAD is not None and _THREAD.is_alive():
            time.sleep(1)
    except KeyboardInterrupt:
        stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())


__all__ = ["TICK_SECONDS", "start", "status", "stop", "tick"]
