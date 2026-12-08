# Extracted from services/store.py — manual instrument keys + Chartink UI state.
# Restore into services/store.py at the [inactive:store-feature-state] anchor.
# ── Manual instrument keys ──────────────────────────────────────────────


def load_manual_keys() -> dict:
    data = read_json(MANUAL_KEYS_FILE, {})
    return {str(k).upper(): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def save_manual_keys(keys: dict) -> None:
    write_json(MANUAL_KEYS_FILE, keys)


# ── Chartink UI state (last sync + undo) ────────────────────────────────


def save_chartink_state(state: dict) -> None:
    write_json(CHARTINK_UI_FILE, state)


def load_chartink_state() -> dict | None:
    data = read_json(CHARTINK_UI_FILE, None)
    return data if isinstance(data, dict) else None


def clear_chartink_state() -> None:
    try:
        CHARTINK_UI_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def last_chartink_sync_label() -> str:
    """'22 Nov 10:12' from the latest log entry, or ''."""
    from config import CHARTINK_SYNC_LOG_FILE

    history = read_json(CHARTINK_SYNC_LOG_FILE, [])
    if not isinstance(history, list) or not history:
        return ""
    stamp = history[-1].get("synced_at") if isinstance(history[-1], dict) else None
    if not stamp:
        return ""
    try:
        return datetime.fromisoformat(str(stamp)).strftime("%d %b %H:%M")
    except ValueError:
        return str(stamp)[:16]
