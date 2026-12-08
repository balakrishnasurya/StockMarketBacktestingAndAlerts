"""Persistent app settings (NIFTY Live Desk + Telegram notification behaviour).

Only the settings owned by the two active pages live here. The watchlist,
alert history, scan snapshot, manual instrument keys, Chartink state and the
journal helpers moved to ``inactive/`` — see ``inactive/RESTORE.md``.

All writes are atomic (tmp file + replace) so a crash cannot leave a half
written settings file behind.
"""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from config import STATE_DIR
from services.common import read_json, write_json

SETTINGS_FILE = STATE_DIR / "settings.json"

DEFAULT_SETTINGS: dict[str, Any] = {
    # NIFTY Phase-1 tracks (auto ladder / curated ladder)
    "nifty_level_tracks": ["auto"],
    # NIFTY Live Desk → Telegram
    "nifty_telegram_enabled": True,
    "nifty_notify_interval_minutes": 1,
    "nifty_notify_basis": "intrabar",
    "nifty_notify_sides": ["ce", "pe"],
    "nifty_notify_gate_outcomes": ["pass", "block", "unknown"],
    "nifty_notify_duplicate_mode": "prefer_curated",
    "nifty_notify_window_start": "09:20",
    "nifty_notify_window_end": "15:05",
    "nifty_notify_max_per_day": 0,
    "nifty_notify_cooldown_minutes": 0,
    "nifty_notify_style": "c1",
    "nifty_notify_include_footer": False,
    "nifty_notify_early_enabled": True,
    "nifty_notify_live_enabled": True,
    "nifty_notify_reclaim_enabled": True,
    # Phase 2 Lab sends only when a user plays a case; independent of live alerts.
    "nifty_lab_armed_test_enabled": False,
    "nifty_lab_trigger_test_enabled": False,
    "nifty_notify_paused_until": None,
}

VALID_LEVEL_TRACKS = ("auto", "curated")
VALID_NOTIFY_SIDES = ("ce", "pe")
VALID_NOTIFY_GATE_OUTCOMES = ("pass", "block", "unknown")
VALID_NOTIFY_DUPLICATE_MODES = ("all", "prefer_curated", "prefer_auto")
VALID_NOTIFY_STYLES = ("c1", "c2", "c3")
NOTIFY_WINDOW_DEFAULT_START = "09:20"
NOTIFY_WINDOW_DEFAULT_END = "15:05"


def _clean_choice_list(value, allowed, default) -> list[str]:
    """Lower-case, de-duplicate and intersect a list of allowed choices."""
    if isinstance(value, str):
        raw = value.replace(";", ",").split(",")
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = []
    cleaned: list[str] = []
    for item in raw:
        key = str(item or "").strip().lower()
        if key in allowed and key not in cleaned:
            cleaned.append(key)
    return cleaned or list(default)


def clean_notify_sides(value) -> list[str]:
    return _clean_choice_list(value, VALID_NOTIFY_SIDES, VALID_NOTIFY_SIDES)


def clean_notify_gate_outcomes(value) -> list[str]:
    return _clean_choice_list(
        value, VALID_NOTIFY_GATE_OUTCOMES, VALID_NOTIFY_GATE_OUTCOMES
    )


def clean_notify_duplicate_mode(value) -> str:
    key = str(value or "").strip().lower()
    return key if key in VALID_NOTIFY_DUPLICATE_MODES else "prefer_curated"


def clean_notify_style(value) -> str:
    key = str(value or "").strip().lower()
    return key if key in VALID_NOTIFY_STYLES else "c1"


def _clean_clock(value, default: str) -> str:
    """Return a valid ``HH:MM`` clock string, or ``default``."""
    text = str(value or "").strip()
    try:
        parsed = datetime.strptime(text, "%H:%M")
    except ValueError:
        return default
    return parsed.strftime("%H:%M")


def clean_notify_window(start, end) -> tuple[str, str]:
    start_value = _clean_clock(start, NOTIFY_WINDOW_DEFAULT_START)
    end_value = _clean_clock(end, NOTIFY_WINDOW_DEFAULT_END)
    if start_value >= end_value:
        return NOTIFY_WINDOW_DEFAULT_START, NOTIFY_WINDOW_DEFAULT_END
    return start_value, end_value


