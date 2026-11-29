"""Background jobs: scan persistence and cached backtests through the JSON API."""
from __future__ import annotations

import json
import time
from datetime import datetime

import pandas as pd

import config
import journal
from services import backtest_service, scan as scan_service, store


def wait_job(client, job_id: str, timeout: float = 20.0) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/api/jobs/{job_id}").get_json()["job"]
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish")


def test_scan_job_persists_alerts_and_journal(client, isolated_state, monkeypatch, tmp_path):
    store.save_watchlist(["AAA"])
    journal_path = tmp_path / "trade_journal.json"
    monkeypatch.setattr(journal, "JOURNAL_FILE", journal_path)
    monkeypatch.setattr(config, "token_status", lambda: "found")

    class FakeResolver:
        is_loaded = True

        def resolve(self, symbol):
            return f"NSE_EQ|{symbol}"

        def resolve_many(self, symbols):
            return {symbol: f"NSE_EQ|{symbol}" for symbol in symbols}

    scan_time = datetime.fromisoformat("2026-11-22T10:00:00+05:30")
    result = {
        "symbol": "AAA",
        "strategy": "three_candle_bullish",
        "side": "BUY",
        "price": 101.0,
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "tp1": 101.5,
        "tp2": None,
        "rr": "1:1.5",
        "candle_time": "2026-11-22T09:45:00+05:30",
        "status": "NEW",
        "message": "AAA BUY",
    }

    def fake_multi(**kwargs):
        callback = kwargs.get("progress_callback")
        if callback:
            callback(1, 1, "AAA", "Evaluated AAA", result)
        return {"three_candle_bullish": [result]}

    monkeypatch.setattr(scan_service, "get_resolver", lambda: FakeResolver())
    monkeypatch.setattr(scan_service, "scan_watchlist_multi", fake_multi)
    monkeypatch.setattr(scan_service, "ist_now", lambda: scan_time)

    started = client.post("/api/scan", json={})
    assert started.status_code == 200
    job = wait_job(client, started.get_json()["job"]["id"])
    assert job["status"] == "done", job
    assert job["result"]["counts"]["total"] == 1
    assert job["result"]["counts"]["NEW"] == 1
    assert job["result"]["alerts_added"] == 1

    latest = client.get("/api/scan/latest").get_json()["scan"]
    assert latest["results"][0]["symbol"] == "AAA"
    assert latest["results"][0]["status_label"] == "NEW"

    history = client.get("/api/alerts/history.csv")
    assert history.status_code == 200
    assert "AAA" in history.data.decode("utf-8-sig")

    rows = json.loads(journal_path.read_text(encoding="utf-8"))
    assert rows[0]["symbol"] == "AAA"
    assert rows[0]["source"] == "scan"


def test_cached_backtest_job(client, isolated_state, monkeypatch):
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-11-20 09:15", periods=30, freq="5min", tz="Asia/Kolkata"),
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.5,
            "volume": 1000,
        }
    )
    trades = [
        {
            "entry_time": "2026-11-20T09:20:00+05:30",
            "exit_time": "2026-11-20T10:00:00+05:30",
            "entry_price": 100.0,
            "exit_price": 101.0,
            "qty": 10,
            "gross_pnl": 10.0,
            "costs": 2.0,
            "net_pnl": 8.0,
            "reason": "take_profit",
        }
    ]
    fake_result = {
        "metrics": {
            "trades": 1,
            "wins": 1,
            "win_rate_pct": 100.0,
            "total_pnl": 8.0,
            "total_return_pct": 0.008,
            "avg_win": 8.0,
            "avg_loss": 0.0,
            "max_drawdown_pct": 0.0,
            "cost_note": "test",
            "drawdown_note": "test",
        },
        "trades": trades,
        "equity_curve": [100000.0, 100008.0],
    }
    monkeypatch.setattr(backtest_service, "local_symbol_df", lambda symbol: (frame, "5m"))
    monkeypatch.setattr(backtest_service, "run_backtest", lambda *args, **kwargs: fake_result)

    started = client.post(
        "/api/backtest",
        json={
            "symbol": "RELIANCE",
            "strategy": "three_candle_bullish",
            "unit": "minutes",
            "interval": 5,
            "capital": 100000,
            "qty": 10,
            "use_cache": True,
        },
    )
    assert started.status_code == 200
    job = wait_job(client, started.get_json()["job"]["id"])
    assert job["status"] == "done", job
    assert job["result"]["ok"] is True
    assert job["result"]["source"] == "cache"
    assert job["result"]["metrics"]["trades"] == 1
    assert job["result"]["trades"][0]["net_pnl"] == 8.0


def test_backtest_unknown_strategy_reports_job_error(client, isolated_state):
    started = client.post("/api/backtest", json={"symbol": "RELIANCE", "strategy": "nope"})
    assert started.status_code == 200
    job = wait_job(client, started.get_json()["job"]["id"])
    assert job["status"] == "error"
    assert "Unknown strategy" in (job["error"] or "")


def test_job_route_404(client, isolated_state):
    assert client.get("/api/jobs/nope").status_code == 404
