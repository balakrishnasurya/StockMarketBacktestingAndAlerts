"""View model and validation for the dedicated Telegram settings page.

This module keeps the page API thin: it returns the notification settings,
available options, scheduler/notifier status, today's activity and the preview
matrix. Secrets are never included — :mod:`services.telegram` only reports
configured/missing.
"""
from __future__ import annotations

from datetime import datetime, time as dtime, timedelta

from config import IST
from services import nifty_notifier, scheduler, telegram, telegram_preview
from services.common import ist_now
from services.store import (
    VALID_NOTIFY_DUPLICATE_MODES,
    VALID_NOTIFY_GATE_OUTCOMES,
    VALID_NOTIFY_SIDES,
    VALID_NOTIFY_STYLES,
    clean_level_tracks,
    load_settings,
    save_settings,
)

NOTIFICATION_KEYS = (
    "nifty_telegram_enabled",
    "nifty_notify_interval_minutes",
    "nifty_notify_sides",
    "nifty_notify_gate_outcomes",
    "nifty_notify_duplicate_mode",
    "nifty_notify_window_start",
    "nifty_notify_window_end",
    "nifty_notify_max_per_day",
    "nifty_notify_cooldown_minutes",
    "nifty_notify_style",
    "nifty_notify_include_footer",
    "nifty_notify_early_enabled",
    "nifty_notify_live_enabled",
    "nifty_notify_reclaim_enabled",
    "nifty_lab_armed_test_enabled",
    "nifty_lab_trigger_test_enabled",
    "nifty_notify_paused_until",
)

PATCH_KEYS = (
    set(NOTIFICATION_KEYS) - {"nifty_notify_paused_until"}
) | {"nifty_level_tracks"}

SIDE_LABELS = {"ce": "CE", "pe": "PE"}
GATE_LABELS = {"pass": "PASS", "block": "BLOCK", "unknown": "UNKNOWN"}


def notification_settings(settings: dict | None = None) -> dict:
    """The Telegram-behaviour subset of the app settings."""
    settings = settings or load_settings()
    return {key: settings.get(key) for key in NOTIFICATION_KEYS}


def _options() -> dict:
    return {
        "tracks": [
            {"id": "auto", "label": "Auto"},
            {"id": "curated", "label": "Curated"},
        ],
        "sides": [
            {"id": key, "label": label} for key, label in SIDE_LABELS.items()
        ],
        "gate_outcomes": [
            {"id": key, "label": label} for key, label in GATE_LABELS.items()
        ],
        "duplicate_modes": [
            {"id": "all", "label": "Send both"},
            {"id": "prefer_curated", "label": "Prefer Curated"},
            {"id": "prefer_auto", "label": "Prefer Auto"},
        ],
        "styles": [dict(item) for item in telegram_preview.STYLES],
        "scenarios": [dict(item) for item in telegram_preview.SCENARIOS],
        "early_scenarios": [
            dict(item) for item in telegram_preview.EARLY_SCENARIOS
        ],
        "intervals": [1, 2, 5, 10, 15, 30],
        "basis": [
            {"id": "intrabar", "label": "Intrabar"},
            {"id": "close", "label": "Bar close"},
        ],
    }


def option_plan_rules() -> dict:
    """The read-only strike-selection rules behind an ARMED/TRIGGER ticket.

    Version 1 keeps these fixed in code (``OptionSelectionConfig``); the page
    shows them so an operator can tell why a contract was or was not chosen.
    Imported lazily so the settings page never pays for the strategy stack
    unless it asks for this panel.
    """
    from nifty_three_phase import (
        OPTION_SELECTION_VERSION,
        Nifty3PConfig,
        OptionSelectionConfig,
    )

    strategy = Nifty3PConfig()
    selection = OptionSelectionConfig()
    risk = float(strategy.stop_pts)
    return {
        "risk_points": risk,
        "reward_points": risk * float(strategy.rr_target),
        "entry_buffer_points": 3.0,
        "min_delta": float(selection.min_delta),
        "max_extrinsic_ratio": float(selection.max_extrinsic_ratio),
        "max_spread_points": float(selection.max_spread_points),
        "max_relative_spread": selection.max_relative_spread,
        "max_snapshot_age_s": selection.max_snapshot_age_s,
        "require_itm": bool(selection.require_itm),
        "selection_version": OPTION_SELECTION_VERSION,
        "config_version": selection.version,
    }


