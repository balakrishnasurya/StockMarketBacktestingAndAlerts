"""Curated Phase-1 level store for the NIFTY desk.

The automatic ladder is produced by :class:`nifty_three_phase.LadderBuilder`.
This module keeps a *second*, user-editable ladder per session:

* it is seeded from that session's auto ladder the first time the curated
  track is needed;
* every level can be locked, re-priced, re-tagged or annotated;
* manual levels can be added, auto levels can be removed (and restored);
* ``sync_session`` pulls new auto levels in without touching locked or
  edited ones;
* ``reset_session`` throws the session away and lets the next request seed
  it again.

Nothing here imports Flask. All writes are atomic and guarded by a process
lock, and every mutation bumps a store-wide revision that the desk uses as
part of its Phase-2 cache key (so an edit invalidates the cached run).
"""
from __future__ import annotations

import math
import threading
import uuid
from datetime import date, datetime
from typing import Any, Iterable, Mapping, Sequence

from config import STATE_DIR
from nifty_three_phase import Ladder, Level
from services.common import iso, ist_now, read_json, write_json

LEVELS_STORE_FILE = STATE_DIR / "nifty_levels.json"

STORE_VERSION = 1
MAX_SESSIONS = 30
MAX_LEVELS = 40

# Reject two levels at (almost) the same price; warn when a manual level is
# closer than the auto builder's own minimum gap.
DUPLICATE_TOL = 1.0
AUTO_GAP_WARN = 100.0

# A level must sit within ±10% of spot.
VIEW_BAND_PCT = 0.10

MANUAL_TAG = "MAN"

TRACK_AUTO = "auto"
TRACK_CURATED = "curated"
TRACKS = (TRACK_AUTO, TRACK_CURATED)
DEFAULT_TRACKS = (TRACK_AUTO,)

_LEVELS_LOCK = threading.RLock()


# ─────────────────────────────────────────────────────────────────────────────
# Small helpers
# ─────────────────────────────────────────────────────────────────────────────


