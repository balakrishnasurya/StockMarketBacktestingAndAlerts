"""Tests for correlated setup traces (Phase 1 → 2 → 3 → paper)."""
from __future__ import annotations

import json
import logging
import sys
from datetime import date
from pathlib import Path

import pytest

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


def test_trace_captures_breakout_and_armed_oi_snapshots():
    payload = trace_mod.build_setup_traces(
        _events_triggered()[:-1],  # breakout + armed, no trigger yet
        _bars(),
        _ladder(),
        session_date=date(2026, 11, 25),
        gate_rows=[n3.OIRow(100.0, 40.0, 60.0)],
        gate_cfg=_oi_config(),
        start_local=0,
        latest_local=4,
    )
    item = payload["items"][0]
    for key in ("phase3_breakout", "phase3_armed"):
        gate = item[key]
        assert gate["gate"] == "PASS"
        assert gate["source"] == "live"
        assert gate["diff"] == pytest.approx(20.0)  # PE: call 60 - put 40
        assert gate["put_oi"] == pytest.approx(40.0)
        assert gate["call_oi"] == pytest.approx(60.0)
        assert gate["observed_at"]
    json.dumps(payload, allow_nan=False)


def test_merge_live_traces_freezes_first_breakout_and_armed_gate(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        trace_mod, "TRACE_STORE_FILE", tmp_path / "nifty_setup_traces.json"
    )

    def payload(diff: float) -> dict:
        gate = {
            "gate": "BLOCK",
            "passed": False,
            "available": True,
            "strike": 100.0,
            "diff": diff,
            "threshold": 12.0,
            "put_oi": 10.0,
            "call_oi": 10.0 + diff,
            "pcr": 1.0,
            "source": "live",
            "observed_at": "09:25",
        }
        return {
            "date": "2026-11-25",
            "items": [
                {
                    "id": "trace-early-1",
                    "seq": 1,
                    "date": "2026-11-25",
                    "side": "PE",
                    "variant": "auto",
                    "result": "PENDING",
                    "phase2": {
                        "breakout": {"time": "09:20"},
                        "armed": {"time": "09:25"},
                        "outcome": "pending",
                    },
                    "phase3": {"gate": "NOT_REACHED", "source": "none"},
                    "phase3_breakout": dict(gate),
                    "phase3_armed": dict(gate),
                    "paper": None,
                }
            ],
            "counts": {},
        }

    first = trace_mod.merge_live_traces(payload(3.0), persist=True)
    assert first["items"][0]["phase3_breakout"]["diff"] == pytest.approx(3.0)
    second = trace_mod.merge_live_traces(payload(9.0), persist=True)
    assert second["items"][0]["phase3_breakout"]["diff"] == pytest.approx(3.0)
    assert second["items"][0]["phase3_armed"]["diff"] == pytest.approx(3.0)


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


def test_trace_trigger_level_follows_the_latest_rearm():
    """A re-armed pullback moves the trigger; the trace must not stay stale.

    Dec 3 repro: arm on the 10:15 pullback low 25,594.30 (trigger 25,593.30),
    re-arm on the 10:25 pullback low 25,597.20 (trigger 25,596.20). The setup
    row must report 25,596.20, matching the armed node and the fired trigger.
    """
    bars = _bars()
    events = [
        _event(0, "09:15", "levels", "", "Levels built", phase=1),
        _event(1, "09:20", "breakout", "PE", "PE breakdown below 100", level=100.0),
        _event(
            2,
            "09:25",
            "armed",
            "PE",
            "PE pullback armed @ 98.00",
            level=100.0,
            price=98.0,
        ),
        _event(
            3,
            "09:30",
            "armed",
            "PE",
            "PE pullback armed @ 98.60",
            level=100.0,
            price=98.6,
        ),
        _event(
            4,
            "09:35",
            "trigger",
            "PE",
            "PE trigger @ 97.40",
            level=100.0,
            price=97.4,
        ),
    ]
    payload = trace_mod.build_setup_traces(
        events,
        bars,
        _ladder(),
        session_date=date(2026, 11, 25),
        start_local=0,
        latest_local=4,
    )
    item = payload["items"][0]
    assert item["phase2"]["armed"]["pullback"] == pytest.approx(98.6)
    assert item["phase2"]["armed"]["trigger_level"] == pytest.approx(98.6)
    assert item["phase2"]["trigger_level"] == pytest.approx(98.6)
    assert item["phase2"]["trigger"]["entry"] == pytest.approx(97.4)
    print("✅ test_trace_trigger_level_follows_the_latest_rearm PASSED")


