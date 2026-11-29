"""Offline tests for the CSV candle cache writers (no network)."""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import pytest

import data_loader
from config import IST


def _candles(times, closes=None) -> pd.DataFrame:
    closes = list(closes or [100.0 + 0.5 * index for index in range(len(times))])
    return pd.DataFrame(
        {
            "timestamp": pd.to_datetime(times),
            "open": [price - 0.25 for price in closes],
            "high": [price + 0.5 for price in closes],
            "low": [price - 0.5 for price in closes],
            "close": closes,
            "volume": [0.0] * len(times),
        }
    )


@pytest.fixture()
def cache_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(data_loader, "DATA_DIR", tmp_path)
    return tmp_path


def test_save_intraday_cache_skips_forming_bar(cache_dir):
    frame = _candles(
        ["2026-11-26 09:15:00+05:30", "2026-11-26 09:20:00+05:30"]
    )

    written = data_loader.save_intraday_cache(
        frame,
        "NIFTY50",
        "minutes",
        5,
        now=datetime(2026, 11, 26, 9, 22, tzinfo=IST),
    )

    assert written == 1
    saved = pd.read_csv(cache_dir / "NIFTY50_minutes5.csv")
    assert len(saved) == 1
    assert pd.to_datetime(saved["timestamp"]).iloc[0] == pd.Timestamp(
        "2026-11-26 09:15:00", tz=IST
    )


def test_save_intraday_cache_appends_and_newest_wins(cache_dir):
    first = _candles(
        ["2026-11-26 09:15:00+05:30", "2026-11-26 09:20:00+05:30"],
        closes=[100.0, 101.0],
    )
    data_loader.save_intraday_cache(
        first,
        "NIFTY50",
        "minutes",
        5,
        now=datetime(2026, 11, 26, 15, 30, tzinfo=IST),
    )

    second = _candles(
        ["2026-11-26 09:20:00+05:30", "2026-11-26 09:25:00+05:30"],
        closes=[102.0, 103.0],
    )
    written = data_loader.save_intraday_cache(
        second,
        "NIFTY50",
        "minutes",
        5,
        now=datetime(2026, 11, 26, 15, 30, tzinfo=IST),
    )

    assert written == 3
    saved = pd.read_csv(cache_dir / "NIFTY50_minutes5.csv")
    assert len(saved) == 3
    times = pd.to_datetime(saved["timestamp"])
    row = saved.loc[times.dt.strftime("%H:%M") == "09:20"].iloc[0]
    assert row["close"] == pytest.approx(102.0)


def test_save_intraday_cache_skips_identical_rewrite(cache_dir, monkeypatch):
    frame = _candles(["2026-11-26 09:15:00+05:30"], closes=[100.0])
    data_loader.save_intraday_cache(
        frame,
        "NIFTY50",
        "minutes",
        5,
        now=datetime(2026, 11, 26, 15, 30, tzinfo=IST),
    )

    writes: list[int] = []
    original = data_loader._write_cache_file

    def _counting_write(df, path):
        writes.append(len(df))
        original(df, path)

    monkeypatch.setattr(data_loader, "_write_cache_file", _counting_write)
    written = data_loader.save_intraday_cache(
        frame,
        "NIFTY50",
        "minutes",
        5,
        now=datetime(2026, 11, 26, 15, 30, tzinfo=IST),
    )

    assert written == 1
    assert writes == []


def test_save_cache_keeps_newest_values(cache_dir):
    first = _candles(["2026-11-26 09:15:00+05:30"], closes=[100.0])
    second = _candles(["2026-11-26 09:15:00+05:30"], closes=[105.0])

    data_loader._save_cache(first, "NIFTY50", "minutes", 5)
    data_loader._save_cache(second, "NIFTY50", "minutes", 5)

    saved = pd.read_csv(cache_dir / "NIFTY50_minutes5.csv")
    assert len(saved) == 1
    assert saved["close"].iloc[0] == pytest.approx(105.0)
