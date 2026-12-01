"""Shared fixtures for the Flask-era test suite.

All tests are offline: network fetchers and the instrument resolver are
monkeypatched, and persistent state is redirected into ``tmp_path``.
"""
from __future__ import annotations

import importlib
import sys
from datetime import timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.common import ist_now  # noqa: E402
from services import nifty_notifier, store, telegram  # noqa: E402


@pytest.fixture
def client():
    import app as flask_app

    flask_app.app.config.update(TESTING=True)
    return flask_app.app.test_client()


@pytest.fixture
def isolated_state(tmp_path, monkeypatch):
    """Point every persisted state file at a temp directory."""
    paths = {
        "WATCHLIST_FILE": tmp_path / "watchlist.json",
        "ALERT_HISTORY_FILE": tmp_path / "alert_history.json",
        "LAST_SCAN_FILE": tmp_path / "last_scan.json",
        "SETTINGS_FILE": tmp_path / "settings.json",
        "CHARTINK_UI_FILE": tmp_path / "chartink_ui.json",
        "MANUAL_KEYS_FILE": tmp_path / "manual_keys.json",
    }
    for attr, path in paths.items():
        monkeypatch.setattr(store, attr, path)
    from services import nifty_levels

    monkeypatch.setattr(nifty_levels, "LEVELS_STORE_FILE", tmp_path / "nifty_levels.json")
    monkeypatch.setattr(nifty_notifier, "STATE_FILE", tmp_path / "nifty_telegram_state.json")
    monkeypatch.setattr(telegram, "LOG_FILE", tmp_path / "telegram_log.json")
    monkeypatch.setattr(store, "DEFAULT_WATCHLIST", ["RELIANCE", "INFY"])
    return paths


@pytest.fixture
def synthetic_journal(monkeypatch):
    """A deterministic four-row journal: duplicates, a confirmation and an open row."""
    today = ist_now().date().isoformat()
    entries = [
        {
            "id": "t1",
            "date": today,
            "symbol": "AAA",
            "strategy": "three_candle_bullish",
            "strategy_name": "3-Candle Bullish (5m)",
            "unit": "minutes",
            "interval": 5,
            "side": "BUY",
            "entry_time": f"{today}T09:45:00+05:30",
            "entry_price": 100.0,
            "stop_loss": 99.0,
            "tp1": 101.5,
            "tp2": None,
            "rr": "1:1.5",
            "qty": 10,
            "notional": 1000.0,
            "settled": True,
            "outcome": "TP1_HIT",
            "outcome_label": "TP1 hit",
            "result": "WIN",
            "tp1_hit": True,
            "tp2_hit": False,
            "sl_hit": False,
            "ambiguous": False,
            "exit_time": f"{today}T10:30:00+05:30",
            "exit_price": 101.5,
            "exit_reason": "TP1_HIT",
            "gross_pnl": 15.0,
            "costs": 2.0,
            "net_pnl": 13.0,
            "return_pct": 1.3,
            "mfe": 1.8,
            "mae": 0.4,
            "mfe_pct": 1.8,
            "mae_pct": 0.4,
            "eod_close": 101.2,
            "eod_zone": "PROFIT",
            "eod_move_pct": 1.2,
            "source": "sync",
            "last_updated": f"{today}T15:40:00+05:30",
        },
        {
            "id": "t2",
            "date": today,
            "symbol": "AAA",
            "strategy": "vwap_bullish",
            "strategy_name": "VWAP Reclaim Bullish (5m)",
            "unit": "minutes",
            "interval": 5,
            "side": "BUY",
            "entry_time": f"{today}T09:45:00+05:30",
            "entry_price": 100.0,
            "stop_loss": 99.0,
            "tp1": 101.5,
            "tp2": None,
            "rr": "1:1.5",
            "qty": 10,
            "notional": 1000.0,
            "settled": True,
            "outcome": "SL_HIT",
            "outcome_label": "SL hit",
            "result": "LOSS",
            "tp1_hit": False,
            "tp2_hit": False,
            "sl_hit": True,
            "ambiguous": False,
            "exit_time": f"{today}T10:00:00+05:30",
            "exit_price": 99.0,
            "exit_reason": "SL_HIT",
            "gross_pnl": -10.0,
            "costs": 2.0,
            "net_pnl": -12.0,
            "return_pct": -1.2,
            "mfe": 0.3,
            "mae": 1.0,
            "mfe_pct": 0.3,
            "mae_pct": 1.0,
            "eod_close": 101.2,
            "eod_zone": "PROFIT",
            "eod_move_pct": 1.2,
            "source": "sync",
            "last_updated": f"{today}T15:40:00+05:30",
        },
        {
            "id": "t3",
            "date": today,
            "symbol": "AAA",
            "strategy": "h1_pyramid",
            "strategy_name": "H1 · Pyramid (5m)",
            "unit": "minutes",
            "interval": 5,
            "side": "BUY",
            "entry_time": f"{today}T10:15:00+05:30",
            "entry_price": 101.0,
            "stop_loss": 100.0,
            "tp1": 102.5,
            "tp2": 104.0,
            "rr": "1:1.5 / 1:3",
            "qty": 9,
            "notional": 909.0,
            "settled": True,
            "outcome": "TP2_HIT",
            "outcome_label": "TP2 hit",
            "result": "WIN",
            "tp1_hit": True,
            "tp2_hit": True,
            "sl_hit": False,
            "ambiguous": False,
            "exit_time": f"{today}T13:00:00+05:30",
            "exit_price": 104.0,
            "exit_reason": "TP2_HIT",
            "gross_pnl": 27.0,
            "costs": 2.0,
            "net_pnl": 25.0,
            "return_pct": 2.5,
            "mfe": 3.2,
            "mae": 0.5,
            "mfe_pct": 3.2,
            "mae_pct": 0.5,
            "eod_close": 103.5,
            "eod_zone": "PROFIT",
            "eod_move_pct": 2.5,
            "source": "sync",
            "last_updated": f"{today}T15:40:00+05:30",
        },
        {
            "id": "t4",
            "date": today,
            "symbol": "BBB",
            "strategy": "three_candle_bullish",
            "strategy_name": "3-Candle Bullish (5m)",
            "unit": "minutes",
            "interval": 5,
            "side": "BUY",
            "entry_time": f"{today}T09:50:00+05:30",
            "entry_price": 250.0,
            "stop_loss": 248.0,
            "tp1": 253.0,
            "tp2": None,
            "rr": "1:1.5",
            "qty": 4,
            "notional": 1000.0,
            "settled": False,
            "outcome": "PENDING",
            "outcome_label": "Awaiting result",
            "result": "OPEN",
            "tp1_hit": False,
            "tp2_hit": False,
            "sl_hit": False,
            "ambiguous": False,
            "eod_close": None,
            "eod_zone": None,
            "source": "scan",
        },
    ]

    for module_name in (
        "services.pnl_service",
        "services.journal_service",
        "services.dashboard_service",
        "services.strategies_service",
    ):
        module = importlib.import_module(module_name)
        if hasattr(module, "load_journal"):
            monkeypatch.setattr(module, "load_journal", lambda: list(entries))
    monkeypatch.setattr("services.pnl_service.setup_chart", lambda entry: {"ok": False, "error": "offline test"})
    return entries


def weekday_range(days: int = 5):
    today = ist_now().date()
    out = []
    cursor = today
    while len(out) < days:
        if cursor.weekday() < 5:
            out.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(out))
