"""Chart payloads, session VWAP and the /api/chart endpoint."""
from __future__ import annotations

from datetime import datetime
from urllib.parse import quote

import numpy as np
import pandas as pd

from services import charts


def _frame(days: int = 2, bars: int = 40) -> pd.DataFrame:
    rows = []
    start = pd.Timestamp("2026-11-19 09:15", tz="Asia/Kolkata")
    price = 100.0
    for day in range(days):
        day_start = start + pd.Timedelta(days=day)
        for index in range(bars):
            timestamp = day_start + pd.Timedelta(minutes=5 * index)
            open_px = price
            close_px = price + (0.4 if index % 3 else -0.3)
            rows.append(
                {
                    "timestamp": timestamp,
                    "open": round(open_px, 2),
                    "high": round(max(open_px, close_px) + 0.2, 2),
                    "low": round(min(open_px, close_px) - 0.2, 2),
                    "close": round(close_px, 2),
                    "volume": 1000 + index * 10,
                }
            )
            price = close_px
    return pd.DataFrame(rows)


def _candles(times, prices, volumes):
    return [
        {
            "time": time_value,
            "open": price - 0.2,
            "high": price + 0.6,
            "low": price - 0.6,
            "close": price,
        }
        for time_value, price in zip(times, prices)
    ]


def test_session_vwap_resets_at_each_session():
    day_one = 1_700_000_000 // 86_400 * 86_400
    day_two = day_one + 86_400
    times = [day_one + 300, day_one + 600, day_two + 300, day_two + 600]
    candles = _candles(times, [100.0, 110.0, 50.0, 60.0], [])
    volume = [
        {"time": times[0], "value": 10},
        {"time": times[1], "value": 10},
        {"time": times[2], "value": 100},
        {"time": times[3], "value": 100},
    ]
    points = charts.session_vwap(candles, volume)
    assert len(points) == 4
    typical_first = (100.6 + 99.4 + 100.0) / 3
    typical_second = (110.6 + 109.4 + 110.0) / 3
    assert points[0]["value"] == round(typical_first, 2)
    assert points[1]["value"] == round((typical_first + typical_second) / 2, 2)
    # Second session restarts the cumulative average.
    typical_third = (50.6 + 49.4 + 50.0) / 3
    assert points[2]["value"] == round(typical_third, 2)


def test_session_vwap_falls_back_to_running_mean_without_volume():
    candles = _candles([1_700_000_000, 1_700_000_300], [10.0, 20.0], [])
    points = charts.session_vwap(candles, [])
    assert points[0]["value"] == round((10.6 + 9.4 + 10.0) / 3, 2)
    assert len(points) == 2


def test_chart_api_returns_candles_vwap_levels_and_marker(client, monkeypatch):
    df = _frame()
    monkeypatch.setattr(charts, "load_candles", lambda *args, **kwargs: (df, "test"))
    last_time = df["timestamp"].iloc[-1].isoformat()
    response = client.get(
        "/api/chart"
        f"?symbol=TEST&unit=minutes&interval=5&range=all&strategy=vwap_bullish"
        f"&entry=100&sl=99&tp1=102&tp2=104&side=BUY&candle_time={quote(last_time)}"
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["symbol"] == "TEST"
    assert len(payload["candles"]) == len(df)
    assert len(payload["vwap"]) == len(df)
    assert {level["title"] for level in payload["levels"]} == {"Entry", "SL", "TP1", "TP2"}
    assert len(payload["markers"]) == 1
    assert payload["vwap_on"] is True


def test_chart_api_unknown_symbol_is_a_clean_error(client, monkeypatch):
    monkeypatch.setattr(
        charts, "load_candles", lambda *args, **kwargs: (pd.DataFrame(), "unresolved")
    )
    response = client.get("/api/chart?symbol=NOPE&unit=minutes&interval=5")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is False
    assert "No recent candle data" in payload["error"]


def test_cached_chart_uses_disk_only(client, monkeypatch):
    df = _frame()
    monkeypatch.setattr(
        charts, "local_symbol_df", lambda symbol, prefer_intraday=True: (df, "5m")
    )
    response = client.get("/api/chart?symbol=TEST&cached=1&range=last40")
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["meta"]["source"] == "cache"
    assert len(payload["candles"]) == 40
