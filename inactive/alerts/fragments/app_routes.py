# Watchlist / Chartink / scan / alert-history routes (original app.py lines
# 359-537). Paste at the [inactive:alerts] anchor; restore the imports and
# the store helpers listed in inactive/alerts/RESTORE.md first.

# ── Watchlist + Chartink ────────────────────────────────────────────────


@app.get("/api/watchlist")
def api_watchlist():
    return jsonify(
        {
            "ok": True,
            "watchlist": watchlist_with_status(),
            "max": MAX_WATCHLIST,
            "chartink": store.load_chartink_state(),
            "last_sync": store.last_chartink_sync_label(),
        }
    )


@app.post("/api/watchlist/add")
def api_watchlist_add():
    payload = _payload()
    symbols = payload.get("symbols")
    if isinstance(symbols, list):
        raw = "\n".join(str(item) for item in symbols)
    else:
        raw = str(symbols or "")
    result = store.add_watchlist_symbols([raw])
    return jsonify({"ok": True, **json_safe(result), "max": MAX_WATCHLIST})


@app.post("/api/watchlist/remove")
def api_watchlist_remove():
    payload = _payload()
    symbols = payload.get("symbols") or []
    if isinstance(symbols, str):
        symbols = [symbols]
    return jsonify({"ok": True, "watchlist": store.remove_watchlist_symbols(symbols)})


@app.post("/api/watchlist/clear")
def api_watchlist_clear():
    return jsonify({"ok": True, "watchlist": store.save_watchlist([])})


@app.post("/api/watchlist/manual-key")
def api_watchlist_manual_key():
    payload = _payload()
    symbol = str(payload.get("symbol") or "").strip().upper()
    key = str(payload.get("key") or "").strip()
    if not symbol or not key:
        return _error("Symbol and instrument key are required.")
    get_resolver().set_manual_key(symbol, key)
    store.save_manual_keys({**store.load_manual_keys(), symbol: key})
    return jsonify({"ok": True, "symbol": symbol, "key": key})


@app.post("/api/watchlist/chartink")
def api_watchlist_chartink():
    import chartink_sync
    from chartink import ChartinkError

    previous = store.load_watchlist()
    try:
        summary = chartink_sync.sync(resolver=get_resolver())
    except ChartinkError as exc:
        state = {"status": "error", "message": str(exc)}
        store.save_chartink_state(state)
        return jsonify({"ok": False, "state": state}), 502
    except Exception as exc:  # noqa: BLE001
        state = {"status": "error", "message": f"{type(exc).__name__}: {exc}"}
        store.save_chartink_state(state)
        return jsonify({"ok": False, "state": state}), 502

    if not summary.get("ok"):
        state = {
            "status": "blocked",
            "message": summary.get("reason") or "Chartink returned no usable symbols.",
            "at": summary.get("checked_at"),
        }
        store.save_chartink_state(state)
        return jsonify({"ok": False, "state": state, "summary": json_safe(summary)})

    state = {
        "status": "ok",
        "at": summary.get("checked_at"),
        "symbols": summary.get("symbols") or [],
        "previous": previous,
        "dropped": summary.get("dropped") or [],
        "reason": summary.get("reason"),
    }
    store.save_chartink_state(state)
    added = [s for s in state["symbols"] if s not in previous]
    removed = [s for s in previous if s not in state["symbols"]]
    return jsonify(
        {
            "ok": True,
            "state": state,
            "added": added,
            "removed": removed,
            "carried": len(state["symbols"]) - len(added),
            "watchlist": store.load_watchlist(),
            "summary": json_safe(summary),
        }
    )


@app.post("/api/watchlist/undo")
def api_watchlist_undo():
    import chartink_sync

    state = store.load_chartink_state()
    if not state or state.get("previous") is None:
        return _error("There is no Chartink sync to undo.", 404)
    chartink_sync.write_watchlist_atomic(state["previous"])
    store.clear_chartink_state()
    return jsonify({"ok": True, "watchlist": store.load_watchlist()})


@app.post("/api/watchlist/chartink/dismiss")
def api_watchlist_chartink_dismiss():
    store.clear_chartink_state()
    return jsonify({"ok": True})


# ── Scan ────────────────────────────────────────────────────────────────


@app.post("/api/scan")
def api_scan():
    try:
        job = scan_service.start_scan_job()
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return _job_response(job)


@app.get("/api/scan/latest")
def api_scan_latest():
    view = scan_service.scan_view(store.load_last_scan())
    return jsonify({"ok": True, "scan": view})


@app.post("/api/alerts/history/clear")
def api_alert_history_clear():
    store.save_alert_history([])
    return jsonify({"ok": True, "history": []})


@app.get("/api/alerts/history.csv")
def api_alert_history_csv():
    import csv
    import io

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    columns = [
        ("time", "Time"),
        ("symbol", "Symbol"),
        ("strategy", "Strategy"),
        ("side", "Signal"),
        ("entry_price", "Entry"),
        ("stop_loss", "SL"),
        ("tp1", "TP1"),
        ("tp2", "TP2"),
        ("rr", "R:R"),
        ("price", "Price"),
        ("candle_time", "Candle Time"),
        ("status", "Status"),
        ("message", "Message"),
    ]
    writer.writerow([label for _, label in columns])
    for row in store.load_alert_history():
        writer.writerow([row.get(key) for key, _ in columns])
    body = "\ufeff" + buffer.getvalue()
    return Response(
        body,
        mimetype="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=alert_history_{ist_now():%Y%m%d_%H%M}.csv"
        },
    )
