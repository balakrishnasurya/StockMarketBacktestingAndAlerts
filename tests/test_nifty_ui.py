"""UI contract for the NIFTY setup-trace highlight and replay phase mirror."""
from __future__ import annotations

import re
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
    "replayTraceCsvBtn",
    "replayTraceBody",
    "replayTraceTrackFilter",
)

# Replay now mirrors the live desk's interactive controls end to end: Phase-1
# tracks + level editor, Phase-2 basis, Phase-3 gate, chart head/tools, option
# chain, paper account and phase event log.
REPLAY_PARITY_IDS = (
    "replayTrackAutoBtn",
    "replayTrackCuratedBtn",
    "replayLevelEditorBtn",
    "replayLevelEditorCard",
    "replayLevelEditorRevision",
    "replayLevelEditorSeeded",
    "replayLevelSyncBtn",
    "replayLevelResetBtn",
    "replayLevelEditorClose",
    "replayAutoLevelMeta",
    "replayAutoLevelList",
    "replayCuratedLevelMeta",
    "replayCuratedLevelList",
    "replayLevelAddForm",
    "replayLevelAddPrice",
    "replayLevelAddTag",
    "replayPhase3Select",
    "replayCuratedPhaseBuild",
    "replayCuratedPhaseSupport",
    "replayCuratedPhaseResistance",
    "replayCuratedPhaseLevelCount",
    "replayCuratedPhaseProximityDot",
    "replayCuratedPhase2Status",
    "replayCuratedPatternCEState",
    "replayCuratedPatternPEDetail",
    "replayCuratedPhaseGateScope",
    "replayCuratedGateCEState",
    "replayCuratedGatePEDetail",
    "replayLevelCount",
    "replayChartReset",
    "replayHudO",
    "replayHudChg",
    "replayChartOhlcSummary",
    "replayChainTitle",
    "replayChainTbody",
    "replayChainCallTotal",
    "replayChainPcr",
    "replayChainRatioCall",
    "replayEventTrackFilter",
    "replayPhaseLog1",
    "replayPhaseLog2",
    "replayPhaseLog3",
    "replayPhaseLogMeta1",
    "replayPaperPnlChip",
    "replayPaperAutoR",
    "replayPaperOpen",
    "replayPaperRealized",
    "replayPaperClosed",
    "replayPaperRecent",
    "replayPaperEquity",
    "replayCuratedPaperR",
    "replayCuratedPaperOpen",
    "replayCuratedPaperRecent",
)


def test_nifty_page_has_replay_phase_panels_and_trace_log(client):
    response = client.get("/?page=nifty")
    assert response.status_code == 200
    html = response.data.decode("utf-8")
    for element_id in REPLAY_IDS + REPLAY_PARITY_IDS:
        assert html.count(f'id="{element_id}"') == 1, element_id
    assert "Replay Setup Trace Log" in html
    assert "View jumps the replay to the setup's entry or latest known event" in html
    # The replay desk carries the same Auto / Curated track panels and paper
    # accounts as the live desk, plus the Phase-1 custom-level input.
    assert html.count('data-replay-track-panel="auto"') == 3
    assert html.count('data-replay-track-panel="curated"') == 3
    assert html.count('data-replay-paper-track="auto"') == 1
    assert html.count('data-replay-paper-track="curated"') == 1
    assert "Replay Level Editor" in html
    assert "Add price" in html


def test_nifty_trace_header_has_focus_controls(client):
    response = client.get("/?page=nifty")
    html = response.data.decode("utf-8")
    assert html.count('id="traceFocusChip"') == 1
    assert html.count('id="traceClearBtn"') == 1
    assert "View zooms the live chart to the setup" in html


# Both desks use the same expandable table with independent controls.
LIVE_TRACE_V2_IDS = (
    "setupTraceCard",
    "traceBasisChip",
    "traceKpis",
    "traceHideNoTrade",
    "traceTrackFilter",
    "traceSideFilter",
    "traceSearchInput",
    "traceExpandAll",
    "traceExpandAllLabel",
    "traceCsvBtn",
    "setupTraceBody",
    "traceFooterCount",
    "traceToast",
    "traceToastTitle",
    "traceToastSide",
    "traceToastCoords",
)


