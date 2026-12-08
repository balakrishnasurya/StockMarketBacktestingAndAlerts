# /api/chart — shared by the deactivated alerts/backtest/journal/pnl chart
# modals. Paste at the [inactive:chart] anchor. Needs services/charts.py
# (inactive/_shared/services/charts.py) and the equity strategy stack.

# ── Charts ──────────────────────────────────────────────────────────────


@app.get("/api/chart")
def api_chart():
    args = request.args
    symbol = str(args.get("symbol") or "").strip().upper()
    if not symbol:
        return _error("Symbol is required.")
    unit = str(args.get("unit") or "minutes")
    try:
        interval = max(1, int(args.get("interval") or 5))
    except (TypeError, ValueError):
        interval = 5
    range_name = str(args.get("range") or "today")
    strategy = str(args.get("strategy") or "")
    vwap = args.get("vwap")
    vwap_flag = None
    if vwap is not None and vwap != "":
        vwap_flag = str(vwap).lower() in ("1", "true", "on", "yes")

    if str(args.get("cached") or "") in ("1", "true"):
        return jsonify(charts.cached_chart(symbol, range_name=range_name))

    payload = charts.chart_for_symbol(
        symbol,
        unit=unit,
        interval=interval,
        range_name=range_name,
        strategy=strategy or None,
        entry=args.get("entry"),
        sl=args.get("sl"),
        tp1=args.get("tp1"),
        tp2=args.get("tp2"),
        side=str(args.get("side") or ""),
        candle_time=args.get("candle_time"),
        vwap=vwap_flag,
    )
    return jsonify(payload)
