# Today's P&L routes (original app.py lines 640-667). Paste at the
# [inactive:pnl] anchor; the P&L service reads the journal.

# ── P&L ─────────────────────────────────────────────────────────────────


@app.get("/api/pnl")
def api_pnl():
    return jsonify({"ok": True, "pnl": json_safe(pnl_service.page_context(request.args.to_dict()))})


@app.post("/api/pnl/sync")
def api_pnl_sync():
    payload = _payload()
    day = str(payload.get("day") or "")
    if not day:
        context = pnl_service.page_context()
        day = context["session_day"]
    try:
        job = pnl_service.start_sync_job(day)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return _job_response(job)


@app.get("/api/pnl/trade/<path:entry_id>")
def api_pnl_trade(entry_id: str):
    context = pnl_service.trade_context(entry_id, request.args.to_dict())
    if not context.get("ok"):
        return jsonify(context), 404
    return jsonify(context)