def _apply_notify_settings(settings: dict) -> None:
    """Normalise every NIFTY Telegram behaviour key in place."""
    try:
        settings["nifty_notify_interval_minutes"] = max(
            1, min(30, int(settings.get("nifty_notify_interval_minutes") or 1))
        )
    except (TypeError, ValueError):
        settings["nifty_notify_interval_minutes"] = 1
    if settings.get("nifty_notify_basis") not in {"intrabar", "close"}:
        settings["nifty_notify_basis"] = "intrabar"
    settings["nifty_notify_sides"] = clean_notify_sides(
        settings.get("nifty_notify_sides")
    )
    settings["nifty_notify_gate_outcomes"] = clean_notify_gate_outcomes(
        settings.get("nifty_notify_gate_outcomes")
    )
    settings["nifty_notify_duplicate_mode"] = clean_notify_duplicate_mode(
        settings.get("nifty_notify_duplicate_mode")
    )
    start, end = clean_notify_window(
        settings.get("nifty_notify_window_start"),
        settings.get("nifty_notify_window_end"),
    )
    settings["nifty_notify_window_start"] = start
    settings["nifty_notify_window_end"] = end
    try:
        settings["nifty_notify_max_per_day"] = max(
            0, min(50, int(settings.get("nifty_notify_max_per_day") or 0))
        )
    except (TypeError, ValueError):
        settings["nifty_notify_max_per_day"] = 0
    try:
        settings["nifty_notify_cooldown_minutes"] = max(
            0, min(60, int(settings.get("nifty_notify_cooldown_minutes") or 0))
        )
    except (TypeError, ValueError):
        settings["nifty_notify_cooldown_minutes"] = 0
    settings["nifty_notify_style"] = clean_notify_style(
        settings.get("nifty_notify_style")
    )
    settings["nifty_notify_include_footer"] = bool(
        settings.get("nifty_notify_include_footer")
    )
    settings["nifty_notify_early_enabled"] = bool(
        settings.get("nifty_notify_early_enabled", True)
    )
    settings["nifty_notify_live_enabled"] = bool(
        settings.get("nifty_notify_live_enabled", True)
    )
    settings["nifty_notify_reclaim_enabled"] = bool(
        settings.get("nifty_notify_reclaim_enabled", True)
    )
    settings["nifty_lab_armed_test_enabled"] = bool(
        settings.get("nifty_lab_armed_test_enabled", False)
    )
    settings["nifty_lab_trigger_test_enabled"] = bool(
        settings.get("nifty_lab_trigger_test_enabled", False)
    )
    paused = settings.get("nifty_notify_paused_until")
    if paused:
        try:
            datetime.fromisoformat(str(paused))
        except ValueError:
            paused = None
    settings["nifty_notify_paused_until"] = str(paused) if paused else None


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


def load_settings() -> dict:
    """Settings merged over defaults, with light validation."""
    data = read_json(SETTINGS_FILE, {})
    merged = dict(DEFAULT_SETTINGS)
    if isinstance(data, dict):
        for key in DEFAULT_SETTINGS:
            if key in data:
                merged[key] = data[key]

    _apply_notify_settings(merged)
    merged["nifty_level_tracks"] = clean_level_tracks(
        merged.get("nifty_level_tracks")
    )
    merged["nifty_telegram_enabled"] = bool(merged.get("nifty_telegram_enabled"))
    return merged


def save_settings(patch: dict) -> dict:
    """Merge a settings patch, validate it and persist atomically."""
    with _SETTINGS_LOCK:
        current = load_settings()
        for key, value in (patch or {}).items():
            if key in DEFAULT_SETTINGS:
                current[key] = value
        _apply_notify_settings(current)
        current["nifty_level_tracks"] = clean_level_tracks(
            current.get("nifty_level_tracks")
        )
        write_json(SETTINGS_FILE, current)
        return load_settings()
# [inactive:store-feature-state] The watchlist, alert-history, last-scan,
# manual-key and Chartink UI state helpers moved to
# inactive/_shared/fragments/store_watchlist.py and
# inactive/alerts/fragments/store_alert_state.py — see inactive/RESTORE.md.
# [inactive:store-strategy-helpers] tracked_strategy_ids()/journal_notional()
# moved to inactive/_shared/fragments/store_strategy_helpers.py.

__all__ = [
    "DEFAULT_SETTINGS",
    "VALID_LEVEL_TRACKS",
    "VALID_NOTIFY_DUPLICATE_MODES",
    "VALID_NOTIFY_GATE_OUTCOMES",
    "VALID_NOTIFY_SIDES",
    "VALID_NOTIFY_STYLES",
    "clean_level_tracks",
    "clean_notify_duplicate_mode",
    "clean_notify_gate_outcomes",
    "clean_notify_sides",
    "clean_notify_style",
    "clean_notify_window",
    "load_settings",
    "save_settings",
]
