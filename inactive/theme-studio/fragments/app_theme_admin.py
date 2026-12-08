# POST /api/theme/save|delete|reset and GET /api/theme/export (original
# app.py lines 773-800). Paste at the [inactive:theme-studio-admin] anchor.

@app.post("/api/theme/save")
def api_theme_save():
    payload = _payload()
    ok, message = theme_service.save_current_theme(str(payload.get("name") or ""))
    return _theme_response({"saved_ok": ok, "message": message})


@app.post("/api/theme/delete")
def api_theme_delete():
    payload = _payload()
    ok, message = theme_service.delete_saved_theme(str(payload.get("name") or ""))
    return _theme_response({"saved_ok": ok, "message": message})


@app.post("/api/theme/reset")
def api_theme_reset():
    theme_service.reset_theme()
    return _theme_response({"message": "Reset to Midnight Terminal."})


@app.get("/api/theme/export")
def api_theme_export():
    payload = theme_service.export_palette()
    return Response(
        json.dumps(payload, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=nse-theme-palette.json"},
    )