def _track_status(settings: dict) -> list[dict]:
    enabled = list(settings.get("nifty_level_tracks") or ["auto"])
    return [
        {"id": "auto", "label": "Auto", "enabled": "auto" in enabled},
        {"id": "curated", "label": "Curated", "enabled": "curated" in enabled},
    ]


def config_payload() -> dict:
    """Everything the settings page needs on first load (no secrets)."""
    settings = load_settings()
    notifier_status = nifty_notifier.status()
    scheduler_status = scheduler.status()
    return {
        "ok": True,
        "telegram": telegram.telegram_status(),
        "settings": notification_settings(settings),
        "tracks": _track_status(settings),
        "options": _options(),
        "option_plan": option_plan_rules(),
        "status": {
            "scheduler": scheduler_status,
            "notifier": notifier_status,
            "market_open": bool(scheduler_status.get("market_open", False)),
        },
        "today": notifier_status.get("today") or {},
        "events": notifier_status.get("events") or [],
        "previews": telegram_preview.preview_matrix(
            footer=bool(settings.get("nifty_notify_include_footer"))
        ),
        "early_previews": telegram_preview.early_preview_matrix(
            footer=bool(settings.get("nifty_notify_include_footer"))
        ),
        "recent": telegram.recent_log(20),
    }


def _parse_clock(value) -> str | None:
    text = str(value or "").strip()
    try:
        parsed = datetime.strptime(text, "%H:%M")
    except ValueError:
        return None
    return parsed.strftime("%H:%M")


def _validate_choices(value, allowed, label: str) -> tuple[list[str] | None, str | None]:
    if not isinstance(value, list) or not value:
        return None, f"Choose at least one {label}."
    cleaned: list[str] = []
    for item in value:
        key = str(item or "").strip().lower()
        if key not in allowed:
            return None, f"Unknown {label}: {item!r}."
        if key not in cleaned:
            cleaned.append(key)
    return cleaned, None


def validate_patch(patch: dict) -> tuple[dict | None, str | None]:
    """Validate a page patch; returns ``(clean_patch, error)``."""
    if not isinstance(patch, dict):
        return None, "Invalid settings payload."
    unknown = set(patch) - PATCH_KEYS
    if unknown:
        return None, f"Unknown setting: {sorted(unknown)[0]}."

    clean: dict = {}

    if "nifty_level_tracks" in patch:
        raw = patch["nifty_level_tracks"]
        if not isinstance(raw, list) or not raw:
            return None, "Choose at least one Phase-1 track."
        if any(str(item or "").strip().lower() not in {"auto", "curated"} for item in raw):
            return None, "Unknown Phase-1 track."
        tracks = clean_level_tracks(raw)
        clean["nifty_level_tracks"] = tracks

    if "nifty_notify_sides" in patch:
        sides, error = _validate_choices(
            patch["nifty_notify_sides"], VALID_NOTIFY_SIDES, "side"
        )
        if error:
            return None, error
        clean["nifty_notify_sides"] = sides

    if "nifty_notify_gate_outcomes" in patch:
        gates, error = _validate_choices(
            patch["nifty_notify_gate_outcomes"],
            VALID_NOTIFY_GATE_OUTCOMES,
            "gate outcome",
        )
        if error:
            return None, error
        clean["nifty_notify_gate_outcomes"] = gates

    if "nifty_notify_duplicate_mode" in patch:
        mode = str(patch["nifty_notify_duplicate_mode"] or "").strip().lower()
        if mode not in VALID_NOTIFY_DUPLICATE_MODES:
            return None, "Unknown duplicate policy."
        clean["nifty_notify_duplicate_mode"] = mode

    if "nifty_notify_style" in patch:
        style = str(patch["nifty_notify_style"] or "").strip().lower()
        if style not in VALID_NOTIFY_STYLES:
            return None, "Unknown message style."
        clean["nifty_notify_style"] = style

    for key, low, high, label in (
        ("nifty_notify_interval_minutes", 1, 30, "Check interval"),
        ("nifty_notify_max_per_day", 0, 50, "Daily limit"),
        ("nifty_notify_cooldown_minutes", 0, 60, "Cooldown"),
    ):
        if key in patch:
            try:
                value = int(patch[key])
            except (TypeError, ValueError):
                return None, f"{label} must be a whole number."
            if not low <= value <= high:
                return None, f"{label} must be between {low} and {high}."
            clean[key] = value

    start = patch.get("nifty_notify_window_start")
    end = patch.get("nifty_notify_window_end")
    if start is not None or end is not None:
        start_value = _parse_clock(start)
        end_value = _parse_clock(end)
        if start_value is None or end_value is None:
            return None, "Window times must be HH:MM."
        if start_value >= end_value:
            return None, "Window start must be before window end."
        if start_value < "09:15" or end_value > "15:30":
            return None, "Window must stay inside market hours (09:15–15:30)."
        clean["nifty_notify_window_start"] = start_value
        clean["nifty_notify_window_end"] = end_value

    if "nifty_telegram_enabled" in patch:
        clean["nifty_telegram_enabled"] = bool(patch["nifty_telegram_enabled"])
    if "nifty_notify_include_footer" in patch:
        clean["nifty_notify_include_footer"] = bool(
            patch["nifty_notify_include_footer"]
        )
    if "nifty_notify_early_enabled" in patch:
        clean["nifty_notify_early_enabled"] = bool(
            patch["nifty_notify_early_enabled"]
        )
    if "nifty_notify_live_enabled" in patch:
        clean["nifty_notify_live_enabled"] = bool(
            patch["nifty_notify_live_enabled"]
        )
    if "nifty_notify_reclaim_enabled" in patch:
        clean["nifty_notify_reclaim_enabled"] = bool(
            patch["nifty_notify_reclaim_enabled"]
        )
    for key in ("nifty_lab_armed_test_enabled", "nifty_lab_trigger_test_enabled"):
        if key in patch:
            clean[key] = bool(patch[key])

    return clean, None