def test_nifty_page_has_the_setup_trace_v2_table(client):
    html = client.get("/?page=nifty").data.decode("utf-8")
    for element_id in LIVE_TRACE_V2_IDS:
        assert html.count(f'id="{element_id}"') == 1, element_id
    # The table carries all nine columns and sortable headers.
    for column in ("Setup", "Time (IST)", "Side", "Key Level", "Trade Levels", "Pipeline", "R:R", "Outcome / P&amp;L", "Chart"):
        assert column in html, column
    assert html.count('data-sort="setup"') == 2
    assert html.count('data-sort="outcome"') == 2
    assert 'aria-label="Setup status filters"' in html
    assert 'class="stl-note"' in html
    assert 'Phase-2-only' in html
    # The chart-sync toast sits outside the card so position:fixed can escape
    # the card's layout containment and stay visible after View scrolls away.
    assert html.index('id="traceFooterCount"') < html.index('id="traceToast"')
    # Both old card lists have been replaced by tables.
    assert 'id="setupTraceList"' not in html
    assert 'id="traceFilter"' not in html
    assert 'id="traceDirectionFilter"' not in html
    assert 'id="traceStateFilter"' not in html
    assert 'id="replayTraceList"' not in html


def test_replay_uses_the_live_setup_trace_table_with_independent_controls(client):
    html = client.get("/?page=nifty").data.decode("utf-8")
    ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids) == len(set(ids)), "live and replay must not share DOM IDs"
    for live_id in LIVE_TRACE_V2_IDS:
        replay_id = re.sub(r"^(setupTrace|trace)", "replayTrace", live_id)
        replay_id = {"replayTraceCard": "replaySetupTraceCard", "replayTraceBasisChip": "replayTraceSummary"}.get(replay_id, replay_id)
        assert html.count(f'id="{replay_id}"') == 1, replay_id
    assert html.count('class="stl-table"') == 2
    assert html.count('class="stl-footer"') == 2
    assert "Table and CSV show only the trace state available at the current replay candle" in html
    for retired in ("replayTraceFilter", "replayTraceDirectionFilter", "replayTraceStateFilter"):
        assert f'id="{retired}"' not in html


def test_setup_trace_view_module_loads_before_dashboard(client):
    html = client.get("/?page=nifty").data.decode("utf-8")
    assert html.count("setup_trace_log.js") == 1
    assert html.index("nifty_trace_view.js") < html.index("setup_trace_log.js")
    assert html.index("setup_trace_log.js") < html.index("dashboard.js")


def test_dashboard_wires_the_setup_trace_log_view():
    script = _script()
    for snippet in (
        "initSetupTraceLog",
        "new window.SetupTraceLog.SetupTraceLog",
        "this.setupTraceLog.setPayload(payload)",
        "this.setupTraceLog.setUnavailable(",
        "positionFor: (trace) => this.tracePosition(trace, 'live')",
        "onView: (trace) => this.toggleLiveTraceView(trace.id, { silent: true })",
        "onClear: () => this.clearTraceView({ silent: true })",
    ):
        assert snippet in script, snippet
    # The retired live-trace controls no longer have duplicate handlers.
    assert "on($('#traceFilter')" not in script
    assert "on($('#setupTraceList')" not in script
    assert "on($('#traceCsvBtn')" not in script
    assert "on($('#traceTrackFilter')" not in script


def test_setup_trace_view_module_exports_projection_helpers():
    module = (ROOT / "static" / "setup_trace_log.js").read_text(encoding="utf-8")
    for snippet in (
        "function buildRows(",
        "function filterRows(",
        "function sortRows(",
        "function laneOf(",
        "function outcomeOf(",
        "function pipelineOf(",
        "function timelineOf(",
        "function csvCell(",
        "class SetupTraceLog",
        "root.SetupTraceLog = api",
    ):
        assert snippet in module, snippet


