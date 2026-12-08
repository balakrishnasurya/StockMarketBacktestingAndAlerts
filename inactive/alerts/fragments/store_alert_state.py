# Extracted from services/store.py — alert history + last scan snapshot.
# Restore into services/store.py at the [inactive:store-feature-state] anchor.
# ── Alert history ───────────────────────────────────────────────────────


def load_alert_history() -> list[dict]:
    data = read_json(ALERT_HISTORY_FILE, [])
    if not isinstance(data, list):
        return []
    return [item for item in data[-ALERT_HISTORY_LIMIT:] if isinstance(item, dict)]


def save_alert_history(history: list[dict]) -> None:
    write_json(ALERT_HISTORY_FILE, history[-ALERT_HISTORY_LIMIT:])


def append_alert_history(new_items: list[dict]) -> int:
    """Append de-duplicated alerts; returns how many were added."""
    history = load_alert_history()
    existing = {
        (h.get("symbol"), h.get("strategy"), h.get("side"), str(h.get("candle_time")))
        for h in history
    }
    added = 0
    for item in new_items:
        key = (
            item.get("symbol"),
            item.get("strategy"),
            item.get("side"),
            str(item.get("candle_time")),
        )
        if key in existing:
            continue
        history.append(item)
        existing.add(key)
        added += 1
    if added:
        save_alert_history(history)
    return added


# ── Last scan snapshot (survives a page refresh in Flask) ──────────────


def save_last_scan(payload: dict) -> None:
    write_json(LAST_SCAN_FILE, payload)


def load_last_scan() -> dict | None:
    data = read_json(LAST_SCAN_FILE, None)
    return data if isinstance(data, dict) else None
