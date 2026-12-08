# Backtest routes (original app.py lines 581-596). Paste at the
# [inactive:backtest] anchor; restore inactive/_shared/equity and
# inactive/backtest/backtest/ first.

# ── Backtest ────────────────────────────────────────────────────────────


@app.get("/api/backtest/context")
def api_backtest_context():
    return jsonify({"ok": True, **json_safe(backtest_service.page_context())})


@app.post("/api/backtest")
def api_backtest():
    payload = _payload()
    try:
        job = backtest_service.start_job(payload)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return _job_response(job)