def test_setup_trace_v2_css_has_the_table_states():
    css = (ROOT / "static" / "nifty.css").read_text(encoding="utf-8")
    for snippet in (
        ".stl-kpi.is-active",
        ".stl-row.is-selected",
        ".stl-row.is-expanded",
        ".stl-drawer-inner",
        ".stl-detail-grid",
        ".stl-progress-fill.is-win",
        ".stl-switch input:checked + .stl-switch-track",
        ".stl-toast.is-visible",
        ".stl-row:focus-visible",
        ".stl-detail-title.emerald",
        ".stl-phase2-note",
        ".stl-note",
    ):
        assert snippet in css, snippet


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
        ".stl-card",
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
    "levelSaveBtn",
    "levelEditorNote",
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
    assert html.count("Import all Auto") == 2


def test_dashboard_wires_two_tracks_and_level_editor():
    script = (ROOT / "static" / "dashboard.js").read_text(encoding="utf-8")
    for snippet in (
        "renderTracks",
        "syncTrackControls",
        "toggleTrack",
        "renderPaperTracks",
        "renderPaperPanel",
        "renderLevelsState",
        "saveLevels",
        "importAutoLevel",
        "handleLevelListClick",
        "handleLevelPriceChange",
        "data-level-lock",
        "data-level-remove",
        "data-level-import",
        "curatedEditor",
        "nifty_level_tracks",
        "eventTrackFilter",
        "payload.zoneLevels",
        "primaryTrack",
    ):
        assert snippet in script, snippet


def test_dashboard_wires_replay_parity():
    script = _script()
    for snippet in (
        "replayTracks",
        "toggleReplayTrack",
        "syncReplayTrackControls",
        "toggleReplayLevelEditor",
        "renderReplayLevelsState",
        "receiveSavedLevels",
        "handleReplayLevelListClick",
        "handleReplayLevelPriceChange",
        "replayLevelSaveBtn",
        "source: 'replay'",
        "renderReplayChain",
        "renderReplayPaper",
        "renderReplayEvents",
        "renderEventBuckets",
        "replayPhase3Select",
        "replayChartStyle",
        "replayDrawingTool",
        "drawingNamespace: 'replay'",
        "tracks: (this.replayTracks.length ? this.replayTracks : ['auto']).join(',')",
        "oi_threshold: String(this.replayOiThreshold",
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
        ".level-carry-btn",
        ".level-carry-toggle",
        ".level-price-input",
    ):
        assert snippet in css, snippet


# ── FIX-E: dashboard behaviour contracts ────────────────────────────────
def _script():
    return (ROOT / "static" / "dashboard.js").read_text(encoding="utf-8")


def test_nifty_range_pills_map_explicit_session_counts():
    script = _script()
    assert "const NIFTY_RANGE_SESSIONS = { today: 1, '2d': 2, '4d': 4, '8d': 8, all: Infinity };" in script
    assert "function niftyRangeSessions(range) {" in script
    # renderChart() and chartRangeCoversDate() share the explicit map.
    assert script.count("const keep = Math.min(niftyRangeSessions(this.chartRange), sessions.length);") >= 2
    assert "else if (this.chartRange === '2d') keep = Math.min(2, sessions.length);" not in script
    # 4D/8D are only marked active when the payload covers them, and explain why.
    assert "Boolean(coverable[button.dataset.range]) && button.dataset.range === this.chartRange" in script
    assert "Showing all loaded sessions." in script


def test_nifty_range_pills_wait_for_the_first_payload():
    script = _script()
    # Before the payload lands there is no coverage to judge: the pills stay
    # enabled, say the chart is loading, and keep the default range selected
    # (the old code marked every pill aria-disabled with "needs 1 sessions").
    assert "button.title = 'Loading chart…';" in script
    assert script.index("button.title = 'Loading chart…';") < script.index("coverable[button.dataset.range] = available;")
    assert "button.setAttribute('aria-disabled', 'false');" in script
    # Once data exists, coverage titles use correct pluralisation.
    assert "session${wanted === 1 ? '' : 's'}" in script


