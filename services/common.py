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


# ── Instrument resolver (process-wide singleton) ────────────────────────

_resolver = None
_resolver_lock = threading.Lock()


def get_resolver():
    """Shared InstrumentResolver; loads the NSE master once per process."""
    global _resolver
    with _resolver_lock:
        if _resolver is None:
            from instruments import InstrumentResolver

            resolver = InstrumentResolver()
            try:
                from services.store import load_manual_keys

                for symbol, key in load_manual_keys().items():
                    resolver.set_manual_key(symbol, key)
            except Exception:
                pass
            resolver.load()
            _resolver = resolver
        return _resolver


def resolver_status() -> dict:
    resolver = get_resolver()
    try:
        symbols = resolver.available_symbols if resolver.is_loaded else []
    except Exception:
        symbols = []
    return {
        "loaded": bool(resolver.is_loaded),
        "symbols": len(symbols),
        "error": resolver.error,
    }


# ── Local candle cache helpers ──────────────────────────────────────────

_CSV_CACHE: dict[str, tuple[float, pd.DataFrame]] = {}
_CSV_CACHE_LOCK = threading.Lock()


def _read_cached_csv(path: Path) -> pd.DataFrame | None:
    """Parse a cached CSV once per file mtime (the page renders many panels)."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    with _CSV_CACHE_LOCK:
        hit = _CSV_CACHE.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1].copy()
    try:
        df = pd.read_csv(path)
    except Exception:
        return None
    if df.empty or "close" not in df.columns:
        return None
    if "timestamp" in df.columns:
        df["timestamp"] = (
            pd.to_datetime(df["timestamp"], utc=True, errors="coerce").dt.tz_convert(IST)
        )
        df = df.dropna(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
    with _CSV_CACHE_LOCK:
        _CSV_CACHE[str(path)] = (mtime, df.copy())
    return df


def local_symbol_df(symbol: str, prefer_intraday: bool = True) -> tuple[pd.DataFrame, str]:
    """Read the locally cached OHLCV CSV for a symbol (zero network calls)."""
    if not symbol or not DATA_DIR.exists():
        return pd.DataFrame(), ""
    sym = str(symbol).strip().upper()
    candidates = (
        [(DATA_DIR / f"{sym}_minutes5.csv", "5m"), (DATA_DIR / f"{sym}_days1.csv", "1D")]
        if prefer_intraday
        else [(DATA_DIR / f"{sym}_days1.csv", "1D"), (DATA_DIR / f"{sym}_minutes5.csv", "5m")]
    )
    for path, tf_label in candidates:
        if path.exists():
            df = _read_cached_csv(path)
            if df is not None:
                return df, tf_label
    for extra in sorted(DATA_DIR.glob(f"{sym}_*.csv")):
        df = _read_cached_csv(extra)
        if df is not None:
            tf_tag = extra.stem.replace(f"{sym}_", "")
            return df, tf_tag
    return pd.DataFrame(), ""


def svg_sparkline(values: Iterable[float], width: int = 112, height: int = 34) -> str:
    """Inline SVG area+line sparkline for the market-pulse cards."""
    pts = [float(v) for v in values if pd.notna(v)]
    if len(pts) < 2:
        return ""
    lo, hi = min(pts), max(pts)
    span = (hi - lo) if hi > lo else 1.0
    pad = 3.0
    inner_h = height - 2 * pad
    step_x = width / max(len(pts) - 1, 1)
    coords = []
    for idx, val in enumerate(pts):
        x = round(idx * step_x, 1)
        y = round(pad + inner_h * (1.0 - (val - lo) / span), 1)
        coords.append((x, y))
    is_up = pts[-1] >= pts[0]
    stroke = "#10b981" if is_up else "#f43f5e"
    fill = "rgba(16,185,129,0.18)" if is_up else "rgba(244,63,94,0.18)"
    poly = " ".join(f"{x},{y}" for x, y in coords)
    area = f"0,{height} {poly} {coords[-1][0]},{height}"
    last_x, last_y = coords[-1]
    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        'style="overflow:visible;display:block;" aria-hidden="true">'
        f'<polygon points="{area}" fill="{fill}" />'
        f'<polyline points="{poly}" fill="none" stroke="{stroke}" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round" />'
        f'<circle cx="{last_x}" cy="{last_y}" r="2.5" fill="{stroke}" />'
        "</svg>"
    )


def symbol_snapshot(symbol: str) -> dict:
    """Last cached price / day move / range position + sparkline for a symbol."""
    df, tf_label = local_symbol_df(symbol, prefer_intraday=True)
    if df.empty:
        return {"symbol": symbol, "cached": False}

    if "timestamp" in df.columns and tf_label == "5m":
        last_day = df["timestamp"].dt.date.max()
        day_df = df[df["timestamp"].dt.date == last_day]
        if len(day_df) >= 3:
            ref_open = float(day_df["open"].iloc[0])
            last_close = float(day_df["close"].iloc[-1])
            hi = float(day_df["high"].max())
            lo = float(day_df["low"].min())
            spark_vals = day_df["close"].tail(36).tolist()
            date_str = str(last_day)
        else:
            tail = df.tail(36)
            ref_open = float(tail["open"].iloc[0])
            last_close = float(tail["close"].iloc[-1])
            hi = float(tail["high"].max())
            lo = float(tail["low"].min())
            spark_vals = tail["close"].tolist()
            date_str = str(df["timestamp"].iloc[-1])[:10]
    else:
        tail = df.tail(30)
        ref_open = float(tail["close"].iloc[-2]) if len(tail) >= 2 else float(tail["open"].iloc[0])
        last_close = float(tail["close"].iloc[-1])
        hi = float(tail["high"].tail(5).max())
        lo = float(tail["low"].tail(5).min())
        spark_vals = tail["close"].tolist()
        date_str = str(df["timestamp"].iloc[-1])[:10] if "timestamp" in df.columns else ""

    chg_pct = ((last_close - ref_open) / ref_open * 100.0) if ref_open else 0.0
    pos_pct = ((last_close - lo) / (hi - lo) * 100.0) if hi > lo else 50.0
    return {
        "symbol": symbol,
        "cached": True,
        "tf": tf_label,
        "close": last_close,
        "chg_pct": chg_pct,
        "high": hi,
        "low": lo,
        "pos_pct": min(max(pos_pct, 4.0), 96.0),
        "spark_svg": svg_sparkline(spark_vals),
        "date": date_str,
        "rows": len(df),
    }


def timeframe_label(interval: Any, unit: str) -> str:
    suffixes = {"minutes": "m", "hours": "h", "days": "D", "weeks": "W", "months": "M"}
    try:
        value = int(interval)
    except (TypeError, ValueError):
        value = interval
    return f"{value}{suffixes.get(str(unit), str(unit))}"


def watchlist_with_status() -> list[dict]:
    """Watchlist symbols plus cached snapshot / resolution state."""
    from services.store import load_watchlist

    resolver = get_resolver()
    out = []
    for symbol in load_watchlist():
        key = resolver.resolve(symbol)
        snap = symbol_snapshot(symbol)
        out.append({"symbol": symbol, "resolved": bool(key), "snap": snap})
    return out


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
    "get_resolver",
    "resolver_status",
    "local_symbol_df",
    "svg_sparkline",
    "symbol_snapshot",
    "timeframe_label",
    "watchlist_with_status",
]
