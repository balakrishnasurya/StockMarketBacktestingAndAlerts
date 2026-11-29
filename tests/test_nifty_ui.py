"""UI contract for the NIFTY setup-trace highlight and replay phase mirror."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


REPLAY_IDS = (
    "replayPhaseBuild",
    "replayPhaseSupport",
    "replayPhaseResistance",
    "replayPhaseLevelCount",
    "replayPhaseSupportTag",
    "replayPhaseResistanceTag",
    "replayPhaseSupportLabel",
    "replayPhaseResistanceLabel",
    "replayPhaseProximityDot",
    "replayPhase2Basis",
    "replayPhase2Status",
    "replayPatternCEState",
    "replayPatternCEDetail",
    "replayPatternCEFlag",
    "replayPatternPEState",
    "replayPatternPEDetail",
    "replayPatternPEFlag",
    "replayPhase3Threshold",
    "replayPhasePcr",
    "replayGateCEState",
    "replayGateCEDetail",
    "replayGateCEFlag",
    "replayGatePEState",
    "replayGatePEDetail",
    "replayGatePEFlag",
    "replayTraceSummary",
    "replayTraceFocusChip",
    "replayTraceClearBtn",
    "replayTraceFilter",
    "replayTraceCsvBtn",
    "replayTraceList",
)


def test_nifty_page_has_replay_phase_panels_and_trace_log(client):
    response = client.get("/?page=nifty")
    assert response.status_code == 200
    html = response.data.decode("utf-8")
    for element_id in REPLAY_IDS:
        assert html.count(f'id="{element_id}"') == 1, element_id
    assert "Replay Setup Trace Log" in html
    assert "Bar close" in html
    assert "View jumps the replay to the setup's completion bar" in html


def test_nifty_trace_header_has_focus_controls(client):
    response = client.get("/?page=nifty")
    html = response.data.decode("utf-8")
    assert html.count('id="traceFocusChip"') == 1
    assert html.count('id="traceClearBtn"') == 1
    assert "View zooms the live chart to the setup" in html


def test_dashboard_wires_chart_focus_and_trace_views():
    script = (ROOT / "static" / "dashboard.js").read_text(encoding="utf-8")
    for snippet in (
        "focusSetupFor",
        "clearFocusFor",
        "applyFocusOverlay",
        "renderReplayPhases",
        "renderReplayTraces",
        "toggleLiveTraceView",
        "viewReplayTrace",
        "data-trace-view",
        "DeskCharts.focusSetup",
    ):
        assert snippet in script, snippet


def test_trace_css_has_selected_and_view_states():
    css = (ROOT / "static" / "nifty.css").read_text(encoding="utf-8")
    for snippet in (
        ".trace-row.is-selected",
        ".trace-view-btn",
        ".replay-phase-grid",
        ".replay-trace-card",
    ):
        assert snippet in css, snippet
