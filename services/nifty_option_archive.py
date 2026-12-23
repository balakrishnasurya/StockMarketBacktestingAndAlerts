"""One-minute, seven-strike NIFTY option-chain snapshots for replay."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import date, datetime

from config import DATA_DIR, IST

ARCHIVE_FILE = DATA_DIR / "nifty_option_snapshots.sqlite3"


def _connect():
    connection = sqlite3.connect(ARCHIVE_FILE, timeout=10)
    connection.execute("PRAGMA busy_timeout=10000")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS snapshots ("
        "session TEXT NOT NULL, minute TEXT NOT NULL, expiry TEXT NOT NULL, "
        "captured_at TEXT NOT NULL, chain_json TEXT NOT NULL, "
        "PRIMARY KEY (session, minute, expiry))"
    )
    return connection


def record(chain: dict, captured_at: datetime) -> bool:
    """Keep the first genuine snapshot per market minute and expiry."""
    if not chain.get("rows") or chain.get("source") != "recorded":
        return False
    stamp = captured_at.astimezone(IST)
    try:
        if date.fromisoformat(str(chain.get("expiry") or "")) < stamp.date():
            return False
    except ValueError:
        return False
    minute = stamp.strftime("%H:%M")
    payload = json.dumps(chain, allow_nan=False, separators=(",", ":"))
    with closing(_connect()) as connection:
        cursor = connection.execute(
            "INSERT OR IGNORE INTO snapshots VALUES (?, ?, ?, ?, ?)",
            (stamp.date().isoformat(), minute, str(chain.get("expiry") or ""),
             stamp.isoformat(), payload),
        )
        connection.commit()
        return cursor.rowcount == 1


def session_snapshots(session: date | str) -> list[dict]:
    """Read the captured minutes for a day; missing archives are ordinary."""
    if not ARCHIVE_FILE.exists():
        return []
    day = session.isoformat() if isinstance(session, date) else str(session)
    with closing(_connect()) as connection:
        rows = connection.execute(
            "SELECT minute, captured_at, chain_json FROM snapshots "
            "WHERE session = ? ORDER BY minute, captured_at", (day,),
        ).fetchall()
    result = []
    for minute, captured_at, raw in rows:
        try:
            chain = json.loads(raw)
            if isinstance(chain, dict) and isinstance(chain.get("rows"), list):
                result.append({"time": minute, "captured_at": captured_at, "chain": chain})
        except (TypeError, ValueError):
            continue
    return result
