"""Shared helpers used by the Flask views and services.

Nothing here imports Flask: these functions are safe to call from
background threads (scan / sync jobs) and from tests.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from config import BASE_DIR, DATA_DIR, IST, STATE_DIR

# ── Time ────────────────────────────────────────────────────────────────


def ist_now() -> datetime:
    """Current time in IST."""
    return datetime.now(IST)


def iso(value: Any) -> str | None:
    """ISO string for a datetime/date, or None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def parse_day(value: Any) -> date | None:
    """Parse a journal date / timestamp into a date, or None."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def market_is_open(now: datetime | None = None) -> bool:
    """NSE equity session: Mon–Fri 09:15–15:30 IST."""
    now = now or ist_now()
    if now.weekday() >= 5:
        return False
    return (
        now.replace(hour=9, minute=15, second=0, microsecond=0)
        <= now
        <= now.replace(hour=15, minute=30, second=0, microsecond=0)
    )


def market_state() -> dict:
    """Small status payload used by the ribbon and JS."""
    now = ist_now()
    open_now = market_is_open(now)
    return {
        "open": open_now,
        "label": "LIVE" if open_now else "CLOSED",
        "time": now.strftime("%H:%M IST"),
        "long_label": now.strftime("%a %d %b · %H:%M IST"),
    }


# ── Numbers / formatting ────────────────────────────────────────────────


def to_float(value: Any, default: float | None = None) -> float | None:
    """Coerce a stored value to a finite float (guards huge ints/NaN/Inf)."""
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if math.isnan(num) or math.isinf(num):
        return default
    return num


def fmt_money(value: Any, decimals: int = 0, signed: bool = False) -> str:
    """Rupee label, e.g. ₹1,234, -₹1,234 or +₹1,234."""
    num = to_float(value, 0.0) or 0.0
    if num < 0:
        sign = "-"
    elif signed and num > 0:
        sign = "+"
    else:
        sign = ""
    return f"{sign}₹{abs(num):,.{decimals}f}"


def fmt_pct(value: Any, decimals: int = 2, signed: bool = True) -> str:
    num = to_float(value)
    if num is None:
        return "—"
    return f"{num:+.{decimals}f}%" if signed else f"{num:.{decimals}f}%"


def money_tone(value: Any) -> str:
    """pos / neg / flat class for an amount."""
    num = to_float(value, 0.0) or 0.0
    return "pos" if num > 0 else ("neg" if num < 0 else "flat")


# ── JSON safety ─────────────────────────────────────────────────────────

_logger = logging.getLogger(__name__)

# A state file can be briefly unreadable/unreplaceable on Windows while another
# thread or process reads or atomically swaps it; retry a few times before
# declaring the read/write lost. Writes retry a little harder: a lost write is
# silent data loss for the caller, while a lost strict read aborts safely.
_READ_RETRIES = 3
_WRITE_RETRIES = 5


class StateReadError(RuntimeError):
    """An existing state file could not be read or understood.

    Raised by :func:`read_json` when ``strict`` is set, so that callers which
    derive persisted state from the file abort instead of treating the store as
    empty and overwriting it on the next save.
    """


def _retry_backoff(attempt: int) -> None:
    """Short escalating pause between state-file I/O attempts."""
    time.sleep(min(0.01 * (2**attempt), 0.1))


def _unreadable(path: Path, exc: BaseException, default: Any, strict: bool) -> Any:
    """Return ``default`` (or raise) after a state file failed to decode."""
    message = f"Could not read state file {path}: {exc}"
    if strict:
        raise StateReadError(message) from exc
    _logger.warning("%s; using the default.", message)
    return default


def json_safe(value: Any) -> Any:
    """Recursively convert pandas/numpy/datetime/NaN values into JSON types.

    ``json.dumps(..., allow_nan=False)`` is enforced by the API, so every
    NaN/inf must become ``None`` here rather than leaking into the response.
    """
    if value is None:
        return None
    if isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return iso(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (pd.Timestamp,)):
        try:
            if pd.isna(value):
                return None
            return value.tz_convert(IST).isoformat() if value.tzinfo else value.isoformat()
        except Exception:
            return str(value)
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(v) for v in value]
    if isinstance(value, pd.DataFrame):
        return [json_safe(row) for row in value.to_dict(orient="records")]
    if isinstance(value, pd.Series):
        return [json_safe(v) for v in value.tolist()]

    # numpy scalars (int64, float64, bool_, datetime64)
    try:
        if hasattr(value, "item"):
            return json_safe(value.item())
    except Exception:
        pass
    return str(value)


def read_json(path: Path, default: Any, *, strict: bool = False) -> Any:
    """Read JSON from disk, returning ``default`` on any failure.

    A missing file always returns ``default``. A file that exists but cannot be
    decoded returns ``default``, or raises :class:`StateReadError` when
    ``strict`` is set so that callers which persist derived state abort instead
    of overwriting a store they could not read. Transient ``OSError``s (another
    thread/process reading or atomically replacing the file on Windows) are
    retried briefly before that decision is made.
    """
    path = Path(path)
    try:
        path.stat()
    except FileNotFoundError:
        return default
    except OSError as exc:
        return _unreadable(path, exc, default, strict)
    for attempt in range(_READ_RETRIES):
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            # Deleted between the stat and the read: still a missing file.
            return default
        except ValueError as exc:
            # Invalid JSON / encoding: retrying cannot help.
            return _unreadable(path, exc, default, strict)
        except OSError as exc:
            # e.g. WinError 5/32 (access denied / sharing violation) while
            # another thread replaces the file.
            if attempt + 1 >= _READ_RETRIES:
                return _unreadable(path, exc, default, strict)
            _retry_backoff(attempt)
    return default  # pragma: no cover - loop always returns


def write_json(path: Path, data: Any) -> bool:
    """Atomically write JSON (unique tmp file + replace); True on success.

    The temporary file name is unique per process, thread and call so two
    writers can never truncate each other's temporary file. ``os.replace`` is
    retried briefly on ``PermissionError`` because on Windows the destination
    cannot be replaced while another thread/process has it open for reading.
    A final failure is logged and reported instead of being swallowed.
    """
    path = Path(path)
    tmp: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(json_safe(data), indent=2, ensure_ascii=False)
        tmp = path.with_name(
            f"{path.name}.{os.getpid()}.{threading.get_ident()}."
            f"{uuid.uuid4().hex[:8]}.tmp"
        )
        tmp.write_text(payload, encoding="utf-8")
        error: PermissionError | None = None
        for attempt in range(_WRITE_RETRIES):
            try:
                os.replace(tmp, path)
                return True
            except PermissionError as exc:
                error = exc
                if attempt + 1 >= _WRITE_RETRIES:
                    break
                _retry_backoff(attempt)
        _logger.warning(
            "Could not persist %s (%s); state was not written.", path, error
        )
        return False
    except Exception as exc:  # noqa: BLE001 - persistence must never take the UI down
        _logger.warning("Could not persist %s: %s", path, exc)
        return False
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


# [inactive:equity-helpers] get_resolver(), resolver_status(), the local
# candle-cache helpers (_read_cached_csv/local_symbol_df/svg_sparkline/
# symbol_snapshot), timeframe_label() and watchlist_with_status() moved to
# inactive/_shared/fragments/common_equity_helpers.py — see inactive/RESTORE.md.


__all__ = [
    "StateReadError",
    "ist_now",
    "iso",
    "parse_day",
    "market_is_open",
    "market_state",
    "to_float",
    "fmt_money",
    "fmt_pct",
    "money_tone",
    "json_safe",
    "read_json",
    "write_json",
]
