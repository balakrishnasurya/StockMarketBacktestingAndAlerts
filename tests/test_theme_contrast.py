"""WCAG AA contrast regression for the desk's semantic and dim text tokens.

The NIFTY Live Desk renders PASS/BLOCK/positive/warn text and small
informational text from these custom properties. The Daylight atmosphere used
to serve ``--pos-soft`` at 2.54:1 and ``--text-dim`` at 2.17:1 on the white
card, and the dark atmospheres served ``--text-dim`` at ~2.9:1. These tests pin
the corrected ratios so a future palette tweak cannot silently regress them.
"""
from __future__ import annotations

import pytest

from services import theme as theme_service


def _theme_for(name: str) -> dict:
    """Derive the palette exactly as ``active_theme`` would for a preset."""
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


ATMOSPHERES = ("Midnight Terminal", "Cyber Terminal", "Daylight Terminal")
SEMANTIC_TOKENS = ("green", "green_soft", "red", "red_soft", "amber", "amber_soft", "purple", "purple_soft", "sky")


@pytest.mark.parametrize("name", ATMOSPHERES)
def test_semantic_text_tokens_meet_wcag_aa(name):
    theme = _theme_for(name)
    card = theme["card"]
    for token in SEMANTIC_TOKENS:
        value = theme["semantic"][token]
        ratio = theme_service.contrast_ratio(value, card)
        assert ratio >= 4.5, f"{name} {token}={value} is only {ratio:.2f}:1 on the card"


@pytest.mark.parametrize("name", ATMOSPHERES)
def test_dim_text_tokens_meet_wcag_aa(name):
    theme = _theme_for(name)
    for token in ("muted2", "muted", "text_soft"):
        value = theme[token]
        for surface_name, surface in (("card", theme["card"]), ("control", theme["control"])):
            ratio = theme_service.contrast_ratio(value, surface)
            assert ratio >= 4.5, f"{name} {token}={value} is only {ratio:.2f}:1 on {surface_name}"


def test_accent_is_readable_as_text_in_every_atmosphere():
    for name in ATMOSPHERES:
        theme = _theme_for(name)
        ratio = theme_service.contrast_ratio(theme["accent"], theme["card"])
        assert ratio >= 4.5, f"{name} accent={theme['accent']} is only {ratio:.2f}:1 on the card"