def test_nifty_vwap_needs_volume_and_resets_per_session():
    script = _script()
    assert "function niftyDayKey(time) {" in script
    assert "const day = niftyDayKey(bar.time);" in script
    # No cumulative-mean fallback mislabelled as VWAP.
    assert "typicalSum / count" not in script
    assert "const vwapAvailable = volume.some((bar) => Number(bar.value) > 0);" in script
    assert "vwap: vwapAvailable ? computeNiftyVwap(candles, volume) : []," in script
    assert "syncVwapToggle" in script
    assert "VWAP unavailable: the NIFTY index feed carries no traded volume." in script


def test_nifty_hud_carries_volume_onto_candles():
    script = _script()
    assert "const volByTime = new Map(volume.map((bar) => [String(bar.time), bar.value]));" in script
    assert "volume: Number(bar.volume) || volByTime.get(String(bar.time)) || 0," in script
    # The old normalisation dropped volume, so hudV could only ever be '—'.
    assert ".map((bar) => ({ time: bar.time, open: Number(bar.open), high: Number(bar.high), low: Number(bar.low), close: Number(bar.close) }))" not in script


def test_nifty_area_style_keeps_candle_series_visible_for_markers():
    script = _script()
    # The bundled library only draws markers/price lines for a visible series.
    assert "visible: ctx.chartStyle !== 'area'" not in script
    assert "lastValueVisible: !area," in script
    assert "wickUpColor: area ? 'rgba(0,0,0,0)' : '#10b981'," in script
    assert "wickDownColor: area ? 'rgba(0,0,0,0)' : '#f43f5e'," in script
    assert "if (ctx.areaSeries) ctx.areaSeries.applyOptions({ visible: area });" in script


def test_nifty_chart_toolbars_are_scoped_to_the_page():
    script = _script()
    assert "$$('[data-range]').forEach((button) => button.classList.toggle('active', button.dataset.range === this.chartRange));" not in script
    assert script.count("$$('#page-nifty [data-range]')") >= 2
    assert "$$('#page-nifty [data-event-filter]')" in script


def test_nifty_chart_status_node_is_reused_not_stacked():
    script = _script()
    assert "$('.chart-loading, .chart-error', stage)" in script
    assert "$$('.chart-loading, .chart-error', stage).forEach((node) => node.remove());" in script
    assert "let message = $('.chart-loading', stage);" not in script


def test_nifty_replay_stops_when_leaving_the_page():
    script = _script()
    assert "deactivate() {\n      this.stopPlay();\n    }," in script
    assert "window.NiftyDesk.deactivate();" in script
    assert "const previousPage = document.body.dataset.page;" in script


def test_nifty_inflight_refresh_is_queued_but_the_cold_build_is_not_duplicated():
    script = _script()
    # A user-action refresh during a poll is queued and replayed (J9)…
    assert "if (this.live || force) this.pendingLive = true;" in script
    assert "if (force) this.pendingLiveForce = true;" in script
    assert "setTimeout(() => this.loadLive({ force: forceNext }), 0);" in script
    # …but a plain call during the *first* load (the activate() double-fire)
    # must not stack a second cold build…
    assert "\n        this.pendingLive = true;\n" not in script
    # …and activate() skips while the first request is in flight, so the first
    # payload is reconciled instead of being skipped as "pending".
    assert "if (this.initialized && !this.live && !this.loading) this.loadLive();" in script


def test_nifty_chart_height_follows_the_css_box():
    script = _script()
    assert "function resolvedHeight(ctx) {" in script
    assert "ctx.chart.applyOptions({ width, height: ctx.plotHeight });" in script
    assert "const height = ctx.plotHeight || ctx.config.height;" in script
    # A hard-coded JS height must not override the responsive CSS box.
    assert "if (ctx.chart && override && override.height) ctx.chart.applyOptions({ height: ctx.config.height });" not in script


def test_nifty_drawing_tool_buttons_do_not_toggle_off():
    script = _script()
    assert "function select(tool) {" in script
    assert "Drawing.select(tool === 'zone' ? 'rect' : tool);" in script
    assert "Drawing.setTool(tool === 'zone' ? 'rect' : tool);" not in script