def save_config(patch: dict) -> tuple[dict | None, str | None]:
    """Validate, persist and return the new notification settings."""
    clean, error = validate_patch(patch)
    if error:
        return None, error
    settings = save_settings(clean or {})
    return notification_settings(settings), None


def preview_messages(
    style: str = "c1",
    *,
    footer: bool | None = None,
    kind: str = "trigger",
) -> dict:
    settings = load_settings()
    use_footer = (
        bool(settings.get("nifty_notify_include_footer"))
        if footer is None
        else bool(footer)
    )
    kind_key = "early" if str(kind or "").strip().lower() == "early" else "trigger"
    if kind_key == "early":
        messages = telegram_preview.early_preview_matrix(footer=use_footer)
    else:
        messages = [
            telegram_preview.preview_message(
                style, scenario["id"], footer=use_footer
            )
            for scenario in telegram_preview.SCENARIOS
        ]
    return {
        "ok": True,
        "kind": kind_key,
        "options": telegram_preview.options(),
        "messages": messages,
    }


def send_sample(
    style: str,
    scenario: str,
    footer: bool | None = None,
    kind: str = "trigger",
) -> dict:
    """Send the selected sample ticket; does not touch trigger de-dupe state."""
    settings = load_settings()
    use_footer = (
        bool(settings.get("nifty_notify_include_footer"))
        if footer is None
        else bool(footer)
    )
    if str(kind or "").strip().lower() == "early":
        message = telegram_preview.early_preview_message(
            scenario, footer=use_footer
        )
    else:
        message = telegram_preview.preview_message(
            style, scenario, footer=use_footer
        )
    outcome = telegram.send_message(message["html"], kind="sample")
    return {
        "ok": bool(outcome.get("ok")),
        "error": outcome.get("error"),
        "message_id": outcome.get("message_id"),
        "preview": message,
    }


def pause_notifications(
    *,
    minutes: int | None = None,
    until_day: bool = False,
    resume: bool = False,
) -> tuple[dict | None, str | None]:
    """Set or clear ``nifty_notify_paused_until``.

    ``minutes`` pauses for that many minutes; ``until_day`` pauses until the end
    of the session day; ``resume`` clears the pause.
    """
    now = ist_now()
    if resume:
        target = None
    elif until_day:
        target = datetime.combine(
            now.date(), dtime(23, 59), tzinfo=IST
        ).isoformat()
    else:
        try:
            value = int(minutes or 0)
        except (TypeError, ValueError):
            return None, "Pause minutes must be a whole number."
        if value <= 0 or value > 1440:
            return None, "Pause minutes must be between 1 and 1440."
        target = (now + timedelta(minutes=value)).isoformat()
    settings = save_settings({"nifty_notify_paused_until": target})
    return notification_settings(settings), None


__all__ = [
    "NOTIFICATION_KEYS",
    "PATCH_KEYS",
    "config_payload",
    "notification_settings",
    "option_plan_rules",
    "pause_notifications",
    "preview_messages",
    "save_config",
    "send_sample",
    "validate_patch",
]
