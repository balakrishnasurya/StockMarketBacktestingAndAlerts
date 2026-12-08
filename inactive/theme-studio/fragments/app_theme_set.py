# POST /api/theme — custom palette + appearance toggles (original app.py
# lines 755-762). Paste at the [inactive:theme-studio] anchor; restore
# theme_mutations.py first.

@app.post("/api/theme")
def api_theme_set():
    payload = _payload()
    if "preset" in payload and "name" in payload:
        theme_service.apply_named_theme(str(payload["name"]))
    else:
        theme_service.set_palette(payload, preset=str(payload.get("preset")) if payload.get("preset") else None)
    return _theme_response()