def test_nifty_replay_chart_uses_the_live_tools_in_its_own_namespace():
    script = _script()
    # Read-only charts still reject pointer input…
    assert "if (ctx.config.showDrawings === false) return;" in script
    assert "const drawable = ctx.config.showDrawings !== false;" in script
    # …while the replay mirror now enables the same drawing tools under its own
    # localStorage namespace (a historical session must not share live strokes).
    assert "if (config.drawingNamespace) return `${base}.${config.drawingNamespace}`;" in script
    assert "drawingNamespace: 'replay'," in script
    assert "showDrawings: true,\n          drawingNamespace: 'replay'," in script


def test_nifty_local_storage_access_is_guarded():
    script = _script()
    assert "try {\n        localStorage.setItem('desk.sidebarCollapsed'" in script
    assert "stored = localStorage.getItem('desk.sidebarCollapsed');" in script
    assert "window.innerWidth > 1000 && localStorage.getItem('desk.sidebarCollapsed') === '1'" not in script


def test_nifty_event_kind_label_is_escaped():
    script = _script()
    assert '<span class="event-tag ${fmt.esc(itemTag.tone)}">${fmt.esc(itemTag.label)}</span>' in script
    assert '<span class="event-tag ${fmt.esc(itemTag.tone)}">${itemTag.label}</span>' not in script


def test_nifty_stamp_truncates_microseconds():
    script = _script()
    assert "String(value).replace(/(\\.\\d{3})\\d+/, '$1')" in script


def test_nifty_replay_play_at_last_bar_restarts():
    script = _script()
    assert "if (this.replayIndex >= steps.length - 1) this.stepReplay(0);" in script


def test_nifty_toggle_buttons_expose_aria_state():
    script = _script()
    assert "syncPressedState(selector, isActive, attribute = 'aria-pressed') {" in script
    assert "button.setAttribute(attribute, on ? 'true' : 'false');" in script
    for selector in (
        "'#page-nifty [data-chart-style]'",
        "'#page-nifty [data-overlay]'",
        "'#page-nifty [data-draw-tool]'",
        "'#page-nifty [data-event-filter]'",
        "'#page-nifty [data-speed]'",
        "'#page-nifty [data-range]'",
        "'#page-nifty .track-btn[data-track]'",
        "'#page-nifty .atmo-btn[data-atmosphere]'",
    ):
        assert f"syncPressedState({selector}" in script, selector
    # …synced at init as well as on every change.
    for call in (
        "this.syncChartButtons();",
        "this.syncRangeButtons();",
        "this.syncDrawingButtons(this.drawingTool);",
        "this.syncEventFilterButtons();",
        "this.syncSpeedButtons();",
    ):
        assert call in script, call


def test_nifty_play_button_label_tracks_state():
    script = _script()
    assert "playButton.setAttribute('aria-label', playing ? 'Pause replay' : 'Play replay');" in script
    assert "playButton.setAttribute('aria-pressed', playing ? 'true' : 'false');" in script


def test_nifty_proximity_fill_matches_the_dot():
    script = _script()
    assert "const fill = document.getElementById(idFor('phaseProximityFill'));" in script
    assert "fill.style.width = proximity ? `${pct.toFixed(1)}%` : '0%';" in script
    assert "dot.style.display = proximity ? '' : 'none';" in script


def test_nifty_level_editor_toggle_exposes_expanded_state():
    script = _script()
    assert "button.setAttribute('aria-controls', 'levelEditorCard');" in script
    assert "button.setAttribute('aria-expanded', this.levelEditorOpen ? 'true' : 'false');" in script
    assert "this.syncLevelEditorButton();" in script


def test_nifty_missing_levels_are_not_zero_filled():
    script = _script()
    assert "function niftyMaybeNumber(value) {" in script
    assert "const support = niftyMaybeNumber(phase1.support);" in script
    assert "const resistance = niftyMaybeNumber(phase1.resistance);" in script
    assert "const support = Number(phase1.support);" not in script
    # A null spot must reach the renderer as null, not as a fabricated 0.
    assert "const spot = payload.ticker?.spot;" in script
    assert "const spot = Number(payload.ticker?.spot);" not in script


def test_nifty_trace_csv_neutralises_formula_prefixes():
    script = _script()
    assert "if (typeof value === 'string' && /^[=+\\-@\\t\\r]/.test(text)) text = `'${text}`;" in script