def normalise_session(value: Any) -> str:
    """Return ``YYYY-MM-DD`` for a date/datetime/string."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value or "").strip()[:10]


def normalise_tracks(value: Any) -> list[str]:
    """Sanitise the enabled-track list (never empty, auto by default)."""
    if isinstance(value, str):
        raw: Iterable[Any] = value.replace(";", ",").split(",")
    elif isinstance(value, (list, tuple, set)):
        raw = value
    else:
        raw = []
    tracks: list[str] = []
    for item in raw:
        key = str(item or "").strip().lower()
        if key in TRACKS and key not in tracks:
            tracks.append(key)
    if not tracks:
        tracks = [TRACK_AUTO]
    return tracks


def _now() -> datetime:
    return ist_now()


def _empty_store() -> dict:
    return {"version": STORE_VERSION, "revision": 0, "sessions": {}}


def _load_store() -> dict:
    data = read_json(LEVELS_STORE_FILE, {})
    store = _empty_store()
    if not isinstance(data, dict):
        return store
    sessions = data.get("sessions")
    if isinstance(sessions, dict):
        store["sessions"] = {
            normalise_session(key): value
            for key, value in sessions.items()
            if isinstance(value, dict) and normalise_session(key)
        }
    try:
        store["revision"] = max(0, int(data.get("revision") or 0))
    except (TypeError, ValueError):
        store["revision"] = 0
    return store


def _save_store(store: dict) -> None:
    store["version"] = STORE_VERSION
    write_json(LEVELS_STORE_FILE, store)


def _bump(store: dict) -> int:
    store["revision"] = int(store.get("revision") or 0) + 1
    return int(store["revision"])


def _trim(store: dict) -> None:
    sessions = store.get("sessions")
    if not isinstance(sessions, dict):
        store["sessions"] = {}
        return
    for old in sorted(sessions)[:-MAX_SESSIONS]:
        sessions.pop(old, None)


def current_revision() -> int:
    """Store-wide revision used in the Phase-2 cache key."""
    return int(_load_store().get("revision") or 0)


def _session_entry(store: dict, session: str, *, create: bool = False) -> dict | None:
    entry = store["sessions"].get(session)
    if isinstance(entry, dict):
        if not isinstance(entry.get("levels"), list):
            entry["levels"] = []
        if not isinstance(entry.get("removed"), list):
            entry["removed"] = []
        return entry
    if not create:
        return None
    entry = {
        "seeded": False,
        "seeded_at": None,
        "updated_at": iso(_now()),
        "levels": [],
        "removed": [],
    }
    store["sessions"][session] = entry
    return entry


def _auto_origin_id(level: Level) -> str:
    return f"{level.tag}|{float(level.price):.2f}|{int(level.depth)}"


def _auto_row(level: Level) -> dict:
    origin_id = _auto_origin_id(level)
    return {
        "id": f"a|{origin_id}",
        "price": round(float(level.price), 2),
        "tag": str(level.tag or ""),
        "depth": int(level.depth),
        "touches": int(level.touches),
        "major": bool(level.major),
        "origin": TRACK_AUTO,
        "origin_id": origin_id,
        "origin_price": round(float(level.price), 2),
        "locked": False,
        "note": "",
    }


def _row_to_level(row: Mapping[str, Any]) -> Level:
    try:
        price = float(row.get("price"))
    except (TypeError, ValueError):
        price = float("nan")
    origin_price = row.get("origin_price")
    return Level(
        price=price,
        tag=str(row.get("tag") or ""),
        depth=int(row.get("depth") or -1),
        touches=int(row.get("touches") or 0),
        major=bool(row.get("major")),
        id=str(row.get("id") or ""),
        source=TRACK_CURATED,
        origin=str(row.get("origin") or "manual"),
        origin_id=(
            str(row.get("origin_id"))
            if row.get("origin_id") not in (None, "")
            else None
        ),
        origin_price=(
            float(origin_price)
            if isinstance(origin_price, (int, float)) and math.isfinite(origin_price)
            else None
        ),
        locked=bool(row.get("locked")),
        note=str(row.get("note") or ""),
    )


def _valid_rows(entry: Mapping[str, Any] | None) -> list[dict]:
    if not isinstance(entry, Mapping):
        return []
    rows = entry.get("levels")
    if not isinstance(rows, list):
        return []
    clean: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            price = float(row.get("price"))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(price) or price <= 0:
            continue
        clean.append(row)
    clean.sort(key=lambda item: float(item.get("price") or 0.0))
    return clean


def _auto_by_origin(ladder: Ladder | None) -> dict[str, Level]:
    if ladder is None:
        return {}
    return {_auto_origin_id(level): level for level in ladder.levels}


def _match_auto(
    row: Mapping[str, Any],
    by_origin: Mapping[str, Level],
    auto_levels: Iterable[Level],
) -> Level | None:
    """Match a curated row to the current auto ladder.

    Prefer the stored fingerprint (exact), fall back to the nearest auto level
    within the merge tolerance so a small auto rebuild cannot detach a row.
    """
    origin_id = str(row.get("origin_id") or "")
    if origin_id and origin_id in by_origin:
        return by_origin[origin_id]
    try:
        price = float(row.get("price"))
    except (TypeError, ValueError):
        return None
    best: Level | None = None
    best_dist = 30.0
    for level in auto_levels:
        dist = abs(float(level.price) - price)
        if dist <= best_dist:
            best = level
            best_dist = dist
    return best


def _edited(row: Mapping[str, Any]) -> bool:
    if str(row.get("origin") or "") != TRACK_AUTO:
        return False
    try:
        return abs(float(row.get("price")) - float(row.get("origin_price"))) > 0.001
    except (TypeError, ValueError):
        return False


def _auto_gap(row: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> float | None:
    try:
        price = float(row.get("price"))
    except (TypeError, ValueError):
        return None
    gaps = [
        abs(price - float(other.get("price")))
        for other in rows
        if other is not row and other.get("id") != row.get("id")
    ]
    return min(gaps) if gaps else None


def _validate_price(
    price: Any, spot: float | None = None
) -> tuple[float | None, str | None]:
    try:
        value = float(price)
    except (TypeError, ValueError):
        return None, "Price must be a number."
    if not math.isfinite(value) or value <= 0:
        return None, "Price must be a positive, finite number."
    if spot is not None and math.isfinite(float(spot)) and float(spot) > 0:
        limit = float(spot) * VIEW_BAND_PCT
        if abs(value - float(spot)) > limit:
            return None, (
                f"Price must be within {VIEW_BAND_PCT:.0%} of spot "
                f"({float(spot):,.2f})."
            )
    return round(value, 2), None


def _find_row(entry: Mapping[str, Any], level_id: str) -> dict | None:
    target = str(level_id or "")
    for row in _valid_rows(entry):
        if str(row.get("id") or "") == target:
            return row
    return None


def _duplicate(
    price: float, rows: Sequence[Mapping[str, Any]], ignore_id: str | None = None
) -> Mapping[str, Any] | None:
    for row in rows:
        if ignore_id and str(row.get("id")) == str(ignore_id):
            continue
        try:
            if abs(float(row.get("price")) - price) < DUPLICATE_TOL:
                return row
        except (TypeError, ValueError):
            continue
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Seeding / reading
# ─────────────────────────────────────────────────────────────────────────────


def _seed_rows(auto_ladder: Ladder) -> list[dict]:
    return [_auto_row(level) for level in auto_ladder.levels]


def seed_session(
    session_date: Any,
    auto_ladder: Ladder | None,
    *,
    force: bool = False,
) -> dict:
    """Seed the curated ladder for a session from the auto ladder.

    Idempotent unless ``force`` is set. An entry is only considered seeded
    once it actually holds auto levels (an empty auto ladder leaves it
    unseeded so a later request can try again).
    """
    session = normalise_session(session_date)
    with _LEVELS_LOCK:
        store = _load_store()
        entry = _session_entry(store, session, create=True)
        assert entry is not None
        rows = _seed_rows(auto_ladder) if auto_ladder is not None else []
        if not force:
            if entry.get("seeded"):
                return {
                    "ok": True,
                    "session": session,
                    "seeded": True,
                    "revision": int(store.get("revision") or 0),
                    "created": False,
                }
            if not rows:
                return {
                    "ok": True,
                    "session": session,
                    "seeded": False,
                    "revision": int(store.get("revision") or 0),
                    "created": False,
                }
        entry["levels"] = rows
        entry["removed"] = []
        entry["seeded"] = bool(rows)
        entry["seeded_at"] = iso(_now()) if rows else None
        entry["updated_at"] = iso(_now())
        revision = _bump(store)
        _trim(store)
        _save_store(store)
        return {
            "ok": True,
            "session": session,
            "seeded": bool(rows),
            "revision": revision,
            "created": True,
        }


def _ensure_seeded(session: str, auto_ladder: Ladder | None) -> tuple[dict | None, bool]:
    """Return (entry, changed). Seeds only when needed."""
    if auto_ladder is None or not auto_ladder.levels:
        with _LEVELS_LOCK:
            store = _load_store()
            entry = _session_entry(store, session, create=False)
            if entry is not None and entry.get("seeded"):
                return entry, False
            return None, False
    with _LEVELS_LOCK:
        store = _load_store()
        entry = _session_entry(store, session, create=True)
        if entry is not None and entry.get("seeded"):
            return entry, False
        rows = _seed_rows(auto_ladder)
        assert entry is not None
        entry["levels"] = rows
        entry["removed"] = []
        entry["seeded"] = True
        entry["seeded_at"] = iso(_now())
        entry["updated_at"] = iso(_now())
        _bump(store)
        _trim(store)
        _save_store(store)
        return entry, True


def curated_ladder(
    session_date: Any, auto_ladder: Ladder | None
) -> Ladder | None:
    """Materialise the curated ladder for a session (seeding on first use)."""
    if auto_ladder is None:
        return None
    session = normalise_session(session_date)
    entry, _ = _ensure_seeded(session, auto_ladder)
    rows = _valid_rows(entry)
    levels = [_row_to_level(row) for row in rows]
    return Ladder(
        levels=levels,
        aux=[],
        close=float(auto_ladder.close),
        built_at=auto_ladder.built_at,
        tree_count=int(auto_ladder.tree_count),
        anchors=auto_ladder.anchors,
    )


def _auto_payload_level(level: Level) -> dict:
    origin_id = _auto_origin_id(level)
    return {
        "id": f"a|{origin_id}",
        "price": round(float(level.price), 2),
        "tag": str(level.tag or ""),
        "depth": int(level.depth),
        "touches": int(level.touches),
        "major": bool(level.major),
        "origin": TRACK_AUTO,
        "origin_id": origin_id,
        "origin_price": round(float(level.price), 2),
        "locked": False,
        "note": "",
        "source": TRACK_AUTO,
        "edited": False,
    }


def _curated_payload_level(row: Mapping[str, Any]) -> dict:
    return {
        "id": str(row.get("id") or ""),
        "price": round(float(row.get("price") or 0.0), 2),
        "tag": str(row.get("tag") or ""),
        "depth": int(row.get("depth") or -1),
        "touches": int(row.get("touches") or 0),
        "major": bool(row.get("major")),
        "origin": str(row.get("origin") or "manual"),
        "origin_id": row.get("origin_id"),
        "origin_price": row.get("origin_price"),
        "locked": bool(row.get("locked")),
        "note": str(row.get("note") or ""),
        "source": TRACK_CURATED,
        "edited": _edited(row),
    }


def _removed_payload(row: Mapping[str, Any]) -> dict:
    origin_id = str(row.get("origin_id") or "")
    return {
        "id": f"r|{origin_id}",
        "origin_id": origin_id,
        "price": round(float(row.get("price") or 0.0), 2),
        "tag": str(row.get("tag") or ""),
        "origin": TRACK_AUTO,
        "source": TRACK_CURATED,
    }


def levels_state(
    session_date: Any,
    auto_ladder: Ladder | None,
    spot: float | None = None,
) -> dict:
    """Both ladders plus counts, for the Phase-1 editor payload."""
    session = normalise_session(session_date)
    entry, _ = _ensure_seeded(session, auto_ladder)
    store = _load_store()
    auto_levels = list(auto_ladder.levels) if auto_ladder is not None else []
    curated_rows = _valid_rows(entry)
    removed = [
        row
        for row in (entry.get("removed") if isinstance(entry, Mapping) else [])
        if isinstance(row, dict)
    ]
    auto_items = [_auto_payload_level(level) for level in auto_levels]
    curated_items = [_curated_payload_level(row) for row in curated_rows]
    manual = sum(1 for row in curated_rows if str(row.get("origin")) == "manual")
    locked = sum(1 for row in curated_rows if row.get("locked"))
    edited = sum(1 for row in curated_rows if _edited(row))
    return {
        "session": session,
        "revision": int(store.get("revision") or 0),
        "seeded": bool(entry.get("seeded")) if isinstance(entry, Mapping) else False,
        "seeded_at": entry.get("seeded_at") if isinstance(entry, Mapping) else None,
        "spot": round(float(spot), 2)
        if isinstance(spot, (int, float)) and math.isfinite(float(spot))
        else None,
        "auto": {"count": len(auto_items), "items": auto_items},
        "curated": {
            "count": len(curated_items),
            "items": curated_items,
            "removed": [_removed_payload(row) for row in removed],
            "seeded": bool(entry.get("seeded")) if isinstance(entry, Mapping) else False,
        },
        "counts": {
            "auto": len(auto_items),
            "curated": len(curated_items),
            "manual": manual,
            "locked": locked,
            "edited": edited,
            "removed": len(removed),
        },
    }


# ─────────────────────────────────────────────────────────────────────────────
# Mutations
# ─────────────────────────────────────────────────────────────────────────────


def _result(
    store: dict, session: str, **extra: Any
) -> dict:
    payload = {
        "ok": True,
        "session": session,
        "revision": int(store.get("revision") or 0),
    }
    payload.update(extra)
    return payload


def _fail(error: str) -> dict:
    return {"ok": False, "error": str(error)}


def lock_level(session_date: Any, level_id: str, locked: bool) -> dict:
    session = normalise_session(session_date)
    with _LEVELS_LOCK:
        store = _load_store()
        entry = _session_entry(store, session, create=False)
        if entry is None or not entry.get("seeded"):
            return _fail("Curated levels are not seeded for this session.")
        row = _find_row(entry, level_id)
        if row is None:
            return _fail("Level not found.")
        row["locked"] = bool(locked)
        entry["updated_at"] = iso(_now())
        _bump(store)
        _save_store(store)
        return _result(store, session, level=_curated_payload_level(row))


def update_level(
    session_date: Any,
    level_id: str,
    *,
    price: Any = None,
    tag: str | None = None,
    note: str | None = None,
    spot: float | None = None,
) -> dict:
    session = normalise_session(session_date)
    with _LEVELS_LOCK:
        store = _load_store()
        entry = _session_entry(store, session, create=False)
        if entry is None or not entry.get("seeded"):
            return _fail("Curated levels are not seeded for this session.")
        row = _find_row(entry, level_id)
        if row is None:
            return _fail("Level not found.")
        if row.get("locked"):
            return _fail("Unlock the level before editing it.")

        rows = _valid_rows(entry)
        warning = None
        if price is not None:
            value, error = _validate_price(price, spot)
            if error:
                return _fail(error)
            duplicate = _duplicate(value, rows, ignore_id=level_id)
            if duplicate is not None:
                return _fail(
                    f"Another level is already at {float(duplicate.get('price')):,.2f}."
                )
            row["price"] = value
            gap = _auto_gap(row, rows)
            if gap is not None and gap < AUTO_GAP_WARN:
                warning = f"Only {gap:,.0f} pts from the next level."
        if tag is not None:
            clean_tag = str(tag or "").strip().upper()[:8]
            row["tag"] = clean_tag or str(row.get("tag") or MANUAL_TAG)
        if note is not None:
            row["note"] = str(note or "").strip()[:120]
        entry["updated_at"] = iso(_now())
        _bump(store)
        _save_store(store)
        return _result(
            store,
            session,
            level=_curated_payload_level(row),
            warning=warning,
        )


def add_level(
    session_date: Any,
    price: Any,
    *,
    tag: str | None = None,
    note: str = "",
    spot: float | None = None,
) -> dict:
    session = normalise_session(session_date)
    with _LEVELS_LOCK:
        store = _load_store()
        entry = _session_entry(store, session, create=False)
        if entry is None or not entry.get("seeded"):
            return _fail("Curated levels are not seeded for this session.")
        rows = _valid_rows(entry)
        if len(rows) >= MAX_LEVELS:
            return _fail(f"At most {MAX_LEVELS} curated levels are allowed.")
        value, error = _validate_price(price, spot)
        if error:
            return _fail(error)
        duplicate = _duplicate(value, rows)
        if duplicate is not None:
            return _fail(
                f"Another level is already at {float(duplicate.get('price')):,.2f}."
            )
        row = {
            "id": f"m|{uuid.uuid4().hex[:10]}",
            "price": value,
            "tag": (str(tag or "").strip().upper()[:8] or MANUAL_TAG),
            "depth": -1,
            "touches": 0,
            "major": False,
            "origin": "manual",
            "origin_id": None,
            "origin_price": None,
            "locked": False,
            "note": str(note or "").strip()[:120],
        }
        entry["levels"] = rows + [row]
        entry["updated_at"] = iso(_now())
        _bump(store)
        _save_store(store)
        gap = _auto_gap(row, rows)
        warning = (
            f"Only {gap:,.0f} pts from the next level."
            if gap is not None and gap < AUTO_GAP_WARN
            else None
        )
        return _result(
            store,
            session,
            level=_curated_payload_level(row),
            warning=warning,
        )


def remove_level(session_date: Any, level_id: str) -> dict:
    session = normalise_session(session_date)
    with _LEVELS_LOCK:
        store = _load_store()
        entry = _session_entry(store, session, create=False)
        if entry is None or not entry.get("seeded"):
            return _fail("Curated levels are not seeded for this session.")
        row = _find_row(entry, level_id)
        if row is None:
            return _fail("Level not found.")
        rows = [
            item
            for item in _valid_rows(entry)
            if str(item.get("id")) != str(level_id)
        ]
        entry["levels"] = rows
        if str(row.get("origin")) == TRACK_AUTO and row.get("origin_id"):
            removed = [
                item
                for item in entry.get("removed", [])
                if isinstance(item, dict)
                and str(item.get("origin_id")) != str(row.get("origin_id"))
            ]
            removed.append(
                {
                    "origin_id": str(row.get("origin_id")),
                    "price": float(row.get("price") or 0.0),
                    "tag": str(row.get("tag") or ""),
                }
            )
            entry["removed"] = removed
        entry["updated_at"] = iso(_now())
        _bump(store)
        _save_store(store)
        return _result(store, session, removed=_removed_payload(row))


def restore_level(
    session_date: Any,
    level_id: str,
    auto_ladder: Ladder | None = None,
) -> dict:
    """Put a removed auto level back into the curated ladder."""
    session = normalise_session(session_date)
    with _LEVELS_LOCK:
        store = _load_store()
        entry = _session_entry(store, session, create=False)
        if entry is None or not entry.get("seeded"):
            return _fail("Curated levels are not seeded for this session.")
        target = str(level_id or "")
        removed = [
            item for item in entry.get("removed", []) if isinstance(item, dict)
        ]
        match = next(
            (
                item
                for item in removed
                if f"r|{item.get('origin_id')}" == target
                or str(item.get("origin_id")) == target
            ),
            None,
        )
        if match is None:
            return _fail("Removed level not found.")
        entry["removed"] = [
            item for item in removed if item is not match
        ]
        origin_id = str(match.get("origin_id") or "")
        level: Level | None = None
        if auto_ladder is not None:
            level = _auto_by_origin(auto_ladder).get(origin_id)
            if level is None:
                level = _match_auto(
                    {"origin_id": origin_id, "price": match.get("price")},
                    _auto_by_origin(auto_ladder),
                    auto_ladder.levels,
                )
        rows = _valid_rows(entry)
        restored = None
        if level is not None:
            row = _auto_row(level)
            if _duplicate(row["price"], rows) is None:
                rows.append(row)
                restored = row
        entry["levels"] = rows
        entry["updated_at"] = iso(_now())
        _bump(store)
        _save_store(store)
        return _result(
            store,
            session,
            level=_curated_payload_level(restored) if restored else None,
        )


def sync_session(session_date: Any, auto_ladder: Ladder | None) -> dict:
    """Merge new auto levels into the curated set.

    Locked and edited levels are never moved or removed. Untouched auto-origin
    levels follow their auto counterpart; auto levels that disappeared drop out
    unless they are locked/edited. Explicitly removed auto levels stay removed
    until restored.
    """
    session = normalise_session(session_date)
    if auto_ladder is None:
        return _fail("No auto ladder is available for this session.")
    with _LEVELS_LOCK:
        store = _load_store()
        entry = _session_entry(store, session, create=False)
        if entry is None or not entry.get("seeded"):
            return seed_session(session, auto_ladder, force=True)
        rows = _valid_rows(entry)
        auto_levels = list(auto_ladder.levels)
        by_origin = _auto_by_origin(auto_ladder)
        removed_ids = {
            str(item.get("origin_id"))
            for item in entry.get("removed", [])
            if isinstance(item, dict)
        }
        matched: set[str] = set()
        kept: list[dict] = []
        added = 0
        updated = 0
        removed = 0
        dirty = False

        for row in rows:
            if str(row.get("origin")) != TRACK_AUTO:
                kept.append(row)
                continue
            src = _match_auto(row, by_origin, auto_levels)
            if src is None:
                if row.get("locked") or _edited(row):
                    kept.append(row)
                else:
                    removed += 1
                    dirty = True
                continue
            origin_id = _auto_origin_id(src)
            matched.add(origin_id)
            if not row.get("locked"):
                edited = _edited(row)
                if not edited:
                    new_price = round(float(src.price), 2)
                    try:
                        same = abs(float(row.get("price")) - new_price) < 0.001
                    except (TypeError, ValueError):
                        same = False
                    if not same or row.get("origin_id") != origin_id:
                        # Untouched rows follow their auto counterpart, but a
                        # user edit is never overwritten.
                        row["price"] = new_price
                        row["origin_price"] = new_price
                        row["tag"] = str(src.tag or row.get("tag") or "")
                        row["depth"] = int(src.depth)
                        row["touches"] = int(src.touches)
                        row["major"] = bool(src.major)
                        updated += 1
                        dirty = True
                    if row.get("origin_id") != origin_id:
                        row["origin_id"] = origin_id
                elif row.get("origin_id") != origin_id:
                    # Keep the edited price/tag, adopt the new fingerprint so
                    # the next sync can still find it.
                    row["origin_id"] = origin_id
                    dirty = True
            kept.append(row)

        for origin_id, src in by_origin.items():
            if origin_id in matched or origin_id in removed_ids:
                continue
            kept.append(_auto_row(src))
            added += 1
            dirty = True

        kept.sort(key=lambda item: float(item.get("price") or 0.0))
        changed = dirty or len(kept) != len(rows)
        if changed:
            entry["levels"] = kept
            entry["updated_at"] = iso(_now())
            _bump(store)
            _save_store(store)
        return _result(
            store,
            session,
            added=added,
            updated=updated,
            removed=removed,
            count=len(kept),
        )


def reset_session(session_date: Any) -> dict:
    """Discard the curated set; the next request seeds it from auto again."""
    session = normalise_session(session_date)
    with _LEVELS_LOCK:
        store = _load_store()
        existed = store["sessions"].pop(session, None) is not None
        _bump(store)
        _trim(store)
        _save_store(store)
        return _result(store, session, existed=existed)


__all__ = [
    "AUTO_GAP_WARN",
    "DEFAULT_TRACKS",
    "DUPLICATE_TOL",
    "LEVELS_STORE_FILE",
    "MANUAL_TAG",
    "MAX_LEVELS",
    "STORE_VERSION",
    "TRACKS",
    "TRACK_AUTO",
    "TRACK_CURATED",
    "VIEW_BAND_PCT",
    "add_level",
    "curated_ladder",
    "current_revision",
    "levels_state",
    "lock_level",
    "normalise_session",
    "normalise_tracks",
    "remove_level",
    "reset_session",
    "restore_level",
    "seed_session",
    "sync_session",
    "update_level",
]