def test_trace_trigger_level_keeps_single_arm_value():
    """Without a re-arm the first (and only) pullback still defines the trigger."""
    bars = _bars()
    events = [
        _event(0, "09:15", "levels", "", "Levels built", phase=1),
        _event(1, "09:20", "breakout", "PE", "PE breakdown below 100", level=100.0),
        _event(
            2,
            "09:25",
            "armed",
            "PE",
            "PE pullback armed @ 98.00",
            level=100.0,
            price=98.0,
        ),
        _event(
            3,
            "09:30",
            "trigger",
            "PE",
            "PE trigger @ 97.40",
            level=100.0,
            price=97.4,
        ),
    ]
    payload = trace_mod.build_setup_traces(
        events,
        bars,
        _ladder(),
        session_date=date(2026, 11, 25),
        start_local=0,
        latest_local=4,
    )
    item = payload["items"][0]
    assert item["phase2"]["trigger_level"] == pytest.approx(98.0)
    print("✅ test_trace_trigger_level_keeps_single_arm_value PASSED")


def test_trace_marks_end_of_data_trade_open():
    """E6: a trade the engine marks with ``end_of_data`` is open, not closed."""
    bars = _bars()
    stamp = bars["timestamp"].iloc[3]
    signal = n3.Signal(
        side=n3.PE,
        signal_idx=3,
        signal_time=stamp,
        level=100.0,
        entry=96.0,
        stop=200.0,  # far above the frame high: never hit
        target=1.0,  # far below the frame low: never hit
        risk=104.0,
        breakout_idx=1,
        pullback_idx=2,
    )
    trade = n3.simulate_trade_outcomes(
        [signal], bars, n3.Nifty3PConfig()
    )[0]
    # The engine's mark-to-market sentinel: exit_idx is the last bar and the
    # exit price / R are marks, because the position never hit stop or target.
    assert trade.reason == "end_of_data"
    assert trade.exit_idx == 4

    payload = trace_mod.build_setup_traces(
        _events_triggered(),
        bars,
        _ladder(),
        session_date=date(2026, 11, 25),
        gate_rows=[n3.OIRow(100.0, 40.0, 60.0)],
        gate_cfg=_oi_config(),
        signals=[signal],
        trades=[trade],
        start_local=0,
        latest_local=4,
    )
    item = payload["items"][0]
    # Open position: the unrealised mark R is still exposed, never as closed.
    assert item["paper"]["state"] == "open"
    assert item["paper"]["reason"] == "end_of_data"
    assert item["paper"]["exit"] == round(trade.exit, 2)
    assert item["paper"]["r"] == round(float(trade.r_multiple), 3)
    assert item["paper"]["r"] > 0  # mark gain: PE entry 96 -> mark 85.5
    # The trace result stays the Phase-3 gate verdict, not a paper win/loss.
    assert item["result"] == "PASS"
    assert item["result_label"] == "PASSED"
    json.dumps(payload, allow_nan=False)


