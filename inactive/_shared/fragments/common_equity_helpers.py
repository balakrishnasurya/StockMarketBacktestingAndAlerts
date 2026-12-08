# Extracted from services/common.py — instrument resolver, local candle-cache
# helpers, sparklines, timeframe labels and watchlist status.
# Restore into services/common.py at the [inactive:equity-helpers] anchor and
# re-add the get_resolver/resolver_status/... entries to __all__.
# ── Instrument resolver (process-wide singleton) ────────────────────────

_resolver = None
_resolver_lock = threading.Lock()


def get_resolver():
    """Shared InstrumentResolver; loads the NSE master once per process."""
    global _resolver
    with _resolver_lock:
        if _resolver is None:
            from instruments import InstrumentResolver

            resolver = InstrumentResolver()
            try:
                from services.store import load_manual_keys

                for symbol, key in load_manual_keys().items():
                    resolver.set_manual_key(symbol, key)
            except Exception:
                pass
            resolver.load()
            _resolver = resolver
        return _resolver


def resolver_status() -> dict:
    resolver = get_resolver()
    try:
        symbols = resolver.available_symbols if resolver.is_loaded else []
    except Exception:
        symbols = []
    return {
        "loaded": bool(resolver.is_loaded),
        "symbols": len(symbols),
        "error": resolver.error,
    }


# ── Local candle cache helpers ──────────────────────────────────────────

_CSV_CACHE: dict[str, tuple[float, pd.DataFrame]] = {}
_CSV_CACHE_LOCK = threading.Lock()


def _read_cached_csv(path: Path) -> pd.DataFrame | None:
    """Parse a cached CSV once per file mtime (the page renders many panels)."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    with _CSV_CACHE_LOCK:
        hit = _CSV_CACHE.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1].copy()
    try:
        df = pd.read_csv(path)
    except Exception:
        return None
    if df.empty or "close" not in df.columns:
        return None
    if "timestamp" in df.columns:
        df["timestamp"] = (
            pd.to_datetime(df["timestamp"], utc=True, errors="coerce").dt.tz_convert(IST)
        )
        df = df.dropna(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
    with _CSV_CACHE_LOCK:
        _CSV_CACHE[str(path)] = (mtime, df.copy())
    return df


def local_symbol_df(symbol: str, prefer_intraday: bool = True) -> tuple[pd.DataFrame, str]:
    """Read the locally cached OHLCV CSV for a symbol (zero network calls)."""
    if not symbol or not DATA_DIR.exists():
        return pd.DataFrame(), ""
    sym = str(symbol).strip().upper()
    candidates = (
        [(DATA_DIR / f"{sym}_minutes5.csv", "5m"), (DATA_DIR / f"{sym}_days1.csv", "1D")]
        if prefer_intraday
        else [(DATA_DIR / f"{sym}_days1.csv", "1D"), (DATA_DIR / f"{sym}_minutes5.csv", "5m")]
    )
    for path, tf_label in candidates:
        if path.exists():
            df = _read_cached_csv(path)
            if df is not None:
                return df, tf_label
    for extra in sorted(DATA_DIR.glob(f"{sym}_*.csv")):
        df = _read_cached_csv(extra)
        if df is not None:
            tf_tag = extra.stem.replace(f"{sym}_", "")
            return df, tf_tag
    return pd.DataFrame(), ""


def svg_sparkline(values: Iterable[float], width: int = 112, height: int = 34) -> str:
    """Inline SVG area+line sparkline for the market-pulse cards."""
    pts = [float(v) for v in values if pd.notna(v)]
    if len(pts) < 2:
        return ""
    lo, hi = min(pts), max(pts)
    span = (hi - lo) if hi > lo else 1.0
    pad = 3.0
    inner_h = height - 2 * pad
    step_x = width / max(len(pts) - 1, 1)
    coords = []
    for idx, val in enumerate(pts):
        x = round(idx * step_x, 1)
        y = round(pad + inner_h * (1.0 - (val - lo) / span), 1)
        coords.append((x, y))
    is_up = pts[-1] >= pts[0]
    stroke = "#10b981" if is_up else "#f43f5e"
    fill = "rgba(16,185,129,0.18)" if is_up else "rgba(244,63,94,0.18)"
    poly = " ".join(f"{x},{y}" for x, y in coords)
    area = f"0,{height} {poly} {coords[-1][0]},{height}"
    last_x, last_y = coords[-1]
    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        'style="overflow:visible;display:block;" aria-hidden="true">'
        f'<polygon points="{area}" fill="{fill}" />'
        f'<polyline points="{poly}" fill="none" stroke="{stroke}" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round" />'
        f'<circle cx="{last_x}" cy="{last_y}" r="2.5" fill="{stroke}" />'
        "</svg>"
    )


def symbol_snapshot(symbol: str) -> dict:
    """Last cached price / day move / range position + sparkline for a symbol."""
    df, tf_label = local_symbol_df(symbol, prefer_intraday=True)
    if df.empty:
        return {"symbol": symbol, "cached": False}

    if "timestamp" in df.columns and tf_label == "5m":
        last_day = df["timestamp"].dt.date.max()
        day_df = df[df["timestamp"].dt.date == last_day]
        if len(day_df) >= 3:
            ref_open = float(day_df["open"].iloc[0])
            last_close = float(day_df["close"].iloc[-1])
            hi = float(day_df["high"].max())
            lo = float(day_df["low"].min())
            spark_vals = day_df["close"].tail(36).tolist()
            date_str = str(last_day)
        else:
            tail = df.tail(36)
            ref_open = float(tail["open"].iloc[0])
            last_close = float(tail["close"].iloc[-1])
            hi = float(tail["high"].max())
            lo = float(tail["low"].min())
            spark_vals = tail["close"].tolist()
            date_str = str(df["timestamp"].iloc[-1])[:10]
    else:
        tail = df.tail(30)
        ref_open = float(tail["close"].iloc[-2]) if len(tail) >= 2 else float(tail["open"].iloc[0])
        last_close = float(tail["close"].iloc[-1])
        hi = float(tail["high"].tail(5).max())
        lo = float(tail["low"].tail(5).min())
        spark_vals = tail["close"].tolist()
        date_str = str(df["timestamp"].iloc[-1])[:10] if "timestamp" in df.columns else ""

    chg_pct = ((last_close - ref_open) / ref_open * 100.0) if ref_open else 0.0
    pos_pct = ((last_close - lo) / (hi - lo) * 100.0) if hi > lo else 50.0
    return {
        "symbol": symbol,
        "cached": True,
        "tf": tf_label,
        "close": last_close,
        "chg_pct": chg_pct,
        "high": hi,
        "low": lo,
        "pos_pct": min(max(pos_pct, 4.0), 96.0),
        "spark_svg": svg_sparkline(spark_vals),
        "date": date_str,
        "rows": len(df),
    }


def timeframe_label(interval: Any, unit: str) -> str:
    suffixes = {"minutes": "m", "hours": "h", "days": "D", "weeks": "W", "months": "M"}
    try:
        value = int(interval)
    except (TypeError, ValueError):
        value = interval
    return f"{value}{suffixes.get(str(unit), str(unit))}"


def watchlist_with_status() -> list[dict]:
    """Watchlist symbols plus cached snapshot / resolution state."""
    from services.store import load_watchlist

    resolver = get_resolver()
    out = []
    for symbol in load_watchlist():
        key = resolver.resolve(symbol)
        snap = symbol_snapshot(symbol)
        out.append({"symbol": symbol, "resolved": bool(key), "snap": snap})
    return out
