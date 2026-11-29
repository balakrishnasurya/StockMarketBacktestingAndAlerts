"""Theme Studio API: presets, custom palettes, saved themes and reset."""
from __future__ import annotations

import json

from services import theme as theme_service


def test_theme_defaults_and_apply(client, monkeypatch, tmp_path):
    prefs = tmp_path / "ui_prefs.json"
    monkeypatch.setattr(theme_service, "UI_PREFS_FILE", prefs)

    initial = client.get("/api/theme").get_json()
    assert initial["ok"] is True
    assert initial["theme"]["preset"] == "Midnight Terminal"
    assert initial["theme"]["atmosphere"] == "midnight"
    assert initial["theme"]["contrast"] > 4.5

    applied = client.post("/api/theme/apply", json={"name": "Ocean Sapphire"}).get_json()
    assert applied["theme"]["accent"] == "#38bdf8"
    assert applied["theme"]["preset"] == "Ocean Sapphire"
    assert "--accent: #38bdf8" in applied["css"]

    saved = json.loads(prefs.read_text(encoding="utf-8"))
    assert saved["accent"] == "#38bdf8"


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
