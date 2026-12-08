"""Offline tests for the Telegram settings page API and preview gallery."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import telegram, telegram_service  # noqa: E402


def _configured(monkeypatch):
    monkeypatch.setattr(
        telegram,
        "env_status",
        lambda: {"configured": True, "missing": []},
    )
    monkeypatch.setattr(telegram, "TELEGRAM_BOT_TOKEN", "123:SUPER-SECRET")
    monkeypatch.setattr(telegram, "TELEGRAM_CHAT_ID", "99887766")


def test_config_route_returns_page_model_without_secrets(
    client, isolated_state, monkeypatch
):
    _configured(monkeypatch)
    response = client.get("/api/telegram/config")
    assert response.status_code == 200
    body = response.get_json()
    assert body["ok"] is True
    assert set(
        ["settings", "tracks", "options", "status", "previews", "today", "events"]
    ).issubset(body)
    assert body["telegram"]["configured"] is True
    assert body["settings"]["nifty_notify_style"] == "c1"
    assert body["settings"]["nifty_notify_early_enabled"] is True
    assert body["settings"]["nifty_lab_armed_test_enabled"] is False
    assert body["settings"]["nifty_lab_trigger_test_enabled"] is False
    assert len(body["previews"]) >= 9
    assert len(body["early_previews"]) == 2
    text = response.get_data(as_text=True)
    assert "SUPER-SECRET" not in text
    assert "99887766" not in text


def test_config_route_saves_valid_notification_rules(client, isolated_state):
    response = client.post(
        "/api/telegram/config",
        json={
            "nifty_level_tracks": ["auto", "curated"],
            "nifty_notify_sides": ["pe"],
            "nifty_notify_gate_outcomes": ["block"],
            "nifty_notify_duplicate_mode": "all",
            "nifty_notify_style": "c2",
            "nifty_notify_interval_minutes": 5,
            "nifty_notify_window_start": "09:30",
            "nifty_notify_window_end": "14:45",
            "nifty_notify_max_per_day": 8,
            "nifty_notify_cooldown_minutes": 2,
            "nifty_telegram_enabled": False,
            "nifty_notify_include_footer": True,
            "nifty_notify_early_enabled": False,
        },
    )
    assert response.status_code == 200
    config = response.get_json()["config"]
    settings = config["settings"]
    assert settings["nifty_notify_early_enabled"] is False
    assert settings["nifty_notify_sides"] == ["pe"]
    assert settings["nifty_notify_gate_outcomes"] == ["block"]
    assert settings["nifty_notify_style"] == "c2"
    assert settings["nifty_notify_window_start"] == "09:30"
    assert settings["nifty_notify_max_per_day"] == 8
    assert config["tracks"] == [
        {"id": "auto", "label": "Auto", "enabled": True},
        {"id": "curated", "label": "Curated", "enabled": True},
    ]
    assert any(item["style"] == "c2" for item in config["previews"])


def test_lab_test_switches_are_separate_from_live_controls(client, isolated_state):
    page = client.get("/?page=telegram").get_data(as_text=True)
    assert 'id="tgLabArmed"' in page and 'id="tgLabTrigger"' in page
    settings = client.post("/api/telegram/config", json={"nifty_lab_armed_test_enabled": True, "nifty_lab_trigger_test_enabled": True}).get_json()["config"]["settings"]
    assert settings["nifty_lab_armed_test_enabled"] and settings["nifty_lab_trigger_test_enabled"]
    assert settings["nifty_notify_early_enabled"] and settings["nifty_telegram_enabled"]


def test_config_route_rejects_invalid_rules(client, isolated_state):
    cases = [
        {"nifty_level_tracks": []},
        {"nifty_notify_sides": []},
        {"nifty_notify_gate_outcomes": []},
        {"nifty_notify_style": "c9"},
        {"nifty_notify_duplicate_mode": "none"},
        {"nifty_notify_window_start": "15:00", "nifty_notify_window_end": "09:00"},
        {"nifty_notify_window_start": "08:00", "nifty_notify_window_end": "10:00"},
        {"nifty_notify_interval_minutes": 0},
        {"nifty_notify_max_per_day": 99},
        {"nifty_notify_side": ["ce"]},
    ]
    for payload in cases:
        response = client.post("/api/telegram/config", json=payload)
        assert response.status_code == 400, payload
        assert response.get_json()["ok"] is False


def test_preview_route_renders_styles_and_scenarios(client, isolated_state):
    for style, expected in (
        ("c1", "OI gate  BLOCK"),
        ("c2", "OI gate  BLOCK · strike"),
        ("c3", "OI gate BLOCK · strike"),
    ):
        response = client.get(f"/api/telegram/preview?style={style}")
        assert response.status_code == 200
        body = response.get_json()
        assert len(body["messages"]) == 3
        block = next(
            item for item in body["messages"] if item["scenario"] == "pe_block_curated"
        )
        assert expected in block["html"]
    unknown = client.get("/api/telegram/preview?style=c1").get_json()
    gate_unknown = next(
        item for item in unknown["messages"] if item["scenario"] == "ce_unknown_auto"
    )
    assert "OI gate" not in gate_unknown["html"]


def test_early_preview_and_sample_routes(client, isolated_state, monkeypatch):
    preview = client.get("/api/telegram/preview?kind=early")
    assert preview.status_code == 200
    body = preview.get_json()
    assert body["kind"] == "early"
    assert len(body["messages"]) == 2
    pe = next(
        item for item in body["messages"] if item["scenario"] == "pe_armed_improving"
    )
    assert "NIFTY PE · ARMED" in pe["html"]
    assert "Put 14.79L · Call 18.20L" in pe["html"]
    assert "diff 12.80L" in pe["html"]

    sent = []

    def fake_send(text, *, kind="alert", **kwargs):
        sent.append({"text": text, "kind": kind})
        return {"ok": True, "message_id": 8, "error": None}

    monkeypatch.setattr(telegram, "send_message", fake_send)
    response = client.post(
        "/api/telegram/sample",
        json={"kind": "early", "scenario": "pe_armed_improving"},
    )
    assert response.status_code == 200
    assert response.get_json()["ok"] is True
    assert sent and "NIFTY PE · ARMED" in sent[0]["text"]


def test_sample_route_sends_without_touching_state(client, isolated_state, monkeypatch):
    sent = []

    def fake_send(text, *, kind="alert", **kwargs):
        sent.append({"text": text, "kind": kind})
        return {"ok": True, "message_id": 7, "error": None}

    monkeypatch.setattr(telegram, "send_message", fake_send)
    response = client.post(
        "/api/telegram/sample",
        json={"style": "c1", "scenario": "pe_block_curated"},
    )
    assert response.status_code == 200
    assert response.get_json()["ok"] is True
    assert sent and sent[0]["kind"] == "sample"
    assert "NIFTY PE · TRIGGER" in sent[0]["text"]
    # The sample is not a trigger and must not create notifier state.
    assert not (isolated_state["SETTINGS_FILE"].parent / "nifty_telegram_state.json").exists()


def test_pause_and_resume_routes(client, isolated_state):
    response = client.post("/api/telegram/pause", json={"minutes": 30})
    assert response.status_code == 200
    paused = response.get_json()["settings"]["nifty_notify_paused_until"]
    assert paused

    response = client.post("/api/telegram/pause", json={"resume": True})
    assert response.status_code == 200
    assert response.get_json()["settings"]["nifty_notify_paused_until"] is None

    response = client.post("/api/telegram/pause", json={})
    assert response.status_code == 400


def test_check_route_passes_dry_run(client, isolated_state, monkeypatch):
    from services import nifty_notifier

    calls = []

    def fake_check(*, force=False, dry_run=False):
        calls.append((force, dry_run))
        return {
            "ok": True,
            "dry_run": dry_run,
            "triggers": 1,
            "sent": 0,
            "would_send": [{"side": "PE"}],
            "error": None,
        }

    monkeypatch.setattr(nifty_notifier, "check", fake_check)
    response = client.post("/api/telegram/check", json={"dry_run": True})
    assert response.status_code == 200
    assert response.get_json()["dry_run"] is True
    assert calls == [(False, True)]


def test_telegram_page_renders_controls(client, isolated_state):
    response = client.get("/?page=telegram")
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'id="page-telegram"' in html
    for marker in (
        "tgPreview",
        "tgSaveBtn",
        "tgTrack",
        "tgSide",
        "tgGate",
        "tgEarly",
        "tgTypeTabs",
        "tgEarlyScenarioTabs",
        "tgDryRunBtn",
        "tgPauseBtn",
        "Telegram Alerts",
    ):
        assert marker in html, marker


def test_validation_helper_rejects_unknown_keys():
    _, error = telegram_service.validate_patch({"nifty_notify_typo": True})
    assert error and "Unknown setting" in error


def test_live_alert_settings_default_on_and_patchable(client, isolated_state):
    config = client.get("/api/telegram/config").get_json()
    settings = config["settings"]
    assert settings["nifty_notify_live_enabled"] is True
    assert settings["nifty_notify_reclaim_enabled"] is True

    response = client.post(
        "/api/telegram/config",
        json={
            "nifty_notify_live_enabled": False,
            "nifty_notify_reclaim_enabled": False,
        },
    )
    assert response.status_code == 200
    saved = response.get_json()["config"]["settings"]
    assert saved["nifty_notify_live_enabled"] is False
    assert saved["nifty_notify_reclaim_enabled"] is False

    from services.store import load_settings

    assert load_settings()["nifty_notify_live_enabled"] is False
    assert load_settings()["nifty_notify_reclaim_enabled"] is False

    status = client.get("/api/telegram/config").get_json()["status"]["notifier"]
    assert status["live_enabled"] is False
    assert status["reclaim_enabled"] is False


def test_telegram_page_renders_live_alert_switches(client, isolated_state):
    html = client.get("/?page=telegram").get_data(as_text=True)
    assert 'id="tgLive"' in html
    assert 'id="tgReclaim"' in html
