# Extracted from services/store.py — watchlist persistence.
# Restore into services/store.py at the [inactive:store-feature-state] anchor.
# ── Watchlist ───────────────────────────────────────────────────────────


def load_watchlist() -> list[str]:
    """Current watchlist (missing/corrupt file falls back to the defaults)."""
    data = read_json(WATCHLIST_FILE, None)
    if not isinstance(data, list):
        return list(DEFAULT_WATCHLIST)
    seen: list[str] = []
    for raw in data:
        symbol = str(raw or "").strip().upper()
        if symbol and symbol not in seen:
            seen.append(symbol)
    return seen


def save_watchlist(symbols: list[str]) -> list[str]:
    """Replace the watchlist atomically and return the cleaned list."""
    cleaned: list[str] = []
    for raw in symbols:
        symbol = str(raw or "").strip().upper()
        if symbol and symbol not in cleaned:
            cleaned.append(symbol)
    write_json(WATCHLIST_FILE, cleaned)
    return cleaned


def add_watchlist_symbols(symbols: list[str]) -> dict:
    """Add many symbols at once, respecting MAX_WATCHLIST."""
    current = load_watchlist()
    candidates: list[str] = []
    for raw in symbols:
        for token in str(raw).replace(",", "\n").splitlines():
            symbol = token.strip().upper()
            if symbol and symbol not in current and symbol not in candidates:
                candidates.append(symbol)
    free = max(0, MAX_WATCHLIST - len(current))
    added = candidates[:free]
    skipped = candidates[free:]
    if added:
        save_watchlist(current + added)
    return {"added": added, "skipped": skipped, "watchlist": load_watchlist()}


def remove_watchlist_symbols(symbols: list[str]) -> list[str]:
    drop = {str(s).strip().upper() for s in symbols}
    return save_watchlist([s for s in load_watchlist() if s.upper() not in drop])
