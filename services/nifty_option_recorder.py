"""Capture NIFTY option OI once a minute while the server runs."""
from __future__ import annotations

import logging
import threading
from datetime import datetime

from config import IST, token_status
from services.common import market_is_open

_LOG = logging.getLogger(__name__)
_STOP = threading.Event()
_THREAD: threading.Thread | None = None


def tick() -> None:
    if token_status() != "found" or not market_is_open(datetime.now(IST)):
        return
    from services import nifty_desk

    expiries = nifty_desk._ensure_expiries()
    expiry = nifty_desk.nearest_expiry(expiries) if expiries else None
    nifty_desk._fetch_chain(expiry)


def _run() -> None:
    while not _STOP.is_set():
        try:
            tick()
        except Exception:  # noqa: BLE001 - retry on the next minute
            _LOG.warning("Option-chain recording tick failed", exc_info=True)
        now = datetime.now(IST)
        _STOP.wait(max(1.0, 60.0 - now.second - now.microsecond / 1_000_000))


def start() -> None:
    global _THREAD
    if _THREAD is not None and _THREAD.is_alive():
        return
    _STOP.clear()
    _THREAD = threading.Thread(target=_run, name="nifty-option-recorder", daemon=True)
    _THREAD.start()


def stop() -> None:
    _STOP.set()
