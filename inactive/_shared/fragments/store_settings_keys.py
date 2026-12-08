# Extracted from services/store.py — DEFAULT_SETTINGS keys and load_settings()
# normalisation for the deactivated features (engine, timeframe, alerts, P&L,
# journal). Restore the keys into DEFAULT_SETTINGS and the normalisation into
# load_settings(); see inactive/RESTORE.md.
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

    if merged.get("pnl_book") not in {"all", "one_per_candle", "one_per_stock"}:
        merged["pnl_book"] = "all"
    if not isinstance(merged.get("tracked_strategies"), list):
        merged["tracked_strategies"] = []
    return merged
