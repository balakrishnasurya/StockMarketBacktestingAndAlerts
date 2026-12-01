"""Persistent state: watchlist, alert history, last scan and app settings.

All writes are atomic (tmp file + replace) so a crash cannot leave a half
written list behind — the same guarantee the old Chartink sync gave.
"""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from config import (
    DEFAULT_NOTIONAL,
    MAX_WATCHLIST,
    STATE_DIR,
    WATCHLIST_FILE,
)
from services.common import iso, ist_now, read_json, write_json

ALERT_HISTORY_FILE = STATE_DIR / "alert_history.json"
ALERT_HISTORY_LIMIT = 500
LAST_SCAN_FILE = STATE_DIR / "last_scan.json"
SETTINGS_FILE = STATE_DIR / "settings.json"
CHARTINK_UI_FILE = STATE_DIR / "chartink_ui.json"
MANUAL_KEYS_FILE = STATE_DIR / "manual_keys.json"

DEFAULT_WATCHLIST = ["RELIANCE", "INFY", "TCS"]

DEFAULT_SETTINGS: dict[str, Any] = {
    "engine": "three_candle_bullish",
    "tf_choice": "5m",
    "unit": "minutes",
    "interval": 5,
    "scan_all_engines": True,
    "tracked_strategies": [],
    "notional": DEFAULT_NOTIONAL,
    "alerts_auto_refresh": True,
    "alerts_sound": True,
    "alerts_refresh_minutes": 5,
    "alerts_override_hours": False,
    "pnl_book": "all",
    "pnl_include_charges": False,
    "journal_preset": "This week",
    # NIFTY Phase-1 tracks (auto ladder / curated ladder)
    "nifty_level_tracks": ["auto"],
    # NIFTY Live Desk → Telegram
    "nifty_telegram_enabled": True,
    "nifty_notify_interval_minutes": 1,
    "nifty_notify_basis": "intrabar",
}

VALID_LEVEL_TRACKS = ("auto", "curated")


def clean_level_tracks(value) -> list[str]:
    """Sanitise the enabled Phase-1 tracks (never empty)."""
    if isinstance(value, str):
        raw = value.replace(";", ",").split(",")
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = []
    tracks: list[str] = []
    for item in raw:
        key = str(item or "").strip().lower()
        if key in VALID_LEVEL_TRACKS and key not in tracks:
            tracks.append(key)
    return tracks or ["auto"]

_SETTINGS_LOCK = threading.Lock()

# ── Watchlist ───────────────────────────────────────────────────────────


def load_watchlist() -> list[str]:
    """Current watchlist (missing/corrupt file falls back to the defaults)."""
    data = read_json(WATCHLIST_FILE, None)
    if not isinstance(data, list):
        return list(DEFAULT_WATCHLIST)
    seen: list[str] = []
    for raw in data:
        symbol = str(raw or "").strip().upper()
        if symbol and symbol not in seen:
            seen.append(symbol)
    return seen


def save_watchlist(symbols: list[str]) -> list[str]:
    """Replace the watchlist atomically and return the cleaned list."""
    cleaned: list[str] = []
    for raw in symbols:
        symbol = str(raw or "").strip().upper()
        if symbol and symbol not in cleaned:
            cleaned.append(symbol)
    write_json(WATCHLIST_FILE, cleaned)
    return cleaned


def add_watchlist_symbols(symbols: list[str]) -> dict:
    """Add many symbols at once, respecting MAX_WATCHLIST."""
    current = load_watchlist()
    candidates: list[str] = []
    for raw in symbols:
        for token in str(raw).replace(",", "\n").splitlines():
            symbol = token.strip().upper()
            if symbol and symbol not in current and symbol not in candidates:
                candidates.append(symbol)
    free = max(0, MAX_WATCHLIST - len(current))
    added = candidates[:free]
    skipped = candidates[free:]
    if added:
        save_watchlist(current + added)
    return {"added": added, "skipped": skipped, "watchlist": load_watchlist()}


def remove_watchlist_symbols(symbols: list[str]) -> list[str]:
    drop = {str(s).strip().upper() for s in symbols}
    return save_watchlist([s for s in load_watchlist() if s.upper() not in drop])


# ── Alert history ───────────────────────────────────────────────────────


def load_alert_history() -> list[dict]:
    data = read_json(ALERT_HISTORY_FILE, [])
    if not isinstance(data, list):
        return []
    return [item for item in data[-ALERT_HISTORY_LIMIT:] if isinstance(item, dict)]


def save_alert_history(history: list[dict]) -> None:
    write_json(ALERT_HISTORY_FILE, history[-ALERT_HISTORY_LIMIT:])


def append_alert_history(new_items: list[dict]) -> int:
    """Append de-duplicated alerts; returns how many were added."""
    history = load_alert_history()
    existing = {
        (h.get("symbol"), h.get("strategy"), h.get("side"), str(h.get("candle_time")))
        for h in history
    }
    added = 0
    for item in new_items:
        key = (
            item.get("symbol"),
            item.get("strategy"),
            item.get("side"),
            str(item.get("candle_time")),
        )
        if key in existing:
            continue
        history.append(item)
        existing.add(key)
        added += 1
    if added:
        save_alert_history(history)
    return added


# ── Last scan snapshot (survives a page refresh in Flask) ──────────────


def save_last_scan(payload: dict) -> None:
    write_json(LAST_SCAN_FILE, payload)


def load_last_scan() -> dict | None:
    data = read_json(LAST_SCAN_FILE, None)
    return data if isinstance(data, dict) else None


