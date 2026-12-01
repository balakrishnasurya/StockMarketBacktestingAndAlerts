"""Tests for correlated setup traces (Phase 1 → 2 → 3 → paper)."""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import pandas as pd

import nifty_three_phase as n3
import services.nifty_desk as desk
import services.nifty_trace as trace_mod
from test_nifty_three_phase import base_config, pe_setup


def _bars() -> pd.DataFrame:
    times = pd.to_datetime(
        [
            "2026-11-25 09:15:00+05:30",
            "2026-11-25 09:20:00+05:30",
            "2026-11-25 09:25:00+05:30",
            "2026-11-25 09:30:00+05:30",
            "2026-11-25 09:35:00+05:30",
        ]
    )
    return pd.DataFrame(
        {
            "timestamp": times,
            "open": [101.0, 100.5, 99.5, 98.0, 96.0],
            "high": [101.5, 100.8, 99.8, 98.2, 96.2],
            "low": [100.5, 99.8, 98.0, 95.0, 85.0],
            "close": [101.0, 100.0, 98.5, 96.0, 85.5],
            "volume": 0.0,
        }
    )


def _ladder() -> n3.Ladder:
    return n3.Ladder(
        levels=[n3.Level(100.0, "WM", 3, 5, True)],
        aux=[],
        close=100.0,
        built_at=pd.Timestamp("2026-11-25 09:15:00+05:30"),
        tree_count=1,
        anchors=n3.Anchors(200.0, 100.0, 150.0, 120.0, 110.0, 90.0),
    )


def _event(
    index: int,
    stamp: str,
    kind: str,
    side: str,
    text: str,
    *,
    level: float | None = None,
    price: float | None = None,
    phase: int = 2,
) -> dict:
    return {
        "i": index,
        "time": stamp,
        "kind": kind,
        "side": side,
        "text": text,
        "phase": phase,
        "status": kind,
        "level": level,
        "price": price,
    }


def _oi_config() -> n3.Nifty3PConfig:
    return n3.Nifty3PConfig(
        oi_mode=n3.OI_MODE_LADDER,
        oi_threshold=7.0,
        oi_strike_band=100.0,
        oi_require_near=True,
    )


def _events_triggered() -> list[dict]:
    return [
        _event(0, "09:15", "levels", "", "Levels built", phase=1),
        _event(1, "09:20", "breakout", "PE", "PE breakdown below 100", level=100.0),
        _event(
            2,
            "09:25",
            "armed",
            "PE",
            "PE pullback armed @ 98",
            level=100.0,
            price=98.0,
        ),
        _event(
            3,
            "09:30",
            "trigger",
            "PE",
            "PE trigger @ 96",
            level=100.0,
            price=96.0,
        ),
    ]


def test_trace_groups_phase1_phase2_and_gate():
    payload = trace_mod.build_setup_traces(
        _events_triggered(),
        _bars(),
        _ladder(),
        session_date=date(2026, 11, 25),
        trigger_basis="intrabar",
        gate_rows=[n3.OIRow(100.0, 40.0, 60.0)],
        gate_cfg=_oi_config(),
        start_local=0,
        latest_local=4,
    )
    assert payload["counts"]["total"] == 1
    assert payload["counts"]["passed"] == 1
    item = payload["items"][0]
    assert item["side"] == "PE"
    assert item["phase1"]["level"] == 100.0
    assert item["phase1"]["tag"] == "WM"
    assert item["phase1"]["kind"] == "support"
    assert item["phase2"]["breakout"]["time"] == "09:20"
    assert item["phase2"]["armed"]["pullback"] == 98.0
    assert item["phase2"]["trigger"]["time"] == "09:30"
    assert item["phase2"]["trigger"]["entry"] == 96.0
    assert item["reached_phase3"] is True
    assert item["phase3"]["gate"] == "PASS"
    assert item["phase3"]["source"] == "live"
    assert item["result"] == "PASS"
    assert item["result_label"] == "PASSED"
    json.dumps(payload, allow_nan=False)


def test_trace_marks_expired_setup_and_wick():
    events = _events_triggered()[:-1] + [
        _event(
            3,
            "09:30",
            "wick",
            "PE",
            "PE wick broke 95.20 but close 96.00 did not confirm",
            level=100.0,
            price=95.2,
        ),
        _event(
            4,
            "09:35",
            "expired",
            "PE",
            "PE setup expired · no trigger within 1 bar(s)",
            level=100.0,
        ),
    ]
    payload = trace_mod.build_setup_traces(
        events,
        _bars(),
        _ladder(),
        session_date=date(2026, 11, 25),
        trigger_basis="close",
        gate_rows=[n3.OIRow(100.0, 40.0, 60.0)],
        gate_cfg=_oi_config(),
        start_local=0,
        latest_local=4,
    )
    item = payload["items"][0]
    assert item["result"] == "EXPIRED"
    assert item["result_label"] == "EXPIRED"
    assert item["reached_phase3"] is False
    assert item["phase3"]["gate"] == "NOT_REACHED"
    assert item["phase2"]["wick"]["time"] == "09:30"
    assert "wick broke" in item["phase2"]["wick"]["text"]
    assert item["paper"] is None
    assert payload["counts"]["not_triggered"] == 1


