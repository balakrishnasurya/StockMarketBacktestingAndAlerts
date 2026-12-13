"""Offline tests for the Telegram preview gallery's option-plan samples.

The gallery is the visual contract for §9 of the option-plan document. These
tests render the synthetic fixtures through the production formatters and pin
the new PASS / PASS-UPDATE / blocked / unavailable ARMED samples plus a TRIGGER
ticket that carries an ``option_plan_trigger``.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import nifty_notifier, telegram_preview  # noqa: E402


def _early(scenario: str) -> dict:
    return telegram_preview.early_preview_message(scenario)


def test_early_matrix_keeps_existing_samples_and_adds_option_plan_ones():
    matrix = telegram_preview.early_preview_matrix()
    ids = {item["scenario"] for item in matrix}
    # Backward compatible: the two original samples are still there.
    assert {"pe_armed_improving", "ce_armed_improving"} <= ids
    assert {
        "ce_armed_pass",
        "pe_armed_pass",
        "ce_armed_pass_update",
        "ce_armed_block_no_plan",
        "pe_armed_pass_unavailable",
    } <= ids
    assert len(matrix) == len(telegram_preview.EARLY_SCENARIOS)
    for item in matrix:
        assert item["label"] and item["description"]
        assert item["html"]


def test_early_pass_samples_render_the_shared_option_block():
    ce = _early("ce_armed_pass")["html"]
    assert "NIFTY CE · ARMED · OI PASS" in ce
    assert "NIFTY 15 DEC 25600 CALL" in ce
    assert "Estimated entry: 107.00-110.00" in ce
    assert "Estimated TP: 138.50" in ce
    assert "Estimated SL: 86.00" in ce
    assert "R:R 1:1.5 at reference entry" in ce
    assert "OI strike 25,650" in ce
    assert "Ready above NIFTY" in ce

    pe = _early("pe_armed_pass")["html"]
    assert "NIFTY PE · ARMED · OI PASS" in pe
    assert "NIFTY 15 DEC 25750 PUT" in pe
    assert "Estimated entry: 107.00-110.00" in pe
    assert "Ready below NIFTY" in pe


def test_early_pass_update_sample_is_the_one_extra_ticket():
    update = _early("ce_armed_pass_update")["html"]
    assert "NIFTY CE · ARMED · OI PASS UPDATE" in update
    assert "NIFTY 15 DEC 25600 CALL" in update
    assert "Estimated entry: 107.00-110.00" in update


def test_early_block_sample_has_no_option_plan():
    blocked = _early("ce_armed_block_no_plan")["html"]
    assert "NIFTY CE · ARMED" in blocked
    assert "OI PASS" not in blocked
    assert "NIFTY 15 DEC" not in blocked
    assert "Estimated entry" not in blocked
    assert "Option plan unavailable" not in blocked
    # Levels and OI context remain visible.
    assert "Breakout 14:05 · 25,655.00" in blocked
    assert "OI now" in blocked


def test_early_unavailable_plan_sample_keeps_the_setup_alert():
    text = _early("pe_armed_pass_unavailable")["html"]
    assert "NIFTY PE · ARMED · OI PASS" in text
    assert (
        "Option plan unavailable: No eligible ITM contract survived the filters"
        in text
    )
    assert "Breakout 14:05 · 25,648.00" in text
    assert "Estimated entry" not in text
    assert "NIFTY 15 DEC" not in text


def test_trigger_matrix_includes_the_option_plan_sample_for_every_style():
    matrix = telegram_preview.preview_matrix()
    ids = {item["scenario"] for item in matrix}
    assert {"pe_block_curated", "ce_pass_auto", "ce_unknown_auto"} <= ids
    assert "ce_option_plan_auto" in ids
    assert len(matrix) == 3 * len(telegram_preview.SCENARIOS)

    rows = [
        item for item in matrix if item["scenario"] == "ce_option_plan_auto"
    ]
    assert {item["style"] for item in rows} == {"c1", "c2", "c3"}
    for item in rows:
        text = item["html"]
        assert "NIFTY CE · TRIGGER" in text
        assert "NIFTY 15 DEC 25600 CALL" in text
        assert "Entry: 108.00-111.00" in text
        assert "TP (est.): 139.50" in text
        assert "SL (est.): 87.00" in text
        assert "R:R 1:1.5 at reference entry" in text
        # NIFTY levels/gate context remain; option rows never use the index.
        assert "25,668.40" in text
        assert "OI gate" in text


def test_preview_api_keys_and_defaults_stay_backward_compatible():
    options = telegram_preview.options()
    assert set(options) == {"styles", "scenarios", "early_scenarios"}
    assert {item["id"] for item in options["scenarios"]} >= {
        "pe_block_curated",
        "ce_pass_auto",
        "ce_unknown_auto",
    }
    assert {item["id"] for item in options["early_scenarios"]} >= {
        "pe_armed_improving",
        "ce_armed_improving",
    }

    default_trigger = telegram_preview.preview_message()
    assert default_trigger["scenario"] == "pe_block_curated"
    assert default_trigger["style"] == "c1"
    assert "NIFTY PE · TRIGGER" in default_trigger["html"]

    default_early = telegram_preview.early_preview_message()
    assert default_early["scenario"] == "pe_armed_improving"
    assert "NIFTY PE · ARMED" in default_early["html"]

    # Unknown ids still fall back instead of failing the page.
    assert telegram_preview.preview_message("c9", "nope")["style"] == "c1"
    assert telegram_preview.early_preview_message("nope")["kind"] == "early"


def test_option_trigger_sample_exposes_a_trigger_plan():
    payload = telegram_preview.sample_payload("ce_option_plan_auto")
    trigger = telegram_preview.scenario_trigger("ce_option_plan_auto")
    assert trigger["side"] == "CE"
    assert trigger["option_plan"]["stage"] == "trigger"
    assert trigger["option_plan"]["status"] == "selected"
    text = nifty_notifier.format_trigger(trigger, payload)
    assert "Entry: 108.00-111.00" in text