# ── App settings (engine, timeframe, scanner, notional) ────────────────


def load_settings() -> dict:
    """Settings merged over defaults, with light validation."""
    data = read_json(SETTINGS_FILE, {})
    merged = dict(DEFAULT_SETTINGS)
    if isinstance(data, dict):
        for key in DEFAULT_SETTINGS:
            if key in data:
                merged[key] = data[key]

    units = {"minutes", "hours", "days", "weeks", "months"}
    if merged.get("unit") not in units:
        merged["unit"] = "minutes"
    try:
        merged["interval"] = max(1, min(300, int(merged.get("interval") or 5)))
    except (TypeError, ValueError):
        merged["interval"] = 5
    if merged.get("tf_choice") not in {"5m", "15m", "1h", "1D", "Custom"}:
        merged["tf_choice"] = "5m"
    if merged.get("tf_choice") != "Custom":
        choices = {"5m": ("minutes", 5), "15m": ("minutes", 15), "1h": ("hours", 1), "1D": ("days", 1)}
        merged["unit"], merged["interval"] = choices[merged["tf_choice"]]
    try:
        merged["notional"] = max(1000.0, float(merged.get("notional") or DEFAULT_NOTIONAL))
    except (TypeError, ValueError):
        merged["notional"] = DEFAULT_NOTIONAL
    try:
        merged["alerts_refresh_minutes"] = max(1, min(60, int(merged.get("alerts_refresh_minutes") or 5)))
    except (TypeError, ValueError):
        merged["alerts_refresh_minutes"] = 5
    try:
        merged["nifty_notify_interval_minutes"] = max(
            1, min(30, int(merged.get("nifty_notify_interval_minutes") or 1))
        )
    except (TypeError, ValueError):
        merged["nifty_notify_interval_minutes"] = 1
    if merged.get("nifty_notify_basis") not in {"intrabar", "close"}:
        merged["nifty_notify_basis"] = "intrabar"
    merged["nifty_level_tracks"] = clean_level_tracks(
        merged.get("nifty_level_tracks")
    )
    for flag in (
        "scan_all_engines",
        "alerts_auto_refresh",
        "alerts_sound",
        "alerts_override_hours",
        "pnl_include_charges",
        "nifty_telegram_enabled",
    ):
        merged[flag] = bool(merged.get(flag))
    if merged.get("pnl_book") not in {"all", "one_per_candle", "one_per_stock"}:
        merged["pnl_book"] = "all"
    if not isinstance(merged.get("tracked_strategies"), list):
        merged["tracked_strategies"] = []
    return merged


def save_settings(patch: dict) -> dict:
    """Merge a settings patch, validate it and persist atomically."""
    with _SETTINGS_LOCK:
        current = load_settings()
        for key, value in (patch or {}).items():
            if key in DEFAULT_SETTINGS:
                current[key] = value
        current["nifty_level_tracks"] = clean_level_tracks(
            current.get("nifty_level_tracks")
        )
        write_json(SETTINGS_FILE, current)
        return load_settings()


def tracked_strategy_ids() -> list[str]:
    """Strategy ids the scanner should evaluate."""
    from strategies import list_strategies

    all_ids = [sid for sid, _ in list_strategies()]
    settings = load_settings()
    if settings.get("scan_all_engines"):
        return all_ids
    chosen = [sid for sid in settings.get("tracked_strategies", []) if sid in all_ids]
    return chosen or [settings.get("engine") or all_ids[0]]


def journal_notional() -> float:
    return float(load_settings().get("notional") or DEFAULT_NOTIONAL)


# ── Manual instrument keys ──────────────────────────────────────────────


def load_manual_keys() -> dict:
    data = read_json(MANUAL_KEYS_FILE, {})
    return {str(k).upper(): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def save_manual_keys(keys: dict) -> None:
    write_json(MANUAL_KEYS_FILE, keys)


# ── Chartink UI state (last sync + undo) ────────────────────────────────


def save_chartink_state(state: dict) -> None:
    write_json(CHARTINK_UI_FILE, state)


def load_chartink_state() -> dict | None:
    data = read_json(CHARTINK_UI_FILE, None)
    return data if isinstance(data, dict) else None


def clear_chartink_state() -> None:
    try:
        CHARTINK_UI_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def last_chartink_sync_label() -> str:
    """'22 Nov 10:12' from the latest log entry, or ''."""
    from config import CHARTINK_SYNC_LOG_FILE

    history = read_json(CHARTINK_SYNC_LOG_FILE, [])
    if not isinstance(history, list) or not history:
        return ""
    stamp = history[-1].get("synced_at") if isinstance(history[-1], dict) else None
    if not stamp:
        return ""
    try:
        return datetime.fromisoformat(str(stamp)).strftime("%d %b %H:%M")
    except ValueError:
        return str(stamp)[:16]


__all__ = [
    "ALERT_HISTORY_LIMIT",
    "DEFAULT_SETTINGS",
    "VALID_LEVEL_TRACKS",
    "clean_level_tracks",
    "load_watchlist",
    "save_watchlist",
    "add_watchlist_symbols",
    "remove_watchlist_symbols",
    "load_alert_history",
    "save_alert_history",
    "append_alert_history",
    "save_last_scan",
    "load_last_scan",
    "load_settings",
    "save_settings",
    "tracked_strategy_ids",
    "journal_notional",
    "save_chartink_state",
    "load_chartink_state",
    "clear_chartink_state",
    "last_chartink_sync_label",
]
