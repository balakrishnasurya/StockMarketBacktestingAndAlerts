"""One-off deterministic trim of ``services/store.py``, ``services/common.py``
and ``services/theme.py``.

Reads the pristine copies in ``inactive/originals/services/``, extracts the
deactivated feature helpers into fragments, and rewrites the three shared
modules with only the code the active NIFTY/Telegram app needs.

Run from the repository root:

    python inactive/tools/trim_services.py
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORIG = ROOT / "inactive" / "originals" / "services"


def lines_of(name: str) -> list[str]:
    return (ORIG / name).read_text(encoding="utf-8").splitlines(keepends=True)


def take(lines: list[str], start: int, end: int) -> str:
    """1-based inclusive slice."""
    return "".join(lines[start - 1 : end])


def write_fragment(rel: str, text: str) -> None:
    path = ROOT / "inactive" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ── store.py ────────────────────────────────────────────────────────────

STORE_HEADER = '''"""Persistent app settings (NIFTY Live Desk + Telegram notification behaviour).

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
    "nifty_notify_paused_until": None,
}

'''

STORE_LOAD_SETTINGS = '''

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


'''

STORE_TAIL = '''# [inactive:store-feature-state] The watchlist, alert-history, last-scan,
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
'''

# ── common.py ───────────────────────────────────────────────────────────

COMMON_TAIL = '''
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
'''

# ── theme.py ────────────────────────────────────────────────────────────

THEME_TAIL = '''
# [inactive:studio-mutations] The Theme Studio's mutation helpers
# (set_palette, save_current_theme, delete_saved_theme, reset_theme,
# export_palette) moved to
# inactive/theme-studio/fragments/theme_mutations.py — see inactive/RESTORE.md.


__all__ = [
    "THEME_PRESETS",
    "CUSTOM_THEME",
    "THEME_DEFAULTS",
    "ATMOSPHERE_PRESETS",
    "ATMOSPHERE_LABELS",
    "load_ui_prefs",
    "save_ui_prefs",
    "active_theme",
    "theme_css_vars",
    "theme_names",
    "theme_spec_for",
    "apply_named_theme",
    "contrast_ratio",
    "hex_to_rgb",
]
'''


def main() -> None:
    # ── store.py fragments + rebuild ────────────────────────────────────
    store = lines_of("store.py")
    write_fragment(
        "_shared/fragments/store_watchlist.py",
        "# Extracted from services/store.py — watchlist persistence.\n"
        "# Restore into services/store.py at the [inactive:store-feature-state] anchor.\n"
        + take(store, 207, 253),
    )
    write_fragment(
        "alerts/fragments/store_alert_state.py",
        "# Extracted from services/store.py — alert history + last scan snapshot.\n"
        "# Restore into services/store.py at the [inactive:store-feature-state] anchor.\n"
        + take(store, 256, 304),
    )
    write_fragment(
        "_shared/fragments/store_manual_keys_chartink.py",
        "# Extracted from services/store.py — manual instrument keys + Chartink UI state.\n"
        "# Restore into services/store.py at the [inactive:store-feature-state] anchor.\n"
        + take(store, 390, 434),
    )
    write_fragment(
        "_shared/fragments/store_strategy_helpers.py",
        "# Extracted from services/store.py — tracked strategy ids + journal notional.\n"
        "# Restore into services/store.py at the [inactive:store-strategy-helpers] anchor.\n"
        + take(store, 374, 387),
    )
    write_fragment(
        "_shared/fragments/store_settings_keys.py",
        "# Extracted from services/store.py — DEFAULT_SETTINGS keys and load_settings()\n"
        "# normalisation for the deactivated features (engine, timeframe, alerts, P&L,\n"
        "# journal). Restore the keys into DEFAULT_SETTINGS and the normalisation into\n"
        "# load_settings(); see inactive/RESTORE.md.\n"
        + take(store, 30, 64)
        + "\n"
        + take(store, 319, 338)
        + "\n"
        + take(store, 352, 356),
    )
    store_new = (
        STORE_HEADER
        + take(store, 66, 205)
        + STORE_LOAD_SETTINGS
        + take(store, 359, 371)
        + STORE_TAIL
    )
    (ROOT / "services" / "store.py").write_text(store_new, encoding="utf-8")

    # ── common.py ───────────────────────────────────────────────────────
    common = lines_of("common.py")
    write_fragment(
        "_shared/fragments/common_equity_helpers.py",
        "# Extracted from services/common.py — instrument resolver, local candle-cache\n"
        "# helpers, sparklines, timeframe labels and watchlist status.\n"
        "# Restore into services/common.py at the [inactive:equity-helpers] anchor and\n"
        "# re-add the get_resolver/resolver_status/... entries to __all__.\n"
        + take(common, 275, 470),
    )
    common_new = take(common, 1, 273) + COMMON_TAIL
    (ROOT / "services" / "common.py").write_text(common_new, encoding="utf-8")

    # ── theme.py ────────────────────────────────────────────────────────
    theme = lines_of("theme.py")
    write_fragment(
        "theme-studio/fragments/theme_mutations.py",
        "# Extracted from services/theme.py — Theme Studio palette mutations.\n"
        "# Restore into services/theme.py at the [inactive:studio-mutations] anchor and\n"
        "# re-add set_palette/save_current_theme/delete_saved_theme/reset_theme/\n"
        "# export_palette to __all__.\n"
        + take(theme, 365, 392)
        + take(theme, 405, 457),
    )
    theme_new = take(theme, 1, 363) + "\n" + take(theme, 393, 403) + THEME_TAIL
    (ROOT / "services" / "theme.py").write_text(theme_new, encoding="utf-8")

    print("services trimmed")


if __name__ == "__main__":
    main()
