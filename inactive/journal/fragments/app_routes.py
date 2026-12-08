# Trade-journal routes (original app.py lines 599-637). Paste at the
# [inactive:journal] anchor; restore journal.py + inactive/_shared/equity first.

# ── Journal ─────────────────────────────────────────────────────────────


@app.get("/api/journal")
def api_journal():
    return jsonify({"ok": True, "journal": json_safe(journal_service.page_context(request.args.to_dict()))})


@app.post("/api/journal/sync")
def api_journal_sync():
    payload = _payload()
    dates = payload.get("dates")
    if not isinstance(dates, list) or not dates:
        context = journal_service.page_context(request.args.to_dict())
        dates = context["sync_dates"]
    try:
        job = journal_service.start_sync_job([str(d) for d in dates])
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return _job_response(job)


@app.get("/api/journal/export.csv")
def api_journal_csv():
    context = journal_service.page_context(request.args.to_dict())
    body = journal_service.export_csv(context["log_rows"])
    return Response(
        body,
        mimetype="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=trade_journal_{ist_now():%Y%m%d_%H%M}.csv"
        },
    )


@app.post("/api/journal/clear")
def api_journal_clear():
    journal_service.clear_journal()
    return jsonify({"ok": True})
