# API-calls-and-data monitor routes (original app.py lines 670-703). Paste at
# the [inactive:api-monitor] anchor; api_tracker.py stays active.

# ── API monitor ─────────────────────────────────────────────────────────


@app.get("/api/api-monitor")
def api_monitor():
    args = request.args.to_dict()
    return jsonify({"ok": True, "monitor": json_safe(api_monitor_service.context(args))})


@app.post("/api/api-monitor/test")
def api_monitor_test():
    payload = _payload()
    result = api_monitor_service.test_call(
        str(payload.get("symbol") or "RELIANCE"),
        str(payload.get("unit") or "days"),
        int(payload.get("interval") or 1),
    )
    return jsonify(result)


@app.post("/api/api-monitor/clear")
def api_monitor_clear():
    api_monitor_service.clear_log()
    return jsonify({"ok": True})


@app.get("/api/api-monitor/dataset")
def api_monitor_dataset():
    name = str(request.args.get("name") or "")
    full = str(request.args.get("full") or "") in ("1", "true")
    result = api_monitor_service.inspect_dataset(name, full=full)
    return jsonify(result)