def test_nifty_selector_changes_do_not_force_a_refetch():
    script = _script()
    # The explicit Refresh button keeps the forced refetch…
    assert "on($('#niftyRefreshBtn'), 'click', () => this.loadLive({ force: true }));" in script
    # …while the OI-threshold change recomputes from the cache.
    marker = "niftyOiThreshold"
    pattern = re.compile(r"localStorage\.setItem\('" + marker + r"'.*?this\.loadLive\(\{ force: false \}\);", re.S)
    assert pattern.search(script), marker


def test_nifty_replay_uses_phase_panels_instead_of_telemetry(client):
    script = _script()
    html = client.get("/?page=nifty").data.decode("utf-8")
    assert "Replay Telemetry" not in html
    assert "telemetry" not in html
    assert "telemetry" not in script.lower()
    css = (ROOT / "static" / "nifty.css").read_text(encoding="utf-8")
    assert "telemetry" not in css
    assert html.index('id="replayChart"') < html.index('class="nifty-phase-grid replay-phase-grid"')
    for control in ("replayPhaseBuild", "replayPhase2Status", "replayPhase3Threshold", "replayChainTitle", "replayPaperPnlChip"):
        assert html.count(f'id="{control}"') == 1
    # Removing the duplicate summary leaves the scenario transport intact.
    assert "replayScenario: 'mixed'," in script
    assert "const scenario = this.readReplayScenario();" in script
    assert "const params = new URLSearchParams({" in script
    assert "tracks: (this.replayTracks.length ? this.replayTracks : ['auto']).join(',')," in script


def test_nifty_replay_scenario_picker_is_wired_and_optional():
    script = _script()
    # The picker has its own id; #replayScenarioSelect stays the session select.
    assert "const scenarioPicker = $('#replayScenarioPicker');" in script
    assert "const picker = $('#replayScenarioPicker');" in script
    assert "const scenarioPicker = $('#replayScenarioSelect');" not in script
    assert "const picker = $('#replayScenarioSelect');" not in script
    # change → state only; an already-loaded replay re-runs, but nothing
    # auto-loads while no replay exists.
    assert "on(scenarioPicker, 'change', () => {" in script
    assert "this.replayScenario = normaliseReplayScenario(scenarioPicker.value || 'mixed');" in script
    assert "if (this.replay) this.loadReplay();" in script
    # Null-guarded so the desk works until the markup lands…
    assert "if (scenarioPicker) {" in script
    assert "if (!picker) return;\n      const scenario = normaliseReplayScenario(this.replayScenario);" in script
    assert "if (!picker) return normaliseReplayScenario(this.replayScenario);" in script
    # …and the control is re-synced from state after a payload / on activation.
    assert script.count("this.syncReplayScenarioPicker();") >= 2


def test_nifty_replay_scenario_ids_match_the_server_catalog():
    script = _script()
    server = (ROOT / "services" / "nifty_desk.py").read_text(encoding="utf-8")
    block = server.split("_SCENARIOS: tuple", 1)[1].split("\n)", 1)[0]
    ids = re.findall(r'\("([a-z_]+)",\s*"', block)
    assert ids == ["mixed", "put_buildup", "call_buildup", "unwind", "expiry_pin", "shock"], ids
    # 'pin' is only the *internal* key; the client must send the public id.
    assert "const REPLAY_SCENARIO_ALIASES = { pin: 'expiry_pin' };" in script


def test_replay_scenario_picker_only_offers_server_accepted_scenarios(client):
    """The picker's option values must be ids `_normalise_scenario` accepts."""
    html = client.get("/?page=nifty").data.decode("utf-8")
    # Distinct ids: #replayScenarioSelect is the session date select, the new
    # #replayScenarioPicker is the OI scenario one (both are read by the desk).
    assert html.count('id="replayScenarioSelect"') == 1
    assert html.count('id="replayScenarioPicker"') == 1
    block = html.split('id="replayScenarioPicker"', 1)[1].split("</select>", 1)[0]
    values = re.findall(r'<option value="([^"]+)"', block)
    server = (ROOT / "services" / "nifty_desk.py").read_text(encoding="utf-8")
    accepted = set(re.findall(r'\("([a-z_]+)",\s*"', server.split("_SCENARIOS: tuple", 1)[1].split("\n)", 1)[0]))
    assert values, "the scenario picker needs options"
    assert set(values) <= accepted, sorted(set(values) - accepted)
    # 'pin' would silently replay 'mixed' server-side.
    assert "pin" not in values
    assert re.search(r'<option value="mixed"[^>]*selected', block), "the default must be mixed"


