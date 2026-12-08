"""
Read-time setup selection ("books")
===================================
Phase 1 of the one-setup-per-stock experiment.

The trade journal is the single source of truth and keeps every engine's row.
This module derives *comparison books* from those same rows at read time, so the
P&L screens can show

    A · all engines          every engine x every trigger (the current baseline)
    B · one per candle       duplicate engines that fire on the same candle collapse
    C · one per stock        the first trigger of the day is ACTIVE; the rest are
                             logged as DUPLICATE (same candle) or CONFIRMATION
                             (later candle) and stay inactive

Nothing here writes to disk, mutates the journal or re-settles outcomes: the
models are pure projections, so switching books can never corrupt the baseline.

Key definitions
---------------
- Setup key   : (session day, symbol, side, entry minute) - "one trigger candle"
- Stock key   : (session day, symbol) - the book where only the first one counts
- "First"     : earliest entry_time; ties break by registry order, then strategy
                id and row id, so live scans and post-close syncs agree.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Iterable, Optional

BOOK_ALL = "all"
BOOK_CANDLE = "one_per_candle"
BOOK_STOCK = "one_per_stock"

BOOKS: tuple[str, ...] = (BOOK_ALL, BOOK_CANDLE, BOOK_STOCK)

BOOK_LETTERS = {
    BOOK_ALL: "A",
    BOOK_CANDLE: "B",
    BOOK_STOCK: "C",
}

BOOK_LABELS = {
    BOOK_ALL: "All engines",
    BOOK_CANDLE: "One per candle",
    BOOK_STOCK: "One per stock",
}

BOOK_HELP = {
    BOOK_ALL: (
        "Every engine x every trigger. The current baseline - the same trigger "
        "usually appears once per engine that shares the 3C/VWAP detectors."
    ),
    BOOK_CANDLE: (
        "Collapse engines that fire on the same candle (the same fill). Later "
        "re-entries are still counted."
    ),
    BOOK_STOCK: (
        "Only the first trigger per stock is active. Same-candle engines are "
        "duplicates; later triggers are confirmations kept in the log but "
        "inactive for P&L."
    ),
}

ROLE_ACTIVE = "active"
ROLE_DUPLICATE = "duplicate"
ROLE_CONFIRMATION = "confirmation"

ROLE_LABELS = {
    ROLE_ACTIVE: "ACTIVE",
    ROLE_DUPLICATE: "DUPLICATE",
    ROLE_CONFIRMATION: "CONFIRM",
}

_STRATEGY_PRIORITY: Optional[dict[str, int]] = None


# ── Entry helpers ─────────────────────────────────────────────────────────

def _strategy_priority() -> dict[str, int]:
    """Registry order, used only to break exact entry-time ties deterministically."""
    global _STRATEGY_PRIORITY
    if _STRATEGY_PRIORITY is None:
        try:
            from strategies import list_strategies

            _STRATEGY_PRIORITY = {
                sid: index for index, (sid, _) in enumerate(list_strategies())
            }
        except Exception:
            _STRATEGY_PRIORITY = {}
    return _STRATEGY_PRIORITY


def _parse_dt(value) -> Optional[datetime]:
    """Parse a journal timestamp (ISO string, datetime or date) or return None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _naive_utc(value: datetime) -> datetime:
    """Normalise to a comparable naive datetime (aware -> UTC, naive kept as-is)."""
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def entry_day(entry: dict) -> str:
    """Session day for a journal row: its stored date, else the timestamp's date."""
    raw = str(entry.get("date") or "").strip()
    if raw:
        return raw[:10]
    dt = _parse_dt(entry.get("entry_time"))
    return dt.date().isoformat() if dt else ""


def entry_minute(entry: dict) -> str:
    """Entry time truncated to the minute (the trigger candle identity)."""
    dt = _parse_dt(entry.get("entry_time"))
    return dt.strftime("%Y-%m-%dT%H:%M") if dt else ""


def setup_key(entry: dict) -> tuple[str, str, str, str]:
    """(day, symbol, side, entry minute) - one trigger candle for one direction."""
    return (
        entry_day(entry),
        str(entry.get("symbol") or "").strip().upper(),
        str(entry.get("side") or "").strip().upper(),
        entry_minute(entry),
    )


def stock_key(entry: dict) -> tuple[str, str]:
    """(day, symbol) - the unit of the one-setup-per-stock rule."""
    return (entry_day(entry), str(entry.get("symbol") or "").strip().upper())


def _sort_key(entry: dict) -> tuple:
    """Earliest timestamp first; deterministic ties; undated rows always last."""
    dt = _parse_dt(entry.get("entry_time"))
    strategy = str(entry.get("strategy") or "")
    rid = str(entry.get("id") or "")
    if dt is None:
        return (1, datetime.min, len(_strategy_priority()), strategy, rid)
    return (
        0,
        _naive_utc(dt),
        _strategy_priority().get(strategy, 10**6),
        strategy,
        rid,
    )


# ── Books ─────────────────────────────────────────────────────────────────

def book_keys() -> list[str]:
    """Book ids in display order (A, B, C)."""
    return list(BOOKS)


def classify(entries: Iterable[dict], book: str = BOOK_STOCK) -> list[tuple[dict, str]]:
    """Return ``[(entry, role), ...]`` in the input order.

    Roles are ``active``, ``duplicate`` (same trigger candle, another engine) or
    ``confirmation`` (a later trigger on the same stock, logged but inactive).
    ``BOOK_ALL`` marks every row active - it has no selection rule.
    """
    entries = list(entries)
    if book == BOOK_ALL or not entries:
        return [(entry, ROLE_ACTIVE) for entry in entries]
    if book not in (BOOK_CANDLE, BOOK_STOCK):
        raise ValueError(
            f"Unknown setup book '{book}'. Expected one of {list(BOOKS)}."
        )

    order = sorted(range(len(entries)), key=lambda index: _sort_key(entries[index]))
    roles = [ROLE_ACTIVE] * len(entries)

    if book == BOOK_CANDLE:
        seen_candles: set[tuple] = set()
        for index in order:
            key = setup_key(entries[index])
            if key in seen_candles:
                roles[index] = ROLE_DUPLICATE
            else:
                seen_candles.add(key)
        return [(entries[index], roles[index]) for index in range(len(entries))]

    first_candle: dict[tuple, tuple] = {}
    for index in order:
        entry = entries[index]
        stock = stock_key(entry)
        candle = setup_key(entry)
        if stock not in first_candle:
            first_candle[stock] = candle
        elif candle == first_candle[stock]:
            roles[index] = ROLE_DUPLICATE
        else:
            roles[index] = ROLE_CONFIRMATION
    return [(entries[index], roles[index]) for index in range(len(entries))]


def select_entries(entries: Iterable[dict], book: str = BOOK_STOCK) -> list[dict]:
    """The rows that belong to ``book`` (the active ones), in input order."""
    return [
        entry for entry, role in classify(entries, book) if role == ROLE_ACTIVE
    ]


def counts(entries: Iterable[dict]) -> dict:
    """Row / trigger-candle / stock counts for a set of journal rows."""
    entries = list(entries)
    return {
        "rows": len(entries),
        "candles": len({setup_key(entry) for entry in entries}),
        "stocks": len({stock_key(entry) for entry in entries}),
    }
