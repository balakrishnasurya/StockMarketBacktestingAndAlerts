"""Theme appearance API: presets and named-theme apply.

The Theme Studio page (custom palettes, saved themes, reset, export) was
deactivated — its API tests live in
``inactive/theme-studio/tests/test_theme_studio.py``.
"""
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


def test_theme_studio_routes_are_inactive(client):
    """The studio's editing endpoints must answer the standard JSON 404."""
    for path in (
        "/api/theme/save",
        "/api/theme/delete",
        "/api/theme/reset",
        "/api/theme/export",
    ):
        method = "get" if path.endswith("export") else "post"
        response = getattr(client, method)(path, json={} if method == "post" else None)
        assert response.status_code == 404, path
        assert response.get_json()["ok"] is False
