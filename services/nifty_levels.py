"""Curated Phase-1 level store for the NIFTY desk.

The automatic ladder is produced by :class:`nifty_three_phase.LadderBuilder`.
Live Desk and Replay Studio share an explicitly saved ladder, initially empty. Auto levels
are imported only at the user's request; saved prices persist unchanged across
sessions. Legacy chosen rows are retained without copying untouched Auto seeds.

Legacy session ladders are retained for migration and archive compatibility:

* it is seeded from that session's auto ladder the first time the curated
  track is needed;
* every level can be locked, re-priced, re-tagged or annotated;
* manual, locked and re-priced levels are carried into the next session's
  first seed (``carry`` / ``carried_from`` describe that on each row);
* manual levels can be added, auto levels can be removed (and restored);
* ``sync_session`` pulls new auto levels in without touching locked or
  edited rows;
* ``reset_session`` keeps locked, manual and explicitly carried rows and
  lets the next request re-seed the Auto rows around them.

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
from services.common import StateReadError, iso, ist_now, read_json, write_json

LEVELS_STORE_FILE = STATE_DIR / "nifty_levels.json"

STORE_VERSION = 2
MAX_SESSIONS = 30
MAX_LEVELS = 40

# Reject two levels at (almost) the same price; warn when a manual level is
# closer than the auto builder's own minimum gap.
DUPLICATE_TOL = 1.0
AUTO_GAP_WARN = 100.0

# A level must sit within ±10% of spot.
VIEW_BAND_PCT = 0.10

MANUAL_TAG = "MAN"

# Stored tags/notes are exported to CSV, so a leading spreadsheet formula
# character is neutralised with an apostrophe (A15).
FORMULA_PREFIXES = ("=", "+", "-", "@")

# Surfaced when a mutation could not be persisted (S2).
SAVE_FAILED = "Could not save the level store. Please retry."

# Surfaced by read paths when the automatic seed could not be persisted (D3).
SEED_FAILED = (
    "Could not save the level store; curated levels were not seeded and will "
    "be retried on the next refresh."
)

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


def _clean_text(value: Any, limit: int, *, upper: bool = False) -> str:
    """Strip control characters / formula prefixes from a stored tag or note.

    Tags and notes end up in the CSV export, so a leading ``= + - @`` would be
    evaluated as a spreadsheet formula (A15).
    """
    text = str(value or "").strip()
    if upper:
        text = text.upper()
    text = "".join(ch for ch in text if ch.isprintable() or ch == " ")[:limit].strip()
    if text[:1] in FORMULA_PREFIXES:
        text = "'" + text[: max(limit - 1, 0)]
    return text


def _same_price(first: Any, second: Any, tolerance: float = 0.001) -> bool:
    """True when two stored prices are identical to storage precision."""
    try:
        return abs(float(first) - float(second)) <= tolerance
    except (TypeError, ValueError, OverflowError):
        return False


def _empty_store() -> dict:
    return {"version": STORE_VERSION, "revision": 0, "sessions": {}}


def _dedupe_level_ids(entry: Mapping[str, Any] | None) -> int:
    """Re-issue the id of every row colliding with an earlier row; returns count.

    Ids are content fingerprints, so a re-sync/re-price can leave two rows with
    the same id. Ids are the API/UI handle, so they must stay unique (S5).
    """
    if not isinstance(entry, Mapping):
        return 0
    rows = entry.get("levels")
    if not isinstance(rows, list):
        return 0
    seen: set[str] = set()
    fixed = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        row_id = str(row.get("id") or "")
        if row_id and row_id not in seen:
            seen.add(row_id)
            continue
        base = row_id or "row"
        counter = 2
        candidate = f"{base}#{counter}"
        while candidate in seen:
            counter += 1
            candidate = f"{base}#{counter}"
        row["id"] = candidate
        seen.add(candidate)
        fixed += 1
    return fixed


def _load_store() -> dict:
    """Load the level store.

    The read is strict: when the file exists but cannot be decoded, or was
    written by a newer build, :class:`StateReadError` is raised so that no
    mutation/seed path can save an empty store over it (S1/S14).
    """
    data = read_json(LEVELS_STORE_FILE, {}, strict=True)
    store = _empty_store()
    if not isinstance(data, dict):
        raise StateReadError(
            f"Level store {LEVELS_STORE_FILE} does not contain a JSON object."
        )
    try:
        version = int(data.get("version") or 0)
    except (TypeError, ValueError, OverflowError):
        version = 0
    if version > STORE_VERSION:
        raise StateReadError(
            f"Level store {LEVELS_STORE_FILE} was written by a newer version "
            f"(schema {version} > {STORE_VERSION}); refusing to load it."
        )
    sessions = data.get("sessions")
    if isinstance(sessions, dict):
        store["sessions"] = {
            normalise_session(key): value
            for key, value in sessions.items()
            if isinstance(value, dict) and normalise_session(key)
        }
        for entry in store["sessions"].values():
            _dedupe_level_ids(entry)
    try:
        store["revision"] = max(0, int(data.get("revision") or 0))
    except (TypeError, ValueError, OverflowError):
        store["revision"] = 0
    if "saved_curated" in data:
        saved = data["saved_curated"]
        if not isinstance(saved, dict) or not isinstance(saved.get("levels"), list):
            raise StateReadError("The saved curated ladder is invalid.")
        rows = saved["levels"]
        ids = [str(row.get("id") or "") for row in rows if isinstance(row, dict)]
        if (
            len(rows) > MAX_LEVELS or len(_valid_rows(saved)) != len(rows)
            or len(ids) != len(rows) or not all(ids) or len(set(ids)) != len(ids)
            or type(saved.get("revision")) is not int or saved["revision"] < 0
        ):
            raise StateReadError("The saved curated ladder is invalid; refusing to replace it.")
        store["saved_curated"] = saved
    else:
        # Freeze the legacy upgrade before any replay mutation can add rows.
        # A new v2 store always has an empty live ladder until Save is used.
        store["saved_curated"] = (
            _legacy_saved_entry(store, _now().date().isoformat())
            if version < 2 else {"levels": [], "revision": 0, "saved_at": None}
        )
    return store


def _save_store(store: dict) -> bool:
    """Persist the store; True when it was written (failures are logged)."""
    store["version"] = STORE_VERSION
    for entry in store.get("sessions", {}).values():
        _dedupe_level_ids(entry)
    return bool(write_json(LEVELS_STORE_FILE, store))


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
    except (TypeError, ValueError, OverflowError):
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
        except (TypeError, ValueError, OverflowError):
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
    except (TypeError, ValueError, OverflowError):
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
    except (TypeError, ValueError, OverflowError):
        return False


def _resolve_carry(row: Mapping[str, Any]) -> bool:
    """Whether a curated row should follow the user into the next session.

    An explicit ``carry`` flag always wins. Otherwise a manual row, a locked
    row or a row the user re-priced is kept; untouched Auto rows follow the
    rebuilt Auto ladder instead.
    """
    flag = row.get("carry")
    if isinstance(flag, bool):
        return flag
    return (
        str(row.get("origin") or "") == "manual"
        or bool(row.get("locked"))
        or _edited(row)
    )


def _keep_across_seed(row: Mapping[str, Any]) -> bool:
    """Rows a re-seed must not drop: locked, manual, or explicitly kept.

    An explicit ``carry`` flag wins both ways, so a manual row marked "this
    session only" is dropped by Reset while older manual rows (written before
    the flag existed) are still kept.
    """
    if row.get("carry") is True:
        return True
    if bool(row.get("locked")):
        return True
    if row.get("carry") is False:
        return False
    return str(row.get("origin") or "") == "manual"


def _auto_gap(row: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> float | None:
    try:
        price = float(row.get("price"))
    except (TypeError, ValueError, OverflowError):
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
    except (TypeError, ValueError, OverflowError):
        return None, "Price must be a number."
    if not math.isfinite(value) or value <= 0:
        return None, "Price must be a positive, finite number."
    try:
        spot_value = float(spot) if spot is not None else None
    except (TypeError, ValueError, OverflowError):
        spot_value = None
    if spot_value is not None and math.isfinite(spot_value) and spot_value > 0:
        limit = spot_value * VIEW_BAND_PCT
        if abs(value - spot_value) > limit:
            return None, (
                f"Price must be within {VIEW_BAND_PCT:.0%} of spot "
                f"({spot_value:,.2f})."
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
        except (TypeError, ValueError, OverflowError):
            continue
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Seeding / reading
# ─────────────────────────────────────────────────────────────────────────────


def _seed_rows(auto_ladder: Ladder) -> list[dict]:
    # Keep the curated ladder within the same cap add_level enforces (S13).
    return [_auto_row(level) for level in list(auto_ladder.levels)[:MAX_LEVELS]]


def _merge_locked(
    seeded: Sequence[Mapping[str, Any]],
    existing: Sequence[Mapping[str, Any]],
) -> tuple[list[dict], int]:
    """Re-apply locked rows over a fresh seed so reset/force-seed keeps them (S3).

    A locked row replaces the seed row it came from (same origin fingerprint or
    price); a locked level whose auto counterpart vanished is appended so the
    lock is never silently dropped. Returns ``(rows, kept_locked)``.
    """
    locked = [dict(row) for row in existing if row.get("locked")]
    rows = list(seeded)
    for row in locked:
        origin_id = str(row.get("origin_id") or "")
        for index, seed_row in enumerate(rows):
            same_origin = bool(origin_id) and (
                str(seed_row.get("origin_id") or "") == origin_id
            )
            if same_origin or _same_price(row.get("price"), seed_row.get("price")):
                rows[index] = row
                break
        else:
            rows.append(row)
    rows.sort(key=lambda item: float(item.get("price") or 0.0))
    return rows, len(locked)


def _carry_source(store: Mapping[str, Any], session: str) -> str | None:
    """The latest stored session strictly before ``session``.

    Using an earlier date (never a later one) keeps replay honest: a historical
    session can only carry levels that already existed when it was traded.
    """
    sessions = store.get("sessions")
    if not isinstance(sessions, Mapping):
        return None
    earlier = [str(key) for key in sessions if str(key) < session]
    return max(earlier) if earlier else None


def _carry_candidates(
    store: Mapping[str, Any], session: str, auto_ladder: Ladder
) -> tuple[str | None, list[dict], dict]:
    """Rows from the previous session that should seed this session.

    Returns ``(source, rows, stats)``. Rows follow the ``_resolve_carry``
    policy and then the same ±band, duplicate and cap rules a manual add
    enforces, so a carried ladder can never be less valid than the one it
    came from.
    """
    source = _carry_source(store, session)
    stats = {"skipped_band": 0, "skipped_duplicate": 0, "skipped_cap": 0}
    if source is None:
        return None, [], stats
    sessions = store.get("sessions") or {}
    entry = sessions.get(source)
    anchor = float(auto_ladder.close)
    kept: list[dict] = []
    for row in _valid_rows(entry):
        if not _resolve_carry(row):
            continue
        value, error = _validate_price(row.get("price"), anchor)
        if error:
            stats["skipped_band"] += 1
            continue
        if _duplicate(value, kept) is not None:
            stats["skipped_duplicate"] += 1
            continue
        if len(kept) >= MAX_LEVELS:
            stats["skipped_cap"] += 1
            continue
        kept.append(
            {**row, "price": value, "carry": True, "carried_from": source}
        )
    return source, kept, stats


def _merge_rows(
    seeds: Sequence[Mapping[str, Any]],
    candidates: Sequence[Mapping[str, Any]],
) -> tuple[list[dict], int]:
    """Merge kept/carried rows over a fresh Auto seed.

    A candidate replaces the seed row it came from (same origin fingerprint or
    price within the duplicate tolerance) so a lock, note or re-price survives;
    anything else is appended. Returns ``(rows, dropped)`` where ``dropped``
    counts candidates left out because the per-session cap was reached.
    """
    rows = [dict(row) for row in seeds]
    dropped = 0
    for candidate in candidates:
        row = dict(candidate)
        origin_id = str(row.get("origin_id") or "")
        replaced = False
        for index, seed_row in enumerate(rows):
            same_origin = bool(origin_id) and (
                str(seed_row.get("origin_id") or "") == origin_id
            )
            if same_origin or _same_price(
                row.get("price"), seed_row.get("price"), DUPLICATE_TOL
            ):
                rows[index] = row
                replaced = True
                break
        if replaced:
            continue
        if len(rows) < MAX_LEVELS:
            rows.append(row)
        else:
            dropped += 1
    rows.sort(key=lambda item: float(item.get("price") or 0.0))
    return rows[:MAX_LEVELS], dropped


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
        existing = _valid_rows(entry)
        seeds = _seed_rows(auto_ladder) if auto_ladder is not None else []
        if not force:
            if entry.get("seeded"):
                return {
                    "ok": True,
                    "session": session,
                    "seeded": True,
                    "revision": int(store.get("revision") or 0),
                    "created": False,
                    "kept_locked": 0,
                }
            if not seeds:
                return {
                    "ok": True,
                    "session": session,
                    "seeded": False,
                    "revision": int(store.get("revision") or 0),
                    "created": False,
                    "kept_locked": 0,
                }
        # A forced re-seed of an already seeded session keeps the legacy
        # contract: Auto comes back, only locked rows survive, edits are lost.
        legacy = bool(force and entry.get("seeded"))
        carried: list[dict] = []
        carry_source: str | None = None
        carry_stats = {"skipped_band": 0, "skipped_duplicate": 0, "skipped_cap": 0}
        ran_carry = bool(seeds and not entry.get("carry_done"))
        if legacy:
            rows, kept_locked = _merge_locked(seeds, existing)
        else:
            if ran_carry and auto_ladder is not None:
                carry_source, carried, carry_stats = _carry_candidates(
                    store, session, auto_ladder
                )
            kept = [row for row in existing if _keep_across_seed(row)]
            rows, dropped = _merge_rows(seeds, [*kept, *carried])
            if ran_carry:
                carry_stats["skipped_cap"] += dropped
            kept_locked = sum(1 for row in kept if row.get("locked"))
        carried_ids = {str(row.get("id") or "") for row in carried}
        carried_count = sum(
            1 for row in rows if str(row.get("id") or "") in carried_ids
        )
        entry["levels"] = rows
        entry["removed"] = []
        entry["seeded"] = bool(seeds)
        entry["seeded_at"] = iso(_now()) if seeds else None
        entry["updated_at"] = iso(_now())
        if ran_carry and not legacy:
            entry["carry_done"] = True
            entry["last_carry"] = {
                "source": carry_source,
                "carried": carried_count,
                **carry_stats,
                "at": iso(_now()),
            }
        revision = _bump(store)
        _trim(store)
        if not _save_store(store):
            return _fail(SAVE_FAILED)
        return {
            "ok": True,
            "session": session,
            "seeded": bool(seeds),
            "revision": revision,
            "created": True,
            "kept_locked": kept_locked,
            "carried": carried_count,
            "carry_source": carry_source,
        }


def _ensure_seeded(
    session: str, auto_ladder: Ladder | None
) -> tuple[dict | None, bool, str | None]:
    """Return (entry, changed, error). Seeds only when needed.

    ``error`` is set when the automatic seed could not be persisted: the caller
    must not present that session as seeded, because a later mutation would load
    the still-unseeded store and refuse to edit the ladder the user was shown
    (D3). Read paths degrade instead of raising, so the live desk keeps working.
    """
    if auto_ladder is None or not auto_ladder.levels:
        with _LEVELS_LOCK:
            store = _load_store()
            entry = _session_entry(store, session, create=False)
            if entry is not None and entry.get("seeded"):
                return entry, False, None
            return None, False, None
    with _LEVELS_LOCK:
        store = _load_store()
        entry = _session_entry(store, session, create=True)
        if entry is not None and entry.get("seeded"):
            return entry, False, None
        assert entry is not None
        ran_carry = not entry.get("carry_done")
        carry_source: str | None = None
        carried: list[dict] = []
        carry_stats = {"skipped_band": 0, "skipped_duplicate": 0, "skipped_cap": 0}
        if ran_carry:
            carry_source, carried, carry_stats = _carry_candidates(
                store, session, auto_ladder
            )
        kept = [row for row in _valid_rows(entry) if _keep_across_seed(row)]
        rows, dropped = _merge_rows(_seed_rows(auto_ladder), [*kept, *carried])
        if ran_carry:
            carry_stats["skipped_cap"] += dropped
        carried_ids = {str(row.get("id") or "") for row in carried}
        carried_count = sum(
            1 for row in rows if str(row.get("id") or "") in carried_ids
        )
        entry["levels"] = rows
        entry["removed"] = []
        entry["seeded"] = True
        entry["seeded_at"] = iso(_now())
        entry["updated_at"] = iso(_now())
        if ran_carry:
            entry["carry_done"] = True
            entry["last_carry"] = {
                "source": carry_source,
                "carried": carried_count,
                **carry_stats,
                "at": iso(_now()),
            }
        _bump(store)
        _trim(store)
        if not _save_store(store):
            # The rows only exist in memory: do not hand them out as "seeded".
            return None, False, SEED_FAILED
        return entry, True, None


def curated_ladder(
    session_date: Any, auto_ladder: Ladder | None, *, persistent: bool = False
) -> Ladder | None:
    """Materialise the curated ladder for a session (seeding on first use)."""
    if auto_ladder is None:
        return None
    session = normalise_session(session_date)
    # A failed seed save degrades to an empty ladder instead of raising: this is
    # the read path used by the live desk (D3).
    if persistent:
        entry = _saved_entry(_load_store())
    else:
        entry, _, _seed_error = _ensure_seeded(session, auto_ladder)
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
        "carry": _resolve_carry(row),
        "carried_from": row.get("carried_from"),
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
    *,
    persistent: bool = False,
) -> dict:
    """Both ladders plus counts, for the Phase-1 editor payload."""
    session = normalise_session(session_date)
    if persistent:
        return _saved_levels_state(session, auto_ladder, spot)
    entry, _, seed_error = _ensure_seeded(session, auto_ladder)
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
    carried = sum(1 for row in curated_rows if _resolve_carry(row))
    state = {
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
            "carried": carried,
            "removed": len(removed),
        },
        # Additive: set when the auto seed could not be persisted (D3). The
        # session is then reported unseeded instead of showing rows that vanish.
        "note": seed_error,
        "last_carry": entry.get("last_carry")
        if isinstance(entry, Mapping)
        else None,
    }
    return state


# ─────────────────────────────────────────────────────────────────────────────
# Shared Live Desk / Replay Studio saved ladder. Legacy archive helpers follow.
# Reads never seed, sync, filter or write this ladder, even after spot moves.


def _saved_entry(store: Mapping[str, Any]) -> dict:
    saved = store.get("saved_curated")
    if isinstance(saved, dict):
        return saved
    return {"levels": [], "revision": 0, "saved_at": None}


def _legacy_saved_entry(store: Mapping[str, Any], session: str) -> dict:
    # Upgrade without destroying the legacy session ladders. Only retain rows
    # the user chose; untouched automatic seeds are not a saved user choice.
    earlier = [key for key in store.get("sessions", {}) if key <= session]
    source = max(earlier) if earlier else None
    legacy = store.get("sessions", {}).get(source) if source else None
    rows = [dict(row) for row in _valid_rows(legacy) if (
        row.get("origin") == "manual" or _edited(row)
        or row.get("locked") or row.get("carry") is True
    )]
    return {
        "levels": rows, "revision": 0, "saved_at": None,
        "migrated_from": source if rows else None,
    }


def _saved_levels_state(session: str, auto_ladder: Ladder | None, spot: Any) -> dict:
    store = _load_store()
    entry = _saved_entry(store)
    rows = _valid_rows(entry)
    items = [_curated_payload_level(row) for row in rows]
    auto = [_auto_payload_level(level) for level in (
        auto_ladder.levels if auto_ladder is not None else []
    )]
    return {
        "session": session, "mode": "saved", "revision": store["revision"],
        "saved_revision": int(entry.get("revision") or 0),
        "saved_at": entry.get("saved_at"), "seeded": True, "seeded_at": None,
        "spot": float(spot) if isinstance(spot, (float, int)) and math.isfinite(spot) else None,
        "auto": {"count": len(auto), "items": auto},
        "curated": {"count": len(items), "items": items, "removed": [], "seeded": True},
        "counts": {
            "auto": len(auto), "curated": len(items),
            "manual": sum(row.get("origin") == "manual" for row in rows),
            "locked": sum(bool(row.get("locked")) for row in rows),
            "edited": sum(_edited(row) for row in rows), "carried": len(rows), "removed": 0,
        },
        "note": (
            "Retained your chosen levels from the previous editor. Save to keep this ladder for all future sessions."
            if entry.get("migrated_from") and not entry.get("saved_at") else None
        ),
        "last_carry": None,
    }


def save_curated(
    session_date: Any, items: Any, *, expected_revision: Any,
    auto_ladder: Ladder | None = None, spot: float | None = None,
    unlocked_ids: Any = None,
) -> dict:
    """Atomically publish an explicitly edited shared ladder across studios/sessions.

    Existing prices may stay outside the add/edit band indefinitely. Only a
    new or repriced level is validated against spot. Imported prices are copied
    once; no later Auto calculation changes them. Either studio saves the same list.
    """
    session = normalise_session(session_date)
    if not isinstance(items, list) or len(items) > MAX_LEVELS:
        return _fail(f"Provide a list of at most {MAX_LEVELS} levels.")
    if type(expected_revision) is not int or expected_revision < 0:
        return _fail("A saved ladder revision is required. Reload the levels.")
    with _LEVELS_LOCK:
        store = _load_store()
        entry = _saved_entry(store)
        if expected_revision != int(entry.get("revision") or 0):
            return {**_fail("Saved levels changed elsewhere. Discard your draft to reload before saving."), "conflict": True}
        previous = {str(row["id"]): row for row in _valid_rows(entry)}
        auto_rows = {row["id"]: row for row in (
            _auto_row(level) for level in (auto_ladder.levels if auto_ladder else [])
        )}
        unlocked = {str(value) for value in unlocked_ids} if isinstance(unlocked_ids, list) else set()
        rows: list[dict] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                return _fail("Every level must contain a price.")
            row_id = str(item.get("id") or "")
            if not row_id or row_id in seen or len(row_id) > 160:
                return _fail("Every level needs a unique id. Reload the levels.")
            seen.add(row_id)
            old = previous.get(row_id)
            value, error = _validate_price(item.get("price"), None)
            if error:
                return _fail(error)
            if old is None or not _same_price(old.get("price"), value):
                _, error = _validate_price(value, spot)
                if error:
                    return _fail(error)
            if _duplicate(value, rows) is not None:
                return _fail("Two curated levels are less than 1 point apart.")
            source = old or auto_rows.get(row_id)
            if source is None:
                source = {"id": row_id, "origin": "manual", "depth": -1,
                          "touches": 0, "major": False, "origin_id": None,
                          "origin_price": None}
            row = {**source, "price": value,
                   "tag": _clean_text(item.get("tag"), 8, upper=True) or MANUAL_TAG,
                   "note": _clean_text(item.get("note"), 120),
                   "locked": bool(item.get("locked")), "carry": True}
            if old and old.get("locked") and row_id not in unlocked and (
                not _same_price(old.get("price"), value)
                or row["tag"] != old.get("tag") or row["note"] != old.get("note", "")
            ):
                return _fail("Unlock the level before editing it.")
            rows.append(row)
        if any(row.get("locked") and key not in seen and key not in unlocked
               for key, row in previous.items()):
            return _fail("Unlock the level before removing it.")
        rows.sort(key=lambda row: row["price"])
        saved = {"levels": rows, "revision": expected_revision + 1,
                 "saved_at": iso(_now()), "session": session}
        store["saved_curated"] = saved
        # Retain an archive of the explicitly saved session for older tooling.
        store["sessions"][session] = {
            "levels": [dict(row) for row in rows], "removed": [],
            "seeded": True, "seeded_at": saved["saved_at"],
            "updated_at": saved["saved_at"], "carry_done": True,
        }
        _bump(store)
        _trim(store)
        if not _save_store(store):
            return _fail(SAVE_FAILED)
        return _result(store, session, saved_revision=saved["revision"])


# Legacy session archive mutations (not used by either studio)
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
        if bool(row.get("locked")) == bool(locked):
            # Idempotent no-op: do not bump the revision / rewrite the store,
            # otherwise a retried POST invalidates the Phase-2 cache (A12).
            return _result(store, session, level=_curated_payload_level(row))
        row["locked"] = bool(locked)
        entry["updated_at"] = iso(_now())
        _bump(store)
        if not _save_store(store):
            return _fail(SAVE_FAILED)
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
        changed = False
        if price is not None:
            value, error = _validate_price(price, spot)
            if error:
                return _fail(error)
            duplicate = _duplicate(value, rows, ignore_id=level_id)
            if duplicate is not None:
                return _fail(
                    f"Another level is already at {float(duplicate.get('price')):,.2f}."
                )
            if not _same_price(row.get("price"), value):
                row["price"] = value
                changed = True
            gap = _auto_gap(row, rows)
            if gap is not None and gap < AUTO_GAP_WARN:
                warning = f"Only {gap:,.0f} pts from the next level."
        if tag is not None:
            clean_tag = _clean_text(tag, 8, upper=True) or str(
                row.get("tag") or MANUAL_TAG
            )
            if clean_tag != str(row.get("tag") or ""):
                row["tag"] = clean_tag
                changed = True
        if note is not None:
            clean_note = _clean_text(note, 120)
            if clean_note != str(row.get("note") or ""):
                row["note"] = clean_note
                changed = True
        if not changed:
            # Idempotent no-op: keep the revision (and the Phase-2 cache) intact (A12).
            return _result(store, session, level=_curated_payload_level(row))
        entry["updated_at"] = iso(_now())
        _bump(store)
        if not _save_store(store):
            return _fail(SAVE_FAILED)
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
    carry: bool | None = None,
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
            "tag": (_clean_text(tag, 8, upper=True) or MANUAL_TAG),
            "depth": -1,
            "touches": 0,
            "major": False,
            "origin": "manual",
            "origin_id": None,
            "origin_price": None,
            "locked": False,
            "note": _clean_text(note, 120),
            # Manual levels persist by default; the editor can opt a level out.
            "carry": True if carry is None else bool(carry),
        }
        entry["levels"] = rows + [row]
        entry["updated_at"] = iso(_now())
        _bump(store)
        if not _save_store(store):
            return _fail(SAVE_FAILED)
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


def set_carry(session_date: Any, level_id: str, carry: bool) -> dict:
    """Mark or unmark a level to follow the user into the next session.

    Works on locked rows too: a lock protects the price, not the carry choice.
    Idempotent — an unchanged flag does not bump the store revision.
    """
    session = normalise_session(session_date)
    with _LEVELS_LOCK:
        store = _load_store()
        entry = _session_entry(store, session, create=False)
        if entry is None or not entry.get("seeded"):
            return _fail("Curated levels are not seeded for this session.")
        row = _find_row(entry, level_id)
        if row is None:
            return _fail("Level not found.")
        if _resolve_carry(row) == bool(carry):
            return _result(store, session, level=_curated_payload_level(row))
        row["carry"] = bool(carry)
        entry["updated_at"] = iso(_now())
        _bump(store)
        if not _save_store(store):
            return _fail(SAVE_FAILED)
        return _result(store, session, level=_curated_payload_level(row))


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
        if row.get("locked"):
            # The lock protects the level from edits, including removal (S4).
            return _fail("Unlock the level before removing it.")
        # Delete exactly the matched row: a stale content-fingerprint id can
        # legitimately match more than one row (S5).
        rows = [item for item in _valid_rows(entry) if item is not row]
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
        if not _save_store(store):
            return _fail(SAVE_FAILED)
        return _result(store, session, removed=_removed_payload(row))


def restore_level(
    session_date: Any,
    level_id: str,
    auto_ladder: Ladder | None = None,
) -> dict:
    """Put a removed auto level back into the curated ladder.

    The tombstone is only dropped after the exact ``origin_id`` was re-inserted
    (no nearest-price substitution), and a failed restore reports why (S7).
    """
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
        origin_id = str(match.get("origin_id") or "")
        level: Level | None = (
            _auto_by_origin(auto_ladder).get(origin_id)
            if auto_ladder is not None and origin_id
            else None
        )
        if level is None:
            return _fail(
                "The auto level for this removed level is no longer available; "
                "it was left in the removed list."
            )
        rows = _valid_rows(entry)
        row = _auto_row(level)
        duplicate = _duplicate(row["price"], rows)
        if duplicate is not None:
            return _fail(
                f"Another level is already at {float(duplicate.get('price')):,.2f}."
            )
        rows.append(row)
        entry["levels"] = rows
        entry["removed"] = [item for item in removed if item is not match]
        entry["updated_at"] = iso(_now())
        _bump(store)
        if not _save_store(store):
            return _fail(SAVE_FAILED)
        return _result(store, session, level=_curated_payload_level(row))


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
                    except (TypeError, ValueError, OverflowError):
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
            if len(kept) >= MAX_LEVELS:
                # Same cap as add_level/seed so the ladder cannot outgrow it (S13).
                break
            kept.append(_auto_row(src))
            added += 1
            dirty = True

        kept.sort(key=lambda item: float(item.get("price") or 0.0))
        changed = dirty or len(kept) != len(rows)
        if changed:
            entry["levels"] = kept
            entry["updated_at"] = iso(_now())
            _bump(store)
            if not _save_store(store):
                return _fail(SAVE_FAILED)
        return _result(
            store,
            session,
            added=added,
            updated=updated,
            removed=removed,
            count=len(kept),
        )


def reset_session(session_date: Any) -> dict:
    """Discard the Auto rows; the next request re-seeds around kept levels.

    Locked, manual and explicitly carried rows survive a reset: they are kept
    in the (unseeded) entry and re-applied over the next seed. ``carry_done``
    is stamped so Reset cannot be undone by re-pulling the previous session.
    """
    session = normalise_session(session_date)
    with _LEVELS_LOCK:
        store = _load_store()
        entry = _session_entry(store, session, create=False)
        kept = [dict(row) for row in _valid_rows(entry) if _keep_across_seed(row)]
        existed = session in store["sessions"]
        preserved = _session_entry(store, session, create=True)
        assert preserved is not None
        preserved["levels"] = kept
        preserved["removed"] = []
        preserved["seeded"] = False
        preserved["seeded_at"] = None
        preserved["updated_at"] = iso(_now())
        preserved["carry_done"] = True
        _bump(store)
        _trim(store)
        if not _save_store(store):
            return _fail(SAVE_FAILED)
        return _result(
            store,
            session,
            existed=existed,
            kept_locked=sum(1 for row in kept if row.get("locked")),
            kept_carried=sum(1 for row in kept if _resolve_carry(row)),
        )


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
    "save_curated",
    "restore_level",
    "seed_session",
    "set_carry",
    "sync_session",
    "update_level",
]