def test_nifty_single_track_collapses_the_paper_grid():
    script = _script()
    assert "$$('.paper-tracks:not(.replay-paper-tracks)').forEach((tracks) => {" in script
    assert "tracks.classList.toggle('single-track', active.length === 1);" in script
    # The replay mirror has its own collapse driven by its own track state.
    assert "$$('.replay-paper-tracks').forEach((tracks) => {" in script


def test_nifty_scrubber_exposes_value_text():
    script = _script()
    assert "scrubber.setAttribute('aria-valuetext', step.time ? `${step.time} IST` : `${bounded + 1}`);" in script


def test_nifty_accessible_ohlc_summary_is_fed():
    script = _script()
    # The aria-live summary (markup: #niftyChartOhlcSummary) must actually be
    # written from the HUD, otherwise it stays a stale "latest bar OHLC —".
    assert "document.getElementById('niftyChartOhlcSummary')" in script
    assert "summary.textContent = `O ${niftyNumber(open, 2)}" in script
    assert "· Vol ${niftyVolume(candle.volume)}`" in script


# ── FIX-E additions: client theme tokens + chart group semantics ────────
def test_nifty_client_theme_tokens_match_the_server():
    """`setAtmosphere()` re-applies these tokens, so they must mirror theme.py."""
    script = _script()
    server = (ROOT / "services" / "theme.py").read_text(encoding="utf-8")
    # Light semantic table (text colours; the old #10b981 greenSoft measured 2.54:1).
    assert "{ green: '#065f46', greenSoft: '#047857', red: '#9f1239', redSoft: '#be123c', amber: '#92400e', amberSoft: '#a34d0a', purple: '#9333ea', purpleSoft: '#7e22ce' }" in script
    assert "greenSoft: '#10b981'" not in script
    # Dark table, including the retuned purple.
    assert "{ green: '#10b981', greenSoft: '#34d399', red: '#f43f5e', redSoft: '#fb7185', amber: '#f59e0b', amberSoft: '#fbbf24', purple: '#b07af7', purpleSoft: '#c084fc' }" in script
    # Server-provided semantic tokens win (BOOT.theme.semantic is snake_case).
    assert "theme.semantic" in script
    assert "semanticFor('green_soft', 'greenSoft')" in script
    assert "semanticFor('purple_soft', 'purpleSoft')" in script
    # Server tokens stay authoritative unless a live studio preview flips the mode.
    assert "serverMode === (light ? 'light' : 'dark')" in script
    # --muted2 / --text-dim use the new mix ratios, and both aliases share it.
    assert "mixHex(text, surface, light ? 0.36 : 0.42)" in script
    assert "'--muted2': muted2," in script
    assert "'--text-dim': muted2," in script
    assert "'--muted2': mixHex(text, surface, 0.66)" not in script
    assert "'--text-dim': mixHex(text, surface, 0.66)" not in script
    assert "theme.muted2" in script
    # Cross-check the authoritative server source for the same values.
    for token in ("#065f46", "#047857", "#9f1239", "#be123c", "#92400e", "#a34d0a", "#9333ea", "#7e22ce", "#b07af7", "#c084fc"):
        assert token in server, token
    assert "0.36 if light else 0.42" in server


def test_nifty_chart_control_groups_have_group_semantics():
    script = _script()
    assert "syncChartGroups() {" in script
    assert "$$('#page-nifty .segmented')" in script
    assert "'Chart style'" in script
    assert "'Chart overlays'" in script
    assert "setAttribute('role', 'group')" in script
    # Applied from both the init and the activate path.
    assert script.count("this.syncChartGroups();") >= 2

