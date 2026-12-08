# Reference: the import block app.py had before the split (original lines 18-49).
# Restore only the lines a feature needs at the [inactive:imports] anchor.
# Note: charts/backtest_service/strategies_service/labels pull in the equity
# strategy stack — restore inactive/_shared/equity first.

from config import DEFAULT_CAPITAL, DEFAULT_QTY, MAX_WATCHLIST, token_status
from services import (
    api_monitor_service,
    backtest_service,
    charts,
    dashboard_service,
    journal_service,
    nifty_levels,
    nifty_notifier,
    pnl_service,
    scan as scan_service,
    scheduler,
    store,
    strategies_service,
    telegram,
    telegram_service,
    theme as theme_service,
)
from services.common import (
    fmt_money,
    fmt_pct,
    get_resolver,
    ist_now,
    json_safe,
    market_state,
    resolver_status,
    timeframe_label,
    to_float,
    watchlist_with_status,
)
from services.labels import JOURNAL_PRESETS
from services.store import load_settings, save_settings
