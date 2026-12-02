"""Offline API tests for Telegram status/test/check routes and settings."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import nifty_notifier, telegram  # noqa: E402


def test_status_route_never_leaks_secrets(client, isolated_state, monkeypatch):
    monkeypatch.setattr(
        telegram,
        "env_status",
        lambda: {"configured": True, "missing": []},
    )
    monkeypatch.setattr(
        telegram,
        "TELEGRAM_BOT_TOKEN",
        "123456:SUPER-SECRET-TOKEN",
    )
    monkeypatch.setattr(telegram, "TELEGRAM_CHAT_ID", "99887766")

    response = client.get("/api/telegram/status")
    assert response.status_code == 200
    body = response.get_json()
    assert body["ok"] is True
    assert body["telegram"]["configured"] is True
    assert set(["notifier", "scheduler", "log"]).issubset(body)
    text = response.get_data(as_text=True)
    assert "SUPER-SECRET-TOKEN" not in text
    assert "99887766" not in text


def test_status_route_reports_missing(client, isolated_state, monkeypatch):
    monkeypatch.setattr(
        telegram,
        "env_status",
        lambda: {"configured": False, "missing": ["TELEGRAM_BOT_TOKEN"]},
    )
    body = client.get("/api/telegram/status").get_json()
    assert body["telegram"]["configured"] is False
    assert body["telegram"]["missing"] == ["TELEGRAM_BOT_TOKEN"]


def test_test_route_success_and_failure(client, isolated_state, monkeypatch):
    monkeypatch.setattr(
        telegram,
        "send_test_message",
        lambda: {"ok": True, "message_id": 5, "error": None},
    )
    response = client.post("/api/telegram/test", json={})
    assert response.status_code == 200
    assert response.get_json()["ok"] is True

    monkeypatch.setattr(
        telegram,
        "send_test_message",
        lambda: {"ok": False, "message_id": None, "error": "Unauthorized"},
    )
    response = client.post("/api/telegram/test", json={})
    assert response.status_code == 502
    assert response.get_json()["error"] == "Unauthorized"


def test_check_route_returns_notifier_summary(client, isolated_state, monkeypatch):
    monkeypatch.setattr(
        nifty_notifier,
        "check",
        lambda force=False: {
            "ok": True,
            "checked_at": "2026-11-29T10:36:00+05:30",
            "triggers": 1,
            "sent": 1,
            "seeded": 0,
            "skipped": "",
            "error": None,
            "basis": "intrabar",
        },
    )
    response = client.post("/api/telegram/check", json={})
    assert response.status_code == 200
    body = response.get_json()
    assert body["ok"] is True
    assert body["sent"] == 1


def test_check_route_parses_force_strictly(client, isolated_state, monkeypatch):
    seen: dict = {}

    def fake_check(force=False):
        seen["force"] = force
        return {"ok": True, "triggers": 0, "sent": 0, "error": None}

    monkeypatch.setattr(nifty_notifier, "check", fake_check)
    client.post("/api/telegram/check", data={"force": "false"})
    assert seen["force"] is False
    client.post("/api/telegram/check", data={"force": "on"})
    assert seen["force"] is True
    client.post("/api/telegram/check", json={"force": True})
    assert seen["force"] is True


def test_check_route_returns_503_for_desk_unavailable(client, isolated_state, monkeypatch):
    monkeypatch.setattr(
        nifty_notifier,
        "check",
        lambda force=False: {
            "ok": False,
            "triggers": 0,
            "sent": 0,
            "error": "Live desk payload unavailable.",
        },
    )
    response = client.post("/api/telegram/check", json={})
    assert response.status_code == 503
    assert response.get_json()["error"] == "Live desk payload unavailable."


def test_check_route_returns_502_for_delivery_failure(client, isolated_state, monkeypatch):
    monkeypatch.setattr(
        nifty_notifier,
        "check",
        lambda force=False: {
            "ok": False,
            "triggers": 2,
            "sent": 0,
            "error": "Telegram send failed",
        },
    )
    response = client.post("/api/telegram/check", json={})
    assert response.status_code == 502
    assert response.get_json()["error"] == "Telegram send failed"


def test_check_route_returns_500_for_state_save_failure(client, isolated_state, monkeypatch):
    # Quiet check: the save failed although nothing was sent.
    monkeypatch.setattr(
        nifty_notifier,
        "check",
        lambda force=False: {
            "ok": False,
            "triggers": 0,
            "sent": 0,
            "error": "Could not save notification state.",
        },
    )
    response = client.post("/api/telegram/check", json={})
    assert response.status_code == 500

    # Trigger-bearing check: the save failed after the triggers were parsed,
    # which must not be mistaken for a Telegram delivery failure (502).
    monkeypatch.setattr(
        nifty_notifier,
        "check",
        lambda force=False: {
            "ok": False,
            "triggers": 2,
            "sent": 1,
            "error": "Could not save notification state.",
        },
    )
    response = client.post("/api/telegram/check", json={})
    assert response.status_code == 500


def test_check_route_returns_500_for_state_read_failure(client, isolated_state, monkeypatch):
    monkeypatch.setattr(
        nifty_notifier,
        "check",
        lambda force=False: {
            "ok": False,
            "triggers": 2,
            "sent": 0,
            "error": "StateReadError: could not read nifty_telegram_state.json",
        },
    )
    response = client.post("/api/telegram/check", json={})
    assert response.status_code == 500


def test_settings_round_trip_notification_keys(client, isolated_state):
    response = client.post(
        "/api/settings",
        json={
            "nifty_telegram_enabled": False,
            "nifty_notify_basis": "close",
            "nifty_notify_interval_minutes": 5,
        },
    )
    assert response.status_code == 200
    settings = response.get_json()["settings"]
    assert settings["nifty_telegram_enabled"] is False
    assert settings["nifty_notify_basis"] == "close"
    assert settings["nifty_notify_interval_minutes"] == 5

    client.post("/api/settings", json={"nifty_notify_basis": "nonsense"})
    settings = client.get("/api/settings").get_json()["settings"]
    assert settings["nifty_notify_basis"] == "close"
