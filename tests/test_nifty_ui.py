"""UI contract for the NIFTY setup-trace highlight and replay phase mirror."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


REPLAY_IDS = (    "replayPhaseBuild",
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


TRACK_IDS = (
    "trackAutoBtn",
    "trackCuratedBtn",
    "levelEditorBtn",
    "levelEditorCard",
    "levelEditorRevision",
    "levelEditorSeeded",
    "autoLevelList",
    "curatedLevelList",
    "levelAddForm",
    "levelAddPrice",
    "levelAddTag",
    "levelSyncBtn",
    "levelResetBtn",
    "levelEditorClose",
    "autoLevelMeta",
    "curatedLevelMeta",
    "curatedPhaseBuild",
    "curatedPhaseSupport",
    "curatedPhaseResistance",
    "curatedPhaseLevelCount",
    "curatedPhaseSupportTag",
    "curatedPhaseResistanceTag",
    "curatedPhaseSupportLabel",
    "curatedPhaseResistanceLabel",
    "curatedPhase2Status",
    "curatedPatternCEState",
    "curatedPatternPEDetail",
    "curatedGateCEState",
    "curatedGatePEDetail",
    "paperAutoR",
    "curatedPaperR",
    "curatedPaperOpen",
    "curatedPaperRealized",
    "curatedPaperClosed",
    "curatedPaperRecent",
    "curatedPaperEquity",
    "eventTrackFilter",
    "traceTrackFilter",
    "phaseGateScope",
    "curatedPhaseGateScope",
)


def test_nifty_page_has_two_track_panels_and_level_editor(client):
    response = client.get("/?page=nifty")
    assert response.status_code == 200
    html = response.data.decode("utf-8")
    for element_id in TRACK_IDS:
        assert html.count(f'id="{element_id}"') == 1, element_id
    assert html.count('data-track-panel="curated"') == 3
    assert html.count('data-track-panel="auto"') == 3
    assert html.count('data-paper-track="curated"') == 1
    assert "Phase 1 · Level Editor" in html
    assert "Sync from auto" in html


def test_dashboard_wires_two_tracks_and_level_editor():
    script = (ROOT / "static" / "dashboard.js").read_text(encoding="utf-8")
    for snippet in (
        "renderTracks",
        "syncTrackControls",
        "toggleTrack",
        "renderPaperTracks",
        "renderPaperPanel",
        "renderLevelsState",
        "postLevels",
        "handleLevelListClick",
        "handleLevelPriceChange",
        "data-level-lock",
        "data-level-remove",
        "data-level-restore",
        "nifty_level_tracks",
        "eventTrackFilter",
        "traceTrackFilter",
        "payload.zoneLevels",
        "primaryTrack",
    ):
        assert snippet in script, snippet


def test_nifty_css_has_track_and_editor_states():
    css = (ROOT / "static" / "nifty.css").read_text(encoding="utf-8")
    for snippet in (
        ".track-switch",
        ".track-badge.curated",
        ".phase-bodies",
        ".paper-tracks",
        ".level-row",
        ".level-lock-btn",
        ".level-price-input",
    ):
        assert snippet in css, snippet
