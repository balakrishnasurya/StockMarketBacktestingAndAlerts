"""Recorded option snapshots remain distinct from synthetic replay OI."""
from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd
import pytest

from config import IST
from services import nifty_option_archive as archive
from services import nifty_desk as desk
from nifty_oi import OptionChain


@pytest.mark.parametrize("expiry", ["2026-11-26", "invalid", "", None])
def test_archive_rejects_expired_or_invalid_expiry(tmp_path, monkeypatch, expiry):
    monkeypatch.setattr(archive, "ARCHIVE_FILE", tmp_path / "oi.sqlite3")
    chain = {"source": "recorded", "expiry": expiry, "rows": [{"strike": 25800}]}
    assert not archive.record(chain, datetime(2026, 12, 22, 9, 15, tzinfo=IST))
    assert not archive.ARCHIVE_FILE.exists()


def test_archive_keeps_seven_strikes_and_one_snapshot_per_minute(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "ARCHIVE_FILE", tmp_path / "oi.sqlite3")
    strikes = [25800 + 50 * offset for offset in range(-5, 6)]
    frame = pd.DataFrame({
        "strike": strikes,
        "call_oi": [10.0] * len(strikes),
        "put_oi": [12.0] * len(strikes),
        "call_ltp": [80.0] * len(strikes),
        "put_ltp": [85.0] * len(strikes),
    })
    chain = desk._chain_payload(
        frame, spot=25800.0, expiry="2026-12-24", note="recorded",
        strikes_each_side=3,
    )
    chain["source"] = "recorded"
    assert [row["strike"] for row in chain["rows"]] == strikes[2:9]
    first = datetime(2026, 12, 18, 9, 15, 4, tzinfo=IST)
    assert archive.record(chain, first)
    assert not archive.record(chain, first + timedelta(seconds=40))
    assert archive.record(chain, first + timedelta(minutes=1))
    saved = archive.session_snapshots("2026-12-18")
    assert [item["time"] for item in saved] == ["09:15", "09:16"]
    assert all(len(item["chain"]["rows"]) == 7 for item in saved)
    assert archive.session_snapshots("2026-12-17") == []


def test_live_fetch_records_the_archive_without_a_browser(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "ARCHIVE_FILE", tmp_path / "oi.sqlite3")
    strikes = [25800 + 50 * offset for offset in range(-5, 6)]
    frame = pd.DataFrame({
        "strike": strikes, "call_oi": [10.0] * 11, "put_oi": [12.0] * 11,
        "call_ltp": [80.0] * 11, "put_ltp": [85.0] * 11,
    })
    stamp = datetime.now(IST).replace(hour=9, minute=16, second=1, microsecond=0)
    chain = OptionChain(expiry="2026-12-24", spot=25800.0, rows=frame, fetched_at=stamp)
    monkeypatch.setattr(desk, "token_status", lambda: "found")
    monkeypatch.setattr(desk, "fetch_option_chain", lambda expiry: chain)
    monkeypatch.setattr(desk, "_attach_chain_tick", lambda value: None)
    monkeypatch.setattr(desk, "_market_open", lambda now=None: True)
    monkeypatch.setattr(desk, "_CHAIN_STATE", {
        "chain": None, "prev_oi": {}, "tick": {}, "expiry": None,
        "error": "", "error_at": None,
    })
    assert desk._fetch_chain(chain.expiry) is chain
    saved = archive.session_snapshots(stamp.date())
    assert len(saved) == 1
    assert saved[0]["chain"]["source"] == "recorded"
    assert len(saved[0]["chain"]["rows"]) == 7