def test_merge_live_traces_keeps_first_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(
        trace_mod, "TRACE_STORE_FILE", tmp_path / "nifty_setup_traces.json"
    )

    def payload(gate: str, passed: bool) -> dict:
        return {
            "date": "2026-11-25",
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
        stored["sessions"]["2026-11-25"]["lv=auto"]["traces"][0]["phase3"][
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
    config = base_config()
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
    assert item["paper"]["r"] == pytest.approx((96.2 - 80.5) / 30.0, abs=1e-3)


# ── Store persistence: version guard, unreadable stores, gate freezing ────


def _store_payload(
    *,
    gate: str,
    passed,
    source: str,
    result: str,
    session: str = "2026-11-25",
) -> dict:
    return {
        "date": session,
        "items": [
            {
                "id": "trace-1",
                "seq": 1,
                "date": session,
                "side": "PE",
                "result": result,
                "result_label": result,
                "result_tone": "unknown",
                "reached_phase3": True,
                "phase2": {"breakout": {"time": "09:20"}},
                "phase3": {
                    "gate": gate,
                    "passed": passed,
                    "source": source,
                    "observed_at": "09:30",
                },
                "paper": None,
            }
        ],
        "counts": {},
    }


def _stored_traces(path: Path, session: str = "2026-11-25") -> list[dict]:
    store = json.loads(path.read_text(encoding="utf-8"))
    return store["sessions"][session]["lv=auto"]["traces"]


def test_merge_live_traces_freezes_unknown_first_gate(tmp_path, monkeypatch):
    """S15: an UNKNOWN first snapshot is the record — never back-filled."""
    path = tmp_path / "nifty_setup_traces.json"
    monkeypatch.setattr(trace_mod, "TRACE_STORE_FILE", path)

    first = trace_mod.merge_live_traces(
        _store_payload(
            gate="UNKNOWN", passed=None, source="live", result="UNKNOWN"
        ),
        persist=True,
    )
    assert first["items"][0]["phase3"]["gate"] == "UNKNOWN"

    merged = trace_mod.merge_live_traces(
        _store_payload(
            gate="PASS", passed=True, source="late_snapshot", result="PASS"
        ),
        persist=True,
    )
    item = merged["items"][0]
    assert item["phase3"]["gate"] == "UNKNOWN"
    assert item["phase3"]["passed"] is None
    assert item["result"] == "UNKNOWN"
    assert item.get("gate_locked") is True
    assert _stored_traces(path)[0]["phase3"]["gate"] == "UNKNOWN"


def test_newer_trace_store_version_is_refused(tmp_path, monkeypatch, caplog):
    """S14: a store written by a newer build is never merged or rewritten."""
    path = tmp_path / "nifty_setup_traces.json"
    path.write_text(
        json.dumps(
            {
                "version": 99,
                "sessions": {
                    "2026-11-24": {
                        "intrabar|lv=auto": {"traces": [{"id": "stored"}]}
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    before = path.read_bytes()
    monkeypatch.setattr(trace_mod, "TRACE_STORE_FILE", path)

    with caplog.at_level(logging.WARNING, logger="services.nifty_trace"):
        merged = trace_mod.merge_live_traces(
            _store_payload(
                gate="PASS", passed=True, source="live", result="PASS"
            ),
            persist=True,
        )

    assert path.read_bytes() == before
    assert [item["id"] for item in merged["items"]] == ["trace-1"]
    assert merged["items"][0]["phase3"]["gate"] == "PASS"
    assert "newer build" in caplog.text


def test_older_trace_store_version_still_loads(tmp_path, monkeypatch):
    """S14: older/absent versions keep loading as before."""
    path = tmp_path / "nifty_setup_traces.json"
    path.write_text(
        json.dumps(
            {
                "version": 0,
                "sessions": {
                    "2026-11-25": {
                        "intrabar|lv=auto": {
                            "traces": [
                                {
                                    "id": "trace-1",
                                    "seq": 1,
                                    "phase2": {"breakout": {"time": "09:20"}},
                                    "phase3": {
                                        "gate": "BLOCK",
                                        "passed": False,
                                        "source": "live",
                                    },
                                    "result": "BLOCK",
                                }
                            ]
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(trace_mod, "TRACE_STORE_FILE", path)

    merged = trace_mod.merge_live_traces(
        _store_payload(gate="PASS", passed=True, source="live", result="PASS"),
        persist=True,
    )
    assert merged["items"][0]["phase3"]["gate"] == "BLOCK"
    assert merged["items"][0]["result"] == "BLOCK"


def test_absent_trace_store_version_still_loads(tmp_path, monkeypatch):
    """S14: a pre-version store (no ``version`` key) keeps loading as today."""
    path = tmp_path / "nifty_setup_traces.json"
    path.write_text(
        json.dumps(
            {
                "sessions": {
                    "2026-11-25": {
                        "intrabar|lv=auto": {
                            "traces": [
                                {
                                    "id": "trace-1",
                                    "seq": 1,
                                    "phase2": {"breakout": {"time": "09:20"}},
                                    "phase3": {
                                        "gate": "BLOCK",
                                        "passed": False,
                                        "source": "live",
                                    },
                                    "result": "BLOCK",
                                }
                            ]
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(trace_mod, "TRACE_STORE_FILE", path)

    merged = trace_mod.merge_live_traces(
        _store_payload(gate="PASS", passed=True, source="live", result="PASS"),
        persist=True,
    )
    assert merged["items"][0]["phase3"]["gate"] == "BLOCK"
    assert merged["items"][0]["result"] == "BLOCK"


@pytest.mark.parametrize(
    "version_json",
    [
        "1e999",        # JSON float literal that decodes to ``inf``
        str(10**400),   # int too large for ``float()`` (OverflowError)
        '"garbage"',    # string
        "null",         # None
        '{"nested": 1}',  # object
        "1e300",        # finite, but absurdly newer than TRACE_STORE_VERSION
    ],
)
def test_malformed_trace_store_version_is_refused(
    tmp_path, monkeypatch, caplog, version_json
):
    """D2: no stored ``version`` value may raise out of the trace-store read.

    A hand-edited/corrupt version must be treated like an unreadable store:
    merge skipped, WARNING logged, file untouched — never an exception (e.g.
    ``OverflowError``) escaping into ``/api/nifty/live``.
    """
    path = tmp_path / "nifty_setup_traces.json"
    path.write_text(
        '{"version": '
        + version_json
        + ', "sessions": {"2026-11-24": {"lv=auto": '
        '{"traces": [{"id": "stored"}]}}}}',
        encoding="utf-8",
    )
    before = path.read_bytes()
    monkeypatch.setattr(trace_mod, "TRACE_STORE_FILE", path)

    with caplog.at_level(logging.WARNING, logger="services.nifty_trace"):
        merged = trace_mod.merge_live_traces(
            _store_payload(
                gate="PASS", passed=True, source="live", result="PASS"
            ),
            persist=True,
        )

    assert path.read_bytes() == before
    assert [item["id"] for item in merged["items"]] == ["trace-1"]
    assert merged["items"][0]["phase3"]["gate"] == "PASS"
    assert "left untouched" in caplog.text


def test_corrupt_trace_store_is_not_overwritten(tmp_path, monkeypatch, caplog):
    """S1: the merge aborts instead of replacing an unreadable store."""
    path = tmp_path / "nifty_setup_traces.json"
    path.write_text("{ not valid json", encoding="utf-8")
    before = path.read_bytes()
    monkeypatch.setattr(trace_mod, "TRACE_STORE_FILE", path)

    with caplog.at_level(logging.WARNING, logger="services.nifty_trace"):
        merged = trace_mod.merge_live_traces(
            _store_payload(
                gate="PASS", passed=True, source="live", result="PASS"
            ),
            persist=True,
        )

    assert path.read_bytes() == before
    assert merged["items"][0]["phase3"]["gate"] == "PASS"
    assert "left untouched" in caplog.text


def test_trace_store_write_failure_is_logged(tmp_path, monkeypatch, caplog):
    """S2: a failed trace-store write is logged, not silently dropped."""
    path = tmp_path / "nifty_setup_traces.json"
    monkeypatch.setattr(trace_mod, "TRACE_STORE_FILE", path)
    monkeypatch.setattr(trace_mod, "write_json", lambda target, data: False)

    with caplog.at_level(logging.WARNING, logger="services.nifty_trace"):
        merged = trace_mod.merge_live_traces(
            _store_payload(
                gate="PASS", passed=True, source="live", result="PASS"
            ),
            persist=True,
        )

    assert merged["items"][0]["phase3"]["gate"] == "PASS"
    assert not path.exists()
    assert "Could not persist setup traces" in caplog.text


def test_pending_armed_setup_exposes_a_current_gate():
    """A waiting setup keeps a live "current" gate beside the frozen snapshots."""
    events = [
        _event(0, "09:15", "levels", "", "Levels built", phase=1),
        _event(1, "09:20", "breakout", "CE", "CE breakout above 100", level=100.0),
        _event(
            2,
            "09:25",
            "armed",
            "CE",
            "CE pullback armed @ 98",
            level=100.0,
            price=98.0,
        ),
    ]
    payload = trace_mod.build_setup_traces(
        events,
        _bars(),
        _ladder(),
        session_date=date(2026, 11, 25),
        gate_rows=[n3.OIRow(100.0, 60.0, 40.0)],
        gate_cfg=_oi_config(),
        start_local=0,
        latest_local=4,
    )
    item = payload["items"][0]
    current = item["phase3_current"]
    assert current["gate"] == "PASS"
    assert current["trigger"] == 98.0
    assert current["setup_id"] == item["id"]
    assert current["source"] == "live"
    assert item["phase2"]["outcome"] == "pending"
    assert item["phase3"]["gate"] == "NOT_REACHED"
    assert "option_plan_armed" not in item

    triggered = trace_mod.build_setup_traces(
        _events_triggered(),
        _bars(),
        _ladder(),
        session_date=date(2026, 11, 25),
        gate_rows=[n3.OIRow(100.0, 60.0, 40.0)],
        gate_cfg=_oi_config(),
        start_local=0,
        latest_local=4,
    )
    assert "phase3_current" not in triggered["items"][0]


def test_current_gate_refreshes_while_frozen_gates_stay(tmp_path, monkeypatch):
    """BLOCK -> PASS moves phase3_current only; breakout/armed stay frozen."""
    monkeypatch.setattr(trace_mod, "TRACE_STORE_FILE", tmp_path / "traces.json")
    events = [
        _event(0, "09:15", "levels", "", "Levels built", phase=1),
        _event(1, "09:20", "breakout", "CE", "CE breakout above 100", level=100.0),
        _event(
            2,
            "09:25",
            "armed",
            "CE",
            "CE pullback armed @ 98",
            level=100.0,
            price=98.0,
        ),
    ]
    blocked = trace_mod.build_setup_traces(
        events,
        _bars(),
        _ladder(),
        session_date=date(2026, 11, 25),
        gate_rows=[n3.OIRow(100.0, 40.0, 60.0)],
        gate_cfg=_oi_config(),
        start_local=0,
        latest_local=4,
    )
    first = trace_mod.merge_live_traces(blocked, persist=True)
    item = first["items"][0]
    assert item["phase3_current"]["gate"] == "BLOCK"
    assert item["phase3_armed"]["gate"] == "BLOCK"

    passing = trace_mod.build_setup_traces(
        events,
        _bars(),
        _ladder(),
        session_date=date(2026, 11, 25),
        gate_rows=[n3.OIRow(100.0, 60.0, 40.0)],
        gate_cfg=_oi_config(),
        start_local=0,
        latest_local=4,
    )
    second = trace_mod.merge_live_traces(passing, persist=True)
    item = second["items"][0]
    assert item["phase3_current"]["gate"] == "PASS"
    assert item["phase3_armed"]["gate"] == "BLOCK"
    assert item["phase3_breakout"]["gate"] == "BLOCK"
