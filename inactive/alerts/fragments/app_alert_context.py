# _alert_context() (original app.py lines 149-171) built the Alerts/Command
# Center template context. Paste at the [inactive:index-context] anchor and
# call it from _render_index(); needs the watchlist store helpers.

def _alert_context(scan: dict | None) -> dict:
    settings = load_settings()
    statuses = watchlist_with_status()
    chartink = store.load_chartink_state()
    if chartink and chartink.get("symbols") and chartink.get("previous") is not None:
        added = [s for s in chartink["symbols"] if s not in chartink["previous"]]
        removed = [s for s in chartink["previous"] if s not in chartink["symbols"]]
        chartink["added"] = added
        chartink["removed"] = removed
        chartink["carried"] = len(chartink["symbols"]) - len(added)
    return {
        "watchlist": statuses,
        "watchlist_count": len(statuses),
        "resolved_count": sum(1 for item in statuses if item["resolved"]),
        "unresolved": [item["symbol"] for item in statuses if not item["resolved"]],
        "scan": scan,
        "history": scan_service.alert_history_view(),
        "history_count": len(scan_service.alert_history_view()),
        "settings": settings,
        "chartink": chartink,
        "last_sync_label": store.last_chartink_sync_label(),
        "today": journal_service.today_session_rows(),
    }
