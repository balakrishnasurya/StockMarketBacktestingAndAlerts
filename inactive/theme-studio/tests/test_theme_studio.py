"""Archived Theme Studio tests (deactivated 2026-12-03).

Restore to ``tests/test_theme_studio.py`` together with the Theme Studio
fragments — see ``inactive/theme-studio/RESTORE.md``. The active appearance API
is covered by ``tests/test_theme.py``.
"""
from __future__ import annotations

import json
from pathlib import Path

from services import theme as theme_service

ROOT = Path(__file__).resolve().parent.parent


def test_custom_palette_and_saved_theme(client, monkeypatch, tmp_path):
    prefs = tmp_path / "ui_prefs.json"
    monkeypatch.setattr(theme_service, "UI_PREFS_FILE", prefs)

    custom = client.post(
        "/api/theme",
        json={
            "bg": "#05080f",
            "surface": "#0d1522",
            "accent": "#22d3ee",
            "glow": "#818cf8",
            "text": "#f8fafc",
        },
    ).get_json()
    assert custom["theme"]["accent"] == "#22d3ee"
    assert custom["theme"]["preset"] == "Custom"
    assert custom["theme"]["contrast"] > 4.5

    saved = client.post("/api/theme/save", json={"name": "Desk Cyan"}).get_json()
    assert saved["saved_ok"] is True
    assert "Desk Cyan" in saved["theme"]["saved_themes"]

    export = client.get("/api/theme/export")
    palette = export.get_json()
    assert palette["accent"] == "#22d3ee"

    deleted = client.post("/api/theme/delete", json={"name": "Desk Cyan"}).get_json()
    assert deleted["saved_ok"] is True
    assert "Desk Cyan" not in deleted["theme"]["saved_themes"]

    reset = client.post("/api/theme/reset").get_json()
    assert reset["theme"]["preset"] == "Midnight Terminal"
    assert reset["theme"]["accent"] == "#38bdf8"


def test_reserved_theme_names_are_rejected(client, monkeypatch, tmp_path):
    monkeypatch.setattr(theme_service, "UI_PREFS_FILE", tmp_path / "ui_prefs.json")
    for name in ("Midnight Emerald", "Custom", ""):
        payload = client.post("/api/theme/save", json={"name": name}).get_json()
        assert payload["saved_ok"] is False


def test_theme_studio_preview_recomputes_the_dim_text_token():
    """Moved from tests/test_nifty_ui.py (the studio preview module is inactive)."""
    script = (ROOT / "static" / "dashboard.js").read_text(encoding="utf-8")
    # The preview edits text/surface, so the server's --muted2 mix is stale and
    # must be dropped before themeCss() re-derives it (otherwise the studio
    # freezes --text-dim at the last saved value).
    preview = script.split("function previewThemeFromInputs()", 1)[1].split("function renderSavedThemes", 1)[0]
    assert "delete theme.muted2;" in preview
    assert "themeCss(theme)" in preview
