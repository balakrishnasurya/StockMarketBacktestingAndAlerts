"""Markup/CSS contract for the NIFTY Live Desk FIX-F UI and a11y fixes.

These tests pin the static side of the desk fixes: the single-track paper grid,
the replay 03 gate-scope chip, the replay scrubber's accessible name, the
level-editor disclosure attributes, the chart's text alternative + aria-live
OHLC summary, chain-column alignment, the tone utilities, the phase-card
overflow breakpoint and the removal of dead hooks/selectors.
"""
from __future__ import annotations

import re
from pathlib import Path

from services import theme as theme_service

ROOT = Path(__file__).resolve().parent.parent
CSS_FILE = ROOT / "static" / "nifty.css"


def _css() -> str:
    return CSS_FILE.read_text(encoding="utf-8")


def _html(client) -> str:
    response = client.get("/?page=nifty")
    assert response.status_code == 200
    return response.data.decode("utf-8")


def _tag(html: str, element_id: str) -> str:
    match = re.search(rf'<[a-z0-9]+[^>]*\bid="{re.escape(element_id)}"[^>]*>', html)
    assert match is not None, f"no tag with id={element_id}"
    return match.group(0)


def test_paper_tracks_collapse_to_one_column_in_single_track_mode():
    # dashboard.js (U6-JS) adds `single-track` on .paper-tracks; without this
    # rule the surviving paper account keeps half the card width.
    assert ".paper-tracks.single-track { grid-template-columns: minmax(0, 1fr); }" in _css()


def test_phase_grid_wraps_in_the_cramped_sidebar_band():
    css = _css()
    line_rule = css.split(".phase-line {", 1)[1].split("}", 1)[0]
    assert "flex-wrap: wrap" in line_rule
    assert "min-width: 0" in css.split(".phase-line > span {", 1)[1].split("}", 1)[0]
    head_rule = css.split(".phase-card-head {", 1)[1].split("}", 1)[0]
    assert "flex-wrap: wrap" in head_rule
    assert "@media (min-width: 1001px) and (max-width: 1180px)" in css
    assert "repeat(auto-fit, minmax(240px, 1fr))" in css


def test_dead_desk_hooks_and_selectors_are_removed(client):
    html = _html(client)
    css = _css()
    for dead_id in ('id="chartHud"', 'id="niftyTelegramStrip"'):
        assert dead_id not in html
    assert "data-phase=" not in html
    for dead_selector in (
        ".trace-warning",
        ".phase-tile b.waiting",
        ".nifty-terminal { gap: 0; }",
        ".nifty-chart-host .chart-hint",
    ):
        assert dead_selector not in css


def test_call_oi_aligns_with_its_left_header():
    css = _css()
    assert ".reference-chain td.left .oi-cell" in css
    assert ".reference-chain td.left .oi-cell,\n.reference-chain .oi-cell.left { justify-content: flex-start; }" in css


def test_live_and_replay_option_chains_share_the_reference_layout(client):
    html = _html(client)
    assert html.count('class="reference-chain"') == 2
    assert html.count('colspan="2" scope="colgroup">CALLS') == 2
    assert html.count('colspan="2" scope="colgroup">PUTS') == 2
    assert html.count('rowspan="2" scope="col">STRIKE') == 2
    for prefix in ("chain", "replayChain"):
        for suffix in ("Expiry", "AsOf", "Title", "ExpirySub", "CallTotal", "PutTotal", "Pcr", "MaxPainChip"):
            assert html.count(f'id="{prefix}{suffix}"') == 1
    assert html.count("Darker = in the money") == 2
    assert html.count('class="chain-caption"') == 2


def test_violet_and_info_tone_utilities_are_defined(client):
    css = _css()
    # Scoped to .nifty-terminal so the bare classes JS toggles cannot recolour
    # `.toast.info` / `.notice.info` on other pages.
    assert ".nifty-terminal .violet { color: var(--violet-soft); }" in css
    assert ".nifty-terminal .info { color: var(--info); }" in css
    html = _html(client)
    assert 'class="hero-stat-value num violet" id="heroMaxPain"' in html


def test_replay_scrubber_has_an_accessible_name(client):
    html = _html(client)
    assert html.count('id="replayScrubber"') == 1
    tag = _tag(html, "replayScrubber")
    assert 'aria-label="Replay position"' in tag


def test_replay_has_explicit_oi_sources_and_reports_the_actual_source(client):
    html = _html(client)
    picker = html.split('id="replayOiSource"', 1)[1].split("</select>", 1)[0]
    for value, label in (("recorded", "Recorded Live"), ("historical", "Historical Upstox"), ("synthetic", "Synthetic")):
        assert f'value="{value}">{label}</option>' in picker
    for control in ("replayOiSourceBadge", "replayChainSource", "replayOiExpiry", "replayOiRefreshBtn", "replayOiSourceStatus"):
        assert html.count(f'id="{control}"') == 1
    assert 'role="status"' in _tag(html, "replayOiSourceStatus")


def test_level_editor_button_controls_the_editor_card(client):
    html = _html(client)
    assert html.count('id="levelEditorCard"') == 1
    tag = _tag(html, "levelEditorBtn")
    assert 'aria-controls="levelEditorCard"' in tag
    assert 'aria-expanded="false"' in tag


def test_replay_level_editor_button_controls_its_own_card(client):
    html = _html(client)
    assert html.count('id="replayLevelEditorCard"') == 1
    tag = _tag(html, "replayLevelEditorBtn")
    assert 'aria-controls="replayLevelEditorCard"' in tag
    assert 'aria-expanded="false"' in tag


