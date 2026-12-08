# Reference: the original _render_index()/ _alert_context() (lines 149-203).
# Merge the context keys a restored page needs into the trimmed
# _render_index() at the [inactive:index-context] anchor.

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


def _render_index():
    active = _active_page()
    args = request.args.to_dict()
    scan = scan_service.scan_view(store.load_last_scan())
    theme = theme_service.active_theme()

    ctx = {
        "active": active,
        "page_args": args,
        "theme": theme,
        "theme_css": theme_service.theme_css_vars(theme),
        "settings": load_settings(),
        "scan_view": scan,
        "command": dashboard_service.context(),
        "alerts": _alert_context(scan),
        "backtest": backtest_service.page_context(),
        "journal": journal_service.page_context(args),
        "pnl": pnl_service.page_context(args),
        "api": api_monitor_service.context(),
        "strategies_ctx": strategies_service.study_context(args),
        "theme_ctx": {
            "presets": theme_service.THEME_PRESETS,
            "custom": theme_service.CUSTOM_THEME,
            "names": theme["names"],
            "saved": theme["saved_themes"],
            "contrast": theme["contrast"],
        },
        "pair_charts": [],
    }
    return render_template("index.html", **ctx)