def test_trace_links_paper_trade_and_blocked_gate():
    bars = _bars()
    stamp = bars["timestamp"].iloc[3]
    signal = n3.Signal(
        side=n3.PE,
        signal_idx=3,
        signal_time=stamp,
        level=100.0,
        entry=96.0,
        stop=103.0,
        target=85.5,
        risk=7.0,
        breakout_idx=1,
        pullback_idx=2,
        entry_timing="Intrabar",
    )
    trade = n3.Trade(
        side=n3.PE,
        signal_idx=3,
        signal_time=stamp,
        entry_idx=3,
        entry_time=stamp,
        entry=96.0,
        stop=103.0,
        target=85.5,
        exit_idx=4,
        exit_time=bars["timestamp"].iloc[4],
        exit=85.5,
        reason="target",
        risk=7.0,
        points=10.5,
        r_multiple=1.5,
        mfe_points=11.0,
        mae_points=1.0,
        bars_held=1,
        level=100.0,
    )
    payload = trace_mod.build_setup_traces(
        _events_triggered(),
        bars,
        _ladder(),
        session_date=date(2026, 11, 25),
        trigger_basis="intrabar",
        gate_rows=[n3.OIRow(100.0, 60.0, 40.0)],
        gate_cfg=_oi_config(),
        signals=[signal],
        trades=[trade],
        start_local=0,
        latest_local=4,
    )
    item = payload["items"][0]
    assert item["result"] == "BLOCK"
    assert item["phase3"]["gate"] == "BLOCK"
    assert item["paper"]["r"] == 1.5
    assert item["paper"]["reason"] == "target"
    assert item["paper"]["state"] == "closed"
    assert item["paper"]["gate_applied"] is False


def test_merge_live_traces_keeps_first_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(
        trace_mod, "TRACE_STORE_FILE", tmp_path / "nifty_setup_traces.json"
    )

    def payload(gate: str, passed: bool) -> dict:
        return {
            "date": "2026-11-25",
            "trigger_basis": "intrabar",
            "items": [
                {
                    "id": "trace-1",
                    "seq": 1,
                    "date": "2026-11-25",
                    "side": "PE",
                    "result": "PASS" if passed else "BLOCK",
                    "result_label": "PASSED" if passed else "BLOCKED",
                    "result_tone": "pass" if passed else "block",
                    "reached_phase3": True,
                    "phase2": {"breakout": {"time": "09:20"}},
                    "phase3": {
                        "gate": gate,
                        "passed": passed,
                        "source": "live",
                        "observed_at": "09:30",
                    },
                    "paper": None,
                }
            ],
            "counts": {},
        }

    first = trace_mod.merge_live_traces(payload("PASS", True), persist=True)
    assert first["items"][0]["phase3"]["gate"] == "PASS"
    stored = json.loads(
        (tmp_path / "nifty_setup_traces.json").read_text(encoding="utf-8")
    )
    assert (
        stored["sessions"]["2026-11-25"]["intrabar|lv=auto"]["traces"][0]["phase3"][
            "gate"
        ]
        == "PASS"
    )

    second = trace_mod.merge_live_traces(payload("BLOCK", False), persist=True)
    assert second["items"][0]["phase3"]["gate"] == "PASS"
    assert second["items"][0]["result"] == "PASS"


def test_trace_carries_chart_coordinates():
    bars = _bars()
    payload = trace_mod.build_setup_traces(
        _events_triggered(),
        bars,
        _ladder(),
        session_date=date(2026, 11, 25),
        trigger_basis="intrabar",
        gate_rows=[n3.OIRow(100.0, 40.0, 60.0)],
        gate_cfg=_oi_config(),
        start_local=0,
        latest_local=4,
    )
    item = payload["items"][0]
    phase2 = item["phase2"]
    expected_epochs = {}
    for index in range(len(bars)):
        stamp = pd.Timestamp(bars["timestamp"].iloc[index])
        expected_epochs[index] = int(stamp.timestamp() + stamp.utcoffset().total_seconds())

    assert phase2["breakout"]["bar"] == 1
    assert phase2["breakout"]["epoch"] == expected_epochs[1]
    assert phase2["armed"]["bar"] == 2
    assert phase2["armed"]["epoch"] == expected_epochs[2]
    assert phase2["trigger"]["bar"] == 3
    assert phase2["trigger"]["epoch"] == expected_epochs[3]
    assert [event["bar"] for event in phase2["events"]] == [1, 2, 3]
    assert [event["epoch"] for event in phase2["events"]] == [
        expected_epochs[1],
        expected_epochs[2],
        expected_epochs[3],
    ]
    assert phase2["window"] == {
        "start_bar": 1,
        "end_bar": 3,
        "start_epoch": expected_epochs[1],
        "end_epoch": expected_epochs[3],
    }
    assert "i" not in phase2["breakout"]
    assert "i" not in phase2["trigger"]


def test_trace_from_real_pattern_events():
    df = pe_setup()
    config = base_config(entry_timing="Intrabar")
    pattern = n3.simulate_patterns(df, config, track_states=True)
    events = desk._events_for_states(
        pattern.states,
        df,
        pattern.signals,
        start_local=0,
        ladder=pattern.last_ladder,
    )
    trades = n3.simulate_trade_outcomes(pattern.signals, df, config)
    payload = trace_mod.build_setup_traces(
        events,
        df,
        pattern.last_ladder,
        session_date=df["timestamp"].iloc[0].date(),
        trigger_basis="intrabar",
        gate_rows=[n3.OIRow(100.0, 40.0, 60.0)],
        gate_cfg=_oi_config(),
        signals=pattern.signals,
        trades=trades,
        start_local=0,
        latest_local=len(df) - 1,
    )
    assert len(payload["items"]) == 1
    item = payload["items"][0]
    assert item["side"] == "PE"
    assert item["phase1"]["level"] == 100.0
    assert item["phase2"]["trigger"]["time"] == "09:30"
    assert item["phase3"]["gate"] == "PASS"
    assert item["paper"]["r"] == 1.5