def test_both_editors_use_shared_saved_levels_without_carry_controls(client):
    html = _html(client)
    assert 'id="levelAddCarry"' not in html
    assert html.count('id="levelSaveBtn"') == 1
    assert 'Import all Auto' in html
    assert 'Discard changes' in html
    assert 'id="replayLevelAddCarry"' not in html
    assert html.count('id="replayLevelSaveBtn"') == 1
    assert html.count('id="replayLevelEditorNote"') == 1
    assert "including the live strategy" in html


def test_replay_gate_card_has_the_scope_chip(client):
    html = _html(client)
    assert html.count('id="replayPhaseGateScope"') == 1
    tag = _tag(html, "replayPhaseGateScope")
    assert 'class="phase-meta"' in tag
    # Rendered by the shared renderPhasePanels(prefix='replay') writer, so it
    # must sit in the replay 03 card's Auto track head, ahead of the gate tiles.
    card = html.index('<i class="phase-dot amber"></i> 03 OI Gate Validation')
    scope = html.index('id="replayPhaseGateScope"')
    tiles = html.index('id="replayGateCEState"')
    assert card < scope < tiles
    assert html.count('id="replayCuratedPhaseGateScope"') == 1
    curated_scope = html.index('id="replayCuratedPhaseGateScope"')
    assert scope < curated_scope < html.index('id="replayCuratedGateCEState"')


def test_chart_has_a_text_alternative_and_live_ohlc_summary(client):
    html = _html(client)
    chart = _tag(html, "niftyChart")
    assert 'role="figure"' in chart
    assert 'aria-label="NIFTY 50' in chart
    assert 'aria-describedby="niftyChartHint"' in chart
    assert html.count('id="niftyChartHint"') == 1
    summary = _tag(html, "niftyChartOhlcSummary")
    assert 'aria-live="polite"' in summary
    assert 'role="status"' in summary
    replay = _tag(html, "replayChart")
    assert 'role="figure"' in replay
    assert "aria-label=" in replay
    hint_css = _css().split(".nifty-chart-hint {", 1)[1].split("}", 1)[0]
    assert "color: var(--text-muted)" in hint_css


def test_replay_scenario_picker_lists_the_server_scenarios(client):
    """The replay header picker must expose exactly the server's scenario keys.

    Values are the public ids of ``_SCENARIOS`` in services/nifty_desk.py;
    anything else is silently normalised back to ``mixed`` by the server.
    """
    from services import nifty_desk  # local import: pulls numpy/pandas

    scenarios = [(key, label) for key, label, _internal in nifty_desk._SCENARIOS]
    html = _html(client)
    assert html.count('id="replayScenarioPicker"') == 1
    assert html.count('id="replayScenarioSelect"') == 1  # session select stays unique
    picker = _tag(html, "replayScenarioPicker")
    assert 'aria-label="Replay OI scenario"' in picker
    body = re.search(r'<select[^>]*id="replayScenarioPicker"[^>]*>(.*?)</select>', html, re.S)
    assert body is not None
    options = body.group(1)
    values = re.findall(r'<option value="([^"]*)"', options)
    labels = [
        re.sub(r"<[^>]+>", "", text).strip()
        for text in re.findall(r'<option value="[^"]*"[^>]*>(.*?)</option>', options, re.S)
    ]
    assert values == [key for key, _label in scenarios]
    assert labels == [label for _key, label in scenarios]
    assert 'value="mixed" selected' in options  # server default scenario
    # Sits in the replay header between the session select and Load Replay.
    assert html.index('id="replayScenarioSelect"') < html.index('id="replayScenarioPicker"')
    assert html.index('id="replayScenarioPicker"') < html.index('id="replayLoadBtn"')


def test_chart_hint_ohlc_summary_wraps_on_phones(client):
    css = _css()
    base = css.split(".nifty-chart-hint .chart-ohlc-live {", 1)[1].split("}", 1)[0]
    assert "white-space: nowrap" in base  # single line on desktop
    mobile = css.split("@media (max-width: 640px) {", 1)[1].split("\n@media", 1)[0]
    assert ".nifty-chart-hint .chart-ohlc-live { white-space: normal;" in mobile
    assert "overflow-wrap: anywhere" in mobile
    html = _html(client)
    for element_id in ("niftyChartHint", "niftyChartOhlcSummary"):
        tag = _tag(html, element_id)
        assert "width=" not in tag, element_id
        assert "style=" not in tag, element_id


def _theme_for(name: str) -> dict:
    """Derive a preset's palette exactly as ``active_theme`` would."""
    spec = theme_service.sanitize_theme_spec(theme_service.THEME_PRESETS[name])
    prefs = dict(theme_service.THEME_DEFAULTS)
    prefs.update(spec)
    prefs["preset"] = name
    prefs["saved_themes"] = {}

    original = theme_service.load_ui_prefs

    def fake_load() -> dict:
        return prefs

    theme_service.load_ui_prefs = fake_load  # type: ignore[assignment]
    try:
        return theme_service.active_theme()
    finally:
        theme_service.load_ui_prefs = original  # type: ignore[assignment]


def test_primary_button_icon_uses_the_on_accent_token():
    # Hardcoded `color: #fff` on the accent replay button measured 2.14:1
    # (midnight) / 1.86:1 (cyber); WCAG 1.4.11 needs 3:1 for UI graphics.
    assert "color: var(--on-accent);" in _css()
    for name in ("Midnight Terminal", "Cyber Terminal", "Daylight Terminal"):
        theme = _theme_for(name)
        ratio = theme_service.contrast_ratio(theme["on_accent"], theme["accent"])
        assert ratio >= 3.0, f"{name} on_accent on accent is only {ratio:.2f}:1"
