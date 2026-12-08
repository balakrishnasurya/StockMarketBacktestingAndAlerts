# Extracted from services/store.py — tracked strategy ids + journal notional.
# Restore into services/store.py at the [inactive:store-strategy-helpers] anchor.
def tracked_strategy_ids() -> list[str]:
    """Strategy ids the scanner should evaluate."""
    from strategies import list_strategies

    all_ids = [sid for sid, _ in list_strategies()]
    settings = load_settings()
    if settings.get("scan_all_engines"):
        return all_ids
    chosen = [sid for sid in settings.get("tracked_strategies", []) if sid in all_ids]
    return chosen or [settings.get("engine") or all_ids[0]]


def journal_notional() -> float:
    return float(load_settings().get("notional") or DEFAULT_NOTIONAL)
