# Strategy-manager routes (original app.py lines 704-731). Paste at the
# [inactive:strategies] anchor; restore inactive/_shared/equity first.

# ── Strategies ──────────────────────────────────────────────────────────


@app.get("/api/strategies")
def api_strategies():
    return jsonify({"ok": True, **json_safe(strategies_service.study_context(request.args.to_dict()))})


@app.post("/api/strategies")
def api_strategies_create():
    payload = _payload()
    try:
        result = strategies_service.create_strategy(payload)
    except ValueError as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        return _error(exc, 500)
    return jsonify(json_safe(result))


@app.post("/api/strategies/inspect")
def api_strategies_inspect():
    payload = _payload()
    try:
        result = strategies_service.inspect_state(payload)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return jsonify(json_safe(result))
