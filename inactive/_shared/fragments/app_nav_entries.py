# NAV entries for the deactivated workspaces (original app.py lines 66-77).
# Add the entry for the feature being restored at the [inactive:nav] anchor;
# nifty must stay first so unknown pages still fall back to the desk.

NAV = [
    {"id": "command-center", "icon": "🏠", "label": "Command Center"},
    {"id": "nifty", "icon": "📈", "label": "Nifty Live Desk"},
    {"id": "telegram", "icon": "✈️", "label": "Telegram Alerts"},
    {"id": "pnl", "icon": "💼", "label": "Today's P&L"},
    {"id": "alerts", "icon": "🔔", "label": "Alerts"},
    {"id": "backtest", "icon": "📊", "label": "Backtest"},
    {"id": "journal", "icon": "📒", "label": "Trade Journal"},
    {"id": "api-monitor", "icon": "📡", "label": "API Calls & Data"},
    {"id": "strategies", "icon": "🧠", "label": "Strategies"},
    {"id": "theme", "icon": "🎨", "label": "Theme Studio"},
]
