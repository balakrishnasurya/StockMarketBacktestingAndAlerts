"""Position coordinates and re-arm snapshots used by the setup chart review."""
from datetime import date
from pathlib import Path
import sys
import pytest
import nifty_three_phase as n3
from services import nifty_trace
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_nifty_trace import _bars, _ladder, _events_triggered, _event


@pytest.mark.parametrize("side", ["CE", "PE"])
def test_each_arm_keeps_its_own_index_price_plan(side):
    events = _events_triggered()[:-1]
    for event in events:
        if event["phase"] == 2:
            event["side"] = side
    events.append(_event(3, "09:30", "armed", side, "Re-arm", price=101.0))
    cfg = n3.Nifty3PConfig(stop_pts=10, rr_target=2)
    payload = nifty_trace.build_setup_traces(events, _bars(), _ladder(), session_date=date(2026, 11, 25), gate_cfg=cfg)
    trace = payload["items"][0]
    arms = [event for event in trace["phase2"]["events"] if event["kind"] == "armed"]
    assert [arm["position_plan"]["entry"] for arm in arms] == [98, 101]
    assert [arm["trigger_level"] for arm in arms] == [98, 101]
    direction = 1 if side == "CE" else -1
    assert trace["position_plan"] == {"entry": 101, "stop": 101 - direction * 10, "target": 101 + direction * 20, "basis": "nifty_index"}


def test_trade_coordinates_use_session_local_bars_and_chart_epochs():
    bars = _bars()
    stamp = bars.timestamp.iloc[3]
    signal = n3.Signal(side="PE", signal_idx=13, signal_time=stamp, level=100, entry=96, stop=103, target=85.5, risk=7, breakout_idx=11, pullback_idx=12)
    trade = n3.Trade(side="PE", signal_idx=13, signal_time=stamp, entry_idx=13, entry_time=stamp, entry=96, stop=103, target=85.5, exit_idx=14, exit_time=bars.timestamp.iloc[4], exit=85.5, reason="target", risk=7, points=10.5, r_multiple=1.5, mfe_points=11, mae_points=1, bars_held=1, level=100)
    payload = nifty_trace.build_setup_traces(_events_triggered(), bars, _ladder(), session_date=date(2026, 11, 25), signals=[signal], trades=[trade], start_local=10)
    trace = payload["items"][0]
    assert trace["paper"]["entry_bar"] == 3
    assert trace["paper"]["exit_bar"] == 4
    assert trace["paper"]["entry_epoch"] == trace["phase2"]["trigger"]["epoch"]
    assert trace["paper"]["exit_epoch"] == nifty_trace._bar_epoch(bars, 4)
    assert trace["phase2"]["trigger"]["stop"] == 103
    assert trace["phase2"]["trigger"]["target"] == 85.5


def test_missing_configuration_does_not_invent_planned_prices():
    payload = nifty_trace.build_setup_traces(_events_triggered()[:-1], _bars(), _ladder(), session_date=date(2026, 11, 25))
    assert payload["items"][0]["position_plan"] is None


def test_trigger_without_paper_trade_still_uses_strategy_plan():
    cfg = n3.Nifty3PConfig(stop_pts=10, rr_target=2)
    payload = nifty_trace.build_setup_traces(_events_triggered(), _bars(), _ladder(), session_date=date(2026, 11, 25), gate_cfg=cfg)
    trigger = payload["items"][0]["phase2"]["trigger"]
    assert trigger["entry"] == 96
    assert trigger["stop"] == 106
    assert trigger["target"] == 76


def test_compact_controls_exist_once_and_shared_model_loads_before_dashboard(client):
    html = client.get('/?page=nifty').data.decode()
    for control in ('traceChartReview', 'replayTraceChartReview', 'traceSideFilter', 'traceSearchInput', 'traceKpis', 'setupTraceBody', 'replayTraceSideFilter', 'replayTraceSearchInput', 'replayTraceKpis', 'replayTraceBody'):
        assert html.count(f'id="{control}"') == 1
    assert html.index("nifty_trace_view.js") < html.index("setup_trace_log.js") < html.index("dashboard.js")
